"""
Live tuning: numbers the bot reads while it runs, from tuning.json next to
the app (dist/ for the exe and for run_dev.bat). Edit the file and the next
read uses the new value -- no restart, no build (user, 2026-11-24: "how can
we make it so you can make live edits?").

The file holds only overrides; every value has its default in the code that
uses it:

    {"nav.end_stalls": 20, "town.npc_hover_sec": 0.25}

A change is logged once ("TUNING: nav.end_stalls = 20 (default 15)"). A
value of the wrong type is ignored and logged. Logic changes still need a
restart of the bot (from source: seconds, no build).
"""

from __future__ import annotations

import json
import os
import threading
import time
from typing import Any, Dict

from .logkit import get_logger

logger = get_logger("tuning")

TUNING_FILE = "tuning.json"
CHECK_EVERY = 1.0            # s between looks at the file's mtime

_lock = threading.Lock()
_values: Dict[str, Any] = {}
_mtime = None
_checked = 0.0
_said: Dict[str, Any] = {}
_path = TUNING_FILE


def set_path(path: str) -> None:
    """Point at another file (tests)."""
    global _path, _mtime, _checked
    with _lock:
        _path, _mtime, _checked = path, None, 0.0
        _values.clear()
        _said.clear()


def _refresh() -> None:
    global _mtime, _checked
    now = time.monotonic()
    if now - _checked < CHECK_EVERY:
        return
    _checked = now
    try:
        mtime = os.path.getmtime(_path)
    except OSError:
        if _values:
            logger.info("TUNING: %s is gone -- back to the defaults", _path)
        _values.clear()
        _mtime = None
        return
    if mtime == _mtime:
        return
    _mtime = mtime
    try:
        with open(_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            raise ValueError("not a JSON object")
    except Exception as exc:
        logger.warning("TUNING: %s not read (%s) -- keeping the last good "
                       "values", _path, exc)
        return
    _values.clear()
    _values.update({str(k): v for k, v in data.items()
                    if not str(k).startswith("_")})


def get(name: str, default):
    """The tuned value of `name`, else `default`. The type follows the
    default (an int default takes an int or a whole float)."""
    with _lock:
        _refresh()
        v = _values.get(name, default)
        if v is not default and default is not None:
            try:
                if isinstance(default, bool):
                    if not isinstance(v, bool):
                        raise TypeError
                elif isinstance(default, int):
                    if isinstance(v, bool) or float(v) != int(float(v)):
                        raise TypeError
                    v = int(v)
                elif isinstance(default, float):
                    if isinstance(v, bool):
                        raise TypeError
                    v = float(v)
            except (TypeError, ValueError):
                if _said.get(name) != ("bad", v):
                    _said[name] = ("bad", v)
                    logger.warning("TUNING: %s = %r is not a %s -- using %r",
                                   name, v, type(default).__name__, default)
                return default
        if v != default and _said.get(name) != v:
            _said[name] = v
            logger.info("TUNING: %s = %r (default %r)", name, v, default)
        elif v == default and name in _said:
            del _said[name]
        return v
