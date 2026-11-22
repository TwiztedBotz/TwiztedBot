"""
Ground-loot evaluation and pickup.

Fixes over a naive implementation:

* ALL INPUT GOES THROUGH InputController.  Holding Alt with a raw
  pydirectinput call outside the lock turns every survival-thread potion
  press into Alt+1, which drinks nothing -- no healing and no chicken for the
  whole sweep.  This was the single most dangerous bug in the original.

* INVENTORY SPACE IS VERIFIED.  Without it, a full inventory means the label
  stays on screen, so the bot re-detects and re-clicks the same item until
  the attempt budget drains.

* NEAREST FIRST.  Taking the first contour found makes the bot teleport past
  a rune to grab a rare on the far side of the room.

* TELEPORTS DO NOT CONSUME THE PICKUP BUDGET.  Approach moves are counted
  separately from pickups.

* GREY (socketed / ethereal base) TIER IS PRESENT.

The rule engine parses a .nip-like subset.  It deliberately only exposes what
the vision layer can actually observe -- label colour and label geometry.
Anything requiring item stats would need the item tooltip read by OCR, which
is a separate problem; see README.
"""

from __future__ import annotations

import math
import os
import re
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

import cv2
import numpy as np

from .config import BotConfig
from .input_controller import InputController
from .logkit import get_logger
from .vision import (ScreenCapture, blank_regions, count_free_inventory_cells,
                     hsv_mask, hud_exclusions)

logger = get_logger("pickit")

QUALITY_ALIASES = {
    "rune": "RUNE_ORANGE", "craft": "RUNE_ORANGE",
    "unique": "UNIQUE_GOLD", "gold": "UNIQUE_GOLD",
    "set": "SET_GREEN", "green": "SET_GREEN",
    "rare": "RARE_YELLOW", "yellow": "RARE_YELLOW",
    "magic": "MAGIC_BLUE", "blue": "MAGIC_BLUE",
    "socket": "SOCKET_GREY", "socketed": "SOCKET_GREY",
    "ethereal": "SOCKET_GREY", "grey": "SOCKET_GREY", "gray": "SOCKET_GREY",
}

_OPS = {
    "==": lambda a, b: a == b,
    "!=": lambda a, b: a != b,
    ">=": lambda a, b: a >= b,
    "<=": lambda a, b: a <= b,
    ">": lambda a, b: a > b,
    "<": lambda a, b: a < b,
}
_COND_RE = re.compile(r"\[(\w+)\]\s*(==|!=|>=|<=|>|<)\s*([A-Za-z0-9_]+)")


@dataclass
class Condition:
    field_name: str
    op: str
    value: str

    def test(self, item: Dict[str, object]) -> bool:
        if self.field_name not in item:
            return False
        actual = item[self.field_name]
        expected: object = self.value
        if isinstance(actual, (int, float)):
            try:
                expected = float(self.value)
            except ValueError:
                return False
            return _OPS[self.op](float(actual), expected)
        norm = QUALITY_ALIASES.get(str(self.value).lower(), str(self.value).upper())
        return _OPS[self.op](str(actual).upper(), norm)


@dataclass
class PickitRule:
    conditions: List[Condition] = field(default_factory=list)
    action: str = "pick"
    priority: int = 50
    enabled: bool = True
    source: str = ""

    def matches(self, item: Dict[str, object]) -> bool:
        return self.enabled and all(c.test(item) for c in self.conditions)


def parse_rule_line(line: str) -> Optional[PickitRule]:
    """Parse one .nip-style line.

        [quality] == unique && [width] >= 32 # [action] == pick && [priority] == 90
    """
    raw = line.strip()
    if not raw or raw.startswith("//") or raw.startswith("#"):
        return None
    body, _, action_part = raw.partition("#")
    conditions = [Condition(m.group(1).lower(), m.group(2), m.group(3))
                  for m in _COND_RE.finditer(body)]
    if not conditions:
        return None
    rule = PickitRule(conditions=conditions, source=raw)
    for m in _COND_RE.finditer(action_part):
        key, value = m.group(1).lower(), m.group(3)
        if key == "action":
            rule.action = value.lower()
        elif key == "priority":
            try:
                rule.priority = int(value)
            except ValueError:
                pass
    return rule


