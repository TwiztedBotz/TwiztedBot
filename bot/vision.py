"""
Screen capture and computer-vision measurement.

Design notes on the fixes applied here versus a naive implementation:

* Globe fill is measured by PIXEL COUNT against a calibrated full-globe
  reference, not by liquid height.  The HP/Mana orbs are spherical, so fill
  height is not linear in actual HP -- a height-based reading at "50%" does
  not correspond to 50% life.  Counting lit pixels against the full-orb count
  is geometry-independent and needs no trigonometry.

* The red HP mask uses two hue ranges because red wraps around 0/180 in
  OpenCV's HSV space.

* Minimap walls are DILATED BEFORE DOWNSAMPLING.  A 1px wall line sampled
  with INTER_NEAREST survives only when it happens to land on a sampled row
  (measured: 2 of 8 vertical offsets).  Dilate + INTER_AREA + threshold
  catches 8 of 8.
"""

from __future__ import annotations

import glob
import os
import threading
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

import cv2
import numpy as np

try:
    import mss
    _HAS_MSS = True
except Exception:                                    # pragma: no cover
    mss = None
    _HAS_MSS = False

from .config import BotConfig, ROI, HSVRange


# --------------------------------------------------------------------------
# Low-level helpers (pure functions -- unit tested)
# --------------------------------------------------------------------------


def hsv_mask(hsv: np.ndarray, rng: HSVRange) -> np.ndarray:
    lo, hi = rng
    return cv2.inRange(hsv, np.array(lo, np.uint8), np.array(hi, np.uint8))


def dual_hsv_mask(hsv: np.ndarray, a: HSVRange, b: HSVRange) -> np.ndarray:
    return cv2.bitwise_or(hsv_mask(hsv, a), hsv_mask(hsv, b))


def ellipse_area_px(width: int, height: int) -> float:
    """Pixel area of the largest ellipse inscribed in a w x h box."""
    return np.pi * (width / 2.0) * (height / 2.0)


def globe_fill_pct(mask: np.ndarray, full_pixels: int) -> float:
    """Fill percentage by lit-pixel count.

    `full_pixels` is the count captured at 100% via calibration.  When it is
    unset we fall back to the inscribed-ellipse area, which assumes the ROI
    tightly bounds a circular orb.
    """
    lit = int(np.count_nonzero(mask))
    reference = full_pixels if full_pixels > 0 else ellipse_area_px(
        mask.shape[1], mask.shape[0])
    if reference <= 0:
        return 0.0
    return round(float(min(100.0, max(0.0, 100.0 * lit / reference))), 1)


def bar_fill_pct(mask: np.ndarray, min_col_ratio: float = 0.3) -> float:
    """Horizontal bar fill, used for the mercenary life bar."""
    if mask.size == 0:
        return 0.0
    col_counts = np.count_nonzero(mask, axis=0)
    active = np.where(col_counts > (mask.shape[0] * min_col_ratio))[0]
    if len(active) == 0:
        return 0.0
    # +1 so a bar lit all the way to the final column reads 100%, not 98.9%.
    return round(float(min(100.0, 100.0 * (active[-1] + 1) / mask.shape[1])), 1)


