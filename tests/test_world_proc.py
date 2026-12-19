"""
The reader process (bot/memory/world_proc.py, world_child.py): option 2 of
2026-12-19 -- monsters, ground items and objects read by a second Python
process with its own lock, after the background thread made the bot slower.
"""

import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from bot.memory.d2r import D2RReader, UNIT_ITEM, UNIT_MONSTER, Unit  # noqa
from bot.memory.world_proc import WorldProcess                     # noqa: E402


class LiveSrc:
    pid = 1234

    def read_or_none(self, addr, size):
        return None

    def pointer(self, addr):
        return 0

    def u32(self, addr):
        return 0


def fake_child(pid, module_base, screen, conn, period=0.03):
    """Stands in for world_child.child_main: attaches at once and sends a
    monster for every reading asked for."""
    conn.send(("ready", pid))
    wanted = []
    n = 0
    while True:
        try:
            while conn.poll(0 if wanted else 0.05):
                msg = conn.recv()
                if msg[0] == "stop":
                    return
                if msg[0] == "want":
                    wanted = msg[1]
        except (EOFError, OSError):
            return
        if not wanted:
            continue
        n += 1
        t0 = time.monotonic()
        out = [(k, t0, [Unit(addr=0x10, type=1, cls=5, id=n, mode=1,
                             x=100.0, y=200.0, side=1, stats={6: 100})])
               for k in wanted]
        conn.send(("units", time.monotonic(), out, 0.004))
        time.sleep(period)


def failing_child(pid, module_base, screen, conn, period=0.03):
    conn.send(("error", "OpenProcess failed (error 5) -- access denied"))


def reader():
    return D2RReader(LiveSrc(), 0x1000)


def test_a_reading_goes_into_the_cache_with_its_age():
    r = reader()
    clock = [100.0]
    w = WorldProcess(r, 42, clock=lambda: clock[0])
    key = ((UNIT_MONSTER,), True)
    # read at 5.00 on the child's clock, sent at 5.03: 30 ms old on arrival
    assert w.take(("units", 5.03, [(key, 5.00, ["m"])], 0.03)) == 1
    stamp, units = r._units_cache[key]
    assert units == ["m"] and abs(stamp - 99.97) < 1e-9
    # an older reading never replaces a newer one
    w.take(("units", 5.10, [(key, 4.00, ["old"])], 0.03))
    assert r._units_cache[key][1] == ["m"]
    # a reading that failed in the child counts as an error
    w.take(("units", 5.2, [(key, 5.2, None)], 0.0))
    assert w.errors == 1
    assert "readings/s" in w.summary(1.0)


def test_wanted_list():
    r = reader()
    r.units((UNIT_MONSTER,), True)
    r.units((UNIT_MONSTER,), False)
    r.units((UNIT_ITEM,), False)
    w = WorldProcess(r, 42)
    assert w.wanted(time.monotonic()) == sorted(
        [((UNIT_MONSTER,), True), ((UNIT_ITEM,), False)], key=str)


def test_the_process_feeds_the_bot():
    r = reader()
    r.units((UNIT_MONSTER,), True)          # asked for once
    w = WorldProcess(r, 42, period=0.01, target=fake_child)
    w.start()
    try:
        deadline = time.monotonic() + 20.0
        key = ((UNIT_MONSTER,), True)
        while time.monotonic() < deadline:
            r._units_wanted[key] = time.monotonic()    # keeps it wanted
            hit = r.__dict__.get("_units_cache", {}).get(key)
            if hit and hit[1] and hit[1][0].id >= 3:
                break
            time.sleep(0.02)
        assert w.ready and r.world_live is True
        hit = r._units_cache[key]
        assert hit[1][0].cls == 5 and hit[1][0].stats == {6: 100}
        # the bot takes it without reading for itself
        calls = []
        r._units_read = lambda *a, **k: calls.append(a) or []
        got = r.units((UNIT_MONSTER,), True)
        assert got and got[0].cls == 5 and calls == []
    finally:
        w.stop()
    assert r.world_live is False
    assert not w.proc.is_alive()


