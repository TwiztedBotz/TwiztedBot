"""Live tuning: tuning.json changes numbers while the bot runs (user,
2026-11-24: "how can we make it so you can make live edits?")."""

import os as _os  # noqa: E402
import sys as _sys  # noqa: E402
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))

import json
import os
import tempfile
import time

from bot import tuning


def fresh(data=None):
    d = tempfile.mkdtemp()
    path = os.path.join(d, "tuning.json")
    if data is not None:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f)
    tuning.set_path(path)
    tuning.CHECK_EVERY = 0.0
    return path


def write(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f)
    t = time.time() + 2
    os.utime(path, (t, t))               # a new mtime even within a second


def test_no_file_gives_the_defaults():
    fresh()
    assert tuning.get("nav.end_stalls", 15) == 15


def test_a_value_in_the_file_wins_and_follows_edits():
    path = fresh({"nav.end_stalls": 20})
    assert tuning.get("nav.end_stalls", 15) == 20
    write(path, {"nav.end_stalls": 9})
    assert tuning.get("nav.end_stalls", 15) == 9
    os.remove(path)
    assert tuning.get("nav.end_stalls", 15) == 15


def test_wrong_types_are_ignored():
    fresh({"nav.end_stalls": "lots", "town.npc_hover_sec": True,
           "a.int": 2.5, "b.int": 3.0, "c.float": 1})
    assert tuning.get("nav.end_stalls", 15) == 15
    assert tuning.get("town.npc_hover_sec", 0.2) == 0.2
    assert tuning.get("a.int", 1) == 1
    assert tuning.get("b.int", 1) == 3
    assert tuning.get("c.float", 0.5) == 1.0


def test_a_broken_file_keeps_the_last_good_values():
    path = fresh({"nav.end_stalls": 20})
    assert tuning.get("nav.end_stalls", 15) == 20
    with open(path, "w", encoding="utf-8") as f:
        f.write("{ not json")
    t = time.time() + 4
    os.utime(path, (t, t))
    assert tuning.get("nav.end_stalls", 15) == 20


def test_npc_click_waits_the_tuned_hover():
    import types
    from bot.memory.d2r_town import MemTown
    fresh({"town.npc_hover_sec": 0.5})
    t = MemTown.__new__(MemTown)
    calls = []
    t.input = types.SimpleNamespace(
        move_to=lambda x, y: calls.append(("move", x, y)),
        click=lambda x, y: calls.append(("click", x, y)))
    t.sleep = lambda s: calls.append(("sleep", s))
    t._click_npc(10, 20)
    assert calls == [("move", 10, 20), ("sleep", 0.5), ("click", 10, 20)]


def teardown():
    tuning.set_path(tuning.TUNING_FILE)
    tuning.CHECK_EVERY = 1.0


if __name__ == "__main__":
    from tests._selfrun import run
    try:
        raise SystemExit(run(globals()))
    finally:
        teardown()
