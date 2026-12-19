"""
Charms: which ones earn their bag space.

User, 2026-12-18: "the bot needs to manage its own charms and inventory
space also. it should be able to know which charms are benificial or not".

A charm works only from the bag (never from the stash or the cube), only
once identified, and only when the character meets its level requirement.
Every cell it takes is a cell less for loot. So each charm is valued for
this character -- its stats weighed with the build's own weights
(bot/gear.py) plus what only charms carry (a skill tab, -enemy resistance,
the sunder charms) -- and divided by the cells it takes:

  worthless   less than charm_worthless_per_cell per cell (default 1.0):
              +attack rating or +max damage on a caster, +1 strength.
              Sold, whatever the room.
  weak        below charm_min_per_cell (default 5.0) per cell: kept only
              while the bag still has charm_min_free cells free for loot
              after the town trip; sold when the room is needed.
  strong      at or above it: kept up to charm_cells cells, best per cell
              first; a strong charm that does not fit goes to the stash.
              A strong charm in the personal stash comes back out when it
              beats one in the bag, or once its level has come -- if the
              bag keeps charm_min_free cells (weak charms are sold first).
  later       its level requirement is not met yet: gives nothing now.
              Stashed when it will be strong, sold otherwise.
  unique      Annihilus, Hellfire Torch, Gheed's Fortune and the sunder
              charms: never sold. In the bag when they help now (they come
              before every magic charm), otherwise stashed.

Level requirements: a magic charm's is the highest of its affixes', taken
from the game's own affix tables (d2data magicprefix/magicsuffix, D2R 3.x,
spawnable charm affixes only): the most lenient affix whose range holds the
stat's value. Uniques: uniqueitems.txt "lvl req".

Pure logic: no memory, no clicks. bot/gear.py plan_gear() calls
plan_charms() and turns the verdicts into keep / stash / sell / drop.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Set, Tuple

CHARM_CELLS = {"cm1": 1, "cm2": 2, "cm3": 3}
Q_UNIQUE = 7
STAT_ALLSKILLS, STAT_CLASS_SKILLS, STAT_TAB = 127, 83, 188

# -enemy resistance (passive_*_pierce) and sunder charms (item_pierce_*_
# immunity), by element (itemstatcost.txt ids)
PIERCE = {"fire": 333, "light": 334, "cold": 335, "poison": 336,
          "magic": 358, "physical": 366}
SUNDER = {"cold": 187, "fire": 189, "light": 190, "poison": 191,
          "physical": 192, "magic": 193}
SUNDER_REQ = 75

W_MAIN_TAB = 60.0          # +1 to the tab the build's skills are in
W_OTHER_TAB = 15.0         # +1 to another tab of the character's class
W_PIERCE = 6.0             # per -1% enemy resistance of the build's element
W_SUNDER = 150.0           # breaks the immunity of the build's element
W_ELEM_DMG = {"melee": 0.5, "hybrid": 0.25, "caster": 0.0}
W_STAMINA = 0.05

# Sorceress tabs in bot/skill_tree.py: 0 Cold, 1 Lightning, 2 Fire. The
# item stat 188 layer is class * 8 + (2 - that tab): Chilling (+1 Cold
# Skills) is magicprefix param 5 = class 1 * 3 + 2 -> layer 1 * 8 + 2.
SORC_TAB_ELEMENT = {0: "cold", 1: "light", 2: "fire"}
OTHER_ELEMENTS = {
    112: "magic", 121: "light",                     # Blessed Hammer, FoH
    92: "poison", 83: "poison", 73: "poison",       # Poison Nova, ...
    84: "magic", 93: "magic", 67: "magic",          # Bone Spear, Spirit, Teeth
    35: "light", 24: "light", 34: "light",          # Lightning Fury, ...
    15: "poison", 25: "poison",                     # Poison Javelin, Plague
    230: "cold", 235: "cold", 250: "cold",          # Arctic Blast, ...
    225: "fire", 234: "fire", 244: "fire", 249: "fire",
    251: "fire", 271: "light", 276: "light", 261: "light",
}

# stat ids -> affix property code (for the level requirement)
STAT_CODE = {0: "str", 2: "dex", 7: "hp", 9: "mana", 11: "stam",
             19: "att", 21: "dmg-min", 22: "dmg-max", 31: "ac",
             39: "res-fire", 41: "res-ltng", 43: "res-cold", 45: "res-pois",
             48: "fire-min", 49: "fire-max", 50: "ltng-min", 51: "ltng-max",
             54: "cold-min", 55: "cold-max", 79: "gold%", 80: "mag%"}
FRW, FHR = 96, 99
RES = (39, 41, 43, 45)

# (property, charm) -> [(min, max, levelreq)], spawnable charm affixes of
# D2R 3.x (d2data magicprefix.json + magicsuffix.json), the stats above only
AFFIX_REQ: Dict[Tuple[str, str], List[Tuple[int, int, int]]] = {
    ('ac', 'cm1'): [(1, 1, 1), (4, 8, 15), (15, 20, 28), (20, 30, 40)],
    ('ac', 'cm2'): [(2, 3, 1), (4, 6, 10), (8, 12, 15), (13, 18, 19),
                    (20, 30, 24), (30, 40, 30), (45, 60, 37)],
    ('ac', 'cm3'): [(3, 5, 1), (6, 9, 5), (10, 12, 9), (13, 15, 12),
                    (16, 22, 16), (23, 30, 20), (33, 40, 24), (44, 50, 29),
                    (60, 100, 34)],
    ('att', 'cm1'): [(2, 4, 1), (6, 12, 15), (10, 20, 21), (13, 24, 31),
                     (25, 36, 49)],
    ('att', 'cm2'): [(4, 8, 1), (6, 12, 5), (10, 20, 14), (13, 25, 12),
                     (21, 48, 21), (26, 38, 18), (39, 51, 26), (52, 64, 36),
                     (65, 77, 44)],
    ('att', 'cm3'): [(6, 12, 1), (10, 20, 11), (13, 27, 5), (21, 48, 16),
                     (28, 42, 9), (43, 57, 14), (49, 76, 21), (58, 72, 18),
                     (73, 87, 23), (88, 102, 29), (103, 117, 35),
                     (118, 132, 41)],
    ('balance', 'cm1'): [(5, 5, 29)],
    ('balance', 'cm2'): [(8, 8, 14)],
    ('balance', 'cm3'): [(12, 12, 1)],
    ('cold-max', 'cm1'): [(2, 2, 10), (2, 4, 20), (3, 4, 15), (5, 6, 25),
                          (5, 8, 34), (7, 9, 38), (9, 14, 58), (15, 20, 83)],
    ('cold-max', 'cm2'): [(2, 3, 6), (3, 5, 13), (4, 5, 11), (6, 8, 18),
                          (6, 10, 21), (9, 12, 27), (11, 20, 41),
                          (21, 30, 61)],
    ('cold-max', 'cm3'): [(2, 2, 3), (2, 3, 6), (3, 4, 6), (4, 8, 11),
                          (5, 7, 11), (8, 11, 17), (9, 15, 22), (16, 25, 38)],
    ('dex', 'cm1'): [(1, 1, 5), (2, 2, 16)],
    ('dex', 'cm2'): [(2, 3, 2), (4, 5, 13)],
    ('dex', 'cm3'): [(3, 4, 1), (5, 6, 10)],
    ('dmg-max', 'cm1'): [(1, 1, 73), (1, 1, 77), (1, 3, 21)],
    ('dmg-max', 'cm2'): [(1, 1, 16), (1, 1, 19), (1, 3, 14), (2, 2, 44),
                         (2, 2, 48), (4, 6, 21)],
    ('dmg-max', 'cm3'): [(1, 1, 1), (1, 1, 5), (1, 3, 11), (2, 2, 29),
                         (2, 2, 33), (3, 3, 59), (3, 4, 63), (4, 6, 16),
                         (7, 10, 21)],
    ('dmg-min', 'cm1'): [(1, 1, 82)],
    ('dmg-min', 'cm2'): [(1, 1, 22), (2, 2, 52)],
    ('dmg-min', 'cm3'): [(1, 1, 11), (2, 2, 37), (3, 3, 67)],
    ('fire-max', 'cm1'): [(2, 2, 8), (2, 3, 15), (3, 4, 15), (4, 10, 32),
                          (5, 8, 24), (9, 13, 37), (11, 19, 56), (20, 29, 81)],
    ('fire-max', 'cm2'): [(2, 2, 5), (2, 3, 9), (3, 5, 10), (4, 12, 20),
                          (6, 11, 18), (12, 17, 26), (13, 27, 39),
                          (28, 43, 59)],
    ('fire-max', 'cm3'): [(2, 2, 2), (2, 3, 3), (3, 3, 6), (4, 7, 10),
                          (4, 7, 11), (8, 14, 16), (8, 19, 21), (20, 36, 35)],
    ('gold%', 'cm1'): [(5, 10, 15)],
    ('gold%', 'cm2'): [(5, 10, 5), (11, 22, 15)],
    ('gold%', 'cm3'): [(10, 20, 1), (21, 30, 5), (31, 40, 14)],
    ('hp', 'cm1'): [(5, 10, 14), (11, 15, 17), (16, 20, 39)],
    ('hp', 'cm2'): [(6, 10, 9), (11, 15, 9), (16, 20, 19), (21, 25, 34),
                    (26, 30, 50), (31, 35, 66)],
    ('hp', 'cm3'): [(5, 10, 1), (11, 15, 6), (16, 20, 14), (21, 25, 23),
                    (26, 30, 37), (31, 35, 53), (36, 40, 69), (41, 45, 83),
                    (46, 50, 97)],
    ('ltng-max', 'cm1'): [(3, 6, 9), (6, 11, 17), (7, 10, 15), (11, 18, 25),
                          (12, 24, 33), (19, 28, 37), (25, 43, 57),
                          (44, 71, 82)],
    ('ltng-max', 'cm2'): [(3, 5, 5), (5, 9, 10), (6, 13, 10), (10, 26, 20),
                          (14, 25, 18), (26, 38, 26), (27, 58, 40),
                          (59, 90, 60)],
    ('ltng-max', 'cm3'): [(2, 3, 3), (4, 5, 5), (4, 7, 5), (6, 17, 10),
                          (8, 21, 11), (18, 44, 21), (22, 33, 16),
                          (45, 79, 36)],
    ('mag%', 'cm1'): [(3, 5, 18), (6, 7, 33)],
    ('mag%', 'cm2'): [(1, 1, 0), (2, 3, 0), (4, 6, 0)],
    ('mag%', 'cm3'): [(1, 4, 0), (5, 7, 0), (8, 12, 0)],
    ('mana', 'cm1'): [(1, 2, 12), (3, 7, 12), (8, 12, 24), (13, 17, 40)],
    ('mana', 'cm2'): [(2, 4, 1), (5, 7, 6), (8, 12, 12), (13, 18, 18),
                      (19, 23, 25), (24, 29, 33), (30, 34, 41)],
    ('mana', 'cm3'): [(3, 7, 1), (8, 13, 5), (14, 20, 9), (21, 26, 14),
                      (27, 33, 18), (34, 39, 23), (40, 46, 29), (47, 52, 35),
                      (53, 59, 41)],
    ('move', 'cm1'): [(3, 3, 27)],
    ('move', 'cm2'): [(5, 5, 18)],
    ('move', 'cm3'): [(7, 7, 14)],
    ('res-all', 'cm1'): [(3, 5, 25)],
    ('res-all', 'cm2'): [(3, 5, 12), (6, 8, 26)],
    ('res-all', 'cm3'): [(3, 6, 6), (8, 12, 10), (13, 15, 27)],
    ('res-one', 'cm1'): [(3, 5, 1), (6, 7, 10), (8, 9, 20), (10, 11, 32)],
    ('res-one', 'cm2'): [(4, 7, 1), (8, 10, 12), (11, 12, 18), (13, 15, 27)],
    ('res-one', 'cm3'): [(7, 15, 1), (16, 20, 7), (21, 25, 15), (26, 30, 22)],
    ('skilltab', 'cm3'): [(1, 1, 42)],
    ('stam', 'cm1'): [(4, 8, 0), (9, 16, 15)],
    ('stam', 'cm2'): [(8, 16, 0), (17, 25, 5), (26, 32, 15)],
    ('stam', 'cm3'): [(12, 24, 1), (25, 36, 5), (37, 50, 15)],
    ('str', 'cm1'): [(1, 1, 5), (2, 2, 16)],
    ('str', 'cm2'): [(2, 3, 2), (4, 5, 13)],
    ('str', 'cm3'): [(3, 4, 1), (5, 6, 10)],
}
UNIQUE_REQ = {"cm1": 70, "cm2": 75}      # Annihilus, Hellfire Torch
GHEED_REQ = 62

# stat 188 layer -> what the grand charm says (magicprefix names, D2R 3.x)
TAB_NAMES = {
    0: "Amazon Bow", 1: "Amazon Passive", 2: "Amazon Javelin",
    8: "Fire", 9: "Lightning", 10: "Cold",
    16: "Necromancer Curses", 17: "Poison and Bone", 18: "Summoning",
    24: "Paladin Combat", 25: "Offensive Auras", 26: "Defensive Auras",
    32: "Barbarian Masteries", 33: "Barbarian Combat", 34: "Warcries",
    40: "Druid Summoning", 41: "Shape Shifting", 42: "Elemental",
    48: "Traps", 49: "Shadow Disciplines", 50: "Martial Arts",
    56: "Warlock (Fiendish)", 57: "Warlock (Sullied)",
    58: "Warlock (Chaotic)",
}

STAT_NAMES = {0: "str", 1: "ene", 2: "dex", 3: "vit", 7: "life", 9: "mana",
              11: "stamina", 19: "AR", 21: "min dmg", 22: "max dmg",
              31: "def", 39: "fire res", 41: "light res", 43: "cold res",
              45: "poison res", 48: "fire min", 49: "fire max",
              50: "light min", 51: "light max", 54: "cold min",
              55: "cold max", 79: "% gold", 80: "% MF", 85: "% exp",
              87: "% cheaper", 96: "% FRW", 99: "% FHR"}


@dataclass
class CharmRules:
    cells: int = 12              # most bag cells charms may take
    min_free: int = 14           # cells left free for loot after town
    min_per_cell: float = 5.0    # strong from here
    worthless_per_cell: float = 1.0

    @classmethod
    def of(cls, keep) -> "CharmRules":
        return cls(cells=int(getattr(keep, "charm_cells", cls.cells)),
                   min_free=int(getattr(keep, "charm_min_free",
                                        cls.min_free)),
                   min_per_cell=float(getattr(keep, "charm_min_per_cell",
                                              cls.min_per_cell)),
                   worthless_per_cell=float(getattr(
                       keep, "charm_worthless_per_cell",
                       cls.worthless_per_cell)))


@dataclass
class CharmVerdict:
    item: object                 # OwnedItem
    action: str                  # "bag", "stash" or "throw"
    kind: str                    # worthless / weak / strong / later / unique
    value: float                 # what it gives this character now
    per_cell: float
    cells: int
    level_req: int
    reason: str


def is_charm(item) -> bool:
    return item.info.code in CHARM_CELLS


def cells(item) -> int:
    return CHARM_CELLS.get(item.info.code, 1)


def _req_for(prop: str, code: str, value: int) -> int:
    rows = AFFIX_REQ.get((prop, code))
    if not rows:
        return 0
    fits = [req for lo, hi, req in rows if lo <= value <= hi]
    if fits:
        return min(fits)
    # outside every range (a value the table does not know): the nearest
    # row below it
    below = [req for lo, hi, req in rows if hi < value]
    return max(below) if below else 0


def level_req(item) -> int:
    """The level the character needs before the charm does anything."""
    code = item.info.code
    st = item.stats
    if item.quality == Q_UNIQUE:
        if any(st.get(s) for s in SUNDER.values()):
            return SUNDER_REQ
        if code == "cm3":
            return GHEED_REQ
        return UNIQUE_REQ.get(code, 0)
    req = item.info.level_req or 0
    res = [st.get(r, 0) for r in RES]
    all_res = res[0] > 0 and len(set(res)) == 1
    if all_res:
        req = max(req, _req_for("res-all", code, res[0]))
    for sid, prop in STAT_CODE.items():
        v = st.get(sid, 0)
        if v <= 0:
            continue
        if sid in RES:
            if all_res:
                continue
            prop = "res-one"
        req = max(req, _req_for(prop, code, v))
    if st.get(FRW, 0) > 0:
        req = max(req, _req_for("move", code, st[FRW]))
    if st.get(FHR, 0) > 0:
        req = max(req, _req_for("balance", code, st[FHR]))
    if any(sid == STAT_TAB for sid, _l in getattr(item, "layered", {})):
        req = max(req, _req_for("skilltab", code, 1))
    return req


def build_elements(prof) -> Set[str]:
    """Elements the build's main skills deal (for -resistance and the
    sunder charms)."""
    out: Set[str] = set()
    try:
        from .skill_tree import SKILLS
    except Exception:
        SKILLS = {}
    for sid in getattr(prof, "main_skills", ()) or ():
        s = SKILLS.get(sid)
        if s is not None and s.cls == 1 and s.tab in SORC_TAB_ELEMENT:
            out.add(SORC_TAB_ELEMENT[s.tab])
        elif sid in OTHER_ELEMENTS:
            out.add(OTHER_ELEMENTS[sid])
    return out


def main_tabs(prof) -> Set[int]:
    """Stat 188 layers of the tabs the build's main skills are in."""
    out: Set[int] = set()
    try:
        from .skill_tree import SKILLS
    except Exception:
        return out
    for sid in getattr(prof, "main_skills", ()) or ():
        s = SKILLS.get(sid)
        if s is not None and 0 <= s.tab <= 2:
            out.add(s.cls * 8 + (2 - s.tab))
    return out


