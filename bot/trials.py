"""
Human trials: the same yardstick for the user and the bot.

User, 2026-12-19 19:50 MT: "I want this bot to ultimately be faster and more
accurate than a human"; 20:18 MT: "hell yeah we can run some human trials".
To compare, both have to be measured the same way, from the game itself --
not from the bot's own logs, which only describe what the bot does.

A thread reads the game ten times a second, whoever is playing (the bot
running, or the user while the bot is paused), and splits play into visits:
one stay in one level, from walking in to walking out. A town visit entered
from the field and left to the field is a town trip. For every visit:
  who played it ("you", "bot", or "mixed" when that changed midway),
  seconds, experience gained, teleports (a jump of JUMP units or more
  between two readings), distance covered, NPC menus / trade / stash /
  waypoint panels opened, deaths, and presses (keys and mouse buttons:
  the user's from user_watch, the bot's from InputController).
Each visit of 3 s or more goes to logs/trials.jsonl and one TRIAL line,
which compares it with the other player's median for the same kind of
visit in the same level.

The bookkeeping is in TrialBook (no threads, no game: tests drive it);
TrialRecorder reads the game for it.
"""

from __future__ import annotations

import json
import math
import os
import threading
import time
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Set

from .logkit import get_logger

logger = get_logger("trials")

JUMP = 8.0            # units between two readings: a teleport, not a step
JUMP_MAX_DT = 0.35    # s: readings further apart say nothing about jumps
MIN_VISIT = 3.0       # s: shorter visits (passing through) are not kept
MENUS = ("npc_menu", "trade", "stash", "waypoint")
TOWNS = {1, 40, 75, 103, 109}


@dataclass
class Sample:
    t: float
    who: str                           # "you" or "bot"
    area: Optional[int]
    x: Optional[float] = None
    y: Optional[float] = None
    xp: Optional[int] = None
    life: Optional[int] = None
    ui: Set[str] = field(default_factory=set)   # open panels (MENUS ...)
    user_inputs: int = 0               # running counts
    bot_inputs: int = 0


@dataclass
class Visit:
    area: int
    came_from: Optional[int]
    t0: float
    xp0: Optional[int]
    user0: int
    bot0: int
    who: Set[str] = field(default_factory=set)
    t1: float = 0.0
    xp1: Optional[int] = None
    user1: int = 0
    bot1: int = 0
    jumps: int = 0
    dist: float = 0.0
    menus: int = 0
    deaths: int = 0


