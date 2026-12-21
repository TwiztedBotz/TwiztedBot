"""
Sorceress combat: buffs, threat clustering, kiting, and element switching.

On immunity handling -- the original spec asked us to "read immunity
indicators beneath the monster nameplate".  That cannot work: D2R only
renders a nameplate for the monster under the cursor, so reading immunities
for a pack means hovering each monster in turn, several hundred milliseconds
apiece, mid-fight.  Two things replace it here:

1. STATIC EXPECTATION.  Route areas declare which immunities are common
   there, so we pick the right opening element before the first cast.
2. STALEMATE DETECTION.  If a cluster survives `element_switch_after_sec` of
   sustained casting, it is treated as immune to the current element and we
   switch; if it survives the switch too, we abandon it.  This is empirical
   and needs no OCR.

Without the stalemate timeout a Blizzard sorceress facing a cold-immune pack
loops in COMBAT_ENGAGE forever, because the threat never clears and the
"area clear" counter never advances.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Set, Tuple


from .config import BotConfig
from .input_controller import InputController
from .logkit import get_logger
from .targeting import TargetingSystem
from .vision import Blob, Cluster, ScreenCapture, cluster_blobs

logger = get_logger("combat")

# Attack skills that land where they are cast (skills.txt ids): Meteor 56,
# Blizzard 59. Their target needs to be on screen, not in a clear line
# (user, 2026-12-19, the Summoner's platform).
LANDS_AT_TARGET = frozenset({56, 59})


# Element each build's primary skill deals, and the fallback element.
BUILD_ELEMENTS: Dict[str, Tuple[str, str]] = {
    "blizzard": ("cold", "fire"),
    "orb":      ("cold", "lightning"),
    "meteor":   ("fire", "cold"),
    "nova":     ("lightning", "cold"),
}


@dataclass
class BuffState:
    last_cast: float = 0.0
    duration: float = 120.0

    def expired(self, now: float) -> bool:
        return (now - self.last_cast) > self.duration


@dataclass
class Fight:
    """One fight, start to finish, for whole-fight learning (rl_learner
    version 2): the stance is chosen once and the result -- monsters that
    really died, seconds, life lost -- is credited to it once."""
    t0: float
    hp_prev: float
    life_lost: float = 0.0
    ids: Set[int] = None                 # monster unit ids fought
    first_count: Optional[int] = None    # monsters seen at the first tick
    last_count: int = 0
    stance: Optional[str] = None
    features: object = None

    def __post_init__(self):
        if self.ids is None:
            self.ids = set()


@dataclass
class EngageState:
    started: float = 0.0
    using_secondary: bool = False
    casts: int = 0
    clear_ticks: int = 0
    abandoned: bool = False
    consecutive_kites: int = 0
    last_kite_pos: Optional[Tuple[float, float]] = None
    kite_stuck_count: int = 0


class SorceressCombat:
    def __init__(self, cfg: BotConfig, input_ctrl: InputController,
                 capture: ScreenCapture,
                 targeting: Optional[TargetingSystem] = None,
                 learner=None):
        self.cfg = cfg
        self.input = input_ctrl
        self.capture = capture
        self.skill_known = None          # set by the engine (memory)
        self._skipped: set = set()
        # Detection is pluggable: exact unit data from memory when it is
        # available, a trained detector when it is not, colour clustering
        # only as a last resort. See targeting.py.
        self.targeting = targeting
        self.learner = learner
        self.hp_pct_now: Optional[Callable[[], float]] = None
        self.mana_pct_now: Optional[Callable[[], float]] = None
        self._rl_prev_monsters: Optional[int] = None
        self._rl_prev_hp: float = 100.0
        self._rl_stance: Optional[str] = None
        self._rl_features = None
        # Whole-fight learning. kill_counter(ids) -> how many of those
        # monster unit ids are dead now (set by the engine from memory);
        # on_fight_end(summary dict) feeds the run ledger.
        self._fight: Optional[Fight] = None
        self.kill_counter: Optional[Callable[[Set[int]], int]] = None
        self.on_fight_end: Optional[Callable[[dict], None]] = None

        c = cfg.combat
        self.buffs: Dict[str, BuffState] = {
            "frozen_armor": BuffState(0.0, c.frozen_armor_duration_sec),
            "energy_shield": BuffState(0.0, c.energy_shield_duration_sec),
            "battle_orders": BuffState(0.0, c.battle_orders_duration_sec),
        }
        self.engage = EngageState()
        self.element_switch_after_sec = 12.0
        self.expected_immunities: Set[str] = set()
        # Set by the engine when memory is attached: current mana (absolute).
        self.mana_now: Optional[Callable[[], Optional[int]]] = None
        self._cast_cost: float = float(cfg.combat.min_cast_mana)
        self._meleeing = False
        self._warned_no_switch = False
        self._warned_no_melee = False
        self.character = None
        self._safe_trail: List[Tuple[float, float]] = []
        self.is_clear_ground: Optional[Callable[[float, float], Optional[bool]]] = None
        # How the build fights (bot/build_guides.py, set by the engine with
        # the character): rotation, aim, boss openers.
        self.playstyle: dict = {}
        self._ready_at: Dict[str, float] = {}      # key -> off cooldown at
        self._rotation_said = False
        self.difficulty_now: Optional[Callable[[], int]] = None
        # (sx, sy) -> (sx, sy): moves a field left-click off an unwanted
        # ground item it would land on (set by the engine, MemLoot)
        self.item_click_nudge: Optional[Callable[[int, int], Tuple[int, int]]] \
            = None

    # ------------------------------------------------------------------
    # Buffs
    # ------------------------------------------------------------------

    def set_area_immunities(self, immunities: Set[str]) -> None:
        """Called by the route runner when entering a new area."""
        self.expected_immunities = set(immunities or ())

    def _primary_element(self) -> str:
        return BUILD_ELEMENTS.get(self.cfg.build, ("cold", "fire"))[0]

    def _secondary_element(self) -> str:
        return BUILD_ELEMENTS.get(self.cfg.build, ("cold", "fire"))[1]

    def attack_key(self) -> str:
        """Pick primary or secondary skill, honouring expected immunities."""
        if self.engage.using_secondary:
            return self.cfg.keys.secondary_aoe
        if self._primary_element() in self.expected_immunities:
            logger.info("Area is %s-immune heavy; opening with secondary",
                        self._primary_element())
            self.engage.using_secondary = True
            return self.cfg.keys.secondary_aoe
        return self.cfg.keys.primary_aoe

    def maintain_buffs(self, force: bool = False) -> bool:
        """Recast expired buffs.  Returns True if anything was cast."""
        in_town = getattr(self, "in_town", None)
        if callable(in_town):
            try:
                if in_town():
                    return False
            except Exception:
                pass
        now = time.monotonic()
        did = False
        k = self.cfg.keys
        c = self.cfg.combat

        if c.use_cta and (force or self.buffs["battle_orders"].expired(now)):
            logger.info("Refreshing CTA Battle Orders / Battle Command")
            self.input.press_key(k.weapon_swap)
            time.sleep(0.35)
            self.input.cast_self(k.battle_command)
            time.sleep(self.cfg.timing.spell_sec())
            self.input.cast_self(k.battle_orders)
            time.sleep(self.cfg.timing.spell_sec())
            self.input.press_key(k.weapon_swap)
            time.sleep(0.35)
            self.buffs["battle_orders"].last_cast = now
            did = True

        if (force or self.buffs["frozen_armor"].expired(now)) \
                and self._knows_buff("frozen_armor", 0):
            label = self._buff_label(0, "Frozen Armor")
            logger.info("Refreshing %s", label)
            self.input.cast_self(k.frozen_armor)
            time.sleep(self.cfg.timing.spell_sec())
            self.buffs["frozen_armor"].last_cast = now
            did = True

        want_second = c.use_energy_shield or (
            self.character is not None
            and len(getattr(self.character, "buffs", ())) > 1)
        if want_second and (force or self.buffs["energy_shield"].expired(now)) \
                and self._knows_buff("energy_shield", 1):
            label = self._buff_label(1, "Energy Shield")
            logger.info("Refreshing %s", label)
            self.input.cast_self(k.energy_shield)
            time.sleep(self.cfg.timing.spell_sec())
            self.buffs["energy_shield"].last_cast = now
            did = True

        return did

    def _buff_label(self, index: int, default: str) -> str:
        char = getattr(self, "character", None)
        if char is not None and getattr(char, "buffs", None):
            if index < len(char.buffs):
                return char.label(char.buffs[index])
        return default

    def _knows_buff(self, skill: str, index: int) -> bool:
        char = getattr(self, "character", None)
        if char is not None and getattr(char, "buffs", None) is not None:
            if index >= len(char.buffs):
                return False
            fn = getattr(self, "skill_known", None)
            if fn is not None:
                try:
                    if fn(char.buffs[index]) is False:
                        return False
                except Exception:
                    pass
            return True
        return self._knows(skill)

    def _combat_kind(self) -> str:
        char = getattr(self, "character", None)
        return (getattr(char, "kind", "") or "ranged") if char is not None else "ranged"

    def _has_attack_skill(self) -> bool:
        char = getattr(self, "character", None)
        if char is not None:
            return getattr(char, "attack", None) is not None
        return True

    def _knows_support_cast(self) -> bool:
        char = getattr(self, "character", None)
        if char is not None:
            if getattr(char, "class_id", None) == 1:
                return self._knows("static_field")
            return bool(getattr(char, "curses", None))
        return self._knows("static_field")

    def _knows(self, skill: str) -> bool:
        """False only when the game says the skill is not learned. Casting an
        unlearned buff presses an unbound key and right-clicks the player:
        that casts whatever IS on the right button (Fire Bolt at your feet)."""
        fn = getattr(self, "skill_known", None)
        if fn is None:
            return True
        try:
            known = fn(skill)
        except Exception:
            return True
        if known is False:
            if skill not in self._skipped:
                logger.info("Skipping %s: not learned yet", skill)
                self._skipped.add(skill)
            return False
        return True

    # ------------------------------------------------------------------
    # Threat detection
    # ------------------------------------------------------------------

    def scan_threats(self) -> List[Cluster]:
        """Find hostile clusters, via whichever backend is trustworthy.

        Returns Clusters so the kiting and AoE logic is unchanged whether
        the targets came from the unit list, a trained detector, or colour.
        """
        if self.targeting is None:
            return []
        targets = [t for t in self.targeting.scan() if t.hostile]
        tactics = getattr(self, "tactics", None)
        if tactics is not None:
            # monsters left alone for a while (out of reach behind walls)
            targets = [t for t in targets if not tactics.ignored(t.unit_id)]
        self._targets = targets
        if not targets or min(t.distance_px for t in targets) > 360.0:
            self._record_safe_pos()
        if not targets:
            return []

        px, py = self.cfg.player_center_x, self.cfg.player_center_y
        # Memory and YOLO give per-unit positions, so group them into packs
        # the same way, and let the AoE aim at the densest group.
        blobs = [Blob(t.x, t.y, max(1, int(100 * max(t.confidence, 0.1))))
                 for t in targets]
        clusters = cluster_blobs(blobs,
                                 self.cfg.combat.cluster_merge_radius_px)
        for c in clusters:
            c.distance_px = math.hypot(c.x - px, c.y - py)
        clusters.sort(key=lambda c: c.distance_px)
        return clusters

    def detection_quality(self) -> str:
        return (self.targeting.describe_quality() if self.targeting
                else "no targeting system attached")

    # ------------------------------------------------------------------
    # Engagement
    # ------------------------------------------------------------------

    def _clock(self) -> float:
        fn = getattr(self.input, "active_clock", None)
        return float(fn()) if callable(fn) else time.monotonic()

    def _field_click(self, sx: int, sy: int) -> None:
        """A left-click in the field (melee, walk-kite), moved off any
        unwanted ground item it would land on: clicking an item picks it up
        (trash in the bag while killing, 2026-12-20)."""
        fn = getattr(self, "item_click_nudge", None)
        if callable(fn):
            try:
                sx, sy = fn(sx, sy)
            except Exception:
                pass
        self.input.click(sx, sy, button="left")

    def _hp_now(self, default: float = 100.0) -> float:
        try:
            v = float(self.hp_pct_now()) if callable(self.hp_pct_now) \
                else default
        except Exception:
            v = default
        return v if v >= 0 else default

    def begin_engagement(self) -> None:
        # a fight the caller walked away from (deadline, low life, a
        # portal) still counts: score it before starting the next one
        self.end_fight("left")
        self.engage = EngageState(started=self._clock())
        self._rl_prev_monsters = None
        self._rl_prev_hp = self._hp_now()
        self._rl_stance = None
        self._rl_features = None
        self._warned_no_melee = False
        self._fight = Fight(t0=self._clock(), hp_prev=self._rl_prev_hp)

    def _fight_tick(self, total_monsters: int) -> None:
        f = self._fight
        if f is None:
            return
        hp = self._hp_now(f.hp_prev)
        if hp < f.hp_prev:
            f.life_lost += f.hp_prev - hp
        f.hp_prev = hp
        if f.first_count is None:
            f.first_count = total_monsters
        f.last_count = total_monsters
        for t in getattr(self, "_targets", None) or ():
            uid = getattr(t, "unit_id", None)
            if uid is not None:
                f.ids.add(int(uid))

    def end_fight(self, outcome: str) -> Optional[dict]:
        """Close the open fight and score it. outcome: cleared | abandoned |
        left | chicken. Returns the summary, or None when no fight was
        open or it never met a monster."""
        f, self._fight = self._fight, None
        self._rotation_said = False
        if f is None or f.first_count is None:
            return None
        hp = self._hp_now(f.hp_prev)
        if hp < f.hp_prev:
            f.life_lost += f.hp_prev - hp
        kills = None
        if self.kill_counter is not None and f.ids:
            try:
                kills = int(self.kill_counter(set(f.ids)))
            except Exception:
                kills = None
        if kills is None:
            # no memory: fall back to the drop in visible monsters
            kills = (f.first_count if outcome == "cleared"
                     else max(0, f.first_count - f.last_count))
        summary = {"seconds": max(0.0, self._clock() - f.t0),
                   "kills": kills, "life_lost_pct": f.life_lost,
                   "outcome": outcome, "stance": f.stance,
                   "seen": len(f.ids) or f.first_count}
        if self.learner is not None:
            try:
                summary["reward"] = self.learner.end_fight(
                    f.stance, f.features, seconds=summary["seconds"],
                    kills=kills, life_lost_pct=f.life_lost, outcome=outcome)
            except Exception as exc:
                logger.debug("fight scoring failed: %s", exc)
        cb = self.on_fight_end
        if callable(cb):
            try:
                cb(summary)
            except Exception:
                pass
        return summary

    def _record_safe_pos(self) -> None:
        """Remember recently stood-on threat-free coordinates so kiting can
        retreat along cleared ground rather than blindly into new packs."""
        pos_fn = getattr(self, "player_world", None)
        if not callable(pos_fn):
            return
        try:
            here = pos_fn()
        except Exception:
            here = None
        if here is None:
            return
        hx, hy = float(here[0]), float(here[1])
        trail = getattr(self, "_safe_trail", None)
        if trail is None:
            self._safe_trail = [(hx, hy)]
            return
        if trail:
            last_x, last_y = trail[-1]
            dist = math.hypot(hx - last_x, hy - last_y)
            if dist > 80.0:
                trail.clear()
            elif dist < 4.0:
                return
        trail.append((hx, hy))
        if len(trail) > 24:
            del trail[0]

    def _target_power(self, t, tactics) -> float:
        """Weight danger by monster rank so kiting strongly avoids running
        into another pack -- especially champions/uniques/summoners."""
        if tactics is not None:
            try:
                from .memory.d2r_tactics import (
                    F_CHAMPION, F_SUPERUNIQUE, F_UNIQUE, SUMMONERS,
                )
                uid = getattr(t, "unit_id", -1)
                cls = getattr(t, "type_id", -1)
                fl = tactics.flags(uid) if uid >= 0 else 0
                if fl & (F_UNIQUE | F_SUPERUNIQUE):
                    return 4.0
                if cls in SUMMONERS:
                    return 3.0
                if fl & F_CHAMPION:
                    return 2.5
            except Exception:
                pass
        return float(getattr(t, "power", 1.0) or 1.0)

    def _pick_kite_point(
        self,
        cluster: Cluster,
        here: Optional[Tuple[float, float]],
        ux: float,
        uy: float,
        use_tele: bool,
    ) -> Tuple[int, int]:
        px, py = self.cfg.player_center_x, self.cfg.player_center_y
        step_px = float(self.cfg.combat.safe_cast_distance_px)
        tactics = getattr(self, "tactics", None)
        targets = getattr(self, "_targets", None) or []
        trail = getattr(self, "_safe_trail", None) or []
        clear_fn = getattr(self, "is_clear_ground", None)
        if (tactics is None and len(targets) <= 1 and not trail
                and clear_fn is None):
            return int(px + ux * step_px), int(py + uy * step_px)

        sw = int(getattr(self.cfg, "screen_width", 1920) or 1920)
        sh = int(getattr(self.cfg, "screen_height", 1080) or 1080)
        kx, ky = sw / 1920.0, sh / 1080.0
        iso_a = 28.5 * kx
        iso_b = 14.25 * ky

        m = None
        line_fn = None
        if tactics is not None:
            try:
                m = tactics.local_map()
                from .memory.d2r_tactics import line_clear
                line_fn = line_clear
            except Exception:
                m = None

        powered = [(t, self._target_power(t, tactics)) for t in targets]
        best_score = -1e18
        best_xy: Optional[Tuple[int, int]] = None
        angles = (0, 25, -25, 50, -50, 75, -75, 100, -100, 125, -125, 150, -150, 180)
        for deg in angles:
            rad = math.radians(deg)
            ca, sa = math.cos(rad), math.sin(rad)
            dx_u = ux * ca - uy * sa
            dy_u = ux * sa + uy * ca
            sx = int(max(60, min(sw - 60, px + dx_u * step_px)))
            sy = int(max(60, min(int(sh * 0.76), py + dy_u * step_px)))

            score = 15.0 * ca
            wx = wy = None
            if here is not None:
                a_off = (sx - px) / (iso_a or 28.5)
                b_off = (sy - py) / (iso_b or 14.25)
                wx = here[0] + (a_off + b_off) / 2.0
                wy = here[1] + (b_off - a_off) / 2.0
                if m is not None:
                    gx = int(wx) - m.x0
                    gy = int(wy) - m.y0
                    mh, mw = m.walk.shape
                    if not (0 <= gx < mw and 0 <= gy < mh) or not m.walk[gy, gx]:
                        continue
                    if not use_tele and line_fn is not None:
                        if line_fn(m.walk, m.x0, m.y0, here, (wx, wy)) is False:
                            score -= 180.0

                if callable(clear_fn):
                    try:
                        vis = clear_fn(wx, wy)
                    except Exception:
                        vis = None
                    if vis is True:
                        score += 45.0
                    elif vis is False:
                        score -= 35.0
                if trail:
                    min_d = min(math.hypot(wx - tx, wy - ty) for tx, ty in trail)
                    if min_d <= 12.0:
                        score += 35.0 * (1.0 - min_d / 16.0)

            for t, pwr in powered:
                d_scr = math.hypot(sx - t.x, sy - t.y)
                d_now = math.hypot(px - t.x, py - t.y)
                if d_scr < 200.0:
                    score -= 500.0 * pwr * (200.0 - d_scr) / 200.0
                if d_scr < d_now:
                    score -= 140.0 * pwr * (d_now - d_scr) / max(80.0, d_now)
                score += min(420.0, d_scr) * 0.15 * pwr

            if score > best_score:
                best_score = score
                best_xy = (sx, sy)

        if best_xy is not None:
            return best_xy
        return int(px + ux * step_px), int(py + uy * step_px)

    def _kite_from(self, cluster: Cluster) -> None:
        pos_fn = getattr(self, "player_world", None)
        here = None
        if callable(pos_fn):
            try:
                here = pos_fn()
            except Exception:
                here = None
        if here is not None and self.engage.last_kite_pos is not None:
            if math.hypot(here[0] - self.engage.last_kite_pos[0],
                          here[1] - self.engage.last_kite_pos[1]) < 2.0:
                self.engage.kite_stuck_count += 1
            else:
                self.engage.kite_stuck_count = 0
        else:
            self.engage.kite_stuck_count = 0
        self.engage.last_kite_pos = here
        self.engage.consecutive_kites += 1

        px, py = self.cfg.player_center_x, self.cfg.player_center_y
        vx, vy = px - cluster.x, py - cluster.y
        norm = math.hypot(vx, vy) or 1.0
        ux, uy = vx / norm, vy / norm
        if self.engage.kite_stuck_count > 0:
            deg = (90, -90, 135, -135, 180)[
                (self.engage.kite_stuck_count - 1) % 5]
            rad = math.radians(deg)
            ca, sa = math.cos(rad), math.sin(rad)
            ux, uy = ux * ca - uy * sa, ux * sa + uy * ca
        knows_tele = self._knows("teleport")
        mana = self._mana()
        mana_val = 100 if mana is None else int(mana)
        min_kite_mana = int(getattr(self.cfg.combat, "teleport_kite_min_mana", 45))
        close_px = int(getattr(self.cfg.combat, "teleport_kite_close_px", 115))
        char_lvl = int(getattr(getattr(self, "character", None), "level", 0)
                       or getattr(self.cfg, "character_level", 1) or 1)
        hp_pct = float(self.hp_pct_now()) if callable(self.hp_pct_now) else 100.0
        use_tele = (
            knows_tele
            and mana_val >= min_kite_mana
            and (cluster.distance_px <= close_px
                 or hp_pct < 55.0
                 or char_lvl >= 24
                 or mana_val >= 90
                 or self.engage.kite_stuck_count > 0)
        )
        ex, ey = self._pick_kite_point(cluster, here, ux, uy, use_tele)
        if use_tele:
            logger.info("Threat at %.0fpx -> kiting to (%d,%d)",
                        cluster.distance_px, ex, ey)
            self.input.cast_at(self.cfg.keys.teleport, ex, ey)
            time.sleep(self.cfg.timing.teleport_sec())
        else:
            logger.info("Threat at %.0fpx -> walk-kiting to (%d,%d)",
                        cluster.distance_px, ex, ey)
            self._field_click(ex, ey)
            time.sleep(0.18)

    def tick(self) -> bool:
        """One combat tick.  True = still engaged, False = area clear."""
        self.maintain_buffs()
        clusters = self.scan_threats()

        if not clusters:
            self.engage.clear_ticks += 1
            still = self.engage.clear_ticks < self.cfg.combat.clear_confirm_ticks
            if not still:
                self.end_fight("cleared")
            return still

        # A weak backend has to clear a higher bar before the bot commits.
        # Previously the heuristic's low confidence was cosmetic -- the bot
        # engaged a lone red blood decal exactly as it engaged an exact
        # memory target.
        if (self.targeting is not None
                and self.targeting.confidence_floor < 0.5):
            credible = [c for c in clusters if c.count >= 2]
            if not credible:
                self.engage.clear_ticks += 1
                return (self.engage.clear_ticks
                        < self.cfg.combat.clear_confirm_ticks)
            clusters = credible

        self.engage.clear_ticks = 0
        now = self._clock()
        elapsed = now - self.engage.started

        # Stalemate -> switch element, then abandon. With exact (memory)
        # targets a slow kill is NOT evidence of immunity: on 2026-11-15 the
        # bot ran dry, the pack lived 12 s, and it switched to a key with no
        # spell on it. Element switching there waits for real resist data.
        exact = (self.targeting is not None
                 and self.targeting.confidence_floor >= 0.99)
        if exact and elapsed > self.element_switch_after_sec \
                and not self._warned_no_switch:
            logger.info("Pack alive %.0fs; not switching element (memory "
                        "targets: slow kill is not proof of immunity)",
                        elapsed)
            self._warned_no_switch = True
        if (not exact and elapsed > self.element_switch_after_sec
                and not self.engage.using_secondary):
            logger.warning("Pack alive after %.0fs of %s damage -- switching "
                           "to %s (likely immune)", elapsed,
                           self._primary_element(), self._secondary_element())
            self.engage.using_secondary = True
        if elapsed > self.cfg.combat.engage_timeout_sec:
            logger.warning("Engagement timeout (%.0fs) -- abandoning pack",
                           elapsed)
            self.engage.abandoned = True
            self._fight_tick(sum(c.count for c in clusters))
            self.end_fight("abandoned")
            return False

        nearest = clusters[0]
        densest = max(clusters, key=lambda c: c.area)
        kind = self._combat_kind()

        # 0. Out of mana -> low-level characters melee until mana refills, but
        #    past `melee_when_oom_max_level` (default 15) ranged casters kite
        #    safely and wait for mana instead of running into melee danger.
        mana = self._mana()
        if mana is not None and self.cfg.combat.melee_when_oom:
            need = max(self.cfg.combat.min_cast_mana, self._cast_cost)
            ready = getattr(self, "cheap_ready", None)
            try:
                if callable(ready) and ready() \
                        and self._single_target_key() == getattr(
                            self.cfg.keys, "single_target", ""):
                    # Fire Bolt still flies at 2.5 mana: no waiting until
                    # there is not even that (the cast picks it, low mana)
                    need = max(self.cfg.combat.min_cast_mana, 3.0)
            except Exception:
                pass
            char_lvl = int(getattr(getattr(self, "character", None),
                                   "level", 0)
                           or getattr(self.cfg, "character_level", 1) or 1)
            max_melee_lvl = int(getattr(self.cfg.combat,
                                        "melee_when_oom_max_level", 15))
            if kind != "melee" and char_lvl > max_melee_lvl:
                self._meleeing = False
                if mana < need:
                    if not self._warned_no_melee:
                        logger.info(
                            "Out of mana (%d < %.0f) at level %d (> %d) -- "
                            "kiting/waiting for mana instead of melee",
                            mana, need, char_lvl, max_melee_lvl)
                        self._warned_no_melee = True
                    if nearest.distance_px < self.cfg.combat.danger_kite_radius_px:
                        self._kite_from(nearest)
                    else:
                        time.sleep(0.25)
                    return True
                self._warned_no_melee = False
            else:
                if self._meleeing:
                    if mana >= need * self.cfg.combat.resume_casting_casts:
                        logger.info("Mana back to %d -- casting again", mana)
                        self._meleeing = False
                elif mana < need:
                    logger.info("Out of mana (%d < %.0f) -- staff melee until it "
                                "refills", mana, need)
                    self._meleeing = True
                if self._meleeing:
                    self.engage.consecutive_kites = 0
                    self._field_click(nearest.x, nearest.y)
                    time.sleep(0.35)
                    return True

        if not self._has_attack_skill():
            self.engage.consecutive_kites = 0
            self._field_click(nearest.x, nearest.y)
            time.sleep(0.35)
            return True

        # Whole-fight learning: the stance is chosen at the fight's first
        # tick and held to its end, where end_fight() scores it once.
        total_monsters = sum(c.count for c in clusters)
        if self._fight is None:
            self._fight = Fight(t0=self._clock(), hp_prev=self._hp_now())
        self._fight_tick(total_monsters)
        kite_scale = 1.0
        support_boost = False
        if self.learner is not None:
            from .rl_learner import build_combat_features, STANCE_PARAMS
            f = self._fight
            if f.stance is None:
                cur_hp = self._hp_now()
                if callable(self.mana_pct_now):
                    cur_mp = float(self.mana_pct_now())
                    if cur_mp < 0:
                        cur_mp = 100.0
                else:
                    cur_mp = float(mana) if mana is not None else 100.0
                f.features = build_combat_features(
                    hp_pct=cur_hp,
                    mp_pct=min(100.0, max(0.0, cur_mp)),
                    monster_count=total_monsters,
                    closest_dist_px=nearest.distance_px,
                    combat_kind=kind,
                )
                f.stance = self.learner.start_fight(f.features)
            params = STANCE_PARAMS.get(f.stance, STANCE_PARAMS["balanced"])
            kite_scale = params["kite_scale"]
            support_boost = params["support_boost"] > 0.5
            self._rl_stance = f.stance
            self._rl_features = f.features

        # 1. Kite if anything is inside the danger radius (except melee/nova),
        #    capped at 2 consecutive kites with Teleport (1 when walking) so
        #    low-level casters shoot back instead of kiting endlessly.
        kite_r = self.cfg.combat.danger_kite_radius_px * kite_scale
        if kind == "nova":
            kite_r *= 0.45
        max_consec_kites = 2 if self._knows("teleport") else 1
        if (kind != "melee" and nearest.distance_px < kite_r
                and self.engage.consecutive_kites < max_consec_kites):
            self._kite_from(nearest)
            return True

        # 1b. Memory targets: summoners first, line of sight, reposition
        #     when the casts do not land (bot/memory/d2r_tactics.py).
        tactics = getattr(self, "tactics", None)
        if exact and tactics is not None and getattr(self, "_targets", None):
            tactics.active_element = (
                self._secondary_element() if self.engage.using_secondary
                else self._primary_element())
            if self._tactical_tick(tactics):
                return True

        # Close in for PBAoE (Nova/Hammers/War Cry) or melee builds.
        if kind == "nova" and densest.distance_px > 180:
            self.input.cast_at(self.cfg.keys.teleport, densest.x, densest.y)
            time.sleep(self.cfg.timing.teleport_sec())
            return True
        if kind == "melee" and nearest.distance_px > 160:
            self._field_click(nearest.x, nearest.y)
            time.sleep(0.3)
            return True

        # 2. Static Field / support curse on a fixed cadence (or RL support_first).
        every = self.cfg.combat.static_field_every_n_casts
        if (((every > 0 and self.engage.casts % every == 0)
             or (support_boost and self.engage.casts == 0))
                and self._knows_support_cast()
                and densest.distance_px <= self.cfg.combat.static_field_radius_px):
            self.input.cast_at(self.cfg.keys.static_field, densest.x, densest.y)
            time.sleep(self.cfg.timing.spell_sec())

        # 3. Primary (or fallback) AoE on the densest cluster (or nearest for melee).
        target_cluster = nearest if kind == "melee" else densest
        key = self._rotation_key(self.attack_key())
        if key is None:
            return self._cooldown_gap()
        logger.info("AoE [%s] on cluster of %d at (%d,%d) %.0fpx",
                    key, target_cluster.count, target_cluster.x,
                    target_cluster.y, target_cluster.distance_px)
        before = self._mana()
        self.input.cast_at(key, target_cluster.x, target_cluster.y)
        self._note_cast(key)
        self.engage.casts += 1
        self.engage.consecutive_kites = 0
        time.sleep(self.cfg.timing.spell_sec())
        after = self._mana()
        if before is not None and after is not None and 0 < before - after < 60:
            # Learn the real cost (regen only makes this an underestimate).
            self._cast_cost = max(self._cast_cost * 0.7 + (before - after) * 0.3,
                                  float(self.cfg.combat.min_cast_mana))
        return True

    # ---- playstyle: cooldowns, rotation, aim (bot/build_guides.py) ------
    # Blizzard cannot be recast for 1.8 s, Meteor 1.2 s, Frozen Orb 1 s
    # (skills.txt localdelay, bot/skill_tree.py). Pressing a skill that is
    # cooling down does nothing, so the bot no longer spends a cast's sleep
    # on it: the other rotation skill goes instead ("no global cooldown
    # since patch 2.4: cast Frozen Orb and Blizzard during each other's
    # cooldowns" -- Icy Veins), or it waits the gap out (the next tick
    # kites if anything comes close).
    AHEAD_FRACTION = 0.5     # aim "ahead": move the spell this much of its
                             # radius toward you, so the pack walks into it
                             # (the guides say "slightly ahead"; the half
                             # radius is the bot's choice)
    STATIC_BOSS_MIN = 30.0   # % life: below this the main spell finishes a
                             # boss faster than more Static (bot's choice)

    def _now_cd(self) -> float:
        return time.monotonic()

    def _key_skill(self, key: str) -> Optional[int]:
        char = getattr(self, "character", None)
        if char is None:
            return None
        k = self.cfg.keys
        if key == k.primary_aoe:
            return getattr(char, "attack", None)
        if key == k.secondary_aoe:
            return getattr(char, "secondary", None)
        return None

    def _cooldown(self, key: str) -> float:
        sid = self._key_skill(key)
        if sid is None:
            return 0.0
        from .skill_tree import SKILLS
        info = SKILLS.get(sid)
        return info.delay if info else 0.0

    def _ready(self, key: str, now: Optional[float] = None) -> bool:
        return (self._now_cd() if now is None else now) \
            >= self._ready_at.get(key, 0.0)

    def _rotation_ids(self) -> Set[int]:
        char = getattr(self, "character", None)
        names = (self.playstyle or {}).get("rotate") or ()
        if char is None or not names:
            return set()
        from .skill_tree import lookup
        out = set()
        for n in names:
            info = lookup(n, getattr(char, "class_id", None))
            if info is not None:
                out.add(info.id)
        return out

    def _rotation_key(self, key: str) -> Optional[str]:
        """The key to press now: `key` when its skill is off cooldown, else
        the build's other rotation skill when that one is ready, else
        None (everything is cooling down)."""
        now = self._now_cd()
        if self._ready(key, now):
            return key
        k = self.cfg.keys
        if key == k.primary_aoe and not self.engage.using_secondary:
            sec = getattr(getattr(self, "character", None), "secondary", None)
            if (sec is not None and sec in self._rotation_ids()
                    and self._ready(k.secondary_aoe, now)):
                if not self._rotation_said:
                    logger.info("ROTATION: %s while %s cools down (%.1fs)",
                                self._skill_name(sec),
                                self._skill_name(self._key_skill(key)),
                                self._ready_at.get(key, now) - now)
                    self._rotation_said = True
                return k.secondary_aoe
        return None

    def _skill_name(self, sid: Optional[int]) -> str:
        from .skill_tree import SKILLS
        info = SKILLS.get(sid) if sid is not None else None
        return info.name if info else str(sid)

    def _note_cast(self, key: str) -> None:
        cd = self._cooldown(key)
        if cd > 0:
            self._ready_at[key] = self._now_cd() + cd

    def _cooldown_gap(self) -> bool:
        """Everything is cooling down: wait out the shortest gap (at most a
        short tick; the next tick kites when monsters close in)."""
        now = self._now_cd()
        waits = [t - now for t in self._ready_at.values() if t > now]
        time.sleep(max(0.03, min(0.15, min(waits) if waits else 0.1)))
        return True

    def _aim_ahead(self, key: str, t, here) -> Optional[Tuple[int, int]]:
        """Screen point for a ground spell "ahead" of the pack: the target
        moved toward you by part of the spell's radius (playstyle aim)."""
        if (self.playstyle or {}).get("aim") != "ahead" or \
                key != self.cfg.keys.primary_aoe:
            return None
        sid = self._key_skill(key)
        from .skill_tree import SKILLS
        info = SKILLS.get(sid) if sid is not None else None
        w = getattr(t, "world", None)
        if info is None or not info.radius or w is None or here is None:
            return None
        dx, dy = here[0] - w[0], here[1] - w[1]
        d = math.hypot(dx, dy)
        if d < 1.0:
            return None
        lead = min(info.radius * self.AHEAD_FRACTION, d * 0.3)
        ax, ay = w[0] + dx / d * lead, w[1] + dy / d * lead
        ox, oy = ax - here[0], ay - here[1]
        sx = self.cfg.player_center_x + (ox - oy) * self.cfg.nav.world_scale_x
        sy = self.cfg.player_center_y + (ox + oy) * self.cfg.nav.world_scale_y
        return int(sx), int(sy)

    def _static_worth(self, t) -> bool:
        """Static Field takes 25% of current life but not below 33% in
        Nightmare and 50% in Hell (Maxroll): no cast at the floor."""
        lp = getattr(t, "life_pct", -1)
        if lp is None or lp < 0:
            return True
        diff = 0
        fn = getattr(self, "difficulty_now", None)
        if callable(fn):
            try:
                diff = int(fn() or 0)
            except Exception:
                diff = 0
        from .playbook import static_floor
        return lp > static_floor(diff) + 5.0

    # ---- the single-target spell -----------------------------------------
    SPLASH = 6.0               # world units: another monster this near the
                               # target is worth the main spell's blast
    CHEAP_BELOW = 70.0         # % mana: lone monsters get the single-target spell
    SAVE_BELOW = 30.0          # % mana: everything but elites does
    ELITE_SAVE_BELOW = 20.0    # % mana: elites too
    FINISH_LIFE = 30.0         # % life: a nearly dead monster gets it

    def _single_target_key(self) -> str:
        """The key of the single-target spell: the build's second attack
        skill when it has one (Blizzard / Frozen Orb: the Orb, on the
        secondary key -- 2026-12-20, F7 Ice Bolt was cast at lone monsters
        and finishers), else the single-target key the binder put the cheap
        spell on (Fire Bolt / Ice Bolt)."""
        char = getattr(self, "character", None)
        k = self.cfg.keys
        sec = getattr(char, "secondary", None)
        prim = getattr(char, "attack", None)
        if sec is not None and sec != prim:
            return getattr(k, "secondary_aoe", "") or ""
        return getattr(k, "single_target", "") or ""

    def single_target_ready(self, bound) -> bool:
        """True once the skill binder has the single-target spell on its
        key: the secondary key for a build with a second attack skill, the
        single_target key otherwise."""
        char = getattr(self, "character", None)
        sec = getattr(char, "secondary", None)
        prim = getattr(char, "attack", None)
        role = ("secondary_aoe" if (sec is not None and sec != prim)
                else "single_target")
        return role in (bound or {})

    def _cheap_cast(self, t, choice) -> Optional[Tuple[str, str]]:
        """(key, why) to cast the single-target spell at `t` instead of the
        main one, or None. It is the build's second attack skill when it
        has one (Frozen Orb for Blizzard / Orb); otherwise the cheap
        one-target spell (Fire Bolt 2.5 mana -- 2026-12-13: Sparky cast
        Fire Ball (9 mana) 699 times, a median of once per monster, and
        drank 214 mana potions)."""
        key = self._single_target_key()
        ready = getattr(self, "cheap_ready", None)
        if not key or self.engage.using_secondary or not callable(ready):
            return None
        try:
            if not ready():
                return None
        except Exception:
            return None
        mp = None
        if callable(self.mana_pct_now):
            try:
                mp = float(self.mana_pct_now())
            except Exception:
                mp = None
        if mp is None or mp < 0:
            mp = 100.0
        elite = getattr(choice, "tier", 0) >= 2
        if elite:
            return (key, f"single-target spell to save mana ({mp:.0f}%)") \
                if mp < self.ELITE_SAVE_BELOW else None
        life = getattr(t, "life_pct", -1.0)
        if life is not None and 0 <= life <= self.FINISH_LIFE:
            return key, f"single-target spell to finish it (life {life:.0f}%)"
        if mp < self.SAVE_BELOW:
            return key, f"single-target spell to save mana ({mp:.0f}%)"
        w = getattr(t, "world", None)
        if mp < self.CHEAP_BELOW and w is not None:
            others = [o for o in (getattr(self, "_targets", None) or [])
                      if o is not t and getattr(o, "world", None)
                      and math.hypot(o.world[0] - w[0], o.world[1] - w[1])
                      <= self.SPLASH]
            if not others:
                return key, f"single-target spell, it is alone (mana {mp:.0f}%)"
        return None

    MOVE_FAIL_DEFER = 3.0     # s a caster leaves a target alone when the
                              # move to its casting spot failed

    def _tactical_tick(self, tactics) -> bool:
        """One tick against the target tactics picks. False = fall back to
        the cluster logic below."""
        pos = getattr(self, "player_world", None)
        here = pos() if callable(pos) else None
        if here is None:
            return False
        # a caster keeps its distance when it repositions (d2r_tactics), and
        # an attack that falls where it is cast needs no clear line
        tactics.ranged = self._combat_kind() not in ("melee", "nova")
        char = getattr(self, "character", None)
        tactics.cast_over_walls = getattr(char, "attack", None) in \
            LANDS_AT_TARGET
        choice = tactics.choose(self._targets, here)
        if choice is None:
            return False
        t = choice.target
        if choice.action == "skip":
            return True                       # re-scan next tick without it
        if not self._has_attack_skill():
            self._field_click(t.x, t.y)
            time.sleep(0.35)
            return True
        kind = self._combat_kind()
        if choice.action == "move":
            moved = False
            goal = getattr(choice, "vantage", None) or t.world
            if tactics.move is not None and goal is not None:
                try:
                    moved = bool(tactics.move(goal))
                except Exception as exc:
                    logger.warning("TACTICS: move failed: %s", exc)
            logger.info("TACTICS: %s -> %s", choice.reason,
                        "moving" if moved else "could not move")
            if not moved:
                if kind in ("melee", "nova"):
                    self._field_click(t.x, t.y)                 # walk-click
                    time.sleep(0.3)
                else:
                    # a caster does not walk-click into the pack: the move
                    # to the casting spot failed (blocked, already there,
                    # no route), so leave the target alone for a moment
                    # instead. 2026-12-20: 190 'could not move' walked
                    # straight at the pack.
                    defer = getattr(tactics, "defer", None)
                    if callable(defer):
                        defer(t, self.MOVE_FAIL_DEFER)
                    time.sleep(0.15)
            return True
        if kind == "nova" and t.distance_px > 180:
            moved = False
            if tactics.move is not None and t.world is not None:
                try:
                    moved = bool(tactics.move(t.world))
                except Exception:
                    moved = False
            if not moved:
                self.input.cast_at(self.cfg.keys.teleport, t.x, t.y)
                time.sleep(self.cfg.timing.teleport_sec())
            return True
        if kind == "melee" and t.distance_px > 160:
            moved = False
            if tactics.move is not None and t.world is not None:
                try:
                    moved = bool(tactics.move(t.world))
                except Exception:
                    moved = False
            if not moved:
                self._field_click(t.x, t.y)
                time.sleep(0.3)
            return True
        # cast
        every = self.cfg.combat.static_field_every_n_casts
        in_static = (self._knows_support_cast()
                     and t.distance_px <= self.cfg.combat.static_field_radius_px)
        boss_static = (choice.tier >= 2 and in_static
                       and "Static Field" in (self.playstyle or {}).get(
                           "boss", ())
                       and getattr(t, "life_pct", -1) is not None
                       and getattr(t, "life_pct", -1) > self.STATIC_BOSS_MIN)
        if (in_static and self._static_worth(t)
                and (boss_static
                     or (every > 0 and self.engage.casts % every == 0))):
            self.input.cast_at(self.cfg.keys.static_field, t.x, t.y)
            time.sleep(self.cfg.timing.spell_sec())
            if boss_static:
                logger.info("STATIC: %s at %.0f%% life (opens bosses -- "
                            "build guide)", "elite" if choice.tier < 3
                            else "summoner", t.life_pct)
        key = self._rotation_key(self.attack_key())
        if key is None:
            return self._cooldown_gap()
        cheap = self._cheap_cast(t, choice)
        if cheap is not None:
            key = cheap[0]
            choice_reason = f"{choice.reason}; {cheap[1]}"
        else:
            choice_reason = choice.reason
        aim = self._aim_ahead(key, t, here)
        if aim is not None:
            choice_reason = f"{choice_reason}; ahead of the pack"
        life = getattr(t, "life", -1)
        logger.info("CAST [%s] at %s target %d (%d,%d) %.0fpx -- %s "
                    "[class %s, life %s]", key,
                    "summoner" if choice.tier >= 3 else
                    "elite" if choice.tier >= 2 else "normal",
                    t.unit_id, t.x, t.y, t.distance_px, choice_reason,
                    getattr(t, "type_id", "?"),
                    life if life is not None and life >= 0 else
                    (f"{t.life_pct:.0f}%" if t.life_pct >= 0 else "unread"))
        before = self._mana()
        ax, ay = aim if aim is not None else (t.x, t.y)
        self.input.cast_at(key, ax, ay)
        self._note_cast(key)
        self.engage.casts += 1
        self.engage.consecutive_kites = 0
        tactics.note_cast(t)
        time.sleep(self.cfg.timing.spell_sec())
        after = self._mana()
        if before is not None and after is not None and 0 < before - after < 60:
            self._cast_cost = max(self._cast_cost * 0.7 + (before - after) * 0.3,
                                  float(self.cfg.combat.min_cast_mana))
        return True

    def _mana(self) -> Optional[int]:
        fn = self.mana_now
        if fn is None:
            return None
        try:
            return fn()
        except Exception:
            return None
