"""
Isometric navigation: minimap grid, A*, and teleport hop slicing.

Fixes over a naive implementation:

* BIDIRECTIONAL TRANSFORM.  `screen_to_grid` exists alongside
  `grid_to_screen`, so an object detected on screen can become a pathfinding
  goal.  Without it the objective has to be a hardcoded vector.

* GOAL SNAPPING.  If the requested goal cell is marked as wall, A* can never
  reach it and exhausts the whole grid.  We snap to the nearest walkable cell
  first.

* NO BLIND FALLBACK.  Returning `[start, goal]` when the search fails means
  teleporting straight at terrain you just proved unreachable.  Here failure
  returns an empty path and the caller does a short probe hop instead.

* CLOSED SET.  Prevents re-expansion; A* on an 80x60 grid stays sub-millisecond.
"""

from __future__ import annotations

import heapq
import math
import random
from dataclasses import dataclass
from typing import List, Optional, Tuple

import cv2
import numpy as np

from .config import BotConfig
from .input_controller import InputController
from .logkit import get_logger
from .vision import (ScreenCapture, extract_automap_overlay,
                     extract_walkability)

logger = get_logger("nav")

Cell = Tuple[int, int]

NEIGHBOURS: List[Tuple[int, int]] = [
    (0, 1), (1, 0), (0, -1), (-1, 0),
    (1, 1), (1, -1), (-1, 1), (-1, -1),
]
DIAG_COST = math.sqrt(2.0)


def heuristic(a: Cell, b: Cell) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def snap_to_walkable(grid: np.ndarray, cell: Cell,
                     max_radius: int = 12) -> Optional[Cell]:
    """Nearest walkable cell to `cell`, searched in expanding rings."""
    h, w = grid.shape
    gx, gy = cell
    gx = max(0, min(w - 1, gx))
    gy = max(0, min(h - 1, gy))
    if grid[gy, gx] == 0:
        return (gx, gy)
    for r in range(1, max_radius + 1):
        for dy in range(-r, r + 1):
            for dx in range(-r, r + 1):
                if max(abs(dx), abs(dy)) != r:
                    continue
                nx, ny = gx + dx, gy + dy
                if 0 <= nx < w and 0 <= ny < h and grid[ny, nx] == 0:
                    return (nx, ny)
    return None


def astar(grid: np.ndarray, start: Cell, goal: Cell,
          goal_tolerance: float = 2.0) -> List[Cell]:
    """8-directional A*.  Returns [] when no path exists."""
    h, w = grid.shape
    if not (0 <= start[0] < w and 0 <= start[1] < h):
        return []
    snapped = snap_to_walkable(grid, goal)
    if snapped is None:
        return []
    goal = snapped

    open_heap: List[Tuple[float, Cell]] = [(0.0, start)]
    came_from: dict = {}
    g_score: dict = {start: 0.0}
    closed = set()

    while open_heap:
        _, current = heapq.heappop(open_heap)
        if current in closed:
            continue
        closed.add(current)

        if current == goal or heuristic(current, goal) <= goal_tolerance:
            path = [current]
            while current in came_from:
                current = came_from[current]
                path.append(current)
            path.reverse()
            return path

        cx, cy = current
        for dx, dy in NEIGHBOURS:
            nx, ny = cx + dx, cy + dy
            if not (0 <= nx < w and 0 <= ny < h):
                continue
            if grid[ny, nx] == 1:
                continue
            # Disallow cutting a diagonal through two walls
            if dx and dy and grid[cy, nx] == 1 and grid[ny, cx] == 1:
                continue
            step = DIAG_COST if (dx and dy) else 1.0
            tentative = g_score[current] + step
            if tentative < g_score.get((nx, ny), float("inf")):
                came_from[(nx, ny)] = current
                g_score[(nx, ny)] = tentative
                heapq.heappush(
                    open_heap, (tentative + heuristic((nx, ny), goal), (nx, ny)))
    return []


@dataclass
class HopResult:
    moved: bool
    reached: bool
    stuck: bool
    target_screen: Optional[Tuple[int, int]] = None
    path_len: int = 0


