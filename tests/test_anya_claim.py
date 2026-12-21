"""
2026-12-20: 612 town trips in one night, every one "collect from malah:
+10 all resistances (scroll) (talk)". Malah had already given the scroll;
the quest's last step is the talk to Anya in Harrogath, which the script did
not know about (it only happened as part of the Nihlathak script). The
game's quest log still showed the reward waiting, so the planner asked for
the claim again after every sync, and a planner claim for a scripted quest
with no stage left did nothing at all.

Also: repeat claim trips are capped per quest and game.
"""

import os
import sys
import tempfile
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bot import quests as Q                                  # noqa: E402
from bot.fsm import BotEngine                                 # noqa: E402
from bot.planner import CharProgress                          # noqa: E402

NS = types.SimpleNamespace


def _engine(cp, town, codes):
    e = BotEngine.__new__(BotEngine)
    e._char_progress = cp
    e._progress_path = os.path.join(tempfile.mkdtemp(), "p.json")
    e.mem_town = town
    e.mem_nav = NS(area=lambda: 109, _game=1)
    e._quest_inv = None

    def facts(quest):
        return Q.QuestFacts(109, set(codes), cp.quest_steps(quest))
    e._quest_facts = facts
    return e


def test_malah_and_then_anya_finish_the_quest():
    cp = CharProgress(difficulty=1)
    for step in ("found", "thaw"):
        cp.mark_step("anya", step)
    cp.mark_done("anya")
    codes = set()
    talked = []

    def talk(npc):
        talked.append(npc)
        if npc == "malah":
            codes.add(Q.ITEM_RESIST_SCROLL)
        return True
    e = _engine(cp, NS(talk=talk), codes)
    import bot.fsm as fsm_mod
    orig = fsm_mod.time.sleep
    fsm_mod.time.sleep = lambda s: None
    try:
        # the planner's claim: Malah gives the scroll -- not the end
        assert e._claim(NS(quest="anya", stage=None))
        assert talked == ["malah"]
        assert cp.quest_steps("anya") >= {"found", "thaw", "reward"}
        assert not cp.is_claimed("anya"), "the talk to Anya is still owed"
        # the scroll in the bag comes first (read: right-click)
        st = e._quest_stage("anya")
        assert st.kind == "use" and st.item == Q.ITEM_RESIST_SCROLL
        codes.clear()                       # read
        # then Anya: the script has nothing after her -> claimed
        assert e._claim(NS(quest="anya", stage=None))
        assert talked == ["malah", "anya"]
        assert cp.is_claimed("anya")
    finally:
        fsm_mod.time.sleep = orig


def test_a_planner_claim_with_no_stage_left_is_finished():
    cp = CharProgress(difficulty=1)
    cp.mark_done("anya")
    cp.mark_step("anya", "reward")
    cp.mark_step("anya", "anya_talk")
    e = _engine(cp, None, set())
    # before: _claim returned False and the planner asked again forever
    assert e._claim(NS(quest="anya", stage=None))
    assert cp.is_claimed("anya")


def test_the_game_s_quest_log_in_memory_is_primary():
    """The live quest log read from memory (d2r_quests.QUEST_LIVE_RVA) is
    the primary source: it says whether the quest is finished, the script
    only says which step would finish it."""
    import bot.fsm as fsm_mod
    orig = fsm_mod.time.sleep
    fsm_mod.time.sleep = lambda s: None
    try:
        # memory says done: collected, no town talk at all
        cp = CharProgress(difficulty=1)
        cp.mark_done("anya")
        cp.mark_step("anya", "reward")
        talked = []
        e = _engine(cp, NS(talk=lambda npc: talked.append(npc) or True), set())
        e._quest_memory_state = lambda q: "done"
        assert e._claim(NS(quest="anya", stage=None))
        assert talked == [] and cp.is_claimed("anya")

        # memory says the reward is still waiting: a talk to Anya that
        # did not finish it does not mark it collected
        cp = CharProgress(difficulty=1)
        cp.mark_done("anya")
        for step in ("found", "thaw", "reward"):
            cp.mark_step("anya", step)
        state = ["waiting"]
        e = _engine(cp, NS(talk=lambda npc: True), set())
        e._quest_memory_state = lambda q: state[0]
        assert e._claim(NS(quest="anya", stage=None))     # talks to anya
        assert cp.quest_steps("anya") >= {"anya_talk"}
        assert cp.is_done("anya") and not cp.is_claimed("anya")
        # the script has no step left now; the log still says waiting:
        # nothing is claimed, _claim reports it could not finish
        assert not e._claim(NS(quest="anya", stage=None))
        assert not cp.is_claimed("anya")

        # the log flips to done: now it is collected
        state[0] = "done"
        assert e._claim(NS(quest="anya", stage=None))
        assert cp.is_claimed("anya")
    finally:
        fsm_mod.time.sleep = orig


def test_script_says_done_but_memory_says_waiting_is_set_aside():
    cp = CharProgress(difficulty=1)
    cp.mark_done("anya")
    e = _engine(cp, None, set())
    e._quest_stage = lambda quest: None
    e._quest_memory_state = lambda q: "waiting"
    e._last_objective = None
    nav = NS(cleared=set(), visited={})
    out = e._scripted_objective(NS(quest="anya", kind="quest"), nav)
    assert out == "done"
    assert not cp.is_claimed("anya")
    assert "anya" in e._snoozed_now()


def test_claim_trips_are_capped_per_game():
    e = BotEngine.__new__(BotEngine)
    e.mem_nav = NS(_game=11)
    for _ in range(BotEngine.CLAIM_TRIES_PER_GAME):
        assert not e._claim_exhausted("anya")
        e._claim_tried("anya")
    assert e._claim_exhausted("anya")
    assert "anya" in e._snoozed_now()
    # another quest has its own tries
    assert not e._claim_exhausted("shenk")
    # a new game starts the count over
    e.mem_nav = NS(_game=12)
    assert not e._claim_exhausted("anya")


if __name__ == "__main__":
    from tests._selfrun import run
    raise SystemExit(run(globals()))
