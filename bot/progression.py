"""
Character progression: skill and stat point allocation, level 1 -> 99.

The plan is declarative data, so you can retune a build without touching
control flow.  Allocation itself is a UI task: open the skill tree, click the
correct tree tab, click the '+' on the correct cell.  Those cells are derived
from a calibrated tree origin and cell pitch rather than 60 hardcoded pixel
pairs -- the Sorceress trees are a regular 3-column x 6-row lattice.

Point spending is the single most resolution-sensitive thing the bot does.
Calibrate `UICoords` in the GUI before trusting it, and leave
`auto_spend_points` off until you have watched it work once.
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, asdict, field
from typing import Callable, Dict, List, Optional, Tuple

from .config import BotConfig
from .input_controller import InputController
from .logkit import get_logger

logger = get_logger("progress")

# Sorceress skill trees.  Tab index: 0 = Cold, 1 = Lightning, 2 = Fire.
COLD, LIGHTNING, FIRE = 0, 1, 2


@dataclass(frozen=True)
class SkillSlot:
    tree: int
    row: int      # 0..5, top to bottom
    col: int      # 0..2, left to right


# Row/col layout of the Sorceress trees as they appear in game.
SORC_SKILLS: Dict[str, SkillSlot] = {
    # (tree, row, col). Verified against the user's own skill-tree frames
    # (screen recording, 2026-11-15) for every cold and fire skill and the
    # top three lightning rows. The previous table had 18 of 30 wrong.
    # Lightning rows 3-5 were hidden by a tooltip in the recording and use
    # the standard Diablo II layout.
    "ice_bolt":        SkillSlot(COLD, 0, 1),
    "frozen_armor":    SkillSlot(COLD, 0, 2),
    "frost_nova":      SkillSlot(COLD, 1, 0),
    "ice_blast":       SkillSlot(COLD, 1, 1),
    "shiver_armor":    SkillSlot(COLD, 2, 2),
    "glacial_spike":   SkillSlot(COLD, 3, 1),
    "blizzard":        SkillSlot(COLD, 4, 0),
    "chilling_armor":  SkillSlot(COLD, 4, 2),
    "frozen_orb":      SkillSlot(COLD, 5, 0),
    "cold_mastery":    SkillSlot(COLD, 5, 1),

    "charged_bolt":    SkillSlot(LIGHTNING, 0, 1),
    "static_field":    SkillSlot(LIGHTNING, 1, 0),
    "telekinesis":     SkillSlot(LIGHTNING, 1, 2),
    "nova":            SkillSlot(LIGHTNING, 2, 0),
    "lightning":       SkillSlot(LIGHTNING, 2, 1),
    "chain_lightning": SkillSlot(LIGHTNING, 3, 1),
    "teleport":        SkillSlot(LIGHTNING, 3, 2),
    "thunder_storm":   SkillSlot(LIGHTNING, 4, 0),
    "energy_shield":   SkillSlot(LIGHTNING, 4, 2),
    "lightning_mastery": SkillSlot(LIGHTNING, 5, 1),

    "fire_bolt":       SkillSlot(FIRE, 0, 1),
    "warmth":          SkillSlot(FIRE, 0, 2),
    "inferno":         SkillSlot(FIRE, 1, 0),
    "blaze":           SkillSlot(FIRE, 2, 0),
    "fire_ball":       SkillSlot(FIRE, 2, 1),
    "fire_wall":       SkillSlot(FIRE, 3, 0),
    "enchant":         SkillSlot(FIRE, 3, 2),
    "meteor":          SkillSlot(FIRE, 4, 1),
    "fire_mastery":    SkillSlot(FIRE, 5, 1),
    "hydra":           SkillSlot(FIRE, 5, 2),
}


@dataclass
class SkillStep:
    """Put `points` into `skill` once the character reaches `at_level`."""
    at_level: int
    skill: str
    points: int = 1


def _append_run(plan: List[SkillStep], level: int, skill: str,
                count: int) -> int:
    """Append `count` single points into `skill`, one per level, capped at 99.

    The cap matters: a character cannot be level 110, so any step scheduled
    past 99 would never become due and those points would sit unspent.  The
    12 skill points that come from quests rather than levels are exactly why
    the plan has more points than levels, so the tail stacks at 99 and the
    manager spends it once the points are actually available.
    """
    for _ in range(count):
        plan.append(SkillStep(min(99, level), skill, 1))
        level += 1
    return level


def blizzard_plan() -> List[SkillStep]:
    """Leveling path for a Blizzard Sorceress.

    Early game leans on Fire Bolt / Fire Ball because Blizzard is not
    available until level 24 and a single-point cold skill cannot carry Act 1
    Normal.  Static Field, Telekinesis and Teleport each take one point as
    utility.  After 24, Blizzard and its three synergies (Ice Bolt, Ice Blast,
    Glacial Spike) are maxed, then Cold Mastery.
    """
    plan: List[SkillStep] = [
        SkillStep(2, "fire_bolt", 1),
        SkillStep(3, "fire_bolt", 1),
        SkillStep(4, "fire_bolt", 1),
        SkillStep(5, "fire_bolt", 1),
        SkillStep(6, "warmth", 1),
        SkillStep(6, "static_field", 1),
        SkillStep(7, "fire_bolt", 1),
        SkillStep(8, "fire_bolt", 1),
        SkillStep(9, "frozen_armor", 1),
        SkillStep(10, "fire_bolt", 1),
        SkillStep(11, "fire_bolt", 1),
        SkillStep(12, "fire_ball", 1),
        SkillStep(13, "fire_ball", 1),
        SkillStep(14, "fire_ball", 1),
        SkillStep(15, "fire_ball", 1),
        SkillStep(16, "fire_ball", 1),
        SkillStep(17, "telekinesis", 1),
        SkillStep(18, "teleport", 1),
        SkillStep(19, "fire_ball", 1),
        SkillStep(20, "fire_ball", 1),
        SkillStep(21, "ice_bolt", 1),
        SkillStep(22, "ice_blast", 1),
        SkillStep(23, "glacial_spike", 1),
    ]
    # 24+: Blizzard to 20, then synergies, then Cold Mastery.
    level = 24
    level = _append_run(plan, level, "blizzard", 20)
    level = _append_run(plan, level, "ice_blast", 19)
    level = _append_run(plan, level, "ice_bolt", 19)
    # Cold Mastery is capped at 10 here, not 20: a level-99 character has
    # exactly 110 skill points (98 from levels 2-99, plus 12 from the Den of
    # Evil / Radament / Izual quests across all three difficulties), and the
    # four maxed cold skills already account for 80 of them.  Anything past
    # 110 is a plan that can never be completed.
    level = _append_run(plan, level, "cold_mastery", 10)
    level = _append_run(plan, level, "glacial_spike", 19)
    return plan


def frozen_orb_plan() -> List[SkillStep]:
    plan = [s for s in blizzard_plan() if s.at_level < 24]
    level = 24
    level = _append_run(plan, level, "frozen_orb", 20)
    level = _append_run(plan, level, "ice_bolt", 20)
    level = _append_run(plan, level, "cold_mastery", 12)
    level = _append_run(plan, level, "ice_blast", 20)
    return plan


def nova_plan() -> List[SkillStep]:
    """Lightning Nova: Nova + Lightning Mastery, with Static as a staple."""
    plan = [s for s in blizzard_plan() if s.at_level < 24]
    level = 24
    level = _append_run(plan, level, "nova", 20)
    level = _append_run(plan, level, "lightning_mastery", 20)
    level = _append_run(plan, level, "charged_bolt", 20)
    level = _append_run(plan, level, "static_field", 19)
    return plan


def meteor_plan() -> List[SkillStep]:
    plan = [s for s in blizzard_plan() if s.at_level < 24]
    level = 24
    level = _append_run(plan, level, "meteor", 20)
    level = _append_run(plan, level, "fire_ball", 20)
    level = _append_run(plan, level, "fire_mastery", 20)
    level = _append_run(plan, level, "fire_bolt", 20)
    return plan


def fire_ball_plan() -> List[SkillStep]:
    """Fire Ball Sorceress, kept fire past 24 (until a respec).

    The same first 23 levels as the Blizzard plan -- a character that
    followed it has its points in exactly those skills -- then Fire Ball to
    20, Fire Bolt (its synergy) to 20 and Fire Mastery. User, 2026-12-13:
    Sparky (Fire Ball, build set on the Setup tab) tried to put his level
    24 point into Blizzard, the Blizzard plan's next step; the respec to
    cold comes later (around level 30), so until then fire keeps the
    points."""
    plan = [s for s in blizzard_plan() if s.at_level < 24]
    level = 24
    level = _append_run(plan, level, "fire_ball", 13)
    level = _append_run(plan, level, "fire_bolt", 12)
    level = _append_run(plan, level, "fire_mastery", 20)
    return plan


LEGACY_PLANS = {
    "fire_ball": fire_ball_plan,
    "blizzard": blizzard_plan,
    "orb": frozen_orb_plan,
    "meteor": meteor_plan,
    "nova": nova_plan,
}


def guide_plan(build: str) -> List[SkillStep]:
    """The build guide's plan (bot/build_guides.py via bot/playbook.py) as
    single-point steps: the class leveling table while it leads into the
    build, then the guide's max order, prerequisites from the game data."""
    from .playbook import schedule
    from .skill_tree import SKILLS
    return [SkillStep(lv, SKILLS[sid].key, 1) for lv, sid in schedule(build)]