def test_a_child_that_cannot_attach_leaves_the_bot_reading_itself():
    r = reader()
    w = WorldProcess(r, 42, target=failing_child)
    w.start()
    try:
        w._thread.join(20.0)
        assert "access denied" in w.error
        assert not getattr(r, "world_live", False)
    finally:
        w.stop()


def test_the_real_child_reports_when_it_cannot_attach():
    # off Windows the real child cannot open D2R: it must say so, not hang
    if sys.platform == "win32":
        return
    r = reader()
    w = WorldProcess(r, 999999)
    w.start()
    try:
        w._thread.join(30.0)
        assert w.error and not w.ready
    finally:
        w.stop()


def test_off_by_default():
    from bot.config import BotConfig
    assert BotConfig().memory_world_process is False


# ---- one pass per round, her own unit and inventory (2026-12-19 08:31) ------

def test_one_pass_reads_every_wanted_kind_once():
    from bot.memory.world_child import read_round
    calls, stats = [], []

    class R:
        def _units_read(self, types, with_stats):
            calls.append((types, with_stats))
            return [Unit(addr=1, type=1, cls=5, id=1, mode=1),
                    Unit(addr=2, type=2, cls=9, id=2, mode=0),
                    Unit(addr=3, type=4, cls=7, id=3, mode=3)]

        def _populate_unit_stats(self, u):
            stats.append(u.type)
            u.stats = {6: 1}
    wanted = [((UNIT_MONSTER,), True), ((2,), False), ((UNIT_ITEM,), False)]
    out, phases = read_round(R(), wanted)
    assert calls == [((1, 2, 4), False)]           # one scan, all kinds
    assert stats == [1]                             # stats for monsters only
    got = {k: [u.type for u in units] for k, _at, units in out}
    assert got == {((1,), True): [1], ((2,), False): [2], ((4,), False): [4]}
    assert phases["units"] == 3 and "scan" in phases and "stats" in phases


def test_her_own_unit_from_the_reader_while_fresh():
    r = reader()
    r.world_live = True
    w = WorldProcess(r, 42, clock=time.monotonic)
    me = Unit(addr=0x77, type=0, cls=1, id=9, mode=1, x=10.0, y=20.0,
              side=5, stats={12: 49})
    now = time.monotonic()
    w.take(("units", now, [], 0.01, {"player": (now, me)}))
    got = r.player()
    assert (got.x, got.y, got.stats[12]) == (10.0, 20.0, 49)
    assert got is not me and r._side == 5 and r._player_addr == 0x77
    # too old: read from memory as before (LiveSrc reads nothing)
    r._world_player = (time.monotonic() - 1.0, me)
    assert r.player() is None
    # the reader process not running: never used
    r._world_player = (time.monotonic(), me)
    r.world_live = False
    assert r.player() is None


def test_inventory_from_the_reader_only_for_looks():
    from bot.memory.d2r_items import Inventory
    r = reader()
    r.world_live = True
    w = WorldProcess(r, 42, clock=time.monotonic)
    inv = Inventory(items=["a", "b"], level=49, strength=53, dexterity=25,
                    gold=1000, char_class="sorceress")
    now = time.monotonic()
    w.take(("units", now, [], 0.01, {"inv": (now, inv)}))
    looked = Inventory.read(r, "sorceress", max_age=0.3)
    assert looked.items == ["a", "b"] and looked.gold == 1000
    assert looked.items is not inv.items
    # a click checked against the inventory reads it now (max_age 0)
    assert Inventory.read(r, "sorceress") is None
    # too old for the look: read now
    r._world_inv = (time.monotonic() - 1.0, inv)
    assert Inventory.read(r, "sorceress", max_age=0.3) is None


def test_the_profiler_names_the_reader_call():
    from bot.profiler import _in_memory_pkg
    assert _in_memory_pkg("C:\\bot\\bot\\memory\\d2r.py")
    assert _in_memory_pkg("/x/bot/memory/d2r_items.py")
    assert not _in_memory_pkg("/x/bot/memory/world_proc.py")
    assert not _in_memory_pkg("/x/bot/quest_runner.py")


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
