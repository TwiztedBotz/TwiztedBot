"""
Quest failures saved by an earlier session are cleared when a new session
loads the character's progress; within a session, 3 still means give up.

2026-12-13: the Golden Bird stayed skipped after the Alkor fix -- its 3
failures (from the old code) were saved in progress_Sparky.json -- until
"Mark not done" was pressed on the Setup tab, twice.
"""

import os
import sys
import tempfile
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bot.planner import CharProgress, Progression, next_objective  # noqa

NS = types.SimpleNamespace


def _engine():
    from bot.fsm import BotEngine
    e = BotEngine.__new__(BotEngine)
    e.character = NS(name="Sparky", level=25, quest_points=2)
    e.cfg = NS(quest_choice="auto")
    e.d2r = None
    e.mem_nav = NS(area=lambda: 75)
    e._difficulty_index = lambda: 0
    e._mem_quest_log = lambda d: None
    e._cain_in_town = lambda: False
    e._progression = Progression()
    return e


def test_a_new_session_tries_failed_quests_again():
    old = os.getcwd()
    os.chdir(tempfile.mkdtemp())
    try:
        cp = CharProgress()
        cp.failed = {"normal:golden_bird": 3}
        cp.steps = {"normal:golden_bird": ["meshif"]}
        cp.save("progress_Sparky.json")
        e = _engine()
        got = e._progress()
        assert got.failed == {}, got.failed
        assert got.quest_steps("golden_bird") == {"meshif"}   # steps kept
        assert CharProgress.load("progress_Sparky.json").failed == {}
        # within the session: a new failure stays
        got.failed["normal:golden_bird"] = 3
        assert e._progress().failed == {"normal:golden_bird": 3}
    finally:
        os.chdir(old)


def test_three_failures_still_skip_within_a_session():
    prog = Progression()
    cp = CharProgress()
    for q in prog.quests:
        if q.act < 3:
            cp.mark_done(q.key)
            cp.mark_claimed(q.key)
    cp.failed["normal:golden_bird"] = 3
    o = next_objective(25, prog, cp, can_do={"golden_bird", "gidbinn"})
    assert o.quest == "gidbinn", o.describe()


if __name__ == "__main__":
    from tests._selfrun import run
    raise SystemExit(run(globals()))
