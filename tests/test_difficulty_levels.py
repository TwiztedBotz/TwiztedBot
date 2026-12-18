"""
User, 2026-12-17: "lower the lvl requirements for the difficulties, I was
able to complete act 1 nm with sparky before the bot had finished leveling
enough to clear the den of evil". Sparky cleared Nightmare Andariel at about
37 (monster level 43) while the planner asked 45 for the Den of Evil and 50
for Andariel. Nightmare and Hell quest levels are now the area's monster
level minus 6, never under the Normal level.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bot.area_levels import area_level                           # noqa: E402
from bot.planner import (DEFAULT_QUESTS, HIGHER_DIFF_GAP,          # noqa: E402
                         CharProgress, Progression, next_objective)


def test_higher_difficulty_levels_follow_the_area():
    for q in DEFAULT_QUESTS:
        for diff, name in ((1, "nightmare"), (2, "hell")):
            want = max(q.level["normal"],
                       area_level(q.area, diff) - HIGHER_DIFF_GAP)
            assert q.level[name] == want, (q.key, name, q.level[name], want)


def test_moving_up_a_difficulty():
    prog = Progression()
    assert prog.level_for_nightmare == area_level(2, 1) - HIGHER_DIFF_GAP
    assert prog.level_for_hell == area_level(2, 2) - HIGHER_DIFF_GAP


def test_nightmare_act_1_at_sparkys_levels():
    prog = Progression()
    cp = CharProgress()
    cp.difficulty = 1
    o = next_objective(28, prog, cp, area_gap=4)
    assert o.kind == "farm" and "den_of_evil at level 30" in o.describe()
    assert next_objective(30, prog, cp, area_gap=4).quest == "den_of_evil"
    for q in ("den_of_evil", "blood_raven", "cain", "countess",
              "tools_of_the_trade"):
        cp.mark_claimed(q)
    assert next_objective(37, prog, cp, area_gap=4).quest == "andariel"


if __name__ == "__main__":
    from tests._selfrun import run
    raise SystemExit(run(globals()))
