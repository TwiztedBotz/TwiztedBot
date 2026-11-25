"""The Horadric Staff after it is made (2026-11-24 13:13-13:15 live).

Three misses at the Tainted Sun altar counted as failures, then the amulet
came up and the staff was made -- but the planner still had horadric_staff
as "gave up". And once the staff is made, the Orifice in the true Tal
Rasha's Tomb must wait for the Summoner: his portal leads to the Canyon of
the Magi, where the tombs are.
"""

import os as _os  # noqa: E402
import sys as _sys  # noqa: E402
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))

from bot.planner import CharProgress, Progression, next_objective

ACT2_BEFORE = ["den_of_evil", "blood_raven", "cain", "countess",
               "tools_of_the_trade", "andariel", "horadric_cube", "radament",
               "tainted_sun"]


def sparky(steps=("combine",), failed=0, done=()):
    cp = CharProgress()
    for q in ACT2_BEFORE + list(done):
        cp.mark_claimed(q)
    for s in steps:
        cp.mark_step("horadric_staff", s)
    if failed:
        cp.failed[cp.key("horadric_staff")] = failed
    return cp


def objective(cp, level):
    return next_objective(level, Progression(), cp)


def test_a_step_done_clears_earlier_failures():
    cp = sparky(steps=())
    cp.failed[cp.key("horadric_staff")] = 3
    cp.mark_step("horadric_staff", "combine")
    assert cp.key("horadric_staff") not in cp.failed


def test_a_step_already_done_does_not_clear_them():
    cp = sparky(steps=("combine",))
    cp.failed[cp.key("horadric_staff")] = 2
    cp.mark_step("horadric_staff", "combine")
    assert cp.failed[cp.key("horadric_staff")] == 2


def test_staff_made_waits_for_the_summoner():
    o = objective(sparky(), 20)
    assert o.quest != "horadric_staff"
    assert "horadric_staff (needs summoner)" in o.reason
    o = objective(sparky(), 21)
    assert o.quest == "arcane_sanctuary"


def test_after_the_summoner_the_orifice_comes_before_duriel():
    o = objective(sparky(done=("arcane_sanctuary", "summoner")), 22)
    assert o.quest == "horadric_staff"


def test_staff_not_yet_made_is_not_held_back():
    o = objective(sparky(steps=()), 20)
    assert o.quest == "horadric_staff"


# ---- the Journal waits for the Summoner (2026-11-24 16:55) ---------------

def test_journal_waits_for_the_summoner_and_is_not_a_stone_puzzle():
    import types
    from bot.fsm import BotEngine
    from bot.quests import QuestFacts, arcane_sanctuary_stage
    stage = arcane_sanctuary_stage(QuestFacts(area=74))
    assert stage.name == "journal" and stage.boss_first == (250,)
    e = BotEngine.__new__(BotEngine)
    moves = []
    e.mem_nav = types.SimpleNamespace(
        _game=1, move_toward=lambda g, why="": moves.append(g))
    boss = types.SimpleNamespace(cls=250, x=60.0, y=0.0)
    e.d2r = types.SimpleNamespace(hostiles=lambda max_dist=80.0: [boss])
    p = types.SimpleNamespace(x=0.0, y=0.0)
    assert e._quest_boss_first("arcane_sanctuary", stage, p) is True
    assert moves == [(60.0, 0.0)]
    e.d2r = types.SimpleNamespace(hostiles=lambda max_dist=80.0: [])
    assert e._quest_boss_first("arcane_sanctuary", stage, p) is False


if __name__ == "__main__":
    from tests._selfrun import run
    raise SystemExit(run(globals()))
