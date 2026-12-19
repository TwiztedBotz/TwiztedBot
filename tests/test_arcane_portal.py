"""Palace Cellar 3 -> Arcane Sanctuary is a portal object, not stairs
(2026-11-24 15:25: the bot clicked the stairs back to Palace Cellar 2 "for
the Arcane Sanctuary", then wandered the level for 12 minutes)."""

import os as _os  # noqa: E402
import sys as _sys  # noqa: E402
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))

import types

from bot.config import BotConfig
from bot.memory.d2r_map import RoomRect
from bot.memory.d2r_nav import MemNavigator, NavResult

CELLAR3, ARCANE = 54, 74


class Objs:
    def __init__(self, nav, portal=None, cls=298):
        self.nav, self.portal, self.cls, self.entered = nav, portal, cls, False
        self.dest = ARCANE

    def find(self, classes):
        if self.portal is None or self.cls not in set(classes):
            return []
        return [types.SimpleNamespace(cls=self.cls, x=self.portal[0],
                                      y=self.portal[1])]

    def enter(self, o, arrived, wait=6.0):
        self.entered = True
        self.nav.here = self.dest
        return arrived()


def cellar(portal=None, cls=298, raw_dest=None):
    player = types.SimpleNamespace(x=1005.0, y=1005.0, addr=1, stats={})
    # a 3x3 block of rooms; the middle one is room 5
    rooms = [RoomRect(1 + i + 3 * j, CELLAR3, 1000 + 40 * i, 1000 + 40 * j,
                      40, 40) for j in range(3) for i in range(3)]
    stairs = types.SimpleNamespace(cls=31, x=1010.0, y=1010.0)
    objects = []
    if raw_dest is not None:
        objects.append(types.SimpleNamespace(cls=999, addr=0x100, x=1060.0,
                                             y=1060.0))
    reader = types.SimpleNamespace(
        screen_h=1080, player=lambda: player,
        hostiles=lambda max_dist=90.0: [],
        warps=lambda: [stairs],
        units=lambda t, with_stats=False: list(objects),
        world_to_screen=lambda wx, wy, px, py: (960, 540),
        src=types.SimpleNamespace(
            pointer=lambda a: 0x5000 if a == 0x110 else 0,
            read_or_none=lambda a, n: (bytes([0] * 8 + [raw_dest] + [0] * 7)
                                       if raw_dest is not None else None)))
    maps = types.SimpleNamespace(game_key=lambda: 1, area=lambda: CELLAR3,
                                 level_addr=lambda: CELLAR3,
                                 level_rooms=lambda a: rooms,
                                 reset=lambda: None)
    clicks = []

    class Nav(MemNavigator):
        def area(self):
            return self.here

        def move_toward(self, goal, why=""):
            self.moves.append((goal, why))
            return NavResult("moved", True, detail=why, target=goal)

    cfg = BotConfig()
    cfg.apply_resolution(1920, 1080)
    nav = Nav(cfg, reader, types.SimpleNamespace(
        click=lambda *a, **k: clicks.append(a), move_to=lambda *a: None),
        maps=maps, sleep=lambda s: None)
    nav.here = CELLAR3
    nav.moves = []
    nav.clicks = clicks
    nav.objects = Objs(nav, portal, cls)
    return nav, player


def test_portal_not_loaded_searches_the_middle_never_the_stairs():
    nav, _p = cellar()
    res = nav.warp_step(ARCANE)
    assert res.moved and not nav.clicks
    goal, why = nav.moves[-1]
    assert goal == (1060.0, 1060.0) and "Arcane Sanctuary portal" in why


def test_portal_loaded_is_walked_to_then_entered():
    nav, _p = cellar(portal=(1060.0, 1060.0))
    res = nav.warp_step(ARCANE)
    assert res.moved and nav.moves[-1][0] == (1060.0, 1060.0)
    assert not nav.objects.entered
    nav, _p = cellar(portal=(1008.0, 1006.0))
    res = nav.warp_step(ARCANE)
    assert res.status == "arrived" and nav.objects.entered


