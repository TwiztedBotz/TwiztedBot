"""
Proficiency scoreboard: what a session achieved per hour, so every change
to the bot -- learned or hand-written -- can be judged by numbers instead
of impressions (docs/CAMPAIGN_PLAN.md, learning step 1).

Per session: time in the field and in town, experience, kills, fights
(cleared / abandoned, seconds, life lost), deaths, chickens, town trips
(seconds, actions done / failed) and items. The running session is kept
in scoreboard_current.json (rewritten at most every 30 s, so a crash loses
little); a finished session is appended to scoreboard.jsonl and the next
session's report compares itself with it.
"""

from __future__ import annotations

import json
import os
import threading
import time
from dataclasses import asdict, dataclass, field
from typing import Callable, Dict, List, Optional


@dataclass
class Session:
    started: str = ""
    field_sec: float = 0.0
    town_sec: float = 0.0
    xp: int = 0
    xp_unknown_sec: float = 0.0      # field time whose XP could not be read
    kills: int = 0
    fights: int = 0
    fights_cleared: int = 0
    fights_abandoned: int = 0
    fight_sec: float = 0.0
    life_lost_pct: float = 0.0       # summed % of max life lost in fights
    deaths: int = 0
    chickens: int = 0
    town_trips: int = 0
    town_trip_sec: float = 0.0
    town_done: int = 0
    town_failed: int = 0
    items: int = 0
    areas: Dict[str, Dict[str, float]] = field(default_factory=dict)

    # ---- derived -------------------------------------------------------
    @property
    def game_sec(self) -> float:
        return self.field_sec + self.town_sec

    def per_hour(self, n: float) -> Optional[float]:
        h = self.game_sec / 3600.0
        return n / h if h >= 1 / 60 else None      # at least a minute

    def rates(self) -> Dict[str, Optional[float]]:
        known_field = max(0.0, self.field_sec - self.xp_unknown_sec)
        return {
            "xp_per_hour": (self.xp / (known_field / 3600.0)
                            if known_field >= 60 else None),
            "kills_per_hour": self.per_hour(self.kills),
            "deaths_per_hour": self.per_hour(self.deaths),
            "chickens_per_hour": self.per_hour(self.chickens),
            "items_per_hour": self.per_hour(self.items),
            "town_share_pct": (100.0 * self.town_sec / self.game_sec
                               if self.game_sec else None),
            "avg_town_trip_sec": (self.town_trip_sec / self.town_trips
                                  if self.town_trips else None),
            "town_fail_pct": (100.0 * self.town_failed
                              / (self.town_done + self.town_failed)
                              if self.town_done + self.town_failed else None),
            "avg_fight_sec": (self.fight_sec / self.fights
                              if self.fights else None),
            "abandon_pct": (100.0 * self.fights_abandoned / self.fights
                            if self.fights else None),
        }


# rate -> True when higher is better (for the comparison with last time)
HIGHER_BETTER = {"xp_per_hour": True, "kills_per_hour": True,
                 "items_per_hour": True, "deaths_per_hour": False,
                 "chickens_per_hour": False, "town_share_pct": False,
                 "avg_town_trip_sec": False, "town_fail_pct": False,
                 "avg_fight_sec": False, "abandon_pct": False}

LABELS = {"xp_per_hour": "XP/hour", "kills_per_hour": "kills/hour",
          "items_per_hour": "items/hour", "deaths_per_hour": "deaths/hour",
          "chickens_per_hour": "chickens/hour",
          "town_share_pct": "time in town %",
          "avg_town_trip_sec": "town trip s", "town_fail_pct": "town fails %",
          "avg_fight_sec": "fight s", "abandon_pct": "fights abandoned %"}


