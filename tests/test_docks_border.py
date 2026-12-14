"""
Walking to a border room the long way round.

Live 2026-12-13 21:10, Kurast Docks: both rooms bordering Spider Forest
were given up -- "no closer in 4 tries" -- because the way there goes
round the water first and the straight-line distance grows on the way.
Now the walk follows the chain of rooms and counts progress along it.
"""

import os
import sys
import types
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np                                            # noqa: E402

from bot.memory.d2r_nav import MemNavigator, NavResult        # noqa: E402

NS = types.SimpleNamespace


def nav(chain_len, far, pos):
    n = MemNavigator.__new__(MemNavigator)
    n.visited, n.room_fail, n.stuck = {}, defaultdict(int), 0
    n.r = NS(player=lambda: NS(x=pos[0], y=pos[1]))
    n._mark_visited = lambda *a, **k: None
    n._room_chain_len = lambda goal: chain_len
    n.far_dist = lambda goal: far[0]
    n.calls = []

    def move_far(goal, why=""):
        n.calls.append("far")
        pos[0] += 10.0                   # away from the room, round the water
        far[0] -= 15.0                   # but closer along the rooms
        return NavResult("moving", True)

    def toward(m, p, walk, dist, goal, why=""):
        n.calls.append("straight")
        pos[0] += 10.0
        return NavResult("moving", True)
    n.move_far, n._toward = move_far, toward
    return n


def room(addr, x, y):
    return NS(addr=addr, center=(x, y))


def run(n, target, times):
    m = NS(cell=lambda x, y: None)
    walk = dist = np.zeros((2, 2))
    for _ in range(times):
        n._walk_to_rooms(m, n.r.player(), walk, dist, (0, 0), 75, [target],
                         "to Spider Forest border")


def test_the_long_way_round_is_not_given_up():
    pos, far = [5267.0, 5030.0], [400.0]
    n = nav(5, far, pos)
    target = room(1, 5220.0, 5020.0)
    run(n, target, 6)
    assert n.calls == ["far"] * 6, n.calls
    assert n.room_fail[1] == 0                # progress along the chain


def test_without_a_chain_it_is_the_straight_walk_as_before():
    pos, far = [5267.0, 5030.0], [None]
    n = nav(0, far, pos)
    target = room(2, 5220.0, 5020.0)
    run(n, target, 5)
    assert n.calls and set(n.calls) == {"straight"}
    assert n.room_fail[2] >= 6                # no closer: given up, as before


if __name__ == "__main__":
    from tests._selfrun import run as _run
    raise SystemExit(_run(globals()))
