"""
One fast memory loop for the character's vitals.

Abraham, 2026-11-15: "we need instantaneous reactions for all memory
actions". Until now every consumer asked memory for itself: the survival
thread re-read the whole player unit every tick, and after a couple of
failed or doubtful reads the bot stopped trusting memory for 60 seconds.
That minute -- not the read speed -- is what made it slow.

VitalsSampler is a thread that reads life/mana/level 100 times a second
(configurable), keeps the newest reading in `latest`, and wakes anyone
waiting for a new one. A read is a handful of ReadProcessMemory calls on
addresses it already knows (well under a millisecond). If the character
disappears (menu, loading, new game) it looks for it again on the next
tick -- every 100 ms while there is no character, every tick otherwise.

Health counters tell how fresh and how fast the readings are; the remote
channel and the GUI show them, and `trace()` records both in-memory copies
of life side by side so we can see which one updates first.
"""

from __future__ import annotations

import ctypes
import struct
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Deque, Dict, List, Optional, Tuple

from ..logkit import get_logger
from .d2r import (D2RReader, LEVEL, LIFE, MANA, MAXLIFE, MAXMANA,
                  UNIT_PLAYER, U_SIDE, U_STATS, U_TYPE)

logger = get_logger("memory.vitals")

WANTED = (LIFE, MAXLIFE, MANA, MAXMANA, LEVEL)


def _resolve_vital(base: Dict[int, int], full: Dict[int, int],
                   sid: int, max_sid: int) -> Tuple[Optional[int], bool]:
    """Scale the unbuffed base stat into full's max scale before min(),
    matching D2RReader.stats_of() so +max mana/+max life from gear does not
    clamp readings to the naked base pool."""
    b, f = base.get(sid), full.get(sid)
    if b is not None and f is not None and b != f:
        bm, fm = base.get(max_sid, 0), full.get(max_sid, 0)
        if bm > 0 and fm > 0:
            cand = b if bm == fm else int(round(b * fm / bm))
            return min(cand, f), (cand != f)
        return f, False
    return (f if f is not None else b), False


@dataclass(frozen=True)
class Vitals:
    t: float                       # time.monotonic() of the read
    life: int
    maxlife: int
    mana: int
    maxmana: int
    level: int
    life_base: Optional[int]       # the two in-memory copies of life
    life_full: Optional[int]
    read_ms: float

    @property
    def hp_pct(self) -> float:
        return round(min(100.0, 100.0 * self.life / self.maxlife), 1) \
            if self.maxlife > 0 else -1.0

    @property
    def mana_pct(self) -> float:
        return round(min(100.0, 100.0 * self.mana / self.maxmana), 1) \
            if self.maxmana > 0 else -1.0

    @property
    def age_ms(self) -> float:
        return (time.monotonic() - self.t) * 1000.0


@dataclass
class Health:
    reads: int = 0
    failures: int = 0
    reacquires: int = 0
    last_ok: float = 0.0
    avg_read_ms: float = 0.0
    max_read_ms: float = 0.0
    in_game: bool = False
    split_seen: int = 0            # reads where base and full life differed
    started: float = field(default_factory=time.monotonic)

    def summary(self, latest: Optional[Vitals]) -> dict:
        age = (time.monotonic() - self.last_ok) * 1000.0 if self.last_ok else None
        return {
            "in_game": self.in_game,
            "last_good_read_ms_ago": round(age, 1) if age is not None else None,
            "avg_read_ms": round(self.avg_read_ms, 3),
            "max_read_ms": round(self.max_read_ms, 3),
            "reads": self.reads, "failures": self.failures,
            "reacquires": self.reacquires,
            "life_copies_disagreed": self.split_seen,
            "hp_pct": latest.hp_pct if latest else None,
            "mana_pct": latest.mana_pct if latest else None,
        }


