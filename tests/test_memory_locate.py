"""Finding things from memory (user, 2026-11-24: "everything needs to be
dynamic"): the level's placements (Room2 preset units) and the ends of
its branches, before any hint or sweep.

Layout verified live 2026-11-24 in the Arcane Sanctuary: Room2 +0x98 is
the preset list; PresetUnit +0x04 class, +0x08 x, +0x10 next, +0x20 type,
+0x24 y. The waypoint (402) read 25449,5449, where the bot saw it.
"""

import os as _os  # noqa: E402
import sys as _sys  # noqa: E402
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))

import struct
import types

from bot.memory.d2r_map import (PU_CLS, PU_NEXT, PU_TYPE, PU_X, PU_Y,
                                R2_PRESET, MapReader, Preset, RoomRect)


class Mem:
    def __init__(self):
        self.ptrs, self.blobs = {}, {}

    def pointer(self, a):
        return self.ptrs.get(a, 0)

    def read_or_none(self, a, n):
        b = self.blobs.get(a)
        return b[:n] if b is not None else None


def preset_blob(cls, x, y, typ=2, nxt=0):
    b = bytearray(0x40)
    struct.pack_into("<I", b, PU_CLS, cls)
    struct.pack_into("<I", b, PU_X, x)
    struct.pack_into("<Q", b, PU_NEXT, nxt)
    struct.pack_into("<I", b, PU_TYPE, typ)
    struct.pack_into("<I", b, PU_Y, y)
    return bytes(b)


def map_reader(mem):
    m = MapReader.__new__(MapReader)
    m.src = mem
    m._preset_cache = {}
    return m


def test_room_presets_are_read_as_world_positions():
    mem = Mem()
    room = RoomRect(0x1000, 74, 25420, 5420, 60, 60)
    mem.ptrs[0x1000 + R2_PRESET] = 0x2000
    mem.blobs[0x2000] = preset_blob(402, 29, 29, nxt=0x3000)   # waypoint
    mem.blobs[0x3000] = preset_blob(102, 7, 7)                 # torch
    m = map_reader(mem)
    got = m.room_presets(room)
    assert [(p.cls, p.x, p.y) for p in got] == [(402, 25449, 5449),
                                               (102, 25427, 5427)]


def test_nonsense_entries_are_skipped():
    mem = Mem()
    room = RoomRect(0x1000, 74, 0, 0, 60, 60)
    mem.ptrs[0x1000 + R2_PRESET] = 0x2000
    mem.blobs[0x2000] = preset_blob(402, 900, 5, nxt=0x3000)   # off the room
    mem.blobs[0x3000] = preset_blob(357, 10, 10, typ=7)       # bad type
    assert map_reader(mem).room_presets(room) == []


def test_dead_ends_are_rooms_with_one_shared_edge():
    # a plus sign: hub plus four one-room arms
    hub = RoomRect(1, 74, 60, 60, 60, 60)
    arms = [RoomRect(2, 74, 60, 0, 60, 60), RoomRect(3, 74, 60, 120, 60, 60),
            RoomRect(4, 74, 0, 60, 60, 60), RoomRect(5, 74, 120, 60, 60, 60)]
    m = map_reader(Mem())
    m.level_rooms = lambda addr: [hub] + arms
    assert sorted(r.addr for r in m.dead_end_rooms(1)) == [2, 3, 4, 5]


# ---- nav: placement goal and branch ends --------------------------------

def nav_with(presets=(), ends=(), player=(0.0, 0.0)):
    from bot.memory.d2r_nav import MemNavigator, NavResult
    p = types.SimpleNamespace(x=player[0], y=player[1])
    n = MemNavigator.__new__(MemNavigator)
    n.r = types.SimpleNamespace(player=lambda: p)
    n._area, n._game = 74, 1
    n.maps = types.SimpleNamespace(
        find_presets=lambda classes, ptype=2: [pr for pr in presets
                                                if pr.cls in set(classes)
                                                and pr.type == ptype],
        level_addr=lambda: 0x74,
        dead_end_rooms=lambda lvl: list(ends))
    n.moves = []

    def move_toward(goal, why=""):
        n.moves.append((goal, why))
        p.x, p.y = goal
        return NavResult("moved", True, detail=why)
    n.move_toward = move_toward
    return n, p


def test_preset_goal_is_the_nearest_placement():
    a = Preset(2, 357, 100.0, 0.0, 1)
    b = Preset(2, 357, 30.0, 0.0, 2)
    n, _p = nav_with([a, b])
    assert n.preset_goal({357}) is b
    assert n.preset_goal({999}) is None


