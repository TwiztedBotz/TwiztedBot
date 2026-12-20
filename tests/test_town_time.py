"""
Where a town trip's time goes (d2r_town.TownClock, one TOWN TIME line per
trip from quest_runner.town_trip): item 3 of the order of 2026-12-19. The
trips at 18:51-19:02 MT took 35-44 s; the log showed only the actions.
"""

import os
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bot.memory import d2r_town                                    # noqa: E402
from bot.memory.d2r import OBJ_STASH, UNIT_MONSTER, UNIT_OBJECT    # noqa: E402
from bot.memory.d2r_town import MemTown, NPCS, TownClock           # noqa: E402

NS = types.SimpleNamespace


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


def town(clock):
    t = MemTown.__new__(MemTown)
    t.tclock = TownClock()

    def walk(utype, cls_set, near=5.0, timeout=30.0):
        clock.t += 4.0
        return True

    def trade(npc, tries=4, once_per_game=False):
        t.walk_to(UNIT_MONSTER, {int(NPCS[npc]["cls"])})
        clock.t += 2.5                       # menu and trading
        return 0x1234

    def talk(npc, tries=3):
        t.walk_to(UNIT_MONSTER, {int(NPCS[npc]["cls"])})
        clock.t += 1.0
        return True

    def run():
        t.open_trade("jamella")
        t.walk_to(UNIT_OBJECT, {OBJ_STASH})
        clock.t += 0.5                       # stashing
        t.talk("tyrael")
        return "report"
    t._walk_to, t._open_trade, t._talk, t._run = walk, trade, talk, run
    return t


def test_the_trip_is_split_into_walking_npcs_and_the_rest():
    clock = Clock()
    real = d2r_town.time.perf_counter
    d2r_town.time.perf_counter = clock
    try:
        t = town(clock)
        start = clock.t
        clock.t += 6.0                       # the portal and the loading
        assert t.run() == "report"
        clock.t += 5.0                       # back through the portal
        line = t.tclock.line(clock.t - start, start, clock.t)
    finally:
        d2r_town.time.perf_counter = real
    assert line.startswith("TOWN TIME: 27.0 s -- getting to town 6.0 s, "
                           "in town 16.0 s"), line
    assert "walking 12.0 s: jamella 4.0, stash 4.0, tyrael 4.0" in line
    assert "at NPCs 3.5 s: jamella 2.5, tyrael 1.0" in line
    assert "the rest 0.5 s" in line and "getting back 5.0 s" in line


def test_without_a_clock_nothing_changes():
    t = MemTown.__new__(MemTown)
    t._walk_to = lambda *a, **k: "walked"
    t._open_trade = lambda *a, **k: "traded"
    assert t.walk_to(UNIT_MONSTER, {1}) == "walked"
    assert t.open_trade("jamella") == "traded"
    assert TownClock().line(3.0, 0.0, 3.0).endswith("did not run)")


def test_the_trip_logs_the_line():
    from bot.quest_runner import QuestRunner
    q = QuestRunner.__new__(QuestRunner)
    t = MemTown.__new__(MemTown)
    t._run = lambda: NS(done=[], failed=[])
    q.mem_town = t
    got = []
    from bot import quest_runner
    real = quest_runner.logger.info
    quest_runner.logger.info = lambda msg, *a: got.append(msg % a if a else msg)

    def trip(why, force=False, in_town=None, stay=False):
        t.run()
        return True
    q._town_trip = trip
    try:
        assert q.town_trip("test")
    finally:
        quest_runner.logger.info = real
    assert any(g.startswith("TOWN TIME: ") for g in got), got


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