def value(item, prof) -> float:
    """What the charm gives this character once identified and usable."""
    from .gear import potential_score
    st = item.stats
    total = 0.0
    # the gear weights (life, mana, resists, MF, FRW, FHR, attributes, ...)
    # without the "+skills" part: tabs are valued here per charm
    plain = type(item)(**{**item.__dict__, "layered": {}}) \
        if hasattr(item, "__dataclass_fields__") else item
    total += potential_score(plain, prof)
    arch = prof.resolved_archetype() if hasattr(prof, "resolved_archetype") \
        else "caster"
    w_el = W_ELEM_DMG.get(arch, 0.0)
    if w_el:
        for lo, hi in ((48, 49), (50, 51), (54, 55)):
            if st.get(lo) or st.get(hi):
                total += w_el * (st.get(lo, 0) + st.get(hi, 0)) / 2.0
    total += W_STAMINA * st.get(11, 0)
    elements = build_elements(prof)
    for el, sid in PIERCE.items():
        if st.get(sid) and el in elements:
            total += W_PIERCE * st[sid]
    for el, sid in SUNDER.items():
        if st.get(sid) and el in elements:
            total += W_SUNDER
    tabs = main_tabs(prof)
    cid = getattr(prof, "class_id", None)
    for (sid, layer), v in getattr(item, "layered", {}).items():
        if sid == STAT_TAB and layer // 8 == cid:
            total += (W_MAIN_TAB if layer in tabs else W_OTHER_TAB) * v
        elif sid == STAT_CLASS_SKILLS and layer == cid:
            total += 40.0 * v
        elif sid == STAT_ALLSKILLS:
            total += 40.0 * v
    return total                 # plain +all skills: potential_score has it


