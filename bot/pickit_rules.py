"""
Level-range, class-specific, and multi-character farming pickit rules.

All ground items in D2R single-player memory carry their ItemInfo (code, item
type, grid size, requirements), quality, flags (socketed, ethereal,
identified), stats (including socket count stat 194), and layered skill stats
while still on the ground. This module evaluates ground items before the bot
walks over to click them, preventing overburdened bags and wasted trips.

Level tiers:
  - early   (1-24): Normal progression (Stealth/Lore/Leaf/Steel bases, early
                    upgrades, runes, gems, optional vendor magic when low gold)
  - mid    (25-59): Late Normal / Nightmare (Spirit/Insight/Rhyme/Treachery
                    bases, real upgrades, charms, jewels, runes, higher gems)
  - endgame (60-99): Hell / Endgame (elite/eth bases, high runes & crafting
                    runes, flawless/perfect gems, uniques/sets, strong rares,
                    charms, jewels; zero vendor trash)

Modes:
  - leveling: Tailored to the active character's class, archetype, skills, and
              `prof.keep.my_classes`.
  - farming:  Multi-character farming across ALL 8 classes (Amazon, Sorceress,
              Necromancer, Paladin, Barbarian, Druid, Assassin, Warlock).

Editable JSON rule files live under `pickit/classes/<class>.json` and
`pickit/farming.json` (created automatically if missing).
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from typing import Callable, Dict, Iterable, List, Optional, Set, Tuple

from .gear import (
    CLASS_IDS,
    QUEST_ITEM_CODES,
    SCROLL_TOME,
    S,
    BuildProfile,
    can_use,
    choose_loadout,
    comfortable_gold,
    other_class_skill_bonus,
    pickup_clutter,
    potential_score,
)
from .memory.d2r_items import (
    BOW_TYPES,
    CHARM_TYPES,
    GEM_TYPES,
    MODE_GROUND,
    Q_CRAFTED,
    Q_LOW,
    Q_MAGIC,
    Q_NORMAL,
    Q_RARE,
    Q_SET,
    Q_SUPERIOR,
    Q_UNIQUE,
    T_JEWEL,
    T_KEY,
    T_RUNE,
    Inventory,
    ItemInfo,
    OwnedItem,
    item_info,
)

ALL_CLASSES: Tuple[str, ...] = tuple(CLASS_IDS.keys())
LEVEL_TIERS: Tuple[Tuple[str, int, int], ...] = (
    ("early", 1, 24),
    ("mid", 25, 59),
    ("endgame", 60, 99),
)

QUEST_ITEM_TYPE = 39
THROW_POTION_TYPE = 38
AMMO_TYPES = {5, 6}
WARLOCK_GRIMOIRE_RANGE = range(508, 523)   # wa1..waf in item_table
ROTW_SPECIAL_RANGE = range(674, 691)       # xa*/ua*/um*/cjw in item_table

JEWELLERY_CODES = {"rin", "amu"}
CIRCLET_CODES = {"ci0", "ci1", "ci2", "ci3"}
RARE_ARMOR_TYPES = {3, 15, 16, 19, 37, 76}  # armor, boots, gloves, belt, helm, circlet
ALL_CLASS_ONLY_TYPES = {68, 69, 70, 71, 72, 73, 86, 87, 88, 89}

# Premier multi-class endgame/mid runeword item codes
ELITE_LIGHT_ARMOR_CODES = {"xtp", "uui", "uea", "ula", "utu", "urs", "utp"}
SPIRIT_SWORD_CODES = {"crs", "bsd", "lsd"}
CTA_HOTO_FLAIL_CODES = {"fla", "9fl", "7fl"}
GRIEF_MELEE_CODES = {"7cr", "7wa", "72h", "7fb", "7gd", "7bt"}
MONARCH_CODES = {"uit"}
ELITE_SHIELD_CODES = {"uit", "ush", "uts"}
PALADIN_ELITE_SHIELDS = {"pab", "pac", "pad", "pae", "paf"}
ELITE_POLEARM_CODES = {"7vo", "7s8", "7pa", "7h7", "7wc"}
EXCEPTIONAL_POLEARM_CODES = {"9vo", "9s8", "9pa", "9h9", "9wc"}
ELITE_CLAW_CODES = {"7ar", "7wb", "7xf", "7cs", "7lw", "7tw", "7qr", "9tw"}
CRAFT_UTILITY_RUNES = {7, 8, 9, 10, 11, 12, 13, 15}  # Tal,Ral,Ort,Thul,Amn,Sol,Shael,Hel
UBER_MATERIAL_CODES = {
    "pk1", "pk2", "pk3", "dhn", "bey", "mbr", "fed", "toa", "tes", "ceh", "bet"
}

SKIP_POTION_CODES_LATE = {"hp1", "hp2", "hp3", "mp1", "mp2", "mp3"}


def level_tier(level: int) -> str:
    lvl = max(1, int(level or 1))
    for name, lo, hi in LEVEL_TIERS:
        if lo <= lvl <= hi:
            return name
    return "endgame"


def rune_number(code: str) -> Optional[int]:
    if len(code) == 3 and code[0] == "r" and code[1:].isdigit():
        n = int(code[1:])
        return n if 1 <= n <= 33 else None
    return None


def gem_grade(code: str) -> Optional[str]:
    """Return 'chipped', 'flawed', 'standard', 'flawless', 'perfect', or None."""
    if code.startswith("sk") and len(code) == 3:
        m = {"c": "chipped", "f": "flawed", "u": "standard",
             "l": "flawless", "z": "perfect"}
        return m.get(code[2])
    if len(code) == 3 and code[0] == "g":
        m = {"c": "chipped", "f": "flawed", "s": "standard",
             "l": "flawless", "z": "flawless", "p": "perfect"}
        return m.get(code[1])
    return None


def _socket_rule(label: str, sockets: Sequence[int], *,
                 types: Sequence[int] = (),
                 codes: Sequence[str] = (),
                 slots: Sequence[str] = (),
                 eth_only: bool = False,
                 class_skill_min: int = 0) -> dict:
    return {
        "label": label,
        "sockets": list(sockets),
        "types": list(types),
        "codes": list(codes),
        "slots": list(slots),
        "eth_only": eth_only,
        "class_skill_min": class_skill_min,
    }


def _common_early_bases() -> List[dict]:
    return [
        _socket_rule("2os armor (Stealth)", [2], types=[3]),
        _socket_rule("2os helm (Lore)", [2], types=[37, 76]),
        _socket_rule("2-3os shield (Rhyme/Ancient's Pledge)", [2, 3], types=[2]),
        _socket_rule("4os Crystal/Broad/Long Sword (Spirit)", [4],
                     codes=sorted(SPIRIT_SWORD_CODES)),
        _socket_rule("4os polearm (Insight)", [4], types=[34]),
    ]


def _common_mid_bases() -> List[dict]:
    return [
        _socket_rule("2-3os armor (Smoke/Treachery/Hustle)", [2, 3], types=[3]),
        _socket_rule("4os armor (Fortitude/Chains prep)", [4],
                     codes=sorted(ELITE_LIGHT_ARMOR_CODES)),
        _socket_rule("2os helm (Lore)", [2], types=[37, 76]),
        _socket_rule("2-3os shield (Rhyme/Splendor/Sanctuary)", [2, 3], types=[2]),
        _socket_rule("4os Monarch (Spirit)", [4], codes=sorted(MONARCH_CODES)),
        _socket_rule("4os Spirit sword", [4], codes=sorted(SPIRIT_SWORD_CODES)),
        _socket_rule("4os polearm (Insight)", [4], types=[34]),
        _socket_rule("4-5os Flail (HOTO/CTA)", [4, 5],
                     codes=sorted(CTA_HOTO_FLAIL_CODES)),
    ]


def _common_endgame_bases() -> List[dict]:
    return [
        _socket_rule("3-4os elite light armor", [3, 4],
                     codes=sorted(ELITE_LIGHT_ARMOR_CODES)),
        _socket_rule("3-4os eth armor (merc Fortitude/Treachery)", [3, 4],
                     types=[3], eth_only=True),
        _socket_rule("4os Monarch (Spirit)", [4], codes=sorted(MONARCH_CODES)),
        _socket_rule("4os Spirit sword", [4], codes=sorted(SPIRIT_SWORD_CODES)),
        _socket_rule("4os elite/eth polearm (Insight/Infinity)", [4],
                     codes=sorted(ELITE_POLEARM_CODES)),
        _socket_rule("4os eth polearm (any elite)", [4], types=[34], eth_only=True),
        _socket_rule("4-5os Flail (HOTO/CTA)", [4, 5],
                     codes=sorted(CTA_HOTO_FLAIL_CODES)),
        _socket_rule("5-6os Phase Blade / Berserker Axe", [5, 6],
                     codes=sorted(GRIEF_MELEE_CODES)),
    ]


def _build_class_rules() -> Dict[str, dict]:
    class_specific: Dict[str, dict] = {
        "amazon": {
            "archetype": "hybrid",
            "class_types": [86, 87, 88],
            "weapon_types": [27, 33, 34, 35, 44, 86, 87, 88],
            "early_bases": [
                _socket_rule("2-3os bow (Zephyr/Edge)", [2, 3], types=[27, 86]),
                _socket_rule("2-3os spear (Malice/Strength)", [2, 3], types=[33, 87]),
            ],
            "mid_bases": [
                _socket_rule("3-4os Amazon bow (+skills)", [3, 4], types=[86]),
                _socket_rule("3-4os bow (Harmony/Faith)", [3, 4], types=[27, 86]),
                _socket_rule("4os Amazon spear (Infinity prep)", [4], types=[87]),
            ],
            "endgame_bases": [
                _socket_rule("4os +skill Amazon bow (Faith/Ice)", [4],
                             types=[86], class_skill_min=2),
                _socket_rule("4os +skill Amazon spear", [4],
                             types=[87], class_skill_min=2),
            ],
            "chase_magic_types": [86, 87, 88, 44],
        },
        "sorceress": {
            "archetype": "caster",
            "class_types": [69],
            "weapon_types": [24, 25, 26, 30, 32, 69],
            "early_bases": [
                _socket_rule("2os staff (Leaf)", [2], types=[26]),
            ],
            "mid_bases": [
                _socket_rule("2os staff (Leaf)", [2], types=[26]),
                _socket_rule("4os staff (Memory / +skills)", [4], types=[26],
                             class_skill_min=1),
            ],
            "endgame_bases": [
                _socket_rule("4os +skill staff (Memory)", [4], types=[26],
                             class_skill_min=3),
            ],
            "chase_magic_types": [69],
        },
        "necromancer": {
            "archetype": "caster",
            "class_types": [70],
            "weapon_types": [25, 26, 30, 32, 70],
            "early_bases": [
                _socket_rule("2os wand (White prep)", [2], types=[25]),
                _socket_rule("2os shrunken head (Rhyme/Splendor)", [2], types=[70]),
            ],
            "mid_bases": [
                _socket_rule("2os wand (White)", [2], types=[25]),
                _socket_rule("2os shrunken head (Rhyme/Splendor)", [2], types=[70]),
            ],
            "endgame_bases": [
                _socket_rule("2os +skill wand (White)", [2], types=[25],
                             class_skill_min=2),
                _socket_rule("2os +skill shrunken head (Splendor)", [2],
                             types=[70], class_skill_min=2),
            ],
            "chase_magic_types": [25, 70],
        },
        "paladin": {
            "archetype": "hybrid",
            "class_types": [71],
            "weapon_types": [24, 28, 29, 30, 31, 36, 71],
            "early_bases": [
                _socket_rule("2-3os sword/scepter/mace (Steel/Malice/Black)",
                             [2, 3], types=[24, 30, 36]),
                _socket_rule("2-4os Paladin shield", [2, 3, 4], types=[71]),
            ],
            "mid_bases": [
                _socket_rule("2-4os Paladin shield", [2, 3, 4], types=[71]),
                _socket_rule("3-5os scepter/mace/sword (Black/Spirit/HOTO)",
                             [3, 4, 5], types=[24, 30, 36]),
            ],
            "endgame_bases": [
                _socket_rule("3-4os Paladin shield (Exile/Spirit)", [3, 4],
                             types=[71]),
                _socket_rule("4-5os +skill elite scepter (CTA/FOH)", [4, 5],
                             types=[24], class_skill_min=2),
            ],
            "chase_magic_types": [24, 71],
        },
        "barbarian": {
            "archetype": "melee",
            "class_types": [72],
            "weapon_types": [28, 29, 30, 31, 33, 34, 36, 42, 43, 72],
            "early_bases": [
                _socket_rule("2-3os axe/sword/mace/polearm", [2, 3],
                             types=[28, 30, 31, 34, 36]),
                _socket_rule("2-3os Barbarian helm", [2, 3], types=[72]),
            ],
            "mid_bases": [
                _socket_rule("2-5os axe/sword/mace/polearm (Honor/Black/Oath)",
                             [2, 3, 4, 5], types=[28, 30, 31, 34, 36]),
                _socket_rule("2-3os Barbarian helm", [2, 3], types=[72]),
            ],
            "endgame_bases": [
                _socket_rule("3os +skill Barbarian helm (Delirium)", [3],
                             types=[72], class_skill_min=2),
                _socket_rule("4-6os elite sword/axe/polearm (Oath/Grief/BotD)",
                             [4, 5, 6], codes=sorted(GRIEF_MELEE_CODES)),
            ],
            "chase_magic_types": [72],
        },
        "druid": {
            "archetype": "hybrid",
            "class_types": [73],
            "weapon_types": [26, 28, 29, 30, 31, 34, 36, 73],
            "early_bases": [
                _socket_rule("2os Druid pelt (Lore)", [2], types=[73]),
                _socket_rule("2-3os maul/polearm/staff", [2, 3],
                             types=[26, 31, 34]),
            ],
            "mid_bases": [
                _socket_rule("2-3os Druid pelt", [2, 3], types=[73]),
                _socket_rule("3-4os maul/polearm/flail", [3, 4],
                             types=[31, 34, 36]),
            ],
            "endgame_bases": [
                _socket_rule("2-3os +skill Druid pelt (Lore/Delirium)", [2, 3],
                             types=[73], class_skill_min=2),
                _socket_rule("4-6os Ribcracker/Thresher/Archon Staff base",
                             [4, 5, 6], types=[34]),
            ],
            "chase_magic_types": [73],
        },
        "assassin": {
            "archetype": "hybrid",
            "class_types": [68, 89],
            "weapon_types": [30, 32, 68, 89],
            "early_bases": [
                _socket_rule("2-3os claw (Pattern/Strength)", [2, 3],
                             types=[68, 89]),
            ],
            "mid_bases": [
                _socket_rule("2-3os claw (Pattern/Chaos/Mosaic)", [2, 3],
                             types=[68, 89]),
            ],
            "endgame_bases": [
                _socket_rule("3os elite claw (Chaos/Fury/Mosaic)", [3],
                             codes=sorted(ELITE_CLAW_CODES)),
            ],
            "chase_magic_types": [68, 89],
        },
        "warlock": {
            "archetype": "hybrid",
            "class_types": [],
            "class_code_prefixes": ["wa"],
            "weapon_types": [25, 26, 28, 30, 32, 36],
            "early_bases": [
                _socket_rule("2os staff (Leaf)", [2], types=[26]),
                _socket_rule("2-3os sword/mace/flail (Steel/Spirit)", [2, 3],
                             types=[30, 36]),
            ],
            "mid_bases": [
                _socket_rule("2os Warlock grimoire (Splendor/Rhyme)", [2],
                             slots=["left_hand"]),
                _socket_rule("2-4os Warlock sword/staff", [2, 4], types=[26, 30]),
            ],
            "endgame_bases": [
                _socket_rule("2-3os Warlock grimoire", [2, 3],
                             slots=["left_hand"]),
                _socket_rule("4-5os Warlock sword/flail (Spirit/HOTO/CTA)",
                             [4, 5], codes=sorted(SPIRIT_SWORD_CODES | CTA_HOTO_FLAIL_CODES)),
            ],
            "chase_magic_types": [],
        },
    }

    rules: Dict[str, dict] = {}
    for cls_name, spec in class_specific.items():
        rules[cls_name] = {
            "class": cls_name,
            "archetype": spec["archetype"],
            "class_types": spec["class_types"],
            "class_code_prefixes": spec.get("class_code_prefixes", []),
            "weapon_types": spec["weapon_types"],
            "chase_magic_types": spec.get("chase_magic_types", []),
            "tiers": {
                "early": {
                    "level_range": [1, 24],
                    "min_rune": 1,
                    "utility_runes": list(range(1, 16)),
                    "gem_grades": ["chipped", "flawed", "standard", "flawless", "perfect"],
                    "keep_large_charm": True,
                    "keep_magic_jewellery": True,
                    "keep_rare_jewellery": True,
                    "vendor_magic_below_comfortable_gold": True,
                    "vendor_normal_below_comfortable_gold": False,
                    "rare_min_score": 25.0,
                    "socket_bases": _common_early_bases() + spec["early_bases"],
                },
                "mid": {
                    "level_range": [25, 59],
                    "min_rune": 7,
                    "utility_runes": sorted(CRAFT_UTILITY_RUNES | {3}),
                    "gem_grades": ["standard", "flawless", "perfect"],
                    "keep_large_charm": True,
                    "keep_magic_jewellery": True,
                    "keep_rare_jewellery": True,
                    "vendor_magic_below_comfortable_gold": True,
                    "vendor_normal_below_comfortable_gold": False,
                    "rare_min_score": 45.0,
                    "socket_bases": _common_mid_bases() + spec["mid_bases"],
                },
                "endgame": {
                    "level_range": [60, 99],
                    "min_rune": 18,
                    "utility_runes": sorted(CRAFT_UTILITY_RUNES),
                    "gem_grades": ["flawless", "perfect"],
                    "keep_large_charm": False,
                    "keep_magic_jewellery": True,
                    "keep_rare_jewellery": True,
                    "vendor_magic_below_comfortable_gold": False,
                    "vendor_normal_below_comfortable_gold": False,
                    "rare_min_score": 60.0,
                    "socket_bases": _common_endgame_bases() + spec["endgame_bases"],
                },
            },
        }
    return rules


def _build_farming_rules() -> dict:
    """Multi-character farming pickit rules covering drops for all 8 classes."""
    all_class_bases_early = []
    all_class_bases_mid = []
    all_class_bases_endgame = []
    for spec in _CLASS_DEFAULTS.values():
        all_class_bases_early.extend(spec["tiers"]["early"]["socket_bases"])
        all_class_bases_mid.extend(spec["tiers"]["mid"]["socket_bases"])
        all_class_bases_endgame.extend(spec["tiers"]["endgame"]["socket_bases"])

    def _dedup(bases: List[dict]) -> List[dict]:
        seen = set()
        out = []
        for b in bases:
            k = (
                b.get("label"),
                tuple(b.get("sockets", ())),
                tuple(b.get("types", ())),
                tuple(b.get("codes", ())),
                bool(b.get("eth_only")),
            )
            if k not in seen:
                seen.add(k)
                out.append(b)
        return out

    return {
        "mode": "farming",
        "all_classes": True,
        "target_classes": list(ALL_CLASSES),
        "description": (
            "Multi-character farming rules. Collects uniques, sets, high & "
            "crafting runes, flawless/perfect gems, jewels, charms, strong "
            "rares, chase magic items, and premier runeword bases across ALL 8 "
            "classes while leaving vendor trash on the ground."
        ),
        "keep_qualities": ["unique", "set", "crafted"],
        "chase_magic_codes": sorted(
            JEWELLERY_CODES | CIRCLET_CODES | MONARCH_CODES | {"jew", "cjw"}
        ),
        "chase_magic_types": sorted(
            ALL_CLASS_ONLY_TYPES | {24, 25, 44}  # class items + scepter/wand/jav
        ),
        "rare_armor_types": sorted(RARE_ARMOR_TYPES | ALL_CLASS_ONLY_TYPES),
        "premier_white_codes": sorted(
            ELITE_LIGHT_ARMOR_CODES | MONARCH_CODES | PALADIN_ELITE_SHIELDS
            | ELITE_POLEARM_CODES | GRIEF_MELEE_CODES
        ),
        "tiers": {
            "early": {
                "level_range": [1, 24],
                "min_rune": 1,
                "utility_runes": list(range(1, 34)),
                "gem_grades": ["chipped", "flawed", "standard", "flawless", "perfect"],
                "keep_large_charm": True,
                "rare_min_score": 25.0,
                "socket_bases": _dedup(all_class_bases_early),
            },
            "mid": {
                "level_range": [25, 59],
                "min_rune": 7,
                "utility_runes": sorted(CRAFT_UTILITY_RUNES | {3}),
                "gem_grades": ["standard", "flawless", "perfect"],
                "keep_large_charm": True,
                "rare_min_score": 45.0,
                "socket_bases": _dedup(all_class_bases_mid),
            },
            "endgame": {
                "level_range": [60, 99],
                "min_rune": 18,
                "utility_runes": sorted(CRAFT_UTILITY_RUNES),
                "gem_grades": ["flawless", "perfect"],
                "keep_large_charm": False,
                "rare_min_score": 60.0,
                "socket_bases": _dedup(all_class_bases_endgame),
            },
        },
    }


_CLASS_DEFAULTS: Dict[str, dict] = _build_class_rules()
FARMING_DEFAULTS: dict = _build_farming_rules()


def _write_json_if_missing(path: str, payload: dict) -> None:
    if os.path.exists(path):
        return
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2)


def ensure_pickit_files(base_dir: str = ".", overwrite: bool = False) -> str:
    """Create editable `pickit/classes/<class>.json`, `pickit/farming.json`,
    and `pickit/README.md` if absent. Returns the `pickit/` path."""
    root = os.path.join(base_dir, "pickit")
    classes_dir = os.path.join(root, "classes")
    os.makedirs(classes_dir, exist_ok=True)
    for cls_name, spec in _CLASS_DEFAULTS.items():
        path = os.path.join(classes_dir, f"{cls_name}.json")
        if overwrite and os.path.exists(path):
            os.remove(path)
        _write_json_if_missing(path, spec)
    farming = os.path.join(root, "farming.json")
    if overwrite and os.path.exists(farming):
        os.remove(farming)
    _write_json_if_missing(farming, FARMING_DEFAULTS)
    readme = os.path.join(root, "README.md")
    if not os.path.exists(readme):
        with open(readme, "w", encoding="utf-8") as fh:
            fh.write(
                "# Pickit Rules\n\n"
                "- `classes/<class>.json`: Class-specific leveling rules across "
                "`early` (1-24), `mid` (25-59), and `endgame` (60-99) for all 8 "
                "classes (`amazon`, `sorceress`, `necromancer`, `paladin`, "
                "`barbarian`, `druid`, `assassin`, `warlock`).\n"
                "- `farming.json`: Multi-character farming rules used during farming "
                "mode (collects gear and bases across all 8 classes without vendor trash).\n"
            )
    return root


class _PickitCache:
    def __init__(self) -> None:
        self._cache: Dict[str, Tuple[float, dict]] = {}

    def load_class(self, char_class: str, base_dir: str = ".") -> dict:
        key = (char_class or "sorceress").lower()
        default = _CLASS_DEFAULTS.get(key, _CLASS_DEFAULTS["sorceress"])
        path = os.path.join(base_dir, "pickit", "classes", f"{key}.json")
        return self._load(path, default)

    def load_farming(self, base_dir: str = ".") -> dict:
        path = os.path.join(base_dir, "pickit", "farming.json")
        return self._load(path, FARMING_DEFAULTS)

    def _load(self, path: str, default: dict) -> dict:
        try:
            mt = os.path.getmtime(path)
        except OSError:
            return default
        hit = self._cache.get(path)
        if hit is not None and hit[0] == mt:
            return hit[1]
        try:
            with open(path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, dict) and "tiers" in data:
                self._cache[path] = (mt, data)
                return data
        except Exception:
            pass
        return default


_CACHE = _PickitCache()


def _as_owned(g, info: Optional[ItemInfo] = None) -> OwnedItem:
    return OwnedItem(
        addr=getattr(g, "addr", 0),
        cls=int(getattr(g, "cls", 0)),
        id=int(getattr(g, "id", 0)),
        mode=MODE_GROUND,
        quality=int(getattr(g, "quality", 0)),
        flags=int(getattr(g, "flags", 0)),
        body=0,
        page=0,
        x=0,
        y=0,
        stats=dict(getattr(g, "stats", {}) or {}),
        layered=dict(getattr(g, "layered", {}) or {}),
    )


def _skill_bonus_total(layered: Dict[Tuple[int, int], int],
                       class_id: Optional[int] = None) -> int:
    """Total +skill bonus on an item (optionally filtered to `class_id`)."""
    total = 0
    for (sid, layer), val in layered.items():
        if val <= 0:
            continue
        if sid == S["ALL_SKILLS"]:
            total += val
        elif sid == S["CLASS_SKILLS"]:
            if class_id is None or layer == class_id:
                total += val
        elif sid == S["TAB"]:
            if class_id is None or (layer // 8) == class_id:
                total += val
        elif sid in (S["SINGLE_SKILL"], S["OSKILL"]):
            total += val
    return total


def _matches_socket_rule(rule: dict, item, info: ItemInfo, sockets: int) -> bool:
    if sockets not in rule.get("sockets", ()):
        return False
    if rule.get("eth_only") and not getattr(item, "ethereal", False):
        return False
    codes = set(rule.get("codes", ()))
    types = set(rule.get("types", ()))
    slots = set(rule.get("slots", ()))
    if codes and info.code not in codes:
        return False
    if types and info.type not in types:
        return False
    if slots and not (slots & set(info.slots)):
        return False
    if not (codes or types or slots):
        return False
    min_sk = int(rule.get("class_skill_min", 0) or 0)
    if min_sk > 0:
        layered = getattr(item, "layered", {}) or {}
        if _skill_bonus_total(layered) < min_sk:
            return False
    return True


def _socket_base_reason(rules_list: Sequence[dict], item, info: ItemInfo,
                        sockets: int) -> Optional[str]:
    for r in rules_list:
        if _matches_socket_rule(r, item, info, sockets):
            return r.get("label") or f"{sockets}-socket base"
    return None


def _socket_base_duplicate_cap(inv: Optional[Inventory], info: ItemInfo,
                               sockets: int, max_bag: int = 1,
                               max_total: int = 2) -> bool:
    """True when we already carry/stash enough bases of this (type, sockets)."""
    if inv is None or sockets <= 0:
        return False
    in_bag = sum(
        1 for it in inv.bag()
        if it.socketed and it.quality <= Q_SUPERIOR
        and it.sockets == sockets and it.info.type == info.type
    )
    if in_bag >= max_bag:
        return True
    in_stash = sum(
        1 for it in inv.stored_elsewhere()
        if it.socketed and it.quality <= Q_SUPERIOR
        and it.sockets == sockets and it.info.type == info.type
    )
    return (in_bag + in_stash) >= max_total


def _item_grid_size(info: ItemInfo) -> Tuple[int, int]:
    if info.known_size:
        return (info.w, info.h)
    if info.cls in WARLOCK_GRIMOIRE_RANGE:
        return (2, 2)
    return (1, 1)


def _is_direct_upgrade(owned: OwnedItem, inv: Optional[Inventory],
                       prof: BuildProfile,
                       chosen: Optional[Dict[str, OwnedItem]] = None
                       ) -> Optional[str]:
    """Return slot upgrade reason if `owned` beats what `prof` wears."""
    if inv is None:
        return None
    if not owned.info.slots or not can_use(owned, inv, prof):
        return None
    if chosen is None:
        chosen = choose_loadout(inv, prof)
    cand_score = potential_score(owned, prof)
    if cand_score <= 0 and owned.info.category == "weapon":
        return None
    slots = owned.info.slots
    # Two-handed vs one-hand + shield check
    if "right_hand" in slots:
        cur_main = chosen.get("right_hand")
        cur_off = chosen.get("left_hand") if owned.info.two_handed else None
        cur_score = (potential_score(cur_main, prof) if cur_main else 0.0) + (
            potential_score(cur_off, prof) if cur_off else 0.0
        )
        if cand_score > cur_score + 0.5:
            return f"upgrade for right_hand ({cand_score:.0f} > {cur_score:.0f})"
        return None
    best_slot = None
    best_diff = 0.0
    for s in slots:
        cur = chosen.get(s)
        cur_score = potential_score(cur, prof) if cur else -0.1
        diff = cand_score - cur_score
        if diff > 0.5 and diff > best_diff:
            best_diff = diff
            best_slot = s
    if best_slot:
        return f"upgrade for {best_slot}"
    return None


def _is_empty_slot_starter(owned: OwnedItem, inv: Optional[Inventory],
                           prof: BuildProfile) -> Optional[str]:
    """Very early progression: fill empty equippable slot if wearable now."""
    if inv is None or inv.level > 12:
        return None
    if not owned.info.slots or not can_use(owned, inv, prof):
        return None
    eq = inv.equipped()
    for s in owned.info.slots:
        if s == "left_hand" and eq.get("right_hand") and eq["right_hand"].info.two_handed:
            continue
        if s == "right_hand" and owned.info.two_handed and eq.get("left_hand"):
            continue
        if s not in eq:
            return f"fills empty {s} slot"
    return None


def _class_for_code_or_info(info: ItemInfo) -> Optional[str]:
    if info.class_only:
        return info.class_only
    if info.cls in WARLOCK_GRIMOIRE_RANGE:
        return "warlock"
    return None


def _resolve_mode(mode: str, level: int) -> str:
    m = (mode or "auto").lower()
    if m in ("farming", "farm"):
        return "farming"
    if m in ("leveling", "quest", "questing"):
        return "leveling"
    return "farming" if level >= 60 else "leveling"


def _evaluate_reason(item, inv: Optional[Inventory], prof: BuildProfile,
                     resolved_mode: str, tier: str, base_dir: str,
                     merc_check: Optional[Callable] = None,
                     chosen: Optional[Dict[str, OwnedItem]] = None,
                     external=None,
                     ) -> Tuple[Optional[str], bool]:
    """Return `(reason_or_none, needs_bag_space)`. `external` is a chosen
    D2_Agent pickit (bot/pickit_d2agent.py): it then decides gear, runes,
    gems, charms and jewels instead of the tier rules below."""
    info = item_info(getattr(item, "cls", -1))
    code = info.code
    t = info.type
    q = int(getattr(item, "quality", 0) or 0)
    stats = getattr(item, "stats", {}) or {}
    layered = getattr(item, "layered", {}) or {}
    lvl = inv.level if inv is not None else 1

    # 1. Quest items
    if t == QUEST_ITEM_TYPE or code in QUEST_ITEM_CODES:
        return ("quest item", True)

    # 2. Gold (no bag space consumed)
    if getattr(item, "kind", "") == "gold" or t == 4:
        if inv is not None and inv.gold >= 0.99 * inv.gold_cap:
            return (None, False)
        return ("gold", False)

    # 3. Throwing potions & ammo
    if t == THROW_POTION_TYPE:
        return (None, False)
    if t in AMMO_TYPES:
        if resolved_mode == "leveling" and inv is not None and prof.char_class == "amazon":
            hand = inv.in_slot("right_hand")
            if hand is not None and hand.info.type in BOW_TYPES:
                extra = sum(1 for i in inv.bag() if i.info.type in AMMO_TYPES)
                if extra == 0:
                    return ("ammunition for bow", True)
        return (None, False)

    # 4. Never-used potions / scrolls / keys clutter guard
    clutter = pickup_clutter(code, inv)
    if clutter:
        return (None, False)
    if info.potion:
        if tier == "endgame" and code in SKIP_POTION_CODES_LATE:
            return (None, False)
        # Belt-landing check is handled alongside MemLoot belt_layout, but if
        # there is no tome/belt logic, reserve a 1x1 slot for potions.
        return ("potion", False)
    if code in SCROLL_TOME:
        if inv is not None:
            tome = inv.tome(SCROLL_TOME[code])
            if tome is not None and tome.quantity < 20:
                return ("scroll for tome", False)
        return ("scroll", True)
    if t == T_KEY:
        if inv is not None and any(i.info.code == "key" and i.quantity < 12
                                   for i in inv.bag()):
            return ("keys (top up stack)", False)
        return ("keys", True)

    # 5a. The user's D2_Agent pickit, when one is chosen. The character's
    # and the mercenary's own upgrades still count: a levelling character
    # must not walk past a better weapon because a strict file skips it.
    if external is not None:
        why = external.match(item)
        if why:
            return (why, True)
        if callable(merc_check):
            try:
                merc_why = merc_check(item)
                if merc_why:
                    return (merc_why, True)
            except Exception:
                pass
        if q != Q_LOW and info.slots and inv is not None:
            up = _is_direct_upgrade(_as_owned(item, info), inv, prof,
                                    chosen=chosen)
            if up:
                return (up, True)
        return (None, False)

    # 5. Load tier rules (farming vs character class leveling)
    if resolved_mode == "farming":
        rule_doc = _CACHE.load_farming(base_dir)
    else:
        rule_doc = _CACHE.load_class(prof.char_class, base_dir)
    tier_cfg = rule_doc.get("tiers", {}).get(tier, {})

    # 6. Runes, gems, jewels, charms, endgame RotW mats
    if t == T_RUNE or rune_number(code):
        rnum = rune_number(code) or 1
        min_r = int(tier_cfg.get("min_rune", 1))
        util = set(tier_cfg.get("utility_runes", ()))
        if rnum >= min_r or rnum in util:
            return (f"rune #{rnum}", True)
        return (None, False)

    if t in GEM_TYPES or code.startswith("sk"):
        grade = gem_grade(code)
        allowed = set(tier_cfg.get("gem_grades", ("flawless", "perfect")))
        if grade is None or grade in allowed:
            return (f"{grade or 'gem'} gem", True)
        return (None, False)

    if t == T_JEWEL or code in ("jew", "cjw"):
        if q >= Q_MAGIC or code == "cjw":
            return ("jewel", True)
        return (None, False)

    if t in CHARM_TYPES or code in ("cm1", "cm2", "cm3"):
        if code == "cm2" and q < Q_UNIQUE and not tier_cfg.get("keep_large_charm", True):
            return (None, False)
        return ("charm", True)

    if code in UBER_MATERIAL_CODES or info.cls in ROTW_SPECIAL_RANGE:
        return ("endgame material", True)

    # 7. Uniques, Sets, Crafted (always kept across all classes & modes)
    if q in (Q_UNIQUE, Q_SET, Q_CRAFTED):
        name = {Q_UNIQUE: "unique", Q_SET: "set", Q_CRAFTED: "crafted"}[q]
        return (name, True)

    # 8. Low quality (cracked / crude / damaged)
    if q == Q_LOW:
        return (None, False)

    owned = _as_owned(item, info)
    sockets = int(stats.get(194, 0) or 0)
    is_sock = bool(getattr(item, "socketed", False))
    ethereal = bool(getattr(item, "ethereal", False))
    owner_cls = _class_for_code_or_info(info)
    my_classes = set(prof.keep.my_classes or ()) | {prof.char_class}
    low_gold = (inv is not None and inv.gold < comfortable_gold(lvl))

    # Mercenary upgrade check
    if callable(merc_check):
        try:
            merc_why = merc_check(item)
            if merc_why:
                return (merc_why, True)
        except Exception:
            pass

    # 9. Socketed bases (Normal / Superior)
    if is_sock and q <= Q_SUPERIOR:
        # Reject 1-socket bases immediately whenever stat 194 is populated
        if 194 in stats and sockets < 2:
            return (None, False)
        if sockets < 2:
            # No socket count read (rare unit stub without stat 194): keep only
            # for armor/class items that fit preferred slots, not 1os trash.
            if resolved_mode == "farming" or tier == "endgame":
                return (None, False)
        else:
            if _socket_base_duplicate_cap(
                inv, info, sockets,
                max_bag=1,
                max_total=max(1, int(prof.keep.socket_bases_per_kind or 2)),
            ):
                return (None, False)
        rw_rules = tier_cfg.get("socket_bases", [])
        rw_why = _socket_base_reason(rw_rules, item, info, sockets or 2)
        if rw_why:
            return (rw_why, True)
        # In leveling early mode, accept 2/3/4os generic shields/helms/armor
        # that weren't explicitly caught only if sockets in prof.keep.socket_counts
        # and it's actually usable by player or merc.
        if (resolved_mode == "leveling" and sockets in prof.keep.socket_counts
                and info.type in set(rule_doc.get("weapon_types", ())) | {2, 3, 37}):
            return (f"{sockets}-socket base", True)
        return (None, False)

    # 10. Non-socketed Normal / Superior
    if q in (Q_NORMAL, Q_SUPERIOR):
        if q == Q_NORMAL and info.category not in ("armor", "weapon") and not owner_cls:
            return (None, False)
        # Direct upgrade or empty slot starter (very early game)
        starter = _is_empty_slot_starter(owned, inv, prof)
        if starter and resolved_mode == "leveling":
            return (starter, True)
        up = _is_direct_upgrade(owned, inv, prof, chosen=chosen)
        if up and (resolved_mode == "leveling" or tier == "early"):
            return (up, True)
        # Staffmods (+2/+3 skills) on non-magic class items / wands / scepters / staves
        if (_skill_bonus_total(layered) >= 2
                and (resolved_mode == "farming" or owner_cls in (None, *my_classes))):
            if info.type in (24, 25, 26) or owner_cls is not None:
                return ("+skills base", True)
        # Premier endgame 0os Larzuk bases in farming / endgame
        if resolved_mode == "farming" and tier in ("mid", "endgame"):
            premier = set(rule_doc.get("premier_white_codes", ()))
            if code in premier:
                ed = max(int(stats.get(S["ED_DEF"], 0) or 0),
                         int(stats.get(S["ED_DMG"], 0) or 0))
                if (ethereal and code in ELITE_POLEARM_CODES) or (
                        q == Q_SUPERIOR and ed >= 10):
                    in_bag = sum(1 for it in (inv.bag() if inv else [])
                                 if it.info.code == code and it.quality <= Q_SUPERIOR)
                    if in_bag == 0:
                        return ("premier 0os Larzuk base", True)
        return (None, False)

    # 11. Rare (quality == 6)
    if q == Q_RARE:
        if code in JEWELLERY_CODES or code in CIRCLET_CODES:
            return ("rare jewellery/circlet", True)
        up = _is_direct_upgrade(owned, inv, prof, chosen=chosen)
        if up:
            return (up, True)
        rare_floor = float(tier_cfg.get("rare_min_score", prof.keep.rare_min_score))
        # High stat roll visible in memory (for self or alt class)
        if potential_score(owned, prof) >= rare_floor:
            return ("high-score rare", True)
        if resolved_mode == "farming":
            if t in set(rule_doc.get("rare_armor_types", ())):
                return ("farming rare armor/class", True)
            if owner_cls is not None:
                return (f"rare {owner_cls} item", True)
            if other_class_skill_bonus(owned, prof, classes=ALL_CLASSES) >= 2:
                return ("rare +skills for alt class", True)
            if stats.get(S["ED_DMG"], 0) >= 100 or stats.get(S["FCR"], 0) >= 10:
                return ("strong rare mod roll", True)
            return (None, False)
        # Leveling mode: keep rares if usable/my_classes or low on gold with room
        if owner_cls and owner_cls not in my_classes and not low_gold:
            return (None, False)
        if tier == "early" or t in RARE_ARMOR_TYPES or owner_cls in my_classes:
            return ("rare", True)
        if low_gold and inv is not None and inv.bag_free_cells() >= 8:
            return ("rare (sell for gold)", True)
        return (None, False)

    # 12. Magic (quality == 4)
    if q == Q_MAGIC:
        if code in JEWELLERY_CODES or code in CIRCLET_CODES:
            return ("magic jewellery/circlet", True)
        if code in MONARCH_CODES:
            return ("magic Monarch (JMoD chase)", True)
        up = _is_direct_upgrade(owned, inv, prof, chosen=chosen)
        if up:
            return (up, True)
        if resolved_mode == "farming":
            chase_codes = set(FARMING_DEFAULTS.get("chase_magic_codes", ()))
            chase_types = set(rule_doc.get("chase_magic_types", ()))
            sk = _skill_bonus_total(layered)
            if code in chase_codes or code in MONARCH_CODES:
                return ("magic chase item", True)
            if (t in chase_types or owner_cls is not None) and (
                    sk >= 2 or tier != "endgame"):
                return (f"magic {owner_cls or 'class'} chase", True)
            if other_class_skill_bonus(owned, prof, classes=ALL_CLASSES) >= 2:
                return ("magic +skills", True)
            return (None, False)
        # Leveling mode:
        if owner_cls is not None:
            if owner_cls == prof.char_class or owner_cls in my_classes:
                return (f"magic {owner_cls} item", True)
            if other_class_skill_bonus(owned, prof) >= 2:
                return ("magic +skills", True)
            # Foreign class item: ignore unless genuinely poor and roomy
            if not (low_gold and inv is not None and inv.bag_free_cells() >= 14):
                return (None, False)
        # Own-class skill sticks / caster bases
        if t in (24, 25, 26) and _skill_bonus_total(layered) >= 1:
            return ("magic +skill weapon", True)
        # Wearable armor slots in early/mid (boots/gloves/belt/helm) with empty slot
        if (inv is not None and tier in ("early", "mid")
                and t in (15, 16, 19, 37) and info.slots
                and can_use(owned, inv, prof)
                and inv.in_slot(info.slots[0]) is None):
            return (f"magic {info.slots[0]}", True)
        # Vendor trash guard: when gold is already comfortable, skip non-upgrade
        # generic magic weapons/armor so the bag never fills with junk!
        if not low_gold:
            return (None, False)
        if tier_cfg.get("vendor_magic_below_comfortable_gold", False):
            if inv is not None and inv.bag_free_cells() >= 12:
                return ("magic (low gold -> vendor)", True)
        return (None, False)

    return (None, False)


def evaluate_ground_item(
    item,
    inv: Optional[Inventory],
    prof: Optional[BuildProfile] = None,
    mode: str = "auto",
    base_dir: str = ".",
    merc_check: Optional[Callable] = None,
    on_bag_full: Optional[Callable[[object, str], None]] = None,
    chosen: Optional[Dict[str, OwnedItem]] = None,
    external=None,
) -> Optional[str]:
    """Evaluate a ground item against class, level-tier, mode, and bag space.

    Returns a short pickup reason string if the item should be picked up,
    or None to leave it on the ground. Invokes `on_bag_full(item, reason)` when
    a wanted item would not fit in the character's bag.
    """
    prof = prof or BuildProfile(char_class=(inv.char_class if inv else "sorceress"))
    lvl = inv.level if inv is not None else 1
    tier = level_tier(lvl)
    resolved_mode = _resolve_mode(mode, lvl)

    reason, needs_space = _evaluate_reason(
        item, inv, prof, resolved_mode, tier, base_dir,
        merc_check=merc_check, chosen=chosen, external=external,
    )
    if not reason:
        return None
    if needs_space and inv is not None:
        info = item_info(getattr(item, "cls", -1))
        w, h = _item_grid_size(info)
        if inv.find_bag_space(w, h) is None:
            if callable(on_bag_full):
                try:
                    on_bag_full(item, reason)
                except Exception:
                    pass
            return None
    return reason