def _guide_plans() -> Dict[str, Callable[[], List[SkillStep]]]:
    from . import build_guides as G
    from .playbook import resolve
    out: Dict[str, Callable[[], List[SkillStep]]] = {}
    for key in list(G.BUILDS) + list(G.ALIASES):
        real = resolve(key)
        if real:
            out[key] = (lambda b=real: guide_plan(b))
    return out


# User, 2026-12-17: follow the build guides, every class. Every guide build
# (and the old plan names: orb, meteor) now spends by its guide.
SKILL_PLANS = _guide_plans()


def skill_slot(skill: str) -> Optional[SkillSlot]:
    """Where a skill's '+' is: the verified Sorceress table first, then the
    game data (skilldesc) for every class."""
    slot = SORC_SKILLS.get(skill)
    if slot is not None:
        return slot
    from .skill_tree import BY_KEY
    info = BY_KEY.get(skill)
    return SkillSlot(info.tab, info.row, info.col) if info else None


def plan_key_for(cfg) -> str:
    """Which skill plan to spend by: the build chosen on the Setup tab
    (build_override) when it has a plan, else cfg.build, else Blizzard."""
    forced = str(getattr(cfg, "build_override", "auto") or "auto")
    if forced in SKILL_PLANS:
        return forced
    build = str(getattr(cfg, "build", "blizzard") or "blizzard")
    return build if build in SKILL_PLANS else "blizzard"


