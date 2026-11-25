"""Stop the bot when the game stops responding.

2026-11-23 18:55: D2R froze in Maggot Lair Level 1. The bot went on reading
the frozen memory and clicking for 13 hours ("explored 0 moves" 969 times)
until the user closed the game; Windows logged it as an Application Hang.
Windows already knows when a window has stopped answering
(user32.IsHungAppWindow: no messages handled for 5 s), so a slow thread asks
it every few seconds and stops the bot once the hang has lasted HANG_STOP_SEC.
"""

from __future__ import annotations

import ctypes
import logging
import threading
import time
from typing import Callable, Optional

logger = logging.getLogger("d2r.hang")

CHECK_EVERY = 5.0      # s between checks
HANG_STOP_SEC = 60.0   # s of hang before the bot stops (loading can stall)


def game_hung() -> Optional[bool]:
    """True when the D2R window is not responding, False when it is, None
    when there is no window to ask about."""
    try:
        from .background_input import find_d2r_hwnd
        hwnd = find_d2r_hwnd()
        if not hwnd:
            return None
        return bool(ctypes.windll.user32.IsHungAppWindow(hwnd))
    except Exception:
        return None


class HangWatch:
    def __init__(self, running: Callable[[], bool],
                 on_hang: Callable[[float], None],
                 is_hung: Optional[Callable[[], Optional[bool]]] = None,
                 clock: Callable[[], float] = time.monotonic,
                 stop_after: Optional[float] = None):
        self.running = running
        self.on_hang = on_hang
        self.is_hung = is_hung or game_hung
        self.clock = clock
        self.stop_after = HANG_STOP_SEC if stop_after is None else stop_after
        self._tunable = stop_after is None
        self.since: Optional[float] = None
        self.fired = False

    def check(self) -> None:
        """One look. Calls on_hang once the hang has lasted stop_after."""
        hung = self.is_hung()
        if not hung:
            if self.since is not None:
                logger.info("HANG: the game is responding again after %.0fs",
                            self.clock() - self.since)
            self.since = None
            self.fired = False
            return
        now = self.clock()
        if self.since is None:
            self.since = now
            logger.warning("HANG: the game window is not responding")
            return
        limit = self.stop_after
        if self._tunable:
            from . import tuning
            limit = tuning.get("hang.stop_sec", float(self.stop_after))
        if not self.fired and now - self.since >= limit:
            self.fired = True
            self.on_hang(now - self.since)

    def run(self, every: Optional[float] = None) -> None:
        every = CHECK_EVERY if every is None else every
        while self.running():
            try:
                self.check()
            except Exception as exc:
                logger.debug("hang watch: %s", exc)
            time.sleep(every)

    def start(self) -> threading.Thread:
        t = threading.Thread(target=self.run, name="HangWatch", daemon=True)
        t.start()
        return t
