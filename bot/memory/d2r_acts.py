"""
Travel from one act to the next (Phase 3 of docs/CAMPAIGN_PLAN.md).

A new character cannot waypoint into an act it has never been to: the first
trip goes the way a player goes --

  Act 1 -> 2   Warriv in the Rogue Encampment, "go east"   (after Andariel)
  Act 2 -> 3   Meshif at the Lut Gholein docks             (after Duriel)
  Act 3 -> 4   the red portal (object 342) in Durance of Hate 3
  Act 4 -> 5   Tyrael in the Pandemonium Fortress, "travel to harrogath"
               (after Diablo)

Arriving, the bot activates the new town's waypoint so later trips use it.
Before a quest boss is dead the NPC simply does not offer the option; the
menu is read from memory (d2r_npc_menu.py), so that is reported, not
guessed.

All verified live on NovaSorc, 2026-11-22: Warriv "go east", Meshif
"sail east", Tyrael "travel to harrogath" (menus read from memory) and the
Durance of Hate 3 red portal = object class 342 (matched on screen). Each tolerates the likely
wordings and logs what the game actually offered when it does not match.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Callable, Dict, FrozenSet, Optional, Tuple

from ..logkit import get_logger
from .d2r_map import TOWNS, act_of, level_name

logger = get_logger("memory.d2r_acts")

TOWN_OF_ACT: Dict[int, int] = {1: 1, 2: 40, 3: 75, 4: 103, 5: 109}


@dataclass(frozen=True)
class Transition:
    at: int                                  # level where the exit is
    npc: str = ""                            # MemTown.NPCS key
    keys: Tuple[str, ...] = ()               # menu option, by name
    portal: FrozenSet[int] = field(default_factory=frozenset)  # object classes


TRANSITIONS: Dict[int, Transition] = {
    1: Transition(at=1, npc="warriv", keys=("go east",)),
    # verified live 2026-11-22: talk / sail east / cancel
    2: Transition(at=40, npc="meshif", keys=("sail east",)),
    # verified live 2026-11-22: object 342 is the red portal by Mephisto's
    # platform (341 is the pillar beside it)
    3: Transition(at=102, portal=frozenset({342})),
    # verified live 2026-11-22: talk / travel to harrogath / cancel
    4: Transition(at=103, npc="tyrael", keys=("travel to harrogath",)),
}

RETRY_SEC = 120.0          # after the NPC refused (boss alive), wait this


class ActTravel:
    """town: MemTown (select_option, walk_to, _nearest, _click_world,
    close_panels, wait_until). objects: MemObjects (find, enter) for the
    portal. wp_known: () -> set of active waypoint levels, from memory.
    on_waypoint_active: (level) -> None, told about the new town waypoint."""

    def __init__(self, nav, town, objects=None,
                 wp_known: Optional[Callable[[], Optional[set]]] = None,
                 on_waypoint_active: Optional[Callable[[int], None]] = None,
                 clock: Callable[[], float] = time.monotonic):
        self.nav = nav
        self.town = town
        self.objects = objects
        self.wp_known = wp_known
        self.on_waypoint_active = on_waypoint_active
        self.clock = clock
        self._refused_until: Dict[int, float] = {}

    # ---- when is an act change needed -----------------------------------
    def _known(self) -> set:
        try:
            return set(self.wp_known() or ()) if self.wp_known else set()
        except Exception:
            return set()

    def needed(self, here: int, target: int) -> Optional[int]:
        """The act to leave, or None when no act change is needed (same or
        earlier act, or a waypoint into the target act is already active)."""
        a, b = act_of(here), act_of(target)
        if a is None or b is None or b <= a:
            return None
        from .d2r_waypoints import LEVEL_ACT
        if any(LEVEL_ACT.get(w) == b for w in self._known()):
            return None                      # the waypoint menu gets there
        if self.clock() < self._refused_until.get(a, 0.0):
            return None
        return a if a in TRANSITIONS else None

    def redirect(self, here: int, target: int) -> int:
        """Where to walk instead of `target`: the level holding this act's
        exit while an act change is needed, else `target` unchanged."""
        a = self.needed(here, target)
        return TRANSITIONS[a].at if a is not None else target

    # ---- doing it --------------------------------------------------------
    def step(self, here: int, target: int):
        """At the exit's level: take it and return a NavResult. Anywhere
        else: None (the caller walks toward redirect())."""
        a = self.needed(here, target)
        if a is None or here != TRANSITIONS[a].at:
            return None
        t = TRANSITIONS[a]
        dest = TOWN_OF_ACT[a + 1]
        from .d2r_nav import NavResult
        if t.npc:
            logger.info("ACT: leaving act %d -- %s, '%s'", a, t.npc,
                        t.keys[0])
            if not self.town.select_option(t.npc, *t.keys):
                self._refused_until[a] = self.clock() + RETRY_SEC
                logger.warning("ACT: %s did not offer %s -- is the act boss "
                               "dead? Not asking again for %.0f s", t.npc,
                               "/".join(t.keys), RETRY_SEC)
                return NavResult("blocked", detail=f"{t.npc} has no "
                                                   f"'{t.keys[0]}'")
        else:
            res = self._portal_step(t, dest)
            if res is not None:
                return res
            if self.nav.area() == t.at:
                return None              # not loaded yet: keep exploring
        if not self.arrive(dest):
            return NavResult("blocked", detail=f"did not arrive in "
                                               f"{level_name(dest)}")
        logger.info("ACT: arrived in %s (act %d)", level_name(dest), a + 1)
        self.activate_town_waypoint(dest)
        return NavResult("moved", True, detail=f"act {a + 1}")

    # ---- the act cinematic ----------------------------------------------
    # Leaving an act plays a cinematic that is skipped by HOLDING a key, not
    # tapping it. Space first: in game it only closes panels, so holding it
    # when no cinematic plays (or over a loaded town) is harmless. Esc only
    # after two Space holds did not get us there; if that opened the ESC
    # menu, it is closed again on arrival.
    SKIP_KEYS = ("space", "space", "esc")
    SKIP_START = 1.5         # seconds before the first hold
    SKIP_HOLD = 3.0          # seconds the key is held each time
    ARRIVE_SEC = 300.0       # an unskipped cinematic runs a few minutes

    def _hold(self, key: str) -> None:
        inp = self.town.input
        inp.hold_key(key)
        try:
            getattr(self.town, "sleep", time.sleep)(self.SKIP_HOLD)
        finally:
            inp.release_key(key)

    def arrive(self, dest: int) -> bool:
        """Wait for `dest` (the new act's town), holding a key to skip the
        act cinematic. One hold always happens, since the town can read as
        loaded while the cinematic still plays over it."""
        arrived = lambda: self.nav.area() == dest     # noqa: E731
        if getattr(self.town, "input", None) is None:
            return self.town.wait_until(arrived, 15.0, 0.25)
        interrupted = getattr(self.town, "interrupted", lambda: False)
        tries = int(self.ARRIVE_SEC / (self.SKIP_HOLD + 3.0)) + 1
        used_esc = False
        # let the cinematic start: a key already down when it begins may
        # not count as a press
        getattr(self.town, "sleep", time.sleep)(self.SKIP_START)
        for i in range(tries):
            if interrupted():
                return False
            # space, space, esc, then space and esc in turn
            key = (self.SKIP_KEYS[i] if i < len(self.SKIP_KEYS)
                   else ("space", "esc")[i % 2])
            if i == 0:
                logger.info("ACT: holding %s to skip the act cinematic", key)
            elif key == "esc" and not used_esc:
                logger.info("ACT: still not in %s -- holding esc",
                            level_name(dest))
            used_esc |= key == "esc"
            self._hold(key)
            if self.town.wait_until(arrived, 3.0, 0.25):
                break
        else:
            return False
        if used_esc:
            self._close_esc_menu()
        return True

    def _close_esc_menu(self) -> None:
        try:
            if self.town.panels().get("esc_menu"):
                logger.info("ACT: closing the ESC menu the skip opened")
                self.town.input.press_key("esc")
        except Exception:
            pass

    PORTAL_REACH = 12.0

    def _portal_step(self, t: Transition, dest: int):
        """NavResult while walking to the portal or when entering failed;
        None when it is not loaded yet (keep exploring) or once entered."""
        from .d2r_nav import NavResult
        if self.objects is None:
            return NavResult("blocked", detail="no object reader")
        found = self.objects.find(t.portal)
        if not found:
            if not getattr(self, "_portal_logged", False):
                # TODO verify live: show what IS here so the class is known
                self._portal_logged = True
                try:
                    seen = sorted({o.cls for o in
                                   self.objects.find(range(1, 800))})
                except Exception:
                    seen = []
                logger.warning("ACT: act portal (classes %s) not loaded yet; "
                               "objects here: %s", sorted(t.portal), seen[:40])
            return None
        o = found[0]
        p = self.nav.r.player()
        if p is not None and ((o.x - p.x) ** 2 + (o.y - p.y) ** 2) \
                > self.PORTAL_REACH ** 2:
            return self.nav.move_toward((o.x, o.y), why="to the act portal")
        # left Durance of Hate 3: the act cinematic may hide the new town
        # for a while (area unreadable), so arrive() waits for it
        if self.objects.enter(o, lambda: self.nav.area() != t.at):
            return None
        return NavResult("blocked", detail="the act portal did not take us")

    def activate_town_waypoint(self, town: int) -> bool:
        """Click the town's waypoint once so it is active for later trips;
        confirmed from the game's waypoint record."""
        if town in self._known():
            return True
        from .d2r import UNIT_OBJECT
        from .d2r_objects import WAYPOINTS
        if not self.town.walk_to(UNIT_OBJECT, set(WAYPOINTS), near=6.0,
                                 timeout=25.0):
            logger.warning("ACT: could not reach the %s waypoint",
                           level_name(town))
            return False
        for up in (22, 40, 10):
            u, _p = self.town._nearest(UNIT_OBJECT, set(WAYPOINTS))
            if u is None:
                return False
            self.town._click_world(u.x, u.y, up=up)
            if self.town.wait_until(lambda: town in self._known(), 3.0, 0.2):
                self.town.close_panels()
                logger.info("ACT: %s waypoint activated", level_name(town))
                if callable(self.on_waypoint_active):
                    try:
                        self.on_waypoint_active(town)
                    except Exception:
                        pass
                return True
        self.town.close_panels()
        logger.warning("ACT: the %s waypoint did not activate",
                       level_name(town))
        return False
