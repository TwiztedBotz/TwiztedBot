"""
Quest bosses: is the boss of a quest dead yet?  (read-only memory)

A quest like the Countess is finished when she dies, not when the bot has
walked through every room of her level -- it can sweep the rooms while she
is still alive somewhere behind it.  This watches the monster list for the
boss and reports:

    "dead"    her unit is in memory in the death / dead mode
    "alive"   seen, not dead yet
    "unseen"  not in the loaded rooms

Corpses stay in memory while their room is loaded, so a check a few seconds
after the fight still sees the body.

Matching: by monster class (monstats.txt row), and for super uniques also
by the MonsterData type flag (0x02, verified live on Corpsefire 2026-11-15),
because the class alone is shared with ordinary monsters -- the Countess is
a Dark Stalker (corruptrogue3, class 45) like the ones around her.  In her
level she is the only super unique, so a super unique in Tower Cellar 5
counts even if the class id table is off.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Dict, FrozenSet, Optional

from ..logkit import get_logger
from .d2r import UNIT_MONSTER

logger = get_logger("memory.d2r_bosses")

F_SUPER_UNIQUE = 0x02


@dataclass(frozen=True)
class BossSpec:
    name: str
    area: int                       # Levels.txt id where the boss lives
    classes: FrozenSet[int]         # monstats.txt ids
    super_unique: bool = False      # must carry the super unique flag
    any_super_in_area: bool = False  # any super unique in `area` counts


QUEST_BOSSES: Dict[str, BossSpec] = {
    "countess": BossSpec("The Countess", 25, frozenset({45}),
                         super_unique=True, any_super_in_area=True),
    "andariel": BossSpec("Andariel", 37, frozenset({156})),
    "radament": BossSpec("Radament", 49, frozenset({229}),
                         super_unique=True, any_super_in_area=True),
    "summoner": BossSpec("The Summoner", 74, frozenset({250}),
                         super_unique=True, any_super_in_area=True),
    "duriel": BossSpec("Duriel", 73, frozenset({211})),
    "mephisto": BossSpec("Mephisto", 102, frozenset({242})),
    # Izual is no super unique (not in superuniques.txt; monstats 256
    # "izual", boss=1): with the super unique flag required he was never
    # seen, alive or dead (2026-12-14 02:47: killed, no BOSS line at all).
    # Class 256 is only him (Uber Izual is 706).
    "izual": BossSpec("Izual", 105, frozenset({256})),
    "diablo": BossSpec("Diablo", 108, frozenset({243})),
    # Shenk is super unique "Siege Boss" on overseer1 (479); 437 was
    # reanimatedhorde2 (Bonesaw Breaker's class). Dac Farren is a second
    # super unique in the Bloody Foothills, so "any super unique there"
    # would have counted him as Shenk.
    "shenk": BossSpec("Shenk the Overseer", 110, frozenset({479}),
                      super_unique=True),
    "nihlathak": BossSpec("Nihlathak", 124, frozenset({526}),
                          super_unique=True, any_super_in_area=True),
    "baal": BossSpec("Baal", 132, frozenset({544})),
}


@dataclass
class _Seen:
    alive: bool = False
    dead: bool = False
    unit_id: Optional[int] = None
    life_pct: float = 1.0           # when last seen
    x: float = 0.0
    y: float = 0.0


# User, 18:41: "when it killed the countess it looted the area but still
# just aimlessly wondered around the cellar level 5." Live 18:28:52 she
# died during the fight before a town trip (SECURE), where nothing asked
# the watch; when the bot came back her body had been unloaded, so she
# stayed "seen alive" and the level was swept 3 times, twice over. Now the
# fight loops ask too (quest_runner._watch_boss), and a boss last seen
# hurt who is gone from the spot the character stands on counts as dead.
VANISH_RANGE = 30.0                 # world units: well inside loaded rooms
VANISH_LIFE = 0.5                   # last seen at or below half life


class BossWatch:
    """flags(unit_id, addr) -> MonsterData type flags (Tactics.flags)."""

    def __init__(self, reader, flags: Callable[[int, Optional[int]], int]):
        self.r = reader
        self.flags = flags
        self._seen: Dict[str, _Seen] = {}

    def reset(self) -> None:
        """New game: unit ids and corpses are gone."""
        self._seen.clear()

    def _is_boss(self, spec: BossSpec, u, area: Optional[int]) -> bool:
        cls_ok = u.cls in spec.classes
        if not spec.super_unique:
            return cls_ok
        if not cls_ok and not (spec.any_super_in_area and area == spec.area):
            return False
        try:
            fl = int(self.flags(u.id, u.addr) or 0)
        except Exception:
            fl = 0
        return bool(fl & F_SUPER_UNIQUE)

    def check(self, quest: str, area: Optional[int]) -> str:
        spec = QUEST_BOSSES.get(quest)
        if spec is None:
            return "unseen"
        seen = self._seen.setdefault(quest, _Seen())
        if seen.dead:
            return "dead"
        if area != spec.area:
            return "alive" if seen.alive else "unseen"
        try:
            units = self.r.units((UNIT_MONSTER,))
        except Exception:
            units = []
        for u in units:
            if not self._is_boss(spec, u, area):
                continue
            if u.dead or u.stats.get(6, 1) <= 0:
                seen.dead = True
                logger.info("BOSS: %s is dead (unit %d, class %d)",
                            spec.name, u.id, u.cls)
                return "dead"
            if not seen.alive:
                logger.info("BOSS: %s found (unit %d, class %d) at %.0f,%.0f",
                            spec.name, u.id, u.cls, u.x, u.y)
            seen.alive, seen.unit_id = True, u.id
            life, top = u.stats.get(6), u.stats.get(7)
            if life is not None and top:
                seen.life_pct = max(0.0, min(1.0, life / float(top)))
            seen.x, seen.y = u.x, u.y
            return "alive"
        if seen.alive and seen.unit_id is not None \
                and seen.life_pct <= VANISH_LIFE:
            # her unit (body included) is gone from right where she was
            try:
                p = self.r.player()
            except Exception:
                p = None
            if p is not None and ((p.x - seen.x) ** 2 + (p.y - seen.y) ** 2
                                  ) ** 0.5 <= VANISH_RANGE \
                    and not any(u.id == seen.unit_id for u in units):
                seen.dead = True
                logger.info("BOSS: %s is gone from where she was last seen "
                            "at %.0f%% life -- counting her dead", spec.name,
                            seen.life_pct * 100)
                return "dead"
        return "alive" if seen.alive else "unseen"

    def status(self) -> Dict[str, Dict[str, object]]:
        return {k: {"alive": v.alive, "dead": v.dead, "unit": v.unit_id}
                for k, v in self._seen.items()}
