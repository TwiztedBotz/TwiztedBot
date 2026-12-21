"""
User, 2026-12-17: "lower the lvl requirements for the difficulties, I was
able to complete act 1 nm with sparky before the bot had finished leveling
enough to clear the den of evil". Sparky cleared Nightmare Andariel at about
37 (monster level 43) while the planner asked 45 for the Den of Evil and 50
for Andariel. Nightmare and Hell quest levels became the area's monster
level minus 6, never under the Normal level.

User, 2026-12-20: "in hell, Sparky would have to farm the pit to lvl up
enough to complete the den of evil, except the pit is a higher level area.
if you follow the quest line you should be high enough level to complete
the next one in order once you finish the previous one." The area rule is
now capped along the quest line at one level per quest from the entry
level of the difficulty (Nightmare 30, Hell 61): a quest done in order
never waits for a level only a harder area could give.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bot.area_levels import area_level                           # noqa: E402
from bot.planner import (DEFAULT_FARM, DEFAULT_QUESTS,             # noqa: E402
                         HIGHER_DIFF_GAP, FarmRule, CharProgress,
                         Progression, next_objective, pick_farm_area)


def test_higher_difficulty_levels_follow_the_area_and_the_quest_line():
    entry = {"nightmare": 30, "hell": 61}
    for q_index, q in enumerate(DEFAULT_QUESTS):
        for diff, name in ((1, "nightmare"), (2, "hell")):
            area_rule = max(q.level["normal"],
                            area_level(q.area, diff) - HIGHER_DIFF_GAP)
            want = min(area_rule, entry[name] + q_index)
            assert q.level[name] == want, (q.key, name, q.level[name], want)
            # following the line: one level per quest is always enough
            assert q.level[name] <= entry[name] + q_index


def test_hell_act_one_starts_at_hell_entry_level():
    prog = Progression()
    cp = CharProgress()
    cp.difficulty = 2
    want = next(q for q in prog.quests if q.key == "den_of_evil")
    assert want.level["hell"] <= prog.level_for_hell + 0   # due on arrival
    # level 68 (out of Nightmare): the Den of Evil is due, not a farm
    o = next_objective(68, prog, cp, area_gap=4)
    assert o.kind == "quest" and o.quest == "den_of_evil", o.describe()


def test_hell_farm_rules_are_not_above_the_character():
    """The default Hell table sent level 61-72 to the Pit (85)."""
    prog = Progression()
    for level in (68, 75, 80, 84, 88, 95):
        for area in (pick_farm_area(prog.farm, 2, level),
                     pick_farm_area(prog.farm, 2, level, max_act=1)):
            alvl = area_level(area, 2)
            assert alvl is not None and alvl <= level + HIGHER_DIFF_GAP, \
                (level, area, alvl)
    # the Setup tab's farm area from another difficulty is left alone when
    # it is above the character here (Tower Cellar 5 is 79 in Hell)
    cp = CharProgress()
    cp.difficulty = 2
    o = next_objective(68, prog, cp, priority="farming", farm_area=25)
    assert o.area != 25 and area_level(o.area, 2) <= 68 + HIGHER_DIFF_GAP, o
    o = next_objective(75, prog, cp, priority="farming", farm_area=25)
    assert o.area == 25, o
    assert isinstance(DEFAULT_FARM[0], FarmRule)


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
