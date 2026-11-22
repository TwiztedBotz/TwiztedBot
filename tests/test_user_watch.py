"""The user's own clicks and keys, told apart from the bot's (user, 20:45)."""
import os
import sys
import tempfile
import threading
import time
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bot.user_watch import UserWatch, describe   # noqa: E402


def engine(paused=False, stopped=False, last_input=0.0, state="RUN_ROUTE"):
    e = types.SimpleNamespace()
    e._pause_flag, e._stop_flag = threading.Event(), threading.Event()
    if paused:
        e._pause_flag.set()
    if stopped:
        e._stop_flag.set()
    e.state = types.SimpleNamespace(name=state)
    e.input = types.SimpleNamespace(last_input_at=last_input)
    return e


def test_who_pressed():
    now = time.monotonic()
    w = UserWatch(engine(last_input=now - 0.1))
    assert w.bot_state() == "running"
    assert not w.is_users(now, "running")      # the bot just clicked
    w = UserWatch(engine(last_input=now - 2.0))
    assert w.is_users(now, "running")          # nothing from the bot: yours
    w = UserWatch(engine(paused=True, last_input=now))
    assert w.bot_state() == "paused" and w.is_users(now, "paused")
    assert UserWatch(engine(stopped=True)).bot_state() == "stopped"


def test_written_and_described():
    path = os.path.join(tempfile.mkdtemp(), "u.jsonl")
    w = UserWatch(engine(paused=True), log_path=path)
    rec = {"t": "x", "who": "user", "bot": "paused", "input": "mouse left",
           "area": [38, "Tristram"],
           "under": {"type": 2, "cls": 26, "id": 5, "mode": 0,
                     "name": "object 26", "x": 1, "y": 2, "px_right": 3,
                     "px_above_ground": 60}}
    w._write(rec)
    assert os.path.exists(path) and w.count == 1
    s = describe(rec)
    assert "Tristram" in s and "class 26" in s and "+60px" in s
    f = describe({"follow_up_of": "x", "clicked": rec["under"],
                  "changed": True, "mode_now": 1})
    assert "changed mode 0 -> 1" in f

if __name__ == "__main__":
    from tests._selfrun import run
    raise SystemExit(run(globals()))
