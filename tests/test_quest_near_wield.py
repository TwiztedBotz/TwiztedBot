"""
2026-12-19 20:08:09-20:08:19 ET, Travincal: the "within reach during the
fight" path clicked the Compelling Orb 9 times without Khalim's Will in
hand -- nothing happened. The full quest step then took the Will in hand
and broke the orb with the first click (20:08:26-20:08:30). A stage that
needs an item in hand (or in a slot, or a text box closed) is left to the
full step.
"""

import os
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bot.fsm import BotEngine                                        # noqa
from bot.quests import Stage                                         # noqa

NS = types.SimpleNamespace


def engine(stage):
    e = BotEngine.__new__(BotEngine)
    e.objective = NS(kind="quest", quest="khalims_will")
    e.mem_nav = NS(area=lambda: stage.area)
    clicks = []
    orb = NS(cls=stage.objects[0], x=5456.0, y=1171.0, mode=0, id=1)
    e.mem_objects = NS(find=lambda classes: [orb],
                       operate_once=lambda o, up, wait=1.0:
                       clicks.append(up) or True)
    e.d2r = NS(player=lambda: NS(x=5460.0, y=1174.0))
    e.state_data = NS(hp_pct=100.0)
    e._quest_stage = lambda q: stage
    e._quest_used = lambda q, s, o: None
    return e, clicks


def test_the_orb_is_not_clicked_without_the_will_in_hand():
    orb = Stage("orb", 83, "object", (404,), wield="qf2",
                note="smash the Compelling Orb with Khalim's Will")
    e, clicks = engine(orb)
    assert e._quest_near() is False and clicks == []


def test_an_ordinary_object_is_still_used_in_a_fight():
    tome = Stage("tome", 94, "object", (193,), loot=True, item="bbb",
                 note="Lam Esen's Tome")
    e, clicks = engine(tome)
    assert e._quest_near() is True and clicks


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