DEFAULT_RULES = """\
// D2R Sorceress default pickit.  One rule per line.
// Observable fields: [quality] [width] [height] [distance]
// Actions: [action] == pick | ignore, and [priority] (higher wins).
[quality] == rune && [width] >= 25      # [action] == pick && [priority] == 100
[quality] == unique && [width] >= 32    # [action] == pick && [priority] == 90
[quality] == set && [width] >= 32       # [action] == pick && [priority] == 80
[quality] == socket && [width] >= 30    # [action] == pick && [priority] == 60
[quality] == rare && [width] >= 35      # [action] == pick && [priority] == 50
[quality] == magic && [width] >= 45     # [action] == ignore && [priority] == 10
"""


def load_rules(path: str) -> List[PickitRule]:
    """Rules from `path`, creating it with DEFAULT_RULES when missing. If the
    file cannot be created (read-only folder) the defaults are used from
    memory rather than crashing the bot at start-up."""
    lines = None
    if not os.path.exists(path):
        try:
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(DEFAULT_RULES)
        except OSError as exc:
            logger.warning("Could not create %s (%s); using the built-in "
                           "default pickit rules", path, exc)
            lines = DEFAULT_RULES.splitlines()
    if lines is None:
        with open(path, "r", encoding="utf-8") as fh:
            lines = fh.read().splitlines()
    rules: List[PickitRule] = []
    for line in lines:
        rule = parse_rule_line(line)
        if rule:
            rules.append(rule)
    return rules


def evaluate(item: Dict[str, object],
             rules: Sequence[PickitRule]) -> Tuple[bool, int, str]:
    """Highest-priority matching rule wins.  Returns (pick?, priority, src)."""
    best: Optional[PickitRule] = None
    for rule in rules:
        if rule.matches(item) and (best is None or rule.priority > best.priority):
            best = rule
    if best is None:
        return (False, 0, "")
    return (best.action == "pick", best.priority, best.source)


@dataclass
class GroundItem:
    quality: str
    x: int
    y: int
    width: int
    height: int
    distance: float
    priority: int = 0
    rule: str = ""


