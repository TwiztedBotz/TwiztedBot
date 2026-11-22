"""
Gear decisions and readiness, on the user's real situation of 2026-11-15:
fighting Blood Raven with an empty belt, a broken cap, an unidentified ring
in the bag and junk filling the inventory. Also the inventory walk from
memory (fake process).
"""

import os
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))

from fake_d2r import BLOCK, PLAYER_STATS, SIDE, FakeGame          # noqa: E402
from bot.gear import BuildProfile, plan_gear, potential_score      # noqa: E402
from bot.memory import d2r                                         # noqa: E402
from bot.memory.d2r import D2RReader                               # noqa: E402
from bot.memory.d2r_items import (Inventory, OwnedItem, code_to_cls,  # noqa: E402
                                  item_info, items_of)
from bot.readiness import assess, plan_supplies                    # noqa: E402

FAILS = []


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if detail else ""))
    if not cond:
        FAILS.append(name)


_next_id = [100]


def item(code, mode=0, x=0, y=0, body=0, quality=2, identified=True,
         stats=None, layered=None, page=0):
    _next_id[0] += 1
    flags = 0x10 if identified else 0
    if mode == 1:
        page = 0xFF
    return OwnedItem(addr=0, cls=code_to_cls(code), id=_next_id[0], mode=mode,
                     quality=quality, flags=flags, body=body, page=page,
                     x=x, y=y, stats=dict(stats or {}),
                     layered=dict(layered or {}))


def blood_raven_inventory():
    """What the character carried when it walked into Blood Raven."""
    items = [
        item("cap", mode=1, body=1, x=1, stats={31: 3, 72: 0, 73: 3}),
        item("qui", mode=1, body=3, x=3, stats={31: 9, 72: 15, 73: 20}),
        item("sst", mode=1, body=4, x=4, quality=4,
             stats={23: 1, 24: 5, 72: 18, 73: 20}, layered={(107, 36): 1}),
        # bag
        item("rin", x=5, y=3, quality=4, identified=False,
             stats={19: 10, 89: 1}),
        item("hax", x=4, y=0, quality=3, stats={21: 3, 22: 6, 72: 31, 73: 31}),
        item("buc", x=6, y=0, stats={31: 5, 72: 12, 73: 12}),
        item("sbw", x=0, y=0, stats={23: 1, 24: 4}),
        item("lea", x=2, y=0, stats={31: 14, 72: 24, 73: 24}),
        item("tsc", x=9, y=3),
    ]
    return Inventory(items=items, level=5, strength=21, dexterity=25,
                     gold=206, char_class="sorceress")


def test_blood_raven_case():
    inv = blood_raven_inventory()
    prof = BuildProfile()
    plan = plan_gear(inv, prof, where="town")
    s = plan.summary()
    print(s)
    rep = [d.item.info.code for d in plan.repair]
    check("broken cap is still the best helm -> repair, not thrown",
          "cap" in rep and not any(d.item.info.code == "cap"
                                   for d in plan.sell + plan.drop), rep)
    eq = {d.item.info.code: d.slot for d in plan.equip}
    check("unidentified ring goes on an empty ring slot", eq.get("rin") in
          ("right_ring", "left_ring"), eq)
    check("ring is identified first",
          any(d.item.info.code == "rin" for d in plan.identify))
    check("staff (+1 Fire Bolt) beats hand axe + buckler",
          "hax" not in eq and "buc" not in eq, eq)
    check("leather armor (14 def) replaces quilted (9 def)",
          eq.get("lea") == "torso", eq)
    sold = sorted(d.item.info.code for d in plan.sell)
    check("junk is sold in town (gold 206, far below the cap)",
          {"hax", "buc", "sbw", "qui"} <= set(sold), sold)
    check("scroll is never thrown", "tsc" not in sold)

    r = assess(inv, prof, hp_pct=100)
    print(r.as_dict())
    check("empty belt -> town, urgent", r.go_town and r.urgent, r.reasons)
    check("boss gate closed", not r.boss_ok, r.boss_reasons)
    check("boss gate names the broken gear",
          any("broken" in x for x in r.boss_reasons))

    need = plan_supplies(inv, plan)
    # columns hp, hp, mp, rv: one row = 2 healing + 1 mana (+ the rejuv
    # column, which is never bought); 206 gold buys no bag reserve
    check("supplies: 2 hp + 1 mp for a 1-row belt (no belt worn)",
          need.hp == 2 and need.mp == 1, need.as_dict())
    check("supplies: one identify scroll for the ring", need.id_scrolls == 1,
          need.as_dict())


