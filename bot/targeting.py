"""
Deciding what is an enemy, and where.

This is the problem that sinks most D2R bots, so the design here is about
admitting what each signal can and cannot tell you rather than picking one
and hoping.

The backend is MEMORY (exact): the unit list gives dwType, so a monster is a
monster by definition -- not by colour, not by motion. It also gives the
unit's type id, current life, and world position. (A YOLO detector and a
red-pixel heuristic used to sit behind it; both were removed 2026-12-17 --
targeting has been memory-only for weeks.)

Explicitly NOT used: frame-to-frame motion differencing. Town NPCs walk,
Charsi hammers, rogues patrol, water and fire animate, and the camera pans
whenever you move -- which makes the entire screen "motion". It trades a
colour false-positive problem for a motion false-positive problem and
solves nothing.
"""

from __future__ import annotations

import math
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import List, Optional, Sequence, Tuple

from .config import BotConfig
from .logkit import get_logger

logger = get_logger("targeting")


@dataclass
class Target:
    x: int
    y: int
    kind: str = "monster"            # monster | npc | item | portal | unknown
    confidence: float = 0.0
    source: str = "unknown"
    distance_px: float = 0.0
    unit_id: int = 0
    type_id: int = -1                # monster txtFileNo, when known
    life_pct: float = -1.0
    world: Optional[Tuple[int, int]] = None
    life: int = -1                   # raw current life (memory), for progress

    @property
    def hostile(self) -> bool:
        return self.kind == "monster"

    @property
    def trustworthy(self) -> bool:
        """Is this solid enough to act on without corroboration?"""
        return self.source == "memory" or self.confidence >= 0.55


class TargetProvider(ABC):
    name = "base"
    trust = 0.0                      # 1.0 = exact, 0.0 = guesswork

    @property
    @abstractmethod
    def available(self) -> bool:
        ...

    @abstractmethod
    def scan(self) -> List[Target]:
        ...

    def status(self) -> str:
        return f"{self.name}: {'ready' if self.available else 'unavailable'}"


# ----------------------------------------------------------------------
# 1. Memory
# ----------------------------------------------------------------------


class MemoryTargets(TargetProvider):
    """Exact monster data from the game's own unit list."""

    name = "memory"
    trust = 1.0

    def __init__(self, cfg: BotConfig, struct_reader, module_base: int):
        self.cfg = cfg
        self.reader = struct_reader
        self.module_base = module_base
        # D2's world is isometric: one world unit maps to half as many
        # vertical pixels as horizontal. The exact scale depends on
        # resolution, so it is calibrated rather than assumed.
        self.world_scale_x = cfg.nav.world_scale_x
        self.world_scale_y = cfg.nav.world_scale_y

    @property
    def available(self) -> bool:
        return (self.reader is not None
                and self.reader.profile.tier_b_ready)

    def world_to_screen(self, wx: int, wy: int,
                        px: int, py: int) -> Tuple[int, int]:
        """Isometric projection of a world offset onto the screen.

            screen_x = (dx - dy) * sx
            screen_y = (dx + dy) * sy

        which is the standard 2:1 isometric transform D2 uses.
        """
        dx, dy = wx - px, wy - py
        sx = self.cfg.player_center_x + (dx - dy) * self.world_scale_x
        sy = self.cfg.player_center_y + (dx + dy) * self.world_scale_y
        return int(sx), int(sy)

    def scan(self) -> List[Target]:
        if not self.available:
            return []
        player = self.reader.player_unit(self.module_base)
        if player is None:
            return []
        out: List[Target] = []
        for unit in self.reader.walk_list(player.address):
            if unit.unit_type != 1 or not unit.alive:
                continue
            sx, sy = self.world_to_screen(unit.x, unit.y, player.x, player.y)
            dist = math.hypot(sx - self.cfg.player_center_x,
                              sy - self.cfg.player_center_y)
            out.append(Target(
                x=sx, y=sy, kind="monster", confidence=1.0, source="memory",
                distance_px=dist, unit_id=unit.unit_id,
                type_id=unit.txt_file_no, life_pct=unit.life_pct,
                world=(unit.x, unit.y)))
        out.sort(key=lambda t: t.distance_px)
        return out


# ----------------------------------------------------------------------
# Fusion
# ----------------------------------------------------------------------


class TargetingSystem:
    """Picks the best available backend and reports honestly which one ran."""

    def __init__(self, providers: Sequence[TargetProvider]):
        self.providers = sorted(providers, key=lambda p: -p.trust)
        self.active: Optional[TargetProvider] = None
        self.last_scan: List[Target] = []
        self.scans = 0

    def choose(self) -> Optional[TargetProvider]:
        for provider in self.providers:
            if provider.available:
                if provider is not self.active:
                    logger.info("Targeting backend: %s (trust %.2f)",
                                provider.name, provider.trust)
                    self.active = provider
                return provider
        self.active = None
        return None

    def scan(self) -> List[Target]:
        provider = self.choose()
        if provider is None:
            return []
        self.scans += 1
        self.last_scan = provider.scan()
        return self.last_scan

    @property
    def confidence_floor(self) -> float:
        """How much to trust the current backend's output overall."""
        self.choose()
        return self.active.trust if self.active else 0.0

    def status(self) -> str:
        # Resolve first: reporting "none" merely because no scan has run yet
        # would understate what the bot is actually about to use.
        self.choose()
        bits = [p.status() for p in self.providers]
        active = self.active.name if self.active else "none"
        return f"active={active}  [{', '.join(bits)}]"

    def describe_quality(self) -> str:
        self.choose()
        if self.active is None:
            return "no targeting backend available"
        if self.active.name == "memory":
            return ("exact: monsters identified by unit type, not appearance")
        return f"{self.active.name}: exact unit data from game memory"
