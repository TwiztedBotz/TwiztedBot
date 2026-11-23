"""
Loot from memory (bot/memory/d2r_loot.py).

2026-11-15: the label detector clicked grey rocks as "socketed grey" items
for up to 13 s per loot step while the real items lay a few tiles away.
Memory knows exactly where items are and when one has been picked up.
"""

import math
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from bot.memory.d2r import D2RReader                            # noqa: E402
from bot.memory.d2r_loot import (GroundItem, MemLoot,           # noqa: E402
                                 default_rule)

FAILS = []


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if detail else ""))
    if not cond:
        FAILS.append(name)


def gi(i, x, y, q=2, f=0, stats=None, cls=500):
    return GroundItem(addr=i, cls=cls, id=i, x=x, y=y, quality=q, flags=f,
                      stats=stats or {})


white_armor = gi(1, 0, 0, q=2, stats={31: 8, 72: 20})
check("white armor (no sockets) is left", default_rule(white_armor) is None)
check("magic armor is picked", default_rule(gi(2, 0, 0, q=4, stats={31: 9})))
check("socketed white weapon is picked",
      default_rule(gi(3, 0, 0, q=2, f=0x800, stats={21: 2, 22: 6})))
check("superior is picked", default_rule(gi(4, 0, 0, q=3, stats={31: 12})))
check("gold is picked", default_rule(gi(5, 0, 0, stats={14: 37})) == "gold")
check("potions/gems/runes (no defense/damage stats) are picked",
      default_rule(gi(6, 0, 0)) is not None)
check("kind from stats", (white_armor.kind, gi(7, 0, 0, stats={23: 3}).kind,
                          gi(8, 0, 0).kind) == ("armor", "weapon", "misc"))


class World:
    px, py = 100.0, 100.0
    items = []
    stuck_ids = set()


class P:
    def __init__(self):
        self.x, self.y, self.addr = World.px, World.py, 1
        self.stats = {12: 3}


class R(D2RReader):
    def __init__(self):
        super().__init__(None, 0)

    def player(self):
        return P()


class FakeLoot(MemLoot):
    def ground_items(self):
        return list(World.items)

    def _on_ground(self, item_id):
        return any(i.id == item_id for i in World.items)


class Nav:
    def __init__(self):
        self.moves = 0

    def move_toward(self, goal, why=""):
        self.moves += 1
        dx, dy = goal[0] - World.px, goal[1] - World.py
        d = math.hypot(dx, dy)
        k = min(1.0, 15.0 / d) if d else 0
        World.px += dx * k
        World.py += dy * k

        class Res:
            moved = True
        return Res()


class In:
    def __init__(self, r):
        self.r = r
        self.clicks = []

    def yield_if_priority(self):
        return False

    def click(self, sx, sy, button="left"):
        self.clicks.append((sx, sy))
        a, b = (sx - 960) / 28.5, (sy + 8 - 530) / 14.25
        wx, wy = World.px + (a + b) / 2, World.py + (b - a) / 2
        for i in list(World.items):
            if math.hypot(i.x - wx, i.y - wy) < 1.5 and i.id not in World.stuck_ids:
                World.items.remove(i)


r = R()
nav = Nav()
inp = In(r)
log = os.path.join(tempfile.gettempdir(), "loot_test.jsonl")
if os.path.exists(log):
    os.remove(log)
World.items = [gi(10, 103, 101, q=4, stats={31: 10}),        # near, magic
               gi(11, 130, 120, stats={14: 50}),              # gold, farther
               gi(12, 101, 99, q=2, stats={31: 3}),           # white armor
               gi(13, 300, 300, q=7)]                         # out of radius
loot = FakeLoot(r, inp, nav=nav, log_path=log, sleep=lambda s: None)
n = loot.sweep()
left = sorted(i.id for i in World.items)
check("picks the magic armor and the gold, in distance order",
      n == 2 and left == [12, 13], f"picked {n}, left {left}")
check("walks to the far item instead of clicking it from range",
      nav.moves >= 1)
with open(log, encoding="utf-8") as _fh:
    log_text = _fh.read()
check("white armor skipped and logged for review",
      '"decision": "skip"' in log_text)
check("pickups logged", log_text.count('"picked"') == 2)

# An item that cannot be picked (full inventory): two tries, then left alone
World.px, World.py = 100.0, 100.0
World.items = [gi(20, 101, 101, q=6)]
World.stuck_ids = {20}
inp.clicks.clear()
n = loot.sweep()
check("an item that will not come up is tried twice, then given up",
      n == 0 and len(inp.clicks) == 2 and 20 in loot._given_up,
      f"{n} {len(inp.clicks)}")

# Monsters back: stop looting
World.items = [gi(30, 101, 101, q=4)]
World.stuck_ids = set()
loot2 = FakeLoot(r, inp, nav=nav, log_path=log, threats=lambda: ["fallen"],
                 sleep=lambda s: None)
check("monsters in range stop the sweep", loot2.sweep() == 0)

print()
print("ALL PASS" if not FAILS else f"{len(FAILS)} FAILED: {FAILS}")
sys.exit(1 if FAILS else 0)