def test_second_ring_fills_other_slot():
    inv = Inventory(items=[
        item("rin", mode=1, body=6, x=6, quality=4, stats={19: 10, 89: 1}),
        item("rin", x=0, y=0, quality=4, identified=False,
             stats={19: 10, 79: 29}),
    ], level=5, gold=197)
    plan = plan_gear(inv)
    eq = [(d.item.info.code, d.slot, d.replaces) for d in plan.equip]
    check("gold-find ring goes to the empty left ring slot, nothing swapped",
          eq == [("rin", "left_ring", None)], eq)


def test_third_ring_replaces_weakest():
    weak = item("rin", mode=1, body=6, x=6, quality=4, stats={89: 1})
    strong = item("rin", mode=1, body=7, x=7, quality=4, stats={80: 20})
    new = item("rin", x=0, y=0, quality=4, stats={105: 10, 39: 20})
    inv = Inventory(items=[weak, strong, new], level=10, gold=5000)
    plan = plan_gear(inv)
    eq = [(d.item.id, d.slot, d.replaces.id if d.replaces else None)
          for d in plan.equip]
    check("third ring replaces the weakest (right ring)",
          eq == [(new.id, "right_ring", weak.id)], eq)
    check("replaced ring is thrown, not the strong one",
          [d.item.id for d in plan.sell] == [weak.id],
          [d.item.describe() for d in plan.sell])


def test_throw_sell_or_drop():
    junk = item("hax", x=0, y=0, stats={21: 3, 22: 6})
    staff = item("sst", mode=1, body=4, x=4, stats={23: 1, 24: 5},
                 layered={(107, 36): 1})
    poor = Inventory(items=[staff, junk], level=5, gold=300)
    rich = Inventory(items=[staff, junk], level=5, gold=4000)
    capped = Inventory(items=[staff, junk], level=5, gold=49800)
    p1 = plan_gear(poor, where="field")
    p2 = plan_gear(rich, where="field")
    p3 = plan_gear(capped, where="town")
    check("field, little gold: keep junk to sell in town",
          [d.item.id for d in p1.sell] == [junk.id] and not p1.drop)
    check("field, comfortable gold: drop junk to keep going",
          [d.item.id for d in p2.drop] == [junk.id] and not p2.sell)
    check("town, gold at the cap: selling wastes it, drop",
          [d.item.id for d in p3.drop] == [junk.id])
    # user, 19:06: "it dropped a rare item" -- magic and better go to town
    rare = item("lea", quality=6, identified=False, stats={31: 12})
    magic = item("spr", quality=4, identified=False, stats={21: 5, 22: 8})
    rich2 = Inventory(items=[staff, junk, rare, magic], level=11, gold=13000)
    p4 = plan_gear(rich2, where="field")
    dropped = {d.item.id for d in p4.drop}
    check("field, comfortable gold: rare and magic are never dropped",
          rare.id not in dropped and magic.id not in dropped
          and junk.id in dropped, [d.item.describe() for d in p4.drop])


def test_keepers():
    staff = item("sst", mode=1, body=4, x=4, stats={23: 1, 24: 5})
    uniq = item("cap", x=0, y=0, quality=7, identified=False, stats={31: 5})
    rune = item("r01", x=2, y=0)
    gem = item("gcv", x=3, y=0)
    sock = item("lea", x=4, y=0, stats={31: 14, 194: 2})
    sock.flags |= 0x800
    necro = item("ne1", x=6, y=0, quality=4, layered={(83, 2): 2})
    later = item("rin", x=8, y=0, quality=4, stats={105: 10})
    inv = Inventory(items=[staff, uniq, rune, gem, sock, necro, later],
                    level=5, strength=20, gold=500)
    plan = plan_gear(inv)
    st = {d.item.info.code: d.reason for d in plan.stash}
    print(st)
    check("unique kept", "cap" in st or any(d.item.info.code == "cap"
                                             for d in plan.equip))
    check("rune and gem stashed", "r01" in st and "gcv" in st)
    sold = [d.item.info.code for d in plan.sell]
    check("necro head sold: you do not play a necromancer (user, 12:39)",
          "ne1" in sold and "ne1" not in st, sold)
    from bot.gear import KeepRules
    prof2 = BuildProfile(keep=KeepRules(my_classes=["sorceress",
                                                    "necromancer"]))
    st2 = {d.item.info.code for d in plan_gear(inv, prof2).stash}
    check("...but kept when necromancer is in my_classes", "ne1" in st2)
    check("socketed base kept unless worn",
          "lea" in st or any(d.item.info.code == "lea" for d in plan.equip))


