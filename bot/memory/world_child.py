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


def read_round(reader, wanted):
    """Every wanted reading from ONE pass over the units: the pool is
    scanned for all the types at once, stats are read once for each unit a
    reading with stats wants. Returns ([(key, read_at, units)], phases):
    each key read separately cost 26-62 ms a round in the Claw Viper Temple
    with 4-5 kinds wanted, 15 ms with one (2026-12-19)."""
    t0 = time.monotonic()
    union = tuple(sorted({t for k in wanted for t in k[0]}))
    base = reader._units_read(union, False)
    t1 = time.monotonic()
    stat_types = {t for k in wanted if k[1] for t in k[0]}
    for u in base:
        if u.type in stat_types:
            try:
                reader._populate_unit_stats(u)
            except Exception:
                pass
    t2 = time.monotonic()
    out = []
    for key in wanted:
        types = set(key[0])
        out.append((key, t0, [u for u in base if u.type in types]))
    return out, {"scan": t1 - t0, "stats": t2 - t1, "units": len(base)}


INV_EVERY = 4                 # rounds between inventory readings
# rounds between skill-list readings (about 0.4 s at 22 rounds/s): the list
# is ~60 reads and changes only when a skill is learned. The bot read it on
# every has_skill() -- 1-3% of its thread (PROFILE 2026-12-19 19:10-19:14 MT)
SKILLS_EVERY = 9


def child_main(pid: int, module_base: int, screen, conn,
               period: float = 0.04) -> None:
    """Runs in the reader process. Messages from the bot: ("want", keys)
    and ("stop",). To the bot: ("ready", pid), ("units", sent_at,
    [(key, read_at, units or None), ...], seconds, extra) and ("error",
    text). extra: {"player": (read_at, unit or None), "inv": (read_at,
    Inventory or None), "phases": {...}}. Times are this process's
    monotonic clock; the bot only uses differences between them. Ends when
    the bot's end of the pipe closes. extra["map"]: (read_at, ("map",
    packed) | ("same", (room1, hash)) | ("none", room1)) every 0.2 s
    (memory/world_map.py). extra["area"]: (read_at, level number, the
    player's Room1) every round; extra["skills"]: (read_at, skill ids or
    None) every SKILLS_EVERY rounds."""
    _no_log_file()
    try:
        from .process import ProcessHandle
        from .d2r import D2RReader
        from .d2r_items import Inventory
        from .world_map import MapPacker
        handle = ProcessHandle(pid, "D2R.exe")
        reader = D2RReader(handle, module_base, int(screen[0]),
                           int(screen[1]))
        packer = MapPacker(reader)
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
    n = 0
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
        n += 1
        t0 = time.monotonic()
        try:
            out, phases = read_round(reader, wanted)
        except Exception:
            out, phases = [(k, t0, None) for k in wanted], {}
        extra = {"phases": phases}
        t1 = time.monotonic()
        try:
            extra["player"] = (time.monotonic(), reader.player())
        except Exception:
            extra["player"] = (time.monotonic(), None)
        t2 = time.monotonic()
        phases["player"] = t2 - t1
        if n % INV_EVERY == 0:
            try:
                inv_at = time.monotonic()
                extra["inv"] = (inv_at, Inventory.read(reader))
            except Exception:
                extra["inv"] = (time.monotonic(), None)
            phases["inv"] = time.monotonic() - t2
        ta = time.monotonic()
        try:
            room1 = packer.maps.player_room1()
            extra["area"] = (time.monotonic(), packer.maps.area(), room1)
        except Exception:
            pass
        if n % SKILLS_EVERY == 1:
            try:
                extra["skills"] = (time.monotonic(), reader.skills())
            except Exception:
                pass
        phases["area"] = time.monotonic() - ta
        t25 = time.monotonic()
        try:
            got = packer.maybe(t25)
        except Exception:
            got = ("none", None)
        if got is not None:
            extra["map"] = (t25, got)
            phases["map"] = time.monotonic() - t25
        t3 = time.monotonic()
        try:
            conn.send(("units", t3, out, t3 - t0, extra))
        except (BrokenPipeError, EOFError, OSError):
            return
        wait = period - (time.monotonic() - t0)
        if wait > 0:
            time.sleep(wait)
