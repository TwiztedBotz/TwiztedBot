"""
Deciding what is an enemy, and where.

This is the problem that sinks most D2R bots, so the design here is about
admitting what each signal can and cannot tell you rather than picking one
and hoping.

Three backends, in order of trustworthiness:

1. MEMORY (exact). The unit list gives dwType, so a monster is a monster by
   definition -- not by colour, not by motion. It also gives the unit's type
   id, current life, and world position. Nothing else comes close. Requires
   Tier B offsets.

2. YOLO (good, needs a trained model). A detector with an explicit
   `npc_or_portal` class can learn the difference between a Rogue standing
   in town and a Fallen charging you. That explicit negative class is the
   whole point: a model trained only on monsters will happily fire on
   Charsi.

3. HEURISTIC (poor, last resort). High-saturation red in the viewport. It
   also matches blood decals, fire, lava, torches and red chat text. It is
   here so the bot degrades instead of stopping, and every target it
   produces is marked low-confidence so callers can treat it accordingly.

Explicitly NOT used: frame-to-frame motion differencing. Town NPCs walk,
Charsi hammers, rogues patrol, water and fire animate, and the camera pans
whenever you move -- which makes the entire screen "motion". It trades a
colour false-positive problem for a motion false-positive problem and
solves nothing.
"""

from __future__ import annotations

import math
import os
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import List, Optional, Sequence, Tuple

import cv2
import numpy as np

from .config import BotConfig
from .logkit import get_logger
from .vision import (ScreenCapture, blank_regions, cluster_blobs, find_blobs,
                     hsv_mask, hud_exclusions)

logger = get_logger("targeting")

MONSTER, LOOT_LABEL, NPC_OR_PORTAL = 0, 1, 2
YOLO_CLASS_ORDER = ("monster", "loot_label", "npc_or_portal")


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
# 2. YOLO
# ----------------------------------------------------------------------


class YoloTargets(TargetProvider):
    """A trained detector with an explicit NPC class.

    The class order is enforced, not assumed. Loading weights whose classes
    are in a different order would silently relabel every NPC as a monster,
    which is the single worst failure this component can have.
    """

    name = "yolo"
    trust = 0.75

    def __init__(self, cfg: BotConfig, capture: ScreenCapture,
                 weights_path: str = "d2_yolo.pt"):
        self.cfg = cfg
        self.capture = capture
        self.weights_path = weights_path
        self.model = None
        self.class_names: Tuple[str, ...] = ()
        self.last_error = ""
        self.inference_ms = 0.0
        self._load()

    def _load(self) -> None:
        if not os.path.exists(self.weights_path):
            self.last_error = f"no weights at {self.weights_path}"
            logger.info("YOLO detector: %s", self.last_error)
            return
        try:
            from ultralytics import YOLO
        except Exception as exc:
            self.last_error = f"ultralytics not installed ({exc})"
            logger.info("YOLO detector: %s", self.last_error)
            return
        try:
            model = YOLO(self.weights_path)
            names = model.names
            ordered = tuple(names[i] for i in sorted(names))
        except Exception as exc:
            self.last_error = f"could not load weights ({exc})"
            logger.error("YOLO detector: %s", self.last_error)
            return

        if ordered != YOLO_CLASS_ORDER:
            self.last_error = (
                f"class order mismatch: weights have {ordered}, expected "
                f"{YOLO_CLASS_ORDER}. REFUSING to load -- a mismatched order "
                f"would label NPCs as monsters.")
            logger.error("YOLO detector: %s", self.last_error)
            return

        self.model = model
        self.class_names = ordered
        logger.info("YOLO detector loaded from %s, classes %s",
                    self.weights_path, ordered)

    @property
    def available(self) -> bool:
        return self.model is not None

    def scan(self) -> List[Target]:
        if not self.available:
            return []
        import time
        frame = self.capture.grab(self.cfg.viewport)
        started = time.perf_counter()
        try:
            results = self.model.predict(
                frame, verbose=False, conf=min(self.cfg.yolo.monster_conf,
                                               self.cfg.yolo.npc_conf))
        except Exception as exc:
            logger.error("YOLO inference failed: %s", exc)
            return []
        self.inference_ms = (time.perf_counter() - started) * 1000.0

        px, py = self.cfg.player_center_x, self.cfg.player_center_y
        monsters: List[Target] = []
        npcs: List[Target] = []
        for result in results:
            boxes = getattr(result, "boxes", None)
            if boxes is None:
                continue
            for box in boxes:
                cls = int(box.cls[0])
                conf = float(box.conf[0])
                x1, y1, x2, y2 = (float(v) for v in box.xyxy[0])
                sx = int(self.cfg.viewport.left + (x1 + x2) / 2)
                sy = int(self.cfg.viewport.top + (y1 + y2) / 2)
                dist = math.hypot(sx - px, sy - py)
                if cls == MONSTER and conf >= self.cfg.yolo.monster_conf:
                    monsters.append(Target(sx, sy, "monster", conf, "yolo",
                                           dist))
                elif cls == NPC_OR_PORTAL and conf >= self.cfg.yolo.npc_conf:
                    npcs.append(Target(sx, sy, "npc", conf, "yolo", dist))

        # Suppress any "monster" that overlaps something the model is also
        # confident is an NPC. The NPC class exists to veto, so let it.
        veto = self.cfg.yolo.npc_veto_radius_px
        kept = []
        for m in monsters:
            if any(math.hypot(m.x - n.x, m.y - n.y) < veto
                   and n.confidence >= m.confidence for n in npcs):
                logger.debug("suppressed a monster box overlapping an NPC box")
                continue
            kept.append(m)
        kept.sort(key=lambda t: t.distance_px)
        return kept