@dataclass
class StatPlan:
    """Stat points: strength and dexterity to gear requirements, the rest to
    vitality, with an optional trickle into energy."""
    target_strength: int = 60
    target_dexterity: int = 35
    energy_every_n_levels: int = 0     # 0 = never; sorcs usually skip energy
    # Remaining points go to vitality.


@dataclass
class UICoords:
    """Pixel geometry for the skill tree and character screen.

    The Sorceress trees are a regular lattice, so three numbers per tree
    replace dozens of hardcoded button positions.
    """
    # Measured at 1920x1080 from the user's recording (2026-11-15).
    # Tree tabs run along the TOP of the skill panel (Cold/Lightning/Fire).
    tree_tabs: List[Tuple[int, int]] = field(default_factory=lambda: [
        (1411, 123), (1582, 123), (1757, 123)])
    # Centre of the row-0 / col-0 icon slot, and the lattice pitch.
    tree_origin: Tuple[int, int] = (1431, 211)
    tree_cell_w: int = 151
    tree_cell_h: int = 103
    # D2R learns a skill when you click its ICON; there is no separate '+'.
    plus_offset: Tuple[int, int] = (0, 0)
    # Character screen '+' buttons (only drawn while points are unspent)
    stat_plus: Dict[str, Tuple[int, int]] = field(default_factory=lambda: {
        "strength": (277, 244),
        "dexterity": (277, 393),
        "vitality": (277, 542),
        "energy": (277, 634),
    })
    # The "New Skill" button that appears bottom-right after a level-up
    new_skill_button: Tuple[int, int] = (1447, 808)
    # Bump when the defaults are re-measured. A saved ui.json from an older
    # layout is ignored, or it would silently put the wrong numbers back.
    layout_version: int = 2
    # Unspent-point indicators (used only for logging)
    skill_points_roi: Tuple[int, int, int, int] = (1395, 870, 60, 22)

    def skill_plus_xy(self, slot: SkillSlot) -> Tuple[int, int]:
        ox, oy = self.tree_origin
        x = ox + slot.col * self.tree_cell_w + self.plus_offset[0]
        y = oy + slot.row * self.tree_cell_h + self.plus_offset[1]
        return int(x), int(y)

    def save(self, path: str) -> None:
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(asdict(self), fh, indent=2)

    @classmethod
    def load(cls, path: str) -> "UICoords":
        if not os.path.exists(path):
            return cls()
        with open(path, "r", encoding="utf-8") as fh:
            raw = json.load(fh)
        obj = cls()
        if int(raw.get("layout_version", 1)) < obj.layout_version:
            logger.warning("Ignoring %s: it holds the old (wrong) skill-tree "
                           "and stat-button coordinates. Using the layout "
                           "measured from your own screen instead.", path)
            return obj
        for key, value in raw.items():
            if hasattr(obj, key):
                if key == "tree_tabs":
                    value = [tuple(v) for v in value]
                elif key in ("tree_origin", "plus_offset", "skill_points_roi",
                             "new_skill_button"):
                    value = tuple(value)
                elif key == "stat_plus":
                    value = {k: tuple(v) for k, v in value.items()}
                setattr(obj, key, value)
        return obj


