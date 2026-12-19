"""
The reader process (bot/memory/world_proc.py starts it): a second Python
with its own lock, attached read-only to D2R, reading monsters, ground items
and objects in a loop and sending each reading to the bot.

Nothing here logs at import: the bot's log setup (logkit) would open the
same log file from two processes, and its rotation fails on Windows when
another process holds the file. The child's logger is switched off before
the readers are imported.
"""

from __future__ import annotations

import time


def _no_log_file() -> None:
    import logging
    from .. import logkit
    logkit._CONFIGURED = True              # setup() does nothing here
    root = logging.getLogger("d2r")
    root.handlers[:] = [logging.NullHandler()]
    root.propagate = False


def child_main(pid: int, module_base: int, screen, conn,
               period: float = 0.03) -> None:
    """Runs in the reader process. Messages from the bot: ("want", keys)
    and ("stop",). To the bot: ("ready", pid), ("units", sent_at,
    [(key, read_at, units or None), ...], seconds) and ("error", text).
    Times are this process's monotonic clock; the bot only uses
    differences between them. Ends when the bot's end of the pipe closes."""
    _no_log_file()
    try:
        from .process import ProcessHandle
        from .d2r import D2RReader
        handle = ProcessHandle(pid, "D2R.exe")
        reader = D2RReader(handle, module_base, int(screen[0]),
                           int(screen[1]))
    except Exception as exc:                   # access denied, game gone
        try:
            conn.send(("error", f"{type(exc).__name__}: {exc}"))
        except Exception:
            pass
        return
    try:
        conn.send(("ready", pid))
    except Exception:
        return
    wanted = []
    while True:
        try:
            while conn.poll(0 if wanted else 0.1):
                msg = conn.recv()
                if msg[0] == "stop":
                    return
                if msg[0] == "want":
                    wanted = [(tuple(k[0]), bool(k[1])) for k in msg[1]]
        except (EOFError, OSError):
            return                             # the bot is gone
        if not wanted:
            continue
        t0 = time.monotonic()
        out = []
        for key in wanted:
            read_at = time.monotonic()
            try:
                units = reader._units_read(key[0], key[1])
            except Exception:
                units = None
            out.append((key, read_at, units))
        t1 = time.monotonic()
        try:
            conn.send(("units", t1, out, t1 - t0))
        except (BrokenPipeError, EOFError, OSError):
            return
        wait = period - (time.monotonic() - t0)
        if wait > 0:
            time.sleep(wait)