class VitalsSampler(threading.Thread):
    def __init__(self, reader: D2RReader, hz: float = 100.0,
                 menu_retry_sec: float = 0.1):
        super().__init__(name="vitals", daemon=True)
        self.r = reader
        self.period = 1.0 / max(1.0, float(hz))
        self.menu_retry = menu_retry_sec
        self.latest: Optional[Vitals] = None
        self.health = Health()
        self._addr: Optional[int] = None
        self._side: Optional[int] = None
        self._next_scan = 0.0
        self._cond = threading.Condition()
        self._halt = threading.Event()
        self._trace: Optional[List[dict]] = None
        self._trace_until = 0.0
        self._trace_other: Optional[int] = None
        self.recent: Deque[Vitals] = deque(maxlen=512)

    # ---- reading ---------------------------------------------------------

    def _arrays(self, addr: int):
        """(base, full) dicts of the wanted stats for the unit at addr, or
        None if the unit is not a valid player any more."""
        src = self.r.src
        hdr = src.read_or_none(addr, U_STATS + 8)
        if hdr is None or len(hdr) < U_STATS + 8:
            return None
        if struct.unpack_from("<I", hdr, U_TYPE)[0] != UNIT_PLAYER:
            return None
        side = struct.unpack_from("<Q", hdr, U_SIDE)[0]
        if not side or (self._side is not None and addr == self._addr
                        and side != self._side):
            return None
        statlist = struct.unpack_from("<Q", hdr, U_STATS)[0]
        if not statlist:
            return None
        sl = src.read_or_none(statlist, 0xF8)
        if sl is None or len(sl) < 0xF8:
            return None
        if struct.unpack_from("<Q", sl, 0xE0)[0] != addr:
            return None
        out = []
        for ptr_off, n_off in ((0x30, 0x38), (0xE8, 0xF0)):
            arr = struct.unpack_from("<Q", sl, ptr_off)[0]
            n = struct.unpack_from("<I", sl, n_off)[0]
            vals: Dict[int, int] = {}
            if arr and 0 < n <= 512:
                raw = src.read_or_none(arr, n * 8)
                if raw is not None and len(raw) >= n * 8:
                    for i in range(n):
                        layer, sid, val = struct.unpack_from("<HHi", raw, i * 8)
                        if layer == 0 and sid in WANTED:
                            vals[sid] = val >> 8 if sid != LEVEL else val
            out.append(vals)
        return out[0], out[1], side

    def _acquire(self) -> bool:
        now = time.monotonic()
        if now < self._next_scan:
            return False
        p = self.r.player()
        if p is None:
            self._next_scan = now + self.menu_retry
            self.health.in_game = False
            return False
        if p.addr != self._addr:
            self.health.reacquires += 1
            if self._addr is not None:
                logger.info("vitals: character found again at %#x", p.addr)
        self._addr, self._side = p.addr, p.side
        self.health.in_game = True
        return True

    def read_once(self) -> Optional[Vitals]:
        t0 = time.perf_counter()
        got = self._arrays(self._addr) if self._addr else None
        if got is None:
            self._addr = None
            if not self._acquire():
                self.health.failures += 1
                return None
            got = self._arrays(self._addr)
            if got is None:
                self.health.failures += 1
                self._addr = None
                return None
        base, full, _side = got
        merged = dict(base)
        merged.update(full)
        lb, lf = base.get(LIFE), full.get(LIFE)
        life, life_split = _resolve_vital(base, full, LIFE, MAXLIFE)
        if life_split:
            self.health.split_seen += 1
        mana, _ = _resolve_vital(base, full, MANA, MAXMANA)
        if life is None or not merged.get(MAXLIFE):
            self.health.failures += 1
            return None
        ms = (time.perf_counter() - t0) * 1000.0
        now_t = time.monotonic()
        prev_latest = getattr(self, "latest", None)
        if prev_latest is not None and now_t <= prev_latest.t:
            now_t = prev_latest.t + 1e-6
        v = Vitals(now_t, life, merged.get(MAXLIFE, 0),
                   mana or 0, merged.get(MAXMANA, 0),
                   merged.get(LEVEL, 0), lb, lf, ms)
        h = self.health
        h.reads += 1
        h.last_ok = v.t
        h.in_game = True
        h.avg_read_ms = ms if h.reads == 1 else 0.95 * h.avg_read_ms + 0.05 * ms
        h.max_read_ms = max(h.max_read_ms, ms)
        return v

    # ---- loop --------------------------------------------------------------

    def run(self) -> None:
        logger.info("Vitals sampler online at %.0f reads/s",
                    1.0 / self.period)
        timer_set = False
        if sys.platform == "win32":
            try:
                ctypes.windll.winmm.timeBeginPeriod(1)
                timer_set = True
            except Exception:
                timer_set = False
        try:
            while not self._halt.is_set():
                start = time.perf_counter()
                try:
                    v = self.read_once()
                except Exception as exc:
                    self.health.failures += 1
                    self._addr = None
                    v = None
                    logger.debug("vitals read: %s", exc)
                if v is not None:
                    with self._cond:
                        self.latest = v
                        self.recent.append(v)
                        self._cond.notify_all()
                    if self._trace is not None:
                        self._trace_tick(v)
                else:
                    self.health.in_game = self.health.in_game and \
                        (time.monotonic() - self.health.last_ok) < 0.5
                elapsed = time.perf_counter() - start
                self._halt.wait(max(0.0005, self.period - elapsed))
        finally:
            if timer_set:
                try:
                    ctypes.windll.winmm.timeEndPeriod(1)
                except Exception:
                    pass

    def stop(self) -> None:
        self._halt.set()

    def wait_newer(self, after_t: float, timeout: float) -> Optional[Vitals]:
        """Block until a reading newer than after_t exists (or timeout)."""
        with self._cond:
            if self.latest is None or self.latest.t <= after_t:
                self._cond.wait(timeout)
            return self.latest

    def fresh(self, max_age_ms: float = 100.0) -> Optional[Vitals]:
        v = self.latest
        return v if v is not None and v.age_ms <= max_age_ms else None

    # ---- diagnostics ---------------------------------------------------

    def _other_copy(self) -> Optional[int]:
        """The second in-memory copy of the player (other 'side')."""
        base = self.r.block_base()
        raw = self.r.src.read_or_none(base, 0x1C0 * 1024) if base else None
        if raw is None:
            return None
        for i in range(1024):
            off = i * 0x1C0
            t, _c, uid = struct.unpack_from("<III", raw, off)
            side = struct.unpack_from("<Q", raw, off + U_SIDE)[0]
            if t == UNIT_PLAYER and side and side != self._side \
                    and base + off != self._addr:
                return base + off
        return None

    def start_trace(self, seconds: float) -> None:
        self._trace_done = None
        self._trace_other = self._other_copy()
        self._trace = []
        self._trace_until = time.monotonic() + max(0.5, min(seconds, 15.0))

    def _trace_tick(self, v: Vitals) -> None:
        row = {"t": round(v.t, 4), "base": v.life_base, "full": v.life_full,
               "max": v.maxlife}
        if self._trace_other:
            got = self._arrays(self._trace_other)
            if got:
                row["other_base"] = got[0].get(LIFE)
                row["other_full"] = got[1].get(LIFE)
        self._trace.append(row)
        if time.monotonic() >= self._trace_until:
            self._trace_done = self._trace
            self._trace = None

    def trace_result(self) -> Optional[List[dict]]:
        return getattr(self, "_trace_done", None)
