"""
Speed work, 2026-12-14 (user: "Navigation and killing still feel way too
slow"): cast waits from the gear's FCR and the Sorceress table, a cache for
repeated path maps, and the PROFILE sampler.
"""

import os
import sys
import threading
import time
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np                                                   # noqa
from bot.config import TimingConfig                                  # noqa

NS = types.SimpleNamespace


def engine(fcr, class_id=1, available=True):
    from bot.fsm import BotEngine
    e = BotEngine.__new__(BotEngine)
    e.cfg = NS(timing=TimingConfig(faster_cast_rate=105))
    e.character = NS(class_id=class_id)
    e.d2r = NS(character_stats_sheet=lambda: {
        "available": available, "hidden": {"fcr": fcr}})
    return e


def test_a_sorceress_casts_on_her_own_table_and_fcr():
    e = engine(20)
    e._sync_cast_timing()
    t = e.cfg.timing
    assert abs(t.spell_sec() - (11 / 25 + 0.05)) < 1e-9      # 20% -> 11
    assert abs(t.teleport_sec() - (11 / 25 + 0.05)) < 1e-9
    e.d2r = NS(character_stats_sheet=lambda: {"available": True,
                                              "hidden": {"fcr": 0}})
    e._sync_cast_timing()                                    # gear changed
    assert abs(t.spell_sec() - (13 / 25 + 0.05)) < 1e-9


def test_other_classes_and_no_reading_keep_the_config():
    base = TimingConfig(faster_cast_rate=105).spell_sec()
    for e in (engine(20, class_id=4), engine(20, available=False)):
        e._sync_cast_timing()
        assert e.cfg.timing.spell_sec() == base


def test_the_same_path_map_is_not_computed_twice():
    from bot import looptime
    from bot.memory.d2r_nav import distance_field
    rng = np.random.default_rng(5)
    walk = rng.random((80, 80)) > 0.3
    before = looptime.COUNTS["path_hit"]
    a = distance_field(walk, (40, 40))
    b = distance_field(walk.copy(), (40, 40))              # same ground
    assert b is a and looptime.COUNTS["path_hit"] == before + 1
    assert not a.flags.writeable
    c = distance_field(walk, (41, 40))                     # another start
    assert c is not a


def test_the_profiler_finds_where_the_thread_is():
    from bot.profiler import Sampler
    stop = threading.Event()

    def busy_waiting_here():
        while not stop.is_set():
            time.sleep(0.001)
    th = threading.Thread(target=busy_waiting_here, daemon=True)
    th.start()
    s = Sampler(th.ident)
    try:
        for _ in range(20):
            s.sample_once()
            time.sleep(0.002)
    finally:
        stop.set()
    line = s.report()
    assert "busy_waiting_here" in line and "samples of the bot thread" in line