def test_an_object_of_another_class_leading_there_is_taken():
    nav, _p = cellar(raw_dest=ARCANE)
    nav.objects = Objs(nav, None)
    found = nav._objects_leading_to(ARCANE)
    assert [u.cls for u in found] == [999]
    nav2, _p = cellar(raw_dest=40)                 # leads elsewhere
    assert nav2._objects_leading_to(ARCANE) == []


def test_level_searched_without_finding_it_starts_over():
    nav, p = cellar()
    for _ in range(30):
        res = nav.warp_step(ARCANE)
        if res.status == "blocked":
            break
        p.x, p.y = nav.moves[-1][0]
    assert res.status == "blocked" and "searching again" in res.detail
    assert not nav.clicks


class TombObjs:
    """The true tomb: the Orifice (152) is loaded; the hole into the lair
    (100) only once the staff is in."""

    def __init__(self, orifice, hole=None):
        self.orifice, self.hole = orifice, hole

    def find(self, classes):
        classes = set(classes)
        if 152 in classes and self.orifice is not None:
            return [types.SimpleNamespace(cls=152, x=self.orifice[0],
                                          y=self.orifice[1])]
        if 100 in classes and self.hole is not None:
            return [types.SimpleNamespace(cls=100, x=self.hole[0],
                                          y=self.hole[1])]
        return []


def test_lair_hole_not_open_goes_to_the_orifice_not_the_stairs():
    nav, _p = cellar()
    nav.here = 66                                  # a Tal Rasha's tomb
    nav.objects = TombObjs(orifice=(1100.0, 1090.0))
    res = nav.warp_step(73)
    assert res.moved and nav.moves[-1][0] == (1100.0, 1090.0)
    assert "where the Duriel's Lair entrance opens" in nav.moves[-1][1]
    nav.objects = TombObjs(orifice=(1007.0, 1005.0))   # standing at it
    res = nav.warp_step(73)
    assert not res.moved and "no Duriel's Lair entrance" in res.detail
    assert not nav.clicks


def test_a_hole_in_the_wall_out_of_walking_reach_is_clicked_anyway():
    nav, _p = cellar(portal=(1018.0, 1013.0))     # ~15 away, in the wall
    nav.objects.cls, nav.objects.dest = 100, 73
    nav.move_toward = lambda goal, why="": NavResult("blocked",
                                                     detail="already there")
    res = nav.warp_step(73)
    assert res.status == "arrived" and nav.objects.entered



# ---- teleport pads are not walked on (2026-11-24 17:39) -------------------

def test_teleport_pads_are_cut_out_of_the_walk_grid():
    import numpy as np
    from bot.memory.d2r_map import LocalMap
    from bot.memory.d2r_nav import PAD_CLEARANCE
    nav, _p = cellar()
    nav._area = 74
    nav.r.units = lambda t, with_stats=False: [
        types.SimpleNamespace(cls=192, x=20.0, y=20.0)]
    m = LocalMap(0, 0, np.ones((40, 40), bool), np.full((40, 40), 74,
                                                         np.int16), [])
    walk = nav._walk_grid(m, (2, 2))
    assert not walk[20, 20] and not walk[20, 23]          # on and beside it
    assert walk[20, 20 + int(PAD_CLEARANCE) + 2]         # clear of it
    assert walk[2, 2]                                    # where we stand


def test_a_click_spot_next_to_a_pad_is_not_chosen():
    import numpy as np
    from bot.memory.d2r_map import LocalMap
    nav, p = cellar()
    nav._area = 74
    p.x, p.y = 5.5, 20.5
    nav._can_teleport = lambda **k: False
    nav.r.units = lambda t, with_stats=False: [
        types.SimpleNamespace(cls=192, x=12.5, y=20.5)]
    nav.r.world_to_screen = lambda wx, wy, px, py: (960 + (wx - px) * 10,
                                                    540 + (wy - py) * 5)
    m = LocalMap(0, 0, np.ones((40, 40), bool), np.full((40, 40), 74,
                                                         np.int16), [])
    path = [(5 + i, 20) for i in range(0, 12)]          # straight over it
    wx, wy = nav._waypoint(m, p, path, "test")
    assert abs(wx - 12.5) >= 4.0



