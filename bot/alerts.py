"""
Alerts: problems the dashboard shows at once, instead of leaving them buried
in the log.

Every WARNING and ERROR the bot logs passes through AlertLogHandler. Known
chatter (a first retry that usually works, the orb cross-check) is dropped;
the rest becomes an alert. The same message repeating is one alert with a
count, so a fault that keeps happening shows "x12" rather than flooding.

Severity: "error" (red) for ERROR records and a few warnings that mean the
bot is stuck or lost something; "warning" (amber) otherwise; "info" (blue)
for notices worth seeing once (gear left alone, a manual override).
"""

from __future__ import annotations

import logging
import re
import threading
import time
from dataclasses import dataclass
from typing import Dict, List, Optional

# warnings that are expected and fixed by the next try
NOISE = (
    "Orb reads",
    "inventory not seen after pressing I (try 1",
    "did not take (try 1)",
    "Preflight found",
    "templates not captured",
    "`keyboard` package",
    "screenshot saved",
    "is on the cursor -- putting it back",     # handled; the result matters
)
# warnings that are really faults
SEVERE = (
    "FAILED", "stuck", "could not put", "chicken", "died", "NOT STARTING",
    "never seen dead", "out of", "OUT of", "lost",
)
NOTICE = ("GEAR: hands off", "override", "NOT spending")


@dataclass
class Alert:
    key: str
    severity: str
    message: str
    source: str
    first: float
    last: float
    count: int = 1

    def as_dict(self) -> dict:
        return {"severity": self.severity, "message": self.message,
                "source": self.source, "count": self.count,
                "first": time.strftime("%H:%M:%S", time.localtime(self.first)),
                "last": time.strftime("%H:%M:%S", time.localtime(self.last))}


def _key(message: str) -> str:
    """Same fault, different numbers -> same alert."""
    k = re.sub(r"#\d+|\d+(\.\d+)?", "#", message)
    return k[:120]


class AlertCenter:
    def __init__(self, keep: int = 300, clock=time.time):
        self._lock = threading.Lock()
        self._alerts: Dict[str, Alert] = {}
        self.keep = keep
        self.clock = clock
        self.version = 0              # bumps on every change (GUI repaint)
        self.dismissed_at = 0.0

    def raise_(self, severity: str, message: str, source: str = "",
               key: Optional[str] = None) -> Alert:
        now = self.clock()
        k = key or _key(message)
        with self._lock:
            a = self._alerts.get(k)
            if a is None:
                a = Alert(k, severity, message, source, now, now)
                self._alerts[k] = a
                if len(self._alerts) > self.keep:
                    oldest = min(self._alerts.values(), key=lambda x: x.last)
                    self._alerts.pop(oldest.key, None)
            else:
                a.count += 1
                a.last, a.message = now, message
                if _rank(severity) > _rank(a.severity):
                    a.severity = severity
            self.version += 1
            return a

    def snapshot(self) -> List[Alert]:
        with self._lock:
            return sorted(self._alerts.values(), key=lambda a: -a.last)

    def active(self, window: float = 900.0) -> List[Alert]:
        """Faults seen in the last `window` seconds and not dismissed."""
        now = self.clock()
        return [a for a in self.snapshot()
                if a.severity in ("error", "warning")
                and a.last >= now - window and a.last > self.dismissed_at]

    def dismiss(self) -> None:
        with self._lock:
            self.dismissed_at = self.clock()
            self.version += 1

    def clear(self) -> None:
        with self._lock:
            self._alerts.clear()
            self.dismissed_at = self.clock()
            self.version += 1


def _rank(sev: str) -> int:
    return {"info": 0, "warning": 1, "error": 2}.get(sev, 0)


def classify(record: logging.LogRecord) -> Optional[str]:
    """Severity for a log record, or None to ignore it."""
    msg = record.getMessage()
    if record.levelno >= logging.ERROR:
        return "error"
    if any(n in msg for n in NOTICE):
        return "info"
    if record.levelno < logging.WARNING:
        return None
    if any(n in msg for n in NOISE):
        return None
    if any(s in msg for s in SEVERE):
        return "error"
    return "warning"


class AlertLogHandler(logging.Handler):
    def __init__(self, center: AlertCenter):
        super().__init__(level=logging.INFO)
        self.center = center

    def emit(self, record: logging.LogRecord) -> None:
        try:
            if not record.name.startswith("d2r"):
                return
            sev = classify(record)
            if sev is None:
                return
            msg = record.getMessage().strip()
            if len(msg) > 300:
                msg = msg[:297] + "..."
            self.center.raise_(sev, msg, record.name.replace("d2r.", ""))
        except Exception:
            pass
