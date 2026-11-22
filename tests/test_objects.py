"""Chests, racks, rocks and shrines (user request 2026-11-15)."""

import os as _os  # noqa: E402
import sys as _sys  # noqa: E402
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))

import types

from bot.memory.d2r_objects import (OBJECTS, MemObjects, Situation,
                                    WorldObject, worth_it)


def obj(cls, mode=0, interact=0, x=10.0, y=0.0, oid=1):
    return WorldObject(0, cls, oid, mode, x, y, interact)


def test_table_covers_what_the_user_named():
    kinds = {c: k for c, (k, _) in OBJECTS.items()}
    assert kinds[139] == "chest"             # act 1 chest
    assert kinds[106] == "rack" and kinds[104] == "stand"
    assert kinds[155] == "container"         # "hidden stash" = the rock
    assert kinds[174] == "container"         # loose rock
    assert kinds[2] == "shrine" and kinds[130] == "well"
    for bad in (11, 455, 250, 467):          # exploding barrel/chest, traps
        assert bad not in OBJECTS


def test_decisions():
    s = Situation(hp_pct=100, mana_pct=100, keys=0)
    assert worth_it(obj(139), s, 0)[0]
    assert not worth_it(obj(139, mode=2), s, 0)[0]
    assert not worth_it(obj(139, interact=0x80), s, 0)[0]      # locked
    assert worth_it(obj(139, interact=0x80), Situation(keys=3), 0)[0]
    assert not worth_it(obj(139, interact=0x04),
                        Situation(hp_pct=50), 0)[0]            # trapped
    # shrines by type
    assert worth_it(obj(2, interact=15), s, 0)[0]              # experience
    for bad in (19, 20, 21, 22, 17):
        assert not worth_it(obj(2, interact=bad), s, 0)[0]
    assert not worth_it(obj(2, interact=2), s, 0)[0]           # health, full
    assert worth_it(obj(2, interact=2), Situation(hp_pct=60), 0)[0]
    # unknown type: only with good life
    assert worth_it(obj(2, interact=0), s, 0)[0]
    assert not worth_it(obj(2, interact=0), Situation(hp_pct=60), 0)[0]
    # a running experience/skill buff is not overwritten by armor
    assert not worth_it(obj(2, interact=6), Situation(buff_until=50), 10)[0]
    assert worth_it(obj(2, interact=15), Situation(buff_until=50), 10)[0]


class Unit:
    def __init__(self, cls, oid, x, y, mode=0):
        self.cls, self.id, self.x, self.y, self.mode = cls, oid, x, y, mode
        self.addr = 0x1000 + oid


class FakeReader:
    screen_h = 1080

    def __init__(self, units):
        self.us = units
        self.src = types.SimpleNamespace(
            pointer=lambda a: 0x9000, read_or_none=lambda a, n: bytes(n))

    def units(self, types_, with_stats=False):
        return list(self.us)

    def player(self):
        return types.SimpleNamespace(x=0.0, y=0.0)

    def world_to_screen(self, wx, wy, px, py):
        return 960 + wx * 10, 540 + wy * 10


def test_sweep_opens_nearest_first_and_skips_open_ones():
    chest = Unit(139, 1, 8, 0)
    rock = Unit(155, 2, 4, 0)
    done = Unit(106, 3, 2, 0, mode=2)
    r = FakeReader([chest, rock, done])
    clicked = []

    def click(x, y, button="left"):
        target = min((u for u in r.us if u.mode == 0),
                     key=lambda u: abs(960 + u.x * 10 - x))
        clicked.append(target.cls)
        target.mode = 2
    inp = types.SimpleNamespace(click=click, yield_if_priority=lambda: False)
    mo = MemObjects(r, inp, sleep=lambda s: None,
                    log_path="/tmp/objects_test.jsonl")
    assert mo.sweep() == 2
    assert clicked == [155, 139]             # rock (nearer) then chest


def test_sweep_stops_for_monsters_and_in_town():
    r = FakeReader([Unit(139, 1, 8, 0)])
    inp = types.SimpleNamespace(click=lambda *a, **k: None,
                                yield_if_priority=lambda: False)
    mo = MemObjects(r, inp, threats=lambda: ["zombie"],
                    sleep=lambda s: None, log_path="/tmp/objects_test.jsonl")
    assert mo.sweep() == 0
    mo = MemObjects(r, inp, in_town=lambda: True, sleep=lambda s: None,
                    log_path="/tmp/objects_test.jsonl")
    assert mo.sweep() == 0


def test_gives_up_on_a_chest_that_will_not_open():
    r = FakeReader([Unit(139, 1, 8, 0)])
    clicks = []
    inp = types.SimpleNamespace(click=lambda *a, **k: clicks.append(a),
                                yield_if_priority=lambda: False)
    mo = MemObjects(r, inp, sleep=lambda s: None,
                    log_path="/tmp/objects_test.jsonl")
    assert mo.sweep(budget_sec=60) == 0
    assert len(clicks) == 2                  # two tries, then left alone
    assert mo.sweep(budget_sec=60) == 0 and len(clicks) == 2

if __name__ == "__main__":
    from tests._selfrun import run
    raise SystemExit(run(globals()))
