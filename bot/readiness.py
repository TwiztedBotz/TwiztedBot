"""
Common sense before a fight: is the character ready, and does it need town?

From the user, 2026-11-15: the bot fought Blood Raven with no potions in
the belt, a bag full of junk, an unidentified ring it could have been
wearing and a broken helm. Each of those is now a reason, checked from
memory, and a boss is only engaged when none of the serious ones apply.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional, Sequence

from .belt_plan import (BAG_RESERVE, DEFAULT as DEFAULT_COLUMNS, BeltLayout,
                        BeltView, column_needs, town_drinks)

# Potions kept in the bag beyond what the belt columns take: belt_plan's
# BAG_RESERVE, the same table the pickup rule uses. User, 18:31: the bot kept
# buying potions with the belt full ("same with potions") -- two of each
# refill a column once in the field; more is clutter. (A local copy here had
# drifted to 6 mana, so town bought mana the pickup rule then refused.)
RESERVE_MIN_FREE = 10        # bag cells that must stay free after buying

# Tomes (user, 15:15): keep each between 5 and 20 scrolls. Fill to 20 with
# Shift + right-click on the scroll at the vendor -- "you automatically
# purchase enough scrolls to fill the first unfilled tome of that scroll
# type" (Blizzard's LoD controls page) -- when that leaves the gold reserve
# (D2_Agent: KeepGoldAmount 1000); otherwise single scrolls up to 5.
TOME_MIN, TOME_MAX = 5, 20
POTION_PRICE = {"hp": 30, "mp": 60}
SCROLL_PRICE = {"tsc": 100, "isc": 80}     # Akara, seen live (TP 100)
TOME_PRICE = {"tbk": 450, "ibk": 300}
GOLD_RESERVE = 1000


def plan_tomes(need: "SupplyNeeds", inv: Inventory,
               plan: Optional[GearPlan] = None, spend: int = 0) -> None:
    to_identify = len(plan.identify) if plan is not None else 0
    has_sell = bool(plan and plan.sell)
    for tome, scroll in (("tbk", "tsc"), ("ibk", "isc")):
        # 18:31 live: tomes at 20 plus 2 loose TP and 7 loose ID scrolls.
        # Loose scrolls are sold (gear.clutter_reason); with a tome only
        # its own count matters, and nothing is bought once it is full.
        book = inv.tome(tome)
        charges = book.quantity if book is not None \
            else inv.charges(tome, scroll)
        is_tp = tome == "tbk"
        if book is None:
            if inv.gold - spend >= TOME_PRICE[tome] + 200:
                if is_tp:
                    need.tp_tome = True
                else:
                    need.id_tome = True
                spend += TOME_PRICE[tome]
            else:
                avail = max(0, (inv.gold - spend) // SCROLL_PRICE[scroll])
                if is_tp and charges < 2:
                    n = 2 - charges
                    bought = n if has_sell else min(n, avail)
                    need.tp_scrolls = bought
                    spend += bought * SCROLL_PRICE[scroll]
                if not is_tp and to_identify > charges:
                    n = to_identify - charges
                    bought = n if has_sell else min(n, avail)
                    need.id_scrolls = bought
                    spend += bought * SCROLL_PRICE[scroll]
                continue
        missing = TOME_MAX - charges
        if missing <= 0:
            continue
        cost = missing * SCROLL_PRICE[scroll]
        floor = TOME_MIN if is_tp else max(TOME_MIN, to_identify)
        if inv.gold - spend - cost >= GOLD_RESERVE:
            if is_tp:
                need.fill_tp = True
            else:
                need.fill_id = True
            spend += cost
        elif charges < floor:
            n = min(floor, TOME_MAX) - charges       # into the tome
            if not has_sell:
                avail = max(0, (inv.gold - spend) // SCROLL_PRICE[scroll])
                n = min(n, avail)
            if n > 0:
                if is_tp:
                    need.tp_scrolls = n
                else:
                    need.id_scrolls = n
                spend += n * SCROLL_PRICE[scroll]
from .gear import BuildProfile, GearPlan, plan_gear
from .memory.d2r_items import Inventory

# Areas whose boss the bot must not face unprepared (level numbers).
BOSS_AREAS = {
    17: "Blood Raven (Burial Grounds)",
    25: "The Countess (Tower Cellar 5)",
    38: "Griswold (Tristram)",
    37: "Andariel (Catacombs 4)",
}


@dataclass
class SupplyNeeds:
    hp: int = 0
    mp: int = 0
    tp_scrolls: int = 0              # single scrolls to buy
    tp_tome: bool = False            # buy a Tome of Town Portal
    id_scrolls: int = 0
    id_tome: bool = False
    fill_tp: bool = False            # Shift + right-click: fill the tome
    fill_id: bool = False
    # belt columns to drink in town (one entry per keypress): stray potions
    # sitting in a column meant for another kind
    drink: List[int] = field(default_factory=list)

    @property
    def any(self) -> bool:
        return bool(self.hp or self.mp or self.tp_scrolls or self.tp_tome
                    or self.id_scrolls or self.id_tome or self.fill_tp
                    or self.fill_id or self.drink)

    def as_dict(self) -> dict:
        return dict(hp=self.hp, mp=self.mp, tp_scrolls=self.tp_scrolls,
                    tp_tome=self.tp_tome, id_scrolls=self.id_scrolls,
                    id_tome=self.id_tome, fill_tp=self.fill_tp,
                    fill_id=self.fill_id, drink=[c + 1 for c in self.drink])


def plan_supplies(inv: Inventory, plan: Optional[GearPlan] = None,
                  columns: Sequence[str] = DEFAULT_COLUMNS,
                  tp_min: int = 5) -> SupplyNeeds:
    need = SupplyNeeds()
    layout = BeltLayout(tuple(columns))
    view = BeltView.from_inventory(inv)
    bag = inv.potions("bag")
    avail_gold = inv.gold + int(getattr(inv, "gold_stash", 0) or 0)
    need.drink = town_drinks(view, layout, bag, avail_gold)
    want = column_needs(view, layout, need.drink)
    has_sell = bool(plan and plan.sell)
    need.hp = max(0, want["hp"] - bag["hp"])
    need.mp = max(0, want["mp"] - bag["mp"])
    if not has_sell:
        need.hp = min(need.hp, max(0, avail_gold // POTION_PRICE["hp"]))
        rem_gold = max(0, avail_gold - need.hp * POTION_PRICE["hp"])
        need.mp = min(need.mp, max(0, rem_gold // POTION_PRICE["mp"]))
    # A reserve in the bag, refilled into the belt in the field (field_tidy)
    # as columns empty. 14:57: a rejuvenation potion picked up into the
    # empty mana column blocked it, the trip bought no mana, and the fight
    # went to staff melee. Mana first: a sorceress runs on it. From
    # POTION_BAG_MAX_LEVEL on the belt columns alone are refilled: no
    # reserve is bought into the bag (user, 2026-12-20).
    from .belt_plan import POTION_BAG_MAX_LEVEL
    free = inv.bag_free_cells()
    has_belt = inv.in_slot("belt") is not None
    belt_reserve = 0 if has_belt else 150
    spare = avail_gold - 60 * need.mp - 30 * need.hp - belt_reserve
    mp_gold_min = 120 if has_belt else 400
    mp_cushion = 60 if has_belt else 180
    reserve = ({k: 0 for k in BAG_RESERVE}
               if int(getattr(inv, "level", 0) or 0) >= POTION_BAG_MAX_LEVEL
               else BAG_RESERVE)
    for kind, n, gold_min, cushion in (
        ("mp", reserve["mp"], mp_gold_min, mp_cushion),
        ("hp", reserve["hp"], 1200, 180),
    ):
        have = bag[kind]          # what is bought for the belt goes there
        extra = max(0, min(n - have, free - RESERVE_MIN_FREE))
        price = 60 if kind == "mp" else 30
        if extra > 0 and spare >= gold_min:
            extra = min(extra, max(0, (spare - cushion) // price))
            if extra <= 0:
                continue
            if kind == "mp":
                need.mp += extra
            else:
                need.hp += extra
            free -= extra
            spare -= extra * price
    plan_tomes(need, inv, plan,
               spend=60 * need.mp + 30 * need.hp)
    return need


@dataclass
class Readiness:
    go_town: bool = False
    urgent: bool = False
    reasons: List[str] = field(default_factory=list)
    boss_ok: bool = True
    boss_reasons: List[str] = field(default_factory=list)
    plan: Optional[GearPlan] = None

    def as_dict(self) -> dict:
        return {"go_town": self.go_town, "urgent": self.urgent,
                "reasons": self.reasons, "boss_ok": self.boss_ok,
                "boss_reasons": self.boss_reasons}


def assess(inv: Inventory, prof: Optional[BuildProfile] = None,
           hp_pct: float = 100.0,
           columns: Sequence[str] = DEFAULT_COLUMNS,
           failed_equips=(),
           mana_pct: float = 100.0,
           hands_off: bool = False) -> Readiness:
    """failed_equips: items the game refused, or that an equip swapped out
    (MemTown.failed_equips) -- the same list the town plan uses. Without
    it the boss gate kept saying "better gear sitting in the bag" about a
    ring the town trip would never put on (19:48 live, Tristram).

    hands_off: the character's gear is the user's (level 60+): the plan
    may stash what it keeps but never equips, identifies, sells or drops,
    so none of those may hold it back."""
    prof = prof or BuildProfile(char_class=inv.char_class)
    r = Readiness()
    plan = plan_gear(inv, prof, where="field", failed_equips=failed_equips)
    if hands_off and plan is not None:
        for k in ("identify", "equip", "sell", "drop"):
            plan.keep += getattr(plan, k)
            setattr(plan, k, [])
    r.plan = plan
    belt = inv.potions("belt")
    allp = inv.potions("all")
    slots = inv.belt_rows

    def town(reason: str, urgent: bool = False) -> None:
        r.go_town = True
        r.urgent = r.urgent or urgent
        r.reasons.append(reason)

    has_sell = bool(plan.sell)
    avail_gold = inv.gold + int(getattr(inv, "gold_stash", 0) or 0)
    if allp["hp"] == 0:
        town("no healing potions", urgent=True)
    elif belt["hp"] + allp["rv"] < max(2, slots):
        if avail_gold >= POTION_PRICE["hp"] or has_sell:
            town(f"only {belt['hp']} healing potions in the belt")
    if "mp" in columns and (avail_gold >= POTION_PRICE["mp"] or has_sell):
        if allp["mp"] == 0 and mana_pct < 65.0:
            town("no mana potions", urgent=(mana_pct < 35.0))
        elif allp["mp"] <= 1 and mana_pct < 35.0:
            town(f"low mana ({mana_pct:.0f}%) and {allp['mp']} mana potion left",
                 urgent=(mana_pct < 20.0))
    has_town_items = bool(plan.sell or plan.stash or plan.identify)
    if inv.find_bag_space(2, 3) is None or inv.bag_free_cells() < 8:
        if not plan.drop and (has_town_items or inv.bag_free_cells() < 6):
            town(f"bag nearly full ({inv.bag_free_cells()} cells free)")
    broken = [d for d in plan.repair if d.item.broken]
    if broken:
        town("broken gear that is still the best: "
             + ", ".join(d.item.describe() for d in broken), urgent=True)
    upgrades = [d for d in plan.equip]
    if upgrades and plan.identify and inv.charges("ibk", "isc") == 0:
        if avail_gold >= SCROLL_PRICE["isc"] or has_sell:
            town("upgrade waiting to be identified: "
                 + ", ".join(d.item.describe() for d in plan.identify))

    # boss gate: stricter
    if belt["hp"] < 2 * min(slots, 2) + 0:
        r.boss_reasons.append(f"{belt['hp']} healing potions in the belt")
    if "mp" in columns and belt["mp"] < 1:
        r.boss_reasons.append("no mana potions in the belt")
    if broken:
        r.boss_reasons.append("broken gear")
    if plan.equip:
        r.boss_reasons.append("better gear sitting in the bag")
    if inv.bag_free_cells() < 4:
        r.boss_reasons.append("no room for the drop")
    if hp_pct < 70:
        r.boss_reasons.append(f"life {hp_pct:.0f}%")
    if inv.charges("tbk", "tsc") < 1:
        r.boss_reasons.append("no town portal")
    r.boss_ok = not r.boss_reasons
    return r
