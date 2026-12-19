"""
Mercenary management: what the merc is, what it wears, what would be
better, and where to click to put it on.

Read from memory (bot/memory/d2r.py): the merc is a monster unit of a hire
class (271 Rogue, 338 Desert Guard, 359 Iron Wolf, 560/561 Barbarian) with
stats (level 12, strength 0, dexterity 2, life 6/7 fixed point, defense 31,
resistances 39/41/43/45) and an inventory list like the player's -- its
equipped items have body location 1 head, 3 torso, 4 right hand (weapon),
5 left hand (shield).

Merc panel (user screenshot 2026-11-15 17:07, 1920x1080, opened with O):
    helm   box 272..402 x 103..233   -> centre (337, 168)
    armor  box 272..402 x 243..432   -> centre (337, 337)
    weapon box  55..183 x 188..432   -> centre (119, 310)   (right hand)
    shield box 490..618 x 188..432   -> centre (554, 310)   (left hand)
Equipping: pick the item up from the bag (inventory open beside the merc
panel), click the merc's slot; the old item comes back on the cursor and is
put in the bag.

Weapons by merc (item types: 27 bow, 30 sword, 33 spear, 34 polearm,
2 shield, 37 helm, 76 circlet, 3 body armor). Mercs cannot use class-only
items.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Tuple

MERC_TYPES: Dict[int, Tuple[str, int]] = {
    271: ("Rogue", 1), 338: ("Desert Guard", 2), 359: ("Iron Wolf", 3),
    560: ("Barbarian", 5), 561: ("Barbarian", 5)}
WEAPON_TYPES: Dict[int, frozenset] = {
    271: frozenset({27}),                 # bows (not crossbows)
    338: frozenset({33, 34}),             # spears and polearms
    359: frozenset({30}),                 # one-handed swords (+ shield)
    560: frozenset({30}), 561: frozenset({30})}
SHIELD_USERS = {359}
HELM_TYPES = frozenset({37, 76})
ARMOR_TYPES = frozenset({3})
SHIELD_TYPES = frozenset({2})

# merc panel slot centres at 1920x1080
SLOT_XY = {"head": (337, 168), "torso": (337, 337),
           "right_hand": (119, 310), "left_hand": (554, 310)}
MERC_KEY = "o"
TITLE_BOX = (200, 20, 470, 100)     # where the "MERCENARY" title is searched

S_STR, S_ENE, S_DEX, S_VIT = 0, 1, 2, 3
S_LIFE, S_MAXLIFE, S_LEVEL = 6, 7, 12
S_DEF, S_ED_MAX, S_ED_MIN = 31, 17, 18
S_MIN1, S_MAX1, S_MIN2, S_MAX2 = 21, 22, 23, 24
S_FIRE, S_LIGHT, S_COLD, S_POIS = 39, 41, 43, 45
S_ALLRES_NONE = 0
S_IAS, S_LL, S_CB, S_DS = 93, 60, 136, 141


@dataclass
class MercStatus:
    present: bool = False
    dead: bool = False
    cls: Optional[int] = None
    level: int = 0
    life: int = 0
    maxlife: int = 0
    strength: int = 0
    dexterity: int = 0
    defense: int = 0
    resists: Tuple[int, int, int, int] = (0, 0, 0, 0)
    gear: Dict[str, str] = field(default_factory=dict)

    @property
    def kind(self) -> str:
        return MERC_TYPES.get(self.cls, ("Mercenary", 0))[0] \
            if self.cls is not None else "none"

    @property
    def life_pct(self) -> float:
        return 100.0 * self.life / self.maxlife if self.maxlife else 0.0

    def summary(self) -> str:
        if not self.present:
            return "no mercenary" if not self.dead else "mercenary DEAD"
        gear = ", ".join(f"{k}: {v}" for k, v in self.gear.items()) or \
            "no gear"
        return (f"{self.kind} level {self.level}, life {self.life}/"
                f"{self.maxlife}, str {self.strength} dex {self.dexterity}, "
                f"res {'/'.join(str(r) for r in self.resists)}; {gear}")

    def as_dict(self) -> dict:
        return {"present": self.present, "dead": self.dead, "cls": self.cls,
                "kind": self.kind, "level": self.level, "life": self.life,
                "maxlife": self.maxlife, "str": self.strength,
                "dex": self.dexterity, "defense": self.defense,
                "resists": list(self.resists), "gear": self.gear}


def _fp(v: Optional[int]) -> int:
    """Life is fixed point (<< 8) in some reads; normalise."""
    v = int(v or 0)
    return v >> 8 if v > 5000 else v


# The client keeps the merc's CURRENT life as a fraction out of 128 (the
# server only sends it a percentage), while MAX life is real points:
#   2026-11-15 17:36  level 7 Rogue, full health: life 128 / max 81
#   2026-11-23 09:30  level 14 Desert Guard just resurrected: 128 / 195
#   2026-11-23 later  full merc shown as 56.9% = 128 / 225
# (user, 2026-11-23: "merc health is displaying low when it is actually
# full"). Dividing one by the other read a full merc as half dead once its
# max life passed 128.
LIFE_SCALE = 128


def life_pct(cur: Optional[int], mx: Optional[int] = None
             ) -> Optional[float]:
    """The merc's life in %, from its life stat (out of LIFE_SCALE) --
    max life only when the life stat is above the scale (real points)."""
    if cur is None:
        return None
    cur = _fp(cur)
    if cur <= 0:
        return 0.0
    if cur <= LIFE_SCALE:
        return round(100.0 * cur / LIFE_SCALE, 1)
    mx = _fp(mx)
    return round(min(100.0, 100.0 * cur / mx), 1) if mx else 100.0


def status_from(unit, items: Iterable) -> MercStatus:
    """MercStatus from the merc Unit (stats read) and its items."""
    if unit is None:
        return MercStatus()
    st = unit.stats or {}
    life, mx = _fp(st.get(S_LIFE)), _fp(st.get(S_MAXLIFE))
    pct = life_pct(st.get(S_LIFE), st.get(S_MAXLIFE))
    if mx and pct is not None:
        # life in points of the real max (see LIFE_SCALE)
        life = int(round(mx * pct / 100.0))
    from .valuables import display_name
    gear = {}
    for it in items:
        if getattr(it, "mode", None) == 1 and it.slot:
            try:
                gear[it.slot] = display_name(it)
            except Exception:
                gear[it.slot] = it.describe()
    return MercStatus(
        present=True, dead=bool(unit.dead or (st.get(S_LIFE) is not None
                                              and life <= 0)),
        cls=unit.cls, level=int(st.get(S_LEVEL, 0) or 0), life=life,
        maxlife=mx, strength=int(st.get(S_STR, 0) or 0),
        dexterity=int(st.get(S_DEX, 0) or 0),
        defense=int(st.get(S_DEF, 0) or 0),
        resists=tuple(int(st.get(s, 0) or 0)
                      for s in (S_FIRE, S_COLD, S_LIGHT, S_POIS)),
        gear=gear)


def slot_for(item, merc_cls: Optional[int]) -> Optional[str]:
    """Which merc slot the item could go in, or None."""
    info = item.info
    if info.class_only or merc_cls not in WEAPON_TYPES:
        return None
    if info.type in HELM_TYPES:
        return "head"
    if info.type in ARMOR_TYPES:
        return "torso"
    if info.type in WEAPON_TYPES[merc_cls]:
        if merc_cls == 359 and info.two_handed:
            return None                    # Iron Wolf: one hand + shield
        return "right_hand"
    if info.type in SHIELD_TYPES and merc_cls in SHIELD_USERS:
        return "left_hand"
    return None


def can_wear(item, merc: MercStatus) -> bool:
    info = item.info
    return (merc.level >= info.level_req and merc.strength >= info.str_req
            and merc.dexterity >= info.dex_req)


def score(item, slot: str, party: Optional[str] = None) -> float:
    """How good the item is for the merc in that slot. Armor: defense,
    resistances and life; weapons: average damage with enhanced damage,
    plus leech, crushing blow, deadly strike and attack speed. With
    `party` (the character's build: caster / melee / hybrid) an aura the
    item carries counts for what it does for that build (Insight's
    Meditation for a caster), and +all skills for the merc's own aura."""
    if party:
        from .runewords import party_bonus
        return _score(item, slot) + party_bonus(item, party)
    return _score(item, slot)


def _score(item, slot: str) -> float:
    st = item.stats or {}
    res = sum(int(st.get(s, 0) or 0) for s in (S_FIRE, S_COLD, S_LIGHT,
                                               S_POIS))
    life = _fp(st.get(S_MAXLIFE, 0))
    extra = 2.0 * res + 1.5 * life
    if slot in ("head", "torso", "left_hand"):
        d = int(st.get(S_DEF, 0) or 0)
        if not d:
            d = (item.info.min_ac + item.info.max_ac) / 2.0
        return d + extra
    lo = st.get(S_MIN2) or st.get(S_MIN1)
    hi = st.get(S_MAX2) or st.get(S_MAX1)
    if not lo or not hi:
        lo, hi = (item.info.dmg2 if item.info.two_handed else item.info.dmg1)
    ed = int(st.get(S_ED_MAX, 0) or 0)
    avg = (float(lo) + float(hi)) / 2.0 * (1.0 + ed / 100.0)
    bonus = (int(st.get(S_IAS, 0) or 0) * 0.3 + int(st.get(S_LL, 0) or 0)
             + int(st.get(S_CB, 0) or 0) + int(st.get(S_DS, 0) or 0) * 0.5)
    return avg * 4.0 + bonus + extra


@dataclass
class Upgrade:
    item: object
    slot: str
    gain: float
    old: Optional[object] = None

    def describe(self) -> str:
        return (f"{self.item.describe()} -> merc {self.slot} "
                f"(+{self.gain:.0f} over "
                f"{self.old.describe() if self.old else 'nothing'})")


MIN_GAIN = 3.0


def upgrades(candidates: Iterable, worn: Iterable, merc: MercStatus,
             failed: Iterable[int] = (), party: Optional[str] = None
             ) -> List[Upgrade]:
    """Best upgrade per merc slot among `candidates` (identified items in the
    bag the character does not wear)."""
    if not merc.present or merc.dead or merc.cls not in WEAPON_TYPES:
        return []
    failed = set(failed)
    current = {getattr(i, "slot", None): i for i in worn}
    best: Dict[str, Upgrade] = {}
    for it in candidates:
        if it.id in failed or not getattr(it, "identified", True):
            continue
        slot = slot_for(it, merc.cls)
        if slot is None or not can_wear(it, merc):
            continue
        old = current.get(slot)
        gain = score(it, slot, party) - (score(old, slot, party)
                                         if old else 0.0)
        if gain < MIN_GAIN:
            continue
        if slot not in best or gain > best[slot].gain:
            best[slot] = Upgrade(it, slot, gain, old)
    # a two-handed weapon for an Iron Wolf is filtered above; a shield only
    # matters while the weapon is one-handed
    return sorted(best.values(), key=lambda u: -u.gain)


def ground_view(item):
    """A ground item (d2r_loot.GroundItem) seen as an owned item, for
    upgrades(): base info, stats, id, identified flag."""
    from types import SimpleNamespace
    from .memory.d2r_items import item_info
    info = item_info(item.cls)
    return SimpleNamespace(
        info=info, stats=dict(item.stats or {}), id=item.id,
        quality=item.quality, identified=bool(item.flags & 0x10),
        describe=lambda: item.describe())
