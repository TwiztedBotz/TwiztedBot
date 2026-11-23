"""Two Starts at once must not start two bot loops (2026-11-23 14:36)."""

import os as _os  # noqa: E402
import sys as _sys  # noqa: E402
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))

import threading
import time
import types

from bot.fsm import BotEngine


def bare_engine(loops):
    e = BotEngine.__new__(BotEngine)
    e._thread = None
    e._stop_flag = threading.Event()
    e._pause_flag = threading.Event()
    e.cfg = types.SimpleNamespace(dry_run=True)
    e.survival = types.SimpleNamespace(is_alive=lambda: True,
                                       paused=threading.Event())
    e._memory_ready = lambda: True
    e.preflight = lambda: time.sleep(0.3)        # the slow part, live ~2 s
    e.autodiagnose = lambda why: None
    e._ensure_runnable_stage = lambda: None
    e._transition = lambda s: None
    e.start_ai_api = lambda: None
    stop = threading.Event()

    def loop():
        loops.append(threading.current_thread())
        stop.wait(2.0)
    e._loop = loop
    e.resume = lambda: loops.append("resume")
    return e, stop


def test_two_starts_at_once_make_one_loop():
    loops = []
    e, stop = bare_engine(loops)
    a = threading.Thread(target=e.start)
    b = threading.Thread(target=e.start)        # the hotkey, same moment
    a.start()
    b.start()
    a.join()
    b.join()
    time.sleep(0.05)
    try:
        assert len([x for x in loops if x != "resume"]) == 1, loops
    finally:
        stop.set()


def test_start_while_running_does_not_restart_the_route():
    loops = []
    e, stop = bare_engine(loops)
    e.start()
    time.sleep(0.05)
    try:
        e.start()                                # running, not paused
        assert "resume" not in loops
        e._pause_flag.set()
        e.start()                                # paused: resume
        assert loops.count("resume") == 1
    finally:
        stop.set()


if __name__ == "__main__":
    from tests._selfrun import run
    raise SystemExit(run(globals()))
