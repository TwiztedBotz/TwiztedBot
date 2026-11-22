"""
Targeting from the game's own unit list (bot/memory/d2r.py).

Exact: positions from memory, friend/foe from the alignment stat (town NPCs
and hirelings are 2, hostile monsters 0), dead from the unit mode. No colour
guessing, so blood, torches and NPCs are not targets.
"""

from __future__ import annotations

import math
from typing import List

from ..config import BotConfig
from ..logkit import get_logger
from ..targeting import Target, TargetProvider
from .d2r import D2RReader

logger = get_logger("targeting.d2r")

# Aim at the body, not the feet: projection gives the ground point.
BODY_LIFT_1080 = 35
# Monsters just off-screen are still shot at: the cursor goes to the screen
# edge on the line toward them and the missile flies on. On 2026-11-15 a
# Fallen pack 30 tiles south sat just below the screen and the bot ignored
# it while burning mana on nothing.
OFFSCREEN_MAX_TILES = 30.0
EDGE_MARGIN = 40
HUD_TOP_FRACTION = 0.76          # keep clicks above the skill bar / orbs


def clamp_to_view(cx: float, cy: float, tx: float, ty: float,
                  x0: float, y0: float, x1: float, y1: float):
    """Point where the ray centre->target leaves the rectangle (or the
    target itself if it is inside)."""
    if x0 <= tx <= x1 and y0 <= ty <= y1:
        return int(tx), int(ty), False
    dx, dy = tx - cx, ty - cy
    ts = []
    if dx:
        ts += [(x0 - cx) / dx, (x1 - cx) / dx]
    if dy:
        ts += [(y0 - cy) / dy, (y1 - cy) / dy]
    best = 1.0
    for t in ts:
        if 0 < t < best:
            px, py = cx + dx * t, cy + dy * t
            if x0 - 1 <= px <= x1 + 1 and y0 - 1 <= py <= y1 + 1:
                best = t
    return int(cx + dx * best), int(cy + dy * best), True


class D2RTargets(TargetProvider):
    name = "memory"
    trust = 1.0

    def __init__(self, cfg: BotConfig, reader: D2RReader):
        self.cfg = cfg
        self.reader = reader
        self._failures = 0
        self.addr_of = {}               # unit id -> address (for tactics)

    @property
    def available(self) -> bool:
        return True

    def scan(self) -> List[Target]:
        try:
            player = self.reader.player()
            hostiles = self.reader.hostiles() if player else []
        except Exception as exc:
            self._failures += 1
            logger.warning("memory target scan failed (%s) [%d]", exc,
                           self._failures)
            return []
        if player is None:
            return []
        self._failures = 0
        w, h = self.cfg.screen_width, self.cfg.screen_height
        lift = int(BODY_LIFT_1080 * h / 1080)
        x0, y0 = EDGE_MARGIN, EDGE_MARGIN
        x1, y1 = w - EDGE_MARGIN, int(h * HUD_TOP_FRACTION)
        cx, cy = self.cfg.player_center_x, self.cfg.player_center_y
        out: List[Target] = []
        for u in hostiles:
            sx, sy = self.reader.world_to_screen(u.x, u.y, player.x, player.y)
            sy -= lift
            tiles = math.hypot(u.x - player.x, u.y - player.y)
            ax, ay, clamped = clamp_to_view(cx, cy, sx, sy, x0, y0, x1, y1)
            if clamped and tiles > OFFSCREEN_MAX_TILES:
                continue
            out.append(Target(
                x=ax, y=ay, kind="monster",
                confidence=0.9 if clamped else 1.0, source="memory",
                # true distance, so kiting reacts to the real gap
                distance_px=math.hypot(sx - cx, sy - cy),
                unit_id=u.id, type_id=u.cls, life_pct=u.life_pct,
                world=(int(u.x), int(u.y)), life=int(u.stats.get(6, -1))))
            self.addr_of[u.id] = u.addr
        out.sort(key=lambda t: t.distance_px)
        return out


def seek_point(cfg: BotConfig, reader: D2RReader, max_tiles: float = 80.0,
               step_px: int = 320):
    """Screen point one step toward the nearest hostile, or None.

    Used instead of random wandering when no route template exists: with the
    unit list we know where the monsters are, so go to them."""
    player = reader.player()
    if player is None:
        return None
    hs = reader.hostiles(max_dist=max_tiles)
    if not hs:
        return None
    u = min(hs, key=lambda m: (m.x - player.x) ** 2 + (m.y - player.y) ** 2)
    sx, sy = reader.world_to_screen(u.x, u.y, player.x, player.y)
    cx, cy = cfg.player_center_x, cfg.player_center_y
    d = math.hypot(sx - cx, sy - cy) or 1.0
    k = min(1.0, step_px / d)
    tx, ty = cx + (sx - cx) * k, cy + (sy - cy) * k
    w, h = cfg.screen_width, cfg.screen_height
    x, y, _ = clamp_to_view(cx, cy, tx, ty, EDGE_MARGIN, EDGE_MARGIN,
                            w - EDGE_MARGIN, int(h * HUD_TOP_FRACTION))
    return x, y
