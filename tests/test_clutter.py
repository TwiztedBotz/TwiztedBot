"""
Clutter, on the bag the user saw at 2026-11-15 18:31 (remote `inventory`):
Tome of Town Portal 20 and Tome of Identify 20, plus 2 loose TP and 7 loose
ID scrolls, two key stacks (12 + 9), an antidote potion, 2 mana + 2 healing
potions in the bag and a full belt (4 + 4).

User: "We do not want more than a full tome of tp scrolls or id scrolls
every town visit the bot buys more even if they are full cluttering the
inventory, same with potions. This causes the overburdened issue." --
"And keys".
"""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))

from bot.gear import BuildProfile, clutter_reason, pickup_clutter, plan_gear  # noqa: E402
from bot.memory.d2r_items import Inventory, OwnedItem, code_to_cls      # noqa: E402
from bot.readiness import plan_supplies                                 # noqa: E402

FAILS = []


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if detail else ""))
    if not cond:
        FAILS.append(name)


_id = [1000]


def it(code, mode=0, x=0, y=0, qty=None, body=0):
    _id[0] += 1
    stats = {70: qty} if qty is not None else {}
    return OwnedItem(addr=0, cls=code_to_cls(code), id=_id[0], mode=mode,
                     quality=2, flags=0x10, body=body,
                     page=0xFF if mode == 1 else 0, x=x, y=y,
                     stats=stats, layered={})


def live_1831(tp=20, idb=20, gold=10132):
    bag = [it("tbk", x=0, y=0, qty=tp), it("ibk", x=0, y=2, qty=idb),
           it("key", x=3, y=0, qty=12), it("key", x=9, y=1, qty=9),
           it("yps", x=7, y=1),
           it("mp1", x=5, y=0), it("mp1", x=5, y=1),
           it("hp1", x=6, y=0), it("hp1", x=6, y=1)]
    bag += [it("tsc", x=9, y=2), it("tsc", x=7, y=3)]
    bag += [it("isc", x=8, y=k % 4) for k in range(4)]
    bag += [it("isc", x=9, y=0), it("isc", x=9, y=3), it("isc", x=7, y=2)]
    belt = [it(c, mode=2, x=i) for i, c in enumerate(
        ["hp1", "hp1", "mp1", "mp1", "hp1", "hp1", "mp1", "mp1"])]
    worn = [it("lbl", mode=1, body=8)]          # sash: 2 rows
    return Inventory(items=bag + belt + worn, level=11, strength=38,
                     dexterity=26, gold=gold)


def test_full_tomes_buy_nothing():
    need = plan_supplies(live_1831(), columns=("hp", "hp", "mp", "mp"))
    check("full tomes + loose scrolls: no TP bought",
          not need.fill_tp and need.tp_scrolls == 0 and not need.tp_tome,
          need.as_dict())
    check("full tomes + loose scrolls: no ID bought",
          not need.fill_id and need.id_scrolls == 0 and not need.id_tome,
          need.as_dict())
    check("full belt + 2/2 in the bag: no potions bought",
          need.hp == 0 and need.mp == 0, need.as_dict())


def test_half_tome_fills_once():
    need = plan_supplies(live_1831(tp=12), columns=("hp", "hp", "mp", "mp"))
    check("TP tome at 12 (2 loose beside it): fill the tome",
          need.fill_tp, need.as_dict())
    poor = plan_supplies(live_1831(tp=3, gold=900),
                         columns=("hp", "hp", "mp", "mp"))
    check("low gold, TP tome at 3: singles only up to 5, into the tome",
          not poor.fill_tp and poor.tp_scrolls == 2, poor.as_dict())


def test_loose_scrolls_keys_antidote_are_sold():
    inv = live_1831()
    plan = plan_gear(inv, BuildProfile(char_class="sorceress"), where="town")
    sold = [d.item.info.code for d in plan.sell + plan.drop]
    check("all 9 loose scrolls go", sold.count("tsc") == 2
          and sold.count("isc") == 7, sold)
    check("the 9-key stack goes, the 12-key stack stays",
          sold.count("key") == 1 and
          next(d.item for d in plan.sell + plan.drop
               if d.item.info.code == "key").quantity == 9, sold)
    check("the antidote potion goes", "yps" in sold, sold)
    kept = [d.item.info.code for d in plan.keep]
    check("both tomes stay", "tbk" in kept and "ibk" in kept, kept)
    check("bag potions stay", kept.count("mp1") == 2 and
          kept.count("hp1") == 2, kept)


def test_no_tome_keeps_a_few_scrolls():
    inv = Inventory(items=[it("tsc", x=i) for i in range(7)], level=3,
                    gold=100)
    loose = [clutter_reason(i, inv) for i in inv.items]
    check("no tome: 5 loose TP scrolls kept, 2 more are clutter",
          loose.count(None) == 5, loose)


def test_pickups():
    inv = live_1831()
    check("tome full: TP scroll on the ground is left",
          pickup_clutter("tsc", inv) is not None)
    check("21 keys: key on the ground is left",
          pickup_clutter("key", inv) is not None)
    check("antidote left", pickup_clutter("yps", inv) is not None)
    half = live_1831(tp=15)
    check("TP tome at 15: a TP scroll is picked (it goes into the tome)",
          pickup_clutter("tsc", half) is None)
    few = Inventory(items=[it("key", qty=5)], level=5)
    check("5 keys: a key is picked", pickup_clutter("key", few) is None)
    check("anything else is not clutter", pickup_clutter("hp1", inv) is None)


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
    print("\nALL PASS" if not FAILS else f"\n{len(FAILS)} FAILED: {FAILS}")
    sys.exit(1 if FAILS else 0)
