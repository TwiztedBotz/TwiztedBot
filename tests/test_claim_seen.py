"""
2026-12-19 18:51:30 MT, Izual: Tyrael gave the 2 skill points (the bot saw
them arrive and spent them at 18:52:01), but the game's quest word still
read 0x2002 (reward waiting) at the next read and 0x2001 only by 18:52:17.
The steady "reward waiting" took the claim off the record and the bot went
back to Tyrael at 18:52:03 -- a 40 s town trip for nothing. A reward the bot
saw arrive now stays collected.
"""

import os
import sys
import tempfile
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bot.planner import CharProgress                             # noqa: E402

NS = types.SimpleNamespace
KNOWN = {"izual", "hellforge", "diablo"}


def test_a_reward_seen_arriving_stays_collected():
    cp = CharProgress(difficulty=1)
    cp.mark_claimed("izual")
    cp.apply_quest_log(set(), {"izual"}, KNOWN, allow_unmark=True,
                       keep_claimed=frozenset({"izual"}))
    assert cp.is_claimed("izual")
    # without having seen it: the game's log decides, as before
    cp.apply_quest_log(set(), {"izual"}, KNOWN, allow_unmark=True)
    assert cp.is_done("izual") and not cp.is_claimed("izual")
    # the log saying not done at all still takes it off
    cp.mark_claimed("izual")
    cp.apply_quest_log(set(), set(), KNOWN, allow_unmark=True,
                       keep_claimed=frozenset({"izual"}))
    assert not cp.is_done("izual")


def test_claim_remembers_skill_points_seen_arriving():
    from bot.fsm import BotEngine
    e = BotEngine.__new__(BotEngine)
    pts = [0]

    def talk(npc):
        pts[0] = 2
        return True
    e.mem_town = NS(talk=talk)
    e.d2r = NS(player=lambda: NS(stats={5: pts[0]}))
    e._char_progress = CharProgress(difficulty=1)
    e._char_progress.mark_done("izual")
    e._progress_path = os.path.join(tempfile.mkdtemp(), "p.json")
    assert BotEngine._claim(e, NS(quest="izual", stage=None))
    assert e._char_progress.is_claimed("izual")
    assert (1, "izual") in e._claims_seen
    # a talk-only claim (no points to see) is not remembered
    e._char_progress.mark_done("shenk")
    e.mem_town = NS(talk=lambda npc: True)
    BotEngine._claim(e, NS(quest="shenk", stage=None))
    assert (1, "shenk") not in e._claims_seen


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
