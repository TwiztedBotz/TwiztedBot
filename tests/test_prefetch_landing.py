"""
Path maps worked out while a teleport is in the air
(d2r_nav.MemNavigator._prefetch_landing): the bot only waits for the jump
then (seen 0.23-0.45 s after the cast, 2026-12-19), and the next step asks
for the path map from the cell she lands on. Path maps were 11-13% of
exploring (TIMING lines, 2026-12-19 19:02-19:07 MT).
"""

import os
import sys
import time
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np                                                   # noqa
from bot import looptime                                             # noqa
from bot.memory import d2r_nav                                       # noqa
from bot.memory.d2r_map import LocalMap                              # noqa
from bot.memory.d2r_nav import MemNavigator, distance_field          # noqa

NS = types.SimpleNamespace


def a_map():
    """90x60: Spider Forest (76) west of col 60, Great Marsh (77) east;
    open ground with a wall down col 30 broken at rows 40-45."""
    level = np.full((60, 90), 76, dtype=np.int16)
    level[:, 60:] = 77
    walk = np.ones((60, 90), dtype=bool)
    walk[0, :] = walk[-1, :] = walk[:, 0] = walk[:, -1] = False
    walk[:, 30] = False
    walk[40:46, 30] = True
    return LocalMap(0, 0, walk, level, [])


def nav(m, at):
    n = MemNavigator.__new__(MemNavigator)
    n._area, n._game, n.heat, n.stuck = 76, 1, {}, 0
    n.target_area = None
    n._pad_positions = lambda: []
    n.maps = NS(local_map=lambda: m, last_error="")
    n.r = NS(player=lambda: NS(x=at[0] + 0.5, y=at[1] + 0.5))
    n.got = []
    n._toward = lambda m_, p, walk, dist, goal, why: n.got.append(dist) \
        or NS(moved=True)
    return n


def fresh():
    d2r_nav._DF_CACHE.clear()
    d2r_nav._PREFETCHED.clear()
    d2r_nav._PRE_STATS[:] = [0, 0]
    d2r_nav._LAST_DF_SEC[0] = 0.0


def test_the_next_step_from_the_cell_aimed_at_gets_it_ready():
    fresh()
    m = a_map()
    n = nav(m, (10, 10))
    n.move_toward((80.0, 50.0), "to the border")      # sets the recipe
    assert n._recipe == ("plain",)
    made = len(d2r_nav._DF_CACHE)
    n._prefetch_landing(m, (25, 20))                  # the jump's target
    assert d2r_nav._PRE_STATS == [1, 0]
    assert len(d2r_nav._DF_CACHE) == made + 1
    # landed there: the step finds it worked out
    n.r = NS(player=lambda: NS(x=25.5, y=20.5))
    before = dict(looptime.COUNTS)
    n.move_toward((80.0, 50.0), "to the border")
    assert d2r_nav._PRE_STATS == [1, 1]
    assert looptime.COUNTS["path_pre"] == before.get("path_pre", 0) + 1
    assert n.got[-1][20, 25] == 0
    # the same answer as working it out then
    d2r_nav._DF_CACHE.clear()
    assert np.array_equal(n.got[-1],
                          distance_field(n._walk_grid(m, (25, 20)), (25, 20)))


def test_landing_elsewhere_works_it_out_as_before():
    fresh()
    m = a_map()
    n = nav(m, (10, 10))
    n.move_toward((80.0, 50.0), "x")
    n._prefetch_landing(m, (25, 20))
    n.r = NS(player=lambda: NS(x=26.5, y=20.5))       # one cell off
    n.move_toward((80.0, 50.0), "x")
    assert d2r_nav._PRE_STATS == [1, 0]
    assert n.got[-1][20, 26] == 0


def test_staying_in_the_level_uses_the_same_ground():
    fresh()
    m = a_map()
    n = nav(m, (10, 10))
    n.target_area = 76
    n.move_toward((20.0, 50.0), "x")
    assert n._recipe == ("stay", 76)
    n._prefetch_landing(m, (25, 20))
    n.r = NS(player=lambda: NS(x=25.5, y=20.5))
    n.move_toward((20.0, 50.0), "x")
    assert d2r_nav._PRE_STATS == [1, 1]
    # the Great Marsh side is not on that ground
    assert (n.got[-1][:, 60:] < 0).all()


