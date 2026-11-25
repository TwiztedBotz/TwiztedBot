"""The bot stops when the game stops responding (2026-11-23: D2R froze at
18:55 and the bot clicked at it for 13 hours)."""

import os as _os  # noqa: E402
import sys as _sys  # noqa: E402
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))

import threading
import time
import types

from bot.hang_watch import HangWatch


def watch(states, now):
    fired = []
    w = HangWatch(running=lambda: True, on_hang=fired.append,
                  is_hung=lambda: states[0], clock=lambda: now[0],
                  stop_after=60.0)
    return w, fired


def test_a_hang_that_lasts_a_minute_stops_the_bot_once():
    states, now = [True], [0.0]
    w, fired = watch(states, now)
    for t in range(0, 125, 5):
        now[0] = float(t)
        w.check()
    assert len(fired) == 1 and fired[0] >= 60.0


def test_a_short_stall_does_not():
    states, now = [True], [0.0]
    w, fired = watch(states, now)
    for t in range(0, 50, 5):          # a long loading screen
        now[0] = float(t)
        w.check()
    states[0] = False
    now[0] = 55.0
    w.check()
    states[0] = True
    for t in range(60, 110, 5):        # a second, separate stall
        now[0] = float(t)
        w.check()
    assert fired == []


def test_no_game_window_is_not_a_hang():
    states, now = [None], [0.0]
    w, fired = watch(states, now)
    for t in range(0, 300, 5):
        now[0] = float(t)
        w.check()
    assert fired == []


def test_the_engine_stops_when_the_watch_fires():
    import bot.hang_watch as hw
    from bot.fsm import BotEngine
    e = BotEngine.__new__(BotEngine)
    e._stop_flag = threading.Event()
    done = threading.Event()
    e._thread = threading.Thread(target=done.wait, daemon=True)
    e._thread.start()
    stopped = []
    e.stop = lambda: (stopped.append(1), e._stop_flag.set())
    saved = (hw.game_hung, hw.HANG_STOP_SEC, hw.CHECK_EVERY)
    hw.game_hung, hw.HANG_STOP_SEC, hw.CHECK_EVERY = (lambda: True), 0.0, 0.01
    try:
        e._start_hang_watch()
        for _ in range(300):
            if stopped:
                break
            time.sleep(0.01)
    finally:
        hw.game_hung, hw.HANG_STOP_SEC, hw.CHECK_EVERY = saved
        done.set()
    assert stopped == [1]


if __name__ == "__main__":
    from tests._selfrun import run
    raise SystemExit(run(globals()))