def test_memory_reads_are_put_on_the_code_that_asked():
    """A sample inside the read plumbing names its caller."""
    import importlib.util
    import tempfile
    from bot.profiler import Sampler
    d = tempfile.mkdtemp()
    path = os.path.join(d, "process.py")         # stands in for the reader
    with open(path, "w") as f:
        f.write("import time\n"
                "def read(stop):\n"
                "    while not stop.is_set():\n"
                "        time.sleep(0.001)\n")
    spec = importlib.util.spec_from_file_location("fake_process", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    stop = threading.Event()

    def scan_the_units():
        mod.read(stop)
    th = threading.Thread(target=scan_the_units, daemon=True)
    th.start()
    s = Sampler(th.ident)
    try:
        for _ in range(15):
            s.sample_once()
            time.sleep(0.002)
    finally:
        stop.set()
    line = s.report()
    assert "memory reads from:" in line and "scan_the_units" in line, line



class _Mem:
    """Byte-addressed fake process memory that counts reads."""

    def __init__(self, base=0x200000, size=0x4000):
        self.base, self.buf, self.reads = base, bytearray(size), 0
        self.refuse_big = False

    def put(self, addr, data):
        self.buf[addr - self.base:addr - self.base + len(data)] = data

    def read_or_none(self, addr, size):
        self.reads += 1
        if self.refuse_big and size > 8:
            if size not in (16,):                 # arrays below are 16 bytes
                return None
        o = addr - self.base
        if o < 0 or o + size > len(self.buf):
            return None
        return bytes(self.buf[o:o + size])

    def u32(self, addr):
        raw = self.read_or_none(addr, 4)
        import struct
        return None if raw is None else struct.unpack("<I", raw)[0]

    def u64(self, addr):
        raw = self.read_or_none(addr, 8)
        import struct
        return None if raw is None else struct.unpack("<Q", raw)[0]

    def pointer(self, addr):
        v = self.u64(addr)
        return v if v and 0x10000 <= v <= 0x7FFFFFFFFFFF else None


def _unit_with_stats():
    import struct
    from bot.memory.d2r import (SL_BASE, SL_BASE_N, SL_FULL, SL_FULL_N,
                                SL_OWNER, U_STATS)
    m = _Mem()
    unit, sl, a1, a2 = 0x200100, 0x200400, 0x200800, 0x200900
    m.put(unit + U_STATS, struct.pack("<Q", sl))
    m.put(sl + SL_OWNER, struct.pack("<Q", unit))
    m.put(sl + SL_BASE, struct.pack("<Q", a1))
    m.put(sl + SL_BASE_N, struct.pack("<I", 2))
    m.put(sl + SL_FULL, struct.pack("<Q", a2))
    m.put(sl + SL_FULL_N, struct.pack("<I", 2))
    m.put(a1, struct.pack("<HHiHHi", 0, 0, 30, 0, 12, 25))     # str, level
    m.put(a2, struct.pack("<HHiHHi", 0, 6, 267 << 8, 0, 105, 20))  # life, fcr
    return m, unit


def test_a_stat_list_header_is_one_read_with_the_same_result():
    from bot.memory.d2r import D2RReader
    from bot.memory.d2r_items import _stat_entries
    m, unit = _unit_with_stats()
    r = D2RReader.__new__(D2RReader)
    r.src = m
    fast = r.stats_of(unit)
    fast_reads, m.reads = m.reads, 0
    m.refuse_big = True                       # no header read: field by field
    slow = r.stats_of(unit)
    slow_reads = m.reads
    assert fast == slow and fast[105] == 20 and fast[12] == 25, (fast, slow)
    assert fast_reads < slow_reads, (fast_reads, slow_reads)
    m.refuse_big, m.reads = False, 0
    p1 = _stat_entries(r, unit)
    m.refuse_big = True
    assert _stat_entries(r, unit) == p1 and p1[0][105] == 20



def test_monsters_are_read_once_per_game_frame():
    from bot.memory import d2r as d2rmod
    from bot.memory.d2r import D2RReader
    r = D2RReader.__new__(D2RReader)
    r.src = NS(pid=1234)                       # the live game
    calls = []
    r._units_read = lambda types=(1,), with_stats=True: calls.append(
        (tuple(types), with_stats)) or [NS(id=1)]
    clock = [100.0]
    real = d2rmod.time.monotonic
    d2rmod.time.monotonic = lambda: clock[0]
    try:
        a = r.units((1,))
        b = r.units((1,))                      # same frame: same reading
        c = r.units((1,), with_stats=False)    # the one with stats will do
        assert len(calls) == 1 and a[0] is b[0] is c[0] and a is not b
        clock[0] += 0.05                       # next frame
        r.units((1,))
        assert len(calls) == 2
        r.src = NS(mem=b"")                    # a fake source: always fresh
        r.units((1,)); r.units((1,))
        assert len(calls) == 4
    finally:
        d2rmod.time.monotonic = real

def test_explore_step_time_is_split_by_its_lines():
    """The profiler says which line of explore_step (and the call there)
    the time went to."""
    from bot.profiler import Sampler
    stop = threading.Event()

    def slow_part():
        while not stop.is_set():
            time.sleep(0.001)

    def explore_step():
        slow_part()

    th = threading.Thread(target=explore_step, daemon=True)
    th.start()
    s = Sampler(th.ident)
    try:
        for _ in range(20):
            s.sample_once()
            time.sleep(0.002)
    finally:
        stop.set()
    line = s.report()
    assert "|| explore_step at: " in line, line
    assert "slow_part" in line.split("|| explore_step at: ")[1]
    assert "|| _toward at:" not in line


if __name__ == "__main__":
    from tests._selfrun import run
    raise SystemExit(run(globals()))
