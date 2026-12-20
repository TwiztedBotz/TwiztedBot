"""
The world read in a separate process: monsters, items on the ground and
objects read by a second Python process and handed to the bot.

User, 2026-12-19: "Let's run with option 2". The background THREAD
(memory/world.py) made the bot slower, live 08:27-08:34 ET: a thread shares
Python's lock with the bot, so its reading took 217-258 ms instead of 37 ms
and the bot thread waited on memory 56-63% of the time instead of 42-45%.
A process has its own Python and its own lock: its reading runs beside the
bot's work, on another core.

The reader process (memory/world_child.py) attaches to D2R read-only and
reads, every PERIOD, each units() reading the bot asked for in the last
WANTED_FOR seconds; a thread in the bot receives them into the reader's
cache. While it runs, units() takes a reading up to D2RReader.WORLD_MAX_AGE
old before reading for itself -- the same contract as the thread version.
Unpacking a reading is the only work left in the bot's Python.

A reading's age is worked out from the child's own clock (read -> sent)
plus the moment it arrives, so the two processes' clocks never need to
agree.
"""

from __future__ import annotations

import multiprocessing as mp
import threading
import time
from typing import Dict, List, Optional, Tuple

from ..logkit import get_logger

logger = get_logger("memory.world")

Key = Tuple[Tuple[int, ...], bool]


