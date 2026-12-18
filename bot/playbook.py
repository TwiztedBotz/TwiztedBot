"""
Follow the build guides: which skill gets the next point, which guide build
a character already is, and how that build fights.

The data is bot/build_guides.py (sourced guides); the skills come from the
game's own tables (bot/skill_tree.py). Rules here, all from those two:

  * Prerequisites get their one point first, when the level allows
    (skills.txt reqskill / reqlevel) -- guides say "1 point to all
    prerequisites" without naming them.
  * A class leveling table (Icy Veins) is followed below its respec level
    when it leads into the build: the build's main skill is on the table
    (Blizzard Orb rides the Sorceress table, which reaches Blizzard at 24;
    Fire Ball does not -- that table is cold). The bot does not respec, so
    from the respec level on, and for builds off the table from level 2,
    points go to the build's skills in the order the guide maxes them, each
    as soon as the level allows it.
  * Points are counted from the game (hard points per skill), so a point
    spent by hand, a quest reward or a saved point cannot make the plan
    drift.
"""

from __future__ import annotations

from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

from . import build_guides as G
from .skill_tree import SKILLS, SkillInfo, lookup

# Quest skill points by the levels the Icy Veins tables list them at: Den
# of Evil, Radament, Izual x2 in each difficulty.
QUEST_POINT_LEVELS = (4, 15, 23, 23, 31, 36, 40, 40, 55, 60, 65, 65)


def resolve(key: Optional[str]) -> Optional[str]:
    seen = set()
    while key in G.ALIASES and key not in seen:
        seen.add(key)
        key = G.ALIASES[key]
    return key if key in G.BUILDS else None


def guide(key: Optional[str]) -> Optional[dict]:
    k = resolve(key)
    return G.BUILDS.get(k) if k else None


def playstyle(key: Optional[str]) -> dict:
    g = guide(key)
    return dict(g.get("play", {})) if g else {}


def sid(name: str, cls: Optional[int] = None) -> int:
    s = lookup(name, cls)
    if s is None:
        raise KeyError(f"unknown skill {name!r} (class {cls})")
    return s.id


def targets(key: str) -> List[Tuple[int, int]]:
    """(skill id, points) in the guide's max order."""
    g = guide(key)
    if not g:
        return []
    return [(sid(n, g["cls"]), int(p)) for n, p in g["skills"]]


def prereq_closure(ids: Iterable[int]) -> Set[int]:
    out: Set[int] = set()
    todo = list(ids)
    while todo:
        s = todo.pop()
        if s in out:
            continue
        out.add(s)
        todo.extend(SKILLS[s].reqs)
    return out


def build_skills(key: str) -> Set[int]:
    """Every skill the build ends up with a point in."""
    return prereq_closure(s for s, _ in targets(key))


def _table_rows(cls: int) -> List[Tuple[int, Optional[int]]]:
    """(level, skill id or None) for the leveling table below its respec,
    quest rows at the level of the row before them."""
    t = G.LEVELING.get(cls)
    if not t:
        return []
    rows, last = [], 1
    for lv, name in t["rows"]:
        if lv == "q":
            lv = last
        last = lv
        rows.append((lv, sid(name, cls) if name else None))
    return rows


def uses_table(key: str) -> bool:
    """Does the class leveling table lead into this build?"""
    g = guide(key)
    if not g:
        return False
    t = G.LEVELING.get(g["cls"])
    if not t:
        return False
    if resolve(t["target"]) == resolve(key):
        return True
    main = g.get("play", {}).get("packs")
    if not main:
        return False
    on_table = {s for _, s in _table_rows(g["cls"]) if s is not None}
    return sid(main, g["cls"]) in on_table


def respec_level(key: str) -> int:
    g = guide(key)
    t = G.LEVELING.get(g["cls"]) if g else None
    return int(t["respec_level"]) if t and uses_table(key) else 0


def _missing_prereq(s: int, hard: Dict[int, int], level: int
                    ) -> Optional[int]:
    """The first prerequisite of `s` still at 0 points (deepest first), or
    `s` itself; None when something in the chain needs a higher level."""
    info = SKILLS[s]
    if info.reqlevel > level:
        return None
    for r in info.reqs:
        if hard.get(r, 0) <= 0:
            return _missing_prereq(r, hard, level)
    return s


