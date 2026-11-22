"""Clear the portal spot before a town trip (user request, 14:31)."""

import os as _os  # noqa: E402
import sys as _sys  # noqa: E402
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))

import types

from bot.quest_runner import QuestRunner


def make(threat_ticks, hp=100.0):
    q = QuestRunner.__new__(QuestRunner)
    state = {"ticks": 0}

    def scan():
        return ["pack"] if state["ticks"] < threat_ticks else []

    def tick():
        state["ticks"] += 1
        return state["ticks"] < threat_ticks
    q.combat = types.SimpleNamespace(scan_threats=scan, tick=tick,
                                     begin_engagement=lambda: None)
    q.hp_pct_now = lambda: hp
    q._interrupted = lambda: False
    swept = []
    q.mem_loot = types.SimpleNamespace(sweep=lambda: swept.append(1) or 2)
    q.mem_objects = None
    q.stats = types.SimpleNamespace(items_picked=0)
    return q, state, swept


def test_nothing_near_goes_straight_on():
    q, state, swept = make(0)
    assert q.secure_area("test") and state["ticks"] == 0 and not swept


def test_monsters_near_are_fought_and_looted_first():
    q, state, swept = make(5)
    assert q.secure_area("before the town portal")
    assert state["ticks"] >= 5 and swept and q.stats.items_picked == 2


def test_near_death_does_not_fight():
    q, state, swept = make(5, hp=25.0)
    assert q.secure_area("before the town portal") is False
    assert state["ticks"] == 0

if __name__ == "__main__":
    from tests._selfrun import run
    raise SystemExit(run(globals()))
