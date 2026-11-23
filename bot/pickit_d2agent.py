"""
Use a D2_Agent pickit (Pickup.json + AdvancedItemSettings.json) for ground
loot, read straight from memory.

Import a D2_Agent profile folder with tools/import_d2agent_pickit.py; it is
copied to pickit/d2agent/<name>/ and chosen with the `pickit.d2agent_profile`
setting. With a profile chosen, it decides gear, runes, gems, charms and
jewels. The bot's own rules still handle gold, potions, scrolls, keys, quest
items and upgrades for the character and the mercenary (pickit_rules.py).

How D2_Agent's files read (worked out from the user's three profiles,
2026-11-22):

Pickup.json
  Runes / Gems / Miscs   [{"Code": "r20", "Upgrade": bool}]   pick by code
  Substrates             bases: Code, General (non-ethereal wanted),
                         Ethereal (ethereal wanted), Ed (minimum enhanced
                         defense/damage %), Socket0..Socket6 (socket counts
                         wanted; none ticked = any)
  Uniques / Sets         by NAME ("Azurewrath"), with General / Ethereal.
                         Names are resolved to base codes through the
                         titles of the advanced rules ("Harlequin Crest
                         (Shako) ..." with ItemCodes ["uap"]).

AdvancedItemSettings.json, ItemRules[]
  Enable, Title
  ItemQualities          bit mask, bit = 1 << quality (2 low, 4 normal,
                         8 superior, 16 magic, 32 set, 64 rare, 128 unique,
                         256 crafted); 0 = any
  ItemCodes / ItemTypes  base codes, or ItemTypes.txt codes ("h2h", "orb")
  ReqStatRules           all must hold; OptStatRules: OptStatRulesMin must
                         hold. Each: {"Modifier": n, "StatItems":
                         [{"Operator": op, "Value": v}]}, every item holds.
  Operator               0 !=, 1 ==, 2 >=, 3 >, 4 <. Value -1 = the stat
                         is missing (so "!= -1" means "has it").
  NeedToIdentify         stats are checked after identifying; on the ground
                         the rule matches on base and quality.
  ItemLevels, MaxCount, TriggerGold, ItemDestination: not used yet.

Modifier numbers are D2_Agent's own, not the game's stat ids, and D2_Agent
ships no table for them. Only the ones confirmed from the rule files are in
MODIFIERS; a condition on any other modifier is not checked (counted as
passing), so a rule never blocks an item on a stat this module cannot read.
pickit/d2agent/modifiers.json can add more: {"106": {"stat": 93}}.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Set, Tuple

from .logkit import get_logger
from .memory.d2r_items import code_to_cls, item_info

logger = get_logger("pickit_d2agent")

F_IDENTIFIED, F_ETHEREAL = 0x10, 0x400000
STAT_SOCKETS = 194
STAT_ARMOR_ED, STAT_WEAPON_ED = 16, 17
Q_NORMAL, Q_SUPERIOR, Q_SET, Q_UNIQUE = 2, 3, 5, 7
MISSING = -1.0

# D2_Agent modifier -> how to read it. "flag": an item flag (present = 0,
# missing = -1); "stat": a stat id (missing = -1 unless `default`).
# Confirmed 2026-11-22:
#   326 ethereal -- every "X ETH" / "X NON ETH" rule pair uses 326 with
#       "!= -1" / "== -1" and nothing else differs.
#   2   sockets -- "Crown of Ages 2os" is 2 >= 2; "4os" bases 2 >= 4,
#       "0os" 2 == 0 (so a base without sockets reads 0, not missing).
MODIFIERS: Dict[int, dict] = {
    326: {"flag": F_ETHEREAL},
    2: {"stat": STAT_SOCKETS, "default": 0},
}

# ItemTypes.txt code -> a base whose type it is in the bot's item table
# (d2r_items.ROWS), so the numbers always match the bot's own table.
TYPE_EXAMPLE = {
    "abow": "am1", "ajav": "am5", "amul": "amu", "ashd": "pa1",
    "aspe": "am3", "axe": "hax", "belt": "lbl", "boot": "lbt",
    "bow": "sbw", "circ": "ci0", "club": "clb", "glov": "lgl",
    "h2h": "ktr", "hamm": "whm", "head": "ne1", "helm": "cap",
    "jave": "jav", "jewl": "jew", "knif": "dgr", "lcha": "cm3",
    "mace": "mac", "mcha": "cm2", "orb": "ob1", "pelt": "dr1",
    "phlm": "ba1", "pole": "bar", "ring": "rin", "scep": "scp",
    "scha": "cm1", "shie": "buc", "spea": "spr", "staf": "sst",
    "swor": "ssd", "taxe": "tax", "tkni": "tkf", "tors": "qui",
    "wand": "wnd", "xbow": "lxb",
}
# Types that include others (ItemTypes.txt Equiv columns).
TYPE_CHILDREN = {
    "helm": ("phlm", "pelt", "circ"), "shie": ("ashd", "head"),
    "jave": ("ajav",), "spea": ("aspe",), "bow": ("abow",),
    "axe": ("taxe",), "knif": ("tkni",),
}


# Unique / set item name -> base code, for names in Pickup.json that no
# advanced rule title names (2026-11-22: the user's lists). The bot cannot
# yet read WHICH unique an item is, so a unique ring/amulet name matches any
# unique ring/amulet. Left out until checked: Darkforge Spawn, Irices Shard,
# The Jade Tan Do.
NAMED_BASES = {
    # uniques
    "Atma's Scarab": "amu", "Atma's Wail": "xth", "Black Hades": "xul",
    "Carrion Wind": "rin", "Crescent Moon": "amu", "Demonlimb": "7sp",
    "Doombringer": "7b7", "Duriel's Shell": "xrs", "Dwarf Star": "rin",
    "Gloomstrap": "zmb", "Goblin Toe": "tbt", "Goldskin": "ful",
    "Guardian Angel": "xlt", "Kerke's Sanctuary": "xit",
    "Lenyms Cord": "lbl", "Leviathan": "uld", "Lycander's Aim": "am7",
    "Manald Heal": "rin", "Mang Song's Lesson": "6ws", "Metalgrid": "amu",
    "Mosers Blessed Circle": "xml", "Nagelring": "rin",
    "Nature's Peace": "rin", "Nokozan Relic": "amu",
    "Nosferatu's Coil": "uvc", "Ondal's Wisdom": "6cs",
    "Raven Frost": "rin", "Saracen's Chance": "amu", "Seraph's Hymn": "amu",
    "Stealskull": "xlm", "Tarnhelm": "hlm", "Tearhaunch": "hbt",
    "Templar's Might": "uar", "The Cat's Eye": "amu",
    "The Eye of Etlich": "amu", "The Grandfather": "7gd",
    "The Mahim-Oak Curio": "amu", "The Rising Sun": "amu",
    "The Spirit Shroud": "xui", "Twitchthroe": "stu", "Wisp": "rin",
    "Wolfhowl": "bac",
    # set items
    "Aldur's Gauntlet": "9mt", "Aldur's Stony Gaze": "dr8",
    "Angelic Halo": "rin", "Angelic Wings": "amu", "Cow King's Hoofs": "vbt",
    "Griswold's Heart": "xar", "Griswold's Honor": "paf",
    "Griswold's Valor": "urn", "Griswolds's Redemption": "7ws",
    "Guillaume's Face": "xhm", "Immortal King's Detail": "zhb",
    "Immortal King's Forge": "xhg", "Immortal King's Pillar": "xhb",
    "Immortal King's Soul Cage": "uar",
    "Immortal King's Stone Crusher": "7m7", "Immortal King's Will": "ba5",
    "M'avina's Caster": "amc", "M'avina's Embrace": "uld",
    "M'avina's Icy Clutch": "xtg", "M'avina's Tenet": "zvb",
    "M'avina's True Sight": "ci3", "Naj's Puzzler": "6cs",
    "Natalya's Mark": "7qr", "Natalya's Shadow": "ucl",
    "Natalya's Soul": "xmb", "Sigon's Gage": "hgl", "Sigon's Guard": "tow",
    "Sigon's Sabot": "hbt", "Sigon's Shelter": "gth", "Sigon's Visor": "ghm",
    "Sigon's Wrap": "hbl", "Tal Rasha's Adjudication": "amu",
    "Tal Rasha's Fire-Spun Cloth": "zmb",
    "Tal Rasha's Horadric Crest": "xsk",
    "Tal Rasha's Howling Wind": "uth", "Tal Rasha's Lidless Eye": "oba",
    "Trang-Oul's Guise": "uh9", "Trang-Oul's Scales": "xul",
    "Trang-Oul's Wing": "ne9", "Verdugo's Hearty Cord": "umc",
}
_NAMED_BY_KEY = {re.sub(r"[^a-z0-9]", "", k.lower()): v
                 for k, v in NAMED_BASES.items()}


def type_ids(code: str) -> Set[int]:
    """The bot's item type numbers an ItemTypes.txt code stands for."""
    out: Set[int] = set()
    for c in (code,) + TYPE_CHILDREN.get(code, ()):
        ex = TYPE_EXAMPLE.get(c)
        cls = code_to_cls(ex) if ex else None
        if cls is not None:
            out.add(item_info(cls).type)
    return out


