"""
The background world reader (bot/memory/world.py): monsters, ground items
and objects kept fresh by their own thread (user, 2026-12-19: "Why not read
the loot continuously while killing the mob and same with map and enemies
... done in a way that it won't slow the bot down").
"""

import os
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bot.memory.d2r import D2RReader, UNIT_ITEM, UNIT_MONSTER  # noqa: E402
from bot.memory.world import WorldReader                      # noqa: E402


class LiveSrc:
    """Looks like the live process to D2RReader (it caches only those)."""
    pid = 1234

    def read_or_none(self, addr, size):
        return None

    def pointer(self, addr):
        return 0

    def u32(self, addr):
        return 0


def live_reader():
    r = D2RReader(LiveSrc(), 0x1000)
    calls = []

    def fake_read(types=(UNIT_MONSTER,), with_stats=True):
        calls.append((tuple(types), with_stats))
        return [("unit", tuple(types), with_stats, len(calls))]
    r._units_read = fake_read
    return r, calls


def test_units_notes_what_is_asked_for():
    r, calls = live_reader()
    r.units((UNIT_MONSTER,), True)
    r.units((UNIT_ITEM,), False)
    assert set(r._units_wanted) == {((UNIT_MONSTER,), True),
                                    ((UNIT_ITEM,), False)}


def test_the_reader_fills_the_cache_with_what_was_asked_for():
    r, calls = live_reader()
    r.units((UNIT_MONSTER,), True)
    r.units((UNIT_MONSTER,), False)          # served by the one with stats
    r.units((UNIT_ITEM,), False)
    calls.clear()
    w = WorldReader(r)
    assert w.refresh() == 2
    assert sorted(calls) == sorted([((UNIT_MONSTER,), True),
                                    ((UNIT_ITEM,), False)])
    # a reading nobody asked for in WANTED_FOR seconds is dropped
    r._units_wanted[((UNIT_ITEM,), False)] -= WorldReader.WANTED_FOR + 1
    calls.clear()
    assert w.refresh() == 1 and calls == [((UNIT_MONSTER,), True)]


def test_while_the_reader_runs_a_recent_reading_is_used():
    r, calls = live_reader()
    r.units((UNIT_MONSTER,), True)
    w = WorldReader(r)
    w.refresh()
    calls.clear()
    r.world_live = True
    # older than one frame (UNITS_TTL) but within WORLD_MAX_AGE: no read
    key = ((UNIT_MONSTER,), True)
    t, out = r._units_cache[key]
    r._units_cache[key] = (time.monotonic() - D2RReader.UNITS_TTL - 0.01, out)
    assert r.units((UNIT_MONSTER,), True) == out
    assert calls == []
    # too old: read now, as before
    r._units_cache[key] = (time.monotonic() - D2RReader.WORLD_MAX_AGE - 0.01,
                           out)
    r.units((UNIT_MONSTER,), True)
    assert calls == [key]
    # without the reader the old one-frame rule holds
    r.world_live = False
    calls.clear()
    r._units_cache[key] = (time.monotonic() - D2RReader.UNITS_TTL - 0.01, out)
    r.units((UNIT_MONSTER,), True)
    assert calls == [key]


def test_the_thread_runs_and_stops():
    r, calls = live_reader()
    r.units((UNIT_MONSTER,), True)
    w = WorldReader(r, period=0.01)
    w.start()
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline and len(calls) < 5:
        r.units((UNIT_MONSTER,), True)       # keeps it wanted
        time.sleep(0.01)
    assert getattr(r, "world_live", False) is True
    w.stop()
    w.join(1.0)
    assert not w.is_alive()
    assert r.world_live is False
    assert len(calls) >= 5
    assert "refreshes/s" in w.summary(1.0)


def test_a_failing_read_does_not_stop_it():
    r, calls = live_reader()
    r.units((UNIT_MONSTER,), True)

    def boom(types=(UNIT_MONSTER,), with_stats=True):
        raise RuntimeError("process gone")
    r._units_read = boom
    w = WorldReader(r)
    assert w.refresh() == 0 and w.errors == 1


def test_off_by_default():
    # 2026-12-19 08:27-08:34 ET it made the bot slower (see bot/config.py)
    from bot.config import BotConfig
    assert BotConfig().memory_world_reader is False


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
