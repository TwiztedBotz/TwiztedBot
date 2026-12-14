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


def test_where_two_rooms_meet():
    """2026-12-13 22:18 live: from the room rectangles in memory, Kurast
    Docks meets Spider Forest at 8 places along its north edge; the 4th
    tried (5140,5000) crossed."""
    from bot.memory.d2r_map import RoomRect
    from bot.memory.d2r_nav import contact
    a = RoomRect(1, 75, 5000, 5000, 40, 40)
    assert contact(a, RoomRect(2, 76, 5040, 5010, 40, 40)) == \
        (5040, 5025.0, 1.0, 0.0)                     # east edge
    assert contact(a, RoomRect(3, 76, 4960, 4990, 40, 30)) == \
        (5000, 5010.0, -1.0, 0.0)                    # west edge
    assert contact(a, RoomRect(4, 76, 5010, 4960, 20, 40)) == \
        (5020.0, 5000, 0.0, -1.0)                    # north edge
    assert contact(a, RoomRect(5, 76, 5040, 5040, 40, 40)) is None  # corner
    assert contact(a, RoomRect(6, 76, 5100, 5000, 40, 40)) is None  # apart


def test_the_next_level_is_looked_for_along_the_edge_first():
    """2026-12-13 22:19 Spider Forest: the next level not built yet; the
    sweep went through all 192 rooms nearest first. A border can only be
    on the edge of the level's rectangle, and not on the side that meets
    Kurast Docks."""
    from bot.memory.d2r_map import RoomRect
    n = MemNavigator.__new__(MemNavigator)
    rooms = [RoomRect(1, 76, 0, 0, 40, 40),       # NW corner (edge)
             RoomRect(2, 76, 40, 40, 40, 40),     # middle
             RoomRect(3, 76, 80, 80, 40, 40),     # SE corner, meets Docks
             RoomRect(4, 76, 80, 0, 40, 40)]      # NE corner (edge)
    near = {3: [99]}
    n.maps = NS(level_rect=lambda lvl: (0, 0, 120, 120),
                _near_room2=lambda a: near.get(a, []),
                _room2_level=lambda r2: 7 if r2 == 99 else None,
                level_no=lambda lv: 75 if lv == 7 else 76)
    edge = n._edge_rooms(1, rooms, 76)
    assert [r.addr for r in edge] == [1, 4], [r.addr for r in edge]


def test_the_next_click_goes_out_while_still_walking():
    """User 2026-12-13: "The clicking to move is super jagged while
    exploring, slow and clunky" -- each step waited until within 4.5 of its
    point, so the character stopped every 18 units."""
    import time as _t
    n = MemNavigator.__new__(MemNavigator)
    pos = [0.0, 0.0]
    t0 = _t.monotonic()

    def player():                          # walks east, 10 units a second
        pos[0] = min(18.0, (_t.monotonic() - t0) * 10.0)
        return NS(x=pos[0], y=0.0)
    n.r = NS(player=player)
    n.sleep = _t.sleep
    n.interrupted = lambda: False
    n._has_close_hostile = lambda max_dist=6.5: False
    moved = n._wait_arrival(0.0, 0.0, (18.0, 0.0), False, why="explore")
    took = _t.monotonic() - t0
    assert 9.0 <= moved <= 12.5, moved     # 40% of 18 left: ~10.8 walked
    assert took < 1.4, took                # not the whole 1.8 s to arrive


if __name__ == "__main__":
    from tests._selfrun import run as _run
    raise SystemExit(_run(globals()))