def test_item_table():
    i = item_info(code_to_cls("sst"))
    check("short staff is two-handed 1-5", i.two_handed and i.dmg2 == (1, 5))
    check("ring fits two slots", item_info(code_to_cls("rin")).slots ==
          ("right_ring", "left_ring"))
    check("sash", item_info(code_to_cls("lbl")).slots == ("belt",))
    check("orb is sorceress-only",
          item_info(code_to_cls("ob1")).class_only == "sorceress")


def test_items_from_memory():
    g = FakeGame()
    player = g.unit(0, 0, 1, 1, 1, 5000, 5000, SIDE, base_stats=PLAYER_STATS)
    inv = g.alloc(0x40)
    g.put("<Q", player + 0x90, inv)
    specs = [  # cls code, mode, x, y, body, page, quality, flags, stats
        ("cap", 1, 1, 0, 1, 0xFF, 2, 0x10, {31: 3, 72: 0, 73: 3}),
        ("rin", 0, 5, 3, 0, 0, 4, 0x0, {19: 10, 89: 1}),
        ("hp1", 2, 1, 0, 0, 0xFF, 2, 0x10, {}),
        ("lbl", 1, 8, 0, 8, 0xFF, 2, 0x10, {31: 2}),
    ]
    prev = 0
    addrs = []
    for slot, (code, mode, x, y, body, page, q, fl, stats) in enumerate(specs, 10):
        a = g.unit(slot, 4, code_to_cls(code), 200 + slot, mode, 0, 0, SIDE,
                   base_stats=stats, full_stats={})
        path = g.alloc(0x20)
        g.put("<QQII", path, 0, 0, x, y)
        g.put("<Q", a + d2r.U_PATH, path)
        data = g.alloc(0xC0)
        g.put("<I", data + 0x00, q)
        g.put("<I", data + 0x18, fl)
        g.put("<BB", data + 0x54, body, page)
        g.put("<Q", data + 0xA0, inv)
        g.put("<Q", data + 0xA8, prev)
        g.put("<Q", a + d2r.U_DATA, data)
        if prev:
            pdata = struct.unpack("<Q", g.read(prev + d2r.U_DATA, 8))[0]
            g.put("<Q", pdata + 0xB0, a)
        prev = a
        addrs.append(a)
    g.put("<QQ", inv + 0x10, addrs[0], addrs[-1])
    r = D2RReader(g, g.main_module.base)
    p = r.player()
    items = items_of(r, p.addr)
    check("walked all 4 items", len(items) == 4, [i.describe() for i in items])
    inv_ = Inventory.read(r)
    s = inv_.summary()
    print(s)
    check("cap equipped on head and broken",
          inv_.in_slot("head") is not None and inv_.in_slot("head").broken)
    check("belt: sash gives 2 rows", inv_.belt_rows == 2)
    check("belt potion counted", inv_.potions("belt")["hp"] == 1)
    check("unidentified ring in bag", any(i.info.code == "rin" and
                                          not i.identified for i in inv_.bag()))