class ProgressionManager:
    def __init__(self, cfg: BotConfig, input_ctrl: InputController,
                 ui: Optional[UICoords] = None,
                 stats: Optional[StatPlan] = None):
        self.cfg = cfg
        self.input = input_ctrl
        self.ui = ui or UICoords()
        self.stats = stats or StatPlan()
        # the build set on the Setup tab wins over the default plan
        self.plan_key = plan_key_for(cfg)
        self.plan: List[SkillStep] = SKILL_PLANS[self.plan_key]()
        self.spent_through_level = 0
        self.auto_spend_points = bool(getattr(cfg, "auto_spend_points", False))
        # Set by the engine when memory is attached: the player's stats
        # {stat id: value}. With it, points are counted from the game itself
        # and every click is confirmed.
        self.mem_stats: Optional[Callable[[], Optional[Dict[int, int]]]] = None
        # Set by the engine: {skill id: hard points} of the character's
        # skills. With it the next points come from the guide and what the
        # character really has (playbook.next_points), not from "the last
        # n steps of the schedule".
        self.mem_hard: Optional[Callable[[], Optional[Dict[int, int]]]] = None
        # () -> None when the plan may spend, else why not (build_id)
        self.spend_guard: Optional[Callable[[], Optional[str]]] = None
        self.allocated: Dict[str, int] = {}
        self.stat_points_spent = {"strength": 0, "dexterity": 0,
                                  "vitality": 0, "energy": 0}

    def use_build(self, build: str) -> bool:
        """Follow the skill plan of `build` (a build_id key) from now on, if
        there is one. True when the plan changed."""
        if build not in SKILL_PLANS or build == self.plan_key:
            return False
        logger.info("Skill plan: %s -> %s (the character's build)",
                    self.plan_key, build)
        self.plan_key = build
        self.plan = SKILL_PLANS[build]()
        return True

    def skipped(self, level: int, hard: Dict[str, int]) -> List[str]:
        """Skills the plan put points into before `level` that the
        character has none of: it is not following this plan."""
        want: Dict[str, int] = {}
        for s in self.plan:
            if s.at_level < level:
                want[s.skill] = want.get(s.skill, 0) + s.points
        return [sk for sk, n in want.items() if n > 0 and not hard.get(sk)]

    # ------------------------------------------------------------------

    def pending_skills(self, level: int) -> List[SkillStep]:
        return [s for s in self.plan
                if self.spent_through_level < s.at_level <= level]

    def plan_summary(self, level: int, lookahead: int = 6) -> List[str]:
        out = []
        for step in self.plan:
            if step.at_level > level:
                out.append(f"L{step.at_level}: +{step.points} {step.skill}")
            if len(out) >= lookahead:
                break
        return out

    def total_points_in(self, skill: str) -> int:
        return self.allocated.get(skill, 0)

    # ------------------------------------------------------------------

    # Called with the number of skill points that appeared WITHOUT a level
    # up -- a quest reward (Den of Evil). 16:07 live: Akara's speech gave
    # the point when the bot clicked her to trade, before it ever "talked".
    on_bonus_skill = None
    _spent_at_level = None

    def spend_all(self, level: int) -> int:
        """Memory-verified when attached; the old blind path otherwise."""
        if self.mem_stats is not None:
            st = self.mem_stats() or {}
            unspent, lvl = int(st.get(5, 0) or 0), st.get(12)
            if (unspent > 0 and lvl is not None
                    and self._spent_at_level == lvl
                    and callable(self.on_bonus_skill)):
                try:
                    self.on_bonus_skill(unspent)
                except Exception as exc:
                    logger.error("bonus skill hook failed: %s", exc)
            r = spend_with_memory(self)
            after = self.mem_stats() or {}
            if int(after.get(5, 0) or 0) == 0 and after.get(12) is not None:
                self._spent_at_level = after.get(12)
            return r["skills"] + r["stats"]
        return self.spend_skill_points(level)

    def spend_skill_points(self, level: int) -> int:
        """Allocate every skill point owed up to `level`."""
        steps = self.pending_skills(level)
        if not steps:
            return 0
        if not self.auto_spend_points:
            logger.info("%d skill point(s) owed (auto-spend is OFF): %s",
                        sum(s.points for s in steps),
                        ", ".join(f"{s.points}x{s.skill}" for s in steps))
            self.spent_through_level = level
            return 0

        logger.info("Spending skill points up to level %d", level)
        self.input.press_key(self.cfg.keys.skill_tree)
        time.sleep(0.4)
        spent = 0
        current_tab = -1
        try:
            for step in steps:
                slot = SORC_SKILLS.get(step.skill)
                if slot is None:
                    logger.error("unknown skill in plan: %s", step.skill)
                    continue
                if slot.tree != current_tab:
                    tx, ty = self.ui.tree_tabs[slot.tree]
                    self.input.click(tx, ty)
                    time.sleep(0.25)
                    current_tab = slot.tree
                px, py = self.ui.skill_plus_xy(slot)
                for _ in range(step.points):
                    self.input.click(px, py)
                    time.sleep(0.18)
                    spent += 1
                self.allocated[step.skill] = (
                    self.allocated.get(step.skill, 0) + step.points)
                logger.info("  +%d %s (total %d)", step.points, step.skill,
                            self.allocated[step.skill])
        finally:
            self.input.press_key(self.cfg.keys.skill_tree)
            time.sleep(0.15)
            self.input.press_key(getattr(self.cfg.keys, "clear_screen", "space"))
            time.sleep(0.20)
        self.spent_through_level = level
        return spent

    def spend_stat_points(self, level: int, points_available: int = 5) -> int:
        """Strength/dex to target, then vitality."""
        if not self.auto_spend_points or points_available <= 0:
            if points_available > 0:
                logger.info("%d stat point(s) owed (auto-spend is OFF)",
                            points_available)
            return 0
        order: List[str] = []
        if self.stat_points_spent["strength"] < self.stats.target_strength:
            order.append("strength")
        if self.stat_points_spent["dexterity"] < self.stats.target_dexterity:
            order.append("dexterity")
        if (self.stats.energy_every_n_levels
                and level % self.stats.energy_every_n_levels == 0):
            order.append("energy")
        order.append("vitality")

        self.input.press_key(self.cfg.keys.character_screen)
        time.sleep(0.4)
        spent = 0
        try:
            for _ in range(points_available):
                stat = order[0]
                if stat != "vitality":
                    target = getattr(self.stats, f"target_{stat}", 0)
                    if self.stat_points_spent[stat] >= target:
                        order.pop(0)
                        stat = order[0]
                xy = self.ui.stat_plus.get(stat)
                if not xy:
                    break
                self.input.click(*xy)
                self.stat_points_spent[stat] += 1
                spent += 1
                time.sleep(0.15)
        finally:
            self.input.press_key(self.cfg.keys.character_screen)
            time.sleep(0.15)
            self.input.press_key(getattr(self.cfg.keys, "clear_screen", "space"))
            time.sleep(0.20)
        logger.info("Spent %d stat points (%s)", spent, self.stat_points_spent)
        return spent