def describe(item) -> str:
    """'+20 life, 7% MF' -- the charm's stats, short."""
    parts = []
    st = item.stats
    res = [st.get(r, 0) for r in RES]
    all_res = res[0] and len(set(res)) == 1
    if all_res:
        parts.append(f"+{res[0]} all res")
    for sid, v in sorted(st.items()):
        if not v or (all_res and sid in RES):
            continue
        name = STAT_NAMES.get(sid)
        if name is None:
            if sid in SUNDER.values():
                el = next(k for k, s in SUNDER.items() if s == sid)
                parts.append(f"sunders {el} immunity")
            elif sid in PIERCE.values():
                el = next(k for k, s in PIERCE.items() if s == sid)
                parts.append(f"-{v}% enemy {el} res")
            continue
        parts.append(f"{v:+d}{'' if name.startswith('%') else ' '}{name}")
    for (sid, layer), v in getattr(item, "layered", {}).items():
        if sid == STAT_TAB:
            parts.append(f"+{v} {TAB_NAMES.get(layer, f'tab {layer}')} "
                         f"Skills")
        elif sid == STAT_CLASS_SKILLS:
            parts.append(f"+{v} class skills")
        elif sid == STAT_ALLSKILLS:
            parts.append(f"+{v} all skills")
    return ", ".join(parts) or "no stats read"


