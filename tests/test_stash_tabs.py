"""
The Gems / Materials / Runes stash tabs, read from memory (fake process).

Layout verified live 2026-12-18 (build 7f2b08c15c71555c, offline): the shared
stash tabs and the stacking tabs are hidden player units (type 0, side 0, an
inventory at +0x90) next to the character. One of them holds every stacking
slot: one item unit per class, mode 0, page 4, its count a byte at
ItemData+0x9c. Shared-tab items are ordinary units in the other proxies.
"""

import os
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))

from fake_d2r import BLOCK, PLAYER_STATS, SIDE, FakeGame           # noqa: E402
from bot.memory import d2r                                         # noqa: E402
from bot.memory.d2r import D2RReader                               # noqa: E402
from bot.memory.d2r_items import (Inventory, code_to_cls,          # noqa: E402
                                  stash_proxies, stash_tab_counts,
                                  stash_tab_slots)

FAILS = []


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if detail else ""))
    if not cond:
        FAILS.append(name)


def slot_addr(i):
    return BLOCK + i * 0x1C0


class Builder:
    def __init__(self):
        self.g = FakeGame()
        self.slot = 20

    def owner(self, slot, side, mode=0, cls=1, uid=None):
        g = self.g
        a = g.unit(slot, 0, cls, uid or 900 + slot, mode, 0, 0, side,
                   base_stats=PLAYER_STATS if side else {})
        inv = g.alloc(0x40)
        g.put("<Q", a + 0x90, inv)
        return a, inv

    def items(self, inv, specs):
        """specs: (code, mode, page, count). Returns the unit addresses."""
        g = self.g
        prev, addrs = 0, []
        for code, mode, page, count in specs:
            a = g.unit(self.slot, 4, code_to_cls(code), 5000 + self.slot,
                       mode, 0, 0, SIDE, base_stats={}, full_stats={})
            self.slot += 1
            path = g.alloc(0x20)
            g.put("<QQII", path, 0, 0, 0, 0)
            g.put("<Q", a + d2r.U_PATH, path)
            data = g.alloc(0xC0)
            g.put("<I", data + 0x00, 2)
            g.put("<I", data + 0x18, 0xA00010)
            g.put("<BB", data + 0x54, 0, page)
            g.put("<I", data + 0x9C, count)
            g.put("<Q", data + 0xA0, inv)
            g.put("<Q", data + 0xA8, prev)
            g.put("<Q", a + d2r.U_DATA, data)
            if prev:
                pdata = struct.unpack("<Q", g.read(prev + d2r.U_DATA, 8))[0]
                g.put("<Q", pdata + 0xB0, a)
            prev = a
            addrs.append(a)
        if addrs:
            g.put("<QQ", inv + 0x10, addrs[0], addrs[-1])
        return addrs


def live_like():
    """What 2026-12-18 showed, shortened: the character (bag + personal
    stash), the stacking proxy, a shared tab with gear and a charm, and an
    empty proxy."""
    b = Builder()
    player, pinv = b.owner(0, SIDE, mode=1)
    b.items(pinv, [("key", 0, 0, 0), ("cm1", 0, 0, 0), ("gsr", 0, 4, 0)])
    stack, sinv = b.owner(2, 0)
    b.items(sinv, [("gcg", 0, 4, 2), ("gcy", 0, 4, 0), ("gsv", 0, 4, 3),
                   ("r09", 0, 4, 3), ("r12", 0, 4, 3), ("glg", 0, 4, 4),
                   ("sku", 0, 4, 2)])
    shared, shinv = b.owner(3, 0)
    b.items(shinv, [("7vo", 0, 4, 0), ("spl", 0, 4, 0), ("cm2", 0, 4, 0),
                    ("r08", 6, 255, 0)])
    b.owner(4, 0)                                     # an empty shared tab
    return b, D2RReader(b.g, b.g.main_module.base), player, stack, shared


def test_proxies():
    b, r, player, stack, shared = live_like()
    p = r.player()
    check("the character is still the player", p is not None and
          p.addr == player, hex(p.addr) if p else None)
    px = stash_proxies(r)
    check("three proxies, the character not among them",
          sorted(px) == sorted([stack, shared, slot_addr(4)]),
          [hex(a) for a in px])


def test_counts():
    b, r, *_ = live_like()
    counts = stash_tab_counts(r)
    check("counts of the stacking tabs",
          counts == {"gcg": 2, "gsv": 3, "r09": 3, "r12": 3, "glg": 4,
                     "sku": 2}, counts)
    slots = stash_tab_slots(r)
    codes = [s.code for s in slots]
    check("a slot emptied to 0 is still a slot", "gcy" in codes, codes)
    check("shared-tab items are not slots (charm, voulge, socketed rune)",
          not {"cm2", "7vo", "spl", "r08"} & set(codes), codes)
    check("the personal stash gem is not a tab slot", "gsr" not in counts)
    inv = Inventory.read(r)
    got = sorted(i.info.code for i in inv.items) if inv else None
    check("the character's own inventory is unchanged",
          got == ["cm1", "gsr", "key"], got)


def test_nothing_loaded():
    b = Builder()
    b.owner(0, SIDE, mode=1)
    r = D2RReader(b.g, b.g.main_module.base)
    check("no proxies -> no counts", stash_tab_counts(r) == {})
    check("no proxies -> no slots", stash_tab_slots(r) == [])
    # only a shared tab (no counted slot anywhere): not taken for the tabs
    _, shinv = b.owner(3, 0)
    b.items(shinv, [("gsr", 0, 4, 0), ("cm1", 0, 4, 0)])
    got = [s.code for s in stash_tab_slots(r)]
    check("a shared tab with a gem is not a stacking tab", got == [], got)


def test_bad_count_ignored():
    b = Builder()
    b.owner(0, SIDE, mode=1)
    _, sinv = b.owner(2, 0)
    b.items(sinv, [("r01", 0, 4, 1), ("r02", 0, 4, 250)])
    r = D2RReader(b.g, b.g.main_module.base)
    counts = stash_tab_counts(r)
    check("a count above 99 is not believed", counts == {"r01": 1}, counts)


def test_town_tab_count():
    from bot.memory.d2r_town import MemTown
    b, r, *_ = live_like()
    t = MemTown.__new__(MemTown)
    t.r = r
    check("MemTown.tab_count reads a slot", t.tab_count("r12") == 3)
    check("MemTown.tab_count: a class without a slot is 0",
          t.tab_count("r20") == 0)
    b2 = Builder()
    b2.owner(0, SIDE, mode=1)
    t.r = D2RReader(b2.g, b2.g.main_module.base)
    check("MemTown.tab_count: None when the tabs cannot be read",
          t.tab_count("r12") is None)


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
    print(f"\n{len(FAILS)} failure(s)")
    sys.exit(1 if FAILS else 0)