# ----------------------------------------------------------------------
# 3. Heuristic
# ----------------------------------------------------------------------


class HeuristicTargets(TargetProvider):
    """Colour clustering. Weak, and labelled as such."""

    name = "heuristic"
    trust = 0.25

    def __init__(self, cfg: BotConfig, capture: ScreenCapture):
        self.cfg = cfg
        self.capture = capture

    @property
    def available(self) -> bool:
        return True

    def scan(self) -> List[Target]:
        vp = self.capture.grab(self.cfg.viewport)
        blank_regions(vp, self.cfg.viewport, hud_exclusions(self.cfg))
        hsv = cv2.cvtColor(vp, cv2.COLOR_BGR2HSV)
        mask = cv2.bitwise_or(
            hsv_mask(hsv, ((0, 160, 120), (8, 255, 255))),
            hsv_mask(hsv, ((172, 160, 120), (180, 255, 255))))
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE,
                                np.ones((3, 3), np.uint8))
        blobs = find_blobs(mask, self.cfg.combat.min_blob_area,
                           self.cfg.combat.max_blob_area)
        px, py = self.cfg.player_center_x, self.cfg.player_center_y
        for b in blobs:
            b.x = self.cfg.viewport.left + b.x
            b.y = self.cfg.viewport.top + b.y + 45
        blobs = [b for b in blobs if math.hypot(b.x - px, b.y - py) > 45]
        clusters = cluster_blobs(blobs,
                                 self.cfg.combat.cluster_merge_radius_px)
        out: List[Target] = []
        for c in clusters:
            dist = math.hypot(c.x - px, c.y - py)
            # Confidence scales with cluster size: a lone red speck is much
            # more likely to be a blood decal than a pack of monsters.
            conf = min(0.45, 0.12 + 0.06 * c.count)
            out.append(Target(c.x, c.y, "monster", conf, "heuristic", dist))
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
        if self.active.name == "yolo":
            return ("trained detector with an explicit NPC class")
        return ("COLOUR HEURISTIC ONLY -- expect false positives on blood, "
                "fire and torches; the engage timeout is what rescues a run")