class WorldProcess:
    PERIOD = 0.04            # s from the start of one reading to the next
    WANTED_FOR = 2.0         # s: a reading nobody asked for since stops
    WANT_EVERY = 0.25        # s: how often the wanted list is sent
    REPORT_EVERY = 60.0      # s: one WORLD line in the log
    START_TIMEOUT = 15.0     # s for the child to attach

    def __init__(self, reader, pid: int, period: Optional[float] = None,
                 ctx=None, clock=time.monotonic, target=None):
        self.r = reader
        self._target = target                 # tests: a stand-in child
        self.pid = int(pid)
        self.period = float(period or self.PERIOD)
        self.clock = clock
        self._ctx = ctx or mp.get_context("spawn")
        self._conn = None
        self.proc = None
        self._thread: Optional[threading.Thread] = None
        self._halt = threading.Event()
        self.ready = False
        self.error = ""
        # stats for the WORLD line
        self.batches = 0
        self.read_sec = 0.0
        self.unpack_sec = 0.0
        self.ages: List[float] = []
        self.errors = 0
        self._keys_seen: Dict[Key, int] = {}
        self.phases: Dict[str, float] = {}
        self.phase_n: Dict[str, int] = {}
        self.phase_units = 0
        self.maps_new = 0
        self.maps_same = 0

    # ---- control -----------------------------------------------------------
    def start(self) -> None:
        from .world_child import child_main
        self._conn, child_conn = self._ctx.Pipe()
        self.proc = self._ctx.Process(
            target=self._target or child_main,
            args=(self.pid, int(self.r.module_base),
                  (int(self.r.screen_w), int(self.r.screen_h)), child_conn,
                  self.period),
            name="d2r-world", daemon=True)
        self.proc.start()
        child_conn.close()                    # ours is the other end
        self._thread = threading.Thread(target=self._run, name="world-recv",
                                        daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._halt.set()
        try:
            if self._conn is not None:
                self._conn.send(("stop",))
        except Exception:
            pass
        if self.proc is not None:
            self.proc.join(1.0)
            if self.proc.is_alive():
                self.proc.terminate()
        self.r.world_live = False

    @property
    def alive(self) -> bool:
        return bool(self.proc is not None and self.proc.is_alive()
                    and not self._halt.is_set())

    # ---- the bot's side --------------------------------------------------
    def wanted(self, now: float) -> List[Key]:
        asked = dict(getattr(self.r, "_units_wanted", {}) or {})
        keys = [k for k, at in asked.items() if now - at < self.WANTED_FOR]
        return sorted([k for k in keys if k[1] or (k[0], True) not in keys],
                      key=str)

    def take(self, msg) -> int:
        """One ("units", ...) message into the reader's cache. Returns how
        many readings were stored."""
        _tag, sent_at, out, seconds = msg[:4]
        extra = msg[4] if len(msg) > 4 else {}
        arrived = self.clock()
        cache = self.r.__dict__.setdefault("_units_cache", {})

        def stamp_of(read_at: float) -> float:
            return arrived - max(0.0, float(sent_at) - float(read_at))
        pl = extra.get("player")
        if pl is not None and pl[1] is not None:
            # her own unit, read at the end of the round (memory/d2r.py
            # player() takes it while it is fresh)
            self.r._world_player = (stamp_of(pl[0]), pl[1])
        iv = extra.get("inv")
        if iv is not None and iv[1] is not None:
            self.r._world_inv = (stamp_of(iv[0]), iv[1])
        mp_ = extra.get("map")
        if mp_ is not None:
            self._take_map(stamp_of(mp_[0]), mp_[1])
        ar = extra.get("area")
        if ar is not None and ar[1]:
            self.r._world_area = (stamp_of(ar[0]), int(ar[1]), ar[2])
        sk = extra.get("skills")
        if sk is not None and sk[1] is not None:
            self.r._world_skills = (stamp_of(sk[0]), frozenset(sk[1]))
        for name, sec in (extra.get("phases") or {}).items():
            if name == "units":
                self.phase_units += int(sec)
            else:
                self.phases[name] = self.phases.get(name, 0.0) + float(sec)
                self.phase_n[name] = self.phase_n.get(name, 0) + 1
        n = 0
        for key, read_at, units in out:
            if units is None:
                self.errors += 1
                continue
            key = (tuple(key[0]), bool(key[1]))
            stamp = arrived - max(0.0, float(sent_at) - float(read_at))
            old = cache.get(key)
            if old is None or old[0] <= stamp:
                cache[key] = (stamp, units)
            self._keys_seen[key] = self._keys_seen.get(key, 0) + 1
            self.ages.append(arrived - stamp)
            n += 1
        self.batches += 1
        self.read_sec += float(seconds)
        return n

    def _take_map(self, stamp: float, got) -> None:
        """The local map from the reader (memory/world_map.py) into
        reader._world_map = (stamp, LocalMap, room1, hash)."""
        kind, data = got
        if kind == "map":
            from .world_map import unpack_map
            try:
                lm = unpack_map(data)
            except Exception:
                self.errors += 1
                return
            self.r._world_map = (stamp, lm, data.get("room1"), data["hash"])
            self.maps_new += 1
        elif kind == "same":
            room1, h = data
            cur = getattr(self.r, "_world_map", None)
            if cur is not None and cur[3] == h:
                self.r._world_map = (stamp, cur[1], room1, h)
                self.maps_same += 1
        else:
            self.r._world_map = None

    def summary(self, window: float) -> str:
        n = max(1, self.batches)
        names = {1: "monsters", 2: "objects", 4: "items", 0: "players"}
        what = ", ".join(
            "+".join(names.get(t, str(t)) for t in k[0])
            + (" with stats" if k[1] else "")
            for k in sorted(self._keys_seen, key=str))
        ages = sorted(self.ages)
        mid = ages[len(ages) // 2] if ages else 0.0
        parts = ", ".join(
            f"{name} {1000.0 * self.phases[name] / max(1, self.phase_n[name]):.0f}"
            for name in ("scan", "stats", "player", "inv", "area", "map")
            if name in self.phases)
        return (f"WORLD (process): {self.batches / max(window, 1e-6):.0f} "
                f"readings/s, {1000.0 * self.read_sec / n:.0f} ms of reading "
                f"each in the reader ({parts or 'no phases'} ms; "
                f"{self.phase_units / n:.0f} units), "
                f"{1000.0 * self.unpack_sec / n:.1f} ms "
                f"to unpack here, {1000.0 * mid:.0f} ms old on arrival "
                f"({what or 'nothing asked for'}), {self.errors} errors; "
                f"local map: {self.maps_new} new, {self.maps_same} unchanged"
                f", {getattr(self.r, '_world_map_used', 0)} used by the bot, "
                f"{getattr(self.r, '_world_map_missed', 0)} read by the bot "
                f"itself (old or another room)")

    def _run(self) -> None:
        conn = self._conn
        started = self.clock()
        window_at = started
        report_at = started + self.REPORT_EVERY
        last_want = None
        want_at = 0.0
        try:
            while not self._halt.is_set():
                now = self.clock()
                if not self.ready and now - started > self.START_TIMEOUT:
                    self.error = "the reader process did not start"
                    logger.error("WORLD: %s -- the bot reads for itself",
                                 self.error)
                    break
                if self.ready and now >= want_at:
                    keys = self.wanted(now)
                    if keys != last_want:
                        conn.send(("want", keys))
                        last_want = keys
                    want_at = now + self.WANT_EVERY
                if not conn.poll(0.05):
                    if self.proc is not None and not self.proc.is_alive():
                        self.error = "the reader process ended"
                        logger.error("WORLD: %s -- the bot reads for "
                                     "itself", self.error)
                        break
                    continue
                r0 = self.clock()
                msg = conn.recv()                   # unpickles the reading
                tag = msg[0]
                if tag == "ready":
                    self.ready = True
                    self.r.world_live = True
                    logger.info("WORLD: reader process attached to D2R "
                                "(pid %s)", msg[1])
                elif tag == "error":
                    self.error = str(msg[1])
                    logger.error("WORLD: the reader process could not attach:"
                                 " %s -- the bot reads for itself",
                                 self.error)
                    break
                elif tag == "units":
                    self.take(msg)
                    self.unpack_sec += self.clock() - r0
                if now >= report_at:
                    logger.info(self.summary(now - window_at))
                    window_at, report_at = now, now + self.REPORT_EVERY
                    self.batches, self.read_sec, self.unpack_sec = 0, 0.0, 0.0
                    self.ages.clear()
                    self._keys_seen.clear()
                    self.phases.clear()
                    self.phase_n.clear()
                    self.phase_units = 0
                    self.maps_new = self.maps_same = 0
                    self.r._world_map_used = 0
                    self.r._world_map_missed = 0
        except (EOFError, OSError) as exc:
            if not self._halt.is_set():
                self.error = f"pipe closed: {exc}"
                logger.error("WORLD: the reader process stopped (%s) -- the "
                             "bot reads for itself", exc)
        except Exception as exc:                    # never take the bot down
            logger.error("WORLD: receiver stopped: %s", exc)
        finally:
            self.r.world_live = False