# ----------------------------------------------------------------------
# Memory-verified spending
# ----------------------------------------------------------------------

STAT_IDS = {"strength": 0, "energy": 1, "dexterity": 2, "vitality": 3}
STATPTS, NEWSKILLS, LEVEL = 4, 5, 12
# Of each batch of stat points at most this many go to Strength/Dexterity
# while they are below target; the rest is Vitality, so early levels still
# gain life.
MAX_GEAR_STAT_POINTS_PER_BATCH = 2


def choose_skills(plan: List[SkillStep], level: int, n: int) -> List[str]:
    """The last `n` single points the plan schedules at or below `level`.

    Points are counted from the game (unspent skill points), not from a
    bookkeeping counter, so a point the user spent by hand, or a quest
    reward, cannot make the plan drift."""
    seq: List[str] = []
    for step in plan:
        if step.at_level <= level:
            seq += [step.skill] * step.points
    return seq[-n:] if n > 0 else []


def choose_stats(stats: Dict[int, int], plan: StatPlan, n: int) -> List[str]:
    out: List[str] = []
    s = stats.get(STAT_IDS["strength"], 0)
    d = stats.get(STAT_IDS["dexterity"], 0)
    gear = 0
    for _ in range(n):
        if gear < MAX_GEAR_STAT_POINTS_PER_BATCH and s < plan.target_strength:
            out.append("strength"); s += 1; gear += 1
        elif gear < MAX_GEAR_STAT_POINTS_PER_BATCH and d < plan.target_dexterity:
            out.append("dexterity"); d += 1; gear += 1
        else:
            out.append("vitality")
    return out