# ---- ...but pads are the way along an arm (user, 17:4x) -------------------

class PadObjs:
    """Clicking a pad moves the player to where that pad leads."""

    def __init__(self, player, leads):
        self.player, self.leads, self.clicked = player, leads, []

    def enter(self, o, arrived, wait=6.0):
        self.clicked.append((o.x, o.y))
        dest = self.leads.get((o.x, o.y))
        if dest is not None:
            self.player.x, self.player.y = dest
        return arrived()


def pad_nav(player_xy, pads, leads):
    nav, p = cellar()
    nav._area, nav._game = 74, 1
    p.x, p.y = player_xy
    nav.r.units = lambda t, with_stats=False: [
        types.SimpleNamespace(cls=192, x=x, y=y) for x, y in pads]
    nav.far_dist = lambda goal: ((goal[0] - p.x) ** 2
                                 + (goal[1] - p.y) ** 2) ** 0.5
    nav.objects = PadObjs(p, leads)
    return nav, p


def test_the_pad_toward_the_goal_is_taken():
    nav, p = pad_nav((1000.0, 1000.0), [(1005.0, 1000.0), (995.0, 1000.0)],
                     {(1005.0, 1000.0): (1100.0, 1000.0)})
    res = nav.pad_step((1300.0, 1000.0), "journal")
    assert res.status == "arrived" and (p.x, p.y) == (1100.0, 1000.0)
    assert nav.objects.clicked == [(1005.0, 1000.0)]


def test_the_pad_we_landed_on_is_not_taken_back():
    nav, p = pad_nav((1000.0, 1000.0), [(1005.0, 1000.0)],
                     {(1005.0, 1000.0): (1100.0, 1000.0)})
    nav.pad_step((1300.0, 1000.0), "journal")
    # the arrival pad sits where we landed: nothing else to take
    nav.r.units = lambda t, with_stats=False: [
        types.SimpleNamespace(cls=192, x=1101.0, y=1000.0)]
    assert nav.pad_step((1300.0, 1000.0), "journal") is None


def test_a_pad_that_leads_away_is_not_taken_again():
    nav, p = pad_nav((1000.0, 1000.0), [(1005.0, 1000.0)],
                     {(1005.0, 1000.0): (800.0, 1000.0)})
    nav.pad_step((1300.0, 1000.0), "journal")
    p.x, p.y = 1000.0, 1000.0
    nav._pad_state["landed"] = None
    assert nav.pad_step((1300.0, 1000.0), "journal") is None



# ---- a tomb is ruled out by the Orifice, not by the lair (2026-11-26) ----

def test_a_tomb_is_ruled_out_only_when_its_ends_are_seen_without_the_orifice():
    import bot.memory.d2r_nav as N
    from bot.memory.d2r_map import Preset
    N.reset_tombs()
    nav, _p = cellar()
    nav.here = nav._area = 67                          # Tal Rasha's Tomb 2
    nav.objects = TombObjs(orifice=None)
    end_a = RoomRect(1, 67, 1000, 1000, 40, 40)
    end_b = RoomRect(9, 67, 1080, 1080, 40, 40)
    nav.maps.dead_end_rooms = lambda lvl: [end_a, end_b]
    placed = [Preset(2, 5, 1010.0, 1010.0, 1)]          # only end A seen
    nav.maps.level_presets = lambda lvl: list(placed)
    nav.maps.find_presets = lambda classes, ptype=2: [
        x for x in placed if x.cls in set(classes)]
    nav._known_levels = lambda: {}
    nav._tomb_checked_at = 0.0
    nav._resolve_true_tomb(67)
    assert 67 not in N._tombs_ruled_out                 # end B not seen yet
    placed.append(Preset(2, 5, 1090.0, 1090.0, 9))      # end B: no Orifice
    nav._tomb_checked_at = 0.0
    nav._resolve_true_tomb(67)
    assert 67 in N._tombs_ruled_out
    N.reset_tombs()