class PickitEngine:
    def __init__(self, cfg: BotConfig, input_ctrl: InputController,
                 capture: ScreenCapture, rules_path: str = "pickit.nip"):
        self.cfg = cfg
        self.input = input_ctrl
        self.capture = capture
        self.rules_path = rules_path
        self.rules = load_rules(rules_path)
        self._attempts: Dict[Tuple[int, int], int] = {}
        self.items_picked = 0
        self.last_rejected_static = 0
        self.free_cells: int = cfg.pickit.inventory_cols * cfg.pickit.inventory_rows

    def reload_rules(self) -> None:
        self.rules = load_rules(self.rules_path)
        logger.info("Loaded %d pickit rules", len(self.rules))

    # ------------------------------------------------------------------
    # Inventory
    # ------------------------------------------------------------------

    def check_inventory_space(self) -> int:
        """Open the inventory, count empty cells, close it."""
        p = self.cfg.pickit
        self.input.press_key(self.cfg.keys.inventory)
        time.sleep(0.30)
        try:
            img = self.capture.grab(self.cfg.inventory_grid)
            self.free_cells = count_free_inventory_cells(
                img, p.inventory_cols, p.inventory_rows, p.empty_cell_value_max)
        except Exception as exc:
            logger.error("inventory read failed: %s", exc)
            self.free_cells = p.inventory_cols * p.inventory_rows
        finally:
            self.input.press_key(self.cfg.keys.inventory)
            time.sleep(0.20)
        logger.info("Inventory: %d free cells", self.free_cells)
        return self.free_cells

    def inventory_full(self) -> bool:
        return self.free_cells < self.cfg.pickit.min_free_inventory_cells

    # ------------------------------------------------------------------
    # Detection
    # ------------------------------------------------------------------

    def grab_viewport(self) -> np.ndarray:
        vp = self.capture.grab(self.cfg.viewport)
        return blank_regions(vp, self.cfg.viewport, hud_exclusions(self.cfg))

    @staticmethod
    def _static_overlay(baseline_hsv: Optional[np.ndarray], rng,
                        x: int, y: int, w: int, h: int,
                        lit_now: int) -> bool:
        """True if this 'label' was already there before Alt was pressed.

        Ground-item labels only exist while Alt is held. Text drawn by the
        HUD -- NPC names on the corner minimap ("Gheed" was picked up as a
        unique item on 2026-11-15), the area name, waypoint names -- is there
        either way. So a label whose pixels are present in the no-Alt frame
        is not an item.
        """
        if baseline_hsv is None or lit_now <= 0:
            return False
        patch = baseline_hsv[max(0, y - 2):y + h + 2, max(0, x - 2):x + w + 2]
        if patch.size == 0:
            return False
        lit_before = int(np.count_nonzero(hsv_mask(patch, rng)))
        return lit_before >= 0.5 * lit_now

    @staticmethod
    def ring_dark_fraction(vp_hsv: np.ndarray, x: int, y: int, w: int,
                           h: int, pad: int = 4, vmax: int = 70) -> float:
        """Share of dark pixels in a `pad`-wide ring around a box."""
        H, W = vp_hsv.shape[:2]
        x0, y0 = max(0, x - pad), max(0, y - pad)
        x1, y1 = min(W, x + w + pad), min(H, y + h + pad)
        v = vp_hsv[y0:y1, x0:x1, 2]
        if v.size == 0:
            return 0.0
        inner = np.zeros(v.shape, bool)
        inner[y - y0:y - y0 + h, x - x0:x - x0 + w] = True
        ring = v[~inner]
        return float((ring < vmax).mean()) if ring.size else 0.0

    def detect_items(self, baseline: Optional[np.ndarray] = None,
                     frame: Optional[np.ndarray] = None
                     ) -> List[GroundItem]:
        """Find ground-item labels.  `baseline` = viewport with labels OFF."""
        p = self.cfg.pickit
        vp = frame if frame is not None else self.grab_viewport()
        hsv = cv2.cvtColor(vp, cv2.COLOR_BGR2HSV)
        base_hsv = (cv2.cvtColor(baseline, cv2.COLOR_BGR2HSV)
                    if baseline is not None else None)
        px, py = self.cfg.player_center_x, self.cfg.player_center_y
        found: List[GroundItem] = []
        rejected_static = 0

        # A wide, short kernel welds the individual glyphs of a label into one
        # box so its width is a usable proxy for the item name's length.
        kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (14, 3))

        for quality, rng in self.cfg.loot_hsv.items():
            mask = hsv_mask(hsv, rng)
            closed = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)
            contours, _ = cv2.findContours(closed, cv2.RETR_EXTERNAL,
                                           cv2.CHAIN_APPROX_SIMPLE)
            for cnt in contours:
                x, y, w, h = cv2.boundingRect(cnt)
                if not (p.label_min_height <= h <= p.label_max_height):
                    continue
                lit_now = int(np.count_nonzero(mask[y:y + h, x:x + w]))
                if w < p.label_min_aspect * h:
                    continue                  # round blob: glow, not text
                if lit_now > p.label_max_fill * w * h:
                    continue                  # solid fill: not glyph strokes
                if self.ring_dark_fraction(hsv, x, y, w, h) \
                        < p.label_ring_dark_min:
                    continue                  # no dark label box around it
                if self._static_overlay(base_hsv, rng, x, y, w, h, lit_now):
                    rejected_static += 1
                    continue
                ix = self.cfg.viewport.left + x + w // 2
                iy = self.cfg.viewport.top + y + h // 2
                dist = math.hypot(ix - px, iy - py)
                item = {"quality": quality, "width": w, "height": h,
                        "distance": dist}
                pick, priority, rule = evaluate(item, self.rules)
                if not pick:
                    continue
                found.append(GroundItem(quality, ix, iy, w, h, dist,
                                        priority, rule))
        if rejected_static:
            logger.debug("Ignored %d label(s) visible without Alt (HUD/minimap "
                         "text, not items)", rejected_static)
        self.last_rejected_static = rejected_static
        # Highest priority first, then nearest -- so a rune across the room
        # still beats a rare at your feet, but two equals go nearest-first.
        found.sort(key=lambda i: (-i.priority, i.distance))
        return found

    # ------------------------------------------------------------------
    # Sweep
    # ------------------------------------------------------------------

    def _key(self, item: GroundItem) -> Tuple[int, int]:
        return (item.x // 24, item.y // 24)

    @property
    def _toggle_mode(self) -> bool:
        return str(self.cfg.pickit.show_items_mode).lower() == "toggle"

    def _labels_on(self) -> None:
        if self._toggle_mode:
            self.input.press_key(self.cfg.keys.show_items)
        else:
            self.input.hold_key(self.cfg.keys.show_items)

    def _labels_off(self) -> None:
        if self._toggle_mode:
            self.input.press_key(self.cfg.keys.show_items)
        else:
            self.input.release_key(self.cfg.keys.show_items)

    def _reveal(self) -> np.ndarray:
        """Turn labels on; return a viewport frame with labels OFF.

        In toggle mode the starting state is unknown (labels may have been
        left on). One tap either shows them or hides them, so compare the
        frames: if the frame BEFORE the tap had the labels, we just switched
        them off -- tap again, and the post-tap frame is the labels-off one.
        """
        before = self.grab_viewport()
        self._labels_on()
        time.sleep(0.15)
        if not self._toggle_mode:
            return before
        after = self.grab_viewport()
        shown_now = len(self.detect_items(baseline=before, frame=after))
        shown_before = len(self.detect_items(baseline=after, frame=before))
        if shown_before > shown_now:
            logger.info("Item labels were already on (toggle mode); "
                        "switching them back on")
            self._labels_on()
            time.sleep(0.15)
            # They were on when we arrived: leave them on when we finish.
            self._leave_on = True
            return after
        return before

    def sweep(self) -> int:
        """Reveal labels, then collect everything the rules want.

        Labels are left the way they were found. In toggle mode the user
        plays with them ON; the old ending tap switched them off every sweep.
        """
        p = self.cfg.pickit
        self._leave_on = False
        picked = 0
        approaches = 0
        max_approaches = p.max_pickups_per_sweep * 2

        if self.inventory_full():
            logger.warning("Skipping loot sweep: inventory is full "
                           "(%d free)", self.free_cells)
            return 0

        baseline = self._reveal()             # labels-off frame: HUD only
        try:
            while picked < p.max_pickups_per_sweep and approaches < max_approaches:
                if self.input.yield_if_priority():
                    logger.info("Loot sweep yielding to emergency")
                    break

                items = [i for i in self.detect_items(baseline)
                         if self._attempts.get(self._key(i), 0)
                         < p.max_attempts_per_item]
                if not items:
                    break

                target = items[0]
                key = self._key(target)
                self._attempts[key] = self._attempts.get(key, 0) + 1

                logger.info("[PICKIT] %s w=%d at (%d,%d) %.0fpx  <- %s",
                            target.quality, target.width, target.x, target.y,
                            target.distance, target.rule or "default")

                if target.distance > p.pickup_range_px:
                    # Approach moves are counted separately so a distant item
                    # cannot eat the whole pickup budget. Alt comes OFF for
                    # the move: a skill hotkey with Alt down is a window
                    # command (Alt+F4 closed the game on 2026-11-15). The
                    # input layer guards this too; this is the second lock.
                    self._labels_off()
                    self.input.cast_at(self.cfg.keys.teleport,
                                       target.x, target.y)
                    time.sleep(self.cfg.timing.teleport_sec())
                    approaches += 1
                    # The screen moved: re-take the labels-off baseline.
                    time.sleep(0.1)
                    baseline = self.grab_viewport()
                    self._labels_on()
                    time.sleep(0.15)
                    continue

                self.input.click(target.x, target.y, button="left")
                time.sleep(0.35)
                picked += 1
                self.free_cells = max(0, self.free_cells - 1)
                if self.inventory_full():
                    logger.warning("Inventory filled mid-sweep; stopping")
                    break
        finally:
            if not (self._toggle_mode and self._leave_on):
                self._labels_off()

        self.items_picked += picked
        self._attempts.clear()
        return picked
