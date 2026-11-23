"""Mercenary life from memory (user 14:31: the merc bar never registered)."""

import os as _os  # noqa: E402
import sys as _sys  # noqa: E402
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))

from bot.memory.d2r import D2RTelemetry, Unit


class R:
    u = None

    def merc(self):
        return self.u


def read(t):
    t._merc_at = 0.0
    return t.read_merc()


def test_merc_life_from_its_unit():
    r = R()
    t = D2RTelemetry(r)
    assert read(t) == -1.0                       # no merc: screen fallback
    # current life is out of 128 (bot/merc.py LIFE_SCALE), max in points:
    # 2026-11-23 a full Desert Guard with 225 life read 128 / 225 = 56.9%
    r.u = Unit(0, 1, 271, 7, 1, stats={6: 128 << 8, 7: 225 << 8})
    assert read(t) == 100.0
    r.u = Unit(0, 1, 271, 7, 1, stats={6: 96 << 8, 7: 225 << 8})
    assert read(t) == 75.0
    r.u = Unit(0, 1, 271, 7, 1, stats={6: 32 << 8})    # no max stat
    assert read(t) == 25.0
    r.u = Unit(0, 1, 271, 7, 12, stats={})
    assert read(t) == 0.0                        # dead
    assert t.can_read_merc()

if __name__ == "__main__":
    from tests._selfrun import run
    raise SystemExit(run(globals()))
