"""Objective priority override (Setup tab): auto / questing / leveling /
farming."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bot.planner import CharProgress, Progression, next_objective  # noqa

CAN = {"den_of_evil", "claim:den_of_evil", "countess", "andariel"}


def fresh():
    cp = CharProgress()
    return cp


def test_auto_is_unchanged():
    o = next_objective(5, Progression(), fresh(), can_do=CAN)
    assert o.kind == "quest" and o.quest == "den_of_evil"
    o = next_objective(4, Progression(), fresh(), can_do=CAN)
    assert o.kind == "farm"


def test_questing_takes_quests_a_little_early():
    o = next_objective(2, Progression(), fresh(), can_do=CAN,
                       priority="questing")
    assert o.kind == "quest" and o.quest == "den_of_evil"   # due at 5
    o = next_objective(1, Progression(), fresh(), can_do=CAN,
                       priority="questing")
    assert o.kind == "farm"                                  # 4 levels early


def test_leveling_skips_side_quests_keeps_bosses():
    o = next_objective(7, Progression(), fresh(), can_do=CAN,
                       priority="leveling")
    assert o.kind == "farm" and "leveling" in o.reason
    cp = fresh()
    o = next_objective(16, Progression(), cp, can_do=CAN,
                       priority="leveling")
    assert o.kind == "boss" and o.quest == "andariel"


def test_farming_stays_put_but_collects_rewards():
    cp = fresh()
    o = next_objective(12, Progression(), cp, can_do=CAN,
                       priority="farming", farm_area=25)
    assert o.kind == "farm" and o.area == 25
    cp.mark_done("den_of_evil")
    o = next_objective(12, Progression(), cp, can_do=CAN,
                       priority="farming", farm_area=25)
    assert o.kind == "claim" and o.quest == "den_of_evil"
    o = next_objective(7, Progression(), fresh(), can_do=CAN,
                       priority="farming")
    assert o.kind == "farm" and o.area == 4                 # level rule


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
