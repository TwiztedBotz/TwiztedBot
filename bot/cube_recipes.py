"""
What to put in the Horadric Cube (Phase 4 of docs/CAMPAIGN_PLAN.md). Pure
logic: it looks at the items the character owns and returns the recipes to
transmute, in order. bot/memory/d2r_cube.py carries them out.

  quest   Staff of Kings (msf) + Viper Amulet (vip)          -> Horadric Staff
          Khalim's Eye + Brain + Heart (qey qbr qhr) + Flail (qf1)
                                                             -> Khalim's Will
  gems    3 of a gem -> 1 of the next grade (chipped, flawed, normal,
          flawless -> perfect), skulls included
  runes   3 of a rune -> the next rune, El (r01) .. Ort (r09) only: from
          Thul up the game wants a gem too. Off unless a top rune is set.
  rejuv   3 Rejuvenation (rvs) -> 1 Full Rejuvenation (rvl), the game's
          cubemain row, while the bag holds more rejuvenation than it keeps
          (belt_plan.BAG_RESERVE / rejuv_cubes, 2026-12-19)

Only the bag and the cube are used. Gems and runes in the stash's stacking
tabs can now be counted (bot/memory/d2r_items.py stash_tab_counts(), verified
2026-12-18), but taking one out is not automated yet, and items in the stash
would need the stash open as well -- so gems are cubed in town before the
stash trip puts them away.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Sequence

GEM_LINES: Dict[str, Sequence[str]] = {
    # chipped, flawed, normal, flawless, perfect
    "amethyst": ("gcv", "gfv", "gsv", "gzv", "gpv"),
    "topaz":    ("gcy", "gfy", "gsy", "gly", "gpy"),
    "sapphire": ("gcb", "gfb", "gsb", "glb", "gpb"),
    "emerald":  ("gcg", "gfg", "gsg", "glg", "gpg"),
    "ruby":     ("gcr", "gfr", "gsr", "glr", "gpr"),
    "diamond":  ("gcw", "gfw", "gsw", "glw", "gpw"),
    "skull":    ("skc", "skf", "sku", "skl", "skz"),
}
GRADES = ("chipped", "flawed", "normal", "flawless", "perfect")
NEXT_GEM: Dict[str, str] = {line[i]: line[i + 1] for line in GEM_LINES.values()
                            for i in range(len(line) - 1)}
GEM_GRADE: Dict[str, int] = {c: i for line in GEM_LINES.values()
                             for i, c in enumerate(line)}
RUNE_NO_GEM_MAX = 9           # 3 x r09 (Ort) -> r10 (Thul) needs no gem

STAFF_PARTS = ("msf", "vip")
STAFF = "hst"
WILL_PARTS = ("qey", "qbr", "qhr", "qf1")
WILL = "qf2"

USABLE = ("bag", "page3")     # page 3 = inside the cube


@dataclass
class Recipe:
    name: str
    inputs: List[object]              # OwnedItem
    output: str                       # item code the cube should make
    why: str = ""
    quest: bool = False

    def describe(self) -> str:
        return (f"{self.name}: " + " + ".join(i.info.code for i in self.inputs)
                + f" -> {self.output}")


@dataclass
class CubeSettings:
    """CubeConfig in bot/config.py (Cube tab); defaults when absent."""
    quest_recipes: bool = True
    upgrade_gems: bool = True
    gem_top_grade: str = "perfect"    # highest grade the bot makes
    gem_keep: int = 0                 # leave this many of each gem alone
    gem_kinds: List[str] = field(default_factory=lambda: list(GEM_LINES))
    rune_top: int = 0                 # highest rune made (0 = never)
    rejuvs: bool = True               # 3 rejuvenation -> 1 full

    @classmethod
    def of(cls, cfg) -> "CubeSettings":
        c = getattr(cfg, "cube", None)
        if c is None:
            return cls()
        return cls(quest_recipes=bool(getattr(c, "quest_recipes", True)),
                   upgrade_gems=bool(getattr(c, "upgrade_gems", True)),
                   gem_top_grade=str(getattr(c, "gem_top_grade", "perfect")),
                   gem_keep=int(getattr(c, "gem_keep", 0) or 0),
                   gem_kinds=list(getattr(c, "gem_kinds", None)
                                  or list(GEM_LINES)),
                   rune_top=int(getattr(c, "rune_top", 0) or 0),
                   rejuvs=bool(getattr(c, "rejuvs", True)))


def _usable(items: Iterable) -> List:
    return [i for i in items if getattr(i, "location", None) in USABLE]


def _by_code(items: Iterable) -> Dict[str, List]:
    out: Dict[str, List] = {}
    for it in items:
        out.setdefault(it.info.code, []).append(it)
    for v in out.values():
        # items already in the cube first: fewer moves
        v.sort(key=lambda i: (i.location != "page3", i.id))
    return out


def quest_recipes(items: Iterable) -> List[Recipe]:
    items = list(items)
    owned = {i.info.code for i in items}
    have = _by_code(_usable(items))
    out = []
    if STAFF not in owned and all(c in have for c in STAFF_PARTS):
        out.append(Recipe("Horadric Staff", [have[c][0] for c in STAFF_PARTS],
                          STAFF, "opens Tal Rasha's tomb", quest=True))
    if WILL not in owned and all(c in have for c in WILL_PARTS):
        out.append(Recipe("Khalim's Will", [have[c][0] for c in WILL_PARTS],
                          WILL, "breaks the Compelling Orb", quest=True))
    return out


def gem_recipes(items: Iterable, s: CubeSettings) -> List[Recipe]:
    if not s.upgrade_gems:
        return []
    try:
        top = GRADES.index(s.gem_top_grade)
    except ValueError:
        top = len(GRADES) - 1
    have = _by_code(_usable(items))
    out = []
    for kind in s.gem_kinds:
        line = GEM_LINES.get(kind)
        if not line:
            continue
        for grade in range(min(top, len(line) - 1)):
            code = line[grade]
            spare = have.get(code, [])[:max(0, len(have.get(code, []))
                                            - max(0, s.gem_keep))]
            if len(spare) >= 3:
                out.append(Recipe(f"{GRADES[grade + 1]} {kind}", spare[:3],
                                  line[grade + 1],
                                  f"3 {GRADES[grade]} -> 1 "
                                  f"{GRADES[grade + 1]}"))
                break                     # one per kind; re-planned after
    return out


def rune_recipes(items: Iterable, s: CubeSettings) -> List[Recipe]:
    top = min(int(s.rune_top or 0), RUNE_NO_GEM_MAX + 1)
    if top < 2:
        return []
    have = _by_code(_usable(items))
    out = []
    for n in range(1, top):
        code = f"r{n:02d}"
        if len(have.get(code, [])) >= 3:
            out.append(Recipe(f"rune r{n + 1:02d}", have[code][:3],
                              f"r{n + 1:02d}", f"3 {code} -> 1 r{n + 1:02d}"))
    return out


def rejuv_recipes(items: Iterable, s: CubeSettings) -> List[Recipe]:
    """3 rejuvenation -> 1 full rejuvenation while the bag (and cube) hold
    more rejuvenation than the bag keeps -- the count gear.potion_surplus
    left for it."""
    if not s.rejuvs:
        return []
    from .belt_plan import FULL_REJUV, SMALL_REJUV, rejuv_cubes
    have = _by_code(_usable(items))
    small = have.get(SMALL_REJUV, [])
    full = have.get(FULL_REJUV, [])
    if rejuv_cubes(len(small), len(full)) < 1:
        return []
    return [Recipe("Full Rejuvenation", small[:3], FULL_REJUV,
                   f"{len(small) + len(full)} rejuvenation potions in the "
                   "bag: 3 rejuvenation -> 1 full, two cells back")]


def plan(items: Iterable, s: Optional[CubeSettings] = None) -> List[Recipe]:
    """Recipes to transmute now, quest ones first. Re-plan after each one:
    a transmute changes what is owned (three flawed make a normal ...)."""
    s = s or CubeSettings()
    items = list(items)
    out: List[Recipe] = []
    if s.quest_recipes:
        out += quest_recipes(items)
    out += rejuv_recipes(items, s)       # frees bag cells first
    out += gem_recipes(items, s)
    out += rune_recipes(items, s)
    return out