@dataclass
class _Row:
    item: object
    n: int
    req: int
    later: bool
    v: float
    per: float
    unique: bool
    in_stash: bool
    text: str


def _row(it, prof, level: int, in_stash: bool) -> _Row:
    n = cells(it)
    req = level_req(it)
    v = value(it, prof)
    return _Row(it, n, req, req > level, v, v / n, it.quality == Q_UNIQUE,
                in_stash, describe(it))


def plan_charms(charms: Iterable, prof, level: int, free_after: int,
                rules: Optional[CharmRules] = None,
                stashed: Iterable = ()) -> List[CharmVerdict]:
    """A verdict for every charm in the bag, and "withdraw" for a charm in
    the personal stash that should be in the bag instead.

    free_after: bag cells free once this town trip's sells, drops and
    stashing are done, counting the bag charms' own cells as taken.
    stashed: charms in the character's personal stash. They are never sold
    from there; one comes out when it is strong (now usable: a "later"
    charm whose level has come) and earns a place in the charm cells.
    """
    rules = rules or CharmRules()
    rows = ([_row(it, prof, level, False) for it in charms]
            + [_row(it, prof, level, True) for it in stashed])
    out: List[CharmVerdict] = []
    cands: List[_Row] = []           # compete for the charm cells
    weak: List[_Row] = []            # bag charms kept only while room lasts
    for r in rows:
        it, n, req, per, v = r.item, r.n, r.req, r.per, r.v
        if r.later:
            if r.in_stash:
                continue             # stays until its level comes
            if r.unique or per >= rules.min_per_cell:
                out.append(CharmVerdict(
                    it, "stash", "later", 0.0, per, n, req,
                    f"charm ({r.text}): needs level {req}, gives nothing yet "
                    f"-- worth {per:.1f} per cell later: stash"))
            else:
                out.append(CharmVerdict(
                    it, "throw", "later", 0.0, per, n, req,
                    f"charm ({r.text}): needs level {req} and is only worth "
                    f"{per:.1f} per cell then"))
            continue
        if r.unique:
            if v > 0:
                cands.append(r)
            elif not r.in_stash:
                out.append(CharmVerdict(
                    it, "stash", "unique", v, per, n, req,
                    f"unique charm ({r.text}): no use to this build -- "
                    f"stash"))
            continue
        if per < rules.worthless_per_cell:
            if not r.in_stash:
                out.append(CharmVerdict(
                    it, "throw", "worthless", v, per, n, req,
                    f"charm ({r.text}): worth {per:.1f} per cell to this "
                    f"build -- not worth a cell"))
            continue
        if per >= rules.min_per_cell:
            cands.append(r)
        elif not r.in_stash:
            weak.append(r)

    # The charm cells: usable uniques first, then the best per cell (a bag
    # charm before an equal one in the stash: no pointless swap). A stash
    # charm only comes out if the bag keeps min_free cells for loot --
    # counting the weak charms, which can be sold to make that room;
    # otherwise the lowest-ranked one stays and the choice is made again.
    cands.sort(key=lambda r: (not r.unique, -r.per, -r.v, r.in_stash))
    weak_cells = sum(r.n for r in weak)
    excluded: Set[int] = set()
    while True:
        chosen: List[_Row] = []
        used = 0
        for r in cands:
            if id(r) in excluded:
                continue
            if used + r.n <= rules.cells:
                chosen.append(r)
                used += r.n
        picked = {id(r) for r in chosen}
        incoming = [r for r in chosen if r.in_stash]
        leaving = sum(r.n for r in cands
                      if not r.in_stash and id(r) not in picked)
        free = free_after + leaving - sum(r.n for r in incoming)
        if not incoming or (free >= 0
                            and free + weak_cells >= rules.min_free):
            break
        excluded.add(id(incoming[-1]))

    for r in cands:
        it, n, req, per, v = r.item, r.n, r.req, r.per, r.v
        kind = "unique" if r.unique else "strong"
        if id(r) in picked:
            if r.in_stash:
                out.append(CharmVerdict(
                    it, "withdraw", kind, v, per, n, req,
                    f"charm ({r.text}) in the stash: {per:.1f} per cell, "
                    f"better than what the bag holds -- take it out"))
            elif r.unique:
                out.append(CharmVerdict(
                    it, "bag", kind, v, per, n, req,
                    f"unique charm ({r.text}): {v:.0f} for this character"))
            else:
                out.append(CharmVerdict(
                    it, "bag", kind, v, per, n, req,
                    f"charm ({r.text}): {per:.1f} per cell, kept "
                    f"({used}/{rules.cells} charm cells in use)"))
        elif not r.in_stash:
            out.append(CharmVerdict(
                it, "stash", kind, v, per, n, req,
                f"charm ({r.text}): {per:.1f} per cell, but the "
                f"{rules.cells} charm cells hold better ones -- stash"))
        # a stash charm not picked stays where it is

    # Weak charms: what is left of the charm cells, best first; then they
    # stay while the bag keeps min_free cells for loot, and when the room
    # is needed the worst per cell goes first.
    fit: List[_Row] = []
    avail = rules.cells - used
    for r in sorted(weak, key=lambda w: (-w.per, -w.v)):
        if r.n <= avail:
            fit.append(r)
            avail -= r.n
            continue
        out.append(CharmVerdict(
            r.item, "throw", "weak", r.v, r.per, r.n, r.req,
            f"charm ({r.text}): only {r.per:.1f} per cell and the "
            f"{rules.cells} charm cells hold better ones"))
    for r in sorted(fit, key=lambda w: (w.per, w.v)):
        it, n, req, per, v = r.item, r.n, r.req, r.per, r.v
        if free < rules.min_free:
            free += n
            out.append(CharmVerdict(
                it, "throw", "weak", v, per, n, req,
                f"charm ({r.text}): only {per:.1f} per cell and the room is "
                f"needed ({free} cells free with it gone, {rules.min_free} "
                f"wanted for loot)"))
        else:
            out.append(CharmVerdict(
                it, "bag", "weak", v, per, n, req,
                f"charm ({r.text}): only {per:.1f} per cell, kept while the "
                f"bag has room ({free} cells free)"))
    return out
