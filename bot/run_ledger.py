"""
Where a run's time, experience and kills went, area by area.

The area learner used to credit a whole run to whatever area the bot stood
in at the END (often the town it had just portalled to) and, when the
experience gain read as zero, recorded a made-up 1,000 XP for any finished
run. On a level 99 character -- whose experience no longer rises -- every
run got the placeholder: dist/logs/ai_brain.json (2026-11-22) showed 515
"runs" in Lut Gholein averaging 981 XP and 849 one-minute runs in Maggot
Lair 1 at ~1,000 XP each. The learner was ranking areas by how quickly a
run ended.

The ledger fixes the attribution. The navigator reports every area change
(MemNavigator.on_area_change); each change closes the previous area's
segment with the seconds spent, the experience actually gained there (None
when it could not be read -- never a placeholder), the monsters killed
there and whether the character chickened or died there.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Callable, List, Optional

TOWNS = frozenset({1, 40, 75, 103, 109})


@dataclass
class Segment:
    area: int
    seconds: float = 0.0
    xp: Optional[int] = 0          # None: experience could not be read
    kills: int = 0
    items: int = 0
    chickened: bool = False
    died: bool = False

    @property
    def town(self) -> bool:
        return self.area in TOWNS


@dataclass
class _Open:
    area: int
    t0: float
    xp0: Optional[int]
    items0: int
    kills: int = 0
    chickened: bool = False
    died: bool = False


class RunLedger:
    """xp_fn: () -> the character's experience (stat 13) or None.
    items_fn: () -> items picked so far this session."""

    def __init__(self, xp_fn: Callable[[], Optional[int]],
                 items_fn: Callable[[], int] = lambda: 0,
                 clock: Callable[[], float] = time.monotonic):
        self.xp_fn = xp_fn
        self.items_fn = items_fn
        self.clock = clock
        self._open: Optional[_Open] = None
        self._closed: List[Segment] = []
        self.on_segment: Optional[Callable[[Segment], None]] = None

    def _xp(self) -> Optional[int]:
        try:
            v = self.xp_fn()
            return int(v) if v is not None and int(v) > 0 else None
        except Exception:
            return None

    def _items(self) -> int:
        try:
            return int(self.items_fn() or 0)
        except Exception:
            return 0

    # ---- feeding -------------------------------------------------------
    def enter(self, area: Optional[int]) -> None:
        """The character is now in `area` (None: left the game)."""
        if self._open is not None and self._open.area == area:
            return
        self._close()
        if area:
            self._open = _Open(int(area), self.clock(), self._xp(),
                               self._items())

    def add_kills(self, n: int) -> None:
        if self._open is not None and n > 0:
            self._open.kills += int(n)

    def mark_chicken(self, died: bool = False) -> None:
        if self._open is not None:
            self._open.chickened = True
            self._open.died = self._open.died or died

    def _close(self) -> None:
        o = self._open
        if o is None:
            return
        self._open = None
        xp1 = self._xp()
        xp = (max(0, xp1 - o.xp0) if xp1 is not None and o.xp0 is not None
              else None)
        seg = Segment(o.area, max(0.0, self.clock() - o.t0), xp, o.kills,
                      max(0, self._items() - o.items0), o.chickened, o.died)
        self._closed.append(seg)
        cb = self.on_segment
        if callable(cb):
            try:
                cb(seg)
            except Exception:
                pass

    # ---- reading -------------------------------------------------------
    def take(self) -> List[Segment]:
        """Every segment finished since the last take(), the current area's
        so far included (it is closed and reopened at once)."""
        cur = self._open.area if self._open is not None else None
        self._close()
        if cur is not None:
            self.enter(cur)
        out, self._closed = self._closed, []
        return out

    @staticmethod
    def by_area(segments: List[Segment], min_seconds: float = 5.0
                ) -> List[Segment]:
        """Field segments merged per area (towns and brief pass-throughs
        left out): what the area learner is told about."""
        merged = {}
        for s in segments:
            if s.town:
                continue
            m = merged.get(s.area)
            if m is None:
                m = merged[s.area] = Segment(s.area, xp=None)
            m.seconds += s.seconds
            m.kills += s.kills
            m.items += s.items
            m.chickened = m.chickened or s.chickened
            m.died = m.died or s.died
            if s.xp is not None:              # unknown XP adds nothing
                m.xp = (m.xp or 0) + s.xp
        return [m for m in merged.values()
                if m.seconds >= min_seconds or m.chickened]