class Scoreboard:
    SNAPSHOT_EVERY = 30.0

    def __init__(self, folder: str,
                 clock: Callable[[], float] = time.monotonic):
        self.folder = folder
        self.clock = clock
        self._lock = threading.Lock()
        self.s = Session(started=time.strftime("%Y-%m-%d %H:%M:%S"))
        self._snap_at = 0.0
        self.previous: Optional[Session] = self._load_previous()

    # ---- paths ---------------------------------------------------------
    @property
    def history_path(self) -> str:
        return os.path.join(self.folder, "scoreboard.jsonl")

    @property
    def current_path(self) -> str:
        return os.path.join(self.folder, "scoreboard_current.json")

    def _load_previous(self) -> Optional[Session]:
        """The last finished session -- or one a crash left unfinished."""
        last = None
        try:
            if os.path.exists(self.current_path):
                # the session before this one never reached finish()
                with open(self.current_path, "r", encoding="utf-8") as f:
                    orphan = json.load(f)
                self._append(orphan)
                os.remove(self.current_path)
            if os.path.exists(self.history_path):
                with open(self.history_path, "r", encoding="utf-8") as f:
                    for line in f:
                        if line.strip():
                            last = line
            if last:
                d = json.loads(last)
                d = {k: v for k, v in d.items()
                     if k in Session.__dataclass_fields__}
                return Session(**d)
        except Exception:
            return None
        return None

    # ---- feeding -------------------------------------------------------
    def segment(self, seg) -> None:
        """A RunLedger segment closed (one stretch in one area)."""
        with self._lock:
            if seg.town:
                self.s.town_sec += seg.seconds
            else:
                self.s.field_sec += seg.seconds
                if seg.xp is None:
                    self.s.xp_unknown_sec += seg.seconds
                else:
                    self.s.xp += seg.xp
                a = self.s.areas.setdefault(str(seg.area), {
                    "sec": 0.0, "xp": 0.0, "kills": 0.0, "chickens": 0.0})
                a["sec"] += seg.seconds
                a["xp"] += seg.xp or 0
                a["kills"] += seg.kills
                a["chickens"] += 1.0 if seg.chickened else 0.0
            self.s.items += seg.items
        self._maybe_snapshot()

    def fight(self, seconds: float, kills: int, life_lost_pct: float,
              outcome: str) -> None:
        with self._lock:
            self.s.fights += 1
            self.s.kills += max(0, int(kills))
            self.s.fight_sec += max(0.0, float(seconds))
            self.s.life_lost_pct += max(0.0, float(life_lost_pct))
            if outcome == "cleared":
                self.s.fights_cleared += 1
            elif outcome == "abandoned":
                self.s.fights_abandoned += 1
        self._maybe_snapshot()

    def chicken(self, died: bool) -> None:
        with self._lock:
            self.s.chickens += 1
            if died:
                self.s.deaths += 1
        self._maybe_snapshot(force=True)

    def town_trip(self, seconds: float, done: int, failed: int) -> None:
        with self._lock:
            self.s.town_trips += 1
            self.s.town_trip_sec += max(0.0, float(seconds))
            self.s.town_done += max(0, int(done))
            self.s.town_failed += max(0, int(failed))
        self._maybe_snapshot()

    # ---- persistence ---------------------------------------------------
    def _append(self, d: dict) -> None:
        os.makedirs(self.folder, exist_ok=True)
        with open(self.history_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(d) + "\n")

    def _maybe_snapshot(self, force: bool = False) -> None:
        now = self.clock()
        if not force and now - self._snap_at < self.SNAPSHOT_EVERY:
            return
        self._snap_at = now
        try:
            os.makedirs(self.folder, exist_ok=True)
            with self._lock:
                d = asdict(self.s)
            tmp = self.current_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(d, f)
            os.replace(tmp, self.current_path)
        except Exception:
            pass

    def finish(self) -> None:
        """End of the session: append it to the history (only if anything
        was played) and start a fresh one."""
        with self._lock:
            d = asdict(self.s)
            played = self.s.game_sec >= 60 or self.s.fights > 0
            done = self.s
            self.s = Session(started=time.strftime("%Y-%m-%d %H:%M:%S"))
        try:
            if played:
                self._append(d)
                self.previous = done
            if os.path.exists(self.current_path):
                os.remove(self.current_path)
        except Exception:
            pass

    # ---- reading -------------------------------------------------------
    def report(self) -> List[str]:
        with self._lock:
            s = Session(**asdict(self.s))
        r = s.rates()
        prev = self.previous.rates() if self.previous is not None else {}
        lines = [f"Session since {s.started}: {s.game_sec / 60:.0f} min in "
                 f"game ({s.field_sec / 60:.0f} field, {s.town_sec / 60:.0f} "
                 f"town), {s.fights} fights, {s.kills} kills, {s.deaths} "
                 f"deaths, {s.chickens} chickens"]
        for k, label in LABELS.items():
            v = r.get(k)
            if v is None:
                continue
            line = f"  {label:<20s} {v:10.1f}"
            pv = prev.get(k)
            if pv is not None and pv > 0:
                change = 100.0 * (v - pv) / pv
                better = (change > 0) == HIGHER_BETTER[k]
                if abs(change) >= 5:
                    line += (f"   {change:+.0f}% vs last session "
                             f"({'better' if better else 'worse'})")
            lines.append(line)
        if s.xp_unknown_sec > 60:
            lines.append(f"  (XP unreadable for {s.xp_unknown_sec / 60:.0f} "
                         "min of field time -- left out, not guessed)")
        return lines
