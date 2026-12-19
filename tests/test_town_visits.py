"""
Town trips visit a vendor only when there is something to do there (user,
2026-12-19: "Town trips can be adjusted to only visit the vendor that is
necessary, if we don't need to repair or shop for melee weapons or armor we
can skip visiting the blacksmith, and so on").

2026-12-17..19 the bot walked to Akara and Charsi only to look at their
stock 234 times (13 looks found an upgrade), and went to the smith for any
lost durability point (21 repairs, most "1 items for 0 gold").
"""

import os
import sys
import time
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bot.memory import d2r_town as T                               # noqa: E402
from bot.memory.d2r_items import Inventory, OwnedItem, code_to_cls  # noqa: E402


def worn(code, dur, maxdur, slot_body=3):
    return OwnedItem(addr=0, cls=code_to_cls(code), id=hash((code, dur)),
                     mode=1, quality=4, flags=0x10, body=slot_body,
                     page=0xFF, x=0, y=0, stats={72: dur, 73: maxdur})


def test_the_smith_only_for_real_wear():
    inv = Inventory(items=[worn("stu", 25, 26), worn("hlm", 30, 30, 1)])
    assert T.MemTown._worn_gear(inv) == []
    tired = worn("stu", 18, 26)                     # below 3/4
    inv.items.append(tired)
    assert [i.id for i in T.MemTown._worn_gear(inv)] == [tired.id]
    # no durability at all (indestructible, max 0): never a reason
    inv2 = Inventory(items=[worn("stu", 0, 0)])
    assert T.MemTown._worn_gear(inv2) == []
    assert T.MemTown._worn_gear(None) == []


def _town():
    t = T.MemTown.__new__(T.MemTown)
    t.hands_off = False
    t.capture = t.templates = object()
    t.nav = types.SimpleNamespace(area=lambda: 1, _game=1)
    t.merc_needed = lambda: False
    t.interrupted = lambda: False
    t.close_panels = lambda: None
    opened = []
    t.open_trade = lambda npc, once_per_game=False: opened.append(npc) or 1
    t.vendor_stock = lambda addr: []
    t.log = lambda *a, **k: None
    from bot.gear import BuildProfile
    t.prof = BuildProfile()
    return t, opened


def test_a_vendor_is_not_walked_to_again_just_to_look():
    t, opened = _town()
    inv = Inventory(items=[], level=47, gold=150000)
    t.inv = lambda: inv
    rep = T.TownReport()
    assert t._wants_shop(inv)
    t._shopped_this_trip = set()
    t.shop(rep)
    assert opened == ["akara", "charsi"]
    # the next trip, a minute later: nothing to look at
    t._shopped_this_trip = set()
    assert not t._wants_shop(inv)
    t.shop(rep)
    assert opened == ["akara", "charsi"]
    # a level up: their stock may hold something she can use now
    inv.level = 48
    assert t._wants_shop(inv)
    t._shopped_this_trip = set()
    t.shop(rep)
    assert opened == ["akara", "charsi"] * 2
    # ten minutes later: one more look each
    t._shop_seen = {v: (time.monotonic() - T.MemTown.SHOP_VISIT_SEC - 1, 48)
                    for v in ("akara", "charsi")}
    t._shopped_this_trip = set()
    t.shop(rep)
    assert opened == ["akara", "charsi"] * 3


def test_a_vendor_visited_anyway_counts_as_looked_at():
    t, opened = _town()
    inv = Inventory(items=[], level=47, gold=150000)
    t.inv = lambda: inv
    # Charsi was open for a repair this trip: her stock was looked at
    t._shop_open_vendor("charsi", 1, T.TownReport())
    assert t._shop_due(inv) == ["akara"]


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
