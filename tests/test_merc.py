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
    r.u = Unit(0, 1, 271, 7, 1, stats={6: 120 << 8, 7: 200 << 8})
    assert read(t) == 60.0
    r.u = Unit(0, 1, 271, 7, 1, stats={6: 50 << 8})   # no max stat
    # Against the highest MAX life seen (200, from the reading above) -- the
    # merc's real maximum -- not the highest current life (120 -> 41.7%).
    assert read(t) == 25.0
    r.u = Unit(0, 1, 271, 7, 12, stats={})
    assert read(t) == 0.0                        # dead
    assert t.can_read_merc()

if __name__ == "__main__":
    from tests._selfrun import run
    raise SystemExit(run(globals()))
