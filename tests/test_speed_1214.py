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


if __name__ == "__main__":
    from tests._selfrun import run
    raise SystemExit(run(globals()))