def _wait_for(read, pred, timeout: float = 1.2) -> Optional[Dict[int, int]]:
    end = time.monotonic() + timeout
    last = None
    while time.monotonic() < end:
        last = read()
        if last and pred(last):
            return last
        time.sleep(0.08)
    return None


def spend_with_memory(pm: "ProgressionManager") -> Dict[str, int]:
    """Spend every unspent point the GAME reports, confirming each click.

    A click that does not move the unspent counter is retried once, then
    the whole thing stops with the panel closed -- never clicking blind."""
    read = pm.mem_stats
    result = {"skills": 0, "stats": 0}
    s = read() if read else None
    if not s:
        return result
    level = s.get(LEVEL, 0)
    skill_pts, stat_pts = s.get(NEWSKILLS, 0), s.get(STATPTS, 0)
    if not (skill_pts or stat_pts):
        return result
    if not pm.auto_spend_points:
        logger.info("Unspent points (memory): %d skill, %d stat -- "
                    "auto-spend is OFF", skill_pts, stat_pts)
        return result
    # The plan is a Sorceress leveling plan: never pour it into another
    # class or a build that has already gone its own way (a level 99 the
    # user built by hand). Set by the engine from build identification.
    guard = getattr(pm, "spend_guard", None)
    why = guard() if callable(guard) else None
    if why:
        if getattr(pm, "_guard_said", None) != why:
            logger.warning("Unspent points (memory): %d skill, %d stat -- "
                           "NOT spending: %s. Spend them yourself.",
                           skill_pts, stat_pts, why)
            pm._guard_said = why
        return result

    clear_key = getattr(pm.cfg.keys, "clear_screen", "space")

    picks: Optional[List[str]] = []
    if skill_pts:
        picks = None
        hard = None
        if callable(getattr(pm, "mem_hard", None)):
            try:
                hard = pm.mem_hard()
            except Exception:
                hard = None
        if hard is not None:
            from .playbook import next_points, resolve
            from .skill_tree import SKILLS
            if resolve(pm.plan_key):
                picks = [SKILLS[sid].key for sid in
                         next_points(pm.plan_key, level, hard, skill_pts)]
                if not picks:
                    logger.info("Unspent points (memory): %d skill -- the "
                                "%s guide has nothing to put them in at "
                                "level %d yet; saving them", skill_pts,
                                pm.plan_key, level)
        if picks is None:
            picks = choose_skills(pm.plan, level, skill_pts)
    if picks:
        logger.info("Spending %d skill point(s) at level %d: %s",
                    len(picks), level, ", ".join(picks))
        pm.input.press_key(clear_key)
        time.sleep(0.15)
        pm.input.press_key(pm.cfg.keys.skill_tree)
        t_toggles = 1
        time.sleep(0.45)
        tab = -1
        try:
            for skill in picks:
                slot = skill_slot(skill)
                if slot is None:
                    logger.error("Plan names an unknown skill: %s", skill)
                    break
                if slot.tree != tab:
                    pm.input.click(*pm.ui.tree_tabs[slot.tree])
                    time.sleep(0.25)
                    tab = slot.tree
                before = (read() or {}).get(NEWSKILLS, 0)
                px, py = pm.ui.skill_plus_xy(slot)
                ok = None
                for attempt in range(3):
                    if attempt == 0:
                        pm.input.click(px, py)
                    elif attempt == 1:
                        # The initial 'T' press can be dropped right after a
                        # portal transition or panel dismissal: clear and re-open.
                        pm.input.press_key(clear_key)
                        time.sleep(0.15)
                        pm.input.press_key(pm.cfg.keys.skill_tree)
                        t_toggles += 1
                        time.sleep(0.45)
                        pm.input.click(*pm.ui.tree_tabs[slot.tree])
                        time.sleep(0.25)
                        tab = slot.tree
                        pm.input.click(px + 10, py - 8)
                    else:
                        pm.input.click(*pm.ui.tree_tabs[slot.tree])
                        time.sleep(0.25)
                        tab = slot.tree
                        pm.input.click(px, py)
                    ok = _wait_for(read, lambda st: st.get(NEWSKILLS, 0)
                                   < before)
                    if ok:
                        break
                if not ok:
                    logger.error("Clicking %s did not spend a point (still %d "
                                 "unspent). Stopping -- check the skill-tree "
                                 "position or prerequisites.", skill, before)
                    break
                result["skills"] += 1
                pm.allocated[skill] = pm.allocated.get(skill, 0) + 1
                logger.info("  +1 %s (confirmed in memory)", skill)
        finally:
            if t_toggles % 2 == 1:
                pm.input.press_key(pm.cfg.keys.skill_tree)
                time.sleep(0.15)
            pm.input.press_key(clear_key)
            time.sleep(0.2)

    s = read() or {}
    stat_pts = s.get(STATPTS, 0)
    if stat_pts:
        picks = choose_stats(s, pm.stats, stat_pts)
        logger.info("Spending %d stat point(s): %s", len(picks),
                    ", ".join(picks))
        pm.input.press_key(pm.cfg.keys.character_screen)
        time.sleep(0.45)
        try:
            for stat in picks:
                sid = STAT_IDS[stat]
                cur = read() or {}
                before_pts, before_val = cur.get(STATPTS, 0), cur.get(sid, 0)
                ok = None
                for attempt in range(2):
                    pm.input.click(*pm.ui.stat_plus[stat])
                    ok = _wait_for(read, lambda st: st.get(STATPTS, 0)
                                   < before_pts and st.get(sid, 0)
                                   > before_val)
                    if ok:
                        break
                if not ok:
                    logger.error("Clicking %s '+' did not register. Stopping "
                                 "-- check the stat button positions.", stat)
                    break
                result["stats"] += 1
                pm.stat_points_spent[stat] += 1
                logger.info("  +1 %s -> %d (confirmed in memory)", stat,
                            ok.get(sid, 0))
        finally:
            pm.input.press_key(pm.cfg.keys.character_screen)
            time.sleep(0.15)
            pm.input.press_key(clear_key)
            time.sleep(0.2)
    return result
