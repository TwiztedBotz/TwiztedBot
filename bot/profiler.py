"""
Where the bot's own thread spends its time: a sampling profiler.

User, 2026-12-14 02:24: "Navigation and killing still feel way too slow".
TIMING lines showed ~10 s of every 30 s of exploring inside a move but in
neither walking nor path maps, and fights cast 0.95 times a second where a
Sorceress at 0% FCR can cast about twice. This samples the FSM thread's
stack every few milliseconds and logs, every minute of running, the lines
it was found on (self) and the functions it was inside (total). Sleeps show
up as the line that called time.sleep.
"""

from __future__ import annotations

import os
import sys
import threading
import time
from collections import Counter

from .logkit import get_logger

logger = get_logger("profile")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# memory-read plumbing: a sample inside these is put on the code that asked
# (2026-12-14 02:41-02:46: 42-47% of fights and exploring was in
# ProcessHandle.read, with no word on who reads)
READ_FUNCS = {"read", "read_or_none", "u8", "u16", "u32", "u64", "i32",
              "f32", "pointer", "read_struct", "_read"}

# Functions whose time is split by the line they were on and the call made
# there: every 30 s of exploring held ~8-12 s of "move" that was neither
# walking nor path maps (TIMING, 2026-12-14 05:30-06:16 ET), about 1.3 s
# per move.
FOCUS = ("explore_step", "_toward")


def _in_memory_pkg(path: str) -> bool:
    path = path.replace("\\", "/")
    return "/bot/memory/" in path and not path.endswith("/world_proc.py")


def _where(code, lineno=None) -> str:
    path = code.co_filename
    if path.startswith(ROOT):
        path = os.path.relpath(path, ROOT)
    path = path.replace("\\", "/")
    if "/bot/" not in "/" + path and not path.startswith(("bot/", "gui/")):
        path = os.path.basename(path)
    name = getattr(code, "co_qualname", code.co_name)
    return f"{path}:{lineno} {name}" if lineno is not None else \
        f"{path} {name}"


class Sampler(threading.Thread):
    def __init__(self, target_ident: int, active=lambda: True,
                 interval: float = 0.005, every: float = 60.0,
                 top: int = 12):
        super().__init__(name="Profiler", daemon=True)
        self.target = target_ident
        self.active = active
        self.interval = interval
        self.every = every
        self.top = top
        self.stop_flag = threading.Event()
        self._reset()

    def _reset(self) -> None:
        self.self_lines: Counter = Counter()
        self.total_funcs: Counter = Counter()
        self.read_from: Counter = Counter()
        self.read_entry: Counter = Counter()
        self.focus = {name: Counter() for name in FOCUS}
        self.samples = 0
        self.started = time.monotonic()

    def sample_once(self) -> bool:
        frame = sys._current_frames().get(self.target)
        if frame is None:
            return False
        self.self_lines[_where(frame.f_code, frame.f_lineno)] += 1
        if frame.f_code.co_filename.endswith("process.py"):
            f = frame
            while f is not None and (
                    f.f_code.co_filename.endswith("process.py")
                    or f.f_code.co_name in READ_FUNCS):
                f = f.f_back
            if f is not None:
                up = f.f_back
                key = _where(f.f_code, f.f_lineno)
                if up is not None:
                    key += f" < {up.f_code.co_name}"
                self.read_from[key] += 1
                # the reader call the bot's own code made (the outermost
                # frame inside bot/memory/): which reading the wait was for
                # (2026-12-19: "memory reads from" names only the line
                # that read, e.g. stats_of, not whether a player, monster
                # or inventory reading asked for it)
                entry = None
                g = f
                while g is not None and _in_memory_pkg(g.f_code.co_filename):
                    entry = g
                    g = g.f_back
                if entry is not None:
                    self.read_entry[_where(entry.f_code)] += 1
        seen = set()
        focus_seen = set()
        child = None
        f = frame
        while f is not None:
            key = _where(f.f_code)
            if key not in seen:
                seen.add(key)
                self.total_funcs[key] += 1
            name = f.f_code.co_name
            if name in self.focus and name not in focus_seen:
                focus_seen.add(name)
                callee = child.f_code.co_name if child is not None \
                    else "(itself)"
                self.focus[name][f"{f.f_lineno} {callee}"] += 1
            child = f
            f = f.f_back
        self.samples += 1
        return True

    def report(self) -> str:
        n = max(self.samples, 1)
        secs = time.monotonic() - self.started

        def fmt(counter):
            return "; ".join(f"{100.0 * c / n:.0f}% {k}"
                             for k, c in counter.most_common(self.top))
        line = (f"PROFILE ({secs:.0f} s, {self.samples} samples of the bot "
                f"thread) -- lines: {fmt(self.self_lines)} || inside: "
                f"{fmt(self.total_funcs)}"
                + (f" || memory reads from: {fmt(self.read_from)}"
                   if self.read_from else "")
                + (f" || memory reads for: {fmt(self.read_entry)}"
                   if self.read_entry else "")
                + "".join(f" || {name} at: {fmt(c)}"
                          for name, c in self.focus.items() if c))
        logger.info(line)
        self._reset()
        return line

    def run(self) -> None:
        while not self.stop_flag.is_set():
            time.sleep(self.interval)
            try:
                if not self.active():
                    continue
                if not self.sample_once():
                    if not any(t.ident == self.target
                               for t in threading.enumerate()):
                        return              # the bot thread has ended
                    continue
                if time.monotonic() - self.started >= self.every \
                        and self.samples:
                    self.report()
            except Exception as exc:        # never take the bot down
                logger.debug("profiler: %s", exc)
