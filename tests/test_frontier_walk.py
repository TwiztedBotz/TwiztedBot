"""
A border goal cut off on the loaded ground (d2r_nav._toward_frontier).
Live 2026-12-13 23:12-23:15, Spider Forest: the reachable spot nearest the
Great Marsh border points was a dead-end corner; the bot stood in it until
it gave up every border point and room ("no closer in 4 tries").
"""

import os
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np                                                   # noqa
from bot.memory.d2r_map import LocalMap                              # noqa
from bot.memory.d2r_nav import MemNavigator, distance_field          # noqa

NS = types.SimpleNamespace


def corner_map():
    """80x80: open ground rows 20-39 x cols 10-29 (Spider Forest, 76),
    a corridor east at rows 24-26 into ground not loaded (cols 32+); the
    rest is loaded and solid. The character stands in the north-west
    corner of the open ground; the goal is north-west, behind solid
    ground."""
    level = np.full((80, 80), 76, dtype=np.int16)   # solid below row 40
    level[:, 32:] = -1
    walk = np.zeros((80, 80), dtype=bool)
    walk[20:40, 10:30] = True
    walk[24:27, 30:32] = True
    return LocalMap(0, 0, walk, level, [])


def nav():
    n = MemNavigator.__new__(MemNavigator)
    n._area, n._game, n.heat, n.stuck = 76, 1, {}, 0
    n.chosen = []
    n._follow = lambda m, p, walk, dist, goal, why: n.chosen.append(goal) \
        or NS(moved=True)
    return n


def run(n, frontier):
    m = corner_map()
    p = NS(x=12.5, y=21.5)
    walk = m.walk
    dist = distance_field(walk, (12, 21))
    if frontier:
        with n._frontier_walk():
            n._toward(m, p, walk, dist, (2.0, 2.0), "to the border")
    else:
        n._toward(m, p, walk, dist, (2.0, 2.0), "to the border")
    return n.chosen[-1]


def test_without_it_standing_in_the_corner_is_blocked_not_a_click():
    # the corner is where the character stands: no click (2026-12-14
    # 09:26-09:31 MT, River of Flame: clicks 1-2 units away, 4.5 min)
    n = nav()
    m = corner_map()
    dist = distance_field(m.walk, (12, 21))
    res = n._toward(m, NS(x=12.5, y=21.5), m.walk, dist, (2.0, 2.0),
                    "to the border")
    assert n.chosen == [] and res.status == "blocked" and not res.moved


def test_a_closest_point_further_away_is_still_walked_to():
    n = nav()
    m = corner_map()
    dist = distance_field(m.walk, (25, 35))
    n._toward(m, NS(x=25.5, y=35.5), m.walk, dist, (2.0, 2.0), "x")
    x, y = n.chosen[-1]
    assert x <= 12 and y <= 21                 # walks to the corner


def test_a_cut_off_goal_heads_for_unloaded_ground():
    n = nav()
    x, y = run(n, frontier=True)
    assert x >= 27 and 21 <= y <= 29, (x, y)   # the way east, not the corner
    assert n._frontier_used and not n._prefer_frontier


def test_a_reachable_goal_is_walked_to_directly():
    n = nav()
    m = corner_map()
    dist = distance_field(m.walk, (12, 21))
    with n._frontier_walk():
        n._toward(m, NS(x=12.5, y=21.5), m.walk, dist, (20.5, 30.5), "x")
    assert n.chosen[-1] == (20, 30) and not n._frontier_used


if __name__ == "__main__":
    from tests._selfrun import run as selfrun
    raise SystemExit(selfrun(globals()))
