"""
Both deaths on 2026-12-14 lost a third or more of life within a second; the
log only had the threshold lines. The CHICKEN, TP CHICKEN and DEATH lines now
come with the last 2 s of life readings.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def test_the_last_two_seconds_of_life_are_kept_and_shown():
    from bot.survival import SurvivalMonitor
    m = SurvivalMonitor.__new__(SurvivalMonitor)
    for t, hp in ((0.0, 90.0), (1.0, 90.0), (1.5, 71.2), (2.4, 51.6),
                  (2.7, 33.1), (2.9, 15.3)):
        m._note_hp(10.0 + t, hp)
    text = m.hp_trace_text(now=12.9)
    assert text.startswith("HP over the last 2.0 s:"), text
    assert "90.0" not in text                # read 2.9 s ago: gone
    assert "71.2 (-1.40 s)" in text
    assert "15.3 (-0.00 s)" in text and "51.6 (-0.50 s)" in text
    assert "(-2.90 s)" not in text


def test_unchanged_or_missing_readings_are_not_kept():
    from bot.survival import SurvivalMonitor
    m = SurvivalMonitor.__new__(SurvivalMonitor)
    for t in range(10):
        m._note_hp(t * 0.02, 80.0)
    m._note_hp(0.3, -1.0)
    assert len(m._hp_trace) == 1
    assert SurvivalMonitor.__new__(SurvivalMonitor).hp_trace_text() == \
        "no life readings kept"


if __name__ == "__main__":
    from tests._selfrun import run
    raise SystemExit(run(globals()))
