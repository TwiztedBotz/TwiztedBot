"""
Shopping: buy gear from a vendor only when it makes the character better
for its build and the gold is really there.

2026-11-15, the user: "shop for better gear if it has the gold available,
not just randomly selecting gear -- a whole comparison of what would
benefit the current build."

How it decides, for every item the open vendor is selling (read from
memory with all of its bonuses, see d2r_items.store_items):

1. Could we wear it? Level / strength / dexterity / class.
2. Put it in the bag in a copy of the inventory and let the same loadout
   chooser that runs the town trip pick the best set of gear
   (gear.choose_loadout). The gain is the whole loadout's score with the
   item minus without it -- so a ring is compared against the weaker of the
   two rings, a two-hander against weapon + shield together, a belt by its
   potion rows, and an item that would not be chosen gains nothing.
3. Worth it? The gain must be at least MIN_GAIN points and MIN_GAIN_PCT of
   what the slot gives now.
4. Affordable? Price from the vendor tooltip; the purchase must leave the
   gold reserve (potions, scrolls, repairs) intact. No price, no purchase.

Candidates are ranked by gain per 1000 gold, best first; one purchase per
slot per visit.
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from typing import Iterable, List, Optional

from .gear import (BuildProfile, can_use, choose_loadout,
                   potential_score)
from .memory.d2r_items import Inventory, OwnedItem, PAGE_BAG

MIN_GAIN = 5.0
MIN_GAIN_PCT = 0.10
F_STORE = 0x2000


@dataclass
class Candidate:
    item: OwnedItem
    slot: str
    gain: float
    current: float
    replaces: Optional[OwnedItem]
    price: Optional[int] = None

    @property
    def per_kgold(self) -> float:
        if not self.price:
            return 0.0
        return self.gain * 1000.0 / self.price

    def describe(self) -> str:
        cost = f"{self.price} gold" if self.price else "price unknown"
        was = self.replaces.describe() if self.replaces else "empty slot"
        return (f"{self.item.info.code} for {self.slot}: +{self.gain:.0f} "
                f"(now {self.current:.0f}, replaces {was}), {cost}")


def loadout_score(inv: Inventory, prof: BuildProfile) -> float:
    return sum(potential_score(i, prof)
               for i in choose_loadout(inv, prof).values())


def candidates(inv: Inventory, stock: Iterable[OwnedItem],
               prof: Optional[BuildProfile] = None) -> List[Candidate]:
    """Upgrades among the vendor's stock, best gain first (no prices yet)."""
    prof = prof or BuildProfile(char_class=inv.char_class)
    base = loadout_score(inv, prof)
    now = choose_loadout(inv, prof)
    out: List[Candidate] = []
    for s in stock:
        if not (s.flags & F_STORE) or not s.info.slots:
            continue
        if not can_use(s, inv, prof):
            continue
        as_bag = dataclasses.replace(s, mode=0, page=PAGE_BAG)
        trial = dataclasses.replace(inv, items=list(inv.items) + [as_bag])
        chosen = choose_loadout(trial, prof)
        slot = next((k for k, v in chosen.items() if v.id == s.id), None)
        if slot is None:
            continue
        gain = sum(potential_score(i, prof) for i in chosen.values()) - base
        cur_item = now.get(slot)
        cur = potential_score(cur_item, prof) if cur_item else 0.0
        if gain < MIN_GAIN or gain < MIN_GAIN_PCT * cur:
            continue
        out.append(Candidate(s, slot, gain, cur, cur_item))
    out.sort(key=lambda c: c.gain, reverse=True)
    return out


def shop_reserve(level: int) -> int:
    """Gold kept back from gear shopping for potions, scrolls and repairs.

    Was comfortable_gold (500 + 400/level: 3700 at level 8), which the
    character never reached in Act 1 -- the user had not seen the bot shop
    once by level 8 (2026-11-15 16:59, 2704 gold). Potions and scrolls cost
    tens of gold early on, so 300 + 150/level is still a safe margin."""
    return 300 + 150 * max(1, int(level or 1))


def budget(inv: Inventory, reserve: Optional[int] = None) -> int:
    """Gold that may be spent on gear (inventory + stash): everything above the
    reserve that keeps potions, scrolls and repairs paid for."""
    keep = shop_reserve(inv.level) if reserve is None else reserve
    total = int(getattr(
        inv, "total_gold",
        int(getattr(inv, "gold", 0) or 0)
        + int(getattr(inv, "gold_stash", 0) or 0)))
    return max(0, total - keep)


def pick(cands: List[Candidate], gold_budget: int) -> List[Candidate]:
    """Affordable purchases, best value first, one per slot, within budget."""
    priced = [c for c in cands if c.price and c.price <= gold_budget]
    priced.sort(key=lambda c: (c.per_kgold, c.gain), reverse=True)
    chosen: List[Candidate] = []
    left = gold_budget
    used = set()
    for c in priced:
        if c.slot in used or c.price > left:
            continue
        chosen.append(c)
        used.add(c.slot)
        left -= c.price
    return chosen
