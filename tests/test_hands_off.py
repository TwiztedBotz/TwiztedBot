"""
2026-12-20: at level 60+ the bot's gear is hands off (endgame gear is the
user's), so the town plan never sold, stashed or dropped a single piece.
The bag filled with gear and the boss gate said "no room for the drop" on
every run -- 206 skipped runs in a row; each town trip did 0 actions.

Now hands off still never sells, drops, equips, identifies or buys gear,
but what it keeps goes to the stash, and the readiness/boss gate no longer
counts gear the bot will not wear. A boss gate that still refuses the
area three times in a game pauses the bot instead of skipping in silence.
"""

import os
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bot.gear import BuildProfile                                # noqa: E402
from bot.memory.d2r_items import Inventory, OwnedItem, code_to_cls  # noqa: E402
from bot.readiness import assess                                 # noqa: E402

NS = types.SimpleNamespace


def _item(code, **kw):
    base = dict(addr=0, cls=code_to_cls(code), id=0, mode=0, quality=2,
                flags=0x10, body=0, page=0, x=0, y=0, stats={}, layered={})
    base.update(kw)
    return OwnedItem(**base)


def _inventory():
    items = [
        _item("sst", mode=1, body=4, x=4, stats={23: 1, 24: 5}),
        _item("rin", id=1, x=0, y=0, quality=4, stats={19: 10}),
        _item("r01", id=2, x=1, y=0),
        _item("hax", id=3, x=2, y=0, quality=3,
              stats={21: 3, 22: 6, 72: 31, 73: 31}),
        _item("hp1", id=4, x=9, y=5),
    ]
    return Inventory(items=items, level=68, strength=60, dexterity=55,
                     gold=239412, char_class="sorceress")


def test_hands_off_stashes_what_it_keeps_but_will_not_equip_or_sell():
    inv = _inventory()
    prof = BuildProfile(char_class="sorceress")
    r = assess(inv, prof, hands_off=True)
    codes = lambda xs: sorted(d.item.info.code for d in xs)
    assert codes(r.plan.stash) == ["r01"]
    assert r.plan.equip == [] and r.plan.sell == [] and r.plan.drop == []
    assert r.plan.identify == []
    # the boss gate no longer waits for gear the bot will not put on
    assert not any("better gear" in x for x in r.boss_reasons), \
        r.boss_reasons
    # with gear managed the same bag does hold the gate
    r2 = assess(inv, prof)
    assert any("better gear" in x for x in r2.boss_reasons), \
        r2.boss_reasons


def test_accidental_pickups_are_sold_in_hands_off_mode():
    """2026-12-20: "sometimes it will accidentally pick up items and its
    almost like it knows they are there but wont move/sell them". In hands
    off mode the gear plan turned sell/drop into keep; now a gear item the
    pickit would leave on the ground is sold in town."""
    from tests.test_town import SimGame, make_town
    g = SimGame()
    g.level = 69
    g.gold = 239412
    g.add("crs", mode=1, body=4, x=4, quality=2, stats={194: 4})
    g.add("sbw", x=0, y=0, quality=4)                       # magic bow: junk
    g.add("pax", x=4, y=0, quality=7)                       # unique off list
    g.add("uap", x=2, y=0, quality=7, stats={31: 141})      # Shako: on list
    g.add("cm1", x=6, y=0, quality=4, stats={7: 11})        # charm
    # 2026-12-20: four unid magic rings piled up in the bag -- the pickit
    # always takes jewellery, but hands off may not identify or sell it
    g.add("rin", x=1, y=1, quality=4, ident=False)
    g.add("rin", x=3, y=1, quality=4, ident=False)
    t = make_town(g)
    t.hands_off = "level 69 (60+): endgame gear is yours"
    _inv, plan, _need = t.plan("town")
    sell = [d.item.info.code for d in plan.sell]
    keep = [d.item.info.code for d in plan.keep]
    stash = [d.item.info.code for d in plan.stash]
    assert "sbw" in sell and "pax" in sell, (sell, keep, stash)
    assert "uap" in stash and "pax" not in stash, (sell, keep, stash)
    assert "cm1" in keep and "sbw" not in keep, (sell, keep, stash)
    assert sell.count("rin") == 2 and "rin" not in keep \
        and "rin" not in stash, (sell, keep, stash)
    assert all("accidental pickup" in d.reason
               for d in plan.sell if d.item.info.code in ("sbw", "pax", "rin"))