# ---- pads a few steps farther off (2026-12-19, Nightmare) -----------------
# The Journal's arm starts with two pads 44-46 units from the edge of the
# centre platform: none was within 40, no pad was taken, and the arm's end
# was skipped after 15 tries (10:56 and 11:54 ET). Pads the character can
# walk up to are now taken from farther.

def _ground(nav, p, walkable=True):
    import numpy as np
    from bot.memory.d2r_map import LocalMap
    walk = np.zeros((200, 200), bool)
    walk[90:111, 0:200] = True              # a walkway along y 990..1010
    if not walkable:
        walk[:, 1030 - 900:1050 - 900] = False   # a gap before the pad
    m = LocalMap(900, 900, walk, np.full((200, 200), 74, np.int16), [])
    nav.maps.local_map = lambda: m
    return m


def test_a_pad_a_walk_away_is_taken():
    nav, p = pad_nav((1000.0, 1000.0), [(1060.0, 1000.0)],
                     {(1060.0, 1000.0): (1100.0, 1300.0)})
    _ground(nav, p)
    walked = []

    def walk_to(goal, why=""):
        walked.append(goal)
        p.x, p.y = goal[0] - 5.0, goal[1]
        return NavResult("moved", True)
    nav.move_toward = walk_to
    res = nav.pad_step((1100.0, 1400.0), "journal")      # 60 away: walk
    assert walked == [(1060.0, 1000.0)] and res.status == "moved"
    res = nav.pad_step((1100.0, 1400.0), "journal")      # next to it: ride
    assert res.status == "arrived" and (p.x, p.y) == (1100.0, 1300.0)


def test_a_far_pad_across_a_gap_is_not_walked_to():
    nav, p = pad_nav((1000.0, 1000.0), [(1060.0, 1000.0)],
                     {(1060.0, 1000.0): (1100.0, 1300.0)})
    _ground(nav, p, walkable=False)
    assert nav.pad_step((1100.0, 1400.0), "journal") is None


def test_a_near_pad_on_the_next_platform_is_not_chosen():
    # 10:16 ET: the pad nearest the goal, 28 away, was across a gap; the one
    # on our own platform leads on
    nav, p = pad_nav((1000.0, 1000.0), [(1028.0, 1040.0), (1010.0, 1000.0)],
                     {(1010.0, 1000.0): (1100.0, 1300.0)})
    _ground(nav, p)                       # walkway y 990..1010 only
    res = nav.pad_step((1100.0, 1400.0), "journal")
    assert res.status == "arrived" and nav.objects.clicked == [(1010.0, 1000.0)]


def test_a_pad_off_the_way_to_the_goal_is_not_taken():
    # 12:25 ET: a pad up the north arm was ridden on the way to the south end
    nav, p = pad_nav((1000.0, 1000.0), [(1000.0, 990.0), (1000.0, 1010.0)],
                     {(1000.0, 1010.0): (1000.0, 1100.0),
                      (1000.0, 990.0): (1000.0, 900.0)})
    chain = [RoomRect(1, 74, 990, 995, 20, 10),      # ours
             RoomRect(2, 74, 990, 1005, 20, 300)]    # the arm to the goal
    nav.maps.level_addr = lambda: 1
    nav.maps.room_path = lambda lvl, a, b: chain
    # as the crow flies the north pad is nearer this goal; the rooms say
    # the way is south
    res = nav.pad_step((1000.0, 700.0), "journal")
    assert res.status == "arrived"
    assert nav.objects.clicked == [(1000.0, 1010.0)]
    # with no chain known, the nearest to the goal as before
    nav2, p2 = pad_nav((1000.0, 1000.0), [(1000.0, 990.0), (1000.0, 1010.0)],
                       {(1000.0, 990.0): (1000.0, 900.0)})
    nav2.maps.level_addr = lambda: 1
    nav2.maps.room_path = lambda lvl, a, b: []
    nav2.pad_step((1000.0, 700.0), "journal")
    assert nav2.objects.clicked == [(1000.0, 990.0)]

if __name__ == "__main__":
    from tests._selfrun import run
    raise SystemExit(run(globals()))
