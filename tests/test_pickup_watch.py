"""
Bag pickup watch (bot/valuables.PickupWatch). 2026-12-20: "Valuable items
tracker: it misses some items. Items the user picks up by hand are not
tracked at all." The tracker only saw MemLoot's own pickups; new item ids
in the bag (read from memory) are recorded whoever picked them up.
"""

import os
import sys
import tempfile
import threading
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bot.valuables import PickupTracker, PickupWatch, ValuableLog  # noqa: E402
from bot.memory.d2r_items import code_to_cls                   # noqa: E402

NS = types.SimpleNamespace


def _bag_item(iid, code, quality=2):
    return NS(id=iid, cls=code_to_cls(code), quality=quality, stats={},
              ethereal=False, info=NS(category="misc"))


def test_the_tracker_reports_items_new_in_the_bag():
    tr = PickupTracker()
    a, b = _bag_item(1, "hp1"), _bag_item(2, "r07")
    assert tr.new_items([a]) == []            # the first look: baseline
    new = tr.new_items([a, b])
    assert [i.id for i in new] == [2]
    assert tr.new_items([a, b]) == []         # seen already
    tr.reset()                                # a new game
    assert tr.new_items([b]) == []


def test_the_watch_skips_town_and_resets_on_a_new_game():
    from bot.memory.d2r_items import Inventory
    bags = [[_bag_item(1, "hp1")], [_bag_item(1, "hp1"), _bag_item(2, "r07")]]
    calls = []

    def fake_read(reader, char_class="sorceress", max_age=0.0):
        calls.append(reader)
        data = bags[min(len(calls) - 1, len(bags) - 1)]
        return NS(bag=lambda: data)
    real = Inventory.read
    Inventory.read = classmethod(lambda cls, r, char_class="sorceress",
                                 max_age=0.0: fake_read(r))
    try:
        nav = NS(in_town=lambda: False, area=lambda: 4, _game=1)
        e = NS(d2r=object(), mem_nav=nav)
        got = []
        w = PickupWatch(e, got.append)
        assert [i.id for i in w.sample()] == [1]
        assert [i.id for i in w.sample()] == [1, 2]
        # in town: nothing is watched (buys, withdrawals)
        nav.in_town = lambda: True
        assert w.sample() is None
        # a new game starts the baseline over
        nav.in_town = lambda: False
        nav._game = 2
        w.tracker.seen = {1, 2, 99}
        w.sample()                             # resets the tracker
        assert w.tracker.seen is None
        w.tracker.new_items(w.sample())
        assert w.tracker.seen == {1, 2}
    finally:
        Inventory.read = real


def test_an_item_in_the_bag_is_recorded_once_even_if_both_see_it():
    from bot.fsm import BotEngine
    from bot.build_id import identify
    d = tempfile.mkdtemp()
    eng = NS(
        character=identify(1, 8, [{"id": 36, "name": "Fire Bolt", "cls": 1,
                                   "hard": 7}], {}, "Testsorc"),
        cfg=NS(character_level=1),
        valuables=ValuableLog(os.path.join(d, "f.jsonl")),
        mem_nav=NS(_area=4))
    eng.area_name = lambda: BotEngine.area_name(eng)
    eng._loot_found = lambda item, reason: BotEngine._loot_found(
        eng, item, reason)
    item = _bag_item(501, "r07")
    BotEngine._bag_found(eng, item)           # the bag watch sees it first
    ground = NS(cls=code_to_cls("r07"), id=501, quality=2, kind="misc",
                stats={}, ethereal=False)
    BotEngine._loot_found(eng, ground, "picked")   # MemLoot's own report
    recs = eng.valuables.recent()
    assert len(recs) == 1, [r["item"] for r in recs]
    # another item is still recorded
    BotEngine._bag_found(eng, _bag_item(502, "r30"))
    assert len(eng.valuables.recent()) == 2


def test_a_new_bag_item_says_where_it_came_from():
    """2026-12-20: a magic Helm the rule had skipped (loot_decisions:
    "skip", "rule") sat in the bag with nothing saying how it got there.
    Every new bag item now records its provenance: the loot sweep (with
    the reason) or not the sweep (accidental click / by hand)."""
    import json
    from bot.fsm import BotEngine
    from bot.build_id import identify
    d = tempfile.mkdtemp()
    log_path = os.path.join(d, "loot_decisions.jsonl")
    eng = NS(
        character=identify(1, 8, [{"id": 36, "name": "Fire Bolt", "cls": 1,
                                   "hard": 7}], {}, "Testsorc"),
        cfg=NS(character_level=1),
        valuables=ValuableLog(os.path.join(d, "f.jsonl")),
        mem_nav=NS(_area=4),
        mem_loot=NS(log_path=log_path))
    eng.area_name = lambda: BotEngine.area_name(eng)
    eng._loot_found = lambda item, reason: BotEngine._loot_found(
        eng, item, reason)
    eng._note_bag_new = lambda it: BotEngine._note_bag_new(eng, it)

    class It(NS):
        def describe(self):
            return f"{self.info.category} #{self.id}"

    # the loot sweep picked a rune (confirmed: on_picked -> _loot_found)
    ground = NS(cls=code_to_cls("r07"), id=701, quality=2, kind="misc",
                stats={}, ethereal=False)
    BotEngine._loot_found(eng, ground, "rune #7")
    BotEngine._bag_found(eng, It(id=701, cls=code_to_cls("r07"), quality=2,
                                 stats={}, ethereal=False,
                                 info=NS(category="misc")))
    # an item just appeared in the bag: nothing in the sweep picked it
    BotEngine._bag_found(eng, It(id=702, cls=code_to_cls("hlm"), quality=4,
                                 stats={"31": 18}, ethereal=False,
                                 info=NS(category="armor")))
    recs = [json.loads(ln) for ln in open(log_path, encoding="utf-8")]
    bag = {r["id"]: r for r in recs if r["decision"] == "bag_new"}
    assert "loot sweep: rune #7" in bag[701]["reason"], bag
    assert "not the loot sweep" in bag[702]["reason"], bag
    assert bag[702]["cls"] == code_to_cls("hlm") and bag[702]["quality"] == 4
    assert bag[702]["stats"] == {"31": 18}


def test_the_watch_thread_hands_new_items_over():
    from bot.memory.d2r_items import Inventory
    real = Inventory.read
    Inventory.read = classmethod(lambda cls, r, char_class="sorceress",
                                 max_age=0.0: NS(bag=lambda: data))
    try:
        data = [_bag_item(1, "hp1")]
        got, done = [], threading.Event()

        def on_item(it):
            got.append(it.id)
            done.set()
        e = NS(d2r=object(), mem_nav=NS(in_town=lambda: False,
                                        area=lambda: 4, _game=3))
        w = PickupWatch(e, on_item)
        w.EVERY = 0.01
        w.start()
        w.stop_flag.wait(0.05)
        data.append(_bag_item(9, "r07"))
        done.wait(2.0)
        w.stop_flag.set()
        w.join(1.0)
        assert got == [9], got
    finally:
        Inventory.read = real


if __name__ == "__main__":
    from tests._selfrun import run
    raise SystemExit(run(globals()))
