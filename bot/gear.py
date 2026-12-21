"""
Gear decisions: what to wear, what to repair, what to keep, what to throw.

The user's rule (2026-11-15), applied literally:

    is my gear optimized?  yes -> repair
                           no  -> evaluate keep or throw away
    keep       -> stash
    throw away -> sell or drop, depending on current gold and level

"Optimized" means: for every slot, the item worn is the best one the
character owns and can use. A broken item is judged by what it gives once
repaired. A broken item that is still the best choice is kept and repaired,
never thrown away just because it is broken.

Everything here is pure (no memory, no clicks), so every decision can be
tested and logged. Item bonuses come from memory -- including the bonuses of
items not yet identified, which the game already knows -- so the bot only
pays to identify what it will wear or keep.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Set, Tuple

from .memory.d2r_items import (CHARM_TYPES, GEM_TYPES, Inventory, ItemInfo,
                               OwnedItem, Q_MAGIC, Q_RARE, Q_SET, Q_UNIQUE,
                               STAT_DEFENSE, T_JEWEL, T_KEY, T_RUNE,
                               T_SCROLL, T_TOME, THROW_POTION_TYPE)

CLASS_IDS = {"amazon": 0, "sorceress": 1, "necromancer": 2, "paladin": 3,
             "barbarian": 4, "druid": 5, "assassin": 6, "warlock": 7}

# Stat ids (itemstatcost.txt) used in scoring.
S = dict(STR=0, ENE=1, DEX=2, VIT=3, MAXHP=7, MAXMANA=9, ED_DEF=16,
         ED_DMG=17, ED_MIN=18, AR=19, BLOCK=20, MINDMG=21, MAXDMG=22, MIN2H=23,
         MAX2H=24, MANA_REGEN=27, DEFENSE=31, DR=34, MDR=35, DR_PCT=36,
         FIRE_RES=39, LIGHT_RES=41, COLD_RES=43, POIS_RES=45, LEECH_HP=60,
         LEECH_MP=62, HP_REGEN=74, HP_PCT=76, MP_PCT=77, THORNS=78,
         GOLD_FIND=79, MAGIC_FIND=80, CLASS_SKILLS=83, EXP=85, LAK=86,
         LIGHT_RADIUS=89, IAS=93, FRW=96, FHR=99, FBR=102, FCR=105,
         SINGLE_SKILL=107, ALL_SKILLS=127, OPEN_WOUNDS=135,
         CRUSHING_BLOW=136, MAK=138, DEADLY_STRIKE=141, OSKILL=97, TAB=188,
         ALL_RES=0x7FFF)

# One point of each stat, in "score points". Tuned for leveling a caster;
# a build profile can override any of them. Magic find is worth more than
# life, point for point (user, 2026-12-17: "I think we make mf higher than
# life" -- a magic belt with +39 life had scored 58 to Goldwrap's 49).
CASTER_WEIGHTS: Dict[int, float] = {
    S["STR"]: 1.0, S["ENE"]: 0.8, S["DEX"]: 0.5, S["VIT"]: 1.6,
    S["MAXHP"]: 1.0, S["MAXMANA"]: 0.8, S["HP_PCT"]: 1.5, S["MP_PCT"]: 1.0,
    S["FIRE_RES"]: 0.6, S["LIGHT_RES"]: 0.6, S["COLD_RES"]: 0.6,
    S["POIS_RES"]: 0.4, S["HP_REGEN"]: 1.0, S["MANA_REGEN"]: 0.3,
    S["FCR"]: 1.2, S["FRW"]: 0.6, S["FHR"]: 0.4, S["FBR"]: 0.1,
    S["IAS"]: 0.05, S["MAGIC_FIND"]: 1.2, S["GOLD_FIND"]: 0.15,
    S["EXP"]: 2.0, S["LAK"]: 1.0, S["MAK"]: 1.5, S["LEECH_HP"]: 0.5,
    S["LEECH_MP"]: 1.5, S["AR"]: 0.02, S["LIGHT_RADIUS"]: 0.5,
    S["DR"]: 1.0, S["MDR"]: 0.8, S["DR_PCT"]: 1.0, S["THORNS"]: 0.1,
    S["BLOCK"]: 0.2,
}
MELEE_WEIGHTS: Dict[int, float] = {
    S["STR"]: 1.2, S["ENE"]: 0.2, S["DEX"]: 0.8, S["VIT"]: 1.8,
    S["MAXHP"]: 1.0, S["MAXMANA"]: 0.3, S["HP_PCT"]: 1.5, S["MP_PCT"]: 0.3,
    S["FIRE_RES"]: 0.7, S["LIGHT_RES"]: 0.7, S["COLD_RES"]: 0.7,
    S["POIS_RES"]: 0.4, S["HP_REGEN"]: 1.0, S["MANA_REGEN"]: 0.1,
    S["FCR"]: 0.1, S["FRW"]: 0.8, S["FHR"]: 0.8, S["FBR"]: 0.4,
    S["IAS"]: 2.0, S["MAGIC_FIND"]: 1.2, S["GOLD_FIND"]: 0.15,
    S["EXP"]: 2.0, S["LAK"]: 1.0, S["MAK"]: 0.5, S["LEECH_HP"]: 3.0,
    S["LEECH_MP"]: 2.0, S["AR"]: 0.15, S["LIGHT_RADIUS"]: 0.3,
    S["ED_DMG"]: 1.2, S["ED_MIN"]: 0.6, S["CRUSHING_BLOW"]: 3.5,
    S["DEADLY_STRIKE"]: 2.5, S["OPEN_WOUNDS"]: 1.0,
    S["DR"]: 1.0, S["MDR"]: 0.7, S["DR_PCT"]: 1.5, S["THORNS"]: 0.1,
    S["BLOCK"]: 0.5,
}
HYBRID_WEIGHTS: Dict[int, float] = {
    S["STR"]: 1.0, S["ENE"]: 0.5, S["DEX"]: 0.7, S["VIT"]: 1.7,
    S["MAXHP"]: 1.0, S["MAXMANA"]: 0.6, S["HP_PCT"]: 1.5, S["MP_PCT"]: 0.7,
    S["FIRE_RES"]: 0.65, S["LIGHT_RES"]: 0.65, S["COLD_RES"]: 0.65,
    S["POIS_RES"]: 0.4, S["HP_REGEN"]: 1.0, S["MANA_REGEN"]: 0.2,
    S["FCR"]: 0.9, S["FRW"]: 0.7, S["FHR"]: 0.6, S["FBR"]: 0.25,
    S["IAS"]: 1.2, S["MAGIC_FIND"]: 1.2, S["GOLD_FIND"]: 0.15,
    S["EXP"]: 2.0, S["LAK"]: 1.0, S["MAK"]: 1.0, S["LEECH_HP"]: 1.8,
    S["LEECH_MP"]: 1.5, S["AR"]: 0.08, S["LIGHT_RADIUS"]: 0.4,
    S["ED_DMG"]: 0.8, S["CRUSHING_BLOW"]: 2.0, S["DEADLY_STRIKE"]: 1.5,
    S["OPEN_WOUNDS"]: 0.6,
    S["DR"]: 1.0, S["MDR"]: 0.75, S["DR_PCT"]: 1.2, S["THORNS"]: 0.1,
    S["BLOCK"]: 0.35,
}
W_DEFENSE = 0.15          # per point of armor defense
W_BELT_ROW = 6.0          # per row of belt slots (D2_Agent ranks belts by this first)
W_WEAPON_DMG = 0.3        # per point of average weapon damage (caster fallback)
W_MELEE_DMG = 1.2         # per point of average weapon damage (melee build)
W_HYBRID_DMG = 0.7        # per point of average weapon damage (hybrid build)
W_ALL_SKILLS = 40.0
W_CLASS_SKILLS = 40.0
W_TAB_SKILLS = 25.0
W_MAIN_SKILL = 15.0
W_OTHER_SKILL = 3.0

CLASS_SKILL_RANGES: Dict[int, range] = {
    0: range(6, 36),      # Amazon
    1: range(36, 66),     # Sorceress
    2: range(66, 96),     # Necromancer
    3: range(96, 126),    # Paladin
    4: range(126, 156),   # Barbarian
    5: range(221, 251),   # Druid
    6: range(251, 281),   # Assassin
    7: range(373, 403),   # Warlock
}

MELEE_SKILLS: Set[int] = {
    10, 19, 24, 30, 34, 52,                # Jab, Impale, CS, Fend, LS, Enchant
    97, 106, 107, 111,                     # Smite, Zeal, Charge, Vengeance
    126, 132, 133, 143, 144, 147, 151, 152,  # Bash..Berserk
    232, 233, 238, 239, 243, 248,          # Druid melee shapeshift attacks
    254, 255, 260, 265, 269, 270, 274, 280,  # Assassin martial arts
    391,                                   # Warlock Cleave
}

NEVER_THROW_TYPES = {T_TOME, T_SCROLL, 39, 40, 18}   # tomes, scrolls, quest items
KEEP_TYPES = {T_RUNE, T_JEWEL} | GEM_TYPES
SUPPLY_TYPES = {77, 78, 79, 80, 81, 82, 11, 21}  # potions, elixirs, keys
# Arrows (5) and bolts (6): only for a character shooting a bow (27, 86
# Amazon bow) or crossbow (35). User, 2026-11-15: "why are we picking up
# and keeping arrows and bolts? ... we don't use, nor does our merc" (a
# Rogue mercenary needs no ammunition).
AMMO_TYPES = {5, 6}
BOW_TYPES = {27, 35, 86}


@dataclass
class KeepRules:
    """What is worth stash space. Editable as keep_rules.json next to the
    exe (written with these defaults on first start).

    2026-11-15, the user: a low-level rare for a class we do not play is
    worth more as gold than as a stash item -- so +skills for another class
    only count for the classes listed in my_classes.
    """
    my_classes: List[str] = field(default_factory=lambda: ["sorceress"])
    keep_runes: bool = True          # the Runes tab stacks them (RotW)
    keep_gems: bool = True           # the Gems tab stacks them (RotW)
    keep_jewels: bool = True
    keep_uniques: bool = True
    keep_sets: bool = True
    socket_bases_per_kind: int = 2   # 0 = never keep runeword bases
    socket_counts: List[int] = field(default_factory=lambda: [2, 3, 4])
    rare_min_score: float = 60.0     # rares at least this good are kept
    # charms (bot/charms.py): bag cells they may take, cells left free for
    # loot after town, value per cell that makes a charm strong / worthless
    charm_cells: int = 12
    charm_min_free: int = 14
    charm_min_per_cell: float = 5.0
    charm_worthless_per_cell: float = 1.0
    keep_upgrades_for_later: bool = True
    # runewords (bot/runewords.py): make the ones that beat what the
    # character -- or its mercenary -- wears by this many score points
    make_runewords: bool = True
    runeword_min_gain: float = 10.0
    runewords_for_merc: bool = True
    runeword_never: List[str] = field(default_factory=list)
    keep_codes: List[str] = field(default_factory=lambda: [
        "pk1", "pk2", "pk3", "dhn", "bey", "mbr", "fed", "toa", "tes",
        "ceh", "bet"])               # keys, organs, essences, tokens
    sell_codes: List[str] = field(default_factory=list)

    @classmethod
    def load(cls, path: str) -> "KeepRules":
        import json
        import os
        rules = cls()
        try:
            if os.path.exists(path):
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                for k, v in data.items():
                    if hasattr(rules, k) and not k.startswith("_"):
                        setattr(rules, k, v)
            else:
                with open(path, "w", encoding="utf-8") as f:
                    out = {"_help": "Edit and restart the bot. my_classes: "
                           "classes you play (other-class +skill items are "
                           "kept only for these).", **rules.__dict__}
                    json.dump(out, f, indent=2)
        except Exception:
            pass
        return rules


@dataclass
class BuildProfile:
    char_class: str = "sorceress"
    main_skills: Set[int] = field(default_factory=lambda: {36, 39, 47, 56, 64})
    weights: Dict[int, float] = field(default_factory=lambda: dict(CASTER_WEIGHTS))
    keep: KeepRules = field(default_factory=KeepRules)
    archetype: str = "auto"

    @property
    def class_id(self) -> int:
        return CLASS_IDS.get(self.char_class, 1)

    @property
    def class_skill_range(self) -> range:
        if self.class_id in CLASS_SKILL_RANGES:
            return CLASS_SKILL_RANGES[self.class_id]
        start = 6 + 30 * self.class_id
        return range(start, start + 30)

    def resolved_archetype(self) -> str:
        if self.archetype in ("caster", "melee", "hybrid"):
            return self.archetype
        ms = set(self.main_skills or ())
        if ms & MELEE_SKILLS:
            if ms & {36, 47, 56, 59, 64, 112, 121, 384, 398, 402}:
                return "hybrid"
            return "melee"
        if self.char_class == "barbarian" and 154 not in ms:
            return "melee"
        if self.char_class == "amazon" and (ms & {12, 22, 26, 31, 27, 16, 24, 34, 35}):
            return "hybrid"
        return "caster"

    def active_weights(self) -> Dict[int, float]:
        if self.weights != CASTER_WEIGHTS:
            return self.weights
        arch = self.resolved_archetype()
        if arch == "melee":
            return MELEE_WEIGHTS
        if arch == "hybrid":
            return HYBRID_WEIGHTS
        return self.weights


# ---- scoring ---------------------------------------------------------------

def potential_score(item: OwnedItem, prof: BuildProfile) -> float:
    """What the item gives once identified and repaired."""
    return _score(item, prof, identified=True)


def _score(item: OwnedItem, prof: BuildProfile, identified: bool) -> float:
    info = item.info
    st = item.stats
    arch = prof.resolved_archetype()
    dmg_w = (W_MELEE_DMG if arch == "melee"
             else W_HYBRID_DMG if arch == "hybrid"
             else W_WEAPON_DMG)
    total = 0.0
    defense = st.get(STAT_DEFENSE, 0)
    if defense:
        total += defense * W_DEFENSE
    lo, hi = st.get(S["MINDMG"], 0), st.get(S["MAXDMG"], 0)
    if not (lo or hi):
        lo, hi = st.get(S["MIN2H"], 0), st.get(S["MAX2H"], 0)
    if not (lo or hi) and info.category == "weapon" and arch in ("melee", "hybrid"):
        lo, hi = info.dmg2 if info.two_handed else info.dmg1
    if lo or hi:
        total += (lo + hi) / 2.0 * dmg_w
    if info.type == 19:          # belt: every extra row of potions matters
        from .memory.d2r_items import BELT_ROWS
        total += W_BELT_ROW * BELT_ROWS.get(info.code, 2)
    if not identified:
        return total
    weights = prof.active_weights()
    for sid, val in st.items():
        w = weights.get(sid)
        if w:
            total += w * val
    if S["ED_DEF"] in st and defense:
        total += defense * st[S["ED_DEF"]] / 100.0 * W_DEFENSE
    for (sid, layer), val in item.layered.items():
        if sid == S["ALL_SKILLS"]:
            total += W_ALL_SKILLS * val
        elif sid == S["CLASS_SKILLS"] and layer == prof.class_id:
            total += W_CLASS_SKILLS * val
        elif sid == S["TAB"] and layer // 8 == prof.class_id:
            total += W_TAB_SKILLS * val
        elif sid in (S["SINGLE_SKILL"], S["OSKILL"]):
            if layer in prof.main_skills:
                total += W_MAIN_SKILL * val
            elif sid == S["OSKILL"] or layer in prof.class_skill_range:
                total += W_OTHER_SKILL * val
    if S["ALL_SKILLS"] in st:                      # some builds store it flat
        total += W_ALL_SKILLS * st[S["ALL_SKILLS"]]
    return total


ID_CLASS = {v: k for k, v in CLASS_IDS.items()}


def other_class_skill_bonus(item: OwnedItem, prof: BuildProfile,
                            classes: Optional[Iterable[str]] = None) -> int:
    """+skills that only help another class -- counted only for the
    classes in `classes` (default: the ones the user plays)."""
    want = set(classes if classes is not None else prof.keep.my_classes)
    n = 0
    for (sid, layer), val in item.layered.items():
        cls = None
        if sid == S["CLASS_SKILLS"]:
            cls = layer
        elif sid == S["TAB"]:
            cls = layer // 8
        if cls is None or cls == prof.class_id:
            continue
        if ID_CLASS.get(cls) in want:
            n += val
    return n


def can_use(item: OwnedItem, inv: Inventory, prof: BuildProfile,
            failed_equips: Iterable[int] = ()) -> bool:
    info = item.info
    if not info.slots:
        return False
    if info.class_only and info.class_only != prof.char_class:
        return False
    if item.id in set(failed_equips):
        return False      # the game refused it: an affix needs a higher level
    return (info.level_req <= inv.level and info.str_req <= inv.strength
            and info.dex_req <= inv.dexterity)


# ---- the plan --------------------------------------------------------------

@dataclass
class Decision:
    item: OwnedItem
    action: str          # equip / keep / stash / sell / drop / identify / repair
    reason: str
    slot: Optional[str] = None
    replaces: Optional[OwnedItem] = None

    def as_dict(self) -> dict:
        return {"item": self.item.describe(), "cls": self.item.cls,
                "id": self.item.id, "action": self.action,
                "reason": self.reason, "slot": self.slot,
                "replaces": self.replaces.describe() if self.replaces else None}


@dataclass
class GearPlan:
    identify: List[Decision] = field(default_factory=list)
    equip: List[Decision] = field(default_factory=list)
    repair: List[Decision] = field(default_factory=list)
    stash: List[Decision] = field(default_factory=list)
    sell: List[Decision] = field(default_factory=list)
    drop: List[Decision] = field(default_factory=list)
    keep: List[Decision] = field(default_factory=list)   # stays in the bag
    # stash -> bag: charms in the personal stash that belong in the bag
    withdraw: List[Decision] = field(default_factory=list)

    @property
    def needs_town(self) -> bool:
        return bool(self.repair or self.sell or self.stash or self.withdraw)

    def all(self) -> List[Decision]:
        return (self.identify + self.equip + self.repair + self.stash
                + self.sell + self.drop + self.keep + self.withdraw)

    def summary(self) -> Dict[str, List[str]]:
        return {k: [f"{d.item.describe()}: {d.reason}" for d in getattr(self, k)]
                for k in ("identify", "equip", "repair", "stash", "sell",
                          "drop", "keep", "withdraw") if getattr(self, k)}


REPAIR_WORN = 0.35        # repair the chosen gear once it is this worn
KEEP_SOCKET_BASES = 2     # keep this many socketed bases per (type, sockets)
GOLD_DROP_FRACTION = 0.95 # carrying this much of the cap: selling is wasted


def choose_loadout(inv: Inventory, prof: BuildProfile,
                   failed_equips: Iterable[int] = ()) -> Dict[str, OwnedItem]:
    """The best item for every slot among what is worn and in the bag."""
    equipped = inv.equipped()
    pool = [i for i in inv.items if i.location in ("bag", "equipped")
            and (i.info.code not in QUEST_ITEM_CODES
                 or i.location == "equipped")]       # never wield the Malus
    usable = [i for i in pool if can_use(i, inv, prof, failed_equips)]

    def best(cands: List[OwnedItem]) -> Optional[OwnedItem]:
        if not cands:
            return None
        # ties go to what is already worn (no pointless swaps)
        return max(cands, key=lambda i: (round(potential_score(i, prof), 3),
                                         i.location == "equipped"))

    chosen: Dict[str, OwnedItem] = {}
    single = ["head", "torso", "gloves", "feet", "belt", "neck"]
    for slot in single:
        b = best([i for i in usable if slot in i.info.slots])
        if b:
            chosen[slot] = b

    # rings: two slots, filled from the best two
    rings = sorted([i for i in usable if "right_ring" in i.info.slots],
                   key=lambda i: potential_score(i, prof), reverse=True)[:2]
    ring_slots = ["right_ring", "left_ring"]
    worn = {s: equipped.get(s) for s in ring_slots}
    placed: Dict[str, OwnedItem] = {}
    for r in rings:                  # a ring already worn stays in its slot
        if r.slot in ring_slots:
            placed[r.slot] = r
    for r in rings:
        if r.slot in ring_slots:
            continue
        free = [s for s in ring_slots if s not in placed]
        if free:
            placed[free[0]] = r
    chosen.update(placed)

    # hands: best two-hander vs best one-hander + best shield
    weapons = [i for i in usable if "right_hand" in i.info.slots]
    shields = [i for i in usable if "left_hand" in i.info.slots]
    two = best([w for w in weapons if w.info.two_handed])
    one = best([w for w in weapons if not w.info.two_handed])
    shield = best(shields)
    score_two = potential_score(two, prof) if two else -1
    score_one = ((potential_score(one, prof) if one else 0)
                 + (potential_score(shield, prof) if shield else 0)
                 if (one or shield) else -1)
    if two and score_two >= score_one:
        chosen["right_hand"] = two
    else:
        if one:
            chosen["right_hand"] = one
        if shield:
            chosen["left_hand"] = shield

    return chosen


def comfortable_gold(level: int) -> int:
    """Gold a character of this level wants in reserve for potions,
    scrolls and repairs before it can afford to leave junk on the floor."""
    return 500 + 400 * max(1, level)


def plan_gear(inv: Inventory, prof: Optional[BuildProfile] = None,
              where: str = "town", failed_equips: Iterable[int] = (),
              stash_known: Iterable[OwnedItem] = ()) -> GearPlan:
    """Decide what to wear and what to do with everything else.

    where: "town" (a vendor is near: throw = sell) or "field" (throw = drop,
    only when gold is comfortable; otherwise it waits for a town trip).
    """
    prof = prof or BuildProfile(char_class=inv.char_class)
    plan = GearPlan()
    equipped = inv.equipped()
    chosen = choose_loadout(inv, prof, failed_equips)
    chosen_ids = {i.id for i in chosen.values()}

    # equip + identify + repair
    for slot, item in sorted(chosen.items()):
        cur = equipped.get(slot)
        if item.location != "equipped":
            if item.quality >= Q_MAGIC and not item.identified:
                plan.identify.append(Decision(
                    item, "identify", "upgrade: identify before wearing", slot))
            why = (f"better than {cur.describe()} "
                   f"({potential_score(item, prof):.0f} vs "
                   f"{potential_score(cur, prof):.0f})" if cur
                   else "slot is empty")
            plan.equip.append(Decision(item, "equip", why, slot, cur))
        elif item.quality >= Q_MAGIC and not item.identified:
            plan.identify.append(Decision(
                item, "identify", "worn but unidentified: bonuses inactive",
                slot))
        if item.broken or item.worn_pct >= REPAIR_WORN:
            state = "broken" if item.broken else f"{item.worn_pct:.0%} worn"
            plan.repair.append(Decision(
                item, "repair", f"best for {slot}, {state}: repair", slot))

    # everything else: keep or throw
    bag_tight = inv.find_bag_space(2, 3) is None
    known = {s.id: s for s in stash_known}
    for s in inv.stored_elsewhere():
        known.setdefault(s.id, s)
    counted: Dict[Tuple[int, int], int] = {}
    for s in known.values():
        # a finished runeword is not a base (the Lore Casque counted as a
        # spare 2-socket helm, 2026-12-19)
        if s.socketed and s.quality <= 3 and not s.runeword:
            k = (s.info.type, s.sockets)
            counted[k] = counted.get(k, 0) + 1
    gold_full = inv.gold >= GOLD_DROP_FRACTION * inv.gold_cap
    # in town only: in the field a potion past the reserve is a refill
    surplus = potion_surplus(inv) if where == "town" else {}
    charms: List[OwnedItem] = []
    for item in inv.items:
        if item.location not in ("bag", "equipped") or item.id in chosen_ids:
            continue
        if item.id in surplus:
            _throw(plan, item, surplus[item.id], inv, where, gold_full,
                   bag_tight)
            continue
        if item.location == "equipped":
            # a worn item that lost its slot: the equip above swaps it out
            pass
        if item.location == "bag" and item.info.type in CHARM_TYPES \
                and item.info.code not in prof.keep.keep_codes \
                and item.info.code not in prof.keep.sell_codes:
            charms.append(item)      # decided together below (space)
            continue
        keep, reason = _keep_or_throw(item, inv, prof, chosen, counted,
                                      failed_equips)
        if keep == "bag":
            if item.quality >= Q_MAGIC and not item.identified:
                # 15:24, user: an unidentified grand and large charm sat in
                # the bag through a town trip with 5 ID scrolls bought. An
                # unidentified charm gives nothing -- its bonuses only count
                # once identified.
                plan.identify.append(Decision(
                    item, "identify",
                    "kept in the bag but unidentified: no bonuses until "
                    "identified"))
            plan.keep.append(Decision(item, "keep", reason))
        elif keep == "stash":
            if (item.quality >= Q_MAGIC and not item.identified
                    and item.quality in (Q_SET, Q_UNIQUE, Q_RARE)):
                plan.identify.append(Decision(item, "identify",
                                              "keeper: identify it"))
            plan.stash.append(Decision(item, "stash", reason))
        else:
            _throw(plan, item, reason, inv, where, gold_full, bag_tight)
    # the personal stash is only reachable in town
    stashed = [i for i in inv.items if i.location == "page4"
               and i.info.type in CHARM_TYPES
               and i.info.code not in prof.keep.keep_codes] \
        if where == "town" else []
    if charms or stashed:
        _plan_charms(plan, charms, inv, prof, where, gold_full, bag_tight,
                     stashed)
    return plan


def _throw(plan: GearPlan, item: OwnedItem, reason: str, inv: Inventory,
           where: str, gold_full: bool, bag_tight: bool) -> None:
    """Sell or drop an item the character does not want."""
    if (item.quality >= Q_MAGIC and not item.identified
            and where == "town" and not gold_full):
        # 2026-11-15 12:57: an unidentified rare went to the vendor
        # for 137 gold. Identified, it sells for several times that.
        plan.identify.append(Decision(
            item, "identify",
            "identify before selling: it sells for more"))
    if where == "town" and not gold_full:
        plan.sell.append(Decision(item, "sell", reason))
    elif where == "town":
        plan.drop.append(Decision(
            item, "drop", reason + "; gold at the cap, selling wastes it"))
    elif (item.quality == Q_MAGIC and item.identified
            and bag_tight
            and inv.gold >= comfortable_gold(inv.level)):
        plan.drop.append(Decision(
            item, "drop",
            reason + f"; identified magic junk while bag is tight and gold {inv.gold} is comfortable"))
    elif item.quality >= Q_MAGIC:
        # user, 19:06: "it dropped a rare item" (rare armor #2897,
        # dropped in Dark Wood because gold was "comfortable").
        # Rare, set and unique items are always carried to town;
        # unidentified magic items also wait for town/identify.
        plan.sell.append(Decision(
            item, "sell", reason + "; magic or better: identify and "
            "sell in town, never dropped"))
    elif inv.gold >= comfortable_gold(inv.level):
        plan.drop.append(Decision(
            item, "drop", reason + f"; gold {inv.gold} is comfortable"))
    else:
        plan.sell.append(Decision(
            item, "sell", reason + "; low on gold: sell in town"))


def _plan_charms(plan: GearPlan, charms: List[OwnedItem], inv: Inventory,
                 prof: BuildProfile, where: str, gold_full: bool,
                 bag_tight: bool, stashed: List[OwnedItem] = ()) -> None:
    """Charms in the bag, valued for this build and weighed against the
    bag space loot needs, and charms in the personal stash (page 4 of the
    character's own inventory) that should come back into the bag
    (bot/charms.py; user, 2026-12-18)."""
    from .charms import CharmRules, plan_charms
    leaving = {d.item.id for d in plan.sell + plan.drop + plan.stash
               if d.item.location == "bag"}
    freed = sum(w * h for i in inv.bag() if i.id in leaving
                for w, h in [i.size])
    free_after = inv.bag_free_cells() + freed
    for v in plan_charms(charms, prof, inv.level, free_after,
                         CharmRules.of(prof.keep), stashed=stashed):
        it = v.item
        if v.action == "withdraw":
            # only in town: the stash is there
            if where == "town":
                plan.withdraw.append(Decision(it, "withdraw", v.reason))
        elif v.action == "bag":
            if it.quality >= Q_MAGIC and not it.identified:
                plan.identify.append(Decision(
                    it, "identify", "charm kept in the bag: its bonuses "
                    "count only once identified"))
            plan.keep.append(Decision(it, "keep", v.reason))
        elif v.action == "stash":
            plan.stash.append(Decision(it, "stash", v.reason))
        else:
            _throw(plan, it, v.reason, inv, where, gold_full, bag_tight)


# ---- clutter (user, 2026-11-15 18:31) --------------------------------------
# "We do not want more than a full tome of tp scrolls or id scrolls every
# town visit the bot buys more even if they are full cluttering the
# inventory, same with potions. This causes the overburdened issue." -- "And
# keys". Live at 18:31 the bag held both tomes at 20 plus 2 loose TP and 7
# loose ID scrolls, two key stacks (12 + 9) and an antidote potion.
# Quest items that are weapons or armour in the item table (the Horadric
# Malus is a hammer, the Staff of Kings a staff, ...): never sold, dropped
# or stashed by the gear plan.
QUEST_ITEM_CODES = {"hdm", "leg", "msf", "hst", "vip", "g33", "qf1", "qf2",
                    "hfh", "bks", "bkd", "ass", "box", "tr1", "tr2", "j34",
                    "g34", "bbb", "qey", "qhr", "qbr", "mss", "xyz", "ice",
                    "luv", "std"}
TOME_FULL = 20                       # both tomes read 20 at 18:31 (live)
KEY_STACK = 12
SCROLL_TOME = {"tsc": "tbk", "isc": "ibk"}
LOOSE_SCROLLS_NO_TOME = 5            # without a tome: a few singles
# antidote, thawing and stamina potions: never used by the bot
NEVER_USED_POTIONS = {"yps", "wms", "vps"}


def clutter_reason(item: OwnedItem, inv: Inventory) -> Optional[str]:
    """Why an item in the bag is clutter (sell or drop it), or None."""
    code = item.info.code
    if item.location != "bag":
        return None
    if code in SCROLL_TOME:
        if inv.tome(SCROLL_TOME[code]) is not None:
            # a scroll picked up or bought with room in the tome goes into
            # it; a loose one only sits there
            return "loose scroll: the tome carries these"
        loose = sorted(i.id for i in inv.bag() if i.info.code == code)
        if item.id in loose[LOOSE_SCROLLS_NO_TOME:]:
            return f"more than {LOOSE_SCROLLS_NO_TOME} loose scrolls"
        return None
    if code == "key":
        stacks = sorted((i for i in inv.bag() if i.info.code == "key"),
                        key=lambda i: (-i.quantity, i.id))
        if stacks and item.id != stacks[0].id:
            return "one stack of keys is enough"
        return None
    if code in NEVER_USED_POTIONS:
        return "antidote/thawing/stamina potion: never used"
    return None


POTION_NAMES = {"hp": "healing", "mp": "mana", "rv": "rejuvenation"}


def _potion_grade(it: OwnedItem) -> int:
    """hp1..hp5 / mp1..mp5 by the digit; full rejuvenation over the small."""
    code = it.info.code
    if code == "rvl":
        return 2
    if code == "rvs":
        return 1
    return int(code[-1]) if code[-1:].isdigit() else 0


def potion_surplus(inv: Inventory) -> Dict[int, str]:
    """Potions in the bag past what it keeps (belt_plan.BAG_RESERVE, plus a
    potion for every empty belt slot): item id -> why. The best ones are
    kept. Rejuvenation first goes through the cube, 3 into 1 full, when the
    character owns the cube (belt_plan.rejuv_cubes): those three are kept
    for it, and only what is still past the reserve after it is sold."""
    from .belt_plan import BAG_RESERVE, POTION_BAG_MAX_LEVEL, SMALL_REJUV
    from .belt_plan import rejuv_cubes
    bag = [i for i in inv.bag() if i.info.potion in POTION_NAMES]
    if not bag:
        return {}
    try:
        empty = max(0, inv.belt_rows * 4 - len(inv.belt()))
    except Exception:
        empty = 0
    owns_cube = any(i.info.code == "box" for i in inv.items)
    # level POTION_BAG_MAX_LEVEL on: the belt takes every potion town
    # keeps a place for, so a bag potion past an empty belt slot is sold
    # (user, 2026-12-20: no extra potions in the bag past 65 or so)
    no_reserve = int(getattr(inv, "level", 0) or 0) >= POTION_BAG_MAX_LEVEL
    out: Dict[int, str] = {}
    for kind, name in POTION_NAMES.items():
        mine = [i for i in bag if i.info.potion == kind]
        keep_n = (0 if no_reserve else BAG_RESERVE[kind]) + empty
        if kind == "rv":
            small = sorted((i for i in mine if i.info.code == SMALL_REJUV),
                           key=lambda i: i.id)
            full = sorted((i for i in mine if i.info.code != SMALL_REJUV),
                          key=lambda i: i.id)
            cubes = rejuv_cubes(len(small), len(full),
                                reserve=0 if no_reserve
                                else BAG_RESERVE["rv"]) if owns_cube else 0
            left = small[3 * cubes:]           # the cube takes the lowest ids
            extra = len(left) + len(full) + cubes - keep_n
            sell = (left[::-1] + full[::-1])[:max(0, extra)]
            after = (f" after cubing {3 * cubes} into {cubes} full"
                     if cubes else "")
        else:
            ranked = sorted(mine, key=lambda i: (-_potion_grade(i), i.id))
            sell = ranked[keep_n:]
            after = ""
        for it in sell:
            out[it.id] = (f"{len(mine)} {name} potions in the bag{after}; "
                          f"it keeps {keep_n}")
    return out


def pickup_clutter(code: str, inv: Optional[Inventory]) -> Optional[str]:
    """Why picking this item up would only add clutter, or None."""
    if inv is None:
        return None
    if code in SCROLL_TOME:
        tome = inv.tome(SCROLL_TOME[code])
        if tome is not None and tome.quantity >= TOME_FULL:
            return "the tome is full"
        if tome is None and sum(1 for i in inv.bag()
                                if i.info.code == code) >= \
                LOOSE_SCROLLS_NO_TOME:
            return f"already {LOOSE_SCROLLS_NO_TOME} loose scrolls"
        return None
    if code == "key":
        keys = sum(i.quantity for i in inv.bag() if i.info.code == "key")
        if keys >= KEY_STACK:
            return f"already {keys} keys"
        return None
    if code in NEVER_USED_POTIONS:
        return "never used"
    return None


def _keep_or_throw(item: OwnedItem, inv: Inventory, prof: BuildProfile,
                   chosen: Dict[str, OwnedItem],
                   counted: Dict[Tuple[int, int], int],
                   failed_equips: Iterable[int] = ()) -> Tuple[str, str]:
    info: ItemInfo = item.info
    rules = prof.keep
    t = info.type
    if info.code in rules.sell_codes:
        return "throw", "listed in sell_codes"
    if info.code in rules.keep_codes:
        return "stash", "listed in keep_codes"
    if info.code in QUEST_ITEM_CODES:
        return "bag", "quest item"
    if item.runeword:
        # made from runes that cannot be had back: never sold. One the
        # merc should wear stays in the bag (_keep_for_merc runs on sell
        # and drop only), any other goes to the stash.
        return "stash", "runeword"
    clutter = clutter_reason(item, inv)
    if clutter:
        return "throw", clutter
    if t in AMMO_TYPES:
        hand = inv.in_slot("right_hand")
        if hand is not None and hand.info.type in BOW_TYPES:
            return "bag", "ammunition for the bow"
        return "throw", "arrows/bolts: no bow or crossbow in use"
    if t in NEVER_THROW_TYPES or info.potion or t in SUPPLY_TYPES:
        return "bag", "supplies"
    if t in CHARM_TYPES:
        return "bag", "charm: works from the bag"
    if t == T_RUNE and rules.keep_runes:
        return "stash", "rune collection"
    if t in GEM_TYPES and rules.keep_gems:
        return "stash", "gem collection"
    if t == T_JEWEL and rules.keep_jewels:
        return "stash", "jewel"
    if t == T_KEY:
        return "bag", "keys"
    if t == THROW_POTION_TYPE:
        return "throw", "throwing potion"
    if (item.quality == Q_UNIQUE and rules.keep_uniques) or (
            item.quality == Q_SET and rules.keep_sets):
        return "stash", "unique/set: save for later or another character"
    owner = info.class_only
    if owner and owner != prof.char_class:
        if owner in rules.my_classes and item.quality >= Q_MAGIC:
            return "stash", f"for your {owner}"
        return "throw", f"{owner}-only item; you do not play one: gold"
    if other_class_skill_bonus(item, prof) >= 2:
        return "stash", "+skills for another class you play"
    if (item.socketed and item.quality <= 3
            and item.sockets in rules.socket_counts
            and rules.socket_bases_per_kind > 0):
        k = (t, item.sockets)
        if counted.get(k, 0) < rules.socket_bases_per_kind:
            counted[k] = counted.get(k, 0) + 1
            return "stash", f"{item.sockets}-socket base for a runeword"
    # an upgrade we cannot use yet
    slots = info.slots
    if slots and item.quality >= Q_MAGIC:
        mine = min((potential_score(chosen[s], prof) if s in chosen else 0.0)
                   for s in slots)
        mine_score = potential_score(item, prof)
        refused = item.id in set(failed_equips)
        if rules.keep_upgrades_for_later and mine_score > mine * 1.1 and \
                mine_score > 10 and (refused or not can_use(item, inv, prof)):
            need = ("the game refused it: an affix needs a higher level"
                    if refused else f"needs level {info.level_req}")
            return "stash", (f"upgrade for later ({mine_score:.0f} vs "
                             f"{mine:.0f}, {need})")
    if item.quality >= Q_RARE and potential_score(item, prof) >= \
            rules.rare_min_score:
        return "stash", "strong rare"
    if slots or info.category in ("weapon", "armor"):
        return "throw", "not better than what is worn"
    return "bag", "unknown kind: leave it"
