"""
In-game calibration: hover a corner, press INSERT, hover the other, press INSERT.

Why not a drag-a-box window (cv2.selectROI)?  Because D2R runs fullscreen.
The OpenCV window opened from a background thread lands BEHIND the game, so
on 2026-11-15 the picker never appeared, no region was ever saved, and the
"preview" button kept showing the old default box -- with a full-range colour
mask, so it always reported 100% lit no matter where you pointed.

Everything here is triggered from INSIDE the game with the INSERT hotkey, and the
result is written to a PNG (diagnostics/calibration/<name>.png) that the GUI
displays in its own window and that Claude can read from disk.
"""

from __future__ import annotations

import os
import time
from typing import Dict, Optional, Tuple

import cv2
import numpy as np

from .config import BotConfig, ROI
from .logkit import get_logger

logger = get_logger("calibrate")

# Regions where a colour mask means something. Everything else gets a plain
# zoomed crop: the question there is "is the box in the right place".
def mask_range(cfg: BotConfig, name: str):
    return {
        "hp_globe": cfg.hsv_hp_red_low,
        "mana_globe": cfg.hsv_mana_blue,
        "merc_hp": cfg.hsv_merc_low,
    }.get(name)


HINTS = {
    "char_level_roi": "Open the CHARACTER SCREEN (C) first -- the level number "
                      "is only drawn while it is open.",
    "inventory_grid": "Open the INVENTORY (I) first.",
    "merc_panel": "Open the MERCENARY panel (O) first.",
    "merc_hp": "Box the merc's life bar under the portrait (top left).",
    "belt_roi": "Box the four belt slots right of the skill bar.",
}


def roi_from_corners(p1: Tuple[int, int], p2: Tuple[int, int],
                     screen_w: int, screen_h: int,
                     min_size: int = 4) -> Optional[ROI]:
    """Two cursor points, in either order, -> a clamped ROI (or None)."""
    x0, x1 = sorted((int(p1[0]), int(p2[0])))
    y0, y1 = sorted((int(p1[1]), int(p2[1])))
    x0, y0 = max(0, x0), max(0, y0)
    x1, y1 = min(screen_w, x1), min(screen_h, y1)
    if x1 - x0 < min_size or y1 - y0 < min_size:
        return None
    return ROI(y0, x0, x1 - x0, y1 - y0)


def calibration_dir(root: str) -> str:
    path = os.path.join(root, "diagnostics", "calibration")
    os.makedirs(path, exist_ok=True)
    return path


def render_preview(screen: np.ndarray, cfg: BotConfig, name: str, roi: ROI,
                   out_path: str, title: str = "") -> Dict[str, object]:
    """Write one PNG: the whole screen with the box drawn, plus a zoomed crop
    (and its colour mask, where one applies).  Returns a small summary."""
    canvas = screen.copy()
    cv2.rectangle(canvas, (roi.left, roi.top),
                  (roi.left + roi.width, roi.top + roi.height), (0, 255, 255), 3)
    scale = 960.0 / canvas.shape[1]
    thumb = cv2.resize(canvas, None, fx=scale, fy=scale,
                       interpolation=cv2.INTER_AREA)

    crop = screen[roi.top:roi.top + roi.height, roi.left:roi.left + roi.width]
    info: Dict[str, object] = {"name": name, "roi": roi.__dict__.copy(),
                               "path": out_path}
    panels = [crop]
    rng = mask_range(cfg, name)
    if rng is not None and crop.size:
        hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
        mask = cv2.inRange(hsv, np.array(rng[0], np.uint8),
                           np.array(rng[1], np.uint8))
        lit = int(np.count_nonzero(mask))
        info.update(lit=lit, total=int(mask.size),
                    lit_pct=round(100.0 * lit / max(1, mask.size), 1))
        panels.append(cv2.cvtColor(mask, cv2.COLOR_GRAY2BGR))
    strip = np.hstack(panels) if crop.size else np.zeros((40, 200, 3), np.uint8)
    zoom = max(1, min(8, int(260 / max(1, strip.shape[0]))))
    strip = cv2.resize(strip, None, fx=zoom, fy=zoom,
                       interpolation=cv2.INTER_NEAREST)
    if strip.shape[1] > 960:
        f = 960.0 / strip.shape[1]
        strip = cv2.resize(strip, None, fx=f, fy=f,
                           interpolation=cv2.INTER_AREA)
    pad = np.zeros((strip.shape[0], 960 - strip.shape[1], 3), np.uint8)
    strip = np.hstack([strip, pad])

    label = title or name
    text = (f"{label}: top={roi.top} left={roi.left} "
            f"{roi.width}x{roi.height}")
    if "lit_pct" in info:
        text += f"   mask lit {info['lit_pct']}%"
    bar = np.zeros((30, 960, 3), np.uint8)
    cv2.putText(bar, text, (8, 21), cv2.FONT_HERSHEY_SIMPLEX, 0.55,
                (235, 235, 235), 1, cv2.LINE_AA)
    out = np.vstack([bar, thumb, strip])
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    cv2.imwrite(out_path, out)
    info["written_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    return info
