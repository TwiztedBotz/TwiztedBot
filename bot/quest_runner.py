"""
Interprets Step data from routes.py against the live game.

Honest scope statement, because this is the part people over-trust: the
area-clearing, boss and farming steps are reliable, because they only need
"is there a threat on screen" and "teleport along this path".  The dialogue
and object-interaction steps are NOT reliable, because they depend on a
template matching a sprite that moves, animates and is occluded.  A missing
or non-matching template makes the step report NOT_FOUND; optional steps are
skipped and required steps abort the route rather than wedging the bot.

That asymmetry is why the campaign interleaves farm loops with quest acts:
the farm loops do the levelling work unattended, and the quest acts are the
ones you should watch the first time through.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass
from enum import Enum, auto
from typing import Callable, Dict, Optional, Tuple

from .combat import SorceressCombat
from .config import BotConfig
from .input_controller import InputController
from .logkit import get_logger
from .navigation import IsometricNavigator
from .pickit import PickitEngine
from .progression import ProgressionManager
from .routes import Kind, Route, Step, immunities_for
from .vision import ScreenCapture, TemplateStore

logger = get_logger("quest")


def _look_inv(town):
    """The inventory for a check that only looks (gold, belt, readiness):
    the reader process's reading up to 0.3 s old will do."""
    try:
        return town.inv(max_age=0.3)
    except TypeError:                      # a town without max_age
        return town.inv()


class Outcome(Enum):
    OK = auto()
    SKIPPED = auto()
    NOT_FOUND = auto()
    TIMEOUT = auto()
    ABORTED = auto()


@dataclass
class StepResult:
    step: Step
    outcome: Outcome
    detail: str = ""
    elapsed: float = 0.0


@dataclass
class RunStats:
    routes_completed: int = 0
    steps_ok: int = 0
    steps_skipped: int = 0
    steps_failed: int = 0
    items_picked: int = 0
    bosses_killed: int = 0
    current_step: str = ""
    current_route: str = ""


