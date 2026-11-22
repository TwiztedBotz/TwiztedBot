"""
Reading what is actually in the belt.

The previous approach assumed: start at four per column, subtract one per
keypress, call it empty at zero. Every one of those assumptions fails in
practice. Potions get picked up mid-run and auto-slot into the belt, so the
count goes UP without the bot knowing. A keypress that lands during a
loading screen drinks nothing but still decrements. Feeding the mercenary
consumes from the same column. Drink two in the same tick and the count is
off by one for the rest of the run.

The consequence of all three is the same and it is the dangerous one: the
bot believes it has potions when it does not, keeps fighting, and the
chicken is the only thing left between it and a dead character.

So: read the belt. Four columns, N rows, classify each cell by colour.
Empty is observed, not inferred.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

import cv2
import numpy as np

from .config import BotConfig
from .logkit import get_logger
from .vision import ScreenCapture, hsv_mask

logger = get_logger("belt")

EMPTY = "empty"
HEALING = "healing"
MANA = "mana"
REJUV = "rejuv"
UNKNOWN = "unknown"

# Potion colours on the HUD. Rejuvenation is the purple one and sits
# between red and blue in hue, so it is tested before either.
POTION_HSV: Dict[str, List[Tuple[Tuple[int, int, int], Tuple[int, int, int]]]] = {
    REJUV:   [((138, 70, 60), (165, 255, 255))],
    HEALING: [((0, 90, 55), (10, 255, 255)), ((168, 90, 55), (180, 255, 255))],
    MANA:    [((100, 90, 50), (132, 255, 255))],
}


@dataclass
class BeltState:
    rows: int = 1
    columns: int = 4
    cells: List[List[str]] = field(default_factory=list)   # [row][col]
    read_at: float = 0.0
    confident: bool = False

    def count(self, kind: str) -> int:
        return sum(1 for row in self.cells for cell in row if cell == kind)

    def column_counts(self, kind: str) -> Dict[int, int]:
        out: Dict[int, int] = {}
        for row in self.cells:
            for index, cell in enumerate(row):
                if cell == kind:
                    out[index] = out.get(index, 0) + 1
        return out

    def column_has(self, column_index: int, kind: str) -> bool:
        return any(len(row) > column_index and row[column_index] == kind
                   for row in self.cells)

    def summary(self) -> str:
        if not self.cells:
            return "belt not read"
        return (f"{self.count(HEALING)} healing, {self.count(MANA)} mana, "
                f"{self.count(REJUV)} rejuv, {self.count(EMPTY)} empty")


class BeltReader:
    """Classifies belt cells from the HUD.

    Reads are rate-limited: the survival thread runs at 50 Hz but the belt
    does not change that fast, and a screen grab per tick would eat the
    latency budget that exists to keep the chicken responsive.
    """

    def __init__(self, cfg: BotConfig, capture: ScreenCapture,
                 min_interval_sec: float = 1.5):
        self.cfg = cfg
        self.capture = capture
        self.min_interval = min_interval_sec
        self.state = BeltState(columns=len(cfg.belt.heal_keys)
                               + len(cfg.belt.rejuv_keys)
                               + len(cfg.belt.mana_keys) or 4)
        self.state.columns = 4
        self._last_read = 0.0
        self.read_failures = 0

    # ------------------------------------------------------------------

    @staticmethod
    def classify_cell(cell_bgr: np.ndarray,
                      empty_value_max: int = 55) -> str:
        """What is in this slot?"""
        if cell_bgr.size == 0:
            return UNKNOWN
        hsv = cv2.cvtColor(cell_bgr, cv2.COLOR_BGR2HSV)
        total = hsv.shape[0] * hsv.shape[1]
        if total == 0:
            return UNKNOWN

        # Colour is tested FIRST, brightness only as a tie-breaker.
        #
        # The original order -- median brightness, then colour -- meant a
        # potion sprite covering less than about half its cell was called
        # EMPTY before the colour test ever ran. Measured: red at 10%, 25%,
        # 40% and 49% coverage all classified empty. A real potion sprite
        # does not fill its slot edge to edge, so a full belt could read as
        # confidently empty, which makes the bot refuse to drink and then
        # quit the run for an "empty" belt while holding four potions.
        best, best_score = UNKNOWN, 0.0
        for kind, ranges in POTION_HSV.items():
            mask = None
            for low, high in ranges:
                m = hsv_mask(hsv, (low, high))
                mask = m if mask is None else cv2.bitwise_or(mask, m)
            score = float(np.count_nonzero(mask)) / total
            if score > best_score:
                best, best_score = kind, score

        if best_score >= 0.06:
            return best

        # No potion colour present. Now brightness decides between an empty
        # slot and something this classifier does not recognise -- and the
        # difference matters, because UNKNOWN must not be counted as a
        # potion the bot can drink.
        if float(np.median(hsv[:, :, 2])) <= empty_value_max:
            return EMPTY
        return UNKNOWN

    def detect_rows(self, belt_bgr: np.ndarray) -> int:
        """How many belt rows the HUD is showing (1 with no belt, up to 4)."""
        h, w = belt_bgr.shape[:2]
        cell = w / self.state.columns
        rows = max(1, int(round(h / cell))) if cell > 0 else 1
        return max(1, min(4, rows))

    def read(self, force: bool = False) -> BeltState:
        now = time.monotonic()
        if not force and (now - self._last_read) < self.min_interval:
            return self.state
        self._last_read = now
        try:
            img = self.capture.grab(self.cfg.belt_roi)
        except Exception as exc:
            self.read_failures += 1
            logger.error("belt read failed: %s", exc)
            self.state.confident = False
            return self.state

        rows = self.detect_rows(img)
        h, w = img.shape[:2]
        cell_w = w / self.state.columns
        cell_h = h / rows
        pad_x, pad_y = cell_w * 0.18, cell_h * 0.18

        cells: List[List[str]] = []
        for r in range(rows):
            row: List[str] = []
            for c in range(self.state.columns):
                x0 = int(c * cell_w + pad_x)
                x1 = int((c + 1) * cell_w - pad_x)
                y0 = int(r * cell_h + pad_y)
                y1 = int((r + 1) * cell_h - pad_y)
                row.append(self.classify_cell(
                    img[max(0, y0):max(1, y1), max(0, x0):max(1, x1)],
                    self.cfg.pickit.empty_cell_value_max))
            cells.append(row)

        self.state.rows = rows
        self.state.cells = cells
        self.state.read_at = time.time()
        # A grid of UNKNOWN means the region is wrong, not that the belt is
        # empty. Reporting that as a confident empty belt is how the bot
        # talks itself into quitting with a full belt.
        unknown = sum(1 for row in cells for c in row if c == UNKNOWN)
        self.state.confident = unknown <= (rows * self.state.columns) // 2
        if not self.state.confident:
            logger.warning("Belt read is not trustworthy: %d/%d cells "
                           "unrecognised. Check the belt region.",
                           unknown, rows * self.state.columns)
        self.read_failures = 0
        return self.state

    # ------------------------------------------------------------------

    def available(self, kind: str, keys: List[str]) -> Optional[str]:
        """Pick a belt key that actually holds a potion of `kind`.

        Returns None when there is genuinely none left -- which is a fact the
        caller can act on, unlike a counter that merely reached zero.
        """
        state = self.read()
        if not state.confident:
            # Reading failed; fall back to trying the first key rather than
            # declaring the belt empty on a vision glitch.
            return keys[0] if keys else None
        counts = state.column_counts(kind)
        for key in keys:
            try:
                index = int(key) - 1
            except ValueError:
                continue
            if counts.get(index, 0) > 0:
                return key
        # The configured column is dry; use any column that has this potion.
        for index, count in sorted(counts.items(), key=lambda kv: -kv[1]):
            if count > 0:
                return str(index + 1)
        return None

    def is_empty_of(self, kind: str) -> bool:
        state = self.read()
        return state.confident and state.count(kind) == 0

    def needs_restock(self) -> bool:
        state = self.read()
        if not state.confident:
            return False
        capacity = state.rows * state.columns
        return state.count(EMPTY) > capacity * 0.4