def _median(xs: List[float]) -> Optional[float]:
    if not xs:
        return None
    s = sorted(xs)
    n = len(s)
    return s[n // 2] if n % 2 else 0.5 * (s[n // 2 - 1] + s[n // 2])


class TrialBook:
    def __init__(self, names: Optional[Callable[[int], str]] = None):
        self.name = names or (lambda a: f"level {a}")
        self.visit: Optional[Visit] = None
        self.prev: Optional[Sample] = None
        self.secs: Dict[tuple, List[float]] = defaultdict(list)

    @staticmethod
    def kind(rec: dict) -> str:
        if rec["area"] in TOWNS:
            return "town trip" if rec.get("trip") else "town"
        return "level"

    def remember(self, rec: dict) -> None:
        """A finished visit (from this session or trials.jsonl)."""
        if rec.get("who") in ("you", "bot"):
            self.secs[(self.kind(rec), rec["area"], rec["who"])].append(
                float(rec["sec"]))

    def feed(self, s: Sample) -> Optional[dict]:
        """The record of a visit that just ended, else None."""
        prev, self.prev = self.prev, s
        if s.area is None:
            return None
        v = self.visit
        out = None
        if v is not None and s.area != v.area:
            out = self._close(v, s.area)
            v = None
        if v is None:
            self.visit = v = Visit(s.area, out["area"] if out else None,
                                   s.t, s.xp, s.user_inputs, s.bot_inputs)
            prev = None                  # no jump across the change
        v.who.add(s.who)
        v.t1 = s.t
        if s.xp is not None:
            v.xp1 = s.xp
            if v.xp0 is None:
                v.xp0 = s.xp
        v.user1, v.bot1 = s.user_inputs, s.bot_inputs
        if prev is not None and prev.area == s.area:
            if None not in (prev.x, prev.y, s.x, s.y):
                d = math.hypot(s.x - prev.x, s.y - prev.y)
                v.dist += d
                if d >= JUMP and s.t - prev.t <= JUMP_MAX_DT:
                    v.jumps += 1
            v.menus += len((s.ui & set(MENUS)) - (prev.ui & set(MENUS)))
            if (prev.life or 0) > 0 and s.life is not None and s.life <= 0:
                v.deaths += 1
        return out if out is None or out["sec"] >= MIN_VISIT else None

    def _close(self, v: Visit, going_to: int) -> dict:
        who = (next(iter(v.who)) if len(v.who) == 1 else "mixed")
        sec = max(0.0, v.t1 - v.t0)
        xp = (v.xp1 - v.xp0) if (v.xp0 is not None and v.xp1 is not None
                                 ) else None
        rec = {"who": who, "area": v.area, "name": self.name(v.area),
               "sec": round(sec, 1), "xp": xp, "jumps": v.jumps,
               "dist": round(v.dist), "menus": v.menus, "deaths": v.deaths,
               "inputs": (v.user1 - v.user0) if who == "you" else
               (v.bot1 - v.bot0) if who == "bot" else None,
               "came_from": v.came_from, "went_to": going_to,
               "trip": bool(v.area in TOWNS and v.came_from is not None
                            and v.came_from not in TOWNS
                            and going_to not in TOWNS)}
        return rec

    def line(self, rec: dict) -> str:
        """The TRIAL line for a finished visit, with the other player's
        median for the same kind of visit in the same level."""
        kind = self.kind(rec)
        sec = rec["sec"]
        parts = [f"{sec:.1f} s"]
        if kind == "level":
            mins = sec / 60.0
            parts.append(f"{rec['jumps']} teleports"
                         + (f" ({rec['jumps'] / mins:.0f}/min)"
                            if mins >= 0.25 else ""))
            if rec.get("xp"):
                parts.append(f"+{rec['xp']:,} XP"
                             + (f" ({rec['xp'] / mins:,.0f}/min)"
                                if mins >= 0.25 else ""))
        else:
            parts.append(f"{rec['menus']} NPC/stash/waypoint panels")
        if rec.get("inputs") is not None:
            parts.append(f"{rec['inputs']} presses")
        if rec.get("deaths"):
            parts.append(f"{rec['deaths']} death(s)")
        text = (f"TRIAL: {rec['who']} -- {rec['name']} ({kind}): "
                + ", ".join(parts))
        other = {"you": "bot", "bot": "you"}.get(rec["who"])
        if other:
            xs = self.secs.get((kind, rec["area"], other), [])
            med = _median(xs)
            if med is not None:
                faster = med - sec
                subject = "you were" if rec["who"] == "you" else "the bot was"
                text += (f"; {'the bot' if other == 'bot' else 'you'}: "
                         f"{med:.1f} s median over {len(xs)} -- {subject} "
                         f"{abs(faster):.1f} s "
                         f"{'faster' if faster > 0 else 'slower'}")
        return text


class TrialRecorder(threading.Thread):
    """Reads the game for a TrialBook ten times a second while D2R memory
    is attached, whoever is playing. Read-only: it sends no input."""

    EVERY = 0.1

    def __init__(self, engine, path: Optional[str] = None):
        super().__init__(daemon=True, name="trials")
        self.engine = engine
        self.path = path or os.path.join("logs", "trials.jsonl")
        self.stop_flag = threading.Event()
        from .memory.d2r_map import level_name
        self.book = TrialBook(level_name)
        self._maps = None
        self._maps_of = None
        self._ui = None
        self._load()

    def _load(self) -> None:
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                for line in f:
                    try:
                        self.book.remember(json.loads(line))
                    except Exception:
                        continue
        except OSError:
            pass

    def who(self) -> str:
        e = self.engine
        try:
            if e._stop_flag.is_set() or e._pause_flag.is_set():
                return "you"
            if getattr(e, "is_user_control", False):
                return "you"
            name = getattr(getattr(e, "state", None), "name", "")
            return "you" if name in ("IDLE", "STOPPED", "") else "bot"
        except Exception:
            return "you"

    def sample(self) -> Optional[Sample]:
        e = self.engine
        r = getattr(e, "d2r", None)
        if r is None:
            return None
        if self._maps is None or self._maps_of is not r:
            from .memory.d2r_map import MapReader
            from .memory.d2r_ui import UIState
            self._maps, self._maps_of = MapReader(r), r
            self._ui = UIState(r.src, r.module_base)
        p = r.player()
        if p is None:
            return None
        from .memory import d2r_ui
        from .memory.d2r import EXPERIENCE, LIFE
        st = p.stats or {}
        ui: Set[str] = set()
        try:
            raw = self._ui.flags()
            if d2r_ui.UIState._sane(raw):
                ui = {d2r_ui.NAMES[i] for i in d2r_ui.NAMES if raw[i]}
        except Exception:
            pass
        uw = getattr(e, "user_watch", None)
        inp = getattr(e, "input", None)
        return Sample(time.monotonic(), self.who(), self._maps.area(), p.x,
                      p.y, st.get(EXPERIENCE), st.get(LIFE), ui,
                      int(getattr(uw, "count", 0) or 0),
                      int(getattr(inp, "presses", 0) or 0))

    def _keep(self, rec: dict) -> None:
        rec = dict(rec, t=time.strftime("%Y-%m-%d %H:%M:%S"))
        try:
            os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec) + "\n")
        except OSError as exc:
            logger.debug("trials file: %s", exc)
        logger.info(self.book.line(rec))
        self.book.remember(rec)

    def run(self) -> None:
        while not self.stop_flag.is_set():
            try:
                s = self.sample()
                if s is not None:
                    rec = self.book.feed(s)
                    if rec is not None:
                        self._keep(rec)
            except Exception as exc:            # never fatal
                logger.debug("trials tick failed: %s", exc)
            self.stop_flag.wait(self.EVERY)