def test_branch_ends_visited_nearest_first_then_none():
    ends = [RoomRect(1, 74, 200, 0, 20, 20), RoomRect(2, 74, 40, 0, 20, 20)]
    n, _p = nav_with(ends=ends)
    n.seek_dead_ends("journal")
    assert n.moves[-1][0] == (50.0, 10.0)            # the nearer one
    n.seek_dead_ends("journal")
    assert n.moves[-1][0] == (210.0, 10.0)
    assert n.seek_dead_ends("journal") is None       # both reached


# ---- the quest search order ---------------------------------------------

def engine(nav):
    from bot.fsm import BotEngine
    e = BotEngine.__new__(BotEngine)
    e.mem_nav = nav
    e._quest_seek_center = lambda quest, stage, p: False
    return e


STAGE = types.SimpleNamespace(objects=(357,), seek=None,
                              note="Horazon's Journal")


def test_quest_object_placed_in_memory_is_walked_to():
    n, p = nav_with([Preset(2, 357, 300.0, 40.0, 1)],
                    ends=[RoomRect(9, 74, 900, 900, 20, 20)])
    assert engine(n)._quest_locate("arcane_sanctuary", STAGE, p) is True
    assert n.moves[-1][0] == (300.0, 40.0)
    assert "placed in memory" in n.moves[-1][1]


def test_not_placed_yet_the_branch_ends_are_checked():
    n, p = nav_with([], ends=[RoomRect(9, 74, 900, 900, 20, 20)])
    assert engine(n)._quest_locate("arcane_sanctuary", STAGE, p) is True
    assert "branch end" in n.moves[-1][1]


def test_nothing_known_keeps_exploring():
    n, p = nav_with([], ends=[])
    assert engine(n)._quest_locate("arcane_sanctuary", STAGE, p) is False



# ---- far goals go through the chain of rooms (2026-11-24 17:12) ---------

def plus_level():
    """Hub (60,60) and four arms of two rooms each."""
    rooms = [RoomRect(1, 74, 60, 60, 60, 60)]
    n = 2
    for dx, dy in ((0, -1), (0, 1), (-1, 0), (1, 0)):
        for k in (1, 2):
            rooms.append(RoomRect(n, 74, 60 + dx * 60 * k, 60 + dy * 60 * k,
                                  60, 60))
            n += 1
    m = map_reader(Mem())
    m.level_rooms = lambda addr: rooms
    return m, rooms


def test_room_path_goes_back_through_the_hub():
    m, rooms = plus_level()
    # from the far end of the east arm to the north end: east arm, hub, north
    path = m.room_path(1, (220.0, 90.0), (90.0, -30.0))
    assert [(r.x, r.y) for r in path] == [(180, 60), (120, 60), (60, 60),
                                         (60, 0), (60, -60)]


def test_move_far_heads_for_the_rooms_not_the_ledge():
    m, rooms = plus_level()
    n, p = nav_with()
    p.x, p.y = 220.0, 90.0
    n.maps.room_path = m.room_path
    n.maps.level_addr = lambda: 1
    n.move_far((90.0, -30.0), why="north end")
    goal, why = n.moves[-1]
    assert goal == (90.0, 90.0) and "rooms away" in why     # the hub first
    assert n.far_dist((90.0, -30.0)) < 400



def test_an_end_filled_in_without_the_journal_is_ruled_out():
    west = RoomRect(1, 74, 0, 0, 20, 20)
    east = RoomRect(2, 74, 400, 0, 20, 20)
    n, _p = nav_with(ends=[west, east], player=(100.0, 10.0))
    n.maps.level_presets = lambda lvl: [Preset(2, 5, 5.0, 5.0, 1)]  # a chest
    n.seek_dead_ends("journal", (357,))
    assert n.moves[-1][0] == (410.0, 10.0)            # west ruled out



def test_a_piece_seen_holding_the_journal_is_gone_to_first():
    import bot.memory.d2r_nav as N
    N._pieces.clear()
    N._pieces_loaded = True
    N.record_piece(74, 528, [357, 250], path=None)     # seen last game
    west = RoomRect(1, 74, 0, 0, 20, 20)
    south = RoomRect(2, 74, 400, 0, 20, 20)
    n, _p = nav_with(ends=[west, south], player=(30.0, 10.0))
    n.maps.level_presets = lambda lvl: []              # nothing filled yet
    n.maps.room_piece = lambda r: {1: 511, 2: 528}[r.addr]
    n.seek_dead_ends("journal", (357,))
    assert n.moves[-1][0] == (410.0, 10.0)             # not the nearer west
    N._pieces.clear()


if __name__ == "__main__":
    from tests._selfrun import run
    raise SystemExit(run(globals()))
