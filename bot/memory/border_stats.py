"""
Where levels meet, learned from the character's own crossings.

The layout is new every game, but the rules it is built by are not. Each
time the character walks from one level into the next, the edge of the
first level's rectangle the crossing was on (as drawn on the bot's map: top
= low y, bottom = high y, left = low x, right = high x) and how far along
it are recorded. Looking for a level the game has not built yet, the bot
then tries the edge it crossed on most often first, and logs whether that
was right -- so whether it helps is a number, not an impression.

User, 2026-12-13 22:35: "Yeah we should build that" (collect our own data
instead of a list of map seeds, which almost never repeat).
"""

from __future__ import annotations

import json
import os
from collections import Counter
from typing import Dict, List, Optional, Tuple

from ..logkit import get_logger

logger = get_logger("memory.border_stats")

FILE = "border_stats.json"
# 2: walks only. The first build (2026-12-13) also logged town portal trips
# as crossings, so a file without this version is dropped.
VERSION = 2
EDGES = ("top", "bottom", "left", "right")


def edge_of(rect: Tuple[float, float, float, float], x: float, y: float
            ) -> Tuple[str, float]:
    """The side of `rect` (x, y, w, h) nearest the point, and how far along
    that side it is (0..1: left to right, top to bottom)."""
    rx, ry, w, h = rect
    d = {"top": abs(y - ry), "bottom": abs(ry + h - y),
         "left": abs(x - rx), "right": abs(rx + w - x)}
    edge = min(d, key=d.get)
    if edge in ("top", "bottom"):
        frac = (x - rx) / w if w else 0.5
    else:
        frac = (y - ry) / h if h else 0.5
    return edge, max(0.0, min(1.0, frac))


def on_edge(room, rect, edge: str, t: float = 1.0) -> bool:
    """Room rectangle `room` (.x .y .w .h) lies along `edge` of `rect`."""
    rx, ry, w, h = rect
    if edge == "top":
        return room.y <= ry + t
    if edge == "bottom":
        return room.y + room.h >= ry + h - t
    if edge == "left":
        return room.x <= rx + t
    if edge == "right":
        return room.x + room.w >= rx + w - t
    return False


class BorderStats:
    """{"76>77": {"edges": {"top": 9, "left": 1}, "fracs": [...],
                  "first_right": 7, "first_tried": 9}}"""

    def __init__(self, path: str = FILE):
        self.path = path
        self.data: Dict[str, dict] = {}
        try:
            if os.path.exists(path):
                with open(path, "r", encoding="utf-8") as f:
                    raw = json.load(f) or {}
                if raw.get("_version") == VERSION:
                    self.data = {k: v for k, v in raw.items()
                                 if not k.startswith("_")}
                else:
                    logger.info("border stats: %s is from an older build "
                                "(portal trips counted as crossings) -- "
                                "starting empty", path)
        except Exception as exc:
            logger.warning("border stats not read (%s): starting empty", exc)
            self.data = {}

    @staticmethod
    def _key(a: int, b: int) -> str:
        return f"{a}>{b}"

    def ranked(self, a: int, b: int) -> List[Tuple[str, int]]:
        e = self.data.get(self._key(a, b), {}).get("edges", {})
        return Counter({k: int(v) for k, v in e.items()}).most_common()

    def record(self, a: int, b: int, edge: str, frac: float,
               predicted: Optional[str] = None) -> dict:
        row = self.data.setdefault(self._key(a, b),
                                   {"edges": {}, "fracs": [],
                                    "first_right": 0, "first_tried": 0})
        row["edges"][edge] = int(row["edges"].get(edge, 0)) + 1
        row["fracs"] = (row.get("fracs", []) + [round(frac, 3)])[-50:]
        if predicted is not None:
            row["first_tried"] = int(row.get("first_tried", 0)) + 1
            if predicted == edge:
                row["first_right"] = int(row.get("first_right", 0)) + 1
        self.save()
        return row

    def save(self) -> None:
        try:
            with open(self.path, "w", encoding="utf-8") as f:
                json.dump({"_version": VERSION, **self.data}, f, indent=1,
                          sort_keys=True)
        except Exception as exc:
            logger.warning("border stats not saved: %s", exc)
