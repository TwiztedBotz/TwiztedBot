"""
Vendor shopping: what to buy for the build, and only with spare gold.
Stock modelled on Akara's staves seen on 2026-11-15 (Misc/Weapons tabs).
"""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))

from bot.memory.d2r_items import Inventory, OwnedItem, code_to_cls  # noqa: E402
from bot.shopping import budget, candidates, pick                    # noqa: E402

FAILS = []


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if detail else ""))
    if not cond:
        FAILS.append(name)


_id = [700]


def it(code, mode=0, body=0, quality=2, stats=None, layered=None, page=0,
       store=False, x=0, y=0):
    _id[0] += 1
    return OwnedItem(addr=0, cls=code_to_cls(code), id=_id[0], mode=mode,
                     quality=quality, flags=0x10 | (0x2000 if store else 0),
                     body=body, page=0xFF if mode == 1 else page, x=x, y=y,
                     stats=dict(stats or {}), layered=dict(layered or {}))


def me(gold=1300, level=6):
    return Inventory(items=[
        it("sst", mode=1, body=4, quality=2, stats={23: 1, 24: 5},
           layered={(107, 36): 1}),                      # +1 Fire Bolt
        it("cap", mode=1, body=1, quality=1, stats={31: 3}),
        it("lea", mode=1, body=3, quality=1, stats={31: 12}),
        it("rin", mode=1, body=6, quality=4, stats={19: 10, 89: 1}),
        it("rin", mode=1, body=7, quality=4, stats={19: 10, 79: 29}),
        it("lbl", mode=1, body=8, stats={31: 2}),
    ], level=level, strength=21, dexterity=25, gold=gold)


def stock():
    return [
        it("sst", quality=4, store=True, page=1, stats={23: 1, 24: 5},
           layered={(107, 39): 2, (107, 37): 2}),   # +2 Ice Bolt +2 Warmth
        it("sst", quality=4, store=True, page=1, stats={23: 1, 24: 5},
           layered={(107, 43): 3}),                 # +3 Telekinesis
        it("sst", quality=2, store=True, page=1, stats={23: 1, 24: 5}),
        it("buc", quality=2, store=True, page=0, stats={31: 5}),
        it("skp", quality=2, store=True, page=0, stats={31: 9}),  # skull cap
        it("hp1", store=True, page=3, x=9, y=6),
    ]


def test_candidates():
    c = candidates(me(), stock())
    print([x.describe() for x in c])
    codes = [(x.item.info.code, x.slot) for x in c]
    check("+2 Ice Bolt staff is the top upgrade for a cold/fire sorc",
          c and c[0].slot == "right_hand"
          and (107, 39) in c[0].item.layered, c[0].describe() if c else c)
    check("plain staff and +3 Telekinesis are not upgrades",
          sum(1 for x in c if x.slot == "right_hand") == 1, codes)
    check("buckler is not bought (staff is two-handed)",
          ("buc", "left_hand") not in codes, codes)
    check("potions are never 'gear'", all(x.item.info.code != "hp1"
                                         for x in c))
    sk = [x for x in c if x.item.info.code == "skp"]
    check("skull cap (9 def) vs crude cap (3 def) is below the 5-point bar",
          not sk, [x.describe() for x in sk])


def test_budget_and_pick():
    inv = me(gold=3500, level=6)
    b = budget(inv)
    check("reserve kept for potions/repairs (300 + 150/level)",
          b == 3500 - (300 + 150 * 6), b)
    c = candidates(inv, stock())
    for x in c:
        x.price = 6420
    check("too expensive: nothing bought", pick(c, b) == [])
    for x in c:
        x.price = 400
    got = pick(c, b)
    check("affordable: the staff is bought", got and got[0].slot ==
          "right_hand", [g.describe() for g in got])
    for x in c:
        x.price = None
    check("no price read: nothing bought", pick(c, 10 ** 6) == [])


if __name__ == "__main__":
    test_candidates()
    test_budget_and_pick()
    print("\n%d failures" % len(FAILS))
    sys.exit(1 if FAILS else 0)