def _next_point(key: str, level: int, hard: Dict[int, int]) -> Optional[int]:
    g = guide(key)
    if not g:
        return None
    if level < respec_level(key):
        want: Dict[int, int] = {}
        behind = False
        for lv, s in _table_rows(g["cls"]):
            if s is None:
                continue
            want[s] = want.get(s, 0) + 1
            if want[s] <= hard.get(s, 0):
                continue
            behind = True
            if lv > level:
                break
            got = _missing_prereq(s, hard, level)
            if got is not None:
                return got
        if behind:
            return None      # the table saves this point for a later row
    for s, n in targets(key):
        if hard.get(s, 0) >= n:
            continue
        got = _missing_prereq(s, hard, level)
        if got is not None:
            return got
    return None


def next_points(key: str, level: int, hard: Dict[int, int], n: int
                ) -> List[int]:
    """The skill ids the next `n` points go to, in order."""
    h = dict(hard)
    out: List[int] = []
    for _ in range(max(0, n)):
        s = _next_point(key, level, h)
        if s is None:
            break
        out.append(s)
        h[s] = h.get(s, 0) + 1
    return out


def schedule(key: str, max_level: int = 99) -> List[Tuple[int, int]]:
    """(level, skill id) for a new character following the build: one point
    a level from 2, quest points at QUEST_POINT_LEVELS, a point held when
    nothing can take it yet."""
    hard: Dict[int, int] = {}
    out: List[Tuple[int, int]] = []
    bank = 0
    quests = list(QUEST_POINT_LEVELS)
    for level in range(2, max_level + 1):
        bank += 1 + sum(1 for q in quests if q == level)
        while bank > 0:
            s = _next_point(key, level, hard)
            if s is None:
                break
            hard[s] = hard.get(s, 0) + 1
            out.append((level, s))
            bank -= 1
    return out


def caps(key: str, level: int) -> Dict[int, int]:
    """The most points the build puts in each skill: its targets, one for
    a prerequisite, and below the respec level the leveling table's own."""
    g = guide(key)
    if not g:
        return {}
    cap: Dict[int, int] = {s: 1 for s in build_skills(key)}
    for s, n in targets(key):
        cap[s] = max(cap.get(s, 0), n)
    if level < respec_level(key):
        for _, s in _table_rows(g["cls"]):
            if s is not None:
                cap[s] = cap.get(s, 0) + 1
    return cap


def off_plan(key: str, hard: Dict[int, int], level: int) -> int:
    """Points the character has in its class skills beyond what the build
    ever puts there (a prerequisite holds 1). Single stray points do not
    count: a point in Warmth or in a leveling skill is common."""
    g = guide(key)
    if not g:
        return 10 ** 6
    cap = caps(key, level)
    extra = 0
    for s, n in hard.items():
        info = SKILLS.get(s)
        if info is None or info.cls != g["cls"] or n <= 1:
            continue
        extra += max(0, n - cap.get(s, 0))
    return extra


def fitting_build(cls: int, hard: Dict[int, int], level: int,
                  prefer: Sequence[str] = ()) -> Optional[str]:
    """The guide build that holds every point the character has (prefer
    the given keys on a tie); None when none does."""
    keys = [k for k, g in G.BUILDS.items() if g["cls"] == cls]
    pref = [resolve(p) for p in prefer if resolve(p) in keys]
    order = pref + [k for k in keys if k not in pref]
    fits = [k for k in order if off_plan(k, hard, level) == 0]
    if not fits:
        return None
    if pref and pref[0] in fits:
        return pref[0]
    # most of the character's points inside the build's own targets
    def overlap(k):
        t = dict(targets(k))
        return sum(min(n, t.get(s, 0)) for s, n in hard.items())
    return max(fits, key=lambda k: (overlap(k), -order.index(k)))


def skill_info(name_or_id) -> Optional[SkillInfo]:
    if isinstance(name_or_id, int):
        return SKILLS.get(name_or_id)
    return lookup(str(name_or_id))


def static_floor(difficulty: int) -> float:
    return G.STATIC_FLOOR[max(0, min(2, int(difficulty)))]
