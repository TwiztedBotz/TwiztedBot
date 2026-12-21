"""Human trials (bot/trials.py): the user's and the bot's visits measured
the same way from the game -- visits, teleports, XP, panels, presses --
and the wiring: user and bot input counters, the recorder started with
the user watch."""

import os
import sys
import threading
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bot.trials import Sample, TrialBook, TrialRecorder          # noqa: E402

NS = types.SimpleNamespace


def _sample(t, who, area, x=None, y=None, xp=None, ui=None, user=0, bot=0):
    return Sample(t, who, area, x, y, xp, 500, set(ui or ()), user, bot)


def test_a_visit_is_split_at_the_level_change():
    w = TrialBook(lambda a: f"L{a}")
    for i in range(40):                    # 4 s in the Maggot Lair
        x = 100.0 + (i // 10) * 20.0       # 3 teleports (20 units each)
        out = w.feed(_sample(i * 0.1, "you", 62, x, 50.0, xp=1000 + i,
                             ui=("trade",) if i == 5 else (),
                             user=i, bot=0))
    assert out is None
    rec = w.feed(_sample(4.0, "you", 40, 100.0, 50.0, xp=1200,
                         user=40, bot=0))
    assert rec is not None and rec["who"] == "you" and rec["area"] == 62
    assert rec["sec"] == 3.9 and rec["jumps"] == 3
    assert rec["xp"] == 39 and rec["menus"] == 1
    assert rec["inputs"] == 39 and not rec["trip"]
    assert "4.0 s" in w.line(rec) or "3.9 s" in w.line(rec)
    assert "3 teleports" in w.line(rec)


def _visit(w, who, area, t0, sec, bot=0):
    """Feed a visit of `sec` seconds in `area`, then leave to town."""
    n = int(sec * 10)
    for i in range(n):
        w.feed(_sample(t0 + i * 0.1, who, area, 10.0, 10.0, xp=i,
                       bot=bot + i, user=bot + i))
    rec = w.feed(_sample(t0 + n * 0.1, who, 40, 10.0, 10.0, xp=n,
                         bot=bot + n, user=bot + n))
    if rec is not None:
        w.remember(rec)
    return rec


def test_the_speed_compares_with_the_other_player_s_median():
    w = TrialBook(lambda a: f"L{a}")
    # the bot: 10 s and 14 s visits in the Tower Cellar (median 12 s)
    assert _visit(w, "bot", 62, 0.0, 10.0)["sec"] == 9.9
    assert _visit(w, "bot", 62, 100.0, 14.0)["sec"] == 13.9
    # the user: 8 s there
    rec = _visit(w, "you", 62, 200.0, 8.0)
    assert rec is not None and rec["who"] == "you"
    line = w.line(rec)
    assert "the bot: 11.9 s median over 2" in line, line
    assert "you were 4.0 s faster" in line, line


def test_a_passing_through_visit_is_not_kept():
    w = TrialBook()
    w.feed(_sample(0.0, "bot", 76, 0.0, 0.0, xp=0, bot=0))
    w.feed(_sample(0.1, "bot", 76, 1.0, 0.0, xp=1, bot=1))
    out = w.feed(_sample(0.2, "bot", 77, 0.0, 0.0, xp=2, bot=2))
    assert out is None


def test_a_town_trip_is_told_apart():
    w = TrialBook()
    w.feed(_sample(0.0, "bot", 76, 0.0, 0.0, bot=0))
    for i in range(1, 40):
        w.feed(_sample(i * 0.1, "bot", 109, 0.0, 0.0, bot=i))
    rec = w.feed(_sample(4.0, "bot", 76, 0.0, 0.0, bot=40))
    assert rec is not None and rec["trip"] and w.kind(rec) == "town trip"


def test_the_recorder_reads_both_players_presses():
    from bot.memory.d2r import EXPERIENCE, LIFE
    player = NS(x=1.0, y=2.0, stats={EXPERIENCE: 1000, LIFE: 500})
    e = NS(d2r=NS(player=lambda: player),
           _stop_flag=threading.Event(), _pause_flag=threading.Event(),
           state=NS(name="RUN_ROUTE"), is_user_control=False,
           user_watch=NS(count=7), input=NS(presses=42))
    rec = TrialRecorder.__new__(TrialRecorder)
    rec.engine = e
    rec.stop_flag = threading.Event()
    rec.book = TrialBook()
    rec._maps, rec._maps_of = NS(area=lambda: 76), e.d2r
    rec._ui = NS(flags=lambda: None)
    s = rec.sample()
    assert s.who == "bot" and s.area == 76
    assert s.user_inputs == 7 and s.bot_inputs == 42
    assert s.xp == 1000 and s.life == 500
    e._pause_flag.set()
    assert rec.sample().who == "you"
    e._pause_flag.clear()
    e.is_user_control = True
    assert rec.sample().who == "you"


def test_the_wiring_starts_the_recorder_and_counts_presses():
    from bot.config import BotConfig
    from bot.input_controller import InputController
    from bot.fsm import BotEngine
    ic = InputController.__new__(InputController)
    ic.dry_run = True
    ic.on_action = None
    ic._emit("press f1")
    ic._emit("click left (10,10)")
    assert ic.presses == 2
    # start_trials starts a recorder once
    import bot.trials as T
    started = []

    class FakeRecorder:
        def __init__(self, engine):
            self.engine = engine

        def start(self):
            started.append(self.engine)
    real = T.TrialRecorder
    T.TrialRecorder = FakeRecorder
    try:
        e = BotEngine.__new__(BotEngine)
        e.user_watch = object()
        assert e.start_user_watch()
        assert len(started) == 1 and e._trials.engine is e
        assert e.start_user_watch()                 # idempotent
        assert len(started) == 1
    finally:
        T.TrialRecorder = real
    assert BotConfig is not None


if __name__ == "__main__":
    from tests._selfrun import run
    raise SystemExit(run(globals()))