def test_hands_off_still_sells_surplus_supplies():
    """2026-12-21 01:24: the hands-off branch moved EVERY sell into keep,
    so surplus potions and arrows sat in the bag until the boss gate
    paused the bot ("no room for the drop", 2 cells free). Supplies are
    not gear: their sells stay."""
    from tests.test_town import SimGame, make_town
    g = SimGame()
    g.level = 69
    g.gold = 50000
    g.add("cap", mode=1, body=1, x=1, stats={31: 3, 72: 10, 73: 10})
    g.add("sst", mode=1, body=4, x=4, quality=4, stats={23: 1, 24: 5})
    g.add("mbl", mode=1, body=8, x=0)
    for s in range(12):                          # a full belt: no refills
        g.add("hp5" if s % 4 < 3 else "mp5", mode=2, x=s)
    for i in range(4):
        g.add("hp5", x=i, y=3)
    g.add("aqv", x=5, y=3)                       # arrows, no bow
    t = make_town(g)
    t.hands_off = "level 69 (60+): endgame gear is yours"
    _inv, plan, _need = t.plan("town")
    sell = [d.item.info.code for d in plan.sell]
    keep = [d.item.info.code for d in plan.keep]
    assert sell.count("hp5") == 4 and "aqv" in sell, (sell, keep)
    assert "hp5" not in keep and "aqv" not in keep, (sell, keep)


def test_hands_off_sells_an_unid_accidental_pickup_without_identifying():
    """2026-12-21 01:15 live: a magic wsd picked up by accident sat in the
    bag -- the plan said sell, but sell() refused unid magic ("identify it
    first"), and hands off may not identify: every town trip failed it."""
    from tests.test_town import SimGame, make_town
    g = SimGame()
    g.level = 69
    g.gold = 5000
    g.add("cap", mode=1, body=1, x=1, stats={31: 3, 72: 10, 73: 10})
    g.add("sst", mode=1, body=4, x=4, quality=4, stats={23: 1, 24: 5})
    g.add("ibk", x=8, y=0, stats={70: 10})          # ID tome: guard active
    junk = g.add("cap", x=2, y=2, quality=4, ident=False, stats={31: 1})
    t = make_town(g)
    t.hands_off = "level 69 (60+): endgame gear is yours"
    rep = t.run()
    assert junk not in g.items and not junk.identified, (rep.done, rep.failed)


def test_the_gear_advisor_names_better_gear_without_touching_it():
    """Hands off: read-only advice -- once per game, in the log."""
    import logging
    from bot.fsm import BotEngine, logger as fsm_logger
    from bot.memory.d2r_items import Inventory
    inv = _inventory()
    real = Inventory.read
    Inventory.read = classmethod(
        lambda cls, r, char_class="sorceress", max_age=0.0: inv)
    seen = []

    class H(logging.Handler):
        def emit(self, rec):
            seen.append(rec.getMessage())
    prof = BuildProfile(char_class="sorceress")
    eng = NS(d2r=object(), mem_nav=NS(_game=5), character=prof,
             cfg=NS(character_level=68))
    town = NS(prof=prof, hands_off="level 68 (60+): endgame gear is yours")
    h, old = H(), fsm_logger.level
    fsm_logger.addHandler(h)
    fsm_logger.setLevel(logging.INFO)
    try:
        BotEngine._gear_advisor(eng, town, prof)
        BotEngine._gear_advisor(eng, town, prof)     # once per game
        eng.mem_nav._game = 6
        BotEngine._gear_advisor(eng, town, prof)     # a new game: again
    finally:
        fsm_logger.removeHandler(h)
        fsm_logger.setLevel(old)
        Inventory.read = real
    said = [x for x in seen if x.startswith("GEAR ADVISOR")]
    assert len(said) == 2, said
    assert "ring" in said[0].lower() or "rin" in said[0].lower(), said[0]


def test_a_stuck_boss_gate_pauses_after_three_town_trips():
    from bot.quest_runner import QuestRunner
    r = QuestRunner.__new__(QuestRunner)
    nav = NS(_game=7)
    calls = []
    r.on_gate_stall = lambda area, why: calls.append((area, why))
    assert not r._gate_stalled(nav, 37, "no room for the drop")
    assert not r._gate_stalled(nav, 37, "no room for the drop")
    assert not calls
    assert r._gate_stalled(nav, 37, "no room for the drop")
    assert calls == [(37, "no room for the drop")]
    # a new game starts over; another area has its own count
    assert not r._gate_stalled(NS(_game=8), 37, "x")
    assert not r._gate_stalled(nav, 38, "x")


if __name__ == "__main__":
    from tests._selfrun import run
    raise SystemExit(run(globals()))