def extract_walkability(minimap_bgr: np.ndarray, grid_w: int, grid_h: int,
                        luma_threshold: int = 115, dilate_px: int = 3,
                        cell_threshold: int = 30) -> np.ndarray:
    """Downsample the minimap into a walkability matrix (0=free, 1=wall)."""
    gray = cv2.cvtColor(minimap_bgr, cv2.COLOR_BGR2GRAY)
    _, thresh = cv2.threshold(gray, luma_threshold, 255, cv2.THRESH_BINARY)
    if dilate_px > 0:
        kernel = np.ones((dilate_px, dilate_px), np.uint8)
        thresh = cv2.dilate(thresh, kernel, iterations=1)
    # INTER_AREA averages the block, so any wall pixel inside it contributes.
    small = cv2.resize(thresh, (grid_w, grid_h), interpolation=cv2.INTER_AREA)
    grid = (small > cell_threshold).astype(np.uint8)
    # The player's own tile is always walkable -- the player marker is bright
    # and would otherwise wall us in at our own position.
    grid[grid_h // 2, grid_w // 2] = 0
    return grid


def extract_automap_overlay(viewport_bgr: np.ndarray, grid_w: int, grid_h: int,
                            hsv_low, hsv_high, dilate_px: int = 3,
                            cell_threshold: int = 25) -> np.ndarray:
    """Walkability grid from D2R's world-space automap overlay.

    The overlay is drawn in the same isometric projection as the scene, so a
    wall line at viewport pixel (x, y) marks a wall at that screen position.
    That makes the grid a straight downsample of the viewport -- no rotation,
    no scale factor to guess, which is where a corner-minimap approach loses
    most of its accuracy.

    Caveat worth knowing: the overlay's orange is close to torchlight and
    fire, so expect phantom walls near braziers until the hue range is
    narrowed on your own capture.
    """
    hsv = cv2.cvtColor(viewport_bgr, cv2.COLOR_BGR2HSV)
    mask = cv2.inRange(hsv, np.array(hsv_low, np.uint8),
                       np.array(hsv_high, np.uint8))
    if dilate_px > 0:
        mask = cv2.dilate(mask, np.ones((dilate_px, dilate_px), np.uint8))
    small = cv2.resize(mask, (grid_w, grid_h), interpolation=cv2.INTER_AREA)
    return (small > cell_threshold).astype(np.uint8)


def hud_exclusions(cfg) -> List["ROI"]:
    """Screen areas that are HUD, not game world, inside the viewport.

    Colour detectors scan the viewport, and the HUD draws gold and orange
    text on top of it: the area name and clock (top right) and the merc
    portrait (top left). The corner minimap is NOT listed: it covers a
    quarter of the play area, and blanking it would hide real monsters and
    items there. Item labels get a different test instead (see
    PickitEngine.detect_items: a label must appear only while Alt is held).
    """
    from .config import ROI
    w, h = cfg.screen_width, cfg.screen_height
    right = int(w * 0.86)
    return [
        ROI(0, right, w - right, int(h * 0.10)),          # area name + clock
        ROI(0, 0, int(w * 0.075), int(h * 0.13)),         # merc portrait/bar
    ]


def blank_regions(frame: np.ndarray, frame_roi, regions) -> np.ndarray:
    """Black out `regions` (screen coords) inside a frame grabbed at frame_roi."""
    for r in regions:
        x0 = max(0, r.left - frame_roi.left)
        y0 = max(0, r.top - frame_roi.top)
        x1 = min(frame.shape[1], r.left + r.width - frame_roi.left)
        y1 = min(frame.shape[0], r.top + r.height - frame_roi.top)
        if x1 > x0 and y1 > y0:
            frame[y0:y1, x0:x1] = 0
    return frame


@dataclass
class Blob:
    x: int
    y: int
    area: int


@dataclass
class Cluster:
    x: int
    y: int
    count: int
    area: int
    distance_px: float = 0.0


def find_blobs(mask: np.ndarray, min_area: int, max_area: int) -> List[Blob]:
    """Connected components of a binary mask, filtered by area."""
    num, _labels, stats, centroids = cv2.connectedComponentsWithStats(
        mask, connectivity=8)
    out: List[Blob] = []
    for i in range(1, num):                      # 0 is background
        area = int(stats[i, cv2.CC_STAT_AREA])
        if min_area < area < max_area:
            cx, cy = centroids[i]
            out.append(Blob(int(cx), int(cy), area))
    return out


def cluster_blobs(blobs: List[Blob], merge_radius: int) -> List[Cluster]:
    """Greedy single-link clustering.

    A plain arithmetic mean over every blob on screen -- which is what a naive
    implementation does -- puts the centroid BETWEEN two separate packs, i.e.
    on empty ground.  Worse, the kite vector computed from that phantom point
    can send you into one of the packs.  Grouping first lets callers pick the
    nearest cluster to flee and the densest cluster to nuke.
    """
    unassigned = list(blobs)
    clusters: List[Cluster] = []
    r2 = merge_radius * merge_radius
    while unassigned:
        seed = unassigned.pop()
        members = [seed]
        changed = True
        while changed:
            changed = False
            for b in list(unassigned):
                for m in members:
                    if (b.x - m.x) ** 2 + (b.y - m.y) ** 2 <= r2:
                        members.append(b)
                        unassigned.remove(b)
                        changed = True
                        break
        total_area = sum(m.area for m in members)
        cx = int(sum(m.x * m.area for m in members) / max(1, total_area))
        cy = int(sum(m.y * m.area for m in members) / max(1, total_area))
        clusters.append(Cluster(cx, cy, len(members), total_area))
    return clusters


def count_free_inventory_cells(inv_bgr: np.ndarray, cols: int, rows: int,
                               value_max: int) -> int:
    """Sample each inventory cell centre; dark cells are empty."""
    if inv_bgr.size == 0:
        return 0
    h, w = inv_bgr.shape[:2]
    cell_w, cell_h = w / cols, h / rows
    hsv = cv2.cvtColor(inv_bgr, cv2.COLOR_BGR2HSV)
    free = 0
    patch = max(2, int(min(cell_w, cell_h) * 0.25))
    for r in range(rows):
        for c in range(cols):
            cx = int((c + 0.5) * cell_w)
            cy = int((r + 0.5) * cell_h)
            y0, y1 = max(0, cy - patch), min(h, cy + patch)
            x0, x1 = max(0, cx - patch), min(w, cx + patch)
            region = hsv[y0:y1, x0:x1, 2]
            if region.size and float(np.median(region)) <= value_max:
                free += 1
    return free


# --------------------------------------------------------------------------
# Template matching
# --------------------------------------------------------------------------


@dataclass
class Match:
    name: str
    x: int
    y: int
    score: float


class TemplateStore:
    """Loads templates/*.png once and matches them against captures.

    Templates are how the bot finds things colour alone cannot identify: the
    Save & Exit button, waypoint icons, NPCs, dialogue options, act portals.
    Capture them with the GUI's Template Capture tool; missing templates are
    reported rather than crashing a run.
    """

    def __init__(self, directory: str):
        self.directory = directory
        self._cache: Dict[str, np.ndarray] = {}
        self._digits: Dict[str, np.ndarray] = {}
        self.reload()

    def reload(self) -> None:
        self._cache.clear()
        self._digits.clear()
        if not os.path.isdir(self.directory):
            return
        for path in glob.glob(os.path.join(self.directory, "**", "*.png"),
                              recursive=True):
            rel = os.path.relpath(path, self.directory)
            name = os.path.splitext(rel)[0].replace(os.sep, "/")
            img = cv2.imread(path, cv2.IMREAD_COLOR)
            if img is None:
                continue
            self._cache[name] = img
            if name.startswith("digits/"):
                self._digits[os.path.basename(name)] = img

    def has(self, name: str) -> bool:
        return name in self._cache

    def names(self) -> List[str]:
        return sorted(self._cache.keys())

    def missing(self, required: List[str]) -> List[str]:
        return [n for n in required if n not in self._cache]

    def find(self, haystack_bgr: np.ndarray, name: str,
             threshold: float = 0.80) -> Optional[Match]:
        tpl = self._cache.get(name)
        if tpl is None or haystack_bgr.size == 0:
            return None
        th, tw = tpl.shape[:2]
        hh, hw = haystack_bgr.shape[:2]
        if th > hh or tw > hw:
            return None
        res = cv2.matchTemplate(haystack_bgr, tpl, cv2.TM_CCOEFF_NORMED)
        _, max_val, _, max_loc = cv2.minMaxLoc(res)
        if max_val < threshold:
            return None
        return Match(name, max_loc[0] + tw // 2, max_loc[1] + th // 2,
                     float(max_val))

    def find_best(self, haystack_bgr: np.ndarray, names: List[str],
                  threshold: float = 0.80) -> Optional[Match]:
        best: Optional[Match] = None
        for n in names:
            m = self.find(haystack_bgr, n, threshold)
            if m and (best is None or m.score > best.score):
                best = m
        return best

    def read_digits(self, roi_bgr: np.ndarray,
                    threshold: float = 0.72) -> Optional[int]:
        """Read a small integer (character level) using digits/0..9.png.

        Scans left-to-right collecting the best digit match at each x.
        """
        if not self._digits or roi_bgr.size == 0:
            return None
        found: List[Tuple[int, str]] = []
        for label, tpl in self._digits.items():
            th, tw = tpl.shape[:2]
            if th > roi_bgr.shape[0] or tw > roi_bgr.shape[1]:
                continue
            res = cv2.matchTemplate(roi_bgr, tpl, cv2.TM_CCOEFF_NORMED)
            ys, xs = np.where(res >= threshold)
            for x in xs:
                found.append((int(x), label))
        if not found:
            return None
        # Deduplicate overlapping hits, keeping leftmost per cluster
        found.sort()
        picked: List[Tuple[int, str]] = []
        for x, label in found:
            if picked and x - picked[-1][0] < 6:
                continue
            picked.append((x, label))
        text = "".join(lbl for _, lbl in picked)
        try:
            return int(text)
        except ValueError:
            return None


# --------------------------------------------------------------------------
# Screen capture
# --------------------------------------------------------------------------


class ScreenCapture:
    """Thread-local mss instances.  mss handles are not thread-safe, so each
    thread that captures gets its own."""

    def __init__(self):
        self._local = threading.local()

    @property
    def sct(self):
        if not _HAS_MSS:
            raise RuntimeError("mss is not installed; screen capture is "
                               "unavailable on this platform.")
        if not hasattr(self._local, "sct"):
            self._local.sct = mss.mss()
        return self._local.sct

    def grab(self, roi: ROI) -> np.ndarray:
        """Capture an ROI as BGR.  mss returns BGRA; drop the alpha."""
        raw = self.sct.grab(roi.as_mss())
        return np.array(raw)[:, :, :3]

    def monitor_size(self) -> Optional[Tuple[int, int]]:
        """(width, height) of the primary monitor in real device pixels.

        This is what the ROI fractions get resolved against, so the same
        profile works at any resolution without re-picking every region.
        """
        try:
            mon = self.sct.monitors[1]      # [0] is the virtual union of all
            return int(mon["width"]), int(mon["height"])
        except Exception:
            return None

    def grab_point(self, x: int, y: int, size: int = 3) -> np.ndarray:
        half = size // 2
        roi = ROI(max(0, y - half), max(0, x - half), size, size)
        return self.grab(roi)


class Telemetry:
    """Measures the HUD.  One instance per bot; safe to call from any thread
    because it holds no mutable capture state of its own."""

    def __init__(self, cfg: BotConfig, capture: ScreenCapture):
        self.cfg = cfg
        self.capture = capture

    def hp_mask(self, globe_bgr: np.ndarray) -> np.ndarray:
        hsv = cv2.cvtColor(globe_bgr, cv2.COLOR_BGR2HSV)
        return dual_hsv_mask(hsv, self.cfg.hsv_hp_red_low,
                             self.cfg.hsv_hp_red_high)

    def mana_mask(self, globe_bgr: np.ndarray) -> np.ndarray:
        hsv = cv2.cvtColor(globe_bgr, cv2.COLOR_BGR2HSV)
        return hsv_mask(hsv, self.cfg.hsv_mana_blue)

    def merc_mask(self, bar_bgr: np.ndarray) -> np.ndarray:
        hsv = cv2.cvtColor(bar_bgr, cv2.COLOR_BGR2HSV)
        return dual_hsv_mask(hsv, self.cfg.hsv_merc_low,
                             self.cfg.hsv_merc_high)

    def read_hp(self) -> float:
        img = self.capture.grab(self.cfg.hp_globe)
        return globe_fill_pct(self.hp_mask(img), self.cfg.hp_globe_full_pixels)

    def read_mana(self) -> float:
        img = self.capture.grab(self.cfg.mana_globe)
        return globe_fill_pct(self.mana_mask(img),
                              self.cfg.mana_globe_full_pixels)

    def read_merc(self) -> float:
        img = self.capture.grab(self.cfg.merc_hp)
        return bar_fill_pct(self.merc_mask(img))

    def measure_full_globes(self) -> Tuple[int, int]:
        """Calibration: call at 100% HP/Mana to record reference counts."""
        hp = int(np.count_nonzero(self.hp_mask(
            self.capture.grab(self.cfg.hp_globe))))
        mana = int(np.count_nonzero(self.mana_mask(
            self.capture.grab(self.cfg.mana_globe))))
        return hp, mana

    def probe_pixel(self, x: int, y: int) -> Dict[str, Tuple[int, int, int]]:
        img = self.capture.grab_point(x, y, 3)
        hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
        b, g, r = (int(v) for v in img[1, 1])
        h, s, v = (int(c) for c in hsv[1, 1])
        return {"bgr": (b, g, r), "rgb": (r, g, b), "hsv": (h, s, v)}
