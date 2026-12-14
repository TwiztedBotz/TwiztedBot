"""
2026-12-14 10:43:39 MT, during a death: one read of the quest log from
memory (readable only that once; "not readable" a second before and after)
showed 4 quests done, and the record lost Diablo, Hell's Forge, the Gidbinn,
Lam Esen's Tome and more. A log now takes quests off the record only when
the same log has been read twice, 2 s apart, with nothing unreadable in
between; adding quests still happens at once.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bot.planner import CharProgress                             # noqa: E402

KNOWN = {"diablo", "hellforge", "izual", "gidbinn", "cain"}


def _cp():
    cp = CharProgress()
    for q in ("diablo", "hellforge", "izual", "gidbinn"):
        cp.mark_claimed(q)
    return cp


def test_an_unsteady_log_adds_but_never_takes_off():
    cp = _cp()
    assert cp.apply_quest_log({"cain"}, set(), KNOWN, allow_unmark=False)
    for q in ("diablo", "hellforge", "izual", "gidbinn", "cain"):
        assert cp.is_claimed(q), q


def test_a_steady_log_still_corrects_the_record():
    cp = _cp()
    assert cp.apply_quest_log({"cain", "izual"}, set(), KNOWN,
                              allow_unmark=True)
    assert not cp.is_done("diablo") and cp.is_claimed("izual")


def test_the_same_log_twice_two_seconds_apart_is_steady():
    from bot import fsm
    from bot.fsm import BotEngine
    e = BotEngine.__new__(BotEngine)
    clock = [100.0]
    real = fsm.time.monotonic
    fsm.time.monotonic = lambda: clock[0]
    try:
        a, b = {"cain"}, set()
        assert not BotEngine._quest_log_steady(e, a, b)   # first read
        clock[0] += 1.0
        assert not BotEngine._quest_log_steady(e, a, b)   # too soon
        clock[0] += 1.5
        assert BotEngine._quest_log_steady(e, a, b)       # 2.5 s, same
        assert not BotEngine._quest_log_steady(e, {"izual"}, b)  # changed
        clock[0] += 3.0
        e._quest_log_seen = None                          # unreadable read
        assert not BotEngine._quest_log_steady(e, {"izual"}, b)
    finally:
        fsm.time.monotonic = real


if __name__ == "__main__":
    from tests._selfrun import run
    raise SystemExit(run(globals()))
