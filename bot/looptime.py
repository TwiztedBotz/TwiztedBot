"""
Where a loop's time goes, logged every 30 s of it (TIMING lines).

User, 2026-12-14 01:42: "clunky steps every 2 secs is killing us". The pace
log showed 0.4-0.7 s per click while walking, yet each explore move took
4.5 s on average and 30 s of walking took 52 s: the time between moves is
measured here instead of guessed.

Modules add their own totals (walking, path maps, map reads) with add();
a Lap splits a loop's time into the phases it marks, and also reports how
much of that time went to those totals.
"""

from __future__ import annotations

import time
from collections import defaultdict

from .logkit import get_logger

logger = get_logger("timing")

TOTALS: "defaultdict[str, float]" = defaultdict(float)
COUNTS: "defaultdict[str, int]" = defaultdict(int)
NAMES = {"walk": "walking", "path": "path maps", "map": "map reads",
         "town": "town trips", "tidy": "bag tidying",
         "prefetch": "path maps ahead during jumps"}


def add(kind: str, secs: float, n: int = 1) -> None:
    TOTALS[kind] += secs
    COUNTS[kind] += n


class Lap:
    EVERY = 30.0

    def __init__(self, name: str):
        self.name = name
        self._t = None
        self._reset()

    def _reset(self) -> None:
        self.acc = defaultdict(float)
        self.g = defaultdict(float)
        self.gn = defaultdict(int)
        self.total = 0.0
        self.moves = 0

    def resume(self) -> None:
        """Start (again) here: time since the last mark is not counted."""
        self._t = time.perf_counter()
        self._g0, self._n0 = dict(TOTALS), dict(COUNTS)

    def mark(self, key: str) -> None:
        """The time since the last mark went to `key`."""
        if self._t is None:
            self.resume()
            return
        now = time.perf_counter()
        dt, self._t = now - self._t, now
        self.acc[key] += dt
        self.total += dt
        for k, v in TOTALS.items():
            d = v - self._g0.get(k, 0.0)
            if d:
                self.g[k] += d
        for k, v in COUNTS.items():
            d = v - self._n0.get(k, 0)
            if d:
                self.gn[k] += d
        self._g0, self._n0 = dict(TOTALS), dict(COUNTS)

    def moved(self, n: int = 1) -> None:
        self.moves += n

    def report(self):
        """Log and start over once EVERY seconds are counted."""
        if self.total < self.EVERY:
            return None
        parts = ", ".join(f"{k} {v:.1f} s" for k, v in
                          sorted(self.acc.items(), key=lambda kv: -kv[1]))
        inner = [f"{NAMES.get(k, k)} {self.g[k]:.1f} s in {self.gn[k]} "
                 f"call{'s' if self.gn[k] != 1 else ''}"
                 + (f" ({self.gn['path_hit']} from cache"
                    + (f", {self.gn['path_pre']} of them worked out during"
                       f" the jump" if self.gn.get("path_pre") else "")
                    + ")"
                    if k == "path" and self.gn.get("path_hit") else "")
                 for k in ("walk", "path", "map", "prefetch", "town", "tidy")
                 if k in self.g]
        each = f" ({self.total / self.moves:.1f} s each)" if self.moves else ""
        line = (f"TIMING {self.name}: {self.total:.1f} s, {self.moves} "
                f"moves{each} -- {parts}"
                + (f"; of all that: {', '.join(inner)}" if inner else ""))
        logger.info(line)
        self._reset()
        return line