class IsometricNavigator:
    def __init__(self, cfg: BotConfig, input_ctrl: InputController,
                 capture: ScreenCapture):
        self.cfg = cfg
        self.input = input_ctrl
        self.capture = capture
        self.stuck_counter = 0
        self._last_signature: Optional[np.ndarray] = None
        self._last_heading: float = 0.0

    # ------------------------------------------------------------------
    # Coordinate transforms
    # ------------------------------------------------------------------

    @property
    def _cell_size(self) -> Tuple[float, float]:
        vp = self.cfg.viewport
        return (vp.width / self.cfg.nav.grid_w, vp.height / self.cfg.nav.grid_h)

    @property
    def grid_center(self) -> Cell:
        """The player's own cell.

        In overlay mode this is wherever the player renders inside the
        viewport, which is not the middle of the grid -- the bottom HUD
        pushes the optical centre up. In corner-minimap mode the player is
        at the middle of the minimap by definition.
        """
        if self.cfg.nav.automap_overlay:
            return self.screen_to_grid(self.cfg.player_center_x,
                                       self.cfg.player_center_y)
        return (self.cfg.nav.grid_w // 2, self.cfg.nav.grid_h // 2)

    def grid_to_screen(self, gx: int, gy: int) -> Tuple[int, int]:
        if self.cfg.nav.automap_overlay:
            cw, ch = self._cell_size
            vp = self.cfg.viewport
            return (int(vp.left + (gx + 0.5) * cw),
                    int(vp.top + (gy + 0.5) * ch))
        cx, cy = (self.cfg.nav.grid_w // 2, self.cfg.nav.grid_h // 2)
        sx = int(self.cfg.player_center_x + (gx - cx) * self.cfg.nav.scale_x)
        sy = int(self.cfg.player_center_y + (gy - cy) * self.cfg.nav.scale_y)
        return sx, sy

    def screen_to_grid(self, sx: int, sy: int) -> Cell:
        """Inverse of grid_to_screen, clamped into the grid."""
        if self.cfg.nav.automap_overlay:
            cw, ch = self._cell_size
            vp = self.cfg.viewport
            gx = int((sx - vp.left) / cw)
            gy = int((sy - vp.top) / ch)
        else:
            cx, cy = (self.cfg.nav.grid_w // 2, self.cfg.nav.grid_h // 2)
            gx = int(round(cx + (sx - self.cfg.player_center_x)
                           / self.cfg.nav.scale_x))
            gy = int(round(cy + (sy - self.cfg.player_center_y)
                           / self.cfg.nav.scale_y))
        gx = max(0, min(self.cfg.nav.grid_w - 1, gx))
        gy = max(0, min(self.cfg.nav.grid_h - 1, gy))
        return gx, gy

    # ------------------------------------------------------------------

    def read_grid(self) -> Tuple[np.ndarray, np.ndarray]:
        if self.cfg.nav.automap_overlay:
            frame = self.capture.grab(self.cfg.viewport)
            low, high = self.cfg.nav.hsv_automap_wall
            grid = extract_automap_overlay(
                frame, self.cfg.nav.grid_w, self.cfg.nav.grid_h, low, high,
                self.cfg.nav.wall_dilate_px, self.cfg.nav.wall_cell_threshold)
        else:
            frame = self.capture.grab(self.cfg.minimap)
            grid = extract_walkability(
                frame, self.cfg.nav.grid_w, self.cfg.nav.grid_h,
                self.cfg.nav.wall_luma_threshold,
                self.cfg.nav.wall_dilate_px,
                self.cfg.nav.wall_cell_threshold)
        # The player's own cell is always walkable; the player sprite and
        # the map marker both sit there and would otherwise wall us in.
        gx, gy = self.grid_center
        grid[gy, gx] = 0
        return grid, frame

    def _update_stuck(self, minimap_bgr: np.ndarray) -> bool:
        sig = cv2.resize(cv2.cvtColor(minimap_bgr, cv2.COLOR_BGR2GRAY), (16, 16))
        if self._last_signature is not None:
            diff = float(np.mean(cv2.absdiff(sig, self._last_signature)))
            if diff < self.cfg.nav.stuck_diff_threshold:
                self.stuck_counter += 1
            else:
                self.stuck_counter = 0
        self._last_signature = sig
        return self.stuck_counter >= self.cfg.nav.stuck_frames_before_recovery

    def recovery_hop(self) -> None:
        """Sidestep 90 degrees from the last heading.

        A fully random 360-degree hop can send you straight back into the
        obstacle you just failed to pass; a perpendicular step is what
        actually clears a corner or a doorway.
        """
        turn = math.pi / 2 * random.choice((1, -1))
        angle = self._last_heading + turn
        radius = 320
        rx = int(self.cfg.player_center_x + math.cos(angle) * radius)
        ry = int(self.cfg.player_center_y + math.sin(angle) * radius * 0.75)
        logger.warning("Stuck -> 90-degree recovery hop at %.0f deg",
                       math.degrees(angle) % 360)
        self.input.cast_at(self.cfg.keys.teleport, rx, ry)
        self.stuck_counter = 0
        self._last_heading = angle

    def teleport_step(self, goal_cell: Cell) -> HopResult:
        """One A* teleport leap toward `goal_cell`."""
        grid, minimap = self.read_grid()
        if self._update_stuck(minimap):
            self.recovery_hop()
            return HopResult(moved=True, reached=False, stuck=True)

        start = self.grid_center
        path = astar(grid, start, goal_cell)

        if not path:
            # No route: probe perpendicular rather than teleporting blindly
            # at terrain we have just proved unreachable.
            logger.info("No A* route to %s; probing", goal_cell)
            self.recovery_hop()
            return HopResult(moved=True, reached=False, stuck=False)

        if len(path) < 2:
            return HopResult(moved=False, reached=True, stuck=False,
                             path_len=len(path))

        hop_idx = min(len(path) - 1, self.cfg.nav.max_hop_cells)
        hx, hy = path[hop_idx]
        sx, sy = self.grid_to_screen(hx, hy)
        self._last_heading = math.atan2(sy - self.cfg.player_center_y,
                                        sx - self.cfg.player_center_x)
        self.input.cast_at(self.cfg.keys.teleport, sx, sy)
        return HopResult(moved=True, reached=False, stuck=False,
                         target_screen=(sx, sy), path_len=len(path))

    def walk_to(self, sx: int, sy: int) -> None:
        """Plain left-click walk, for short in-town moves."""
        self.input.click(sx, sy, button="left")

    def reset(self) -> None:
        self.stuck_counter = 0
        self._last_signature = None