def test_store_from_memory():
    """13:05 layout: Akara's stock is item units with owner -1, flag
    0x2000, one shared store inventory, page = tab, grid at path +0x10."""
    from bot.memory.d2r_items import store_items
    g = FakeGame()
    g.unit(0, 0, 1, 1, 1, 5000, 5000, SIDE, base_stats=PLAYER_STATS)
    store_inv = g.alloc(0x40)
    for slot, (code, x, y, fl) in enumerate((("tsc", 9, 3, 0x82010),
                                             ("hp1", 9, 6, 0x82010),
                                             ("mp1", 9, 7, 0x82010),
                                             ("scm", 2, 7, 0x80010)), 20):
        a = g.unit(slot, 4, code_to_cls(code), 360 + slot, 0, 0, 0, SIDE,
                   base_stats={}, full_stats={})
        path = g.alloc(0x20)
        g.put("<QQII", path, 0, 0, x, y)
        g.put("<Q", a + d2r.U_PATH, path)
        data = g.alloc(0xC0)
        g.put("<IIii", data, 2, 0, 0, -1)
        g.put("<I", data + 0x18, fl)
        g.put("<BB", data + 0x54, 0, 3 if code != "scm" else 2)
        g.put("<Q", data + 0xA0, store_inv)
        g.put("<Q", a + d2r.U_DATA, data)
    r = D2RReader(g, g.main_module.base)
    stock = store_items(r)
    got = {(i.info.code, i.page, i.x, i.y) for i in stock}
    check("store stock read from the pool", ("hp1", 3, 9, 6) in got
          and ("mp1", 3, 9, 7) in got and len(stock) == 4, got)
    for_sale = [i.info.code for i in stock if i.flags & 0x2000]
    check("our sold scimitar is not 'for sale'", "scm" not in for_sale)


if __name__ == "__main__":
    test_item_table()
    test_blood_raven_case()
    test_second_ring_fills_other_slot()
    test_third_ring_replaces_weakest()
    test_throw_sell_or_drop()
    test_keepers()
    test_items_from_memory()
    test_store_from_memory()
    print("\n%d failures" % len(FAILS))
    sys.exit(1 if FAILS else 0)


def test_arrows_and_bolts_are_junk_without_a_bow():
    """User 15:09: arrows and bolts are consumables we never use."""
    from bot.gear import _keep_or_throw, BuildProfile
    from bot.memory.d2r_items import Inventory, OwnedItem, code_to_cls
    staff = OwnedItem(addr=0, cls=code_to_cls("sst"), id=1, mode=1,
                      quality=2, flags=0x10, body=4, page=0xFF, x=4, y=0)
    q = OwnedItem(addr=0, cls=code_to_cls("cqv"), id=2, mode=0, quality=2,
                  flags=0x10, body=0, page=0, x=0, y=0)
    inv = Inventory(items=[staff, q], level=6)
    verdict, why = _keep_or_throw(q, inv, BuildProfile(), {}, {})
    assert verdict == "throw", why
    bow = OwnedItem(addr=0, cls=code_to_cls("sbw"), id=3, mode=1, quality=2,
                    flags=0x10, body=4, page=0xFF, x=4, y=0)
    inv2 = Inventory(items=[bow, q], level=6)
    assert _keep_or_throw(q, inv2, BuildProfile(), {}, {})[0] == "bag"


def test_loot_skips_arrows_bolts_and_throwing_potions():
    from bot.memory.d2r_loot import GroundItem, default_rule
    from bot.memory.d2r_items import code_to_cls
    for code in ("aqv", "cqv", "gpl", "ops"):
        assert default_rule(GroundItem(0, code_to_cls(code), 1, 0, 0, 2,
                                       0x10, {})) is None, code
    assert default_rule(GroundItem(0, code_to_cls("hp1"), 1, 0, 0, 2, 0x10,
                                   {})) is not None


def test_unidentified_charms_get_identified():
    """User 15:24: an unidentified grand charm and large charm were ignored."""
    from bot.gear import plan_gear, BuildProfile
    from bot.memory.d2r_items import Inventory, OwnedItem, code_to_cls
    staff = OwnedItem(addr=0, cls=code_to_cls("sst"), id=1, mode=1,
                      quality=2, flags=0x10, body=4, page=0xFF, x=4, y=0)
    gc = OwnedItem(addr=0, cls=code_to_cls("cm3"), id=2, mode=0, quality=4,
                   flags=0x0, body=0, page=0, x=0, y=0)
    lc = OwnedItem(addr=0, cls=code_to_cls("cm2"), id=3, mode=0, quality=4,
                   flags=0x0, body=0, page=0, x=1, y=0)
    plan = plan_gear(Inventory(items=[staff, gc, lc], level=6, gold=1800),
                     BuildProfile(), where="town")
    ids = {d.item.id for d in plan.identify}
    assert ids == {2, 3}, plan.summary()
