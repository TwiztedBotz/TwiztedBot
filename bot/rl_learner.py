"""Online reinforcement learning & contextual bandit agent for D2R Bot.

Learns directly from live gameplay outcomes (monster kills, HP preservation,
XP gained, area clears, and chickens) and adapts combat stance and farming
area preferences over time. Persists learned weights to ``logs/ai_brain.json``
so experience carries across sessions.

Uses a Linear UCB (Upper Confidence Bound) contextual bandit with numpy
(O(d^2) with d=8, ~20 microseconds per tick) plus a UCB1 area-value tracker.

Version 2 (2026-11-22, learning step 1 of docs/CAMPAIGN_PLAN.md):
  * A combat stance is chosen once per FIGHT and scored once when the fight
    ends (start_fight / end_fight), from monsters that really died (memory),
    time taken and life lost. Version 1 re-chose and scored every tick and
    counted a monster walking off screen as a kill: after 29,739 updates
    the four stances averaged -0.04 .. +0.08, i.e. noise.
  * Areas are scored from the segments a RunLedger attributes to them, with
    real experience (None when unreadable -- never the old 1,000 XP
    placeholder) and kills, so a level 99 character still learns.
  * A version 1 brain is backed up to ai_brain.v1.json; its combat and area
    statistics are dropped (they measured the wrong things), NPC positions
    and town-trip totals are kept.
"""

from __future__ import annotations

import json
import logging
import math
import os
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

logger = logging.getLogger("d2r.rl")

COMBAT_STANCES: Tuple[str, ...] = (
    "aggressive_aoe",
    "balanced",
    "kite_defensive",
    "support_first",
)

STANCE_PARAMS: Dict[str, Dict[str, float]] = {
    "aggressive_aoe": {"kite_scale": 0.75, "support_boost": 0.0},
    "balanced":       {"kite_scale": 1.00, "support_boost": 0.0},
    "kite_defensive": {"kite_scale": 1.28, "support_boost": 0.0},
    "support_first":  {"kite_scale": 1.00, "support_boost": 1.0},
}

FEATURE_DIM = 8
BRAIN_VERSION = 2


def default_brain_path() -> str:
    """logs/ai_brain.json in the ONE learning folder shared by the exe and
    source runs (diagnostics.learning_dir)."""
    try:
        from .diagnostics import learning_dir
        return os.path.join(learning_dir(), "ai_brain.json")
    except Exception:
        return os.path.join("logs", "ai_brain.json")


def build_combat_features(
    *,
    hp_pct: float = 100.0,
    mp_pct: float = 100.0,
    monster_count: int = 1,
    closest_dist_px: float = 300.0,
    combat_kind: str = "ranged",
    has_boss: bool = False,
) -> np.ndarray:
    """Encode the current combat observation into a normalized 8-dim vector."""
    hp = max(0.0, min(1.0, float(hp_pct) / 100.0))
    mp = max(0.0, min(1.0, float(mp_pct) / 100.0))
    cnt = max(0.0, min(1.0, float(monster_count) / 10.0))
    dist = max(0.0, min(1.0, float(closest_dist_px) / 600.0))
    is_ranged = 1.0 if combat_kind == "ranged" else 0.0
    is_nova = 1.0 if combat_kind == "nova" else 0.0
    boss = 1.0 if has_boss else 0.0
    return np.array(
        [1.0, hp, mp, cnt, dist, is_ranged, is_nova, boss],
        dtype=np.float64,
    )


