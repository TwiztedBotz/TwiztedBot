"""
Leaving a town by the contact crossed at before, one contact at a time
(2026-12-19 14:16 ET Kurast Docks; user: "the bot is now doing its weird town
exploration thing, this was an issue for the bot the first time in Kurast
Docks in normal also").

The first pick, 5180,5000, was where all 28 earlier crossings into the
Spider Forest had been (top edge, ~45% along). Five seconds later another
contact was nearer as the crow flies and the bot switched -- 5220, 5260,
5300 -- never getting across.
"""

import os
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from bot.memory.d2r_nav import NavResult                          # noqa: E402
from test_arcane_portal import cellar                             # noqa: E402

DOCKS, FOREST = 75, 76
# contacts along the top edge of a 400-wide town (x 5000..5400)
CONTACTS = [(float(x), 5000.0, 0.0, -1.0) for x in range(5100, 5400, 40)]


class Stats:
    def __init__(self, fracs):
        self.data = {f"{DOCKS}>{FOREST}": {"edges": {"top": len(fracs)},
                                           "fracs": fracs}}

    def ranked(self, a, b):
        row = self.data.get(f"{a}>{b}")
        return list(row["edges"].items()) if row else []


def docks(player_x, fracs):
    nav, p = cellar()
    nav.here = DOCKS
    nav._game = 1
    p.x, p.y = player_x, 5100.0
    nav.maps.level_rect = lambda lvl: (5000.0, 5000.0, 400.0, 300.0)
    nav._bstats = Stats(fracs)
    # nearest first, as walk_exits gives them
    nav.walk_exits = lambda target: sorted(
        CONTACTS, key=lambda c: abs(c[0] - p.x) + abs(c[1] - p.y))
    nav.far_dist = lambda goal: abs(goal[0] - p.x) + abs(goal[1] - p.y)
    goals = []

    def move_far(goal, why=""):
        # going round toward where the ground runs on: east, as on 12-19
        goals.append(goal)
        p.x += 15.0
        nav._frontier_used = True
        return NavResult("moved", True)
    nav.move_far = move_far
    return nav, p, goals


def test_the_contact_crossed_at_before_is_tried_first_and_kept():
    nav, p, goals = docks(5300.0, [0.447] * 28)
    for _ in range(6):
        nav._walk_to_exits(None, p, None, None, DOCKS, FOREST)
    # 0.447 of 400 from 5000 = 5179: the 5180 contact, every time
    assert set(goals) == {(5180.0, 5000.0)}, goals


def test_without_crossings_the_nearest_is_kept_too():
    nav, p, goals = docks(5260.0, [])
    nav._bstats = Stats([])
    nav._bstats.data = {}
    for _ in range(6):
        nav._walk_to_exits(None, p, None, None, DOCKS, FOREST)
    assert len(set(goals)) == 1


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