def _load_json(path: str) -> dict:
    with open(path, "r", encoding="utf-8-sig") as fh:
        return json.load(fh)


def _norm(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


@dataclass
class Base:
    code: str
    normal: bool
    ethereal: bool
    min_ed: int
    sockets: Set[int]


@dataclass
class Named:
    name: str
    quality: int                    # Q_UNIQUE or Q_SET
    codes: Set[str]
    normal: bool
    ethereal: bool


@dataclass
class Rule:
    title: str
    qualities: int
    codes: Set[str]
    types: Set[int]
    req: List[Tuple[int, List[Tuple[int, Optional[float]]]]]
    opt: List[Tuple[int, List[Tuple[int, Optional[float]]]]]
    opt_min: int
    identify: bool


@dataclass
class Report:
    rules: int = 0
    rules_off: int = 0
    named_resolved: int = 0
    named_unresolved: List[str] = field(default_factory=list)
    unknown_modifiers: Dict[int, int] = field(default_factory=dict)
    unknown_types: Set[str] = field(default_factory=set)
    ignored_fields: Dict[str, int] = field(default_factory=dict)

    def lines(self) -> List[str]:
        out = [f"{self.rules} rules in use ({self.rules_off} turned off in "
               "the file)",
               f"uniques/sets by name: {self.named_resolved} resolved to "
               f"their base, {len(self.named_unresolved)} not"]
        if self.named_unresolved:
            out.append("  not resolved (not picked by name): "
                       + ", ".join(sorted(self.named_unresolved)[:20])
                       + (" ..." if len(self.named_unresolved) > 20 else ""))
        n_unk = sum(self.unknown_modifiers.values())
        out.append(f"stat conditions not checked (unknown modifier): {n_unk}"
                   f" on {len(self.unknown_modifiers)} modifiers -- those "
                   "conditions count as met")
        if self.unknown_types:
            out.append("unknown item types: " + ", ".join(
                sorted(self.unknown_types)))
        for k, v in sorted(self.ignored_fields.items()):
            out.append(f"not used yet: {k} on {v} rules")
        return out


class D2AgentPickit:
    def __init__(self) -> None:
        self.name = ""
        self.codes: Dict[str, str] = {}          # rune/gem/misc code -> kind
        self.bases: Dict[str, List[Base]] = {}
        self.named: List[Named] = []
        self.rules: List[Rule] = []
        self._by_code: Dict[str, List[int]] = {}
        self._by_type: Dict[int, List[int]] = {}
        self._generic: List[int] = []
        self.modifiers: Dict[int, dict] = dict(MODIFIERS)
        self.report = Report()

    # ---- loading -------------------------------------------------------

    @classmethod
    def load(cls, folder: str, extra_modifiers: Optional[str] = None
             ) -> "D2AgentPickit":
        self = cls()
        self.name = os.path.basename(os.path.normpath(folder))
        mod_path = extra_modifiers or os.path.join(os.path.dirname(
            os.path.normpath(folder)), "modifiers.json")
        if os.path.isfile(mod_path):
            try:
                for k, v in _load_json(mod_path).items():
                    self.modifiers[int(k)] = dict(v)
            except Exception as exc:
                logger.warning("modifiers.json not read: %s", exc)
        adv_path = os.path.join(folder, "AdvancedItemSettings.json")
        adv = _load_json(adv_path).get("ItemRules", []) \
            if os.path.isfile(adv_path) else []
        self._load_rules(adv)
        pick_path = os.path.join(folder, "Pickup.json")
        if os.path.isfile(pick_path):
            self._load_pickup(_load_json(pick_path), adv)
        logger.info("D2_Agent pickit '%s': %s", self.name,
                    "; ".join(self.report.lines()[:3]))
        return self

    def _stat_rules(self, raw) -> List[Tuple[int, List[Tuple[int, Optional[float]]]]]:
        out = []
        for s in raw or []:
            m = int(s.get("Modifier", -1))
            items = [(int(i.get("Operator", 0)), i.get("Value"))
                     for i in s.get("StatItems") or []]
            if m not in self.modifiers:
                self.report.unknown_modifiers[m] = \
                    self.report.unknown_modifiers.get(m, 0) + 1
            out.append((m, items))
        return out

    def _load_rules(self, raw: Iterable[dict]) -> None:
        for r in raw:
            if not r.get("Enable"):
                self.report.rules_off += 1
                continue
            types: Set[int] = set()
            for t in r.get("ItemTypes") or []:
                ids = type_ids(t)
                if not ids:
                    self.report.unknown_types.add(t)
                types |= ids
            for k, unused in (("ItemLevels", 0), ("MaxCount", -1),
                              ("TriggerGold", -1), ("ItemDestination", 0)):
                if r.get(k, unused) not in (unused, None):
                    self.report.ignored_fields[k] = \
                        self.report.ignored_fields.get(k, 0) + 1
            if r.get("ItemTypes") and not types:
                continue                 # only unknown types: cannot match
            self.rules.append(Rule(
                title=(r.get("Title") or "").strip(),
                qualities=int(r.get("ItemQualities") or 0),
                codes=set(r.get("ItemCodes") or ()),
                types=types,
                req=self._stat_rules(r.get("ReqStatRules")),
                opt=self._stat_rules(r.get("OptStatRules")),
                opt_min=int(r.get("OptStatRulesMin") or 0),
                identify=bool(r.get("NeedToIdentify"))))
        self.report.rules = len(self.rules)
        # index by base code / type so a ground item checks only its rules
        self._by_code: Dict[str, List[int]] = {}
        self._by_type: Dict[int, List[int]] = {}
        self._generic: List[int] = []
        for i, rule in enumerate(self.rules):
            if rule.codes:
                for c in rule.codes:
                    self._by_code.setdefault(c, []).append(i)
            elif rule.types:
                for t in rule.types:
                    self._by_type.setdefault(t, []).append(i)
            else:
                self._generic.append(i)

    def _load_pickup(self, doc: dict, adv: List[dict]) -> None:
        for kind in ("Runes", "Gems", "Miscs"):
            for e in doc.get(kind) or []:
                if e.get("Code"):
                    self.codes[e["Code"]] = kind[:-1].lower()
        for e in doc.get("Substrates") or []:
            socks = {n for n in range(7) if e.get(f"Socket{n}")}
            self.bases.setdefault(e["Code"], []).append(Base(
                e["Code"], bool(e.get("General")), bool(e.get("Ethereal")),
                int(e.get("Ed") or 0), socks))
        # unique / set names -> base codes, from the advanced rule titles
        by_title: Dict[str, Set[str]] = {}
        for r in adv:
            codes = set(r.get("ItemCodes") or ())
            if codes and int(r.get("ItemQualities") or 0) & ((1 << Q_UNIQUE)
                                                             | (1 << Q_SET)):
                by_title.setdefault(_norm(r.get("Title") or ""),
                                    set()).update(codes)
        for kind, q in (("Uniques", Q_UNIQUE), ("Sets", Q_SET)):
            for e in doc.get(kind) or []:
                name = e.get("Code") or ""
                key = _norm(name)
                codes: Set[str] = set()
                if key:
                    for t, cs in by_title.items():
                        if t.startswith(key):
                            codes |= cs
                    if key in _NAMED_BY_KEY:
                        codes.add(_NAMED_BY_KEY[key])
                if codes:
                    self.report.named_resolved += 1
                    self.named.append(Named(name, q, codes,
                                            bool(e.get("General")),
                                            bool(e.get("Ethereal"))))
                else:
                    self.report.named_unresolved.append(name)

    # ---- matching ------------------------------------------------------

    def _value(self, item, mod: int) -> Optional[float]:
        """The item's value for a modifier; None when the modifier is not
        one this module can read."""
        spec = self.modifiers.get(mod)
        if spec is None:
            return None
        if "flag" in spec:
            return 0.0 if int(getattr(item, "flags", 0)) & int(spec["flag"]) \
                else MISSING
        stats = getattr(item, "stats", {}) or {}
        sid = int(spec["stat"])
        if sid in stats:
            return float(stats[sid])
        return float(spec.get("default", MISSING))

    @staticmethod
    def _holds(op: int, have: float, want: Optional[float]) -> bool:
        if want is None:
            return True
        want = float(want)
        return {0: have != want, 1: have == want, 2: have >= want,
                3: have > want, 4: have < want}.get(op, True)

    def _cond(self, item, mod: int, items) -> bool:
        have = self._value(item, mod)
        if have is None:
            return True                         # unknown: not checked
        return all(self._holds(op, have, v) for op, v in items)

    def _unverifiable(self, rule: Rule) -> bool:
        if any(m not in self.modifiers for m, _ in rule.req):
            return True
        return rule.opt_min > 0 and any(m not in self.modifiers
                                        for m, _ in rule.opt)

    def rule_matches(self, rule: Rule, item, code: str, t: int,
                     q: int) -> bool:
        if rule.qualities and not rule.qualities & (1 << q):
            return False
        if rule.codes:
            if code not in rule.codes:
                return False
        elif rule.types and t not in rule.types:
            return False
        if q <= Q_SUPERIOR and self._unverifiable(rule):
            # A white/grey item is wanted for one exact stat (+3 Tornado on
            # a pelt, +3 Fire Mastery on a staff). With that stat unreadable
            # the rule would take every such base -- 2026-11-22 replay of
            # the loot log: 36 crude items and 50 plain bases. White bases
            # still come through Pickup.json's Substrates.
            return False
        if not all(self._cond(item, m, its) for m, its in rule.req):
            return False
        if rule.opt and rule.opt_min > 0:
            ok = sum(1 for m, its in rule.opt if self._cond(item, m, its))
            if ok < rule.opt_min:
                return False
        return True

    def match(self, item) -> Optional[str]:
        """Why to pick this ground item up, or None."""
        info = item_info(getattr(item, "cls", -1))
        code, t = info.code, info.type
        q = int(getattr(item, "quality", 0) or 0)
        eth = bool(int(getattr(item, "flags", 0)) & F_ETHEREAL)
        kind = self.codes.get(code)
        if kind:
            return f"d2agent {kind} {code}"
        for b in self.bases.get(code, ()):
            if q not in (Q_NORMAL, Q_SUPERIOR):
                break
            if not (b.ethereal if eth else b.normal):
                continue
            stats = getattr(item, "stats", {}) or {}
            if b.sockets and int(stats.get(STAT_SOCKETS, 0) or 0) \
                    not in b.sockets:
                continue
            if b.min_ed > 0:
                ed = int(stats.get(STAT_ARMOR_ED, 0) or 0) or \
                    int(stats.get(STAT_WEAPON_ED, 0) or 0)
                if ed < b.min_ed:
                    continue
            return f"d2agent base {code}"
        for n in self.named:
            if q == n.quality and code in n.codes and \
                    (n.ethereal if eth else n.normal):
                return f"d2agent {n.name}"
        cands = sorted(set(self._by_code.get(code, ()))
                       | set(self._by_type.get(t, ())) | set(self._generic))
        for i in cands:
            rule = self.rules[i]
            if self.rule_matches(rule, item, code, t, q):
                return f"d2agent: {rule.title[:60]}"
        return None


_CACHE: Dict[str, Tuple[float, D2AgentPickit]] = {}


def profile_dir(name: str, base_dir: str) -> str:
    """A profile name under pickit/d2agent/, or a folder path as given."""
    if os.path.isabs(name) or os.sep in name or "/" in name:
        return name
    return os.path.join(base_dir, "pickit", "d2agent", name)


def load_profile(name: str, base_dir: str) -> Optional[D2AgentPickit]:
    """The chosen D2_Agent profile, reloaded when its files change; None when
    no profile is set or it cannot be read."""
    if not name:
        return None
    folder = profile_dir(name, base_dir)
    paths = [os.path.join(folder, f) for f in
             ("Pickup.json", "AdvancedItemSettings.json")]
    if not any(os.path.isfile(p) for p in paths):
        logger.warning("D2_Agent pickit '%s' not found at %s", name, folder)
        return None
    stamp = max(os.path.getmtime(p) for p in paths if os.path.isfile(p))
    hit = _CACHE.get(folder)
    if hit and hit[0] == stamp:
        return hit[1]
    try:
        pk = D2AgentPickit.load(folder)
    except Exception as exc:
        logger.warning("D2_Agent pickit '%s' not loaded: %s", name, exc)
        return None
    _CACHE[folder] = (stamp, pk)
    return pk
