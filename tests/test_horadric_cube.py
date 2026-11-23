"""The Horadric Cube as its own early Act 2 quest (bot/quests.py,
bot/planner.py).

User, 2026-11-23: "we didnt capture the cube quest in the halls of the dead
for normal difficulty". The cube was only a step of the Horadric Staff
(level 20), so at level 16 the bot farmed Ancient Tunnels and never went
to Halls of the Dead 3.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bot.fsm import BotEngine                                        # noqa
from bot.planner import CharProgress, Progression, next_objective     # noqa
from bot.quests import (HALLS_OF_DEAD_3, OBJ_CUBE_CHEST, QuestFacts,  # noqa
                        horadric_cube_stage, horadric_staff_stage,
                        stage_for)

ACT1 = ["den_of_evil", "blood_raven", "cain", "countess",
        "tools_of_the_trade", "andariel"]


def facts(codes=(), steps=(), area=40):
    return QuestFacts(area, set(codes), set(steps))


def test_cube_stage_is_the_chest_in_halls_of_the_dead_3():
    s = stage_for("horadric_cube", facts())
    assert s.name == "cube" and s.area == HALLS_OF_DEAD_3 == 60
    assert s.kind == "object" and s.objects == (OBJ_CUBE_CHEST,)
    assert s.loot and s.item == "box"


def test_cube_quest_is_done_once_the_cube_is_owned():
    assert horadric_cube_stage(facts(["box"])) is None   # bag or stash
    assert horadric_cube_stage(facts(["hst"])) is None   # staff made in it
    assert horadric_cube_stage(facts(steps=["cube"])) is None


def test_staff_still_fetches_the_cube_if_it_is_missing():
    s = horadric_staff_stage(facts(["vip"]))
    assert s.name == "cube"
    assert horadric_staff_stage(facts(["box"])).name == "staff"


def test_cube_comes_first_in_act2_and_the_staff_needs_it():
    prog = Progression()
    keys = [q.key for q in prog.quests]
    assert keys.index("andariel") < keys.index("horadric_cube") \
        < keys.index("radament")
    d = {q.key: q for q in prog.quests}
    assert "horadric_cube" in d["horadric_staff"].requires
    assert d["horadric_cube"].act == 2 and d["horadric_cube"].area == 60
    assert "horadric_cube" in BotEngine.QUESTS_POSSIBLE


def test_after_andariel_the_bot_goes_for_the_cube_not_ancient_tunnels():
    # Sparky, 2026-11-23 09:23-09:36: Act 1 done, level 15-16
    prog = Progression()
    cp = CharProgress()
    for k in ACT1:
        cp.mark_claimed(k)
    can = set(BotEngine.QUESTS_POSSIBLE)
    for level in (15, 16):
        o = next_objective(level, prog, cp, can_do=can)
        assert o.quest == "horadric_cube" and o.area == 60, o.describe()
    o = next_objective(14, prog, cp, can_do=can)
    assert o.quest != "horadric_cube"                # levels first
    cp.mark_claimed("horadric_cube")
    o = next_objective(16, prog, cp, can_do=can)
    assert o.quest != "horadric_cube"