class AdaptiveBotLearner:
    """Persistent online-learning agent for combat and area selection."""

    def __init__(
        self,
        brain_path: Optional[str] = None,
        alpha: float = 0.35,
        discount_decay: float = 0.995,
    ) -> None:
        self.brain_path = brain_path or default_brain_path()
        # proficiency scoreboard (bot/scoreboard.py), attached by the engine
        self.scoreboard = None
        self.alpha = float(alpha)
        self.discount_decay = float(discount_decay)
        self._lock = threading.Lock()

        # Linear UCB parameters per combat stance
        self._A: Dict[str, np.ndarray] = {
            s: np.eye(FEATURE_DIM, dtype=np.float64) for s in COMBAT_STANCES
        }
        self._b: Dict[str, np.ndarray] = {
            s: np.zeros(FEATURE_DIM, dtype=np.float64) for s in COMBAT_STANCES
        }
        self._stance_counts: Dict[str, int] = {s: 0 for s in COMBAT_STANCES}
        self._stance_rewards: Dict[str, float] = {s: 0.0 for s in COMBAT_STANCES}

        # Area UCB1 statistics: key -> {pulls, total_reward, total_xp, chickens, sec}
        self._areas: Dict[str, Dict[str, float]] = {}

        # Gear collection statistics: code -> {equip, stash, sell, drop, gold}
        self._gear: Dict[str, Dict[str, float]] = {}

        # Town trip & NPC relative offset statistics
        self._town_trips: Dict[str, float] = {
            "count": 0.0,
            "total_sec": 0.0,
            "done": 0.0,
            "failed": 0.0,
        }
        self._npc_offsets: Dict[str, List[float]] = {}

        # Experience counters & rolling reward window
        self.total_updates: int = 0
        self.total_episodes: int = 0
        self._recent_rewards: List[float] = []
        self._dirty_updates: int = 0

        # Active step awaiting outcome
        self._pending_stance: Optional[str] = None
        self._pending_features: Optional[np.ndarray] = None

        self.load()

    # ------------------------------------------------------------------
    # Combat contextual bandit
    # ------------------------------------------------------------------

    def select_combat_stance(self, features: np.ndarray) -> str:
        """Choose a combat stance using Linear UCB exploration/exploitation."""
        x = np.asarray(features, dtype=np.float64).reshape(FEATURE_DIM)
        with self._lock:
            best_stance = "balanced"
            best_ucb = -1e18
            for stance in COMBAT_STANCES:
                A = self._A[stance]
                b = self._b[stance]
                try:
                    A_inv = np.linalg.inv(A)
                except np.linalg.LinAlgError:
                    A_inv = np.eye(FEATURE_DIM, dtype=np.float64)
                theta = A_inv @ b
                mean = float(theta @ x)
                uncertainty = self.alpha * math.sqrt(
                    max(0.0, float(x @ A_inv @ x))
                )
                ucb = mean + uncertainty
                if ucb > best_ucb:
                    best_ucb = ucb
                    best_stance = stance
            self._pending_stance = best_stance
            self._pending_features = x
            return best_stance

    def record_combat_outcome(
        self,
        reward: float,
        *,
        stance: Optional[str] = None,
        features: Optional[np.ndarray] = None,
        episode_done: bool = False,
    ) -> None:
        """Update Linear UCB weights from the observed combat reward."""
        r = max(-5.0, min(5.0, float(reward)))
        with self._lock:
            st = stance or self._pending_stance
            x = features if features is not None else self._pending_features
            if st is None or st not in self._A or x is None:
                return
            x_vec = np.asarray(x, dtype=np.float64).reshape(FEATURE_DIM)
            # Mild exponential decay keeps the learner responsive as gear/level
            # changes over a character's lifetime.
            self._A[st] = self._A[st] * self.discount_decay + np.outer(x_vec, x_vec)
            self._b[st] = self._b[st] * self.discount_decay + r * x_vec
            self._stance_counts[st] = self._stance_counts.get(st, 0) + 1
            self._stance_rewards[st] = self._stance_rewards.get(st, 0.0) + r
            self.total_updates += 1
            if episode_done:
                self.total_episodes += 1
            self._recent_rewards.append(r)
            if len(self._recent_rewards) > 100:
                self._recent_rewards = self._recent_rewards[-100:]
            self._dirty_updates += 1
            if episode_done:
                self._pending_stance = None
                self._pending_features = None
            should_save = self._dirty_updates >= 20
        if should_save:
            self.save()

    @staticmethod
    def compute_combat_reward(
        *,
        monsters_before: int,
        monsters_after: int,
        hp_before: float,
        hp_after: float,
        cleared: bool = False,
        abandoned: bool = False,
        chickened: bool = False,
    ) -> float:
        """Compute a dense reward from observed combat state changes."""
        kills = max(0, int(monsters_before) - int(monsters_after))
        hp_drop = max(0.0, float(hp_before) - float(hp_after))
        reward = 0.35 * kills - 1.5 * (hp_drop / 100.0)
        if kills == 0 and not cleared:
            reward -= 0.02
        if cleared:
            reward += 0.8
        if abandoned:
            reward -= 1.0
        if chickened:
            reward -= 3.0
        return reward

    # ------------------------------------------------------------------
    # Whole-fight learning (version 2)
    # ------------------------------------------------------------------

    def start_fight(self, features: np.ndarray) -> str:
        """Choose the stance for a whole fight. It is held until
        end_fight(), so the result is credited to the choice that caused
        it."""
        return self.select_combat_stance(features)

    @staticmethod
    def compute_fight_reward(*, seconds: float, kills: int,
                             life_lost_pct: float, outcome: str) -> float:
        """One number for a finished fight: monsters killed, minus the time
        it took and the life it cost; clearing is good, giving up bad,
        chickening (or dying) much worse. outcome: cleared | abandoned |
        left | chicken."""
        r = (0.4 * min(int(kills), 12)
             - 0.04 * max(0.0, float(seconds))
             - 1.5 * max(0.0, float(life_lost_pct)) / 100.0)
        if outcome == "cleared":
            r += 0.5
        elif outcome == "abandoned":
            r -= 1.0
        elif outcome == "chicken":
            r -= 3.0
        return max(-5.0, min(5.0, r))

    def end_fight(self, stance: Optional[str], features: Optional[np.ndarray],
                  *, seconds: float, kills: int, life_lost_pct: float,
                  outcome: str) -> float:
        """Score a finished fight and update the stance that fought it."""
        r = self.compute_fight_reward(seconds=seconds, kills=kills,
                                      life_lost_pct=life_lost_pct,
                                      outcome=outcome)
        if stance is not None and features is not None:
            self.record_combat_outcome(r, stance=stance, features=features,
                                       episode_done=True)
        sb = self.scoreboard
        if sb is not None:
            try:
                sb.fight(seconds, kills, life_lost_pct, outcome)
            except Exception:
                pass
        return r

    # ------------------------------------------------------------------
    # Area / Farming UCB1 bandit
    # ------------------------------------------------------------------

    def record_area_outcome(
        self,
        area_id: int,
        difficulty: str,
        *,
        elapsed_sec: float,
        xp_gained: Optional[int] = 0,
        items_picked: int = 0,
        chickened: bool = False,
        kills: int = 0,
    ) -> float:
        """Record time spent in an area and return its reward.

        xp_gained None = the experience could not be read: it then counts
        for nothing (never a made-up amount). kills keep a character whose
        experience no longer rises (level 99) learning."""
        mins = max(0.25, float(elapsed_sec) / 60.0)
        xp = max(0, int(xp_gained)) if xp_gained is not None else 0
        xp_score = min(3.0, math.log1p(xp / 1000.0) / mins)
        kill_score = min(2.0, 0.1 * max(0, int(kills)) / mins)
        loot_score = 0.25 * max(0, int(items_picked))
        survival_score = -2.5 if chickened else 0.5
        reward = xp_score + kill_score + loot_score + survival_score
        xp_gained = xp
        key = f"{int(area_id)}:{str(difficulty).lower()}"
        with self._lock:
            rec = self._areas.setdefault(
                key,
                {
                    "pulls": 0.0,
                    "total_reward": 0.0,
                    "total_xp": 0.0,
                    "items": 0.0,
                    "chickens": 0.0,
                    "seconds": 0.0,
                    "kills": 0.0,
                },
            )
            rec["kills"] = rec.get("kills", 0.0) + max(0, int(kills))
            rec["pulls"] += 1.0
            rec["total_reward"] += reward
            rec["total_xp"] += max(0, int(xp_gained))
            rec["items"] += max(0, int(items_picked))
            rec["chickens"] += 1.0 if chickened else 0.0
            rec["seconds"] += max(0.0, float(elapsed_sec))
            self._dirty_updates += 1
        self.save()
        return reward

    def score_area(self, area_id: int, difficulty: str) -> float:
        """Return UCB1 score for an area (higher = better learned value)."""
        key = f"{int(area_id)}:{str(difficulty).lower()}"
        with self._lock:
            total_pulls = sum(r["pulls"] for r in self._areas.values())
            rec = self._areas.get(key)
            if rec is None or rec["pulls"] <= 0:
                return 1.5  # optimistic prior for unexplored areas
            mean = rec["total_reward"] / rec["pulls"]
            explore = 0.8 * math.sqrt(
                math.log(max(2.0, total_pulls)) / rec["pulls"]
            )
            return mean + explore

    def best_area(self, candidates: List[int], difficulty: str) -> Optional[int]:
        """Pick the highest-scoring area from candidate area IDs."""
        if not candidates:
            return None
        return max(candidates, key=lambda aid: self.score_area(aid, difficulty))

    # ------------------------------------------------------------------
    # Gear collection learning
    # ------------------------------------------------------------------

    def record_gear_outcome(
        self,
        code: str,
        outcome: str,
        gold: int = 0,
    ) -> None:
        """Track whether a picked item code was equipped, stashed, sold, or dropped."""
        k = str(code or "").strip().lower()
        out = str(outcome or "").strip().lower()
        if not k or out not in ("equip", "stash", "sell", "drop"):
            return
        with self._lock:
            rec = self._gear.setdefault(
                k,
                {"equip": 0.0, "stash": 0.0, "sell": 0.0, "drop": 0.0, "gold": 0.0},
            )
            rec[out] = rec.get(out, 0.0) + 1.0
            if gold > 0:
                rec["gold"] = rec.get("gold", 0.0) + float(gold)
            self._dirty_updates += 1

    def score_item_priority(self, code: str) -> float:
        """Return learned pickup priority bonus in [-0.5, +1.0] for an item code."""
        k = str(code or "").strip().lower()
        if not k:
            return 0.0
        with self._lock:
            rec = self._gear.get(k)
            if rec is None:
                return 0.0
            eq = rec.get("equip", 0.0)
            st = rec.get("stash", 0.0)
            sl = rec.get("sell", 0.0)
            dr = rec.get("drop", 0.0)
            total = eq + st + sl + dr
            if total < 2.0:
                return 0.0
            raw = (2.0 * eq + 1.5 * st + 0.4 * sl - 0.6 * dr) / total
            return max(-0.5, min(1.0, raw))

    # ------------------------------------------------------------------
    # Town navigation & NPC offset learning
    # ------------------------------------------------------------------

    def record_npc_offset(
        self,
        town_area: int,
        npc_cls: int,
        dx: float,
        dy: float,
    ) -> None:
        """Update EMA offset from town center to an NPC class in `town_area`."""
        key = f"{int(town_area)}:{int(npc_cls)}"
        with self._lock:
            cur = self._npc_offsets.get(key)
            if cur is None or len(cur) < 3 or cur[2] <= 0:
                self._npc_offsets[key] = [float(dx), float(dy), 1.0]
            else:
                alpha = 0.25
                self._npc_offsets[key] = [
                    cur[0] * (1.0 - alpha) + float(dx) * alpha,
                    cur[1] * (1.0 - alpha) + float(dy) * alpha,
                    cur[2] + 1.0,
                ]
            self._dirty_updates += 1

    def predict_npc_offset(
        self,
        town_area: int,
        npc_cls: int,
    ) -> Optional[Tuple[float, float]]:
        """Return learned (dx, dy) offset from town center, or None."""
        key = f"{int(town_area)}:{int(npc_cls)}"
        with self._lock:
            cur = self._npc_offsets.get(key)
            if cur is None or len(cur) < 2:
                return None
            return (float(cur[0]), float(cur[1]))

    def record_town_trip(
        self,
        elapsed_sec: float,
        done_count: int,
        failed_count: int,
    ) -> None:
        """Record town trip duration and completion/failure counts."""
        with self._lock:
            self._town_trips["count"] = self._town_trips.get("count", 0.0) + 1.0
            self._town_trips["total_sec"] = (
                self._town_trips.get("total_sec", 0.0) + max(0.0, float(elapsed_sec))
            )
            self._town_trips["done"] = (
                self._town_trips.get("done", 0.0) + max(0, int(done_count))
            )
            self._town_trips["failed"] = (
                self._town_trips.get("failed", 0.0) + max(0, int(failed_count))
            )
            self._dirty_updates += 1
        sb = self.scoreboard
        if sb is not None:
            try:
                sb.town_trip(elapsed_sec, done_count, failed_count)
            except Exception:
                pass
        self.save()

    # ------------------------------------------------------------------
    # Continuous self-improvement analysis
    # ------------------------------------------------------------------

    def find_improvements(self) -> List[str]:
        """Identify actionable optimizations across combat, runs, gear, and town."""
        insights: List[str] = []
        with self._lock:
            # 1. Combat stance comparison
            active = [
                (s, self._stance_rewards.get(s, 0.0) / self._stance_counts[s],
                 self._stance_counts[s])
                for s in COMBAT_STANCES
                if self._stance_counts.get(s, 0) >= 5
            ]
            if len(active) >= 2:
                active.sort(key=lambda t: t[1], reverse=True)
                best_s, best_v, best_n = active[0]
                worst_s, worst_v, worst_n = active[-1]
                insights.append(
                    f"Combat: {best_s} ({best_v:+.3f}/step, n={best_n}) beats "
                    f"{worst_s} ({worst_v:+.3f}/step, n={worst_n})"
                )

            # 2. Area performance & safety
            area_stats = [
                (k, r["total_reward"] / r["pulls"], r["chickens"], r["pulls"])
                for k, r in self._areas.items()
                if r.get("pulls", 0.0) >= 1.0
            ]
            if area_stats:
                area_stats.sort(key=lambda t: t[1], reverse=True)
                top_a, top_r, _, top_n = area_stats[0]
                insights.append(
                    f"Runs: best area {top_a} ({top_r:+.2f} reward/run, n={int(top_n)})"
                )
                risky = [t for t in area_stats if t[2] / t[3] >= 0.4]
                if risky:
                    insights.append(
                        f"Safety: high chicken rate in {risky[0][0]} "
                        f"({int(risky[0][2])}/{int(risky[0][3])} runs)"
                    )

            # 3. Gear collection efficiency
            eq = sum(r.get("equip", 0.0) for r in self._gear.values())
            st = sum(r.get("stash", 0.0) for r in self._gear.values())
            sl = sum(r.get("sell", 0.0) for r in self._gear.values())
            dr = sum(r.get("drop", 0.0) for r in self._gear.values())
            g_tot = eq + st + sl + dr
            if g_tot >= 1:
                eff = 100.0 * (eq + st + 0.5 * sl) / g_tot
                insights.append(
                    f"Gear: {eff:.0f}% useful ({int(eq)} eq/{int(st)} stash/"
                    f"{int(sl)} sell/{int(dr)} drop)"
                )

            # 4. Town speed & NPC caching
            tc = self._town_trips.get("count", 0.0)
            if tc >= 1:
                avg_t = self._town_trips.get("total_sec", 0.0) / tc
                insights.append(
                    f"Town: avg {avg_t:.1f}s/trip across {int(tc)} trips, "
                    f"{len(self._npc_offsets)} NPC offsets learned"
                )
        return insights

    # ------------------------------------------------------------------
    # Inspection & Persistence
    # ------------------------------------------------------------------

    def summary(self) -> Dict[str, Any]:
        """Return compact metrics for the GUI and AI debug context."""
        improvements = self.find_improvements()
        with self._lock:
            avg_r = (
                sum(self._recent_rewards) / len(self._recent_rewards)
                if self._recent_rewards
                else 0.0
            )
            best_stance = max(
                COMBAT_STANCES,
                key=lambda s: (
                    self._stance_rewards.get(s, 0.0)
                    / max(1, self._stance_counts.get(s, 0))
                ),
            )
            eq = sum(r.get("equip", 0.0) for r in self._gear.values())
            st = sum(r.get("stash", 0.0) for r in self._gear.values())
            sl = sum(r.get("sell", 0.0) for r in self._gear.values())
            dr = sum(r.get("drop", 0.0) for r in self._gear.values())
            g_tot = eq + st + sl + dr
            gear_eff = round(100.0 * (eq + st + 0.5 * sl) / g_tot, 1) if g_tot > 0 else 0.0
            tc = self._town_trips.get("count", 0.0)
            avg_town = round(self._town_trips.get("total_sec", 0.0) / tc, 1) if tc > 0 else 0.0
            return {
                "updates": self.total_updates,
                "episodes": self.total_episodes,
                "avg_reward": round(avg_r, 3),
                "top_stance": best_stance,
                "stance_counts": dict(self._stance_counts),
                "areas_tracked": len(self._areas),
                "gear_efficiency_pct": gear_eff,
                "avg_town_sec": avg_town,
                "npc_offsets_learned": len(self._npc_offsets),
                "improvements": improvements,
            }

    def reset(self) -> None:
        """Reset all learned combat, area, gear, and town state and persist."""
        with self._lock:
            self._A = {
                s: np.eye(FEATURE_DIM, dtype=np.float64) for s in COMBAT_STANCES
            }
            self._b = {
                s: np.zeros(FEATURE_DIM, dtype=np.float64) for s in COMBAT_STANCES
            }
            self._stance_counts = {s: 0 for s in COMBAT_STANCES}
            self._stance_rewards = {s: 0.0 for s in COMBAT_STANCES}
            self._areas = {}
            self._gear = {}
            self._town_trips = {
                "count": 0.0,
                "total_sec": 0.0,
                "done": 0.0,
                "failed": 0.0,
            }
            self._npc_offsets = {}
            self.total_updates = 0
            self.total_episodes = 0
            self._recent_rewards = []
            self._pending_stance = None
            self._pending_features = None
        self.save()

    def detailed_report(self) -> str:
        """Return a multi-line human-readable report for the AI Brain tab."""
        s = self.summary()
        lines: List[str] = []
        lines.append("=== ONBOARD ADAPTIVE AI BRAIN ===")
        lines.append(
            f"Updates: {s['updates']}  |  Episodes: {s['episodes']}  |  "
            f"Recent Avg Reward: {s['avg_reward']:+.3f}  |  "
            f"Top Stance: {s['top_stance']}"
        )
        lines.append(
            f"Gear Efficiency: {s['gear_efficiency_pct']:.1f}%  |  "
            f"Avg Town Trip: {s['avg_town_sec']:.1f}s  |  "
            f"NPC Offsets Learned: {s['npc_offsets_learned']}  |  "
            f"Areas Tracked: {s['areas_tracked']}"
        )
        lines.append("")
        lines.append("--- Combat Stances (LinearUCB) ---")
        with self._lock:
            for st in COMBAT_STANCES:
                cnt = int(self._stance_counts.get(st, 0))
                tot = float(self._stance_rewards.get(st, 0.0))
                avg = (tot / cnt) if cnt > 0 else 0.0
                lines.append(
                    f"  {st:<16s} pulls={cnt:<5d} total={tot:+8.2f}  avg={avg:+.3f}/step"
                )
            lines.append("")
            lines.append("--- Area Performance (UCB1) ---")
            if self._areas:
                sorted_areas = sorted(
                    self._areas.items(),
                    key=lambda kv: kv[1].get("total_reward", 0.0)
                    / max(1.0, kv[1].get("pulls", 1.0)),
                    reverse=True,
                )
                for key, rec in sorted_areas[:12]:
                    pulls = int(rec.get("pulls", 0.0))
                    avg_r = rec.get("total_reward", 0.0) / max(1, pulls)
                    xp = int(rec.get("total_xp", 0.0))
                    items = int(rec.get("items", 0.0))
                    chk = int(rec.get("chickens", 0.0))
                    lines.append(
                        f"  {key:<16s} runs={pulls:<3d} avg={avg_r:+.2f}  "
                        f"xp={xp:<7d} items={items:<3d} chickens={chk}"
                    )
            else:
                lines.append("  (no completed area runs recorded yet)")

            lines.append("")
            lines.append("--- Gear Collection Outcomes ---")
            if self._gear:
                eq = sum(int(r.get("equip", 0.0)) for r in self._gear.values())
                st = sum(int(r.get("stash", 0.0)) for r in self._gear.values())
                sl = sum(int(r.get("sell", 0.0)) for r in self._gear.values())
                dr = sum(int(r.get("drop", 0.0)) for r in self._gear.values())
                lines.append(
                    f"  Total: equip={eq}, stash={st}, sell={sl}, drop={dr}"
                )
                top_items = sorted(
                    self._gear.items(),
                    key=lambda kv: sum(
                        kv[1].get(k, 0.0) for k in ("equip", "stash", "sell", "drop")
                    ),
                    reverse=True,
                )[:8]
                for code, r in top_items:
                    lines.append(
                        f"  {code:<6s} eq={int(r.get('equip', 0))} "
                        f"stash={int(r.get('stash', 0))} "
                        f"sell={int(r.get('sell', 0))} "
                        f"drop={int(r.get('drop', 0))}"
                    )
            else:
                lines.append("  (no gear outcomes recorded yet)")

        sb = self.scoreboard
        if sb is not None:
            lines.append("")
            lines.append("--- Proficiency Scoreboard ---")
            try:
                lines.extend(sb.report())
            except Exception as exc:
                lines.append(f"  (scoreboard unavailable: {exc})")

        lines.append("")
        lines.append("--- Self-Improvement Findings ---")
        imps = s.get("improvements") or []
        if imps:
            for item in imps:
                lines.append(f"  * {item}")
        else:
            lines.append("  * Gathering baseline metrics (play runs to populate insights)")
        return "\n".join(lines)

    def save(self) -> None:
        """Persist learned weights and statistics to disk."""
        with self._lock:
            payload = {
                "version": BRAIN_VERSION,
                "saved_at": time.time(),
                "total_updates": self.total_updates,
                "total_episodes": self.total_episodes,
                "recent_rewards": list(self._recent_rewards[-100:]),
                "stance_counts": dict(self._stance_counts),
                "stance_rewards": dict(self._stance_rewards),
                "A": {s: self._A[s].tolist() for s in COMBAT_STANCES},
                "b": {s: self._b[s].tolist() for s in COMBAT_STANCES},
                "areas": dict(self._areas),
                "gear": dict(self._gear),
                "town_trips": dict(self._town_trips),
                "npc_offsets": dict(self._npc_offsets),
            }
            self._dirty_updates = 0
        try:
            parent = os.path.dirname(self.brain_path)
            if parent:
                os.makedirs(parent, exist_ok=True)
            tmp = self.brain_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(payload, f, indent=2)
            os.replace(tmp, self.brain_path)
        except Exception as exc:
            logger.debug("RL save skipped: %s", exc)

    def _migrate_v1(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """Version 1 measured combat per tick and credited fake experience
        to areas (module docstring). Back the file up untouched, keep what
        was measured correctly (NPC positions, town-trip totals, gear
        outcomes) and start combat and areas fresh."""
        backup = os.path.join(os.path.dirname(self.brain_path) or ".",
                              "ai_brain.v1.json")
        try:
            if not os.path.exists(backup):
                import shutil
                shutil.copy2(self.brain_path, backup)
        except Exception as exc:
            # never overwrite an un-backed-up v1 file: learn into a new one
            self.brain_path = os.path.join(
                os.path.dirname(self.brain_path) or ".", "ai_brain.v2.json")
            logger.warning("RL: could not back up the version 1 brain (%s) "
                           "-- leaving it untouched, learning into %s", exc,
                           self.brain_path)
        logger.warning(
            "RL: version 1 brain (%s updates) backed up to %s. Its combat "
            "and area statistics measured the wrong things and are dropped; "
            "NPC positions and town-trip totals are kept.",
            data.get("total_updates", 0), backup)
        kept = {k: data[k] for k in ("gear", "town_trips", "npc_offsets")
                if isinstance(data.get(k), dict)}
        kept["version"] = BRAIN_VERSION
        return kept

    def load(self) -> None:
        """Load persisted weights if available."""
        if not self.brain_path or not os.path.exists(self.brain_path):
            return
        try:
            with open(self.brain_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if int(data.get("version", 1) or 1) < BRAIN_VERSION:
                data = self._migrate_v1(data)
            with self._lock:
                self.total_updates = int(data.get("total_updates", 0) or 0)
                self.total_episodes = int(data.get("total_episodes", 0) or 0)
                self._recent_rewards = [
                    float(x) for x in data.get("recent_rewards", [])
                ][-100:]
                for s in COMBAT_STANCES:
                    if s in data.get("A", {}):
                        arr = np.asarray(data["A"][s], dtype=np.float64)
                        if arr.shape == (FEATURE_DIM, FEATURE_DIM):
                            self._A[s] = arr
                    if s in data.get("b", {}):
                        vec = np.asarray(data["b"][s], dtype=np.float64)
                        if vec.shape == (FEATURE_DIM,):
                            self._b[s] = vec
                    self._stance_counts[s] = int(
                        data.get("stance_counts", {}).get(s, 0) or 0
                    )
                    self._stance_rewards[s] = float(
                        data.get("stance_rewards", {}).get(s, 0.0) or 0.0
                    )
                if isinstance(data.get("areas"), dict):
                    self._areas = data["areas"]
                if isinstance(data.get("gear"), dict):
                    self._gear = data["gear"]
                if isinstance(data.get("town_trips"), dict):
                    self._town_trips.update(data["town_trips"])
                if isinstance(data.get("npc_offsets"), dict):
                    self._npc_offsets = data["npc_offsets"]
            logger.info(
                "RL learner loaded: %d updates, %d episodes, %d areas",
                self.total_updates,
                self.total_episodes,
                len(self._areas),
            )
        except Exception as exc:
            logger.warning("RL load failed (%s) -- starting fresh", exc)
