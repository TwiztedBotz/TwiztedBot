"""
Progress watchdog: notices when the bot has stopped getting anywhere.

2026-12-19 21:27-21:53 ET, River of Flame: the quest log stood open over
the left half of the screen. Teleports moved her on 5-8 of 20 casts, then
she walked back and forth over 7 units, and 36 farming runs in a row ended
"OK" with 0 XP, 0 kills and 0 items -- 25 minutes before anyone looked. The
farm rule that starts a new game after too few kills (fsm._farm_too_slow)
did not apply: the objective was the Hellforge quest, not a farm. User,
20:18 MT: "lets build the watchdog".

What counts as progress (any one resets the clock):
  experience gained, an item picked up, gold changed (selling, buying,
  repairing, picking gold up), a room visited for the first time, a hostile
  monster near her losing life, or an area she has not been in for
  AREA_FRESH seconds.
Walking about does not count: she walked all the 25 minutes.

What it does, with no progress while the bot runs in a game:
  DIAGNOSE_AFTER s: one WATCHDOG line with what it can see (where she is,
    how far she has moved, the panels open, the objective, the last nav
    goal) and a screenshot in logs/.
  RESTART_AFTER s: a new game (the bot's own rejoin, as after a farm level
    is emptied); without auto_new_game, or after MAX_RESTARTS restarts with
    no experience or item in between, it pauses instead.
Paused, stopped, at the menu or under the user's control: the clock is
reset. The thresholds are in dist/tuning.json ("watchdog.*").

The decisions are in ProgressWatch (no threads, no game: tests drive it);
WatchdogThread samples the engine once a second.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Callable, Dict, Optional

from .logkit import get_logger

logger = get_logger("watchdog")


@dataclass
class Snap:
    """What the watchdog sees at one moment. None: could not be read."""
    t: float
    active: bool                       # the bot is running in a game
    area: Optional[int] = None
    x: Optional[float] = None
    y: Optional[float] = None
    xp: Optional[int] = None
    gold: Optional[int] = None         # in the bag and the stash
    items: Optional[int] = None        # items picked up so far
    rooms: Optional[int] = None        # rooms visited, all levels
    foe_life: Optional[int] = None     # summed life of hostiles near her
    objective: Optional[str] = None    # the bot's current objective text


class ProgressWatch:
    DIAGNOSE_AFTER = 90.0
    RESTART_AFTER = 240.0
    AREA_FRESH = 300.0
    MAX_RESTARTS = 2

    def __init__(self, tuning_get: Optional[Callable] = None):
        self._get = tuning_get or (lambda k, d: d)
        self.prev: Optional[Snap] = None
        self.since: Optional[float] = None      # last progress (or start)
        self.last_kind = "start"
        self.stage = 0
        self.restarts = 0                       # in a row, no XP/item between
        self.area_seen: Dict[int, float] = {}
        self.box = None                         # (x0, y0, x1, y1) since then
        self.box_area = None                    # ... in this level only
        self.objectives: Dict[str, int] = {}    # objective text -> samples
                                                # since the last progress

    def _limit(self, name: str, default: float) -> float:
        try:
            return float(self._get(f"watchdog.{name}", default))
        except Exception:
            return default

    def reset(self) -> None:
        """Not watching (paused, at the menu ...): start over next time."""
        self.prev = None
        self.since = None
        self.stage = 0
        self.box = None
        self.box_area = None
        self.objectives.clear()

    def _progress(self, a: Snap, b: Snap) -> Optional[str]:
        def up(x, y):
            return x is not None and y is not None and y > x
        if up(a.xp, b.xp):
            return "experience"
        if up(a.items, b.items):
            return "item picked up"
        if a.gold is not None and b.gold is not None and a.gold != b.gold:
            return "gold"
        if up(a.rooms, b.rooms):
            return "new room"
        if (a.foe_life is not None and b.foe_life is not None
                and b.foe_life < a.foe_life):
            return "monster hurt"
        if b.area is not None and b.area != a.area:
            seen = self.area_seen.get(b.area)
            if seen is None or b.t - seen >= self._limit(
                    "area_fresh_sec", self.AREA_FRESH):
                return "new area"
        return None

    def observe(self, s: Snap) -> Optional[str]:
        """None, "diagnose", "restart" or "pause"."""
        if not s.active:
            self.reset()
            return None
        prev = self.prev
        self.prev = s
        if prev is None or self.since is None:
            self.since = s.t
            self.stage = 0
            self.box = None
            self.box_area = None
            self.objectives.clear()
            self._note(s)
            return None
        kind = self._progress(prev, s)
        self._note(s)
        if kind is not None:
            self.since = s.t
            self.last_kind = kind
            self.stage = 0
            self.box = None
            self.box_area = None
            self.objectives.clear()
            if kind in ("experience", "item picked up"):
                self.restarts = 0
            self._note(s)
            return None
        quiet = s.t - self.since
        if self.stage == 0 and quiet >= self._limit(
                "diagnose_after_sec", self.DIAGNOSE_AFTER):
            self.stage = 1
            return "diagnose"
        if self.stage == 1 and quiet >= self._limit(
                "restart_after_sec", self.RESTART_AFTER):
            self.stage = 2
            self.restarts += 1
            if self.restarts > int(self._limit("max_restarts",
                                               self.MAX_RESTARTS)):
                return "pause"
            return "restart"
        return None

    def _note(self, s: Snap) -> None:
        if s.area is not None:
            self.area_seen[s.area] = s.t
            if s.area != self.box_area:
                # coordinates are per level: a box across two levels said
                # "stayed within 2371 units" in an 80-unit town (2026-12-20)
                self.box_area = s.area
                self.box = None
        if s.x is not None and s.y is not None:
            if self.box is None:
                self.box = (s.x, s.y, s.x, s.y)
            else:
                x0, y0, x1, y1 = self.box
                self.box = (min(x0, s.x), min(y0, s.y),
                            max(x1, s.x), max(y1, s.y))
        if s.objective:
            self.objectives[s.objective] = \
                self.objectives.get(s.objective, 0) + 1

    def quiet_for(self, now: float) -> float:
        return 0.0 if self.since is None else now - self.since

    REPEAT_SAMPLES = 10

    def repeated_objective(self) -> Optional[tuple]:
        """(objective text, samples) of the objective that took most of the
        time since the last progress, when it is at least REPEAT_SAMPLES
        samples -- the planner asking for the same thing over and over."""
        if not self.objectives:
            return None
        text, n = max(self.objectives.items(), key=lambda kv: kv[1])
        return (text, n) if n >= self.REPEAT_SAMPLES else None

    def moved_within(self) -> Optional[float]:
        """The longer side of the box she stayed in since the last
        progress (in the level she is in now)."""
        if self.box is None:
            return None
        x0, y0, x1, y1 = self.box
        return max(x1 - x0, y1 - y0)


class WatchdogThread(threading.Thread):
    """Samples the engine once a second and hands the decisions back.

    snap():          -> Snap
    on_diagnose(w):  log/screenshot (called on this thread; read-only)
    on_restart(w, pause_instead):  ask the bot thread for a new game or a
                     pause (it must not send input from here)."""

    EVERY = 1.0

    def __init__(self, snap: Callable[[], Snap],
                 on_diagnose: Callable[["ProgressWatch"], None],
                 on_restart: Callable[["ProgressWatch", bool], None],
                 running: Callable[[], bool],
                 watch: Optional[ProgressWatch] = None):
        super().__init__(daemon=True, name="watchdog")
        self.snap = snap
        self.on_diagnose = on_diagnose
        self.on_restart = on_restart
        self.running = running
        self.watch = watch or ProgressWatch()
        self.stop_flag = threading.Event()

    def run(self) -> None:
        while not self.stop_flag.is_set() and self.running():
            try:
                act = self.watch.observe(self.snap())
                if act == "diagnose":
                    self.on_diagnose(self.watch)
                elif act in ("restart", "pause"):
                    self.on_restart(self.watch, act == "pause")
            except Exception as exc:          # never fatal
                logger.debug("watchdog tick failed: %s", exc)
            self.stop_flag.wait(self.EVERY)