def test_to_the_next_level_uses_its_ground():
    fresh()
    m = a_map()
    n = nav(m, (10, 10))
    n._recipe = ("only", 77)
    n._prefetch_landing(m, (25, 20))
    walk = n._only_levels(m, n._walk_grid(m, (25, 20)), (25, 20), 77)
    distance_field(walk, (25, 20))
    assert d2r_nav._PRE_STATS == [1, 1]


def test_none_when_path_maps_are_slow_or_turned_off():
    fresh()
    m = a_map()
    n = nav(m, (10, 10))
    n._recipe = ("plain",)
    d2r_nav._LAST_DF_SEC[0] = 0.3
    n._prefetch_landing(m, (25, 20))
    assert d2r_nav._PRE_STATS == [0, 0] and not d2r_nav._DF_CACHE
    d2r_nav._LAST_DF_SEC[0] = 0.0
    from bot import tuning
    old = tuning.get
    tuning.get = lambda k, d=None: 0 if k == "nav.prefetch_paths" else old(k, d)
    try:
        n._prefetch_landing(m, (25, 20))
    finally:
        tuning.get = old
    assert d2r_nav._PRE_STATS == [0, 0]
    # no step has set the ground yet: nothing
    n2 = nav(m, (10, 10))
    n2._prefetch_landing(m, (25, 20))
    assert d2r_nav._PRE_STATS == [0, 0]
    # off the map: nothing
    n._prefetch_landing(m, (200, 20))
    assert d2r_nav._PRE_STATS == [0, 0]


def test_the_wait_for_the_jump_does_it_first_and_waits_as_long():
    m = a_map()
    n = nav(m, (10, 10))
    slept = []
    n.sleep = lambda s: slept.append(s)
    n.interrupted = lambda: False
    calls = []
    pos = iter([(10.5, 10.5)] * 3 + [(25.5, 20.5)] * 5)

    def player():
        x, y = next(pos)
        return NS(x=x, y=y)
    n.r = NS(player=player)
    moved = n._wait_arrival(10.5, 10.5, (25.5, 20.5), True, why="x",
                            prefetch=lambda: calls.append(1))
    assert calls == [1] and moved > 10
    assert 0.0 < slept[0] <= 0.08
    # a failing one changes nothing
    pos = iter([(10.5, 10.5)] * 3 + [(25.5, 20.5)] * 5)
    n.r = NS(player=player)

    def boom():
        raise RuntimeError("x")
    assert n._wait_arrival(10.5, 10.5, (25.5, 20.5), True, prefetch=boom) > 10


def test_the_timing_line_says_how_many_were_ready():
    lap = looptime.Lap("explore")
    lap.resume()
    looptime.add("path", 0.5, 3)
    looptime.add("path_hit", 0.0, 2)
    looptime.add("path_pre", 0.0, 1)
    looptime.add("prefetch", 0.2, 1)
    lap.mark("move")
    lap.total = 31.0
    line = lap.report()
    assert "(2 from cache, 1 of them worked out during the jump)" in line
    assert "path maps ahead during jumps 0.2 s in 1 call" in line


def test_the_teleport_line_says_where_she_landed_and_what_was_used():
    import logging
    fresh()
    got = []

    class H(logging.Handler):
        def emit(self, rec):
            got.append(rec.getMessage())
    h = H()
    lg = logging.getLogger(d2r_nav.logger.name)
    lg.addHandler(h)
    try:
        n = nav(a_map(), (10, 10))
        d2r_nav._PRE_STATS[:] = [12, 9]
        for i in range(n.TELE_EVERY):
            n._note_teleport(5.0, 0.3, on_aim=i % 2 == 0)
    finally:
        lg.removeHandler(h)
    line = [g for g in got if "nav: teleport --" in g][-1]
    assert "20 casts, 20 moved her, 10 landed on the cell aimed at" in line
    assert "worked out during the jump: 12, used on landing: 9" in line
    assert d2r_nav._PRE_STATS == [0, 0]


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
