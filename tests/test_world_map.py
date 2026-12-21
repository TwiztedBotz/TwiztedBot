"""
The local map read in the reader process (bot/memory/world_map.py): task 1
of the order of 2026-12-19 ("Let's proceed with the new order 1-4"). The bot
uses the reader's map while it is fresh and of the room she stands in, and
reads it itself otherwise.
"""

import os
import sys
import time

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bot.memory.d2r import D2RReader                               # noqa: E402
from bot.memory.d2r_map import LocalMap, MapReader, RoomRect       # noqa: E402
from bot.memory.world_map import (MapPacker, copy_map, pack_map,   # noqa: E402
                                  unpack_map)
from bot.memory.world_proc import WorldProcess                     # noqa: E402


class LiveSrc:
    pid = 1234

    def read_or_none(self, addr, size):
        return None

    def pointer(self, addr):
        return 0

    def u32(self, addr):
        return 0


def a_map(seed=1, x0=5000, y0=4040):
    rng = np.random.default_rng(seed)
    h, w = 37, 53                      # not a multiple of 8: bits padded
    walk = rng.random((h, w)) > 0.3
    shot = walk | (rng.random((h, w)) > 0.8)
    level = np.full((h, w), -1, dtype=np.int16)
    level[:, :30] = 76
    level[:, 30:] = 77
    rooms = [RoomRect(0x1000, 76, x0, y0, 30, h),
             RoomRect(0x2000, 77, x0 + 30, y0, 23, h)]
    return LocalMap(x0, y0, walk, level, rooms, shot)


def same(a, b):
    return (a.x0 == b.x0 and a.y0 == b.y0
            and np.array_equal(a.walk, b.walk) and a.walk.dtype == bool
            and np.array_equal(a.level, b.level) and a.level.dtype == np.int16
            and np.array_equal(a.shot, b.shot) and a.rooms == b.rooms)


def test_packed_and_unpacked_it_is_the_same_map():
    lm = a_map()
    d = pack_map(lm, 0xABC)
    assert d["room1"] == 0xABC
    assert len(d["walk"]) == (37 * 53 + 7) // 8
    back = unpack_map(d)
    assert same(back, lm)
    # without the missile grid
    lm.shot = None
    assert unpack_map(pack_map(lm, None)).shot is None
    # a changed cell changes the hash
    lm2 = a_map()
    lm2.walk[3, 4] = not lm2.walk[3, 4]
    assert pack_map(lm2, 1)["hash"] != pack_map(a_map(), 1)["hash"]
    assert pack_map(a_map(), 1)["hash"] == pack_map(a_map(), 2)["hash"]


def test_each_caller_gets_its_own_copy():
    lm = a_map()
    c = copy_map(lm)
    c.walk[0, 0] = not lm.walk[0, 0]
    c.level[0, 0] = 5
    c.rooms.append("x")
    assert c.walk[0, 0] != lm.walk[0, 0] and lm.level[0, 0] == 76
    assert len(lm.rooms) == 2


def test_the_bot_keeps_the_reader_s_map():
    r = D2RReader(LiveSrc(), 0x1000)
    now = time.monotonic()
    ticks = [now]
    w = WorldProcess(r, 42, clock=lambda: ticks[0])
    lm = a_map()
    d = pack_map(lm, 0x77)
    w.take(("units", now, [], 0.01, {"map": (now, ("map", d))}))
    stamp, got, room1, h = r._world_map
    assert same(got, lm) and room1 == 0x77 and h == d["hash"]
    assert w.maps_new == 1
    # unchanged: only the time and the room move on
    later = now + 0.2
    ticks[0] = later
    w.take(("units", later, [], 0.01,
            {"map": (later, ("same", (0x78, d["hash"])))}))
    assert r._world_map[1] is got and r._world_map[2] == 0x78
    assert r._world_map[0] > stamp and w.maps_same == 1
    # "same" as a map this bot never got: ignored
    ticks[0] = later + 0.2
    w.take(("units", later + 0.2, [], 0.01,
            {"map": (later + 0.2, ("same", (0x79, b"other")))}))
    assert r._world_map[2] == 0x78
    # no map in the reader: none here either
    ticks[0] = later + 0.4
    w.take(("units", later + 0.4, [], 0.01,
            {"map": (later + 0.4, ("none", None))}))
    assert r._world_map is None
    assert "local map: 1 new, 1 unchanged" in w.summary(1.0)


class Maps(MapReader):
    """MapReader with the player's room and the bot's own reading faked."""

    def __init__(self, reader, room1):
        super().__init__(reader)
        self.room1 = room1
        self.own_reads = 0

    def player_room1(self):
        return self.room1

    def _local_map(self):
        self.own_reads += 1
        return "read here"


def test_the_bot_uses_it_while_fresh_and_in_her_room():
    r = D2RReader(LiveSrc(), 0x1000)
    r.world_live = True
    lm = a_map()
    r._world_map = (time.monotonic(), lm, 0x77, b"h")
    m = Maps(r, 0x77)
    got = m.local_map()
    assert same(got, lm) and got is not lm and got.walk is not lm.walk
    assert m.own_reads == 0 and r._world_map_used == 1
    # she moved to another room since: read here
    m.room1 = 0x99
    assert m.local_map() == "read here" and m.own_reads == 1
    # too old: read here
    m.room1 = 0x77
    r._world_map = (time.monotonic() - 1.0, lm, 0x77, b"h")
    assert m.local_map() == "read here" and m.own_reads == 2
    assert r._world_map_missed == 2
    # the reader process not running: never used
    r._world_map = (time.monotonic(), lm, 0x77, b"h")
    r.world_live = False
    assert m.local_map() == "read here" and m.own_reads == 3
    # her room unknown: read here
    r.world_live = True
    m.room1 = None
    assert m.local_map() == "read here"


class FakeMaps:
    def __init__(self):
        self.lm = a_map()
        self.reads = 0
        self.resets = 0
        self.game = (1, 2)
        self.room1 = 0x55

    def game_key(self):
        return self.game

    def reset(self):
        self.resets += 1

    def player_room1(self):
        return self.room1

    def local_map(self):
        self.reads += 1
        return self.lm


def test_the_reader_sends_a_map_only_when_it_changed():
    p = MapPacker(D2RReader(LiveSrc(), 0x1000), every=0.2)
    p.maps = FakeMaps()
    kind, d = p.maybe(10.0)
    assert kind == "map" and d["room1"] == 0x55 and p.maps.resets == 1
    # too soon: nothing read
    assert p.maybe(10.1) is None and p.maps.reads == 1
    # unchanged: its hash only
    kind, d2 = p.maybe(10.25)
    assert kind == "same" and d2 == (0x55, d["hash"])
    # changed: the map again
    p.maps.lm = a_map(seed=2)
    assert p.maybe(10.5)[0] == "map"
    # a new game: caches dropped, the map sent again even if equal
    p.maps.game = (3, 4)
    assert p.maybe(10.75)[0] == "map" and p.maps.resets == 2
    # nothing to read
    p.maps.lm = None
    assert p.maybe(11.0) == ("none", 0x55)


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
