"""
Both deaths on 2026-12-14 came 1-2 s after "nav: stuck -- side-step":
10:43:27 MT, then "FIGHT: 19 monsters 1 away" and 51.6 -> 15.3% life in
that second; 04:16:20 MT, then 57.4 -> 23.2%. The side-step picked any
walkable spot 5-14 cells away. It now keeps 10 units from live hostiles.
"""

import math
import os
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np                                                   # noqa
from bot.memory.d2r_map import LocalMap                              # noqa
from bot.memory.d2r_nav import MemNavigator                          # noqa

NS = types.SimpleNamespace


def _nav(mons):
    n = MemNavigator.__new__(MemNavigator)
    import random
    n._rng = random.Random(3)
    n.clicks = []
    n.r = NS(hostiles=lambda max_dist=40.0: [NS(x=x, y=y) for x, y in mons],
             world_to_screen=lambda wx, wy, px, py: (wx, wy))
    n._avoid_portal_click = lambda sx, sy, p, why: (sx, sy)
    n.input = NS(click=lambda x, y, button="left": n.clicks.append((x, y)))
    n._wait_arrival = lambda *a, **k: 0.0
    return n


def _open_map():
    walk = np.ones((80, 80), dtype=bool)
    level = np.full((80, 80), 108, dtype=np.int16)
    return LocalMap(0, 0, walk, level, [])


def test_the_side_step_keeps_clear_of_the_pack():
    pack = [(45.0 + dx, 40.0 + dy) for dx in (-2, 0, 2) for dy in (-2, 0, 2)]
    for seed in range(20):
        n = _nav(pack)
        import random
        n._rng = random.Random(seed)
        n._jiggle(_open_map(), NS(x=40.5, y=40.5))
        (x, y), = n.clicks
        assert min(math.hypot(x - a, y - b) for a, b in pack) >= 10.0


def test_no_side_step_when_every_spot_is_closer_to_them():
    # monsters every 5 units all round: the nearest is 5 from the character
    # and at most 3.6 from any spot a side-step could reach
    grid = [(40.5 + 5 * i, 40.5 + 5 * j) for i in range(-6, 7)
            for j in range(-6, 7) if (i, j) != (0, 0)]
    n = _nav(grid)
    n._jiggle(_open_map(), NS(x=40.5, y=40.5))
    assert n.clicks == []


def test_with_one_beside_it_the_least_crowded_spot_is_taken():
    ring = [(40.5 + 6 * math.cos(a), 40.5 + 6 * math.sin(a))
            for a in np.linspace(0, 2 * math.pi, 16, endpoint=False)]
    ring += [(40.5 + 13 * math.cos(a), 40.5 + 13 * math.sin(a))
             for a in np.linspace(0, 2 * math.pi, 24, endpoint=False)]
    mons = ring + [(40.5, 41.5)]          # one right beside the character
    n = _nav(mons)
    n._jiggle(_open_map(), NS(x=40.5, y=40.5))
    (x, y), = n.clicks
    assert min(math.hypot(x - a, y - b) for a, b in mons) > 1.0


def test_with_no_monsters_it_steps_as_before():
    n = _nav([])
    n._jiggle(_open_map(), NS(x=40.5, y=40.5))
    assert len(n.clicks) == 1


if __name__ == "__main__":
    from tests._selfrun import run
    raise SystemExit(run(globals()))
