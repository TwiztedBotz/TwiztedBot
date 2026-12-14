"""
2026-12-14 (MT): the saved links had River of Flame -> Chaos Sanctuary as
"warp" but Chaos Sanctuary -> River of Flame as "walk" (the character walked
across at 09:40). At 10:32 the bot looked for an entrance tile in River of
Flame that does not exist, picking the same unreachable room on every call.
"""

import os
import sys
import types
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bot.memory import d2r_nav                                   # noqa: E402
from bot.memory.d2r_nav import (MemNavigator, NavResult,         # noqa: E402
                                ROOM_FAIL_LIMIT, links_of, route_hop)

NS = types.SimpleNamespace


def _with_links(mem):
    saved = (dict(d2r_nav._mem_links), d2r_nav._links_loaded)
    d2r_nav._mem_links.clear()
    d2r_nav._mem_links.update(mem)
    d2r_nav._links_loaded = True
    return saved


def _restore(saved):
    d2r_nav._mem_links.clear()
    d2r_nav._mem_links.update(saved[0])
    d2r_nav._links_loaded = saved[1]


def test_walk_read_from_either_side_wins():
    saved = _with_links({107: {106: "warp", 108: "warp"},
                         108: {107: "walk"},
                         106: {107: "warp"}})
    try:
        kinds = {b: k for b, k, _s in links_of(107)}
        assert kinds[108] == "walk" and kinds[106] == "warp", kinds
        assert route_hop(107, 108) == (108, "walk")
    finally:
        _restore(saved)


def test_warp_both_sides_stays_warp():
    saved = _with_links({106: {107: "warp"}, 107: {106: "warp"}})
    try:
        assert route_hop(106, 107) == (107, "warp")
    finally:
        _restore(saved)


def test_the_entrance_sweep_gives_up_on_rooms_it_cannot_reach():
    n = MemNavigator.__new__(MemNavigator)
    rooms = [NS(addr=1, center=(10.0, 10.0)), NS(addr=2, center=(40.0, 40.0))]
    n.room_fail = Counter()
    n.visited = {}
    n.warp_dest, n._guessed, n._warp_tries = {}, set(), Counter()
    n.area = lambda: 107
    n.r = NS(player=lambda: NS(x=0.0, y=0.0), warps=lambda: [])
    n._object_entrance = lambda target, p: None
    n.warp_rooms = lambda target: []
    n._sweep_todo = lambda here, p: list(rooms)
    n.maps = NS(level_addr=lambda: 1, level_rooms=lambda lvl: list(rooms))
    goals = []

    def move_toward(goal, why=""):
        goals.append(goal)
        return NavResult("blocked", moved=False, detail="here")
    n.move_toward = move_toward
    real = d2r_nav.entrance_object_classes
    d2r_nav.entrance_object_classes = lambda here, target: None
    try:
        for _ in range(ROOM_FAIL_LIMIT * 2 + 1):
            res = n.warp_step(108)
    finally:
        d2r_nav.entrance_object_classes = real
    assert goals[:ROOM_FAIL_LIMIT] == [(10.0, 10.0)] * ROOM_FAIL_LIMIT
    assert goals[ROOM_FAIL_LIMIT:] == [(40.0, 40.0)] * ROOM_FAIL_LIMIT
    assert res.status == "blocked" and "not found" in res.detail
    assert n.room_fail[1] == 0 and n.room_fail[2] == 0   # searched again


if __name__ == "__main__":
    from tests._selfrun import run
    raise SystemExit(run(globals()))
