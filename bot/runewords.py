"""
Runewords: which ones can be made from what the character owns, and which
are worth making -- for this character's own build, or for its mercenary.

Every runeword of the game is here (bot/runeword_table.py, generated from
the game's tables), for every class. Nothing is hand-picked per class:
a runeword is worth making when it scores higher, for the build that will
wear it, than what that slot holds now:

  * the character -- gear.potential_score with the build profile (the
    class's weights for a caster, melee or hybrid build, +skills to its
    own class / tabs / main skills), plus what that score leaves out: an
    aura (Insight's Meditation for a caster, Might or Fanaticism for a
    melee build), -enemy resistance and +damage of the build's own
    elements, and skills that fire on hit / kill / when struck.
  * the mercenary -- merc.score (defense, resists, life; damage for its
    weapon), plus its aura for the party (the character's build decides
    what an aura is worth) and +all skills (its own aura grows).

A runeword's stats are the runeword's own plus what each rune gives by
itself in that kind of item (gems.txt: Ort is +30% lightning resist in a
helm, Sol 7 damage reduced), at the middle of their range.

Bases: normal, superior or low quality items with sockets and no
runeword, in the bag, the personal stash or the shared stash tabs --
empty, or already holding the first runes of the runeword (a job cut
short is finished next time). Runes: the Runes stash tab and loose runes
in the bag. A runeword that is one rune short reserves the runes it has
against anything worth less; one the wearer cannot use yet (strength,
level) waits, with the reason.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Set, Tuple

from .runeword_table import (ITYPES, PROPS, RUNE_MODS, RUNE_NAME, RUNE_REQ,
                             RUNEWORDS)

# ---- item types ------------------------------------------------------------

TYPE_CODE: Dict[int, str] = {tid: code for tid, (code, _) in ITYPES.items()}
PARENTS: Dict[str, Tuple[str, ...]] = {code: par for code, par in ITYPES.values()}
Q_LOW, Q_NORMAL, Q_SUPERIOR = 1, 2, 3


def type_codes(type_id: int) -> Set[str]:
    """The item type's code and every type it counts as ('pole' is also
    'sppl', 'mele', 'weap')."""
    out: Set[str] = set()
    todo = [TYPE_CODE.get(type_id)]
    while todo:
        c = todo.pop()
        if c and c not in out:
            out.add(c)
            todo.extend(PARENTS.get(c, ()))
    return out


def socket_kind(type_id: int) -> str:
    """Which rune bonus an item gets: 'weapon', 'shield' or 'helm' (helms
    and body armor share one)."""
    codes = type_codes(type_id)
    if "weap" in codes:
        return "weapon"
    if "shld" in codes:
        return "shield"
    return "helm"


# ---- the runewords ---------------------------------------------------------

@dataclass(frozen=True)
class Runeword:
    name: str
    runes: Tuple[str, ...]
    itypes: Tuple[str, ...]
    etypes: Tuple[str, ...]
    props: Tuple[Tuple[str, Optional[int], int, int], ...]

    @property
    def level_req(self) -> int:
        return max((RUNE_REQ.get(r, 0) for r in self.runes), default=0)

    @property
    def rune_names(self) -> str:
        return " ".join(rune_name(r) for r in self.runes)

    def fits(self, type_id: int) -> bool:
        codes = type_codes(type_id)
        return (any(t in codes for t in self.itypes)
                and not any(t in codes for t in self.etypes))


ALL: List[Runeword] = [Runeword(*row) for row in RUNEWORDS]
BY_NAME: Dict[str, Runeword] = {rw.name: rw for rw in ALL}
RUNE_CODES = tuple(sorted(RUNE_REQ))


def rune_name(code: str) -> str:
    return RUNE_NAME.get(code) or code


def rune_cost(code: str) -> float:
    """Score points a rune must buy back: nothing up to Hel, then more for
    every rarer rune (a Ber is not spent on a small upgrade)."""
    try:
        n = int(code[1:])
    except ValueError:
        return 0.0
    return 0.0 if n <= 15 else 3.0 * (n - 15)


# ---- stats ---------------------------------------------------------------

S_STR, S_DEX = 0, 2
S_ED_MAX, S_ED_MIN = 17, 18
S_MIN1, S_MAX1, S_MIN2, S_MAX2 = 21, 22, 23, 24
S_DEF, S_ARMOR_PCT = 31, 16
S_ALLSKILLS, S_TAB, S_AURA = 127, 188, 151
FLAT_MIN, FLAT_MAX = -1, -2       # +min / +max damage until it is placed
CLASS_PROP = {"ama": 0, "sor": 1, "nec": 2, "pal": 3, "bar": 4, "dru": 5,
              "ass": 6, "war": 7}
EVENT_STATS = {s for funcs in (PROPS.get(c, ()) for c in (
    "hit-skill", "att-skill", "kill-skill", "death-skill", "gethit-skill",
    "levelup-skill")) for _, s in funcs if s}
CHARGED_STAT = next((s for _, s in PROPS.get("charged", ()) if s), None)


def prop_stats(code: str, param: Optional[int], lo: int, hi: int,
               level: int, plain: Dict[int, int],
               layered: Dict[Tuple[int, int], int]) -> None:
    """Add one property (runes.txt / gems.txt) to plain and layered stats,
    the way the game stores it: func 1/2/3/8 a stat, 5/6/7 damage, 15-17
    element damage and per-level stats, 10 a skill tab, 21 class skills,
    22 one skill / an aura, 11 and 19 skills on events / charges."""
    v = (lo + hi) // 2

    def add(sid, val):
        plain[sid] = plain.get(sid, 0) + val

    def lay(sid, layer, val):
        layered[(sid, layer)] = layered.get((sid, layer), 0) + val

    for func, sid in PROPS.get(code, ()):
        if func in (1, 2, 3, 8) and sid is not None:
            add(sid, v)
        elif func == 5:
            add(FLAT_MIN, v)
        elif func == 6:
            add(FLAT_MAX, v)
        elif func == 7:
            add(S_ED_MAX, v), add(S_ED_MIN, v)
        elif func == 15 and sid is not None:
            add(sid, lo)
        elif func == 16 and sid is not None:
            add(sid, hi)
        elif func == 17 and sid is not None:
            if code.endswith("/lvl") or code == "rep-dur":
                add(sid, int((param or 0) * max(1, level) / 8))
            else:                       # an element's duration
                add(sid, param or 0)
        elif func == 10 and sid is not None and param is not None:
            lay(sid, (param // 3) * 8 + param % 3, v)
        elif func == 21 and sid is not None:
            if code in CLASS_PROP:
                lay(sid, CLASS_PROP[code], v)
            elif code == "fireskill":
                lay(sid, 1, v)
        elif func in (22, 11, 19) and sid is not None and param is not None:
            # 22: skill level; 11: chance (lo) and level (hi); 19: charges
            # (lo) and level (hi) -- kept as the level
            lay(sid, param, v if func == 22 else hi)


def runeword_stats(rw: Runeword, base, level: int
                   ) -> Tuple[Dict[int, int], Dict[Tuple[int, int], int]]:
    """The finished item's stats: the base's, the runes' own bonuses for
    this kind of item and the runeword's. Stored the way the game stores a
    finished item (the Insight polearm read 2026-12-18: damage 67-572 with
    the enhanced damage already in it, no ED stat): enhanced defense and
    damage are applied to the base's defense and damage, flat +damage is
    added after."""
    plain = {k: v for k, v in (base.stats or {}).items()}
    layered = dict(getattr(base, "layered", {}) or {})
    kind = socket_kind(base.info.type)
    added: Dict[int, int] = {}
    for r in rw.runes:
        for code, param, lo, hi in RUNE_MODS.get(r, {}).get(kind, ()):
            prop_stats(code, param, lo, hi, level, added, layered)
    for code, param, lo, hi in rw.props:
        prop_stats(code, param, lo, hi, level, added, layered)
    pct = added.pop(S_ARMOR_PCT, 0)
    if pct and plain.get(S_DEF):
        plain[S_DEF] = int(plain[S_DEF] * (100 + pct) / 100)
    ed = added.pop(S_ED_MAX, 0)
    added.pop(S_ED_MIN, None)
    pairs = [(a, b) for a, b in ((S_MIN1, S_MAX1), (S_MIN2, S_MAX2))
             if plain.get(a) or plain.get(b)]
    for a, b in pairs:
        for sid in (a, b):
            plain[sid] = int(plain.get(sid, 0) * (100 + ed) / 100)
    if ed and not pairs:
        plain[S_ED_MAX] = plain.get(S_ED_MAX, 0) + ed
    mn, mx = added.pop(FLAT_MIN, 0), added.pop(FLAT_MAX, 0)
    for a, b in (pairs or [(S_MIN1, S_MAX1)]) if (mn or mx) else ():
        plain[a] = plain.get(a, 0) + mn
        plain[b] = max(plain.get(b, 0) + mx, plain[a])
    if (mn or mx) and (S_MIN1, S_MAX1) not in (pairs or [(S_MIN1, S_MAX1)]):
        # a two-hander: the game also keeps the bare +min / +max in the
        # one-hand stats (the Insight polearm: 21 = 9, Sol's +9 alone)
        if mn:
            plain[S_MIN1] = plain.get(S_MIN1, 0) + mn
        if mx:
            plain[S_MAX1] = plain.get(S_MAX1, 0) + mx
    for sid, val in added.items():
        plain[sid] = plain.get(sid, 0) + val
    return plain, layered


def made_item(rw: Runeword, base, level: int):
    """A copy of the base as it will be once the runeword is in it."""
    from .memory.d2r_items import F_RUNEWORD
    plain, layered = runeword_stats(rw, base, level)
    fields = dict(base.__dict__)
    fields.update(stats=plain, layered=layered,
                  flags=getattr(base, "flags", 0) | F_RUNEWORD)
    return type(base)(**fields)


# ---- what an item is worth to whom ----------------------------------------

# Score points per level of an aura, by the build of the character the
# aura helps (its own, or the party's when the merc carries it).
AURA_VALUE: Dict[int, Dict[str, float]] = {
    120: {"caster": 10.0, "hybrid": 7.0, "melee": 4.0},    # Meditation
    98: {"caster": 0.5, "hybrid": 6.0, "melee": 10.0},     # Might
    122: {"caster": 1.0, "hybrid": 8.0, "melee": 12.0},    # Fanaticism
    113: {"caster": 0.5, "hybrid": 6.0, "melee": 10.0},    # Concentration
    123: {"caster": 10.0, "hybrid": 9.0, "melee": 8.0},    # Conviction
    114: {"caster": 5.0, "hybrid": 5.0, "melee": 5.0},     # Holy Freeze
    118: {"caster": 2.0, "hybrid": 4.0, "melee": 6.0},     # Holy Shock
    102: {"caster": 2.0, "hybrid": 3.0, "melee": 5.0},     # Holy Fire
    108: {"caster": 0.5, "hybrid": 4.0, "melee": 6.0},     # Blessed Aim
    125: {"caster": 4.0, "hybrid": 4.0, "melee": 4.0},     # Salvation
    124: {"caster": 4.0, "hybrid": 4.0, "melee": 4.0},     # Redemption
    115: {"caster": 3.0, "hybrid": 3.0, "melee": 3.0},     # Vigor
    109: {"caster": 2.0, "hybrid": 2.0, "melee": 2.0},     # Cleansing
    99: {"caster": 2.0, "hybrid": 2.0, "melee": 2.0},      # Prayer
    119: {"caster": 2.0, "hybrid": 3.0, "melee": 3.0},     # Sanctuary
    104: {"caster": 2.0, "hybrid": 2.0, "melee": 2.0},     # Defiance
    103: {"caster": 0.5, "hybrid": 1.0, "melee": 1.0},     # Thorns
}
AURA_DEFAULT = 2.0
W_EVENT_SKILL = 0.5           # per level of a skill cast on hit / kill / ...
W_CHARGED_SKILL = 0.3         # per level of a charged skill
W_MERC_ALLSKILLS = 15.0       # +1 to the merc's own aura and skills
W_MASTERY = 3.0               # per % +damage of the build's element


def aura_value(layered: Dict[Tuple[int, int], int], archetype: str) -> float:
    total = 0.0
    for (sid, skill), lvl in layered.items():
        if sid == S_AURA and lvl > 0:
            total += AURA_VALUE.get(skill, {}).get(archetype, AURA_DEFAULT) * lvl
    return total


MASTERY = {el: next((s for _, s in PROPS.get(code, ()) if s), None)
           for el, code in (("fire", "extra-fire"), ("light", "extra-ltng"),
                            ("cold", "extra-cold"), ("poison", "extra-pois"),
                            ("magic", "extra-mag"))}


def char_value(item, prof) -> float:
    """What an item is worth to the character wearing it: the gear score
    for its build, plus auras, the build's own elements and event
    skills (which the gear score does not count)."""
    from .charms import PIERCE, W_PIERCE, build_elements
    from .gear import potential_score
    if item is None:
        return 0.0
    total = potential_score(item, prof)
    arch = prof.resolved_archetype()
    layered = getattr(item, "layered", {}) or {}
    total += aura_value(layered, arch)
    st = item.stats or {}
    elements = build_elements(prof)
    for el in elements:
        sid = PIERCE.get(el)
        if sid and st.get(sid):
            total += W_PIERCE * st[sid]
        sid = MASTERY.get(el)
        if sid and st.get(sid):
            total += W_MASTERY * st[sid]
    for (sid, _skill), lvl in layered.items():
        if sid in EVENT_STATS:
            total += W_EVENT_SKILL * lvl
        elif sid == CHARGED_STAT:
            total += W_CHARGED_SKILL * lvl
    return total


def party_bonus(item, archetype: str) -> float:
    """What merc.score leaves out of an item on the merc: its aura, for
    the character's build, and +all skills (the merc's own aura grows)."""
    layered = getattr(item, "layered", {}) or {}
    allsk = (item.stats or {}).get(S_ALLSKILLS, 0) + sum(
        v for (s, _l), v in layered.items() if s == S_ALLSKILLS)
    return aura_value(layered, archetype) + W_MERC_ALLSKILLS * allsk


def merc_value(item, slot: str, archetype: str) -> float:
    """What an item is worth on the mercenary: merc.score (defense,
    resists, life, weapon damage) with the party bonus."""
    from .merc import score
    if item is None:
        return 0.0
    return score(item, slot, party=archetype)


# ---- the plan --------------------------------------------------------------

@dataclass
class RunewordRules:
    make: bool = True
    min_gain: float = 10.0          # score points over what the slot holds
    for_merc: bool = True
    never: Tuple[str, ...] = ()     # runeword names never to make

    @classmethod
    def of(cls, keep) -> "RunewordRules":
        return cls(make=bool(getattr(keep, "make_runewords", True)),
                   min_gain=float(getattr(keep, "runeword_min_gain", 10.0)),
                   for_merc=bool(getattr(keep, "runewords_for_merc", True)),
                   never=tuple(getattr(keep, "runeword_never", ()) or ()))


@dataclass
class Base:
    item: object                    # OwnedItem
    where: str                      # "bag", "personal", "shared", "worn"
    inside: Tuple[str, ...] = ()    # codes already in its sockets, in order


@dataclass
class Wearer:
    who: str                        # "char" or "merc"
    level: int
    strength: int
    dexterity: int
    worn: Dict[str, object] = field(default_factory=dict)
    merc: object = None             # MercStatus for the merc


@dataclass
class Job:
    rw: Runeword
    base: Base
    who: str
    slot: str
    runes: Tuple[str, ...]          # still to insert, in order
    new: float
    old: float
    replaces: object = None

    @property
    def gain(self) -> float:
        return self.new - self.old

    def describe(self) -> str:
        it = self.base.item
        what = "finish " if self.base.inside else ""
        old = self.replaces.describe() if self.replaces is not None \
            else "nothing"
        who = "merc " if self.who == "merc" else ""
        return (f"{what}{self.rw.name} ({self.rw.rune_names}) in "
                f"{it.info.code}#{it.id} ({self.base.where}) -> {who}"
                f"{self.slot}: {self.new:.0f} vs {self.old:.0f} for {old}")

    def as_dict(self) -> dict:
        return {"runeword": self.rw.name, "runes": list(self.runes),
                "base": self.base.item.describe(), "where": self.base.where,
                "who": self.who, "slot": self.slot,
                "new": round(self.new, 1), "old": round(self.old, 1)}


@dataclass
class Note:
    rw: Runeword
    base: Base
    who: str
    why: str
    gain: float = 0.0
    missing: Tuple[str, ...] = ()
    slot: str = ""

    def describe(self) -> str:
        it = self.base.item
        who = "merc" if self.who == "merc" else "character"
        return (f"{self.rw.name} in {it.info.code}#{it.id} "
                f"({self.base.where}) for the {who}: {self.why}")


@dataclass
class RunewordPlan:
    jobs: List[Job] = field(default_factory=list)
    waiting: List[Note] = field(default_factory=list)   # wearer cannot yet
    short: List[Note] = field(default_factory=list)     # runes missing
    held: List[Note] = field(default_factory=list)      # runes kept for more

    def summary(self, limit: int = 6) -> List[str]:
        """Jobs, then the best few runewords that wait or are short (one
        line per runeword and wearer)."""
        out = [f"make {j.describe()}" for j in self.jobs]
        for tag, notes in (("waits", self.waiting), ("short", self.short),
                           ("held", self.held)):
            seen = set()
            shown = 0
            for n in sorted(notes, key=lambda n: (len(n.missing), -n.gain)):
                key = (n.rw.name, n.who)
                if key in seen:
                    continue
                seen.add(key)
                if shown >= limit:
                    out.append(f"{tag}: ... and more")
                    break
                out.append(f"{tag}: {n.describe()}")
                shown += 1
        return out


def _reqs(base, rw: Runeword) -> Tuple[int, int, int]:
    info = base.info
    eth = 10 if getattr(base, "ethereal", False) else 0
    return (max(info.level_req, rw.level_req),
            max(0, info.str_req - eth), max(0, info.dex_req - eth))


def _unmet(base, rw: Runeword, w: Wearer) -> Optional[str]:
    lvl, st, dx = _reqs(base, rw)
    if w.level < lvl:
        return f"needs level {lvl}, is {w.level}"
    if w.strength < st:
        return f"needs {st} strength, has {w.strength}"
    if w.dexterity < dx:
        return f"needs {dx} dexterity, has {w.dexterity}"
    return None


def _char_slot(base, w: Wearer, prof) -> Optional[Tuple[str, float, object]]:
    """(slot, value of what it replaces, the item replaced) for the
    character, or None when it cannot wear the base at all."""
    info = base.info
    if not info.slots:
        return None
    if info.class_only and info.class_only != prof.char_class:
        return None
    worn = w.worn
    if "right_hand" in info.slots:
        right, left = worn.get("right_hand"), worn.get("left_hand")
        old = char_value(right, prof)
        if info.two_handed and left is not None:
            old += char_value(left, prof)
        return "right_hand", old, right
    if "left_hand" in info.slots:
        right = worn.get("right_hand")
        if right is not None and right.info.two_handed:
            return None              # the hands are full
        left = worn.get("left_hand")
        return "left_hand", char_value(left, prof), left
    if "right_ring" in info.slots:
        return None                  # no ring takes sockets
    slot = info.slots[0]
    cur = worn.get(slot)
    return slot, char_value(cur, prof), cur


def plan_runewords(bases: Iterable[Base], runes: Dict[str, int], prof,
                   char: Wearer, merc: Optional[Wearer] = None,
                   rules: Optional[RunewordRules] = None,
                   failed: Iterable[int] = ()) -> RunewordPlan:
    """What to make now, best first. `runes`: how many of each rune the
    Runes tab and the bag hold together."""
    from .merc import slot_for
    rules = rules or RunewordRules()
    out = RunewordPlan()
    if not rules.make:
        return out
    failed = set(failed)
    arch = prof.resolved_archetype()
    have = Counter({k: v for k, v in runes.items() if v > 0})
    cands: List[Job] = []
    notes_short: List[Note] = []
    for b in bases:
        it = b.item
        if (getattr(it, "runeword", False) or it.quality > Q_SUPERIOR
                or not it.sockets or it.id in failed):
            continue
        for rw in ALL:
            if (rw.name in rules.never or len(rw.runes) != it.sockets
                    or tuple(rw.runes[:len(b.inside)]) != tuple(b.inside)
                    or not rw.fits(it.info.type)):
                continue
            need = tuple(rw.runes[len(b.inside):])
            made = made_item(rw, it, char.level)
            options = []
            got = _char_slot(it, char, prof)
            if got is not None:
                slot, old, cur = got
                options.append((char, slot, char_value(made, prof), old, cur))
            if merc is not None and rules.for_merc and merc.merc is not None:
                mslot = slot_for(it, getattr(merc.merc, "cls", None))
                if mslot is not None:
                    mmade = made_item(rw, it, merc.level)
                    cur = merc.worn.get(mslot)
                    options.append((merc, mslot, merc_value(mmade, mslot, arch),
                                    merc_value(cur, mslot, arch), cur))
            for w, slot, new, old, cur in options:
                gain = new - old
                cost = sum(rune_cost(r) for r in need)
                if gain < rules.min_gain + cost:
                    continue
                miss = tuple((Counter(need) - have).elements())
                why = _unmet(it, rw, w)
                if why:
                    out.waiting.append(Note(rw, b, w.who, why, gain, miss, slot))
                    continue
                if miss:
                    notes_short.append(Note(
                        rw, b, w.who, "missing "
                        + " ".join(rune_name(r) for r in miss), gain, miss,
                        slot))
                    continue
                cands.append(Job(rw, b, w.who, slot, need, new, old, cur))
    # one rune short: keep the runes it has for it, against anything worth
    # less (the best such note per wearer slot)
    best_short: Dict[Tuple[str, str], Note] = {}
    for n in sorted(notes_short, key=lambda n: -n.gain):
        if len(n.missing) == 1:
            best_short.setdefault((n.who, n.slot), n)
    out.short = sorted(notes_short, key=lambda n: -n.gain)
    used_bases: Set[int] = set()
    used_slots: Set[Tuple[str, str]] = set()
    for job in sorted(cands, key=lambda j: -j.gain):
        key = (job.who, job.slot)
        if job.base.item.id in used_bases or key in used_slots:
            continue
        need = Counter(job.runes)
        if any(have[r] < n for r, n in need.items()):
            continue
        blocker = None
        for k, n in sorted(best_short.items(), key=lambda kv: -kv[1].gain):
            if k == key or n.gain <= job.gain:
                continue
            want = Counter(r for r in n.rw.runes[len(n.base.inside):]
                           if r not in n.missing)
            if any(have[r] - c < want[r] for r, c in need.items()):
                blocker = n
                break
        if blocker is not None:
            out.held.append(Note(job.rw, job.base, job.who,
                                 f"runes kept for {blocker.rw.name} "
                                 f"({blocker.why})", job.gain, (), job.slot))
            continue
        have -= need
        used_bases.add(job.base.item.id)
        used_slots.add(key)
        out.jobs.append(job)
    return out


# ---- the Runes stash tab ---------------------------------------------------

# Slot centres in the Runes tab, in the layout's 2560x1440-ish units
# (advancedstash_runes: 98 x 98 slots, nine to a row, El at top left, the
# last row holding Cham/Zod at the corners). Screen = layout * LAYOUT_SCALE
# at 1920x1080 -- the same factor that maps the layout's tab buttons and
# stash grid onto STASH_TABS / STASH_GRID. Source: a mod's copy of the
# 3.x layout (bankexpansionlayouthd.json). Checked live for the first row:
# Ral at (517, 185) and Ort at (577, 185) took exactly one Ral / one Ort
# out (2026-12-18 23:31 and 23:46 MT). Every click is still checked
# against the tab counts in memory (the rune that came out must be the one
# asked for), so a wrong spot in another row shows up at once.
LAYOUT_SCALE = 0.5807
_ROW_X = (114, 218, 322, 426, 530, 634, 738, 842, 946)
RUNE_SLOT_LAYOUT: Dict[str, Tuple[int, int]] = {}
for _i in range(27):
    RUNE_SLOT_LAYOUT[f"r{_i + 1:02d}"] = (_ROW_X[_i % 9] + 49,
                                         (270, 374, 478)[_i // 9] + 49)
RUNE_SLOT_LAYOUT.update({"r28": (114 + 49, 582 + 49), "r29": (218 + 49, 582 + 49),
                         "r30": (842 + 49, 582 + 49), "r31": (946 + 49, 582 + 49),
                         "r32": (114 + 49, 686 + 49), "r33": (946 + 49, 686 + 49)})


def rune_slot_point(code: str, k: float = 1.0) -> Optional[Tuple[int, int]]:
    """Screen point of a rune's slot in the Runes tab (1920x1080 * k)."""
    p = RUNE_SLOT_LAYOUT.get(code)
    if p is None:
        return None
    return (int(p[0] * LAYOUT_SCALE * k), int(p[1] * LAYOUT_SCALE * k))
