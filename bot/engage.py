"""
Fight or skip: a decision per group of monsters, the way a player makes it.

User, 2026-12-13 21:24: "change up the quest script in general to be more
natural ... so it attacks when necessary and skips when necessary. Uses
logic and reason." And 21:26: "That really comes down to what the next goal
is ... a level up or a quest? And how difficult the enemies will be in the
next area we want to reach."

Before this, a scripted quest skipped every fight that was not right on top
of the character (Spider Forest, 21:14: 0 kills in 43 s while the Jade
Figurine only drops from a unique killed), and farming fought everything.

The questions, in order; the first that answers decides:

  1. Does the goal need it?    the stage's kill (a unique for the figurine,
                               the council, a seal boss, a wave, the boss)
  2. Is it in the way?         on the path being walked, or by the goal
                               (an immune pack in the way is teleported past)
  3. Is it after us?           close and closing in
  4. Can it be hurt?           immune to the character's element: skip
  5. Is it safe to take on?    life, mana, potions, elites well above us
  6. Is it worth it?           a level-up goal: experience (monsters more
                               than 5 levels below give little); a quest goal:
                               only while the goal's area is above the
                               character's level, near the route
  7. Otherwise                 skip

Pure functions over plain data (Group, Situation), so every rule is tested
without a game (tests/test_engage.py). quest_runner builds the data from
memory and marks skipped monsters "left alone" for a few seconds in the
tactics module, so the fight code only goes after the groups chosen here.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Dict, FrozenSet, Iterable, List, Optional, Sequence, Tuple

FIGHT, SKIP = "fight", "skip"

GROUP_RADIUS = 12.0      # world units: monsters this close are one group
ROUTE_RANGE = 10.0       # from a point of the path being walked
GOAL_RANGE = 15.0        # from the goal (object, entrance, boss)
CHASE_RANGE = 20.0       # close enough that walking on means being followed
ON_TOP = 7.0             # already hitting us: always "after us"
DETOUR = 30.0            # optional fights only this near
XP_FLOOR = 5             # monsters more than this many levels below: little XP
LOW_HP = 40.0            # % life: no optional fights below
LOW_MANA = 20.0          # % mana with no mana potion left: none either
ELITE_GAP = 3            # elites this many levels above us: optional = no
BIG_PACK = 6             # this many with the area above us: optional = no


@dataclass
class Group:
    """Monsters standing together (world units)."""
    ids: Tuple[int, ...]
    classes: Tuple[int, ...]
    x: float
    y: float
    dist: float                      # nearest member to the character
    elites: int = 0                  # unique / champion / super unique
    approaching: bool = False
    immune: bool = False             # every member immune to our element
    on_route: bool = False
    near_goal: bool = False

    @property
    def size(self) -> int:
        return len(self.ids)


@dataclass
class Situation:
    goal: str                        # "level" | "farm" | "transit" |
                                     # "quest" | "boss" | "town" ("farm":
                                     # in the user's own farm area --
                                     # everything is fought; "transit": on
                                     # the way there -- only what is in the
                                     # way, after us or needed)
    level: int                       # the character's
    here_level: Optional[int] = None   # monster level of this area
    dest_level: Optional[int] = None   # ... of the goal's area
    hp_pct: float = 100.0
    mana_pct: float = 100.0
    hp_pots: int = 99
    mp_pots: int = 99
    teleport: bool = False
    element: str = ""
    need: str = ""                   # "" | "all" | "elites"
    need_classes: FrozenSet[int] = field(default_factory=frozenset)

    @property
    def here_gap(self) -> int:
        return (self.here_level - self.level) if self.here_level else 0

    @property
    def dest_gap(self) -> int:
        top = max(self.here_level or 0, self.dest_level or 0)
        return (top - self.level) if top else 0


def _risk(g: Group, s: Situation) -> Optional[str]:
    """Why an optional fight is not safe now, or None."""
    if s.hp_pct < LOW_HP:
        return f"life {s.hp_pct:.0f}%"
    if s.mana_pct < LOW_MANA and s.mp_pots <= 0:
        return f"mana {s.mana_pct:.0f}% and no mana potion"
    if s.hp_pots <= 0 and s.here_gap >= 0:
        return "no healing potion"
    if g.elites and s.here_gap >= ELITE_GAP:
        return (f"elite pack, the area is {s.here_gap} levels above "
                f"level {s.level}")
    if g.size >= BIG_PACK and s.here_gap >= ELITE_GAP:
        return f"{g.size} monsters, the area is {s.here_gap} levels above"
    return None


def _needed(g: Group, s: Situation) -> bool:
    if s.need == "all":
        return True
    if s.need == "elites" and g.elites:
        return True
    return bool(s.need_classes and set(g.classes) & s.need_classes)


def decide(g: Group, s: Situation) -> Tuple[str, str]:
    """(FIGHT or SKIP, the reason in a few words)."""
    if _needed(g, s):
        return FIGHT, "the goal needs it"
    if g.on_route or g.near_goal:
        if g.immune and s.teleport:
            return SKIP, f"in the way but immune to {s.element or 'us'}: " \
                         "teleporting past"
        return FIGHT, "in the way" if g.on_route else "by the goal"
    chasing = g.dist <= ON_TOP or (g.approaching and g.dist <= CHASE_RANGE)
    risk = _risk(g, s)
    if chasing:
        if g.immune:
            return SKIP, (f"coming at us but immune to "
                          f"{s.element or 'our element'}: moving on")
        if risk and s.teleport and g.dist > ON_TOP:
            return SKIP, f"coming at us, but {risk}: teleporting away"
        return FIGHT, "coming at us"
    if g.immune:
        return SKIP, f"immune to {s.element or 'our element'}"
    if risk:
        return SKIP, risk
    if s.goal == "farm":
        return FIGHT, "farming here (your farm area)"
    if s.goal == "transit":
        # 2026-12-18 21:57-22:08 ET: the farm goal fought every pack
        # in the Black Marsh on the way to the Countess -- 11 minutes, two
        # town trips for mana, and no step toward the tower
        return SKIP, "on the way to the farm area"
    mlvl = s.here_level
    if mlvl is not None and mlvl < s.level - XP_FLOOR:
        return SKIP, (f"level {mlvl} monsters give little experience at "
                      f"{s.level}")
    if s.goal == "level":
        return FIGHT, "experience (levelling)"
    if g.dist > DETOUR:
        return SKIP, "off the route"
    if s.dest_gap >= 1:
        return FIGHT, (f"experience on the way (the goal's area is "
                       f"{s.dest_gap} level{'s' if s.dest_gap > 1 else ''} "
                       "above)")
    if g.elites:
        return FIGHT, "an elite near the route (loot)"
    return SKIP, "not needed, not in the way"


# ---- building groups -----------------------------------------------------

def _near_path(x: float, y: float, path: Sequence[Tuple[float, float]],
               r: float) -> bool:
    return any(math.hypot(px - x, py - y) <= r for px, py in path)


def group_units(units: Iterable, player: Tuple[float, float],
                path: Sequence[Tuple[float, float]] = (),
                goal: Optional[Tuple[float, float]] = None,
                elite_of=None, immune_of=None,
                closing: Optional[Dict[int, bool]] = None) -> List[Group]:
    """units: anything with .unit_id, .type_id and .world (x, y) (the
    targeting Targets). elite_of(unit_id) / immune_of(unit_id) -> bool."""
    pts = []
    for u in units:
        w = getattr(u, "world", None)
        if not w:
            continue
        pts.append((u, float(w[0]), float(w[1])))
    groups: List[List[tuple]] = []
    for item in pts:
        _u, x, y = item
        home = next((g for g in groups if any(
            math.hypot(x - ox, y - oy) <= GROUP_RADIUS
            for _o, ox, oy in g)), None)
        if home is None:
            groups.append([item])
        else:
            home.append(item)
    out = []
    px, py = player
    for g in groups:
        ids = tuple(int(u.unit_id) for u, _x, _y in g)
        cx = sum(x for _u, x, _y in g) / len(g)
        cy = sum(y for _u, _x, y in g) / len(g)
        near = min(math.hypot(x - px, y - py) for _u, x, y in g)
        elites = sum(1 for u, _x, _y in g
                     if elite_of is not None and elite_of(u.unit_id))
        immune = bool(immune_of is not None
                      and all(immune_of(u.unit_id) for u, _x, _y in g))
        route = bool(path) and any(_near_path(x, y, path, ROUTE_RANGE)
                                   for _u, x, y in g)
        by_goal = goal is not None and any(
            math.hypot(x - goal[0], y - goal[1]) <= GOAL_RANGE
            for _u, x, y in g)
        approaching = bool(closing) and any(closing.get(i) for i in ids)
        out.append(Group(ids, tuple(int(getattr(u, "type_id", -1))
                                    for u, _x, _y in g),
                         cx, cy, near, elites, approaching, immune, route,
                         by_goal))
    out.sort(key=lambda g: g.dist)
    return out


class Closing:
    """Which monsters are getting closer: distance per unit id over the
    last scans (a pack running at us, not one standing still)."""

    def __init__(self, window: float = 1.5, step: float = 3.0):
        self.window = window
        self.step = step
        self._seen: Dict[int, List[Tuple[float, float]]] = {}

    def update(self, now: float, dists: Dict[int, float]) -> Dict[int, bool]:
        out = {}
        for uid, d in dists.items():
            hist = [(t, v) for t, v in self._seen.get(uid, [])
                    if now - t <= self.window]
            out[uid] = bool(hist) and hist[0][1] - d >= self.step
            hist.append((now, d))
            self._seen[uid] = hist
        for uid in list(self._seen):
            if uid not in dists:
                del self._seen[uid]
        return out
