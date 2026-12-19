"""
The world, read in the background: monsters, items on the ground and
objects kept fresh by a thread of their own, so the bot's decisions use the
latest reading instead of stopping for memory reads.

User, 2026-12-19 05:40 MT: "it cleared a mob, once the mob was dead it kind
of just stood there not looting or moving ... Why not read the loot
continuously while killing the mob and same with map and enemies".

PROFILE of the bot thread that morning (07:49-07:50 ET): 42-45% of its time
was spent waiting in ProcessHandle.read, most of it reading units -- the
rooms' unit lists (7-9%), the units' stats (about 15%) and their positions
(4%). D2RReader.units() already shares one reading between the callers of
one game frame (UNITS_TTL); the first caller of every frame still waited
for it.

This thread keeps that cache warm. units() notes which readings are asked
for (types, with or without stats); every PERIOD the thread re-reads each
one asked for in the last WANTED_FOR seconds and puts it in the cache. While
the thread runs, units() takes a reading up to D2RReader.WORLD_MAX_AGE old
(a few game frames) before it reads for itself. Anything clicked is still
checked against memory afterwards (an item gone from the ground, a monster
dead), as before.

ReadProcessMemory runs without Python's lock, so the waiting for memory
overlaps the bot's own work; turning the bytes into units still takes
Python time on this thread.
"""

from __future__ import annotations

import threading
import time
from typing import Dict, List, Optional, Tuple

from ..logkit import get_logger

logger = get_logger("memory.world")

Key = Tuple[Tuple[int, ...], bool]


class WorldReader(threading.Thread):
    PERIOD = 0.03            # s between refreshes (the game runs 25 frames/s)
    WANTED_FOR = 2.0         # s: a reading nobody asked for since stops
    IDLE_WAIT = 0.1          # s: nothing wanted / not in a game
    REPORT_EVERY = 60.0      # s: one WORLD line in the log

    def __init__(self, reader, period: Optional[float] = None,
                 clock=time.monotonic):
        super().__init__(name="world", daemon=True)
        self.r = reader
        self.period = float(period or self.PERIOD)
        self.clock = clock
        self._halt = threading.Event()
        self.refreshes = 0
        self.read_sec = 0.0
        self.errors = 0
        self._report_at = clock() + self.REPORT_EVERY
        self._keys_seen: Dict[Key, int] = {}

    # ---- control -----------------------------------------------------------
    def stop(self) -> None:
        self._halt.set()

    @property
    def stopped(self) -> bool:
        return self._halt.is_set()

    # ---- one round ---------------------------------------------------------
    def wanted(self, now: float) -> List[Key]:
        """The readings asked for recently. A reading with stats serves the
        same types without, so the one without is not read as well."""
        asked = dict(getattr(self.r, "_units_wanted", {}) or {})
        keys = [k for k, at in asked.items() if now - at < self.WANTED_FOR]
        return [k for k in keys if k[1] or (k[0], True) not in keys]

    def refresh(self) -> int:
        """Read every wanted reading once into the reader's cache. Returns
        how many were read."""
        now = self.clock()
        keys = self.wanted(now)
        cache = self.r.__dict__.setdefault("_units_cache", {})
        done = 0
        for key in keys:
            if self._halt.is_set():
                break
            t0 = self.clock()
            try:
                out = self.r._units_read(key[0], key[1])
            except Exception as exc:
                self.errors += 1
                logger.debug("WORLD: reading %s failed: %s", key, exc)
                continue
            t1 = self.clock()
            # stamped with the time the reading STARTED: its oldest part
            cache[key] = (t0, out)
            self.read_sec += t1 - t0
            self._keys_seen[key] = self._keys_seen.get(key, 0) + 1
            done += 1
        if done:
            self.refreshes += 1
        return done

    def summary(self, window: float) -> str:
        n = max(1, self.refreshes)
        names = {1: "monsters", 2: "objects", 4: "items", 0: "players"}
        what = ", ".join(
            "+".join(names.get(t, str(t)) for t in k[0])
            + (" with stats" if k[1] else "")
            for k in sorted(self._keys_seen, key=str))
        return (f"WORLD: {self.refreshes / max(window, 1e-6):.0f} refreshes/s"
                f", {1000.0 * self.read_sec / n:.0f} ms of reading each"
                f" ({what or 'nothing asked for'}), {self.errors} errors")

    def run(self) -> None:
        self.r.world_live = True
        start = self.clock()
        try:
            while not self._halt.is_set():
                t0 = self.clock()
                done = self.refresh()
                if t0 >= self._report_at:
                    logger.info(self.summary(t0 - start))
                    start, self.refreshes, self.read_sec = t0, 0, 0.0
                    self._keys_seen.clear()
                    self._report_at = t0 + self.REPORT_EVERY
                wait = (max(0.002, self.period - (self.clock() - t0))
                        if done else self.IDLE_WAIT)
                self._halt.wait(wait)
        except Exception as exc:                    # never take the bot down
            logger.error("WORLD reader stopped: %s", exc)
        finally:
            self.r.world_live = False