class QuestRunner:
    def __init__(self, cfg: BotConfig, input_ctrl: InputController,
                 capture: ScreenCapture, nav: IsometricNavigator,
                 combat: SorceressCombat, pickit: PickitEngine,
                 progression: ProgressionManager,
                 templates: TemplateStore,
                 should_stop: Optional[Callable[[], bool]] = None,
                 on_town_trip: Optional[Callable[[], None]] = None):
        self.cfg = cfg
        self.input = input_ctrl
        self.capture = capture
        self.nav = nav
        self.combat = combat
        self.pickit = pickit
        self.progression = progression
        self.templates = templates
        self.should_stop = should_stop or (lambda: False)
        self.on_town_trip = on_town_trip
        self.stats = RunStats()

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _interrupted(self) -> bool:
        abort = getattr(self.input, "emergency_abort", None)
        return (self.should_stop() or self.input.yield_if_priority()
                or bool(abort is not None and abort.is_set()))

    def _clock(self) -> float:
        fn = getattr(getattr(self, "input", None), "active_clock", None)
        return float(fn()) if callable(fn) else time.monotonic()

    def _locate(self, template: str,
                threshold: float = 0.80) -> Optional[Tuple[int, int]]:
        if not template or not self.templates.has(template):
            return None
        frame = self.capture.grab(self.cfg.viewport)
        match = self.templates.find(frame, template, threshold)
        if match is None:
            return None
        return self.cfg.viewport.to_screen(match.x, match.y)

    def _locate_fullscreen(self, template: str,
                           threshold: float = 0.80) -> Optional[Tuple[int, int]]:
        from .config import ROI
        if not template or not self.templates.has(template):
            return None
        full = ROI(0, 0, self.cfg.screen_width, self.cfg.screen_height)
        frame = self.capture.grab(full)
        match = self.templates.find(frame, template, threshold)
        return (match.x, match.y) if match else None

    # ------------------------------------------------------------------
    # Step handlers
    # ------------------------------------------------------------------

    def _do_town(self, step: Step) -> StepResult:
        logger.info("TOWN: %s", step.note or "routine")
        if getattr(self, "mem_town", None) is None and self.on_town_trip is None:
            logger.warning("TOWN step without game memory: the town trip "
                           "needs memory (MemTown). This step only re-reads "
                           "the belt and the character level.")
        if self.on_town_trip:
            self.on_town_trip()
        if getattr(self, "mem_town", None) is None:
            self.pickit.check_inventory_space()
        self.combat.maintain_buffs(force=True)
        return StepResult(step, Outcome.OK)

    def _do_points(self, step: Step) -> StepResult:
        level = self.cfg.character_level
        spent = self.progression.spend_all(level)
        return StepResult(step, Outcome.OK, f"{spent} points")

    def _do_waypoint(self, step: Step) -> StepResult:
        """Open the waypoint panel and click the destination."""
        if not self.templates.has(step.template):
            return StepResult(step, Outcome.NOT_FOUND,
                              f"no template {step.template}")
        wp = self._locate("objects/waypoint") or self._locate(step.template)
        if wp is None:
            return StepResult(step, Outcome.NOT_FOUND, "waypoint not visible")
        self.input.click(wp[0], wp[1])
        time.sleep(0.8)
        dest = self._locate_fullscreen(step.template, threshold=0.78)
        if dest is None:
            self.input.press_key(self.cfg.keys.waypoint_menu_close)
            return StepResult(step, Outcome.NOT_FOUND,
                              f"{step.target} not in waypoint list")
        self.input.click(dest[0], dest[1])
        time.sleep(2.2)
        self.nav.reset()
        return StepResult(step, Outcome.OK, step.target)

    # ------------------------------------------------------------------
    # Common sense: readiness and town trips (memory)
    # ------------------------------------------------------------------

    TOWN_CHECK_SEC = 5.0

    def _try_waypoint_to_town(self, why: str) -> bool:
        """If a Waypoint is within `cfg.nav.wp_prefer_dist` and we are not near
        death, use it to return to town instead of spending a TP scroll."""
        nav = getattr(self, "mem_nav", None)
        if nav is None or getattr(nav, "r", None) is None:
            return False
        hp = getattr(self, "hp_pct_now", lambda: 100.0)() or 100.0
        if hp < self.NEAR_DEATH_PCT:
            return False
        hook = getattr(nav, "waypoint_hook", None)
        if not callable(hook):
            return False
        try:
            from .memory.d2r import UNIT_OBJECT
            from .memory.d2r_map import act_of
            from .memory.d2r_objects import WAYPOINTS
            from .memory.d2r_waypoints import WAYPOINT_LEVELS
            import math
            p = nav.r.player()
            here = nav.area()
            if p is None or here is None or here not in WAYPOINT_LEVELS.get(act_of(here), []):
                return False
            max_dist = float(getattr(self.cfg.nav, "wp_prefer_dist", 85.0))
            wps = [u for u in nav.r.units((UNIT_OBJECT,), with_stats=False)
                   if u.cls in WAYPOINTS]
            if not wps:
                known_pos = (getattr(nav, "wp_coords", None) or {}).get(here)
                if (known_pos is not None
                        and math.hypot(known_pos[0] - p.x,
                                       known_pos[1] - p.y) <= max_dist
                        and callable(getattr(nav, "move_toward", None))):
                    logger.info("TOWN TRIP: walking toward remembered waypoint "
                                "(%.1f units away, <= %.1f)",
                                math.hypot(known_pos[0] - p.x,
                                           known_pos[1] - p.y), max_dist)
                    for _ in range(8):
                        if self._interrupted():
                            break
                        nav.move_toward(known_pos, why="return to waypoint")
                        wps = [u for u in nav.r.units((UNIT_OBJECT,),
                                                      with_stats=False)
                               if u.cls in WAYPOINTS]
                        if wps:
                            break
                    p = nav.r.player()
                    if p is None:
                        return False
            if not wps:
                return False
            wp = min(wps, key=lambda u: math.hypot(u.x - p.x, u.y - p.y))
            dist = math.hypot(wp.x - p.x, wp.y - p.y)
            if dist > max_dist:
                return False
            town_lvl = WAYPOINT_LEVELS[act_of(here)][0]
            logger.info("TOWN TRIP: waypoint is %.1f units away (<= %.1f) -- "
                        "using waypoint to town instead of TP (%s)",
                        dist, max_dist, why)
            if not hook(here, town_lvl):
                return False
            return bool(nav.in_town())
        except Exception as exc:
            logger.debug("waypoint to town failed: %s", exc)
            return False

    def _try_walk_to_town(self, why: str) -> bool:
        """If in a wilderness area directly adjacent to town with 0 TP
        scrolls, walk back into town instead of failing on a missing portal."""
        nav = getattr(self, "mem_nav", None)
        if nav is None or not callable(getattr(nav, "travel", None)):
            return False
        try:
            if nav.in_town():
                return True
            from .memory.d2r_map import act_of
            from .memory.d2r_nav import walk_linked
            here = nav.area()
            town_lvl = {1: 1, 2: 40, 3: 75, 4: 103, 5: 109}.get(act_of(here))
            if town_lvl is None or not walk_linked(here, town_lvl):
                return False
            logger.info("TOWN TRIP: 0 TP scrolls and adjacent to town -- "
                        "walking back to town (%s)", why)
            deadline = self._clock() + 15.0
            blocked = 0
            for _ in range(25):
                if self._interrupted() or self._clock() >= deadline:
                    break
                if nav.in_town():
                    return True
                res = nav.travel(town_lvl)
                if getattr(res, "moved", False):
                    blocked = 0
                else:
                    blocked += 1
                    if blocked >= 6:
                        break
            return bool(nav.in_town())
        except Exception as exc:
            logger.debug("walk to town failed: %s", exc)
            return False

    def town_trip(self, why: str, force: bool = False,
                  in_town=None, stay: bool = False) -> bool:
        """Return to town (preferring a nearby Waypoint within X distance,
        otherwise opening a Town Portal), run the memory town routine (and
        `in_town`), then return via portal or waypoint. Timed
        (bot/looptime.py, "town")."""
        from . import looptime as _lt
        t0 = time.perf_counter()
        town = getattr(self, "mem_town", None)
        clock = None
        if town is not None:
            try:
                from .memory.d2r_town import TownClock
                clock = town.__dict__.setdefault("tclock", TownClock())
                clock.reset()
            except Exception:
                clock = None
        try:
            return self._town_trip(why, force=force, in_town=in_town,
                                   stay=stay)
        finally:
            t1 = time.perf_counter()
            _lt.add("town", t1 - t0)
            if clock is not None and clock.run_at is not None:
                try:
                    logger.info(clock.line(t1 - t0, t0, t1))
                except Exception:
                    pass

    def _town_trip(self, why: str, force: bool = False,
                   in_town=None, stay: bool = False) -> bool:
        town = getattr(self, "mem_town", None)
        nav = getattr(self, "mem_nav", None)
        if town is None or nav is None:
            return False
        if nav.in_town():
            self._portal_fail_streak = 0
            if force or town.has_work():
                town.run()
            if in_town is not None:
                in_town()
            return True
        logger.info("TOWN TRIP: %s", why)
        # Sweep immediate threats BEFORE opening a portal so the TP is safe
        # and the bot can enter town immediately after casting it.
        try:
            self.secure_area("before the town portal", fast_for_portal=True)
        except TypeError:
            self.secure_area("before the town portal")
        if self._interrupted():
            return False
        try:
            self.portal_from = nav.area()        # where our portal leads
        except Exception:
            self.portal_from = None
        via_wp = self._try_waypoint_to_town(why)
        if self._interrupted():
            return False
        via_walk = False
        if not via_wp:
            try:
                inv_tp = town.inv()
                tp_left = (inv_tp.charges("tbk", "tsc")
                           if inv_tp is not None else -1)
            except Exception:
                tp_left = -1
            if tp_left == 0:
                via_walk = self._try_walk_to_town(why)
                if self._interrupted():
                    return False
        if not via_wp and not via_walk and not town.portal_to_town():
            logger.warning("TOWN TRIP: could not open a portal (%s)", why)
            self._portal_fail_streak = int(
                getattr(self, "_portal_fail_streak", 0)) + 1
            on_stranded = getattr(self, "on_stranded", None)
            if (callable(on_stranded)
                    and self._portal_fail_streak >= 3
                    and any(k in (why or "").lower()
                            for k in ("mana", "healing", "potion", "before "))):
                try:
                    inv = town.inv()
                    tp_left = inv.charges("tbk", "tsc") if inv is not None else -1
                except Exception:
                    tp_left = -1
                if tp_left == 0:
                    logger.warning(
                        "TOWN TRIP: stranded (%s, 0 TP scrolls, %d failed "
                        "attempts) -- saving & exiting to restock in town",
                        why, self._portal_fail_streak)
                    self._portal_fail_streak = 0
                    on_stranded(f"stranded: {why} and 0 TP scrolls")
            return False
        self._portal_fail_streak = 0
        # portal_to_town / waypoint_hook already waited on memory in_town()
        time.sleep(0.4)
        rep = town.run()
        logger.info("TOWN TRIP done: %d actions, %d failed", len(rep.done),
                    len(rep.failed))
        if in_town is not None and not self._interrupted():
            try:
                in_town()
            except Exception as exc:
                logger.error("TOWN TRIP: extra errand failed: %s", exc)
        if stay:
            logger.info("TOWN TRIP: staying in town (%s)", why)
            return True
        if via_wp and self.portal_from is not None:
            hook = getattr(nav, "waypoint_hook", None)
            if callable(hook) and hook(nav.area(), self.portal_from):
                self.secure_area("back from town")
                return True
        if via_walk:
            logger.info("TOWN TRIP: walked back to town; the route will "
                        "walk out of town")
            return True
        # walk to the portal first (14:57:46: clicking it from where the
        # trip ended failed 3 times; walking there worked a moment later)
        if not self.use_open_portal():
            logger.warning("TOWN TRIP: could not take the portal back; the "
                           "route will walk out of town")
            return True
        # whatever wandered up to the portal while we were in town
        self.secure_area("back from town")
        return True

    portal_from = None          # level our last town portal was cast in
    tp_chicken_pending = False  # set by the town-portal chicken (fsm)

    def after_tp_chicken(self) -> bool:
        """After the town-portal chicken: heal and restock, take the portal
        straight back and fight on arrival (user, 2026-11-26: "Immediately
        upon reentry to the boss area we should attack, and kite")."""
        self.tp_chicken_pending = False
        town = getattr(self, "mem_town", None)
        nav = getattr(self, "mem_nav", None)
        if town is None or nav is None or not nav.in_town():
            return False
        logger.info("TOWN TRIP: after the town-portal chicken -- restock, "
                    "then straight back through the portal")
        try:
            town.run()
        except Exception as exc:
            logger.error("TOWN TRIP: restock after the TP chicken failed: %s",
                         exc)
        if self._interrupted():
            return True
        if self.use_open_portal():
            self.secure_area("back through the portal")   # fight at once
        return True
    wp_known = None             # () -> set of active waypoint levels

    def _portal_worth_it(self, nav, origin=None) -> bool:
        """Take the open portal only if it is the quick way to the current
        target. 18:56 live: a portal left open in Tower Cellar 5 was taken
        at start while the objective was Dark Wood -- five cellar levels,
        the tower and Black Marsh on foot instead of the Stony Field
        waypoint."""
        tgt = getattr(nav, "target_area", None)
        if not tgt:
            return True
        from .memory.d2r_nav import route_len
        if origin is None:
            origin = self.portal_from
        portal = route_len(origin, tgt) if origin is not None else None
        here = None
        try:
            here = nav.area()
        except Exception:
            pass
        alts = []
        if here is not None:
            walk = route_len(here, tgt)
            if walk is not None:
                alts.append(walk)
        known = set()
        try:
            known = set(self.wp_known() or ()) if callable(self.wp_known) \
                else set()
        except Exception:
            known = set()
        for w in known:
            if w == here:
                continue
            n = route_len(w, tgt)
            if n is not None:
                alts.append(n + 1)
        best = min(alts) if alts else None
        if portal is not None and (best is None or portal <= best):
            return True
        if portal is None and best is None:
            return True                  # nothing better known
        from .memory.d2r_map import level_name
        logger.info("Open portal (to %s) is not the way to %s -- using the "
                    "waypoint/walking instead",
                    level_name(origin) if origin is not None
                    else "somewhere unknown", level_name(tgt))
        return False

    NEAR_DEATH_PCT = 40.0
    SECURE_SEC = 45.0

    def secure_area(self, why: str, fast_for_portal: bool = False) -> bool:
        """Check memory for nearby monsters; clear immediate threats before
        opening a portal (unless near death). When fast_for_portal=True, skip
        distant packs and container sweeping so TP opening & entry stay fast."""
        hp_now = getattr(self, "hp_pct_now", lambda: 100.0)
        close_px = float(getattr(
            getattr(getattr(self, "cfg", None), "combat", None),
            "danger_kite_radius_px", 220.0)) * 1.8

        def _relevant(items):
            if not fast_for_portal:
                return items
            return [t for t in items
                    if getattr(t, "distance_px", 0.0) <= close_px]

        threats = _relevant(self.combat.scan_threats())
        if not threats:
            return True
        hp = hp_now()
        if hp is None or hp < 0:
            hp = 100.0
        if hp < self.NEAR_DEATH_PCT:
            logger.warning("SECURE (%s): %d group(s) of monsters near but "
                           "life is %.0f%% -- not fighting", why,
                           len(threats), hp)
            return False
        logger.info("SECURE (%s): %d group(s) of monsters near -- clearing "
                    "first", why, len(threats))
        self.combat.begin_engagement()
        deadline = self._clock() + self.SECURE_SEC
        while self._clock() < deadline:
            if self._interrupted():
                return False
            if fast_for_portal and not _relevant(self.combat.scan_threats()):
                break
            hp = hp_now()
            if hp is None or hp < 0:
                hp = 100.0
            if hp < self.NEAR_DEATH_PCT:
                logger.warning("SECURE (%s): life %.0f%% -- stop fighting",
                               why, hp)
                return False
            self._watch_boss()
            self._quest_near()
            if not self.combat.tick():
                break
        self._boss_watch_at = 0.0
        self._watch_boss()
        clear = not _relevant(self.combat.scan_threats())
        loot = getattr(self, "mem_loot", None)
        if clear and loot is not None:
            try:
                picked = loot.sweep()
                self.stats.items_picked += picked
            except Exception as exc:
                logger.error("loot after securing failed: %s", exc)
            if not fast_for_portal:
                self._open_objects(radius=15.0, budget=10.0)
        logger.info("SECURE (%s): %s", why, "clear" if clear
                    else "monsters still near")
        return clear

    def use_open_portal(self, max_dist: float = 120.0) -> bool:
        """In town with our portal standing open (cast earlier, by us or by
        the user): take it back to where it leads instead of walking."""
        town = getattr(self, "mem_town", None)
        nav = getattr(self, "mem_nav", None)
        if town is None or nav is None or not nav.in_town():
            return False
        from .memory.d2r import UNIT_OBJECT
        from .memory.d2r_town import TOWN_PORTAL
        import math
        u, spot, dest = (town.town_portal() if hasattr(town, "town_portal")
                         else (None, None, None))
        if u is None and spot is None:
            # only a town portal (59): a red portal in town (60) is a
            # quest's way somewhere -- Anya's to Nihlathak's Temple stays
            # open in Harrogath for good and is not where the bot was
            u, _p = town._nearest(UNIT_OBJECT, {TOWN_PORTAL})
            spot = (u.x, u.y) if u is not None else None
        p = town.r.player() if getattr(town, "r", None) is not None else None
        if spot is None or p is None:
            return False
        far = math.hypot(spot[0] - p.x, spot[1] - p.y)
        if far > max_dist and u is not None:
            return False
        origin = self._portal_origin(dest)
        if not self._portal_worth_it(nav, origin):
            return False
        from .memory.d2r_map import level_name
        logger.info("An open town portal %sis %.0f away -- taking it%s",
                    "(out of sight, last seen there) " if u is None else "",
                    far, f" (it leads to {level_name(origin)})"
                    if origin is not None else "")
        if u is None and not self._walk_to_portal_spot(town, nav, spot):
            logger.info("Portal: not where it was seen -- it has closed")
            town.forget_portal()
            return False
        town.walk_to(UNIT_OBJECT, {TOWN_PORTAL}, near=6.0, timeout=20)
        if not nav.in_town():
            ok = True                    # stepped into it while walking there
        else:
            ok = town.take_portal(to_town=False)
        logger.info("Portal: %s -> %s", "taken" if ok else "FAILED",
                    nav.status().get("area_name"))
        if ok and dest is not None:
            try:
                here = nav.area()
            except Exception:
                here = None
            if here is not None and here != dest:
                logger.info("Portal: memory said it leads to %s, it led to "
                            "%s", level_name(dest), level_name(here))
        return ok

    def _portal_origin(self, dest):
        """Where the open portal leads: the level we cast it in this
        session, else the portal's own record in memory (after a restart,
        or a portal the user cast)."""
        cast_in = self.portal_from
        if cast_in is not None:
            if dest is not None and dest != cast_in:
                from .memory.d2r_map import level_name
                logger.info("Portal: cast in %s but memory reads %s -- "
                            "going by where it was cast",
                            level_name(cast_in), level_name(dest))
            return cast_in
        return dest

    def _walk_to_portal_spot(self, town, nav, spot, timeout: float = 25.0
                             ) -> bool:
        """Walk back to where the portal was seen until it is loaded."""
        import math
        import time as _time
        clock = getattr(self, "_clock", None) or _time.monotonic
        end = clock() + timeout
        stalls = 0
        best = float("inf")
        while clock() < end and not self._interrupted():
            u, _sp, _d = town.town_portal()
            if u is not None:
                return True
            p = town.r.player()
            if p is None:
                return False
            d = math.hypot(spot[0] - p.x, spot[1] - p.y)
            if d < 6.0:
                return False               # standing there, nothing: closed
            if d < best - 1.0:
                best, stalls = d, 0
            else:
                stalls += 1
                if stalls >= 6:
                    return False
            nav.move_toward(spot, why="town portal")
        return False

    def check_readiness(self, threats_present: bool = False):
        """Go to town when the character is not fit to carry on; tidy the
        bag in the field when that is enough. Returns the verdict or None."""
        town = getattr(self, "mem_town", None)
        nav = getattr(self, "mem_nav", None)
        if town is None or nav is None or nav.in_town():
            return None
        now = time.monotonic()
        if now - getattr(self, "_ready_at", 0.0) < self.TOWN_CHECK_SEC:
            return getattr(self, "_ready_last", None)
        self._ready_at = now
        from .readiness import assess, BOSS_AREAS
        inv = _look_inv(town)
        if inv is None:
            return None
        hp = getattr(self, "hp_pct_now", lambda: 100.0)()
        mana = getattr(self, "mana_pct_now", lambda: 100.0)()
        hands_off = bool(getattr(town, "hands_off", None))
        r = assess(inv, town.prof, hp_pct=hp or 100.0, columns=town.columns,
                   failed_equips=getattr(town, "failed_equips", ()),
                   mana_pct=mana if mana is not None else 100.0,
                   hands_off=hands_off)
        self._ready_last = r
        if r.plan is not None and (r.plan.drop or (
                r.plan.identify and inv.charges("ibk", "isc") > 0) or [
                d for d in r.plan.equip if d.item.identified]
                or town._belt_fillable(inv)       # refill from the bag
                or town.merc_ready()):            # gear for the merc
            belt_now = inv.potions("belt")
            bag_now = inv.potions("bag")
            urgent_refill = (town._belt_fillable(inv) and (
                (belt_now["mp"] == 0 and bag_now["mp"] > 0)
                or (belt_now["hp"] == 0 and bag_now["hp"] > 0)))
            if not threats_present or urgent_refill:
                from . import looptime as _lt
                t0 = time.perf_counter()
                try:
                    town.field_tidy()
                finally:
                    _lt.add("tidy", time.perf_counter() - t0)
                inv2 = town.inv()
                if inv2 is not None:
                    inv = inv2
                    r = assess(inv, town.prof, hp_pct=hp or 100.0,
                               columns=town.columns,
                               failed_equips=getattr(town, "failed_equips", ()),
                               mana_pct=mana if mana is not None else 100.0,
                               hands_off=hands_off)
                    self._ready_last = r
        loot = getattr(self, "mem_loot", None)
        if loot is not None and getattr(loot, "bag_full_for_loot", False):
            if inv.find_bag_space(2, 3) is None:
                r.go_town = True
                if "bag full -- cannot pick up loot" not in r.reasons:
                    r.reasons.append("bag full -- cannot pick up loot")
            else:
                loot.bag_full_for_loot = False
        merc_dead = getattr(self, "merc_dead", None)
        try:
            dead = bool(callable(merc_dead) and merc_dead())
        except Exception:
            dead = False
        if dead and not threats_present and \
                now - getattr(self, "_merc_trip_at", -1e9) >= 300.0:
            self._merc_trip_at = now
            logger.warning("MERC: the mercenary is dead -- town trip to "
                           "resurrect it")
            self.town_trip("mercenary is dead")
            return r
        if r.go_town and (r.urgent or not threats_present):
            # If only non-urgent low mana triggered town and we have 0 TP
            # scrolls and aren't adjacent to town, avoid futile portal failures
            # / stranded chicken while mana regenerates naturally.
            if (not r.urgent and r.reasons
                    and all("mana" in rs.lower() for rs in r.reasons)
                    and inv.charges("tbk", "tsc") == 0):
                try:
                    from .memory.d2r_map import act_of
                    from .memory.d2r_nav import walk_linked
                    here = nav.area()
                    town_lvl = {1: 1, 2: 40, 3: 75, 4: 103, 5: 109}.get(
                        act_of(here))
                    adj_town = (town_lvl is not None
                                and walk_linked(here, town_lvl))
                except Exception:
                    adj_town = False
                if not adj_town:
                    return r
            # If the only reason to go to town is missing potions, don't
            # ping-pong through waypoints/portals when we can't afford even
            # a minor potion and have nothing to sell.
            potion_only = bool(r.reasons) and all(
                any(k in reason.lower() for k in ("healing potion", "mana potion"))
                for reason in r.reasons)
            if potion_only:
                total_gold = int(inv.gold or 0) + int(
                    getattr(inv, "gold_stash", 0) or 0)
                has_sell = bool(r.plan is not None and r.plan.sell)
                min_cost = (30 if any("healing" in rs.lower() for rs in r.reasons)
                            else 60)
                if not has_sell and total_gold < min_cost:
                    return r
            # A trip that could not fix things (no gold for potions) must not
            # turn into a portal loop: wait before trying again.
            bag_issue = any("bag" in reason.lower() for reason in r.reasons)
            mana_issue = any("mana" in reason.lower() for reason in r.reasons)
            gap = 25.0 if r.urgent else (
                30.0 if (bag_issue or mana_issue) else 180.0)
            if now - getattr(self, "_trip_at", -1e9) >= gap:
                self._trip_at = now
                self.town_trip("; ".join(r.reasons))
                if loot is not None:
                    loot.bag_full_for_loot = False
        return r

    def boss_gate(self) -> Optional[str]:
        """In a boss area: refuse to fight unprepared. Returns why, or
        None when ready (after a town trip if one was needed)."""
        nav = getattr(self, "mem_nav", None)
        town = getattr(self, "mem_town", None)
        if nav is None or town is None:
            return None
        from .readiness import assess, BOSS_AREAS
        area = nav.area()
        if area not in BOSS_AREAS:
            return None
        tgt = getattr(nav, "target_area", None)
        if tgt is not None and tgt != area:
            return None
        inv = _look_inv(town)
        if inv is None:
            return None
        hands_off = bool(getattr(town, "hands_off", None))
        key = (getattr(nav, "_game", None), area)
        r = assess(inv, town.prof, columns=town.columns,
                   failed_equips=getattr(town, "failed_equips", ()),
                   hands_off=hands_off)
        if r.boss_ok:
            self.__dict__.get("_gate_stalls", {}).pop(key, None)
            return None
        logger.warning("BOSS GATE (%s): not ready -- %s", BOSS_AREAS[area],
                       "; ".join(r.boss_reasons))
        self.town_trip("before " + BOSS_AREAS[area])
        inv = town.inv()
        r = assess(inv, town.prof, columns=town.columns,
                   failed_equips=getattr(town, "failed_equips", ()),
                   hands_off=hands_off) \
            if inv else r
        if r.boss_ok:
            self.__dict__.get("_gate_stalls", {}).pop(key, None)
            return None
        return "; ".join(r.boss_reasons)

    BOSS_GATE_STALLS = 3     # town trips that did not open the boss gate

    def _gate_stalled(self, nav, area, why: str) -> bool:
        """True when the boss gate has refused this area this many times in
        a row in this game: the town trips are not fixing it (no room for
        the drop, gear it will not wear ...), so stop here and let the
        engine pause instead of skipping every run in silence. 2026-12-20:
        206 skipped runs in a row on the same "no room for the drop"."""
        key = (getattr(nav, "_game", None), area)
        stalls = self.__dict__.setdefault("_gate_stalls", {})
        n = stalls.get(key, 0) + 1
        if n < self.BOSS_GATE_STALLS:
            stalls[key] = n
            return False
        stalls.pop(key, None)
        logger.error("BOSS GATE (%s): still not ready after %d town trips "
                     "this game (%s) -- pausing so it can be looked at",
                     area, self.BOSS_GATE_STALLS, why)
        hook = getattr(self, "on_gate_stall", None)
        if callable(hook):
            try:
                hook(area, why)
            except Exception as exc:
                logger.debug("gate stall hook failed: %s", exc)
        return True

    def _skip_clearing_here(self, area: Optional[int] = None) -> bool:
        """True while heading to an objective (transit / seeking waypoint /
        scripted object stage) where unnecessary fighting, looting and
        containers are skipped until reaching the main boss/target area."""
        nav = getattr(self, "mem_nav", None)
        if nav is None:
            return False
        if area is None:
            try:
                area = getattr(nav, "area", lambda: None)()
            except Exception:
                area = None
        tgt_area = getattr(nav, "target_area", None)
        if tgt_area is not None and area is not None and area != tgt_area:
            return True
        try:
            fn = getattr(nav, "needs_waypoint", None)
            if callable(fn) and fn():
                return True
        except Exception:
            pass
        obj_kind = getattr(nav, "objective_kind", "")
        obj_quest = getattr(nav, "objective_quest", "")
        if obj_kind in ("quest", "boss") and obj_quest:
            from .quests import SCRIPTS
            # a stage that is a kill (the Jade Figurine from a unique, the
            # council's flail) clears its level; 2026-12-13 21:14 Spider
            # Forest: 0 kills in 43 s, "skipping clear", no figurine
            if obj_quest in SCRIPTS \
                    and not getattr(nav, "objective_clear", False):
                return True
        return False

    def _explore_memory(self, step: Step) -> StepResult:
        """Explore with the game's own map (bot/memory/d2r_nav.py): leave
        town, sweep the level room by room, go to monsters. Ends as soon as
        something hostile is in range so the route's CLEAR step fights it."""
        nav = self.mem_nav
        if self.tp_chicken_pending:
            self.after_tp_chicken()
        budget = min(step.timeout_sec, 45.0)
        deadline = self._clock() + budget
        moves = blocked = 0
        gated_area = None
        from .looptime import Lap
        lap = getattr(self, "_explore_lap", None)
        if lap is None:
            lap = self._explore_lap = Lap("explore")
        lap.resume()                 # fights and town trips are not counted
        while self._clock() < deadline:
            lap.report()
            if self._interrupted():
                return StepResult(step, Outcome.ABORTED, "interrupted")
            area = getattr(nav, "area", lambda: None)()
            if area != gated_area:
                gated_area = area
                why = self.boss_gate()
                if why:
                    logger.warning("Skipping this area: not ready for its "
                                   "boss (%s)", why)
                    if self._gate_stalled(nav, area, why):
                        return StepResult(step, Outcome.ABORTED,
                                          f"boss gate stalled: {why}")
                    if self._clock is time.monotonic:
                        end_wait = self._clock() + 2.0
                        while self._clock() < end_wait and not self._interrupted():
                            time.sleep(0.2)
                    return StepResult(step, Outcome.SKIPPED,
                                      f"boss area, not ready: {why}")
            boss_check = getattr(self, "boss_check", None)
            if callable(boss_check):
                try:
                    if boss_check():
                        return StepResult(step, Outcome.OK,
                                          "quest boss is dead")
                except Exception as exc:
                    logger.debug("boss check failed: %s", exc)
            lap.mark("checks")
            objs = getattr(self, "mem_objects", None)
            if objs is not None and hasattr(objs, "activate_waypoint"):
                try:
                    acted = objs.activate_waypoint()
                    lap.mark("waypoint")
                    if acted:
                        moves += 1
                        blocked = 0
                        continue
                except Exception as exc:
                    logger.debug("waypoint activate failed: %s", exc)
            obj_mode = bool(
                getattr(nav, "objective_kind", "") in ("quest", "boss")
                and getattr(nav, "objective_quest", "") != "den_of_evil")
            need_wp = False
            try:
                fn = getattr(nav, "needs_waypoint", None)
                need_wp = bool(callable(fn) and fn())
            except Exception:
                need_wp = False
            skip_clear = self._skip_clearing_here(area)
            lap.mark("checks")
            threats = self.combat.scan_threats()
            lap.mark("threat scan")
            # its own phase: it holds the town trips and the bag tidying it
            # starts (2026-12-19: "threat scan" was 21% of exploring with
            # those inside it)
            self.check_readiness(threats_present=bool(threats))
            lap.mark("readiness")
            if threats and self._smart_fights():
                # fight or skip by reason (bot/engage.py): the groups not
                # worth it are left alone for a few seconds, so the fight
                # only goes after the ones chosen
                if self._choose_fights():
                    self._quest_near()
                    return StepResult(step, Outcome.OK,
                                      f"monsters to fight after {moves} "
                                      "moves")
                threats = []
            if threats:
                close_r = float(self.cfg.combat.danger_kite_radius_px)
                if skip_clear:
                    # Objective remains top priority, but clear close threats
                    # in our path (and around warp entrances) so we don't kite
                    # endlessly or click an entrance under melee attack.
                    nav_stuck = int(getattr(nav, "stuck", 0) or 0)
                    is_blocked = (blocked >= 2 or nav_stuck >= 2)
                    nw_fn = getattr(nav, "near_warp_entrance", None)
                    try:
                        near_warp = bool(nw_fn()) if callable(nw_fn) else False
                    except Exception:
                        near_warp = False
                    engage_r = max(close_r, 340.0) if near_warp else close_r
                    has_close = any(
                        getattr(t, "distance_px", 0.0) <= engage_r
                        for t in threats)
                    if has_close or is_blocked:
                        if hasattr(self.combat, "begin_engagement"):
                            self.combat.begin_engagement()
                        engage_obj = getattr(self.combat, "engage", None)
                        has_cast_counter = hasattr(engage_obj, "casts")
                        clear_end = self._clock() + (8.0 if near_warp else 6.0)
                        post_threats = threats
                        safe_r = (max(close_r + 120.0, 360.0)
                                  if near_warp else (close_r + 120.0))
                        for _ in range(14):
                            if self._interrupted() or self._clock() >= clear_end:
                                break
                            if not self.combat.tick():
                                post_threats = []
                                break
                            post_threats = self.combat.scan_threats()
                            if not post_threats:
                                break
                            engage_obj = getattr(self.combat, "engage", None)
                            abandoned = bool(
                                getattr(engage_obj, "abandoned", False))
                            casts_done = int(
                                getattr(engage_obj, "casts", 0) or 0)
                            if abandoned or (
                                (not has_cast_counter or casts_done > 0)
                                and all(getattr(t, "distance_px", 0.0) > safe_r
                                        for t in post_threats)
                            ):
                                break
                        if is_blocked:
                            blocked = 0
                        # When gold is low or belt is missing potions, quickly
                        # scoop up drops only when enemies aren't still on top of us.
                        casts_after = int(
                            getattr(getattr(self.combat, "engage", None),
                                    "casts", 0) or 0)
                        threats_clear = not any(
                            getattr(t, "distance_px", 0.0) <= close_r + 140.0
                            for t in post_threats)
                        if threats_clear and (
                            not has_cast_counter or not post_threats
                            or casts_after > 0
                        ):
                            loot = getattr(self, "mem_loot", None)
                            town = getattr(self, "mem_town", None)
                            if loot is not None and town is not None:
                                try:
                                    inv_l = _look_inv(town)
                                    if inv_l is not None:
                                        tg = int(inv_l.gold or 0) + int(
                                            getattr(inv_l, "gold_stash", 0) or 0)
                                        bp = inv_l.potions("belt")
                                        if tg < 2500 or bp.get("hp", 0) < 3 \
                                                or bp.get("mp", 0) < 3:
                                            picked = loot.sweep()
                                            self.stats.items_picked += picked
                                except Exception:
                                    pass
                else:
                    self._quest_near()
                    return StepResult(step, Outcome.OK,
                                      f"monsters in range after {moves} moves")
            # a scripted quest (bot/quests.py): its object, portal or
            # town errand when the stage's area is reached
            lap.mark("fights")
            quest_hook = getattr(self, "quest_hook", None)
            if callable(quest_hook) and not need_wp:
                try:
                    acted = quest_hook()
                    lap.mark("quest")
                    if acted:
                        moves += 1
                        continue
                except Exception as exc:
                    logger.warning("quest step failed: %s", exc)
            lap.mark("quest")
            if not skip_clear and not obj_mode and not need_wp \
                    and moves % 3 == 0:
                self._open_objects(radius=20.0, budget=12.0)
            lap.mark("objects")
            res = nav.explore_step()
            lap.mark("move")
            if res.moved:
                moves += 1
                lap.moved()
                blocked = 0
            elif res.status == "cleared":
                # every room of the level seen: the FSM may start a new
                # game instead of sweeping it again (farming)
                self.level_cleared = area
                return StepResult(step, Outcome.OK, res.detail)
            elif res.status == "no_map":
                logger.warning("memory nav: %s", res.detail)
                return StepResult(step, Outcome.OK, f"no_map: {res.detail}")
            else:
                blocked += 1
                if blocked >= 12:
                    return StepResult(step, Outcome.OK,
                                      f"blocked: {res.detail}")
        return StepResult(step, Outcome.OK, f"explored {moves} moves")

    def _do_explore(self, step: Step) -> StepResult:
        """A* toward a heading, watching for the target template."""
        if getattr(self, "mem_nav", None) is not None:
            try:
                res = self._explore_memory(step)
            except Exception as exc:
                logger.error("memory nav failed: %s", exc)
                res = StepResult(step, Outcome.OK, f"no_map: {exc}")
            if res is not None:
                return res
            return StepResult(step, Outcome.OK, "waiting for memory map")
        goal = tuple(step.grid_goal or (self.cfg.nav.grid_w - 8, 12))
        deadline = self._clock() + step.timeout_sec
        for i in range(step.max_steps):
            if self._interrupted():
                return StepResult(step, Outcome.ABORTED, "interrupted")
            if self._clock() > deadline:
                return StepResult(step, Outcome.TIMEOUT,
                                  f"after {i} hops")
            found = self._locate(step.template) if step.template else None
            if found:
                logger.info("EXPLORE: found %s after %d hops",
                            step.template, i)
                return StepResult(step, Outcome.OK, f"{i} hops")
            # A dense pack interrupts exploration; let the FSM fight it.
            threats = self.combat.scan_threats()
            if threats and threats[0].distance_px < self.cfg.combat.danger_kite_radius_px:
                self.combat.begin_engagement()
                while self.combat.tick() and not self._interrupted():
                    pass
            # With the unit list, "explore" means "go to the nearest
            # monster" instead of hopping at random.
            seek = getattr(self, "seek_target", None)
            point = None
            if seek is not None and not step.template:
                try:
                    point = seek()
                except Exception as exc:
                    logger.debug("seek failed: %s", exc)
            if point is not None:
                self.input.cast_at(self.cfg.keys.teleport, point[0], point[1])
                time.sleep(self.cfg.timing.teleport_sec())
                continue
            hop = self.nav.teleport_step(goal)
            time.sleep(self.cfg.timing.teleport_sec())
            if hop.reached:
                return StepResult(step, Outcome.OK, "reached goal cell")
        if not step.template:
            # No template means this step is "move around and fight", not
            # "find a specific thing". Exhausting the hops is success.
            return StepResult(step, Outcome.OK,
                              f"wandered {step.max_steps} hops")
        return StepResult(step, Outcome.NOT_FOUND,
                          f"{step.max_steps} hops exhausted")

    def _do_find(self, step: Step) -> StepResult:
        found = self._locate(step.template)
        if found is None:
            return StepResult(step, Outcome.NOT_FOUND, step.template)
        import math
        dist = math.hypot(found[0] - self.cfg.player_center_x,
                          found[1] - self.cfg.player_center_y)
        if dist > self.cfg.pickit.pickup_range_px:
            self.input.cast_at(self.cfg.keys.teleport, found[0], found[1])
            time.sleep(self.cfg.timing.teleport_sec())
        self.input.click(found[0], found[1])
        time.sleep(0.5)
        return StepResult(step, Outcome.OK, step.target)

    def _do_portal(self, step: Step) -> StepResult:
        found = self._locate(step.template)
        if found is None:
            return StepResult(step, Outcome.NOT_FOUND, step.template)
        self.input.click(found[0], found[1])
        time.sleep(2.4)              # zone transition
        self.nav.reset()
        return StepResult(step, Outcome.OK, step.target)

    _boss_watch_at = 0.0

    def _watch_boss(self) -> None:
        """Ask the quest-boss watch during fights (every 0.5 s): the boss
        dies in a fight, and her body may be gone by the next explore step
        (18:28 live: killed before a town trip, never seen dead)."""
        now = time.monotonic()
        if now - self._boss_watch_at < 0.5:
            return
        self._boss_watch_at = now
        check = getattr(self, "boss_check", None)
        if callable(check):
            try:
                check()
            except Exception as exc:
                logger.debug("boss check failed: %s", exc)

    def _quest_near(self) -> None:
        near = getattr(self, "quest_near", None)
        if callable(near):
            try:
                near()
            except Exception as exc:
                logger.debug("quest-near check failed: %s", exc)

    # ---- fight or skip (bot/engage.py) ---------------------------------
    SKIP_SEC = 6.0             # a skipped group is looked at again after

    def _smart_fights(self) -> bool:
        return str(getattr(self.cfg, "fight_policy", "classic")) == "smart" \
            and callable(getattr(self, "engage_situation", None))

    def _choose_fights(self) -> bool:
        """Decide for each group of monsters in range: fight or skip. The
        skipped ones are left alone (tactics) for SKIP_SEC. True when one
        or more groups are to be fought. Each decision is logged once."""
        from .engage import FIGHT, Closing, decide, group_units
        try:
            s = self.engage_situation()
        except Exception as exc:
            logger.debug("fight policy: no situation (%s) -- fighting", exc)
            return True
        if s is None:
            return True
        targets = list(getattr(self.combat, "_targets", []) or [])
        tactics = getattr(self.combat, "tactics", None)
        nav = getattr(self, "mem_nav", None)
        p = None
        try:
            p = nav.r.player() if nav is not None else None
        except Exception:
            p = None
        if p is None or not targets:
            return bool(targets)
        closing = self.__dict__.setdefault("_closing", Closing())
        dists = {t.unit_id: math.hypot(t.world[0] - p.x, t.world[1] - p.y)
                 for t in targets if getattr(t, "world", None)}
        moving = closing.update(self._clock(), dists)

        def elite(uid) -> bool:
            if tactics is None:
                return False
            try:
                from .memory.d2r_tactics import (F_CHAMPION, F_SUPERUNIQUE,
                                                 F_UNIQUE)
                return bool(tactics.flags(uid) & (F_CHAMPION | F_UNIQUE
                                                  | F_SUPERUNIQUE))
            except Exception:
                return False

        def immune(uid) -> bool:
            try:
                return tactics is not None and \
                    tactics.resist_penalty(uid) >= 3.0
            except Exception:
                return False
        path = list(getattr(nav, "last_path", None) or [])[:40]
        goal = getattr(nav, "last_goal", None)
        groups = group_units(targets, (p.x, p.y), path=path, goal=goal,
                             elite_of=elite, immune_of=immune,
                             closing=moving)
        fight = False
        said = self.__dict__.setdefault("_fight_said", {})
        now = self._clock()
        for g in groups:
            action, why = decide(g, s)
            key = (frozenset(g.ids), action)
            if now - said.get(key, -99.0) > 10.0:
                said[key] = now
                logger.info("%s: %d monster%s %.0f away -- %s",
                            action.upper(), g.size,
                            "" if g.size == 1 else "s", g.dist, why)
            if action == FIGHT:
                fight = True
            elif tactics is not None:
                ign = getattr(tactics, "_ignored", None)
                if isinstance(ign, dict):
                    for uid in g.ids:
                        ign[uid] = tactics.clock() + self.SKIP_SEC
        if len(said) > 400:
            said.clear()
        return fight

    def _do_clear(self, step: Step) -> StepResult:
        if self._skip_clearing_here() and not self._smart_fights():
            return StepResult(step, Outcome.OK,
                              "skipping clear (moving to objective)")
        self.combat.begin_engagement()
        deadline = self._clock() + step.timeout_sec
        while self._clock() < deadline:
            if self._interrupted():
                return StepResult(step, Outcome.ABORTED, "interrupted")
            self._watch_boss()
            self._quest_near()
            self.check_readiness(threats_present=True)
            if not self.combat.tick():
                detail = ("abandoned (stalemate)"
                          if self.combat.engage.abandoned else "clear")
                return StepResult(step, Outcome.OK, detail)
        return StepResult(step, Outcome.TIMEOUT, "clear timeout")

    def _do_boss(self, step: Step) -> StepResult:
        logger.info("BOSS: %s%s", step.target,
                    f" -- {step.note}" if step.note else "")
        self.combat.maintain_buffs(force=True)
        self.combat.begin_engagement()
        deadline = self._clock() + step.timeout_sec
        while self._clock() < deadline:
            if self._interrupted():
                return StepResult(step, Outcome.ABORTED, "interrupted")
            self._watch_boss()
            self.check_readiness(threats_present=True)
            if not self.combat.tick():
                if not self.combat.engage.abandoned:
                    self.stats.bosses_killed += 1
                    return StepResult(step, Outcome.OK, step.target)
                return StepResult(step, Outcome.TIMEOUT, "stalemate")
        return StepResult(step, Outcome.TIMEOUT, f"{step.target} timeout")

    def _open_objects(self, radius: float = 30.0, budget: float = 25.0
                      ) -> int:
        """Chests, racks, rocks, corpses, shrines near the character; then
        pick up what fell out. Quiet no-op without memory."""
        objs = getattr(self, "mem_objects", None)
        if objs is None:
            return 0
        try:
            n = objs.sweep(radius=radius, budget_sec=budget)
        except Exception as exc:
            logger.error("objects failed: %s", exc)
            return 0
        loot = getattr(self, "mem_loot", None)
        if n and loot is not None:
            try:
                picked = loot.sweep()
                self.stats.items_picked += picked
                self.pickit.items_picked = (getattr(self.pickit,
                                                    "items_picked", 0)
                                            + picked)
            except Exception as exc:
                logger.error("loot after objects failed: %s", exc)
        return n

    OBJECTIVE_LOOT_RADIUS = 30.0

    def _do_loot(self, step: Step) -> StepResult:
        if self._skip_clearing_here():
            # on the way to an objective what the pickit wants close by is
            # still picked up (2026-11-24 17:2x Arcane Sanctuary: out of
            # mana with mana potions on the ground; user: "also loot is
            # important") -- no detours: within OBJECTIVE_LOOT_RADIUS only
            got = 0
            loot = getattr(self, "mem_loot", None)
            if loot is not None:
                from . import tuning
                try:
                    got = loot.sweep(max_items=6, budget_sec=10.0,
                                     radius=tuning.get(
                                         "loot.objective_radius",
                                         self.OBJECTIVE_LOOT_RADIUS))
                    self.stats.items_picked += got
                    self.pickit.items_picked = (getattr(
                        self.pickit, "items_picked", 0) + got)
                except Exception as exc:
                    logger.debug("loot on the way failed: %s", exc)
            return StepResult(step, Outcome.OK,
                              "on the way to the objective: "
                              f"{got} item(s) picked up nearby")
        loot = getattr(self, "mem_loot", None)
        if loot is not None:
            try:
                picked = loot.sweep()
                opened = self._open_objects()
                # keeps the inventory re-check (fsm) in step with pickups
                self.pickit.items_picked = (getattr(self.pickit,
                                                    "items_picked", 0)
                                            + picked)
                self.stats.items_picked += picked
                try:
                    self.check_readiness()
                except Exception as exc:
                    logger.error("readiness check failed: %s", exc)
                return StepResult(step, Outcome.OK,
                                  f"{picked} items, {opened} objects")
            except Exception as exc:
                logger.error("memory loot failed: %s", exc)
                return StepResult(step, Outcome.OK, "0 items")
        picked = self.pickit.sweep()
        self.stats.items_picked += picked
        return StepResult(step, Outcome.OK, f"{picked} items")

    def _do_talk(self, step: Step) -> StepResult:
        found = self._locate(step.template)
        if found is None:
            return StepResult(step, Outcome.NOT_FOUND, step.template)
        self.input.click(found[0], found[1])
        time.sleep(1.0)
        for option in step.dialogue:
            spot = self._locate_fullscreen(option, threshold=0.78)
            if spot is None:
                logger.info("TALK: dialogue option %s not found", option)
                break
            self.input.click(spot[0], spot[1])
            time.sleep(0.8)
        self.input.press_key(self.cfg.keys.waypoint_menu_close)
        return StepResult(step, Outcome.OK, step.target)

    def _do_gate(self, step: Step) -> StepResult:
        try:
            needed = int(step.target)
        except ValueError:
            return StepResult(step, Outcome.SKIPPED, "bad gate")
        if self.cfg.character_level < needed:
            return StepResult(step, Outcome.ABORTED,
                              f"level {self.cfg.character_level} < {needed}")
        return StepResult(step, Outcome.OK)

    def _do_difficulty(self, step: Step) -> StepResult:
        logger.warning("DIFFICULTY CHANGE to %s requires creating a new game "
                       "from the character select screen. This bot does not "
                       "drive the pre-game menus; set difficulty manually, "
                       "then resume.", step.target)
        self.cfg.difficulty = step.target
        return StepResult(step, Outcome.SKIPPED, "manual step")

    # ------------------------------------------------------------------

    _HANDLERS: Dict[Kind, str] = {
        Kind.TOWN: "_do_town",
        Kind.POINTS: "_do_points",
        Kind.WAYPOINT: "_do_waypoint",
        Kind.EXPLORE: "_do_explore",
        Kind.FIND: "_do_find",
        Kind.PORTAL: "_do_portal",
        Kind.CLEAR: "_do_clear",
        Kind.BOSS: "_do_boss",
        Kind.LOOT: "_do_loot",
        Kind.TALK: "_do_talk",
        Kind.GATE: "_do_gate",
        Kind.DIFFICULTY: "_do_difficulty",
    }

    def run_step(self, step: Step) -> StepResult:
        started = self._clock()
        self.stats.current_step = f"{step.kind.value}:{step.target or step.template}"
        handler_name = self._HANDLERS.get(step.kind)
        if handler_name is None:
            return StepResult(step, Outcome.SKIPPED, "no handler")
        try:
            result = getattr(self, handler_name)(step)
        except Exception as exc:
            logger.error("step %s raised: %s", self.stats.current_step, exc)
            result = StepResult(step, Outcome.ABORTED, str(exc))
        result.elapsed = max(0.0, self._clock() - started)

        if result.outcome is Outcome.OK:
            self.stats.steps_ok += 1
        elif result.outcome in (Outcome.SKIPPED,):
            self.stats.steps_skipped += 1
        else:
            self.stats.steps_failed += 1
        return result

    def run_route(self, route: Route, start_index: int = 0) -> bool:
        """Execute a route from `start_index` (0-based). Returns True if it finished."""
        self.stats.current_route = route.name
        logger.info("=== ROUTE %s (act %d, %s, min level %d)%s ===",
                    route.name, route.act, route.difficulty, route.min_level,
                    f" [resuming step {start_index + 1}]" if start_index > 0 else "")
        if self.cfg.character_level < route.min_level:
            logger.warning("Character level %d is below the %d recommended "
                           "for %s. Continuing anyway, but expect deaths.",
                           self.cfg.character_level, route.min_level,
                           route.name)

        start_index = max(0, min(start_index, len(route.steps)))
        for index, step in enumerate(route.steps[start_index:],
                                     start_index + 1):
            self.current_step_index = index - 1
            if self.should_stop():
                logger.info("Route halted by request at step %d", index)
                return False
            key = (step.target or step.template or "").split("/")[-1]
            self.combat.set_area_immunities(
                immunities_for(route.difficulty, key))

            result = self.run_step(step)
            tag = result.outcome.name
            logger.info("[%2d/%2d] %-9s %-26s %-9s %.1fs %s",
                        index, len(route.steps), step.kind.value,
                        step.target or step.template, tag, result.elapsed,
                        result.detail)

            if result.outcome in (Outcome.NOT_FOUND, Outcome.TIMEOUT):
                if step.optional:
                    continue
                logger.warning("Required step failed (%s). Ending route early "
                               "-- this usually means a missing or stale "
                               "template.", result.detail)
                return False
            if result.outcome is Outcome.ABORTED:
                return False

        self.current_step_index = 0
        self.stats.routes_completed += 1
        logger.info("=== ROUTE %s complete ===", route.name)
        return True
