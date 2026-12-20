"""
The level she stands in and her skill list, read in the reader process
(world_child.py): item 2 of the order of 2026-12-19. PROFILE 19:10-19:14 MT:
the bot thread's own memory reads were 15-21% of its time; area() was 3% and
the skill list (has_skill) 1-3%. Merc deaths, quest-log changes and town
NPCs seen were already logged by the bot (MERC:, QUEST LOG (memory ...),
TOWN: ... seen at).
"""

import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bot.memory.d2r import D2RReader                               # noqa: E402
from bot.memory.d2r_map import MapReader                           # noqa: E402
from bot.memory.world_proc import WorldProcess                     # noqa: E402


class LiveSrc:
    pid = 1234

    def read_or_none(self, addr, size):
        return None

    def pointer(self, addr):
        return 0

    def u32(self, addr):
        return 0

    def u16(self, addr):
        return 0


class Maps(MapReader):
    def __init__(self, reader, room1):
        super().__init__(reader)
        self.room1 = room1
        self.own = 0
        self.resets = 0

    def player_room1(self):
        return self.room1

    def level_addr(self):
        self.own += 1
        return 0                     # LiveSrc: nothing to read here

    def reset(self):
        self.resets += 1
        super().reset()


def test_the_reader_s_level_while_fresh_and_in_her_room():
    r = D2RReader(LiveSrc(), 0x1000)
    w = WorldProcess(r, 42, clock=time.monotonic)
    now = time.monotonic()
    w.take(("units", now, [], 0.01, {"area": (now, 76, 0x500)}))
    assert r._world_area[1:] == (76, 0x500)
    r.world_live = True
    m = Maps(r, 0x500)
    assert m.area() == 76 and m.own == 0
    # another room now: read here (LiveSrc reads nothing)
    m.room1 = 0x600
    assert m.area() is None and m.own == 1
    # old: read here
    m.room1 = 0x500
    r._world_area = (time.monotonic() - 1.0, 76, 0x500)
    assert m.area() is None and m.own == 2
    # the reader process not running: read here
    r._world_area = (time.monotonic(), 76, 0x500)
    r.world_live = False
    assert m.area() is None and m.own == 3


def test_a_new_act_drops_the_map_caches_as_before():
    r = D2RReader(LiveSrc(), 0x1000)
    r.world_live = True
    m = Maps(r, 0x500)
    r._world_area = (time.monotonic(), 75, 0x500)        # Kurast Docks
    assert m.area() == 75 and m.resets == 0
    r._world_area = (time.monotonic(), 103, 0x500)       # Pandemonium Fortress
    assert m.area() == 103 and m.resets == 1
    assert m.area() == 103 and m.resets == 1


def test_her_skills_from_the_reader_while_fresh():
    r = D2RReader(LiveSrc(), 0x1000)
    w = WorldProcess(r, 42, clock=time.monotonic)
    now = time.monotonic()
    w.take(("units", now, [], 0.01, {"skills": (now, {54, 59, 64})}))
    r.world_live = True
    got = r.skills()
    assert got == {54, 59, 64}
    got.add(1)                                  # a copy for the caller
    assert r.skills() == {54, 59, 64}
    assert r.has_skill(54) is True and r.has_skill(40) is False
    # older than a second: read here (LiveSrc: no player, None)
    r._world_skills = (time.monotonic() - 2.0, frozenset({54}))
    assert r.skills() is None
    # the reader process not running: read here
    r._world_skills = (time.monotonic(), frozenset({54}))
    r.world_live = False
    assert r.skills() is None
    # an unreadable list in the reader is not kept
    w.take(("units", now, [], 0.01, {"skills": (now, None)}))
    assert r._world_skills[1] == frozenset({54})


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
