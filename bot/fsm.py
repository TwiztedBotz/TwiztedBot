"""
The hierarchical state machine and the public BotEngine facade the GUI drives.

State flow:

    IDLE -> TOWN_PREP -> RUN_ROUTE -> {COMBAT/LOOT handled inside the runner}
                               |
                               +-> BETWEEN_RUNS -> TOWN_PREP (loop)
                               +-> CHICKEN_RECOVERY -> IDLE

CHICKEN_RECOVERY is a real state here, not a logging stub: it reports what
happened, counts the event, and parks the bot safely at the menu.  Resuming
re-enters TOWN_PREP, because after a Save & Exit you are not in a game.
"""

from __future__ import annotations

import os
import queue
import threading
import time
from dataclasses import dataclass, field
from enum import Enum, auto
from typing import Callable, Dict, List, Optional

from .combat import SorceressCombat
from .config import BotConfig, load_or_default
from .input_controller import InputController
from .logkit import get_logger
from .navigation import IsometricNavigator
from .pickit import PickitEngine
from .progression import ProgressionManager, StatPlan, UICoords
from .quest_runner import QuestRunner, RunStats
from .routes import CampaignStage, FARM_LOOPS, build_campaign
from .survival import SurvivalMonitor, TelemetryState
from .belt import BeltReader
from .targeting import MemoryTargets, TargetingSystem
from .vision import ScreenCapture, Telemetry, TemplateStore
from .memory.offsets import OffsetProfile, game_build_id
from .memory.telemetry import HybridTelemetry, MemoryTelemetry
from .memory.input_inject import InputInjector

logger = get_logger("fsm")

try:
    import keyboard as kb
    _HAS_KEYBOARD = True
except Exception:                                      # pragma: no cover
    kb = None
    _HAS_KEYBOARD = False


class State(Enum):
    IDLE = auto()
    TOWN_PREP = auto()
    RUN_ROUTE = auto()
    BETWEEN_RUNS = auto()
    CHICKEN_COUNTDOWN = auto()
    CHICKEN_RECOVERY = auto()
    STOPPED = auto()


@dataclass
class SessionStats:
    started_at: float = field(default_factory=time.time)
    runs_started: int = 0
    runs_completed: int = 0
    deaths_avoided: int = 0
    levels_gained: int = 0
    starting_level: int = 1

    @property
    def uptime_sec(self) -> float:
        return time.time() - self.started_at


class BotEngine:
    """Owns every subsystem.  The GUI only ever touches this class."""

    def __init__(self, cfg: Optional[BotConfig] = None,
                 profile_path: str = os.path.join("profiles", "default.json"),
                 ui_path: str = os.path.join("profiles", "ui.json")):
        self.profile_path = profile_path
        self.ui_path = ui_path
        self.cfg = cfg or load_or_default(profile_path)

        # Dashboard feeds: faults (every warning/error the bot logs, minus
        # known chatter) and valuable finds (bot/valuables.py)
        import logging as _logging
        from .alerts import AlertCenter, AlertLogHandler
        from .valuables import ValuableLog
        self.alerts = AlertCenter()
        _logging.getLogger("d2r").addHandler(AlertLogHandler(self.alerts))
        self.valuables = ValuableLog(load_existing=False)

        self.capture = ScreenCapture()
        self._fit_to_screen()
        self.vision_telemetry = Telemetry(self.cfg, self.capture)

        # Memory reading is opt-in and additive: if no profile is present, or
        # the game has been patched since it was made, the bot runs on screen
        # reading alone.
        self.game: Optional[object] = None
        self.memory_telemetry: Optional[MemoryTelemetry] = None
        self.offsets: Optional[OffsetProfile] = None
        self.telemetry_reader = HybridTelemetry(self.vision_telemetry,
                                                memory_only=True)
        self.d2r = None
        self._try_attach_memory()

        self.state_data = TelemetryState()
        self.input = InputController(self.cfg)
        self.survival = SurvivalMonitor(self.cfg, self.input, self.state_data,
                                        self.capture, self.telemetry_reader)
        self.nav = IsometricNavigator(self.cfg, self.input, self.capture)
        self.templates = TemplateStore(self.cfg.template_dir)

        # Memory-only targeting: D2RTargets is attached via _wire_memory().
        self.struct_reader = self._build_struct_reader()
        providers = []
        if self.d2r is None and self.struct_reader is not None \
                and self.game is not None:
            providers.append(MemoryTargets(self.cfg, self.struct_reader,
                                           self.game.main_module.base))
        self.targeting = TargetingSystem(providers)

        from .rl_learner import AdaptiveBotLearner
        self.learner = AdaptiveBotLearner()
        # Learning step 1: a proficiency scoreboard, and a ledger that
        # credits time, XP and kills to the area they happened in.
        from .diagnostics import learning_dir
        from .run_ledger import RunLedger
        from .scoreboard import Scoreboard
        self.scoreboard = Scoreboard(learning_dir())
        self.learner.scoreboard = self.scoreboard
        self.ledger = RunLedger(
            xp_fn=self._xp_now,
            items_fn=lambda: int(getattr(getattr(self, "runner", None)
                                         and self.runner.stats,
                                         "items_picked", 0) or 0))
        self.ledger.on_segment = self.scoreboard.segment
        logger.info("Learning data: %s", learning_dir())
        self.combat = SorceressCombat(self.cfg, self.input, self.capture,
                                      self.targeting, learner=self.learner)
        self.combat.on_fight_end = (
            lambda s: self.ledger.add_kills(int(s.get("kills") or 0)))
        self.combat.hp_pct_now = lambda: float(
            getattr(self.state_data, "hp_pct", 100.0))
        self.combat.mana_pct_now = lambda: float(
            getattr(self.state_data, "mana_pct", 100.0))
        self.pickit = PickitEngine(self.cfg, self.input, self.capture)
        self.belt = BeltReader(self.cfg, self.capture)
        self.progression = ProgressionManager(
            self.cfg, self.input, UICoords.load(ui_path), StatPlan())

        # combat casts the single-target spell only once the skill binder
        # has put it on its key: the secondary key for a build with a second
        # attack skill (Frozen Orb for Blizzard / Orb), else the
        # single_target key (Fire Bolt / Ice Bolt)
        self.combat.difficulty_now = lambda: self._difficulty_index()
        self.combat.cheap_ready = lambda: self.combat.single_target_ready(
            getattr(getattr(self, "skill_binder", None), "bound", None))
        self.runner = QuestRunner(
            self.cfg, self.input, self.capture, self.nav, self.combat,
            self.pickit, self.progression, self.templates,
            should_stop=self._should_stop, on_town_trip=self._town_trip)
        # fight or skip by reason (bot/engage.py, Setup tab "Fights")
        self.runner.engage_situation = self._engage_situation

        if self.d2r is not None:
            self._wire_memory()

        self.state = State.IDLE
        self.session = SessionStats(starting_level=self.cfg.character_level)
        self.campaign: List[CampaignStage] = build_campaign()
        self.stage_index = 0
        self.farm_runs_done = 0

        self._stop_flag = threading.Event()
        self._pause_flag = threading.Event()
        self._pause_flag.set()
        self.input.stop_check = lambda: bool(
            self._stop_flag.is_set()
            or self._pause_flag.is_set()
            or self.state_data.chickened)
        self._thread: Optional[threading.Thread] = None
        self._hotkeys_bound = False
        self._last_autodiag = 0.0
        self.on_state_change: Optional[Callable[[State], None]] = None
        # In-game INSERT calibration (see calibrate_flow.py). While a job is
        # armed, INSERT records corners instead of probing.
        self.corner_job: Optional[Dict[str, object]] = None
        self.calibration_results: "queue.Queue[Dict[str, object]]" = \
            queue.Queue()
        # Chicken recovery countdown state
        self._chicken_deadline: Optional[float] = None
        self._chicken_cancelled: bool = False
        self._chicken_auto_game: bool = False
        self._paused_route_ctx: Optional[Dict[str, object]] = None
        self._user_contradicted: bool = False
        self._resume_step_index: int = 0

        # Memory input injection
        self.input_injector: Optional[InputInjector] = None

    def _wire_memory(self) -> None:
        """Hook every memory-backed subsystem onto self.d2r. Run at start-up
        when the game is already in a game, or later by ensure_memory()."""
        from .memory.d2r_targets import D2RTargets
        if not any(isinstance(p, D2RTargets)
                   for p in self.targeting.providers):
            self.targeting.providers.append(D2RTargets(self.cfg, self.d2r))
            self.targeting.providers.sort(key=lambda p: -p.trust)
        self.survival.telemetry = self.telemetry_reader
        from .memory.d2r_targets import seek_point
        reader = self.d2r
        self.input.can_teleport = lambda: reader.has_skill("teleport")
        self.combat.skill_known = reader.has_skill

        vitals = getattr(self, "vitals", None)

        def _mana_now():
            v = vitals.fresh(150.0) if vitals is not None else None
            if v is not None:
                return v.mana
            p = reader.player()
            return p.stats.get(8) if p else None
        self.combat.mana_now = _mana_now

        def _player_stats():
            p = reader.player()
            return dict(p.stats) if p else None
        self.progression.mem_stats = _player_stats

        def _hard_points():
            """{skill id: hard points} of the class's own skills."""
            info = reader.skill_info()
            p = reader.player()
            if info is None or p is None:
                return None
            return {int(x["id"]): int(x.get("hard", 0) or 0) for x in info
                    if int(x.get("cls", 255)) == p.cls
                    and int(x.get("hard", 0) or 0) > 0}
        self.progression.mem_hard = _hard_points
        self.progression.on_bonus_skill = self._bonus_skill
        self.progression.spend_guard = self._spend_guard
        self.runner.seek_target = lambda: seek_point(self.cfg, reader)
        try:
            from .memory.d2r_nav import MemNavigator
            self.mem_nav = MemNavigator(self.cfg, reader, self.input,
                                        interrupted=self._should_stop)
            self.runner.mem_nav = self.mem_nav
            # learning step 1: per-area ledger and real kills from memory
            ledger = getattr(self, "ledger", None)
            if ledger is not None:
                self.mem_nav.on_area_change = ledger.enter
            self.combat.kill_counter = self._dead_count
            # who to shoot first, line of sight, repositioning
            from .memory.d2r_tactics import Tactics
            from .memory.d2r_targets import D2RTargets as _D2T
            _prov = next((p for p in self.targeting.providers
                          if isinstance(p, _D2T)), None)
            _nav = self.mem_nav

            def _tactics_move(goal):
                res = _nav.move_toward((float(goal[0]), float(goal[1])),
                                       why="tactics")
                if not getattr(res, "moved", False):
                    # why a reposition failed: already there, blocked, ...
                    logger.info("TACTICS: move to %.0f,%.0f: %s (%s)",
                                goal[0], goal[1],
                                getattr(res, "status", "blocked"),
                                getattr(res, "detail", ""))
                return bool(getattr(res, "moved", False))
            self.combat.tactics = Tactics(
                reader, maps=_nav.maps, move=_tactics_move,
                addresses=(lambda: _prov.addr_of) if _prov else None)

            # quest bosses (the Countess): done when she is dead, not when
            # every room has been walked
            from .memory.d2r_bosses import BossWatch
            self.boss_watch = BossWatch(reader, self.combat.tactics.flags)
            self.runner.boss_check = self._boss_check
            self.runner.on_gate_stall = self._gate_stall_pause
            # scripted quests (bot/quests.py): The Search for Cain
            self.runner.quest_hook = self._quest_step
            self.runner.quest_near = self._quest_near

            def _player_world():
                p = reader.player()
                return (p.x, p.y) if p else None
            self.combat.player_world = _player_world
            self.combat.is_clear_ground = self.mem_nav.is_visited_world
            # survival thread: its own map reader (no shared nav state)
            from .memory.d2r_map import MapReader
            _town_map = MapReader(reader)
            self.survival.in_town = lambda: bool(_town_map.in_town())
            self.combat.in_town = self.survival._safe_in_town
            # leaving the game removes the player unit: that, not dark
            # orbs (a loading screen has those too), confirms a chicken
            self.survival.mem_in_game = lambda: reader.player() is not None
            from .memory.d2r import LIFE as _LIFE
            def _is_player_dead():
                p = reader.player()
                if p is None:
                    return False
                return bool(p.dead and p.stats.get(_LIFE, 0) <= 0)
            self.survival.is_player_dead = _is_player_dead
            self.survival.threats_near = \
                lambda: bool(reader.hostiles(max_dist=30.0))
            self.survival.tp_escape = self._tp_escape
            # belt from memory: the survival thread drinks the right
            # column (strays first) and knows when a kind is really out
            from .belt_plan import BeltLayout, CachedBelt
            from .memory.d2r_items import Inventory
            self.belt_layout = BeltLayout.from_config(self.cfg)
            self.mem_belt = CachedBelt(lambda: Inventory.read(reader))
            self.survival.mem_belt = self.mem_belt
            self.survival.belt_layout = self.belt_layout
            from .memory.d2r_loot import MemLoot
            self.mem_loot = MemLoot(
                reader, self.input, nav=self.mem_nav,
                threats=self.combat.scan_threats,
                interrupted=self._should_stop,
                belt_layout=self.belt_layout)
            self.runner.mem_loot = self.mem_loot
            self.mem_loot.on_picked = self._loot_found
            # field left-clicks (walking, melee) are nudged off unwanted
            # ground items, so trash is not picked up by accident (2026-12-20)
            nudge = self.mem_loot.nudge_click
            self.mem_nav.item_click_nudge = nudge
            self.combat.item_click_nudge = nudge
            logger.info("Loot from memory ON (labels not needed)")
            from .memory.d2r_objects import MemObjects, Situation
            from .config import ROI as _ROI0

            def _situation():
                st = self.state_data
                keys = 0
                try:
                    inv = Inventory.read(reader)
                    keys = sum(int(getattr(i, "quantity", 0) or 1)
                               for i in (inv.bag() if inv else [])
                               if i.info.code == "key")
                except Exception:
                    pass
                stamina = 100.0
                try:
                    ps = reader.player()
                    cur, mx = ps.stats.get(10), ps.stats.get(11)
                    if cur is not None and mx:
                        stamina = 100.0 * cur / mx
                except Exception:
                    pass
                return Situation(hp_pct=st.hp_pct or 100.0,
                                 mana_pct=st.mana_pct or 100.0,
                                 stamina_pct=stamina, keys=keys)
            self.mem_objects = MemObjects(
                reader, self.input, nav=self.mem_nav,
                threats=self.combat.scan_threats,
                interrupted=self._should_stop, situation=_situation,
                in_town=self.survival._safe_in_town,
                grab=lambda: self.capture.grab(
                    _ROI0(0, 0, self.cfg.screen_width,
                          self.cfg.screen_height)))
            self.runner.mem_objects = self.mem_objects
            # entrances that are objects (Duriel's Lair, d2r_nav)
            self.mem_nav.objects = self.mem_objects
            self.mem_nav.wp_known = self._wp_known
            self.mem_nav.on_waypoint_active = self._wp_add
            self.mem_objects.on_waypoint_activated = self._wp_add
            logger.info("Chests, racks, rocks and shrines from memory ON")
            from .skill_keys import SkillBinder
            from .config import ROI as _ROI
            _w, _h = self.cfg.screen_width, self.cfg.screen_height
            self.skill_binder = SkillBinder(
                reader, self.input,
                grab=lambda: self.capture.grab(_ROI(0, 0, _w, _h)),
                keys=self.cfg.keys, interrupted=self._should_stop,
                k=_w / 1920.0)
            if getattr(self.cfg, "memory_town", True):
                from .memory.d2r_town import MemTown
                from .gear import BuildProfile, KeepRules
                rules = KeepRules.load("keep_rules.json")
                self.mem_town = MemTown(
                    self.cfg, reader, self.input, self.capture,
                    templates=self.templates, nav=self.mem_nav,
                    profile=BuildProfile(keep=rules),
                    interrupted=self._should_stop)
                self.mem_town.learner = getattr(self, "learner", None)
                from .memory.d2r_cube import MemCube
                self.mem_cube = MemCube(self.mem_town, self.cfg)
                logger.info("Keep rules: classes you play %s (edit "
                            "keep_rules.json)", rules.my_classes)
                self.runner.mem_town = self.mem_town
                self.runner.hp_pct_now = lambda: self.state_data.hp_pct
                self.runner.mana_pct_now = lambda: self.state_data.mana_pct
                self.runner.on_stranded = (
                    lambda reason: self.survival.trigger_chicken(reason)
                    if getattr(self, "survival", None) is not None else None)
                # mercenary: resurrect when dead, gear it from the bag
                self.mem_town.merc_needed = self._merc_needed
                self.runner.merc_dead = self._merc_dead
                # pick up what the merc could wear (a bow for the Rogue)
                from .merc import ground_view
                _town = self.mem_town

                def _for_merc(ground_item):
                    up = _town.merc_upgrade_for(ground_view(ground_item))
                    return (f"for the mercenary ({up.slot})"
                            if up is not None else None)
                self.mem_loot.extra_rule = _for_merc
                # never pick up again what a town/field trip dropped
                self.mem_loot.never_ids = self.mem_town.dropped_ids
                self.mem_loot.shot = self.mem_town._save_shot
                self.mem_loot.profile_fn = (
                    lambda: self.mem_town.prof
                    if getattr(self, "mem_town", None) else None)
                # hands off (level 60+): the pickit then leaves unid
                # jewellery on the ground -- it may not identify it
                self.mem_loot.hands_off_fn = (
                    lambda: bool(getattr(getattr(self, "mem_town", None),
                                         "hands_off", None)))
                self.mem_loot.mode_fn = self._pickit_mode
                self.mem_loot.external_fn = self._d2agent_pickit
                try:
                    from .diagnostics import app_dir
                    from .pickit_rules import ensure_pickit_files
                    ensure_pickit_files(app_dir())
                except Exception as exc:
                    logger.debug("pickit file setup skipped: %s", exc)
                # an open portal is taken only when it is the quick way
                self.runner.wp_known = self._wp_known
                # waypoint travel from town (d2r_waypoints.py)
                from .memory.d2r_waypoints import WaypointTravel
                self.waypoints = WaypointTravel(
                    reader, self.mem_nav, self.mem_town,
                    known=self._wp_known, remember=self._wp_remember,
                    template=getattr(self.templates, "_cache", {}).get(
                        "ui/waypoint_title"),
                    interrupted=self._should_stop)
                self.mem_nav.waypoint_hook = self.waypoints.step
                self.mem_objects.on_waypoint_menu = self.waypoints.seen_menu
                # first trip into a new act (d2r_acts.py)
                from .memory.d2r_acts import ActTravel
                self.mem_nav.act_travel = ActTravel(
                    self.mem_nav, self.mem_town, objects=self.mem_objects,
                    wp_known=self._wp_known,
                    on_waypoint_active=self._wp_add)
                if self.waypoints.template is None:
                    logger.warning("templates/ui/waypoint_title.png is "
                                   "missing -- waypoint travel is off")
                    self.mem_nav.waypoint_hook = None
                logger.info("Town trips from memory ON (sell, restock, "
                            "identify, equip, Repair All, stash)")
            logger.info("Memory navigation ON -- area: %s",
                        self.mem_nav.status().get("area_name"))
        except Exception as exc:
            self.mem_nav = None
            logger.warning("memory navigation unavailable: %s", exc)
        try:
            logger.info("Skills learned (from memory): %s; Teleport: %s",
                        sorted(reader.skills() or []),
                        reader.has_skill("teleport"))
        except Exception:
            pass

                        # Memory input injection: write keys/mouse into D2R's own memory so
        # the bot can act while the user keeps real mouse/keyboard control.
        self._wire_input_injector()

        self._char_check()           # class and build (logs/character.json)

    def _wire_input_injector(self) -> None:
        """Create and attach the InputInjector if not already done.

        Called from _wire_memory at startup and from ensure_memory on Start,
        so it retries if the game wasn't fully loaded the first time."""
        if getattr(self, "input_injector", None) is not None:
            return  # already attached
        if not getattr(self.cfg, "memory_input_inject", False):
            return
        # Disabled: InputController._use_memory_inject() is hard-wired off
        # because D2R does not poll these buffers, so an injector would never
        # be used -- but attaching one opened the game with PROCESS_VM_WRITE,
        # breaking the "memory access is read-only" promise in the README.
        # Remove this return only together with re-enabling that path.
        if not getattr(self, "_inject_disabled_logged", False):
            self._inject_disabled_logged = True
            logger.info("memory_input_inject is set but memory input "
                        "injection is disabled in this build; no write "
                        "handle is opened")
        return
        try:  # noqa: unreachable -- kept for when injection is revisited
            if self.game is None:
                logger.warning("Memory input injection enabled but no game "
                               "handle available (start the bot with D2R running)")
                return

            # Ensure write access on the handle
            try:
                self.game.open_write()
            except Exception:
                pass  # may already have it, or not be available

            # Try to load input offsets from profile, or discover on the fly.
            # Always discover fresh offsets because absolute heap addresses
            # change every game session.
            lay = None
            if self.offsets and self.offsets.input:
                lay = self.offsets.input
            # Clear stale absolute addresses from profile
            if lay and (lay.key_state_addr is not None or lay.mouse_x_addr is not None):
                # These are session-specific; force re-discovery
                lay = None

            if not (lay and lay.complete()):
                from .memory.input_inject import discover_input_offsets
                module = self.game.main_module
                result = discover_input_offsets(
                    self.game, module.base, min_key_score=0.7)
                key_cands = result.get("key_state", [])
                mouse_cands = result.get("mouse_xy", [])
                if key_cands and mouse_cands:
                    from .memory.offsets import InputLayout
                    lay = InputLayout()
                    lay.key_state_addr = key_cands[0]["addr"]
                    lay.mouse_x_addr = mouse_cands[0]["x_addr"]
                    lay.mouse_y_addr = mouse_cands[0]["y_addr"]
                    if self.offsets is None:
                        from .memory.offsets import OffsetProfile
                        self.offsets = OffsetProfile()
                    self.offsets.input = lay
                    logger.info("Input offsets discovered on the fly: "
                                "key=0x%X mouse=0x%X/0x%X",
                                lay.key_state_addr,
                                lay.mouse_x_addr,
                                lay.mouse_y_addr)
                else:
                    logger.warning("Input offset discovery found no valid buffers "
                                   "(key=%d, mouse=%d candidates)",
                                   len(key_cands), len(mouse_cands))

            lay = self.offsets.input if self.offsets else None
            if lay and lay.complete():
                self.input_injector = InputInjector(
                    self.offsets, self.game,
                    self.game.main_module.base)
                if self.input_injector.available():
                    self.input.set_injector(self.input_injector)
                    logger.info("Memory input injection ON -- bot writes "
                                "keys/mouse into D2R memory")
                else:
                    self.input_injector = None
                    logger.warning("Memory input injection enabled but "
                                   "injector not available")
            else:
                logger.warning("Memory input injection enabled but no "
                               "input offsets found (key/mouse addresses)")
        except Exception as exc:
            logger.warning("Memory input injection unavailable: %s", exc)
            self.input_injector = None

    def ensure_memory(self) -> bool:
        """Attach to the game's memory if that did not work at start-up.

        2026-11-15 14:48: the control panel was opened while D2R sat at the
        menu ("unit allocator has no block yet"), memory was never tried
        again, and the bot ran a whole session on the screen alone (level
        "1", 4-hop wander loops). Start now retries."""
        if self.d2r is not None:
            # Already attached at startup; retry the input injector in case
            # the game wasn't fully loaded when _wire_memory first ran.
            self._wire_input_injector()
            return True
        if not (self.cfg.memory_enabled and self.cfg.memory_offline_confirmed):
            return False
        if not self._try_attach_d2r():
            return False
        self._wire_memory()
        logger.info("Memory attached on Start -- everything runs from memory")
        return True

    def _try_attach_d2r(self) -> bool:
        """The verified D2R reader (bot/memory/d2r.py). No profile file."""
        self.d2r = None
        if not self.cfg.memory_enabled:
            logger.info("Memory reading switched off in the profile")
            return False
        if not self.cfg.memory_offline_confirmed:
            logger.info("Memory reading is available but NOT enabled: tick "
                        "'Offline character confirmed' in Setup (offline "
                        "single-player only).")
            return False
        try:
            from .memory.process import ProcessHandle, find_processes
            from .memory.d2r import D2RReader, D2RTelemetry, VERIFIED_BUILD
            procs = find_processes(("D2R.exe",))
            if not procs:
                logger.info("D2R.exe is not running; screen reading for now")
                return False
            handle = ProcessHandle(*procs[0])
            module = handle.main_module
            build = game_build_id(module.path, module.size)
            reader = D2RReader(handle, module.base, self.cfg.screen_width,
                               self.cfg.screen_height)
            if build != VERIFIED_BUILD:
                logger.warning("D2R build %s differs from the verified build "
                               "%s; trusting memory only if the layout "
                               "checks pass", build[:8], VERIFIED_BUILD[:8])
            if not reader.validate():
                logger.warning("Memory reader not usable: %s -- screen "
                               "reading for now", reader.last_error)
                handle.close()
                return False
        except Exception as exc:
            logger.warning("Memory reader failed to start: %s", exc)
            return False
        p = reader.player()
        self.game = handle
        self.d2r = reader
        from .memory.vitals import VitalsSampler
        self.vitals = VitalsSampler(reader,
                                    hz=getattr(self.cfg, "memory_sample_hz",
                                               100.0))
        self.vitals.start()
        # monsters, ground items and objects read in the background
        # (memory/world.py): decisions use the latest reading instead of
        # waiting for memory reads
        old_world = getattr(self, "world", None)
        if old_world is not None:
            try:
                old_world.stop()
            except Exception:
                pass
        self.world = None
        if getattr(self.cfg, "memory_world_process", False):
            # a second Python process reads them (memory/world_proc.py)
            try:
                from .memory.world_proc import WorldProcess
                self.world = WorldProcess(reader, handle.pid)
                self.world.start()
            except Exception as exc:
                logger.error("WORLD: the reader process could not start "
                             "(%s) -- the bot reads for itself", exc)
                self.world = None
        elif getattr(self.cfg, "memory_world_reader", False):
            from .memory.world import WorldReader
            self.world = WorldReader(reader)
            self.world.start()
        self.memory_telemetry = D2RTelemetry(reader, sampler=self.vitals)
        self.telemetry_reader = HybridTelemetry(self.vision_telemetry,
                                                self.memory_telemetry,
                                                disagreement_tolerance=20.0,
                                                memory_only=True)
        if p is not None:
            logger.info("MEMORY ONLINE: level %s, life %s/%s, mana %s/%s at "
                        "(%.0f,%.0f). Life, mana, level, points and monsters "
                        "now come from the game, not the screen.",
                        p.stats.get(12), p.stats.get(6), p.stats.get(7),
                        p.stats.get(8), p.stats.get(9), p.x, p.y)
        else:
            logger.info("MEMORY ONLINE (no character yet -- it is picked up "
                        "the moment a game starts)")
        return True

    def _try_attach_memory(self) -> bool:
        """Attach to D2R and load its offset profile, if both are available.

        Every failure here is non-fatal by design: the bot predates memory
        reading and still works without it.
        """
        if self._try_attach_d2r():
            return True
        path = os.path.join("profiles", "offsets.json")
        profile = OffsetProfile.load(path)
        if profile is None:
            logger.info("No offset profile at %s -- running on screen "
                        "reading. Run tools/find_offsets.py to create one.",
                        path)
            return False
        # Allow profiles with input offsets even without tier_a (for input injection)
        if not profile.tier_a_ready and not profile.input.complete():
            logger.warning("Offset profile is incomplete (%s) -- staying on "
                           "screen reading.", profile.status())
            return False
        try:
            from .memory.process import attach_to_game
            handle = attach_to_game(require_offline=False)
        except Exception as exc:
            logger.warning("Not attaching to the game: %s", exc)
            return False

        module = handle.main_module
        build = game_build_id(module.path, module.size)
        if profile.game_build and build != profile.game_build:
            logger.error("The game has been updated since these offsets were "
                         "found (build %s, profile %s). Refusing to use them "
                         "-- stale offsets read whatever now lives at that "
                         "address. Re-run tools/find_offsets.py.",
                         build[:8], profile.game_build[:8])
            handle.close()
            return False

        self.game = handle
        self.offsets = profile
        if profile.tier_a_ready:
            self.memory_telemetry = MemoryTelemetry(handle, profile, module.base)
            self.telemetry_reader = HybridTelemetry(self.vision_telemetry,
                                                    self.memory_telemetry,
                                                    memory_only=True)
            logger.info("Memory telemetry online (%s, build %s)",
                        profile.status(), build[:8])
        else:
            logger.info("Input offsets loaded (%s, build %s) -- memory reading "
                        "stays on screen, input injection available",
                        profile.status(), build[:8])
        return True

    def _build_struct_reader(self):
        """Tier B reader, when the offsets for it have been discovered."""
        if self.offsets is None or self.game is None:
            return None
        if not self.offsets.tier_b_ready:
            return None
        from .memory.structs import StructReader
        logger.info("Tier B offsets present: monsters will be read from the "
                    "unit list rather than detected from pixels")
        return StructReader(self.game, self.offsets)

    def targeting_status(self) -> str:
        return self.targeting.status()

    def memory_status(self) -> str:
        return self.telemetry_reader.status()

    def _fit_to_screen(self) -> None:
        """Resolve the HUD fractions against the real monitor size.

        Without this every coordinate is a guess tied to one resolution.
        Regions the user has picked by hand are left alone.
        """
        size = self.capture.monitor_size()
        if size is None:
            logger.warning("Could not read the monitor size; keeping the "
                           "configured %dx%d. If that is wrong, pick the "
                           "regions by hand in the Calibration tab.",
                           self.cfg.screen_width, self.cfg.screen_height)
            return
        width, height = size
        if (width, height) != (self.cfg.screen_width, self.cfg.screen_height):
            logger.info("Detected %dx%d (profile had %dx%d) -- rescaling HUD "
                        "regions", width, height, self.cfg.screen_width,
                        self.cfg.screen_height)
        self.cfg.apply_resolution(width, height)

    # ------------------------------------------------------------------
    # Public API for the GUI
    # ------------------------------------------------------------------

    @property
    def stats(self) -> RunStats:
        return self.runner.stats

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    @property
    def is_paused(self) -> bool:
        return self._pause_flag.is_set()

    def current_stage(self) -> Optional[CampaignStage]:
        if 0 <= self.stage_index < len(self.campaign):
            return self.campaign[self.stage_index]
        return None

    def set_stage(self, index: int) -> None:
        self.stage_index = max(0, min(len(self.campaign) - 1, index))
        self.farm_runs_done = 0
        logger.info("Stage set to %d: %s", self.stage_index,
                    self.campaign[self.stage_index].label)

    def _stage_missing_templates(self, stage: Optional[CampaignStage] = None
                                 ) -> List[str]:
        stage = stage or self.current_stage()
        if stage is None:
            return []
        route = (FARM_LOOPS.get(stage.farm_loop)
                 if stage.farm_loop else stage.route)
        if route is None:
            return []
        req = set()
        for step in route.steps:
            if step.optional:
                continue
            if step.template:
                req.add(step.template)
            for d in step.dialogue:
                req.add(d)
        return self.templates.missing(sorted(req))

    def _ensure_runnable_stage(self) -> None:
        if self.stage_index == 0:
            return
        if getattr(self, "mem_nav", None) is not None:
            logger.info("Memory navigation is active -- running Stage 0 (%s) "
                        "so routes do not depend on screen templates.",
                        self.campaign[0].label)
            self.set_stage(0)
            return
        missing = self._stage_missing_templates()
        if missing:
            stage = self.current_stage()
            logger.warning("Stage '%s' is missing %d required template(s) "
                           "(%s). Switching to Stage 0 (grind where you "
                           "stand), which needs none.",
                           stage.label if stage else self.stage_index,
                           len(missing), ", ".join(missing[:3]))
            self.set_stage(0)

    def set_dry_run(self, enabled: bool) -> None:
        self.cfg.dry_run = enabled
        self.input.dry_run = enabled
        logger.warning("DRY-RUN %s -- input will %s be sent",
                       "ENABLED" if enabled else "DISABLED",
                       "NOT" if enabled else "now")

    def save_profile(self) -> None:
        self.cfg.save(self.profile_path)
        self.progression.ui.save(self.ui_path)
        logger.info("Profile saved to %s", self.profile_path)

    def calibrate_globes(self) -> Dict[str, int]:
        hp, mana = self.telemetry_reader.measure_full_globes()
        self.cfg.hp_globe_full_pixels = hp
        self.cfg.mana_globe_full_pixels = mana
        logger.info("Globe calibration: hp=%d px, mana=%d px "
                    "(capture this at FULL health and mana)", hp, mana)
        # Save immediately. Calibration that only lives in memory until
        # someone remembers to press Save is calibration that gets lost --
        # and then the chicken threshold silently means nothing again.
        try:
            self.save_profile()
            logger.info("Calibration saved to %s", self.profile_path)
        except Exception as exc:
            logger.error("Could not save the calibration: %s", exc)
        return {"hp": hp, "mana": mana}

    def autodiagnose(self, reason: str) -> Optional[str]:
        """Write a diagnostic snapshot without being asked.

        The point of the diagnostic bundle was to stop the user relaying
        symptoms by hand. Requiring them to run a separate command first
        defeated that: the moment something goes wrong is exactly the moment
        nobody thinks to run a tool. So the bot writes it itself, to a fixed
        path, whenever its state changes in a way worth looking at.
        """
        now = time.time()
        if now - self._last_autodiag < 20.0 and reason != "chicken":
            return None
        self._last_autodiag = now
        try:
            from .diagnostics import write_bundle
            path = write_bundle(self, reason)
            logger.info("Diagnostics written: %s", path)
            return path
        except Exception as exc:
            logger.error("Could not write diagnostics: %s", exc)
            return None

    def preflight(self) -> List[str]:
        """Check the things that silently break a run before it starts.

        Each of these was an actual failure mode observed on a live session,
        not a hypothetical: an automap that is toggled off gives the
        pathfinder no input at all, and an uncalibrated orb makes the chicken
        threshold mean something other than what the number says.
        """
        problems: List[str] = []
        try:
            from .config import duplicate_skill_keys
            unused = (() if self.cfg.combat.use_cta
                      else ("battle_orders", "battle_command"))
            for clash in duplicate_skill_keys(self.cfg.keys, ignore=unused):
                problems.append(f"KEY CLASH: {clash} -- one of them will "
                                f"cast the wrong thing. Change it on the "
                                f"Setup tab.")
        except Exception:
            pass
        logger.info("Telemetry source: %s", self.memory_status())
        logger.info("Targeting: %s", self.targeting.status())
        logger.info("Detection quality: %s", self.combat.detection_quality())
        mem_mode = (getattr(self, "d2r", None) is not None
                    or getattr(self.cfg, "memory_enabled", True))
        if not mem_mode:
            if self.targeting.confidence_floor < 0.5:
                problems.append(
                    "WEAK ENEMY DETECTION: running on colour clustering, which "
                    "fires on blood, fire and torches and cannot tell an NPC "
                    "from a monster. Attach game memory (run as "
                    "administrator) for exact targets.")

            # 1. Automap. Navigation has no fallback if this is off.
            try:
                import numpy as np
                grid, _ = self.nav.read_grid()
                wall_fraction = float(np.count_nonzero(grid)) / max(1, grid.size)
                if wall_fraction < 0.005:
                    problems.append(
                        "AUTOMAP LOOKS OFF: almost no wall cells found. Press Tab "
                        "in game to turn the overlay on -- the pathfinder has no "
                        "other input.")
                elif wall_fraction > 0.45:
                    problems.append(
                        f"AUTOMAP WALLS LOOK WRONG: {wall_fraction:.0%} of the "
                        "grid reads as wall, which would box the bot in. Narrow "
                        "nav.hsv_automap_wall -- torchlight and fire sit in the "
                        "same hue range as the map lines.")
                else:
                    logger.info("Automap: %.1f%% of grid cells are walls",
                                100 * wall_fraction)
            except Exception as exc:
                problems.append(f"Could not build the walkability grid: {exc}")

            # 2. Globe calibration.
            if self.cfg.hp_globe_full_pixels == 0:
                problems.append(
                    "GLOBES NOT CALIBRATED: stand at full life and mana and press "
                    "'Calibrate full globes', or the chicken fires at the wrong "
                    "point.")

            # 3. Mercenary.
            if self.state_data.merc_hp_pct <= 0.5:
                problems.append(
                    "NO MERCENARY DETECTED: the merc life bar reads 0%. Either no "
                    "merc is hired, or the merc_hp region needs picking. Merc "
                    "feeding stays inactive either way.")
        elif getattr(self, "d2r", None) is None:
            problems.append(
                "MEMORY READER NOT ATTACHED YET: make sure D2R.exe is running "
                "offline with an in-game character loaded.")

        # 4. Templates.
        missing = self.missing_templates()
        # memory navigation needs none (the routes it runs walk the game's
        # own map); the warning was noise on every start and pause
        if missing and getattr(self, "mem_nav", None) is None:
            total = len(missing) + len(self.templates.names())
            problems.append(
                f"{len(missing)}/{total} templates not captured. EVERY quest "
                f"and farm route navigates by template, so they will all die "
                f"on their first navigation step. Until you capture some, "
                f"use the 'Grind where you stand' stage -- it needs none.")

        # 5. Belt -- read it, do not assume it. Memory first: the screen
        # read said "BELT HAS NO HEALING POTIONS" at 19:49 with a full belt
        # (the control panel was over the game window).
        mem_belt = None
        if getattr(self, "d2r", None) is not None:
            try:
                from .memory.d2r_items import Inventory
                inv = Inventory.read(self.d2r)
                mem_belt = inv.potions("belt") if inv is not None else None
            except Exception:
                mem_belt = None
        if mem_belt is not None:
            logger.info("Belt (memory): %d healing, %d mana, %d rejuv",
                        mem_belt["hp"], mem_belt["mp"], mem_belt["rv"])
            if mem_belt["hp"] + mem_belt["rv"] == 0:
                problems.append("BELT HAS NO HEALING POTIONS: the bot will "
                                "chicken on the first real hit.")
        else:
            self._preflight_screen_belt(problems)

        if problems:
            logger.warning("Preflight found %d issue(s):", len(problems))
            for i, p in enumerate(problems, 1):
                logger.warning("  %d. %s", i, p)
        else:
            logger.info("Preflight clean.")
        return problems

    def _preflight_screen_belt(self, problems: List[str]) -> None:
        try:
            belt = self.belt.read(force=True)
            if belt.confident:
                logger.info("Belt: %s", belt.summary())
                from .belt import HEALING
                if belt.count(HEALING) == 0:
                    problems.append(
                        "BELT HAS NO HEALING POTIONS: the bot will chicken "
                        "on the first real hit.")
            else:
                problems.append("Could not read the belt; check the belt "
                                "region in the Calibration tab.")
        except Exception as exc:
            problems.append(f"Belt read failed: {exc}")

    def missing_templates(self) -> List[str]:
        from .routes import required_templates
        return self.templates.missing(required_templates())

    def read_character_level(self) -> Optional[int]:
        """Level from memory when attached; else the character screen."""
        if self.d2r is not None:
            p = self.d2r.player()
            value = p.stats.get(12) if p else None
            if value and 1 <= value <= 99:
                if value != self.cfg.character_level:
                    gained = value - self.cfg.character_level
                    if gained > 0:
                        self.session.levels_gained += gained
                    logger.info("Character level (memory): %d (was %d)",
                                value, self.cfg.character_level)
                    self.cfg.character_level = value
                return value
        self.input.press_key(self.cfg.keys.character_screen)
        time.sleep(0.4)
        try:
            img = self.capture.grab(self.cfg.char_level_roi)
            value = self.templates.read_digits(img)
        except Exception as exc:
            logger.error("level read failed: %s", exc)
            value = None
        finally:
            self.input.press_key(self.cfg.keys.character_screen)
            time.sleep(0.2)
        if value and 1 <= value <= 99:
            if value != self.cfg.character_level:
                gained = value - self.cfg.character_level
                if gained > 0:
                    self.session.levels_gained += gained
                logger.info("Character level: %d (was %d)", value,
                            self.cfg.character_level)
                self.cfg.character_level = value
            return value
        logger.info("Could not read level from screen; using the configured "
                    "value (%d). Capture digits/0..9.png to enable this.",
                    self.cfg.character_level)
        return None

    # ------------------------------------------------------------------
    # Hotkeys
    # ------------------------------------------------------------------

    def start_user_watch(self) -> bool:
        """Log the user's own clicks and keys in D2R (bot/user_watch.py),
        and start the human trials recorder (bot/trials.py: the user's and
        the bot's visits, measured the same way from the game)."""
        ok = True
        if getattr(self, "user_watch", None) is None:
            try:
                from .user_watch import UserWatch
                self.user_watch = UserWatch(self)
                ok = self.user_watch.start()
            except Exception as exc:
                logger.warning("User-action log not started: %s", exc)
                self.user_watch = None
                ok = False
        self.start_trials()
        self.start_pickup_watch()
        return ok

    def start_trials(self) -> bool:
        """Start the human trials recorder (bot/trials.py)."""
        if getattr(self, "_trials", None) is not None:
            return True
        try:
            from .trials import TrialRecorder
            self._trials = TrialRecorder(self)
            self._trials.start()
            return True
        except Exception as exc:
            logger.warning("Trial recorder not started: %s", exc)
            self._trials = None
            return False

    def start_remote(self) -> bool:
        """Start the remote troubleshooting channel (see remote.py)."""
        if getattr(self, "remote", None) is not None:
            return True
        if not self.cfg.remote_channel:
            logger.info("Remote troubleshooting channel is switched off")
            return False
        try:
            from .diagnostics import app_dir
            from .remote import RemoteChannel
            self.remote = RemoteChannel(self, os.path.join(app_dir(),
                                                           "remote"))
            self.remote.start()
            return True
        except Exception as exc:
            logger.error("Remote channel failed to start: %s", exc)
            self.remote = None
            return False

    def bind_hotkeys(self) -> bool:
        if self._hotkeys_bound or not _HAS_KEYBOARD:
            if not _HAS_KEYBOARD:
                logger.warning("the `keyboard` package is unavailable; global "
                               "hotkeys are disabled (use the GUI buttons)")
            return False
        k = self.cfg.keys
        try:
            from .config import fix_control_keys
            moved = (getattr(self.cfg, "control_key_changes", [])
                     + fix_control_keys(k))
            if moved:
                logger.warning("Bot keys moved off keys the game uses "
                               "(F9-F12 drive the automap): %s",
                               "; ".join(moved))
        except Exception:
            pass
        try:
            kb.add_hotkey(k.probe, self.probe_cursor)
            kb.add_hotkey(k.pause, self.toggle_pause)
            kb.add_hotkey(k.kill, self.kill)
            kb.add_hotkey(k.kill_alt, self.kill)
        except Exception as exc:
            logger.error("hotkey registration failed (%s). On Windows this "
                         "usually means the app is not running as "
                         "Administrator.", exc)
            return False
        self._hotkeys_bound = True
        logger.info("Hotkeys: [%s] probe  [%s] start/pause  [%s or %s] kill",
                    k.probe.upper(), k.pause.upper(),
                    k.kill.upper(), k.kill_alt.upper())
        return True

    # ------------------------------------------------------------------
    # In-game calibration (INSERT corners)
    # ------------------------------------------------------------------

    def arm_corner_capture(self, name: str, kind: str = "roi") -> str:
        """kind: 'roi' (set a region), 'template' (save templates/<name>.png)
        or 'preview' (one INSERT = show what the stored region sees right now)."""
        from .calibrate_flow import HINTS
        self.corner_job = {"name": name, "kind": kind, "points": []}
        hint = HINTS.get(name, "")
        if kind == "preview":
            msg = (f"PREVIEW {name}: switch to D2R and press INSERT. "
                   f"{hint}").strip()
        else:
            what = "template" if kind == "template" else "region"
            msg = (f"PICK {what} '{name}': switch to D2R. {hint} Hover the "
                   f"TOP-LEFT corner and press INSERT, then the BOTTOM-RIGHT "
                   f"corner and press INSERT.").replace("  ", " ")
        logger.info(msg)
        return msg

    def cancel_corner_capture(self) -> None:
        if self.corner_job:
            logger.info("Calibration pick cancelled")
        self.corner_job = None

    def _corner_point(self, job: Dict[str, object]) -> Dict[str, object]:
        from .calibrate_flow import (calibration_dir, render_preview,
                                     roi_from_corners)
        from .config import ROI
        from .diagnostics import app_dir
        x, y = _cursor_position()
        name = str(job["name"])
        kind = str(job["kind"])
        points: List = job["points"]          # type: ignore[assignment]
        out_dir = calibration_dir(app_dir())

        if kind != "preview":
            points.append((x, y))
            if len(points) == 1:
                logger.info("Corner 1 for '%s' at (%d,%d). Now hover the "
                            "OPPOSITE corner and press INSERT.", name, x, y)
                return {"x": x, "y": y, "pending": True}

        screen = self.capture.grab(ROI(0, 0, self.cfg.screen_width,
                                       self.cfg.screen_height))
        if kind == "preview":
            roi = getattr(self.cfg, name)
        else:
            roi = roi_from_corners(points[0], points[1],
                                   self.cfg.screen_width,
                                   self.cfg.screen_height)
            if roi is None:
                logger.error("Corners (%d,%d) and (%d,%d) make a box too small "
                             "to use. Start again: TOP-LEFT corner + INSERT.",
                             points[0][0], points[0][1], x, y)
                job["points"] = []
                return {"error": "too small"}

        title = name
        if kind == "roi":
            setattr(self.cfg, name, roi)
            self.cfg.mark_calibrated(name)
            try:
                self.save_profile()
            except Exception as exc:
                logger.error("Could not save the profile: %s", exc)
            title = f"{name} SET"
        elif kind == "template":
            crop = screen[roi.top:roi.top + roi.height,
                          roi.left:roi.left + roi.width]
            path = os.path.join(self.cfg.template_dir, f"{name}.png")
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
            import cv2
            cv2.imwrite(path, crop)
            self.templates.reload()
            logger.info("Saved template %s (%dx%d)", path, roi.width,
                        roi.height)
            title = f"template {name}"

        safe = name.replace("/", "_").replace("\\", "_")
        info = render_preview(screen, self.cfg, name, roi,
                              os.path.join(out_dir, f"{kind}_{safe}.png"),
                              title=title)
        info["kind"] = kind
        logger.info("%s: top=%d left=%d %dx%d%s  -> %s", title, roi.top,
                    roi.left, roi.width, roi.height,
                    (f"  mask lit {info['lit_pct']}%"
                     if "lit_pct" in info else ""), info["path"])
        self.corner_job = None
        self.calibration_results.put(info)
        return info

    def probe_cursor(self) -> Dict[str, object]:
        """INSERT: dump cursor position, colour, telemetry and minimap cell.

        While a calibration pick is armed, INSERT records a corner instead."""
        job = self.corner_job
        if job is not None:
            try:
                return self._corner_point(job)
            except Exception as exc:
                logger.error("Calibration pick failed: %s", exc)
                self.corner_job = None
                return {"error": str(exc)}
        x, y = _cursor_position()
        info: Dict[str, object] = {"x": x, "y": y}
        try:
            info.update(self.telemetry_reader.probe_pixel(x, y))
        except Exception as exc:
            info["error"] = str(exc)
        gx, gy = self.nav.screen_to_grid(x, y)
        info["grid"] = (gx, gy)
        info["hp"] = self.state_data.hp_pct
        info["mana"] = self.state_data.mana_pct
        info["merc"] = self.state_data.merc_hp_pct
        logger.info("[PROBE] (%d,%d) rgb=%s hsv=%s grid=(%d,%d) "
                    "hp=%.1f%% mana=%.1f%% merc=%.1f%%",
                    x, y, info.get("rgb"), info.get("hsv"), gx, gy,
                    self.state_data.hp_pct, self.state_data.mana_pct,
                    self.state_data.merc_hp_pct)
        return info

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def _memory_ready(self) -> bool:
        """Memory on in the profile but not attached: try now; if the game
        still cannot be read, do not start on the screen alone."""
        if self.ensure_memory():
            return True
        if not (self.cfg.memory_enabled and self.cfg.memory_offline_confirmed):
            return True                    # screen-only by the user's choice
        logger.warning("NOT STARTING: memory reading is on but the game "
                       "cannot be read yet (menu or loading screen?). Enter "
                       "a game, then press Start again.")
        return False

    # 2026-11-23 14:36: two Starts landed inside the ~2 s preflight before
    # the loop thread existed (HOME hotkey + Start button), so two loops
    # drove one character and it ran back and forth at an intersection.
    _START_LOCK = threading.Lock()

    def start(self) -> None:
        if not self._START_LOCK.acquire(blocking=False):
            logger.info("Start ignored: the bot is already starting")
            return
        try:
            self._start()
        finally:
            self._START_LOCK.release()

    def _start(self) -> None:
        if not self._memory_ready():
            return
        if self.is_running:
            if self.is_paused:
                self.resume()
            return
        self._stop_flag.clear()
        self._pause_flag.clear()
        if not self.survival.is_alive():
            self.survival.start()
        self.survival.paused.clear()
        self.preflight()
        self.autodiagnose("start")
        self._ensure_runnable_stage()
        self._transition(State.TOWN_PREP)
        self._thread = threading.Thread(target=self._loop, name="FSMThread",
                                        daemon=True)
        self._thread.start()
        self._start_profiler()
        self._start_hang_watch()
        self._start_watchdog()
        logger.info("Bot started (dry_run=%s)", self.cfg.dry_run)

    def _start_profiler(self) -> None:
        """PROFILE lines (bot/profiler.py): where the bot thread's time goes,
        every minute it runs. tuning "profile.enabled" false turns it off."""
        from . import tuning
        if not tuning.get("profile.enabled", True):
            return
        old = getattr(self, "_profiler", None)
        if old is not None:
            old.stop_flag.set()
        from .profiler import Sampler
        self._profiler = Sampler(
            self._thread.ident,
            active=lambda: not self._pause_flag.is_set())
        self._profiler.start()

    def _sync_cast_timing(self) -> None:
        """Waits after a cast from the gear's FCR, read from memory, and the
        Sorceress table. The config's own table matched no Sorceress table
        (19 frames at 0%), and its FCR is whatever the user typed (105 by
        default). Other classes keep the config's timing."""
        prof = getattr(self, "character", None)
        reader = getattr(self, "d2r", None)
        if prof is None or getattr(prof, "class_id", None) != 1 \
                or reader is None:
            return
        try:
            sheet = reader.character_stats_sheet()
        except Exception as exc:
            logger.debug("FCR read failed: %s", exc)
            return
        if not sheet.get("available"):
            return
        fcr = int((sheet.get("hidden") or {}).get("fcr", 0) or 0)
        t = self.cfg.timing
        if getattr(t, "_live_fcr", None) == fcr:
            return
        from .config import SORC_FCR_FRAMES, frames_for_fcr
        before = t.spell_sec()
        frames = frames_for_fcr(SORC_FCR_FRAMES, fcr)
        t._live_fcr = fcr
        t._live_spell_frames = frames
        t._live_tele_frames = frames
        logger.info("CAST TIMING: Sorceress with %d%% faster cast rate (read "
                    "from memory) -- %d frames, %.2f s per cast and teleport "
                    "(was %.2f s from the config's %d%% and its table)",
                    fcr, frames, t.spell_sec(), before, t.faster_cast_rate)

    def _start_hang_watch(self) -> None:
        """Stop the bot when D2R stops responding (bot/hang_watch.py)."""
        from .hang_watch import HangWatch
        thread = self._thread

        def running() -> bool:
            return (not self._stop_flag.is_set() and thread is not None
                    and thread.is_alive())

        def on_hang(secs: float) -> None:
            logger.error("HANG: D2R has not responded for %.0fs -- stopping "
                         "the bot (the game needs restarting)", secs)
            self.stop()

        HangWatch(running, on_hang).start()

    # ---- progress watchdog (bot/watchdog.py) ----------------------------

    def _start_watchdog(self) -> None:
        """WATCHDOG lines, a screenshot, then a new game when the bot has
        stopped getting anywhere (bot/watchdog.py). tuning
        "watchdog.enabled" false turns it off."""
        from . import tuning
        if not tuning.get("watchdog.enabled", True):
            return
        from .watchdog import ProgressWatch, WatchdogThread
        old = getattr(self, "_watchdog", None)
        if old is not None:
            old.stop_flag.set()
        thread = self._thread

        def running() -> bool:
            return (not self._stop_flag.is_set() and thread is not None
                    and thread.is_alive())

        self._watchdog = WatchdogThread(
            self._watch_snap, self._watch_diagnose, self._watch_restart,
            running, ProgressWatch(tuning.get))
        self._watchdog.start()

    def _watch_snap(self):
        """What the watchdog sees now (read-only; runs on its thread)."""
        from .watchdog import Snap
        from .memory.d2r import EXPERIENCE, GOLD, GOLDBANK, LIFE
        now = time.monotonic()
        state = getattr(self, "state", None)
        if (self._stop_flag.is_set() or self._pause_flag.is_set()
                or state not in (State.TOWN_PREP, State.RUN_ROUTE,
                                 State.BETWEEN_RUNS)
                or self.is_user_control):
            return Snap(now, False)
        try:
            if self.survival.out_of_game():
                return Snap(now, False)
        except Exception:
            pass
        d2r = getattr(self, "d2r", None)
        p = d2r.player() if d2r is not None else None
        if p is None:
            return Snap(now, False)
        st = p.stats or {}
        xp = st.get(EXPERIENCE)
        gold = (None if GOLD not in st and GOLDBANK not in st
                else int(st.get(GOLD, 0) or 0) + int(st.get(GOLDBANK, 0) or 0))
        nav = getattr(self, "mem_nav", None)
        area = getattr(nav, "_area", None)
        try:
            rooms = sum(len(v) for v in list(
                (getattr(nav, "visited", None) or {}).values()))
        except Exception:                    # changed while counting
            rooms = None
        try:
            items = getattr(self.stats, "items_picked", None)
        except Exception:                    # no runner yet
            items = None
        try:
            foe_life = sum(int((u.stats or {}).get(LIFE, 0) or 0)
                           for u in d2r.hostiles(max_dist=40.0))
        except Exception:
            foe_life = None
        try:
            obj = getattr(self, "objective", None)
            goal = obj.describe() if obj is not None else None
        except Exception:
            goal = None
        return Snap(now, True, area, p.x, p.y, xp, gold, items, rooms,
                    foe_life, goal)

    def _watch_facts(self, w) -> str:
        from .memory.d2r_map import level_name
        nav = getattr(self, "mem_nav", None)
        s = w.prev
        where = (f"{level_name(s.area)} at {s.x:.0f},{s.y:.0f}"
                 if s is not None and s.x is not None else "?")
        moved = w.moved_within()
        obj = getattr(self, "objective", None)
        try:
            obj_text = obj.describe() if obj is not None else "none"
        except Exception:
            obj_text = str(obj)
        panels = "?"
        try:
            from .memory import d2r_ui
            ui = d2r_ui.UIState(self.d2r.src, self.d2r.module_base)
            raw = ui.flags()
            if d2r_ui.UIState._sane(raw):
                names = [d2r_ui.NAMES[i] for i in d2r_ui.BLOCKING if raw[i]]
                side = ui.side() or 0
                if not names and side:
                    names = ["a side panel"]
                panels = ", ".join(names) or "none"
        except Exception:
            pass
        try:
            foes = len(self.d2r.hostiles(max_dist=40.0))
        except Exception:
            foes = "?"
        step = getattr(getattr(self, "runner", None), "current_step_index",
                       None)
        rep = w.repeated_objective() if hasattr(w, "repeated_objective") \
            else None
        if rep is None:
            rep_txt = ""
        elif rep[0] == obj_text:
            rep_txt = f" (the same objective on {rep[1]} checks)"
        else:
            rep_txt = (f" (repeated objective on {rep[1]} checks: "
                       f"{rep[0]})")
        return (f"{where}; stayed within {moved:.0f} units" if moved
                is not None else f"{where}") + (
            f"; last progress: {w.last_kind}; state "
            f"{getattr(getattr(self, 'state', None), 'name', '?')}"
            f"{'' if step is None else f' (route step {int(step) + 1})'}; "
            f"objective: {obj_text}{rep_txt}; "
            f"nav goal {getattr(nav, 'last_goal', None)}"
            f", last click {getattr(nav, 'last_click', None)}; panels open: "
            f"{panels}; hostiles within 40: {foes}")

    def _watch_diagnose(self, w) -> None:
        """First alarm: say what can be seen and keep a screenshot. Runs
        on the watchdog thread: reads only, sends no input."""
        logger.warning("WATCHDOG: no progress for %.0f s -- %s",
                       w.quiet_for(time.monotonic()), self._watch_facts(w))
        town = getattr(self, "mem_town", None)
        if town is not None and hasattr(town, "_save_shot"):
            try:
                town._save_shot("watchdog")
            except Exception as exc:
                logger.debug("watchdog screenshot failed: %s", exc)

    def _watch_restart(self, w, pause_instead: bool) -> None:
        """Second alarm: a new game, or a pause. The bot thread does it
        (_loop): here the request is left and the pause flag set, so every
        loop in the bot returns."""
        why = (f"no progress for {w.quiet_for(time.monotonic()):.0f} s "
               f"({self._watch_facts(w)})")
        if pause_instead or not getattr(self.cfg, "auto_new_game", False):
            logger.error("WATCHDOG: %s -- %s; pausing. Press [%s] to resume.",
                         why, "restarts did not help" if pause_instead
                         else "auto new game is off",
                         self.cfg.keys.pause.upper())
            self._watch_request = ("pause", why)
        else:
            self._watch_request = ("new_game", why)
        self._pause_flag.set()

    def _take_watch_request(self) -> bool:
        """On the bot thread: carry out the watchdog's request. True when
        there was one."""
        req = self.__dict__.pop("_watch_request", None)
        if req is None:
            return False
        kind, why = req
        if kind == "pause":
            self._pause_flag.clear()          # pause() sets it again
            self.pause()
            return True
        logger.warning("WATCHDOG: starting a new game -- %s", why)
        self._rejoin_reason = "the watchdog saw no progress"
        self._chicken_deadline = None
        self._chicken_cancelled = False
        self._chicken_auto_game = True
        if getattr(self, "survival", None) is not None:
            self.survival.paused.set()
        self._pause_flag.set()
        self._transition(State.CHICKEN_COUNTDOWN)
        return True

    def pause(self) -> None:
        if self.state is State.RUN_ROUTE:
            nav = getattr(self, "mem_nav", None)
            try:
                area = nav.area() if nav is not None else None
            except Exception:
                area = None
            self._paused_route_ctx = {
                "stage_index": self.stage_index,
                "step_index": int(getattr(self.runner,
                                          "current_step_index", 0) or 0),
                "area": area,
            }
            self._user_contradicted = False
        else:
            self._paused_route_ctx = None
        self._pause_flag.set()
        self.survival.paused.set()
        self._transition(State.IDLE)
        logger.info("Paused")
        self.autodiagnose("pause")

    def mark_user_contradiction(self, reason: str = "") -> None:
        if (self.is_paused and getattr(self, "_paused_route_ctx", None)
                is not None and not self._user_contradicted):
            self._user_contradicted = True
            logger.info("PAUSE CONTEXT: user input contradicted paused loop "
                        "(%s) -- will re-plan from town on resume",
                        reason or "manual action")

    def resume(self) -> None:
        if (self.state not in (State.CHICKEN_COUNTDOWN, State.CHICKEN_RECOVERY)
                and not self._memory_ready()):
            return
        self.state_data.chickened = False
        self.input.clear_emergency()
        self._pause_flag.clear()
        self.survival.paused.clear()
        ctx = getattr(self, "_paused_route_ctx", None)
        contradicted = bool(getattr(self, "_user_contradicted", False))
        self._paused_route_ctx = None
        self._user_contradicted = False
        if ctx is not None and not contradicted:
            nav = getattr(self, "mem_nav", None)
            try:
                cur_area = nav.area() if nav is not None else None
            except Exception:
                cur_area = None
            paused_area = ctx.get("area")
            if paused_area is not None and cur_area is not None \
                    and cur_area != paused_area:
                logger.info("RESUME: area changed while paused (%s -> %s) -- "
                            "re-planning from town", paused_area, cur_area)
                self._resume_step_index = 0
                self._ensure_runnable_stage()
                self._transition(State.TOWN_PREP)
            else:
                self.stage_index = int(ctx.get("stage_index", 0) or 0)
                self._resume_step_index = int(ctx.get("step_index", 0) or 0)
                logger.info("RESUME: continuing stage %d from step %d",
                            self.stage_index, self._resume_step_index + 1)
                self._transition(State.RUN_ROUTE)
        else:
            self._resume_step_index = 0
            self._ensure_runnable_stage()
            self._transition(State.TOWN_PREP)
        logger.info("Resumed")

    def toggle_pause(self) -> None:
        if not self.is_running:
            self.start()
        elif self.is_paused:
            self.resume()
        else:
            self.pause()

    @property
    def is_user_control(self) -> bool:
        return bool(getattr(getattr(self, "input", None),
                            "user_control", False))

    def set_user_control(self, enabled: bool) -> bool:
        inp = getattr(self, "input", None)
        setter = getattr(inp, "set_user_control", None)
        return bool(setter(enabled)) if callable(setter) else False

    def toggle_user_control(self) -> bool:
        inp = getattr(self, "input", None)
        toggler = getattr(inp, "toggle_user_control", None)
        return bool(toggler()) if callable(toggler) else False

    def _xp_now(self):
        """The character's experience (stat 13) from memory, or None."""
        reader = getattr(self, "d2r", None)
        if reader is None:
            return None
        try:
            p = reader.player()
            return int(p.stats.get(13, 0) or 0) if p is not None else None
        except Exception:
            return None

    def _dead_count(self, ids) -> int:
        """How many of these monster unit ids are dead right now."""
        reader = getattr(self, "d2r", None)
        if reader is None or not ids:
            return 0
        from .memory.d2r import UNIT_MONSTER
        dead = {u.id for u in reader.units((UNIT_MONSTER,), with_stats=False)
                if u.id in ids and u.dead}
        return len(dead)

    def _credit_areas(self) -> None:
        """End of a run: tell the area learner what each area really gave
        (RunLedger segments) -- not the area the run ended in, and never
        a made-up amount of experience."""
        learner = getattr(self, "learner", None)
        ledger = getattr(self, "ledger", None)
        if learner is None or ledger is None:
            return
        sd = getattr(self, "state_data", None)
        if bool(getattr(sd, "chickened", False)):
            # close the area it happened in now, so the chicken countdown
            # does not credit it a second time
            ledger.mark_chicken(died=bool(getattr(sd, "dead", False)))
            ledger.enter(None)
        diff = str(getattr(self.cfg, "difficulty", "normal"))
        from .run_ledger import RunLedger
        for seg in RunLedger.by_area(ledger.take()):
            try:
                r = learner.record_area_outcome(
                    seg.area, diff, elapsed_sec=seg.seconds,
                    xp_gained=seg.xp, items_picked=seg.items,
                    chickened=seg.chickened, kills=seg.kills)
                logger.info("LEARN: %s %.0fs xp=%s kills=%d items=%d%s -> "
                            "%+.2f", seg.area, seg.seconds,
                            "?" if seg.xp is None else seg.xp, seg.kills,
                            seg.items, " CHICKEN" if seg.chickened else "", r)
            except Exception as exc:
                logger.debug("area credit failed: %s", exc)
            try:
                self._note_farm_yield(seg)
            except Exception as exc:
                logger.debug("farm yield note failed: %s", exc)

    FARM_EMPTY_RUNS = 3

    def _note_farm_yield(self, seg) -> None:
        """Runs in the farm level that gave no kill and no experience, in a
        row: at FARM_EMPTY_RUNS the level counts as swept for this game
        (runner.level_cleared), so _farm_level_emptied can start a new
        game. 2026-12-14 09:38-09:43 MT, River of Flame: 288 rooms in
        memory, 31 visited (lava between them), five empty runs in a row
        and the bot still exploring for rooms it could not reach."""
        from .memory.d2r_map import level_name
        obj = getattr(self, "objective", None)
        if obj is None or getattr(obj, "kind", None) != "farm" \
                or seg.area is None:
            return
        nav = getattr(self, "mem_nav", None)
        key = (getattr(nav, "_game", None), seg.area)
        if seg.area != getattr(obj, "area", None):
            self._farm_transit_stall(key, seg, obj)
            return
        if not seg.chickened and self._farm_too_slow(key, seg):
            return
        counts = self.__dict__.setdefault("_farm_empty", {})
        if seg.xp is None or seg.chickened:
            return                       # nothing known either way
        if seg.kills or seg.xp:
            counts[key] = 0
            return
        counts[key] = counts.get(key, 0) + 1
        if counts[key] >= self.FARM_EMPTY_RUNS:
            counts[key] = 0
            logger.info("FARM: %s -- %d runs in a row with no kill and no "
                        "experience: counting it as swept",
                        level_name(seg.area), self.FARM_EMPTY_RUNS)
            runner = getattr(self, "runner", None)
            if runner is not None:
                runner.level_cleared = seg.area

    FARM_STALL_RUNS = 8          # runs in a row in one level on the way
    FARM_STALL_SEC = 180.0       # ... lasting this long, no kill, no xp

    def _farm_transit_stall(self, key, seg, obj) -> bool:
        """Runs that end in the same level on the way to the farm level,
        none with a kill or experience: start a new game (a new map).
        2026-12-17 23:11 ET to 12-18 04:35 ET: about 4,000 runs of 2-20 s
        in Tower Cellar Level 1 on the way to Level 5, not one kill -- the
        farm-level rules (_farm_too_slow, FARM_EMPTY_RUNS) only watch the
        farm level itself, so nothing ever restarted."""
        from .memory.d2r_map import level_name
        st = self.__dict__.setdefault("_farm_stall", {})
        for k in [k for k in st if k != key]:
            del st[k]                    # another level or game: start over
        if seg.chickened or seg.xp is None:
            return False
        if seg.kills or seg.xp:
            st.pop(key, None)
            return False
        runs, secs = st.get(key, (0, 0.0))
        runs += 1
        secs += float(seg.seconds or 0.0)
        if runs < self.FARM_STALL_RUNS or secs < self.FARM_STALL_SEC:
            st[key] = (runs, secs)
            return False
        st.pop(key, None)
        logger.info("FARM: %d runs (%.0f s) in %s on the way to %s, no kill "
                    "and no experience: starting a new game", runs, secs,
                    level_name(seg.area),
                    level_name(getattr(obj, "area", None)))
        runner = getattr(self, "runner", None)
        if runner is not None:
            runner.level_cleared = seg.area
            self._farm_force_restart = True
        return True

    def _finish_learning_session(self) -> None:
        """Close the open area and fight, log the scoreboard, save it."""
        try:
            if getattr(self, "combat", None) is not None:
                self.combat.end_fight("left")
            if getattr(self, "ledger", None) is not None:
                self.ledger.enter(None)
            sb = getattr(self, "scoreboard", None)
            if sb is not None:
                for line in sb.report():
                    logger.info("SCOREBOARD: %s", line)
                sb.finish()
        except Exception as exc:
            logger.debug("scoreboard finish failed: %s", exc)

    def stop(self) -> None:
        self._finish_learning_session()
        if getattr(self, "learner", None) is not None:
            self.learner.save()
        self._stop_flag.set()
        self._pause_flag.set()
        self.survival.paused.set()
        self.set_user_control(False)
        self.input.release_all()
        self._transition(State.STOPPED)
        logger.info("Stopped")

    def kill(self) -> None:
        """Hard kill switch: release all input, then terminate."""
        self._stop_flag.set()
        try:
            self.input.hard_release_and_exit()
            self.survival.stop()
        finally:
            os._exit(0)

    def _should_stop(self) -> bool:
        sf = getattr(self, "_stop_flag", None)
        pf = getattr(self, "_pause_flag", None)
        st = getattr(self, "state_data", None)
        inp = getattr(self, "input", None)
        priority = bool(callable(getattr(inp, "yield_if_priority", None))
                        and inp.yield_if_priority())
        return bool((sf is not None and sf.is_set())
                    or (pf is not None and pf.is_set())
                    or (st is not None and st.chickened)
                    or priority)

    def _d2agent_pickit(self):
        """The user's D2_Agent pickit (pickit.d2agent_profile), or None for
        the bot's own rules. Reloaded when the files change."""
        name = str(getattr(getattr(self.cfg, "pickit", None),
                           "d2agent_profile", "") or "").strip()
        if not name:
            return None
        from .diagnostics import app_dir
        from .pickit_d2agent import load_profile
        return load_profile(name, app_dir())

    def _pickit_mode(self) -> str:
        """Which pickit rules decide what to pick up: the character's own
        class list for its level tier by default (auto / leveling), or the
        multi-class farming list only when the user chose it
        (cfg.pickit.mode = farming). The Farming priority, a chosen farm
        area and level 60+ no longer switch the loot rules: a level 69
        Sorceress picked up other classes' items and a unique Poleaxe
        that way (2026-12-20)."""
        mode = str(getattr(getattr(self.cfg, "pickit", None), "mode", "")
                   or "auto").lower()
        if mode in ("farming", "farm", "all", "all_classes"):
            return "farming"
        return "leveling"

    def _transition(self, new: State) -> None:
        if new is not self.state:
            logger.info("STATE %s -> %s", self.state.name, new.name)
            self.state = new
            if self.on_state_change:
                try:
                    self.on_state_change(new)
                except Exception:
                    pass

    # ------------------------------------------------------------------
    # Town trip
    # ------------------------------------------------------------------

    def _town_trip(self) -> None:
        """Called by the runner on TOWN steps.  With memory: portal to town,
        do the whole trip, portal back. Always refills belt tracking."""
        town = getattr(self, "mem_town", None)
        if town is not None:
            try:
                self.runner.town_trip("route TOWN step", force=True)
            except Exception as exc:
                logger.error("memory town trip failed: %s", exc)
        self.survival.refill_belt()
        self.read_character_level()

    # ------------------------------------------------------------------
    # Main loop
    # ------------------------------------------------------------------

    def _loop(self) -> None:
        tick = 0.05                     # 20 Hz
        while not self._stop_flag.is_set():
            if getattr(self, "_watch_request", None) is not None:
                try:
                    self._take_watch_request()
                except Exception as exc:
                    logger.error("WATCHDOG: request failed: %s", exc)
                continue
            if self._pause_flag.is_set() \
                    and self.state is not State.CHICKEN_COUNTDOWN:
                time.sleep(0.1)
                continue

            if self.state_data.chickened and self.state not in (
                    State.CHICKEN_COUNTDOWN, State.CHICKEN_RECOVERY):
                self._transition(State.CHICKEN_COUNTDOWN)
            elif self.state is not State.CHICKEN_COUNTDOWN:
                if self.input.yield_if_priority():
                    time.sleep(0.1)
                    continue
                elif (getattr(self.input, "user_control", False)
                      and not getattr(self.input, "_use_background_input",
                                      lambda: False)()):
                    # Only skip when user control is active AND no background input.
                    # With background input, the bot can keep running while the
                    # user uses other apps.
                    time.sleep(0.1)
                    continue

            if (self.state in (State.TOWN_PREP, State.RUN_ROUTE,
                               State.BETWEEN_RUNS)
                    and self.survival.out_of_game()):
                # 2026-11-15 13:55:35: resumed at the menu, the bot started
                # a route with no character ("memory nav: no player").
                if not getattr(self, "_waiting_logged", False):
                    self._waiting_logged = True
                    logger.info("Waiting for a character in game (menu or "
                                "loading) -- the bot carries on by itself "
                                "once you are in a game")
                time.sleep(0.5)
                continue
            if getattr(self, "_waiting_logged", False):
                self._waiting_logged = False
                logger.info("Character in game -- carrying on")

            try:
                if self.state is State.TOWN_PREP:
                    self._state_town_prep()
                elif self.state is State.RUN_ROUTE:
                    self._state_run_route()
                elif self.state is State.BETWEEN_RUNS:
                    self._state_between_runs()
                elif self.state is State.CHICKEN_COUNTDOWN:
                    self._state_chicken_countdown()
                elif self.state is State.CHICKEN_RECOVERY:
                    self._state_chicken_recovery()
                else:
                    time.sleep(0.1)
            except Exception as exc:
                self._note_tick_failure(exc)
                time.sleep(0.5)
            else:
                self._tick_fail = None
            time.sleep(tick)

    # 2026-12-14 04:18-04:30 MT: the same AttributeError 1256 times in a row
    # in TOWN_PREP (12 minutes) before anyone saw it. The only such streak in
    # the logs back to 2026-11-24.
    TICK_FAIL_PAUSE_AFTER = 20

    def _note_tick_failure(self, exc: BaseException) -> None:
        """Log a failed FSM tick (with the traceback the first time) and
        pause the bot when the same error repeats TICK_FAIL_PAUSE_AFTER times
        in a row."""
        msg = "%s: %s" % (type(exc).__name__, exc)
        last = getattr(self, "_tick_fail", None)
        n = last[1] + 1 if last is not None and last[0] == msg else 1
        self._tick_fail = (msg, n)
        if n == 1:
            logger.exception("FSM tick failed: %s", exc)
        else:
            logger.error("FSM tick failed: %s", exc)
        if n >= self.TICK_FAIL_PAUSE_AFTER and not self.is_paused:
            state = getattr(getattr(self, "state", None), "name", "?")
            logger.error("PAUSED: the same error %d times in a row in %s "
                         "-- %s", n, state, msg)
            self._tick_fail = None
            self.pause()

    INVENTORY_RECHECK_SEC = 600.0

    def _inventory_check_due(self) -> bool:
        """Opening the inventory is visible and slow; on 2026-11-15 the
        bot opened it every ~4 s because each short grind run ended in this
        state. Look only at startup, after something was picked up, or every
        10 minutes."""
        picked = getattr(self.pickit, "items_picked", 0)
        last = getattr(self, "_inv_checked", None)
        if last is None:
            return True
        at, picked_then = last
        return (picked != picked_then
                or time.monotonic() - at > self.INVENTORY_RECHECK_SEC)

    def _state_town_prep(self) -> None:
        logger.debug("TOWN_PREP: buffs, inventory, points")
        ensure = getattr(self.input, "ensure_game_focus", None)
        if callable(ensure) and not getattr(self.input, "user_control", False):
            k = self.cfg.screen_width / 1920.0
            ensure(int(960 * k), int(470 * k))
        nav = getattr(self, "mem_nav", None)
        if nav is not None and nav.in_town():
            self._collect_corpse_if_needed()
            if self._corpse_blocks_leaving():
                return
        if nav is None or not nav.in_town():
            self.combat.maintain_buffs(force=False)
        self._char_check()
        now_diff = time.monotonic()
        if now_diff - getattr(self, "_last_diff_sync_t", 0.0) >= 15.0:
            self._last_diff_sync_t = now_diff
            try:
                self._sync_ingame_difficulty()
            except Exception:
                pass
        town = getattr(self, "mem_town", None)
        inv = None
        if town is not None:
            try:
                inv = town.inv()
            except Exception:
                inv = None
        if inv is not None:
            # memory knows the bag: no need to open the inventory to count
            self.pickit.free_cells = inv.bag_free_cells()
        elif self._inventory_check_due():
            self.pickit.check_inventory_space()
            self._inv_checked = (time.monotonic(),
                                 getattr(self.pickit, "items_picked", 0))
        self.read_character_level()
        self.progression.spend_all(self.cfg.character_level)
        town = getattr(self, "mem_town", None)
        nav = getattr(self, "mem_nav", None)
        obj = self._plan_objective()
        if obj is not None and obj.kind == "claim" and town is not None \
                and nav is not None and not self._should_stop():
            if not self._claim_exhausted(obj.quest):
                self._claim_tried(obj.quest)
                try:
                    if nav.in_town():
                        self._claim(obj)
                    else:
                        self.runner.town_trip(f"collect: {obj.reason}",
                                              force=True,
                                              in_town=lambda: self._claim(obj))
                except Exception as exc:
                    logger.error("quest claim failed: %s", exc)
                self._plan_objective()
        if town is not None and nav is not None:
            try:
                if nav.in_town() and town.has_work():
                    rep = town.run()
                    logger.info("Town trip: %d done, %d failed",
                                len(rep.done), len(rep.failed))
                binder = getattr(self, "skill_binder", None)
                if (binder is not None and nav.in_town()
                        and not self._should_stop() and binder.due()):
                    # new skills (auto-spend) -> F-keys, checked in memory
                    binder.run(build=sorted(town.prof.main_skills),
                               profile=self.character)
                if nav.in_town() and not self._should_stop():
                    self.runner.use_open_portal()
            except Exception as exc:
                logger.error("memory town trip failed: %s", exc)
        elif getattr(self, "skill_binder", None) is not None and nav is not None:
            try:
                binder = self.skill_binder
                if nav.in_town() and not self._should_stop() and binder.due():
                    binder.run(profile=self.character)
            except Exception as exc:
                logger.error("skill binder failed: %s", exc)
        self.survival.refill_belt()
        if self._pause_flag.is_set() or self._stop_flag.is_set():
            return                 # paused mid-trip: stay paused (IDLE)
        self._transition(State.RUN_ROUTE)

    # Quests the bot can carry out today (navigation + scripts exist).
    # Everything else is reported as due and the bot keeps leveling.
    # Den of Evil: walk to Blood Moor, through the cave entrance (warp),
    # clear the cave, then collect the skill point from Akara.
    # The Countess: Black Marsh -> Forgotten Tower -> Tower Cellar 1..5
    # (warps all the way down); done when she is dead (d2r_bosses.py).
    # The Search for Cain: a script (bot/quests.py) -- tree, Akara, stones,
    # Tristram, gibbet, Akara again.
    QUESTS_POSSIBLE: set = {
        # Act 1
        "den_of_evil", "claim:den_of_evil", "blood_raven", "claim:blood_raven",
        "cain", "claim:cain", "countess", "tools_of_the_trade", "andariel",
        # Act 2
        "horadric_cube", "radament", "claim:radament", "horadric_staff",
        "tainted_sun",
        "arcane_sanctuary", "summoner", "duriel", "claim:duriel",
        # Act 3
        "golden_bird", "claim:golden_bird", "gidbinn", "claim:gidbinn",
        "khalims_will", "lam_esen", "claim:lam_esen",
        "blackened_temple", "mephisto",
        # Act 4
        "izual", "claim:izual", "hellforge", "diablo",
        # Act 5
        "shenk", "claim:shenk", "rescue_barbarians", "claim:rescue_barbarians",
        "anya", "claim:anya", "nihlathak", "claim:nihlathak",
        "ancients", "baal",
    }
    BOSS_SWEEPS = 3          # sweeps of her level before counting a failure
    # quest -> (npc, check that the reward arrived)
    QUEST_CLAIMS = {
        "den_of_evil": ("akara", "skill_point"),
        "blood_raven": ("kashya", "talk"),
        "cain": ("akara", "talk"),
        "radament": ("atma", "skill_point"),
        # after Duriel: Jerhyn, then Meshif sails east (d2r_acts.py)
        "duriel": ("jerhyn", "talk"),
        "golden_bird": ("cain", "talk"),
        "gidbinn": ("ormus", "talk"),
        "lam_esen": ("alkor", "talk"),
        "izual": ("tyrael", "skill_point"),
        "shenk": ("larzuk", "talk"),
        "rescue_barbarians": ("qual_kehk", "talk"),
        "anya": ("malah", "talk"),
        "nihlathak": ("anya", "talk"),
    }

    def _tp_escape(self, abort=None) -> bool:
        """The town-portal chicken (survival thread): normal input stands
        down, a town portal is read and taken, and the runner remembers
        where it leads for the way back. True once in town.

        `abort` (from the survival monitor) is checked between steps: life
        under the exit chicken, death or the time budget end the escape so
        Save & Exit and the potions get their turn."""
        town = getattr(self, "mem_town", None)
        nav = getattr(self, "mem_nav", None)
        if town is None or nav is None:
            return False
        try:
            if nav.in_town():
                return False
            area = nav.area()
        except Exception:
            return False
        self.input.begin_emergency()
        try:
            ok = self._fast_portal_out(abort=abort)
            if not ok:
                why = abort() if callable(abort) else None
                if why:
                    logger.warning("TP CHICKEN: stopped -- %s", why)
                elif self._monsters_close(12.0):
                    # 18:21 Duriel: the tome needs the inventory, seconds
                    # with no potion and no exit chicken, next to him.
                    logger.warning("TP CHICKEN: the quick cast did not take "
                                   "us out and monsters are close -- no "
                                   "tome; potions and the exit chicken "
                                   "stay in charge")
                else:
                    logger.warning("TP CHICKEN: the quick cast did not take "
                                   "us out -- reading the tome instead")
                    ok = bool(town.portal_to_town())
        finally:
            self.input.priority_pending.clear()
        if ok and getattr(self, "runner", None) is not None:
            self.runner.portal_from = area
            self.runner.tp_chicken_pending = True
        return ok

    def _monsters_close(self, dist: float) -> bool:
        """A live hostile monster within `dist` (world units) of the
        character. False when memory cannot tell."""
        r = getattr(self, "d2r", None)
        if r is None or not hasattr(r, "hostiles"):
            return False
        try:
            return bool(r.hostiles(max_dist=dist))
        except Exception:
            return False

    # Screen pixels (at 1080p) around a monster's body that a click would
    # land on it rather than on the portal behind it. The body sits about
    # BODY_LIFT px above its feet (the world position).
    PORTAL_CLEAR_PX = 60
    BODY_LIFT_PX = 40

    def _clear_portal_spot(self, r, portal, player, k: float):
        """A point on the portal that no monster covers: (x, y), or None.
        2026-11-26 18:21: Duriel charged onto the new portal and the three
        clicks attacked him instead of entering it."""
        sx, sy = r.world_to_screen(portal.x, portal.y, player.x, player.y)
        try:
            mons = list(r.hostiles(max_dist=25.0)) \
                if hasattr(r, "hostiles") else []
        except Exception:
            mons = []
        bodies = []
        for m in mons:
            try:
                mx, my = r.world_to_screen(m.x, m.y, player.x, player.y)
            except Exception:
                continue
            bodies.append((mx, my - self.BODY_LIFT_PX * k))
        for lift in (45, 75, 20, 100):
            x, y = sx, sy - lift * k
            if all((x - bx) ** 2 + (y - by) ** 2
                   > (self.PORTAL_CLEAR_PX * k) ** 2 for bx, by in bodies):
                return int(x), int(y)
        return None

    PORTAL_RECLICK_SEC = 0.25    # between clicks on the portal
    PORTAL_CLICK_BUDGET = 3.0    # s of clicking before giving up

    def _fast_portal_out(self, abort=None) -> bool:
        """Town portal as fast as it goes: the Town Portal key, the skill
        swap settle, right-click on the character, then click the portal the
        moment memory shows it (polled every 30 ms) and keep clicking every
        PORTAL_RECLICK_SEC until in town -- no clearing, no inventory, no
        waiting for a monster to step off (user, 2026-12-14: "jump into the
        portal the moment it is opened. Not worth the risk of clearing the
        portal or anything"; 2026-11-26: "cast to and click to right away to
        prevent death"). A part of the portal no monster covers is clicked
        when there is one -- chosen at once, never waited for.

        The key -> right-click gap is the skill swap settle (cfg.timing.
        skill_swap_sec, >= one game frame): with no gap the swap has not
        registered and the PREVIOUS skill is cast (InputController.cast_at)
        -- "no portal appeared after the cast" 21 times in the logs to
        2026-12-14. `abort()` returning a reason stops it. True once in
        town."""
        import math
        from .memory.d2r import UNIT_OBJECT
        from .memory.d2r_town import TOWN_PORTAL
        key = getattr(self.cfg.keys, "town_portal", "") or ""
        r, nav = getattr(self, "d2r", None), getattr(self, "mem_nav", None)
        if not key or r is None or nav is None:
            return False

        def stop() -> bool:
            if not callable(abort):
                return False
            try:
                return bool(abort())
            except Exception:
                return False

        def portals():
            try:
                return [u for u in r.units((UNIT_OBJECT,), with_stats=False)
                        if u.cls == TOWN_PORTAL]
            except Exception:
                return []
        before = {u.id for u in portals()}
        settle = float(getattr(getattr(self.cfg, "timing", None),
                               "skill_swap_sec", 0.07) or 0.07)
        self.input.press_key(key)
        time.sleep(max(settle, 0.045))
        self.input.click(self.cfg.player_center_x, self.cfg.player_center_y,
                         "right")
        mine = None
        end = time.monotonic() + 1.5
        while time.monotonic() < end and mine is None:
            time.sleep(0.03)
            if stop():
                return False
            p = r.player()
            new = [u for u in portals() if u.id not in before]
            if new and p is not None:
                mine = min(new, key=lambda u: math.hypot(u.x - p.x,
                                                         u.y - p.y))
        if mine is None:
            logger.warning("TP CHICKEN: no portal appeared after the cast")
            return False
        k = self.cfg.screen_height / 1080.0
        lifts = (45, 75, 20)
        clicks = 0
        covered_logged = False
        end = time.monotonic() + self.PORTAL_CLICK_BUDGET
        while time.monotonic() < end:
            if stop():
                return False
            p = r.player()
            if p is None:
                return False
            spot = self._clear_portal_spot(r, mine, p, k)
            if spot is None:
                if not covered_logged:
                    covered_logged = True
                    logger.warning("TP CHICKEN: a monster stands on the "
                                   "portal -- clicking it anyway")
                sx, sy = r.world_to_screen(mine.x, mine.y, p.x, p.y)
                spot = (int(sx), int(sy - lifts[clicks % len(lifts)] * k))
            self.input.click(*spot)
            clicks += 1
            wait = time.monotonic() + self.PORTAL_RECLICK_SEC
            while time.monotonic() < wait:
                time.sleep(0.03)
                try:
                    if nav.in_town():
                        logger.warning("TP CHICKEN: in town (quick cast, "
                                       "%d click%s)", clicks,
                                       "" if clicks == 1 else "s")
                        return True
                except Exception:
                    pass
                if stop():
                    return False
        logger.warning("TP CHICKEN: %d clicks on the portal did not take the "
                       "character to town", clicks)
        return False

    def _open_quest_log(self, why: str) -> bool:
        """Open and close the quest log. D2R marks a finished quest done in
        its quest flags only once the quest log has been looked at (user,
        2026-11-24 17:51: the Summoner was dead, the bot went back to the
        Arcane Sanctuary for him, and opening the quest journal completed
        it). Waits for no monster close by; the planner then re-reads the
        quest log from memory. True when it was opened."""
        try:
            near = self.d2r.hostiles(max_dist=25.0) if self.d2r else []
        except Exception:
            near = []
        if near:
            self._quest_log_pending = why
            return False
        key = getattr(self.cfg.keys, "quest_log", "q") or "q"
        try:
            self.input.press_key(key)
            time.sleep(0.8)
            self.input.press_key(key)
            time.sleep(0.3)
        except Exception as exc:
            logger.debug("quest log toggle failed: %s", exc)
            return False
        self._quest_log_pending = None
        self._last_objective = None
        logger.info("QUEST: opened and closed the quest log (%s) -- the game "
                    "marks a finished quest done then", why)
        return True

    def _plan_objective(self, _depth: int = 0):
        """Pick the next objective (planner.py) and point navigation at it."""
        nav = getattr(self, "mem_nav", None)
        if nav is None or getattr(self, "d2r", None) is None:
            return None
        if getattr(self, "_quest_log_pending", None) and _depth == 0:
            self._open_quest_log(self._quest_log_pending)
        try:
            from .planner import Progression, next_objective
            if getattr(self, "_progression", None) is None:
                self._progression = Progression.load("progression.json")
            if _depth == 0:
                self._progress()
                self._sync_cast_timing()       # gear may have changed
            p = self.d2r.player()
            if p is not None and not p.stats.get(12):
                # 2026-12-14 06:16:45 ET: planned with no level in memory
                # (read as 1) and went to farm Blood Moor at level 27
                if not getattr(self, "_objective_wait_logged", False):
                    self._objective_wait_logged = True
                    logger.info("OBJECTIVE: not chosen yet -- the "
                                "character's level is not in memory")
                return getattr(self, "objective", None)
            self._objective_wait_logged = False
            level = int(p.stats.get(12)) if p else self.cfg.character_level
            obj = next_objective(level, self._progression,
                                 self._char_progress,
                                 can_do=(set(self.QUESTS_POSSIBLE)
                                         - self._snoozed_now()),
                                 priority=getattr(self.cfg, "priority",
                                                  "auto"),
                                 farm_area=getattr(self.cfg, "farm_area",
                                                   0) or None,
                                 quest_choice=getattr(self.cfg,
                                                      "quest_choice", "auto"),
                                 learner=getattr(self, "learner", None),
                                 area_gap=(4 if getattr(self.cfg,
                                                        "fight_policy",
                                                        "classic") == "smart"
                                           else None),
                                 **self._detour_args(nav))
            from .quests import SCRIPTS
            # (a scripted quest logs its own line, with the stage: logging
            # both made them alternate -- two lines every run, 19:01)
            if obj.describe() != getattr(self, "_last_objective", None) \
                    and not (obj.kind in ("quest", "boss")
                             and obj.quest in SCRIPTS):
                logger.info("OBJECTIVE: %s", obj.describe())
                self._last_objective = obj.describe()
            # a quest with a boss is in the boss's level, whatever a saved
            # plan says
            from .memory.d2r_bosses import QUEST_BOSSES
            if obj.quest in QUEST_BOSSES:
                obj.area = QUEST_BOSSES[obj.quest].area
            # a scripted quest: where its current stage happens, or a talk
            # in town (handled like collecting a reward). Act bosses with a
            # script (Diablo's seals, Baal's waves) go this way too. A
            # planner claim for a scripted quest goes by the script's own
            # stage as well: its last step may be another NPC than the
            # reward's (Anya's talk after Malah's scroll, 2026-12-20).
            scripted_claim = False
            if obj.kind == "claim" and obj.quest in SCRIPTS:
                try:
                    st = self._quest_stage(obj.quest)
                except Exception:
                    st = None
                scripted_claim = st is None or st.kind in ("talk", "cube",
                                                           "use")
            if obj.quest in SCRIPTS and (obj.kind in ("quest", "boss")
                                         or scripted_claim):
                scripted = self._scripted_objective(obj, nav)
                if scripted == "done":
                    if _depth < 5:
                        return self._plan_objective(_depth + 1)
                    logger.warning("planner recursion limit reached on %s "
                                   "-- continuing", obj.quest)
                return scripted
            # a quest boss seen dead: done
            if obj.kind in ("quest", "boss") and obj.quest \
                    and self._boss_check(obj):
                if _depth < 5:
                    return self._plan_objective(_depth + 1)
                logger.warning("planner recursion limit reached on %s "
                               "-- continuing", obj.quest)
            # a quest whose area has been swept: done (the reward check
            # confirms it later; discard `obj.area` from cleared so an empty
            # or un-updated quest log never loops back into this branch).
            if obj.kind in ("quest", "boss") and obj.area in nav.cleared \
                    and obj.quest:
                if self._boss_missing(obj, nav):
                    return obj
                nav.cleared.discard(obj.area)
                logger.info("QUEST: %s -- %s cleared, going for the "
                            "reward", obj.quest, obj.area)
                self._char_progress.mark_done(obj.quest)
                self._char_progress.save(self._progress_path)
                if _depth < 5:
                    return self._plan_objective(_depth + 1)
                logger.warning("planner recursion limit reached on %s "
                               "-- continuing", obj.quest)
            self._same_act(obj, nav)
            if (obj.kind == "farm" and not getattr(self.cfg, "farm_area", 0)
                    and getattr(self, "learner", None) is not None
                    and obj.area):
                diff = str(getattr(self.cfg, "difficulty", "normal"))
                score = self.learner.score_area(int(obj.area), diff)
                logger.debug("RL area score %s (%s): %.2f", obj.area, diff, score)
            nav.target_area = (obj.area if obj.kind in ("farm", "quest",
                                                        "boss") else None)
            nav.objective_kind = obj.kind
            nav.objective_quest = obj.quest or ""
            self.objective = obj
            return obj
        except Exception as exc:
            logger.error("planner failed: %s", exc)
            return None

    def _same_act(self, obj, nav) -> None:
        """Use cross-act waypoint travel when an active waypoint exists in the
        goal act (or has not been checked yet); otherwise stay in the current
        act and farm the best area here."""
        from .memory.d2r_map import act_of
        from .planner import pick_farm_area
        try:
            here = nav.area()
        except Exception:
            return
        here_act = act_of(here)
        if here_act is None:
            return
        p = self.d2r.player() if self.d2r else None
        level = int(p.stats.get(12, 1)) if p else self.cfg.character_level
        prog = self._progression
        cp = self._char_progress
        if obj.kind == "farm" and obj.area is None:
            obj.area = pick_farm_area(prog.farm, cp.difficulty, level,
                                      act=here_act,
                                      learner=getattr(self, "learner", None))
        goal_act = act_of(obj.area) if obj.area else None
        if goal_act is None or goal_act == here_act:
            return
        wp_hook = getattr(nav, "waypoint_hook", None)
        wp_obj = getattr(self, "waypoints", None)
        if wp_hook is not None and obj.area is not None:
            known = self._wp_known()
            from .memory.d2r_nav import route_len
            from .memory.d2r_waypoints import LEVEL_ACT, choose
            skip = getattr(wp_obj, "_skip", {}) if wp_obj is not None else {}
            if known is None:
                if (here, obj.area) not in skip:
                    return
            else:
                has_goal_wp = any(
                    LEVEL_ACT.get(w) == goal_act for w in known)
                unchecked = (not has_goal_wp
                             and (goal_act, "checked") not in skip)
                if unchecked and (here, obj.area) not in skip:
                    return
                if choose(here, obj.area, sorted(known), route_len) is not None \
                        and (here, obj.area) not in skip:
                    return
        act_travel = getattr(nav, "act_travel", None)
        if act_travel is not None and obj.area is not None:
            try:
                leaving = act_travel.needed(here, obj.area)
            except Exception:
                leaving = None
            if leaving is not None:
                # d2r_acts.ActTravel takes the character there (Warriv,
                # Meshif, the Durance portal, Tyrael): keep the objective.
                return
        if getattr(self, "_act_warned", None) != goal_act:
            self._act_warned = goal_act
            logger.warning("Act %d is next, but no reachable waypoint there "
                           "was found -- take the character there yourself. "
                           "Levelling in Act %d meanwhile.", goal_act,
                           here_act)
        area = pick_farm_area(prog.farm, cp.difficulty, level, act=here_act,
                              learner=getattr(self, "learner", None))
        if area is not None:
            obj.kind, obj.area, obj.quest = "farm", area, None
            obj.reason = (f"level {level} (act {goal_act} is next: take the "
                          "character there)")

    # ---- scripted quests (bot/quests.py) -----------------------------
    QUEST_SWEEPS = 2          # sweeps of a stage's level without its object
    QUEST_OBJECT_TRIES = 3    # clicks on one object before leaving it
    STONE_ROUNDS = 4          # all stones touched, no portal: try again

    def _quest_facts(self, quest: str):
        from .quests import QuestFacts
        nav = getattr(self, "mem_nav", None)
        try:
            area = nav.area() if nav is not None else None
        except Exception:
            area = None
        codes = set()
        now = time.monotonic()
        cached = getattr(self, "_quest_inv", None)
        if cached is not None and now - cached[0] < 1.0:
            codes = cached[1]
        else:
            try:
                from .memory.d2r_items import Inventory
                inv = Inventory.read(self.d2r)
                codes = {i.info.code for i in (inv.items if inv else [])}
            except Exception as exc:
                logger.debug("quest facts: inventory not read: %s", exc)
            self._quest_inv = (now, codes)
        try:
            from .memory.d2r_nav import true_tomb
            tomb = true_tomb()
        except Exception:
            tomb = None
        opened, dead, alive, loaded = self._quest_world(area)
        return QuestFacts(area, codes, self._progress().quest_steps(quest),
                          true_tomb=tomb, opened=opened, dead=dead,
                          alive=alive, loaded=loaded)

    def _engage_situation(self):
        """What bot/engage.py needs to decide fight or skip: the goal, the
        character's level against this area's and the goal's, life, mana,
        potions, Teleport, the element, and what the goal needs killed."""
        from .engage import Situation
        from .area_levels import area_level
        nav = getattr(self, "mem_nav", None)
        p = self.d2r.player() if getattr(self, "d2r", None) else None
        if nav is None or p is None:
            return None
        obj = getattr(self, "objective", None)
        kind = getattr(obj, "kind", "") if obj is not None else ""
        goal = {"farm": "level", "quest": "quest", "boss": "boss"}.get(
            kind, "town")
        diff = self._difficulty_index()
        try:
            here = nav.area()
        except Exception:
            here = None
        if goal == "level" and getattr(self.cfg, "priority", "") == "farming":
            # the user's own farm area: fight it -- but only there. On the
            # way (the Black Marsh, the cellar levels above the Countess)
            # only what is in the way, after us or needed (engage.decide).
            farm = getattr(obj, "area", None)
            goal = "farm" if farm is None or here == farm else "transit"
        dest = getattr(nav, "target_area", None) or \
            (getattr(obj, "area", None) if obj is not None else None)
        sd = self.state_data
        hp_pots = mp_pots = 99
        now = time.monotonic()
        cached = getattr(self, "_belt_cache", None)
        if cached is not None and now - cached[0] < 2.0:
            hp_pots, mp_pots = cached[1]
        else:
            try:
                inv = self.mem_town.inv() if getattr(self, "mem_town", None) \
                    else None
                if inv is not None:
                    b = inv.potions("belt")
                    hp_pots = b.get("hp", 0) + b.get("rv", 0)
                    mp_pots = b.get("mp", 0) + b.get("rv", 0)
            except Exception:
                pass
            self._belt_cache = (now, (hp_pots, mp_pots))
        prof = getattr(self, "character", None)
        teleport = bool(prof is not None and any(
            getattr(sk, "id", 0) == 54 and getattr(sk, "hard", 0) > 0
            for sk in (getattr(prof, "skills", None) or ())))
        tactics = getattr(getattr(self, "combat", None), "tactics", None)
        need, classes = self._engage_need(obj, here)
        return Situation(
            goal=goal, level=int(p.stats.get(12, 1) or 1),
            here_level=area_level(here, diff),
            dest_level=area_level(dest, diff),
            hp_pct=float(getattr(sd, "hp_pct", 100.0) or 100.0),
            mana_pct=float(getattr(sd, "mana_pct", 100.0) or 100.0),
            hp_pots=hp_pots, mp_pots=mp_pots, teleport=teleport,
            element=str(getattr(tactics, "active_element", "") or ""),
            need=need, need_classes=frozenset(classes))

    def _engage_need(self, obj, here):
        """(need, classes): what the current goal needs killed here. A
        scripted stage says so itself (Stage.kill / hold / boss_first); a
        quest boss is its classes; a plain quest in its own level ("clear
        it": the Den of Evil, the barbarians' prison doors) is everything."""
        if obj is None or not getattr(obj, "quest", None):
            return "", ()
        from .memory.d2r_bosses import QUEST_BOSSES
        from .quests import SCRIPTS
        spec = QUEST_BOSSES.get(obj.quest)
        boss = tuple(spec.classes) if spec is not None else ()
        if obj.quest in SCRIPTS:
            try:
                st = self._quest_stage(obj.quest)
            except Exception:
                st = None
            if st is None:
                return "", boss
            if here is not None and here != st.area:
                return "", ()
            kill = getattr(st, "kill", "") or ""
            classes = tuple(getattr(st, "kill_classes", ()) or ()) \
                + tuple(st.hold) + tuple(st.boss_first)
            if st.kind == "boss":
                classes += boss
            return kill, classes
        if here is not None and here == getattr(obj, "area", None):
            return ("", boss) if boss else ("all", ())
        return "", ()

    def _quest_world(self, area):
        """(opened, dead, alive, loaded) for QuestFacts: what this game has
        shown of the watched objects and monsters (quests.WATCH_*). Seals
        and corpses unload when the character walks away, so what was seen
        opened or dead is kept until the next game."""
        from .quests import WATCH_AREAS, WATCH_MONSTERS, WATCH_OBJECTS
        nav = getattr(self, "mem_nav", None)
        game = getattr(nav, "_game", None)
        mem = self.__dict__.setdefault("_qworld", {})
        if mem.get("game") != game:
            mem.clear()
            mem.update(game=game, opened=set(), dead=set())
        alive, loaded = set(), set()
        if area in WATCH_AREAS and getattr(self, "d2r", None) is not None:
            now = time.monotonic()
            cached = mem.get("cache")
            if cached is not None and cached[0] == area \
                    and now - cached[1] < 0.5:
                return (set(mem["opened"]), set(mem["dead"]),
                        set(cached[2]), set(cached[3]))
            from .memory.d2r import UNIT_MONSTER, UNIT_OBJECT
            try:
                for u in self.d2r.units((UNIT_OBJECT,), with_stats=False):
                    loaded.add(u.cls)
                    if u.cls in WATCH_OBJECTS and u.mode != 0:
                        mem["opened"].add(u.cls)
            except Exception as exc:
                logger.debug("quest world: objects not read: %s", exc)
            try:
                for u in self.d2r.units((UNIT_MONSTER,)):
                    if u.cls not in WATCH_MONSTERS:
                        continue
                    if u.dead or u.stats.get(6, 1) <= 0:
                        mem["dead"].add(u.cls)
                    else:
                        alive.add(u.cls)
            except Exception as exc:
                logger.debug("quest world: monsters not read: %s", exc)
            mem["cache"] = (area, now, set(alive), set(loaded))
        return set(mem["opened"]), set(mem["dead"]), alive, loaded

    def _quest_stage(self, quest: str):
        from .quests import stage_for
        return stage_for(quest, self._quest_facts(quest))

    def _detour_args(self, nav) -> dict:
        """For planner.next_objective: where the character is, where each
        quest's next stop is and how far apart levels are -- so a quest
        stop just off the way is taken in (user, 2026-12-13)."""
        try:
            here = nav.area()
        except Exception:
            here = None
        if here is None:
            return {}
        from .memory.d2r_nav import route_len
        return {"here": here, "stop_of": self._quest_stop,
                "distance": route_len}

    def _quest_stop(self, key: str, default, pickup: bool = False):
        """The level of the quest's next stop: its script's current stage
        (None when that is in town or nothing is left), else `default`.
        pickup: only an item to pick up in the field -- not a fight (the
        council's flail is a kill) nor a quest without a script."""
        from .quests import SCRIPTS
        if key not in SCRIPTS:
            return None if pickup else default
        try:
            stage = self._quest_stage(key)
        except Exception as exc:
            logger.debug("stop of %s: %s", key, exc)
            return None
        if stage is None or stage.kind in ("talk", "cube", "use"):
            return None
        if pickup and not (stage.kind == "object" and stage.loot
                           and stage.item and not stage.clear
                           and not stage.kill_classes
                           and not stage.kill):
            return None
        return stage.area

    def _scripted_objective(self, obj, nav):
        """Point the objective at the script's current stage. Returns the
        objective, or "done" when the script has nothing left."""
        from .planner import Objective
        cp = self._char_progress
        stage = self._quest_stage(obj.quest)
        # the explore loop fights everything only for a stage that is a
        # kill (quest_runner._skip_clearing_here)
        nav.objective_clear = bool(getattr(stage, "clear", False))
        if stage is None:
            mem = self._quest_memory_state(obj.quest)
            if mem in ("waiting", "not done"):
                # the game's own quest log (memory) is the primary source:
                # the script has no step left, yet the game says the quest
                # is not finished. Set it aside rather than claim it.
                if mem == "waiting":
                    cp.mark_done(obj.quest)
                cp.save(self._progress_path)
                self._snooze(obj.quest, self.CLAIM_SET_ASIDE_SEC,
                             "the script has no step left, but the game's "
                             f"quest log (memory) says {mem}")
                return "done"
            cp.mark_claimed(obj.quest)
            # finished by the bot itself: an earlier "not done" mark from
            # the Setup tab no longer applies
            getattr(cp, "manual", {}).pop(cp.key(obj.quest), None)
            cp.save(self._progress_path)
            logger.info("QUEST: %s finished", obj.quest)
            self._open_quest_log(f"{obj.quest} finished")
            return "done"
        if obj.quest == "horadric_staff" and stage.name == "orifice" \
                and "combine" not in cp.quest_steps(obj.quest):
            # a staff made by hand, or before this step was saved: record
            # it, so the planner waits for the Summoner (STEP_REQUIRES)
            cp.mark_step(obj.quest, "combine")
            cp.save(self._progress_path)
            if not cp.is_done("summoner"):
                logger.info("QUEST: horadric_staff -- the staff is made; the "
                            "Orifice waits for the Summoner")
                self._last_objective = None
                return "done"
        if stage.kind in ("talk", "cube", "use"):
            how = (f"talk to {stage.npc}" if stage.kind == "talk"
                   else f"right-click {stage.item}" if stage.kind == "use"
                   else "Horadric Cube, at the stash")
            out = Objective("claim", None, f"{obj.quest}: {stage.note} "
                            f"({how})", obj.quest)
            out.stage = stage
            nav.target_area = None
            nav.objective_kind = out.kind
            nav.objective_quest = out.quest or ""
            self.objective = out
            if out.describe() != getattr(self, "_last_objective", None):
                logger.info("OBJECTIVE: %s", out.describe())
                self._last_objective = out.describe()
            return out
        obj.area = stage.area
        obj.reason = f"{obj.reason} -- {stage.name}: {stage.note}"
        if stage.area in nav.cleared:
            # the whole level walked and the object never found
            nav.cleared.discard(stage.area)
            nav.visited[stage.area] = set()
            # a fresh sweep: rooms given up on get their tries back (12:30
            # ET the 2nd and 3rd sweeps of the Arcane Sanctuary "finished"
            # in 3 s each, every room still marked as given up)
            try:
                nav.room_fail.clear()
                nav.__dict__.setdefault("_room_retried", set()).clear()
            except Exception:
                pass
            sweeps = getattr(self, "_quest_sweeps", {})
            self._quest_sweeps = sweeps
            k = (obj.quest, stage.name)
            sweeps[k] = sweeps.get(k, 0) + 1
            if sweeps[k] >= self.QUEST_SWEEPS:
                sweeps[k] = 0
                cp.failed[cp.key(obj.quest)] = \
                    cp.failed.get(cp.key(obj.quest), 0) + 1
                cp.save(self._progress_path)
                logger.warning("QUEST: %s -- %s swept %d times without "
                               "finding it; counting a failure (%d/3)",
                               obj.quest, stage.note, self.QUEST_SWEEPS,
                               cp.failed[cp.key(obj.quest)])
            else:
                logger.warning("QUEST: %s -- level swept, %s not found yet; "
                               "sweeping again", obj.quest, stage.note)
        nav.target_area = stage.area
        nav.objective_kind = obj.kind
        nav.objective_quest = obj.quest or ""
        self.objective = obj
        if obj.describe() != getattr(self, "_last_objective", None):
            logger.info("OBJECTIVE: %s", obj.describe())
            self._last_objective = obj.describe()
        return obj

    def _quest_step(self) -> bool:
        """Explore-loop hook (quest_runner._explore_memory): carry out the
        current stage of a scripted quest once its level is reached. True
        when it acted (moved, clicked, travelled) -- the loop goes round
        again; False lets the normal exploring go on."""
        obj = getattr(self, "objective", None)
        from .quests import SCRIPTS
        if obj is None or obj.quest not in SCRIPTS \
                or obj.kind not in ("quest", "claim", "boss"):
            return False
        nav = getattr(self, "mem_nav", None)
        objs = getattr(self, "mem_objects", None)
        if nav is None or objs is None or self.d2r is None:
            return False
        stage = self._quest_stage(obj.quest)
        if stage is None:
            self._quest_why(obj.quest, None, "no stage to work on (the "
                            "script says done) -- exploring")
            self._plan_objective()
            return False
        if stage.kind == "use":
            # a scroll to read: wherever the character is (no fight here --
            # the explore loop only asks when nothing is in range)
            self._quest_errand(obj.quest, stage)
            self._plan_objective()
            return True
        if stage.kind in ("talk", "cube"):
            if nav.in_town():
                self._quest_errand(obj.quest, stage)
                self._plan_objective()
                return True
            logger.info("QUEST: %s -- %s", obj.quest, stage.note)
            self.runner.town_trip(f"quest {obj.quest}: {stage.note}",
                                  force=True, stay=True,
                                  in_town=lambda: self._quest_errand(
                                      obj.quest, stage))
            self._plan_objective()
            return True
        if nav.target_area != stage.area:
            nav.target_area = stage.area
            obj.area = stage.area
            logger.info("QUEST: %s -- next: %s", obj.quest, stage.note)
        area = nav.area()
        if area != stage.area:
            return False
        p = self.d2r.player()
        if p is None:
            return False
        import math
        if stage.kind == "boss":
            # nothing to click: explore and fight, the boss watch decides.
            # Diablo comes to the star in the middle of the Sanctuary.
            if stage.seek == "center":
                return self._quest_seek_center(obj.quest, stage, p)
            return False
        if stage.kind == "hold":
            return self._quest_hold(obj.quest, stage, p)
        if stage.item and self._quest_pick(obj.quest, stage, p):
            return True
        seen = objs.find(stage.objects + ((stage.portal,)
                                          if stage.portal else ()))
        portal = next((o for o in seen if o.cls == stage.portal), None) \
            if stage.portal else None
        if portal is not None and math.hypot(portal.x - p.x,
                                             portal.y - p.y) < 60:
            return self._quest_portal(obj.quest, stage, portal)
        mine = [o for o in seen if o.cls in stage.objects]
        if not mine:
            acted = self._quest_locate(obj.quest, stage, p)
            if not acted:
                self._quest_why(obj.quest, stage, "not loaded, and no way "
                                "to it from memory (placement, middle of the "
                                "level, branch ends) -- exploring")
            return acted
        if stage.boss_first and self._quest_boss_first(obj.quest, stage, p):
            return True
        if stage.portal and stage.name == "stones":
            # the Cairn Stones: touched in the game's order until the portal
            # opens (the Journal's portal is not a stone puzzle: 16:55 it
            # ran "passes over the Cairn Stones" at the Journal)
            return self._quest_stones(obj.quest, stage, mine, p)
        tries = getattr(self, "_quest_tries", None)
        game = getattr(nav, "_game", None)
        if tries is None or tries[0] != game:
            tries = (game, {}, {})       # object clicks, stone rounds
            self._quest_tries = tries
        todo = [o for o in mine if o.mode == 0
                and tries[1].get(o.id, 0) < self.QUEST_OBJECT_TRIES]
        if not todo:
            acted = self._quest_all_used(obj.quest, stage, mine, tries)
            if not acted:
                self._quest_why(obj.quest, stage, "every %s in sight used or "
                                "given up (modes %s) -- exploring" % (
                                    "/".join(str(c) for c in stage.objects),
                                    sorted({o.mode for o in mine})))
            return acted
        o = todo[0]
        d = math.hypot(o.x - p.x, o.y - p.y)
        from .memory.d2r_objects import CLICK_RANGE
        if d > CLICK_RANGE:
            # through the level's rooms and teleport pads: 2026-12-19 10:17
            # ET the Journal was loaded but on the next platform; three
            # walks that got nowhere used up its tries ("all 1 stones
            # touched, no portal yet") and counted a failure
            move = getattr(nav, "move_far", nav.move_toward)
            res = move((o.x, o.y), why=f"quest: {stage.note}")
            if not getattr(res, "moved", False):
                # stuck short of it: a teleport pad we can walk up to is
                # the way on, not a try used up
                pad = getattr(nav, "pad_step", None)
                pres = pad((o.x, o.y), f"quest: {stage.note}") \
                    if callable(pad) else None
                if pres is not None and getattr(pres, "moved", False):
                    return True
                tries[1][o.id] = tries[1].get(o.id, 0) + 1
            return True
        if stage.insert:
            return self._quest_insert(obj.quest, stage, o, tries)
        old_weapon = None
        if stage.wield:
            # Khalim's Will for the Compelling Orb: in hand first
            from .memory.d2r_cube import wield
            held, old_weapon = wield(self.mem_town, stage.wield)
            if not held:
                tries[1][o.id] = tries[1].get(o.id, 0) + 1
                logger.warning("QUEST: %s -- could not take %s in hand "
                               "(%d/%d)", obj.quest, stage.wield,
                               tries[1][o.id], self.QUEST_OBJECT_TRIES)
                return True
        if stage.dismiss:
            return self._quest_call(obj.quest, stage, o, tries)
        ok = objs.operate(o)
        if stage.wield:
            from .memory.d2r_cube import rewield
            rewield(self.mem_town, old_weapon)
            self._quest_inv = None
            if ok:
                cp = self._char_progress
                cp.mark_step(obj.quest, stage.name)
                cp.save(self._progress_path)
        if stage.step_on_click:
            # Frozen Anya: the click tells the game she was found; she does
            # not change until she is thawed, so the mode cannot say
            self._close_quest_text()
            cp = self._char_progress
            cp.mark_step(obj.quest, stage.name)
            cp.save(self._progress_path)
            logger.info("QUEST: %s -- %s (clicked)", obj.quest, stage.note)
            self._plan_objective()
            return True
        if not ok:
            tries[1][o.id] = tries[1].get(o.id, 0) + 1
            logger.warning("QUEST: %s -- clicking object %d did nothing "
                           "(%d/%d)", obj.quest, o.cls, tries[1][o.id],
                           self.QUEST_OBJECT_TRIES)
            return True
        self._quest_used(obj.quest, stage, o)
        if not (stage.loot or stage.portal or stage.wield):
            # a step done by the click itself (Anya thawed, a seal opened):
            # recorded, so the script moves on even when the object unloads
            cp = self._char_progress
            if stage.name not in cp.quest_steps(obj.quest):
                cp.mark_step(obj.quest, stage.name)
                cp.save(self._progress_path)
            qw = self.__dict__.get("_qworld")
            if qw is not None and "opened" in qw:
                qw["opened"].add(o.cls)
        if stage.loot:
            # the tree drops the scroll after its animation: wait for it
            loot = getattr(self, "mem_loot", None)
            if stage.item and loot is not None:
                from .memory.d2r_items import item_info
                end = time.monotonic() + 4.0
                while time.monotonic() < end:
                    try:
                        if any(item_info(g.cls).code == stage.item
                               for g in loot.ground_items()):
                            break
                    except Exception:
                        break
                    time.sleep(0.25)
            else:
                time.sleep(0.8)
        return True

    QUEST_ITEM_RANGE = 60.0     # world units from the character
    QUEST_PICK_TRIES = 6

    def _quest_pick(self, quest, stage, p) -> bool:
        """The stage's quest item lying on the ground (the Scroll of
        Inifuss next to the tree): walk to it and pick it up, before
        anything else. 19:05 live: the scroll dropped a moment after the
        click, the general loot step never got to it, and the bot walked
        on. True when it acted."""
        loot = getattr(self, "mem_loot", None)
        if loot is None:
            return False
        import math
        from .memory.d2r_items import item_info
        from .memory.d2r_loot import PICK_RANGE
        try:
            ground = [g for g in loot.ground_items()
                      if item_info(g.cls).code == stage.item]
        except Exception as exc:
            logger.debug("quest item scan failed: %s", exc)
            return False
        ground = [g for g in ground
                  if math.hypot(g.x - p.x, g.y - p.y) <= self.QUEST_ITEM_RANGE]
        if not ground:
            return False
        g = min(ground, key=lambda g: math.hypot(g.x - p.x, g.y - p.y))
        tries = getattr(self, "_quest_pick_tries", {})
        self._quest_pick_tries = tries
        if tries.get(g.id, 0) >= self.QUEST_PICK_TRIES:
            return False
        d = math.hypot(g.x - p.x, g.y - p.y)
        if d > PICK_RANGE:
            res = self.mem_nav.move_toward((g.x, g.y),
                                           why=f"quest item {stage.item}")
            if not getattr(res, "moved", False):
                tries[g.id] = tries.get(g.id, 0) + 1
            return True
        if loot.pick_one(g, reason=f"quest item for {quest}"):
            self._quest_inv = None
            logger.info("QUEST: %s -- picked up the quest item (%s)", quest,
                        stage.item)
            try:
                cp = self._progress()
                if cp.failed.pop(cp.key(quest), None):
                    cp.save(self._progress_path)
            except Exception as exc:
                logger.debug("clearing the failure count failed: %s", exc)
        else:
            tries[g.id] = tries.get(g.id, 0) + 1
            logger.warning("QUEST: %s -- the quest item did not come up "
                           "(%d/%d)", quest, tries[g.id], self.QUEST_PICK_TRIES)
        return True

    # The Cairn Stones light only in the order on the scroll, and the
    # order changes (user, 19:34: "there is an order to selecting them
    # that is coded into the game and changes in each difficulty (and
    # possibly each game)"). A stone touched out of turn does nothing, so:
    # touch every unlit stone once per pass, again and again -- each pass
    # lights at least the next stone in the order. 19:16 live: the bot
    # clicked Alpha three times at three heights, waiting 3 s each, and
    # never moved on to the others.
    STONE_PASSES = 16
    STONE_UPS = (22, 50, 80, 10)     # click heights, one per pass in turn
                                     # until one lights a stone (then kept)
    STONE_WAIT = 1.2                 # s for a touched stone to light

    def _quest_stones(self, quest, stage, stones, p) -> bool:
        import math
        from .memory.d2r_objects import CLICK_RANGE
        nav = self.mem_nav
        game = getattr(nav, "_game", None)
        st = getattr(self, "_stones", None)
        if st is None or st.get("game") != game:
            st = {"game": game, "pass": 0, "clicked": set(), "lit": 0,
                  "wait": 0}
            self._stones = st
        unlit = [o for o in stones if o.mode == 0]
        lit = len(stones) - len(unlit)
        if lit != st["lit"]:
            logger.info("QUEST: %s -- Cairn Stones lit %d/%d", quest, lit,
                        len(stones))
            st["lit"] = lit
        if not unlit:
            # all lit: the red portal opens in the middle (taken by
            # _quest_step as soon as it is in memory)
            st["wait"] += 1
            if st["wait"] % 20 == 1:
                logger.info("QUEST: %s -- all stones lit, waiting for the "
                            "portal", quest)
            if st["wait"] > 120:
                st["wait"] = 0
                cp = self._char_progress
                cp.failed[cp.key(quest)] = cp.failed.get(cp.key(quest), 0) + 1
                cp.save(self._progress_path)
                logger.warning("QUEST: %s -- all stones lit but no portal; "
                               "counting a failure (%d/3)", quest,
                               cp.failed[cp.key(quest)])
                return False
            time.sleep(0.25)
            return True
        if st["pass"] >= self.STONE_PASSES:
            cp = self._char_progress
            cp.failed[cp.key(quest)] = cp.failed.get(cp.key(quest), 0) + 1
            cp.save(self._progress_path)
            logger.warning("QUEST: %s -- %d passes over the stones, %d/%d lit;"
                           " counting a failure (%d/3)", quest,
                           self.STONE_PASSES, lit, len(stones),
                           cp.failed[cp.key(quest)])
            st["pass"], st["clicked"] = 0, set()
            return False
        todo = [o for o in unlit if o.id not in st["clicked"]]
        if not todo:
            st["pass"] += 1
            st["clicked"] = set()
            logger.info("QUEST: %s -- pass %d over the Cairn Stones done, "
                        "%d/%d lit", quest, st["pass"], lit, len(stones))
            todo = unlit
        # nearest first: the stones stand in a ring, one walk round it
        o = min(todo, key=lambda o: math.hypot(o.x - p.x, o.y - p.y))
        if math.hypot(o.x - p.x, o.y - p.y) > CLICK_RANGE:
            res = nav.move_toward((o.x, o.y), why="quest: Cairn Stone")
            if not getattr(res, "moved", False):
                st["clicked"].add(o.id)      # cannot reach it this pass
            return True
        up = st.get("up") or self.STONE_UPS[st["pass"] % len(self.STONE_UPS)]
        if self.mem_objects.operate_once(o, up, wait=self.STONE_WAIT):
            if not st.get("up"):
                st["up"] = up            # this height reaches a stone
            logger.info("QUEST: %s -- stone %d lit (+%dpx)", quest, o.cls,
                        up)
        st["clicked"].add(o.id)
        return True

    BOSS_FIRST_STANDOFF = 18.0   # world units (~500 px): casters stop here

    def _quest_boss_first(self, quest, stage, p) -> bool:
        """A monster of stage.boss_first is alive near the object: go for
        it (the fight takes over in range) instead of using the object.
        True while one is alive."""
        import math
        try:
            alive = [u for u in self.d2r.hostiles(max_dist=80.0)
                     if u.cls in stage.boss_first]
        except Exception:
            alive = []
        if not alive:
            return False
        b = min(alive, key=lambda u: math.hypot(u.x - p.x, u.y - p.y))
        key = (getattr(self.mem_nav, "_game", None), quest, b.cls)
        said = self.__dict__.setdefault("_boss_first_said", set())
        if key not in said:
            said.add(key)
            logger.info("QUEST: %s -- monster %d is alive: killing it before "
                        "%s", quest, b.cls, stage.note)
        # a caster stops at casting distance and lets the fight take over
        # (2026-12-19 12:19 ET: walked onto the Summoner's platform, among
        # 15 monsters, and chickened); melee goes in
        kind = "ranged"
        try:
            kind = self.combat._combat_kind()
        except Exception:
            pass
        stand = 12.0 if kind in ("melee", "nova") else self.BOSS_FIRST_STANDOFF
        if math.hypot(b.x - p.x, b.y - p.y) > stand:
            # through the level's rooms (and its teleport pads): 2026-12-19
            # 10:18 ET the Summoner stood on the end platform of the pad arm
            move = getattr(self.mem_nav, "move_far", self.mem_nav.move_toward)
            why = f"quest: {quest} -- the boss first"
            res = move((b.x, b.y), why=why)
            if not getattr(res, "moved", False):
                pad = getattr(self.mem_nav, "pad_step", None)
                if callable(pad):
                    pad((b.x, b.y), why)
        return True

    HOLD_RANGE = 18.0          # world units from the anchor counted as "at"
    HOLD_CHASE = 45.0          # a held-for monster this near is gone after
    HOLD_SEC = 240.0           # default patience of a hold stage

    def _hold_anchor(self, stage, p):
        """(x, y) of the hold stage's anchor: a loaded object or monster
        of stage.anchor, else its placement in the level; None if unknown."""
        import math
        pts = []
        try:
            if stage.anchor_is_monster:
                from .memory.d2r import UNIT_MONSTER
                pts = [(u.x, u.y) for u in self.d2r.units((UNIT_MONSTER,),
                                                         with_stats=False)
                       if u.cls in stage.anchor]
            else:
                pts = [(o.x, o.y) for o in self.mem_objects.find(stage.anchor)]
        except Exception as exc:
            logger.debug("hold anchor not read: %s", exc)
        if not pts and not stage.anchor_is_monster:
            goal_fn = getattr(self.mem_nav, "preset_goal", None)
            pr = goal_fn(stage.anchor, why=f"{stage.note} (anchor)") \
                if callable(goal_fn) else None
            if pr is not None:
                pts = [(pr.x, pr.y)]
        if not pts:
            return None
        return min(pts, key=lambda q: math.hypot(q[0] - p.x, q[1] - p.y))

    def _quest_hold(self, quest, stage, p) -> bool:
        """Kind "hold": go to the anchor (Baal on his throne, the altar, the
        seal) and stay there; a held-for monster in sight is walked at (the
        fight takes over in range); otherwise wait. After stage.hold_sec the
        stage is given up for this game. True while holding."""
        import math
        nav = self.mem_nav
        game = getattr(nav, "_game", None)
        key = (game, quest, stage.name)
        starts = self.__dict__.setdefault("_hold_since", {})
        off = self.__dict__.setdefault("_hold_off", set())
        if key in off:
            return False
        now = time.monotonic()
        t0 = starts.setdefault(key, now)
        limit = stage.hold_sec or self.HOLD_SEC
        if now - t0 > limit:
            off.add(key)
            self._hold_gave_up(quest, stage, limit)
            return False
        try:
            alive = [u for u in self.d2r.hostiles(max_dist=self.HOLD_CHASE)
                     if u.cls in stage.hold]
        except Exception:
            alive = []
        if alive:
            b = min(alive, key=lambda u: math.hypot(u.x - p.x, u.y - p.y))
            if math.hypot(b.x - p.x, b.y - p.y) > 12.0:
                nav.move_toward((b.x, b.y), why=f"quest: {stage.note}")
            else:
                time.sleep(0.2)      # in range: the fight loop takes it
            return True
        at = self._hold_anchor(stage, p)
        if at is None:
            # not loaded yet: the level is explored until it is
            return self._quest_seek_center(quest, stage, p) \
                if stage.seek == "center" else False
        d = math.hypot(at[0] - p.x, at[1] - p.y)
        if d > self.HOLD_RANGE:
            move = getattr(nav, "move_far", nav.move_toward) \
                if d > 60 else nav.move_toward
            res = move(at, why=f"quest: {stage.note}")
            return bool(getattr(res, "moved", False)) or d < 60
        said = self.__dict__.setdefault("_hold_said", set())
        if key not in said:
            said.add(key)
            logger.info("QUEST: %s -- %s: holding here (up to %.0f s)",
                        quest, stage.note, limit)
        time.sleep(0.4)
        return True

    def _hold_gave_up(self, quest, stage, limit) -> None:
        """A hold stage waited `limit` seconds without the stage moving on."""
        qw = self.__dict__.get("_qworld") or {}
        if stage.name == "wake":
            # the Ancients never came out: call them again
            qw.get("opened", set()).difference_update(stage.anchor)
            logger.warning("QUEST: %s -- %s: nothing after %.0f s; clicking "
                           "the altar again", quest, stage.note, limit)
            self.__dict__.get("_hold_off", set()).discard(
                (getattr(self.mem_nav, "_game", None), quest, stage.name))
            self.__dict__.get("_hold_since", {}).pop(
                (getattr(self.mem_nav, "_game", None), quest, stage.name),
                None)
            return
        if len(stage.hold) == 1:
            # a seal boss never seen: killed out of sight or never called;
            # go on with the next seal rather than wait here all game
            qw.setdefault("dead", set()).update(stage.hold)
            logger.warning("QUEST: %s -- %s: not seen in %.0f s; going on",
                           quest, stage.note, limit)
            return
        cp = self._char_progress
        cp.failed[cp.key(quest)] = cp.failed.get(cp.key(quest), 0) + 1
        cp.save(self._progress_path)
        logger.warning("QUEST: %s -- %s: still going after %.0f s; exploring "
                       "instead this game (failure %d/3)", quest, stage.note,
                       limit, cp.failed[cp.key(quest)])

    def _close_quest_text(self) -> None:
        """Close a quest text box (the altar's, Anya's) the safe way: Esc
        only when the game shows a menu up, then Space for panels."""
        town = getattr(self, "mem_town", None)
        if town is None:
            return
        try:
            time.sleep(0.6)
            town._dismiss_blockers()
        except Exception as exc:
            logger.debug("closing the quest text failed: %s", exc)

    CALL_WAIT = 6.0            # seconds for the Ancients to appear

    def _quest_call(self, quest, stage, o, tries) -> bool:
        """An object that calls monsters (the Altar of the Heavens): click
        it, close the text box it opens, and count it used once one of
        stage.hold is alive -- its mode may not change."""
        objs = self.mem_objects
        for up in objs.QUEST_CLICK_UPS:
            changed = objs.operate_once(o, up, wait=1.5)
            self._close_quest_text()
            end = time.monotonic() + self.CALL_WAIT
            while time.monotonic() < end:
                try:
                    if any(u.cls in stage.hold
                           for u in self.d2r.hostiles(max_dist=120.0)):
                        changed = True
                        break
                except Exception:
                    break
                if changed:
                    break
                time.sleep(0.3)
            if changed:
                qw = self.__dict__.get("_qworld")
                if qw is not None and "opened" in qw:
                    qw["opened"].add(o.cls)
                logger.info("QUEST: %s -- %s: done, waiting for them",
                            quest, stage.note)
                self._plan_objective()
                return True
        tries[1][o.id] = tries[1].get(o.id, 0) + 1
        logger.warning("QUEST: %s -- %s: nothing came (%d/%d)", quest,
                       stage.note, tries[1][o.id], self.QUEST_OBJECT_TRIES)
        return True

    def _quest_why(self, quest, stage, why: str) -> None:
        """Say once (per game, quest and stage) why the quest step left
        the work to the explorer. 2026-12-19 19:58-19:59 ET, Travincal:
        with Khalim's Will made, the bot swept rooms for a minute and a
        half and never went to the Compelling Orb -- placed in memory at
        5456,1171 -- and nothing in the log said why."""
        key = (getattr(getattr(self, "mem_nav", None), "_game", None), quest,
               getattr(stage, "name", None), why)
        said = self.__dict__.setdefault("_quest_why_said", set())
        if key in said:
            return
        said.add(key)
        logger.info("QUEST: %s%s -- %s", quest,
                    f" ({stage.name})" if stage is not None else "", why)

    def _quest_locate(self, quest, stage, p) -> bool:
        """The stage's object is not loaded: find it from memory. Its
        placement in the level first; then the stage's hint (the middle of
        the level -- a suggestion only); then the level's branch ends. False:
        nothing to go on, keep exploring."""
        import math
        nav = self.mem_nav
        placed = None
        goal_fn = getattr(nav, "preset_goal", None)
        if callable(goal_fn):
            placed = goal_fn(tuple(getattr(stage, "preset", ()) or ())
                             + tuple(stage.objects),
                             why=f"{quest}: {stage.note}")
        if placed is not None:
            if math.hypot(placed.x - p.x, placed.y - p.y) > 8.0:
                move = getattr(nav, "move_far", nav.move_toward)
                res = move((placed.x, placed.y),
                           why=f"quest: {stage.note} (placed in memory)")
                return bool(getattr(res, "moved", False))
            return False                 # there: it loads, or it is gone
        if stage.seek == "center" and self._quest_seek_center(quest, stage,
                                                              p):
            return True
        ends_fn = getattr(nav, "seek_dead_ends", None)
        if callable(ends_fn):
            res = ends_fn(f"{quest}: {stage.note}", stage.objects)
            if res is not None and getattr(res, "moved", False):
                return True
        return False                     # keep exploring the level

    def _quest_seek_center(self, quest, stage, p) -> bool:
        """Head for the middle of the stage's level until the object comes
        into memory; once there without it, ordinary exploring takes over."""
        import math
        nav = self.mem_nav
        key = (getattr(nav, "_game", None), stage.area)
        done = getattr(self, "_centred", set())
        self._centred = done
        if key in done:
            return False
        try:
            lvl = nav.maps.level_addr()
            rect = nav.maps.level_rect(lvl) if lvl else None
        except Exception:
            rect = None
        if rect is None:
            return False
        x, y, w, h = rect
        cx, cy = x + w / 2.0, y + h / 2.0
        if math.hypot(cx - p.x, cy - p.y) < 15:
            done.add(key)
            logger.info("QUEST: %s -- middle of the level reached, %s not "
                        "seen yet: exploring", quest, stage.note)
            return False
        res = nav.move_toward((cx, cy), why=f"quest: {stage.note}")
        if not getattr(res, "moved", False):
            fails = getattr(self, "_centre_fails", 0) + 1
            self._centre_fails = fails
            if fails >= 8:
                self._centre_fails = 0
                done.add(key)
                logger.info("QUEST: %s -- cannot walk to the middle of the "
                            "level: exploring instead", quest)
            return False
        self._centre_fails = 0
        return True

    QUEST_NEAR_SEC = 0.5

    def _quest_near(self) -> bool:
        """Called from fights (quest_runner): a quest object of the current
        stage within reach gets clicked even with monsters about. User
        20:23: in Tristram the bot "walked right past the cage" -- the
        quest step only ran when no monster was in range, and Tristram is
        never empty. True when it used one."""
        import math
        now = time.monotonic()
        if now - getattr(self, "_quest_near_at", 0.0) < self.QUEST_NEAR_SEC:
            return False
        self._quest_near_at = now
        obj = getattr(self, "objective", None)
        from .quests import SCRIPTS
        if obj is None or obj.kind not in ("quest", "boss") \
                or obj.quest not in SCRIPTS:
            return False
        nav = getattr(self, "mem_nav", None)
        objs = getattr(self, "mem_objects", None)
        if nav is None or objs is None or self.d2r is None:
            return False
        if (self.state_data.hp_pct or 100.0) < 40.0:
            return False
        stage = self._quest_stage(obj.quest)
        if stage is None or stage.kind != "object" or stage.portal:
            return False
        if stage.wield or stage.insert or stage.dismiss:
            # needs the full step (an item in hand or in the object's slot,
            # a text box to close): 2026-12-19 20:08:09-20:08:19 ET this
            # path clicked the Compelling Orb 9 times without Khalim's Will
            # in hand -- nothing happened; the quest step then took the
            # Will in hand and broke it with the first click
            return False
        if nav.area() != stage.area:
            return False
        p = self.d2r.player()
        if p is None:
            return False
        from .memory.d2r_objects import CLICK_RANGE
        near = [o for o in objs.find(stage.objects) if o.mode == 0
                and math.hypot(o.x - p.x, o.y - p.y) <= CLICK_RANGE]
        if not near:
            return False
        o = near[0]
        logger.info("QUEST: %s -- %s within reach during the fight: using "
                    "it", obj.quest, stage.note)
        for up in (22, 55, 95):
            if objs.operate_once(o, up, wait=1.0):
                self._quest_used(obj.quest, stage, o)
                return True
        return False

    def _quest_used(self, quest, stage, o) -> None:
        logger.info("QUEST: %s -- object %d used (%s)", quest, o.cls,
                    stage.note)
        if stage.name == "gibbet":
            cp = self._char_progress
            cp.mark_step(quest, "gibbet")
            cp.save(self._progress_path)
            logger.info("QUEST: %s -- Cain is free; Akara has the reward",
                        quest)

    def _quest_loot(self) -> None:
        loot = getattr(self, "mem_loot", None)
        if loot is None:
            return
        try:
            picked = loot.sweep(budget_sec=10.0)
            self._quest_inv = None
            logger.info("QUEST: picked up %d item(s) after the click", picked)
        except Exception as exc:
            logger.warning("QUEST: loot after the click failed: %s", exc)

    def _quest_all_used(self, quest, stage, mine, tries) -> bool:
        """Every object of the stage has been used (or given up)."""
        if stage.loot:
            # the tree was used but the scroll is not in the bag: go back
            # to the tree (the scroll lies next to it; _quest_pick takes it
            # from there), look once more, then count a failure
            import math
            p = self.d2r.player()
            o = mine[0]
            if p is not None and math.hypot(o.x - p.x, o.y - p.y) > 8.0:
                res = self.mem_nav.move_toward(
                    (o.x, o.y), why=f"quest: back to {stage.note}")
                if getattr(res, "moved", False):
                    return True
            n = tries[2].get(stage.name, 0) + 1
            tries[2][stage.name] = n
            if n <= 2:
                self._quest_loot()
                return True
            if n == 3:
                cp = self._char_progress
                if self._quest_done_in_memory(quest):
                    return False
                cp.failed[cp.key(quest)] = cp.failed.get(cp.key(quest), 0) + 1
                cp.save(self._progress_path)
                logger.warning("QUEST: %s -- %s used but nothing to pick up "
                               "(already done in an earlier game?); counting "
                               "a failure (%d/3)", quest, stage.note,
                               cp.failed[cp.key(quest)])
            return False
        if stage.portal:
            # all stones touched: the portal should open; wait for it
            n = tries[2].get(stage.name, 0) + 1
            tries[2][stage.name] = n
            if n % 10 == 0:
                logger.info("QUEST: %s -- all %d stones touched, no portal "
                            "yet (%d)", quest, len(mine), n // 10)
            if n >= 10 * self.STONE_ROUNDS:
                tries[1].clear()         # touch them all again
                tries[2][stage.name] = 0
                cp = self._char_progress
                cp.failed[cp.key(quest)] = cp.failed.get(cp.key(quest), 0) + 1
                cp.save(self._progress_path)
                logger.warning("QUEST: %s -- the stones gave no portal; "
                               "counting a failure (%d/3)", quest,
                               cp.failed[cp.key(quest)])
                return False
            time.sleep(0.3)
            return True
        return False

    def _quest_portal(self, quest, stage, portal) -> bool:
        import math
        nav = self.mem_nav
        p = self.d2r.player()
        from .memory.d2r_objects import CLICK_RANGE
        if p is not None and math.hypot(portal.x - p.x,
                                        portal.y - p.y) > CLICK_RANGE:
            nav.move_toward((portal.x, portal.y),
                            why=f"quest: portal to {stage.portal_to}")
            return True
        ok = self.mem_objects.enter(
            portal, lambda: nav.area() == stage.portal_to)
        if ok:
            from .memory.d2r_map import level_name
            logger.info("QUEST: %s -- through the portal to %s", quest,
                        level_name(stage.portal_to))
            if quest == "arcane_sanctuary":
                # the Journal's red portal opens only once the Summoner is
                # dead: his quest is done too. 2026-12-19 13:02 ET the bot
                # went through it, then took the waypoint back to the
                # Arcane Sanctuary to look for him (user: "it used the wp to
                # travel back to the arcane sancuary to keep clearing")
                cp = self._char_progress
                if not cp.is_done("summoner"):
                    cp.mark_claimed("summoner")
                    cp.manual.pop(cp.key("summoner"), None)
                    cp.save(self._progress_path)
                    logger.info("QUEST: summoner -- dead (the Journal's "
                                "portal opens only after he dies): recorded")
            self._quest_inv = None
            self._plan_objective()
        else:
            logger.warning("QUEST: %s -- the portal (mode %s) did not take "
                           "us to %s", quest, getattr(portal, "mode", "?"),
                           stage.portal_to)
        return True

    def _quest_insert(self, quest, stage, o, tries) -> bool:
        """Put stage.insert into object `o` (the Horadric Staff into the
        Orifice) and record the step once the item is gone."""
        from .memory.d2r_cube import place_in_object
        loot = getattr(self, "mem_loot", None)

        def on_ground(item_id) -> bool:
            # a click outside the slot panel would drop it: take it back
            if loot is None:
                return False
            try:
                for g in loot.ground_items():
                    if g.id == item_id:
                        loot.pick_one(g, reason=f"quest item for {quest}")
                        return True
            except Exception as exc:
                logger.debug("ground check failed: %s", exc)
            return False
        ok = place_in_object(self.mem_town, self.mem_objects, o,
                             stage.insert, on_ground=on_ground)
        self._quest_inv = None
        cp = self._char_progress
        if ok:
            cp.mark_step(quest, stage.name)
            cp.save(self._progress_path)
            logger.info("QUEST: %s -- %s", quest, stage.note)
            self._plan_objective()
        else:
            tries[1][o.id] = tries[1].get(o.id, 0) + 1
            logger.warning("QUEST: %s -- %s failed (%d/%d)", quest,
                           stage.note, tries[1][o.id],
                           self.QUEST_OBJECT_TRIES)
        return True

    def _snooze(self, quest: str, sec: float, why: str) -> None:
        """Set a quest aside for `sec` seconds (the planner skips it and
        does the next thing), then it comes back by itself."""
        snoozed = self.__dict__.setdefault("_snoozed", {})
        snoozed[quest] = time.monotonic() + sec
        logger.info("QUEST: %s -- %s; set aside, asking again in %.0f s or "
                    "later", quest, why, sec)

    def _snoozed_now(self) -> set:
        now = time.monotonic()
        return {q for q, t in self.__dict__.get("_snoozed", {}).items()
                if t > now}

    def _quest_errand(self, quest: str, stage=None) -> bool:
        """In town: the stage's talk or cube transmute."""
        stage = stage or self._quest_stage(quest)
        if stage is not None and stage.kind == "cube":
            return self._quest_cube(quest, stage)
        if stage is not None and stage.kind == "use":
            return self._quest_use(quest, stage)
        return self._quest_talk(quest, stage)

    def _quest_memory_state(self, quest: str):
        """The game's own quest log for `quest`, read from memory: "done",
        "waiting" (the reward is still to be collected), "not done", or
        None when the log cannot be read. The primary source for whether
        a quest is finished; the scripts only say which step would finish
        it (d2r_quests.QUEST_LIVE_RVA, 2026-12-19)."""
        from .memory.d2r_quests import QUEST_WORD
        if quest not in QUEST_WORD:
            return None
        cp = getattr(self, "_char_progress", None)
        diff = getattr(cp, "difficulty", 0) or 0
        log = self._mem_quest_log(diff)
        if log is None:
            return None
        if log.done(quest):
            return "done"
        if log.reward_waiting(quest):
            return "waiting"
        return "not done"

    def _quest_record_done(self, quest: str, nxt) -> None:
        """Record a finished step of a scripted quest. When the game's
        quest log (memory) can be read it decides: claimed only if the
        game says done, done (not claimed) if the reward is still waiting.
        Without the log, a script with no step left is the fallback."""
        cp = self._char_progress
        mem = self._quest_memory_state(quest)
        if mem == "done" or (mem is None and nxt is None):
            cp.mark_claimed(quest)
        elif mem == "waiting":
            cp.mark_done(quest)
        elif mem == "not done" and nxt is None:
            logger.warning("QUEST: %s -- the script has no step left, but "
                           "the game's quest log (memory) says not done",
                           quest)

    def _quest_use(self, quest: str, stage) -> bool:
        """Right-click stage.item in the bag (the Scroll of Resistance) and
        record the step once it is gone."""
        from .memory.d2r_cube import use_item
        town = getattr(self, "mem_town", None)
        ok = False
        if town is not None:
            try:
                ok = use_item(town, stage.item)
            except Exception as exc:
                logger.error("QUEST: %s -- using %s failed: %s", quest,
                             stage.item, exc)
        self._quest_inv = None
        cp = self._char_progress
        if ok:
            cp.mark_step(quest, "reward")
            self._quest_record_done(quest, self._quest_stage(quest))
            logger.info("QUEST: %s -- %s", quest, stage.note)
        else:
            cp.failed[cp.key(quest)] = cp.failed.get(cp.key(quest), 0) + 1
            logger.warning("QUEST: %s -- could not %s (failure %d/3)", quest,
                           stage.note, cp.failed[cp.key(quest)])
        cp.save(self._progress_path)
        return ok

    def _quest_cube(self, quest: str, stage) -> bool:
        """In town: transmute the stage's recipe at the stash's cube
        section, and record the step once the item exists."""
        from .cube_recipes import CubeSettings
        from .memory.d2r_cube import run_recipes
        cube = getattr(self, "mem_cube", None)
        cp = self._char_progress
        made = False
        if cube is not None:
            s = CubeSettings.of(self.cfg)
            s.quest_recipes = True           # the campaign needs these
            try:
                run_recipes(cube, s, names={stage.recipe})
            except Exception as exc:
                logger.error("QUEST: %s -- cube failed: %s", quest, exc)
            self._quest_inv = None
            made = stage.item in self._quest_facts(quest).codes
        if made:
            cp.mark_step(quest, stage.name)
            logger.info("QUEST: %s -- %s made in the cube", quest,
                        stage.item)
        else:
            cp.failed[cp.key(quest)] = cp.failed.get(cp.key(quest), 0) + 1
            logger.warning("QUEST: %s -- %s not made (%s); counting a "
                           "failure (%d/3)", quest, stage.item,
                           "no cube reader" if cube is None
                           else "see the CUBE lines",
                           cp.failed[cp.key(quest)])
        cp.save(self._progress_path)
        return made

    def _quest_talk(self, quest: str, stage=None) -> bool:
        """In town: talk to the stage's NPC and record what it did."""
        from .quests import talk_result
        town = getattr(self, "mem_town", None)
        stage = stage or self._quest_stage(quest)
        if town is None or stage is None or stage.kind != "talk":
            return False
        before = self._quest_facts(quest)
        ok = town.talk(stage.npc)
        time.sleep(0.5)
        self._quest_inv = None
        after = self._quest_facts(quest)
        step, what = talk_result(quest, stage, before, after)
        cp = self._char_progress
        from .quests import WAIT
        if ok and step == WAIT:
            # not ready yet (Alkor brewing): no failure, back later
            self._snooze(quest, stage.retry_sec or 120.0, what)
            return ok
        if ok and step:
            cp.mark_step(quest, step)
            nxt = self._quest_stage(quest)
            # the game's quest log (memory) is primary; a script with no
            # step left is the fallback without it. (Anya's Malah step is
            # no longer the last one -- the talk to Anya is, 2026-12-20.)
            self._quest_record_done(quest, nxt)
            logger.info("QUEST: %s -- %s", quest, what)
            if nxt is not None and getattr(nxt, "retry_sec", 0.0) > 0:
                # the next answer takes time (Alkor has the bird now)
                self._snooze(quest, nxt.retry_sec,
                             f"{nxt.note} -- not right away")
        else:
            tries = cp.quest_steps(quest)
            tag = f"{stage.name}_try"
            if tag in tries and stage.name == "akara" and ok:
                # twice: the game may keep the scroll's code; trust the talk
                cp.mark_step(quest, "akara")
                logger.warning("QUEST: %s -- %s after two talks; going to "
                               "the stones anyway", quest, what)
            elif tag in tries:
                cp.failed[cp.key(quest)] = cp.failed.get(cp.key(quest), 0) + 1
                logger.warning("QUEST: %s -- talking to %s failed again (%s); "
                               "counting a failure (%d/3)", quest, stage.npc,
                               what if ok else "could not talk",
                               cp.failed[cp.key(quest)])
            else:
                cp.mark_step(quest, tag)
                logger.warning("QUEST: %s -- talked to %s: %s", quest,
                               stage.npc, what if ok else "could not talk")
        cp.save(self._progress_path)
        return ok

    def _gate_stall_pause(self, area, why: str) -> None:
        """The boss gate refused the area after its town trips again and
        again: pause with the reason instead of skipping run after run
        (2026-12-20: 206 skipped runs, 'no room for the drop')."""
        if self._pause_flag.is_set():
            return
        logger.error("BOSS GATE: %s -- pausing (press [%s] to resume)",
                     why, self.cfg.keys.pause.upper())
        self.pause()

    def _boss_check(self, obj=None) -> bool:
        """True once the boss of the current quest objective is dead (and
        the quest is then marked done). Called by the explore loop every
        move and by the planner."""
        obj = obj or getattr(self, "objective", None)
        watch = getattr(self, "boss_watch", None)
        if obj is None or watch is None or not getattr(obj, "quest", None):
            return False
        from .memory.d2r_bosses import QUEST_BOSSES
        if obj.quest not in QUEST_BOSSES:
            return False
        nav = getattr(self, "mem_nav", None)
        try:
            area = nav.area() if nav is not None else None
        except Exception:
            area = None
        if watch.check(obj.quest, area) != "dead":
            return False
        cp = getattr(self, "_char_progress", None)
        if cp is not None and not cp.is_done(obj.quest):
            cp.mark_done(obj.quest)
            cp.save(self._progress_path)
            logger.info("QUEST: %s done -- %s is dead", obj.quest,
                        QUEST_BOSSES[obj.quest].name)
        if obj.quest in self.AFTER_BOSS_TALK \
                and area == QUEST_BOSSES[obj.quest].area:
            self._after_boss_talk(obj.quest, nav)
        return True

    # who to talk to where the boss died, once per game: Tyrael in
    # Duriel's Lair (best effort -- the quest reward is Jerhyn's); Izual's
    # spirit (the Fallen Angel is finished by talking to him, then Tyrael
    # gives the 2 skill points -- user 2026-12-14: the bot did not)
    AFTER_BOSS_TALK = {"duriel": "tyrael_lair", "izual": "izual_ghost"}

    AFTER_BOSS_WALK_SEC = 45.0     # to the NPC's placement, then talk
    AFTER_BOSS_NEAR = 6.0

    def _after_boss_talk(self, quest, nav) -> None:
        """Walk to the NPC (its unit, else its placement in the level) and
        talk. Recorded per game only when the talk worked: 2026-12-19 14:01
        ET Tyrael stood 80 away in his chamber, not loaded; the talk found
        no one, the step was marked done and the Seven Tombs stayed open in
        the game's quest log (Duriel 0x0024, not done; user: "after killing
        duriel there is a missed step in talking to tyrael"). Without the
        mark the next visit to the lair tries again."""
        game = getattr(nav, "_game", None)
        done = getattr(self, "_after_boss_talked", set())
        self._after_boss_talked = done
        if (game, quest) in done:
            return
        town = getattr(self, "mem_town", None)
        if town is None:
            return
        npc = self.AFTER_BOSS_TALK[quest]
        try:
            classes = set(town._npc_classes(npc))
        except Exception:
            classes = set()
        reached = self._walk_to_npc(nav, classes, f"quest: {quest} -- {npc}") \
            if classes else True
        try:
            ok = bool(reached) and town.talk(npc)
        except Exception as exc:
            ok = False
            logger.debug("after-boss talk failed: %s", exc)
        if ok:
            done.add((game, quest))
        logger.info("QUEST: %s -- talked to %s: %s", quest, npc,
                    "yes" if ok else "could not reach or talk (trying again "
                    "next time in the level)")

    def _walk_to_npc(self, nav, classes, why: str) -> bool:
        """Toward the nearest monster unit of `classes`, or its placement
        when it is not loaded yet, until within AFTER_BOSS_NEAR. False when
        it is not placed, or no step gets closer for a while."""
        import math
        from .memory.d2r import UNIT_MONSTER
        reader = getattr(self, "d2r", None)
        town = getattr(self, "mem_town", None)
        if reader is None or nav is None:
            return False
        end = time.monotonic() + self.AFTER_BOSS_WALK_SEC
        best, stalls = None, 0
        while time.monotonic() < end:
            if town is not None and town.interrupted():
                return False
            p = reader.player()
            if p is None:
                return False
            try:
                units = [u for u in reader.units((UNIT_MONSTER,),
                                                 with_stats=False)
                         if u.cls in classes]
            except Exception:
                units = []
            if units:
                u = min(units, key=lambda u: math.hypot(u.x - p.x, u.y - p.y))
                goal = (u.x, u.y)
            else:
                pr = nav.preset_goal(classes, ptype=1, why=why) \
                    if hasattr(nav, "preset_goal") else None
                if pr is None:
                    return False
                goal = (pr.x, pr.y)
            d = math.hypot(goal[0] - p.x, goal[1] - p.y)
            if units and d <= self.AFTER_BOSS_NEAR:
                return True
            if best is None or d < best - 1.0:
                best, stalls = d, 0
            else:
                stalls += 1
                if stalls >= 12:
                    return False
            move = getattr(nav, "move_far", nav.move_toward)
            move(goal, why=why)
        return False

    def _boss_missing(self, obj, nav) -> bool:
        """The boss's level is swept but the boss was not seen dead: sweep
        it again (she may have been behind the bot), and after BOSS_SWEEPS
        sweeps count a failure (the planner gives up after 3)."""
        from .memory.d2r_bosses import QUEST_BOSSES
        spec = QUEST_BOSSES.get(obj.quest)
        if spec is None:
            return False
        try:
            here = nav.area()
        except Exception:
            here = None
        if here != spec.area:
            # only a sweep of the boss's own level counts
            nav.cleared.discard(obj.area)
            return True
        sweeps = getattr(self, "_boss_sweeps", {})
        self._boss_sweeps = sweeps
        n = sweeps.get(obj.quest, 0) + 1
        nav.cleared.discard(obj.area)
        nav.visited[obj.area] = set()
        if n < self.BOSS_SWEEPS:
            sweeps[obj.quest] = n
            seen = self.boss_watch.status().get(obj.quest, {}) \
                if getattr(self, "boss_watch", None) else {}
            from .memory.d2r_map import level_name
            logger.warning("QUEST: %s swept but %s is not dead (%s) -- "
                           "sweeping it again (%d/%d)",
                           level_name(spec.area), spec.name,
                           "seen alive" if seen.get("alive") else "not seen",
                           n, self.BOSS_SWEEPS)
            return True
        sweeps[obj.quest] = 0
        cp = self._char_progress
        cp.failed[cp.key(obj.quest)] = cp.failed.get(cp.key(obj.quest), 0) + 1
        cp.save(self._progress_path)
        logger.warning("QUEST: %s -- %s never seen dead after %d sweeps; "
                       "counting a failure (%d/3)", obj.quest, spec.name,
                       self.BOSS_SWEEPS, cp.failed[cp.key(obj.quest)])
        return True

    # ---- who is this character (bot/build_id.py) --------------------
    character = None
    _char_key = None
    GEAR_HANDS_OFF_LEVEL = 60

    def _identify_character(self, why: str = "start") -> None:
        """Class and build from memory: hard points, stats, level. Logged
        and saved to logs/character.json; re-run when the character or its
        level changes."""
        reader = getattr(self, "d2r", None)
        if reader is None:
            return
        try:
            p = reader.player()
            skills = reader.skill_info()
            if p is None:
                return
            if skills is None:
                logger.warning("Character check: the skill list could not "
                               "be read")
                self._unknown_character()
                return
            from .build_id import identify
            prof = identify(p.cls, int(p.stats.get(12, 0) or 0), skills,
                            dict(p.stats), reader.player_name(),
                            force_class=getattr(self.cfg, "class_override",
                                                "auto"),
                            force_build=getattr(self.cfg, "build_override",
                                                "auto"))
        except Exception as exc:
            logger.warning("Character check failed: %s", exc)
            self._unknown_character()
            return
        old = self.character
        self.character = prof
        self._sync_cast_timing()
        if getattr(self, "combat", None) is not None:
            self.combat.character = prof
            try:
                from .playbook import playstyle
                self.combat.playstyle = playstyle(prof.build)
            except Exception:
                self.combat.playstyle = {}
        if getattr(self, "progression", None) is not None:
            try:
                self._follow_build(prof)
            except Exception as exc:
                logger.debug("skill plan switch failed: %s", exc)
        self._char_key = (prof.name, prof.class_id, prof.level)
        if old is not None and old.build == prof.build \
                and old.name == prof.name and why == "level":
            logger.info("CHARACTER: level %d, still %s", prof.level,
                        prof.build_name)
        else:
            logger.info("Character check (%s):", why)
            for line in prof.summary():
                logger.info(line)
            if prof.name:
                logger.info("PRIMARY CHARACTER: '%s' -- used for auto-rejoin "
                            "until the control panel is restarted",
                            prof.name)
            if prof.overridden:
                from .build_id import CLASSES as _CL
                logger.info("CHARACTER: %s override from the Setup tab -- "
                            "detected %s, playing as %s", prof.overridden,
                            _CL.get(prof.detected_class, "?"),
                            prof.build_name)
            if prof.support == "not yet":
                logger.info("CHARACTER: %s (%s) -- combat uses F-key "
                            "skills / basic attacks",
                            prof.build_name, prof.kind)
            elif prof.class_id != 1:
                logger.info("CHARACTER: playing %s (%s) -- auto skill "
                            "binding active",
                            prof.build_name, prof.kind)
        if why != "level":
            try:
                self._progress()
            except Exception as exc:
                logger.debug("progress load on character check failed: %s", exc)
        # gear: the bot only manages a character it is levelling itself
        town = getattr(self, "mem_town", None)
        if town is not None:
            from .build_id import SPECS
            cls_lower = prof.class_name.lower()
            if prof.class_id is not None:
                town.prof.char_class = cls_lower
                if cls_lower not in town.prof.keep.my_classes:
                    town.prof.keep.my_classes.append(cls_lower)
            ms = set()
            if prof.attack is not None:
                ms.add(prof.attack)
            if prof.secondary is not None:
                ms.add(prof.secondary)
            spec = SPECS.get(prof.build)
            if spec is not None:
                ms.update(spec.signature)
                ms.update(spec.secondary)
            ms.update(s.id for s in prof.skills
                      if s.cls == prof.class_id and s.hard > 0)
            if ms:
                town.prof.main_skills = ms
            town.prof.archetype = (
                "melee" if prof.kind == "melee"
                else "hybrid" if (prof.class_id in (0, 3, 5, 6, 7)
                                  and prof.kind != "ranged")
                else "auto"
            )
            why_off = (
                f"level {prof.level} (60+): endgame gear is yours"
                if prof.level >= self.GEAR_HANDS_OFF_LEVEL else None)
            if why_off != town.hands_off:
                town.hands_off = why_off
                if why_off:
                    logger.warning("GEAR: hands off -- %s. The bot will not "
                                   "sell, drop, equip or buy gear (it only "
                                   "stashes what it keeps); potions, "
                                   "scrolls and repair only.", why_off)
                else:
                    logger.info("GEAR: managed by the bot (its own "
                                "levelling character)")
            if why_off:
                self._gear_advisor(town, prof)
        try:
            import json
            os.makedirs("logs", exist_ok=True)
            with open(os.path.join("logs", "character.json"), "w",
                      encoding="utf-8") as f:
                json.dump(prof.as_dict(), f, indent=1)
        except Exception as exc:
            logger.debug("character.json not written: %s", exc)
        try:
            self._sync_ingame_difficulty()
        except Exception:
            pass

    def quest_list(self):
        """For the Setup tab: (key, act, title, done, can_do, failed) in the
        game's order. Reads no game memory."""
        from .planner import Progression, quest_title
        if getattr(self, "_progression", None) is None:
            self._progression = Progression.load("progression.json")
        cp = self._progress()
        return [(q.key, q.act, quest_title(q.key), cp.is_done(q.key),
                 q.key in self.QUESTS_POSSIBLE,
                 cp.failed.get(cp.key(q.key), 0))
                for q in self._progression.quests]

    QUEST_LOG_STEADY_SEC = 2.0

    def _quest_log_steady(self, done, waiting) -> bool:
        """True when this quest log is the same as one read at least
        QUEST_LOG_STEADY_SEC ago, with no other in between: only then may it
        take quests off the record. One read at 10:43:39 MT (during a
        death; "not readable" a second before and after) un-marked quests
        that were done."""
        sig = (frozenset(done), frozenset(waiting))
        now = time.monotonic()
        prev = getattr(self, "_quest_log_seen", None)
        if prev is None or prev[0] != sig:
            self._quest_log_seen = (sig, now)
            return False
        return now - prev[1] >= self.QUEST_LOG_STEADY_SEC

    def set_quest_done(self, quest: str, done: bool) -> None:
        """Setup tab: the user marks a quest done or not done."""
        from .planner import quest_title
        cp = self._progress()
        cp.set_done(quest, done)          # also kept as the user's mark
        cp.save(self._progress_path)
        logger.info("QUEST: %s marked %s on the Setup tab", quest_title(quest),
                    "done" if done else "NOT done")
        self._last_objective = None

    def choose_quest(self, quest: str) -> None:
        """Setup tab: the quest to do next (questing). A pick gets a fresh
        start: its failure count is cleared."""
        from .planner import quest_title
        self.cfg.quest_choice = quest or "auto"
        if quest and quest != "auto":
            cp = self._progress()
            cp.failed.pop(cp.key(quest), None)
            cp.save(self._progress_path)
            logger.info("QUEST: next quest chosen on the Setup tab: %s",
                        quest_title(quest))
        self._last_objective = None

    def reidentify(self) -> None:
        """Setup tab changed an override: check the character again (in a
        worker thread -- it reads memory)."""
        self._char_key = None
        binder = getattr(self, "skill_binder", None)
        if binder is not None:
            binder.done_for = None

        def work():
            try:
                self._char_check()
            except Exception as exc:
                logger.warning("Character check failed: %s", exc)
        threading.Thread(target=work, daemon=True).start()

    def _gear_advisor(self, town, prof) -> None:
        """Hands off (level 60+): the bot will not touch the gear, but says
        once per game what better gear the character already owns (bag or
        stash) -- read-only, so it fits the hands-off rule (2026-12-20:
        level 68 in a normal Great Helm and Splint Mail with uniques and
        sets in stash page 4)."""
        reader = getattr(self, "d2r", None)
        if reader is None or town is None or prof is None:
            return
        nav = getattr(self, "mem_nav", None)
        game = getattr(nav, "_game", None)
        if game is None or getattr(self, "_advisor_game", None) == game:
            return
        self._advisor_game = game
        try:
            from .memory.d2r_items import Inventory
            from .gear import plan_gear, potential_score
            inv = Inventory.read(reader)
            if inv is None:
                return
            plan = plan_gear(inv, town.prof or prof, where="town")
            tips = []
            for d in plan.equip:
                cur = d.replaces
                now = potential_score(cur, town.prof or prof) \
                    if cur is not None else 0.0
                then = potential_score(d.item, town.prof or prof)
                tips.append(f"{d.item.describe()} in the {d.item.location} "
                            f"for {d.slot}: {then:.0f} vs {now:.0f}")
            if tips:
                logger.info("GEAR ADVISOR (hands off -- nothing is changed, "
                            "yours to equip): %s", "; ".join(tips))
        except Exception as exc:
            logger.debug("gear advisor failed: %s", exc)

    def _loot_found(self, item, reason: str) -> None:
        """MemLoot picked something up: record it if it is worth showing."""
        from .valuables import why_valuable
        from .memory.d2r_items import item_info
        try:
            code = item_info(item.cls).code
        except Exception:
            return
        if reason != "in the bag":
            # the loot sweep's confirmed pickups: the bag watch checks each
            # new bag item against this to say where it came from (see
            # _note_bag_new)
            uid = getattr(item, "id", None)
            if uid is not None:
                picks = self.__dict__.setdefault("_sweep_picks", {})
                now = time.monotonic()
                for i in [i for i, v in picks.items() if now - v[0] > 120.0]:
                    picks.pop(i, None)
                picks[uid] = (now, reason)
        prof = self.character
        level = prof.level if prof else int(self.cfg.character_level or 1)
        sockets = int(item.stats.get(194, 0) or 0)
        why = why_valuable(code, item.quality, item.kind, level, sockets,
                           bool(getattr(item, "ethereal", False)))
        if not why:
            return
        # the bag watch reports the same pickup a moment later (same unit
        # id): record each item once
        seen = self.__dict__.setdefault("_valuable_ids", {})
        now = time.monotonic()
        if len(seen) > 200:
            for i in [i for i, t in seen.items() if now - t > 120.0]:
                seen.pop(i, None)
        uid = getattr(item, "id", None)
        if uid is not None and uid in seen:
            return
        if uid is not None:
            seen[uid] = now
        rec = self.valuables.add(code, item.quality, item.kind, level,
                                 self.area_name(), why,
                                 prof.name if prof else "", sockets,
                                 bool(getattr(item, "ethereal", False)))
        logger.info("VALUABLE: %s -- %s (level %d, %s)", rec["item"], why,
                    level, rec["area"])

    def _bag_found(self, it) -> None:
        """An item that newly appeared in the bag while in the field (the
        memory bag watch, bot/valuables.PickupWatch): the bot's pickup or
        the user's own by hand -- the same record as _loot_found."""
        from types import SimpleNamespace
        try:
            kind = it.info.category
        except Exception:
            kind = "misc"
        note = getattr(self, "_note_bag_new", None)
        if callable(note):
            note(it)
        item = SimpleNamespace(cls=it.cls, id=getattr(it, "id", None),
                               quality=it.quality, kind=kind,
                               stats=it.stats or {},
                               ethereal=bool(getattr(it, "ethereal", False)))
        self._loot_found(item, "in the bag")

    def _note_bag_new(self, it) -> None:
        """Say how a new bag item got there: the loot sweep picked it (its
        reason), or nothing in the sweep did -- an accidental click or the
        player's own hand. 2026-12-20: a magic Helm the rule had skipped
        (loot_decisions.jsonl: "skip", "rule") was in the bag, and nothing
        recorded how it got in; this closes that gap. Logged to the bot log
        and appended to the loot decisions file as decision "bag_new"."""
        uid = getattr(it, "id", None)
        now = time.monotonic()
        hit = self.__dict__.get("_sweep_picks", {}).get(uid)
        if hit is not None and now - hit[0] <= 30.0:
            source, why = "loot sweep", hit[1]
            logger.info("[BAG] + %s -- picked up by the loot sweep (%s)",
                        it.describe(), why)
        else:
            source, why = "not the loot sweep", "accidental click or by hand"
            logger.warning("[BAG] + %s -- NOT picked by the loot sweep: "
                           "accidental click or picked by hand", it.describe())
        try:
            import json
            loot = getattr(self, "mem_loot", None)
            path = getattr(loot, "log_path", None) \
                or os.path.join("logs", "loot_decisions.jsonl")
            os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps({
                    "t": time.strftime("%Y-%m-%d %H:%M:%S"),
                    "cls": it.cls, "id": uid, "quality": it.quality,
                    "kind": getattr(it.info, "category", "misc"),
                    "stats": {str(k): v for k, v in (it.stats or {}).items()},
                    "decision": "bag_new", "reason": f"{source}: {why}",
                }) + "\n")
        except Exception as exc:
            logger.debug("bag_new record failed: %s", exc)

    def start_pickup_watch(self) -> bool:
        """Watch the bag in memory for new items whoever picked them up
        (bot/valuables.PickupWatch). Runs while memory is attached, also
        with the bot paused."""
        if getattr(self, "_pickup_watch", None) is not None:
            return True
        try:
            from .valuables import PickupWatch
            self._pickup_watch = PickupWatch(self, self._bag_found)
            self._pickup_watch.start()
            return True
        except Exception as exc:
            logger.warning("Bag pickup watch not started: %s", exc)
            self._pickup_watch = None
            return False

    def area_name(self) -> str:
        """Last area the navigator saw (no memory read: safe for the GUI)."""
        nav = getattr(self, "mem_nav", None)
        a = getattr(nav, "_area", None) if nav is not None else None
        if a is None:
            return "--"
        from .memory.d2r_map import level_name
        return level_name(a)

    def dashboard(self) -> dict:
        """Plain values for the control panel (read without touching the
        game's memory)."""
        prof = self.character
        obj = getattr(self, "objective", None)
        return {
            "name": prof.name if prof else "",
            "class": prof.class_name if prof else "",
            "build": prof.build_name if prof else "",
            "confidence": prof.confidence if prof else 0.0,
            "overridden": prof.overridden if prof else "",
            "support": prof.support if prof else "",
            "level": prof.level if prof else None,
            "area": self.area_name(),
            "objective": obj.describe() if obj is not None else "",
            "priority": getattr(self.cfg, "priority", "auto"),
            "quest_choice": getattr(self.cfg, "quest_choice", "auto"),
            "gear": (getattr(getattr(self, "mem_town", None), "hands_off",
                             None) or "managed by the bot"),
            "merc": self._merc_dash(),
            "user_control": self.is_user_control,
        }

    def _merc_dash(self):
        try:
            st = self.merc_status()
        except Exception:
            st = None
        return st.as_dict() if st is not None else None

    # ---- mercenary (bot/merc.py) --------------------------------------
    _merc_cache = None

    def merc_status(self, max_age: float = 3.0):
        """MercStatus (cached a few seconds: the dashboard polls it)."""
        now = time.monotonic()
        if self._merc_cache and now - self._merc_cache[0] < max_age:
            return self._merc_cache[1]
        town = getattr(self, "mem_town", None)
        st = None
        if town is not None:
            try:
                st = town.merc_status()
            except Exception:
                st = None
        if st is not None:
            self._merc_cache = (now, st)
            if st.present and not st.dead:
                self._merc_alive_at = now
                cp = self._progress()
                if cp.merc.get("cls") != st.cls:
                    cp.merc = {"cls": int(st.cls)}
                    # the free Rogue from Blood Raven has been hired
                    if cp.is_done("blood_raven") and \
                            not cp.is_claimed("blood_raven"):
                        cp.claimed.append(cp.key("blood_raven"))
                    cp.save(self._progress_path)
                    logger.info("MERC: %s", st.summary())
        return st

    def _can_afford_merc_revive(self) -> bool:
        town = getattr(self, "mem_town", None)
        if town is not None and time.monotonic() < getattr(
                town, "_merc_cooldown_until", 0.0):
            return False
        gold = None
        lvl = int(getattr(self.cfg, "character_level", 1) or 1)
        reader = getattr(self, "d2r", None)
        if reader is not None:
            try:
                p = reader.player()
                if p is not None:
                    lvl = int(p.stats.get(12, lvl) or lvl)
                    gold = int(p.stats.get(14, 0) or 0) + int(
                        p.stats.get(15, 0) or 0)
            except Exception:
                gold = None
        if gold is None and town is not None:
            try:
                inv = town.inv()
                if inv is not None:
                    gold = int(inv.gold or 0) + int(
                        getattr(inv, "gold_stash", 0) or 0)
                    lvl = int(inv.level or lvl)
            except Exception:
                pass
        if gold is None:
            return True
        cost_fn = getattr(town, "merc_revive_cost", None) if town else None
        if callable(cost_fn):
            from types import SimpleNamespace
            min_gold = int(cost_fn(SimpleNamespace(level=lvl)))
        else:
            min_gold = max(150, lvl * 45)
        return gold >= min_gold

    def _merc_needed(self) -> bool:
        """In town: we have had a merc, it is missing, and we can afford it."""
        st = self.merc_status(max_age=0.0)      # also remembers a live one
        if not self._progress().merc or not self._can_afford_merc_revive():
            return False
        return st is not None and (not st.present or st.dead)

    def _merc_dead(self) -> bool:
        """In the field: merc missing > 5s and we can afford to resurrect it."""
        st = self.merc_status(max_age=0.0)
        if not self._progress().merc or st is None:
            return False
        if not self._can_afford_merc_revive():
            return False
        now = time.monotonic()
        if st.present and not st.dead:
            return False
        if self._merc_alive_at is None:
            self._merc_alive_at = now
        return now - self._merc_alive_at > 5.0

    _merc_alive_at = None

    def _unknown_character(self) -> None:
        """Build unreadable: leave a high-level character's gear alone."""
        town = getattr(self, "mem_town", None)
        try:
            p = self.d2r.player()
            level = int(p.stats.get(12, 0) or 0) if p else 0
        except Exception:
            level = 0
        if town is not None and level >= self.GEAR_HANDS_OFF_LEVEL:
            town.hands_off = f"level {level} and the build could not be read"
            logger.warning("GEAR: hands off -- %s", town.hands_off)

    def _char_check(self) -> None:
        """Cheap: re-identify when the name, class or level changed."""
        reader = getattr(self, "d2r", None)
        if reader is None:
            return
        try:
            p = reader.player()
            if p is None:
                return
            key = (reader.player_name(), p.cls, int(p.stats.get(12, 0) or 0))
        except Exception:
            return
        if not key[2]:
            return      # no level in memory yet: loading, or a corpse read
        if key == self._char_key:
            return
        why = "start" if self._char_key is None else (
            "level" if key[:2] == self._char_key[:2] else "new character")
        self._identify_character(why)

    def _follow_build(self, prof) -> None:
        """Spend skill points by the guide of the build the character is
        (bot/build_guides.py). A build set on the Setup tab always wins;
        otherwise the plan changes only when the character has points its
        guide never puts there and the detected build's guide holds them
        all."""
        pm = self.progression
        if prof.overridden == "build":
            pm.use_build(prof.build)
            return
        if prof.build == pm.plan_key:
            return
        # Build guides (bot/playbook.py): leave a plan the character does
        # not fit -- it has points the guide never puts there -- for the
        # detected build's guide when that one holds every point.
        from .playbook import off_plan, resolve
        if resolve(prof.build) and resolve(pm.plan_key):
            own = {sk.id: sk.hard for sk in prof.skills
                   if sk.cls == prof.class_id and sk.hard > 0}
            if (off_plan(pm.plan_key, own, prof.level) > 0
                    and off_plan(prof.build, own, prof.level) == 0):
                old = pm.plan_key
                if pm.use_build(prof.build):
                    logger.info("Skill plan: %s -> %s guide (the character "
                                "has points the %s guide never uses)",
                                old, prof.build, old)
            return

    def _spend_guard(self):
        """None when the skill plan may spend points, else the reason."""
        prof = self.character
        if prof is None:
            return None
        if prof.class_id != 1:
            return (f"auto-spend is Sorceress-only until it has been "
                    f"watched on a {prof.class_name} (its guide plan is "
                    f"ready: bot/build_guides.py)")
        from .playbook import caps, off_plan, resolve
        plan_key = getattr(self.progression, "plan_key", None)
        if not resolve(plan_key):
            return f"no build guide for the plan {plan_key!r}"
        if prof.overridden == "build":
            return None        # the user set the build: follow its guide
        own = {sk.id: sk.hard for sk in prof.skills
               if sk.cls == prof.class_id and sk.hard > 0}
        if not off_plan(plan_key, own, prof.level):
            return None
        from .skill_tree import SKILLS
        cap = caps(plan_key, prof.level)
        off = [SKILLS[i].name for i, n in own.items()
               if n > 1 and n > cap.get(i, 0) and i in SKILLS]
        return ("points are already in " + ", ".join(off[:3])
                + f", which the {plan_key} guide never puts there (a build "
                "of its own -- set the build on the Setup tab to follow its "
                "guide anyway)")

    def _difficulty_index(self) -> int:
        qr = self._mem_quests() if hasattr(self, "_mem_quests") else None
        if qr is not None:
            try:
                idx = qr.difficulty()
            except Exception:
                idx = None
            if idx is not None:
                return idx
        return {"normal": 0, "nightmare": 1, "hell": 2}.get(
            str(getattr(self.cfg, "difficulty", "normal")).lower(), 0)

    def _sync_ingame_difficulty(self) -> Optional[str]:
        """Detect normal/nightmare/hell: from the game's memory when it
        reads sane (d2r_quests.QuestReader.difficulty), else from the
        top-right in-game HUD."""
        qr = self._mem_quests()
        if qr is not None:
            try:
                idx = qr.difficulty()
            except Exception:
                idx = None
            if idx is not None:
                detected = ("normal", "nightmare", "hell")[idx]
                self._detected_difficulty = detected
                cur = str(getattr(self.cfg, "difficulty", "normal")).lower()
                if cur != detected:
                    logger.info("DIFFICULTY (memory): %s (was %s)",
                                detected.title(), self.cfg.difficulty)
                    self.cfg.difficulty = detected
                return detected
        reader = getattr(self, "d2r", None)
        capture = getattr(self, "capture", None)
        if reader is None or capture is None:
            return None
        try:
            if reader.player() is None:
                return None
            from .config import ROI
            from .menu_nav import detect_ingame_difficulty
            frame = capture.grab(
                ROI(0, 0, self.cfg.screen_width, self.cfg.screen_height))
            detected = detect_ingame_difficulty(frame)
        except Exception:
            return None
        if detected:
            self._detected_difficulty = detected
            cur = str(getattr(self.cfg, "difficulty", "normal")).lower()
            if cur != detected:
                logger.info("DIFFICULTY (HUD): detected %s (was %s)",
                            detected.title(), self.cfg.difficulty)
                self.cfg.difficulty = detected
        return detected

    def _cain_in_town(self) -> bool:
        if self.d2r is None or getattr(self, "mem_nav", None) is None:
            return False
        try:
            if self.mem_nav.area() != 1:
                return False
            from .memory.d2r import UNIT_MONSTER
            return any(u.cls in (146, 265)
                       for u in self.d2r.units((UNIT_MONSTER,)))
        except Exception:
            return False

    def _progress(self):
        """The character's progress_<name>.json (quests, rewards, waypoints)."""
        from .planner import CharProgress, Progression, progress_path_for
        char = getattr(self, "character", None)
        name = (getattr(char, "name", "") or "").strip() if char else ""
        want_path = progress_path_for(name)
        cur = getattr(self, "_char_progress", None)
        if cur is not None and not getattr(self, "_progress_managed", False):
            return cur
        diff = self._difficulty_index()
        existed = True
        just_loaded = False
        if cur is None or getattr(self, "_progress_path", None) != want_path:
            existed = os.path.exists(want_path)
            just_loaded = True
            self._progress_path = want_path
            self._char_progress = CharProgress.load(want_path)
            self._progress_managed = True
            cp = self._char_progress
            dirty = (cp.difficulty != diff)
            cp.difficulty = diff
            if cp.failed:
                # failures saved by an earlier session (often code that has
                # been fixed since): a new session tries again. Within a
                # session 3 still means give up. 2026-12-13: the Golden
                # Bird stayed skipped after the Alkor fix until "Mark not
                # done" was pressed -- twice.
                logger.info("QUEST: failures from an earlier session cleared "
                            "-- trying again: %s", ", ".join(
                                f"{k} ({v})" for k, v in cp.failed.items()))
                cp.failed = {}
                dirty = True
            if not cp.done and os.path.exists("progress.json") \
                    and want_path != "progress.json" \
                    and char is not None and 15 <= char.level < 60:
                legacy = CharProgress.load("progress.json")
                if legacy.difficulty == diff and legacy.done:
                    cp.done = list(legacy.done)
                    cp.claimed = list(legacy.claimed)
                    if not cp.waypoints and legacy.waypoints:
                        cp.waypoints = {k: list(v)
                                        for k, v in legacy.waypoints.items()}
                    if not cp.merc and legacy.merc:
                        cp.merc = dict(legacy.merc)
                    if not cp.steps and legacy.steps:
                        cp.steps = {k: list(v)
                                    for k, v in legacy.steps.items()}
                    dirty = True
        else:
            cp = cur
            dirty = (cp.difficulty != diff)
            cp.difficulty = diff
        if char is not None:
            if char.level < 8 and not cp.is_done("blood_raven") and cp.merc:
                cached = getattr(self, "_merc_cache", None)
                st_m = cached[1] if cached else None
                if st_m is not None and not st_m.present:
                    cp.merc = {}
                    dirty = True
            if not cp.merc and getattr(self, "d2r", None) is not None:
                merc_fn = getattr(self.d2r, "merc", None)
                if callable(merc_fn):
                    try:
                        u_merc = merc_fn()
                    except Exception:
                        u_merc = None
                    if u_merc is not None and getattr(u_merc, "cls", 0):
                        cp.merc = {"cls": int(u_merc.cls)}
                        dirty = True
            if getattr(self, "_progression", None) is None:
                self._progression = Progression.load("progression.json")
            here_act = None
            try:
                nav = getattr(self, "mem_nav", None)
                if nav is not None:
                    from .memory.d2r_map import act_of
                    here_act = act_of(nav.area())
            except Exception:
                pass
            keep_q = getattr(self.cfg, "quest_choice", None)
            log = self._mem_quest_log(diff)
            self._log_quest_log(log, diff, here_act)
            if log is None or log.empty():
                self._quest_log_seen = None     # steady means unbroken
            if log is not None and not log.empty():
                # The game's own quest log: no guessing from skill points,
                # level or who stands in town. Setup-tab marks were there to
                # correct those guesses; once the game's log is read (the
                # live flags, d2r_quests.QUEST_LIVE_RVA, 2026-12-19) the game
                # decides, and a mark it covers is dropped.
                from .memory.d2r_quests import QUEST_WORD
                gone = cp.drop_marks(QUEST_WORD)
                if gone:
                    dirty = True
                    logger.info("QUEST LOG (memory): the game's quest log is "
                                "read -- it replaces the Setup tab marks for "
                                "%s", ", ".join(gone))
                known = set(QUEST_WORD)
                waiting = {q for q in QUEST_WORD if log.reward_waiting(q)}
                seen = getattr(self, "_claims_seen", None) or {}
                keep = frozenset(q for (d, q) in seen if d == diff)
                if known and cp.apply_quest_log(
                        log.done_quests(), waiting, known,
                        allow_unmark=self._quest_log_steady(
                            log.done_quests(), waiting),
                        keep_claimed=keep):
                    dirty = True
            elif cp.sync_for_character(
                    self._progression, char.level,
                    act=here_act,
                    is_new_file=(just_loaded and not existed),
                    keep_quest=keep_q,
                    quest_points=getattr(char, "quest_points", None),
                    cain_in_town=self._cain_in_town()):
                dirty = True
        if dirty:
            cp.save(self._progress_path)
        return self._char_progress

    ACT_WORDS = {1: range(1, 7), 2: range(9, 15), 3: range(17, 23),
                 4: range(25, 28), 5: range(35, 41)}

    def _log_quest_log(self, log, diff, act) -> None:
        """Say what the game's quest log in memory holds, when it changes:
        the user (2026-12-14) had to mark three quests by hand on the Setup
        tab, and nothing in the log showed whether memory was being read."""
        from .memory.d2r_quests import QUEST_WORD
        if log is None or log.empty():
            if not getattr(self, "_qlog_unread_said", False):
                self._qlog_unread_said = True
                logger.info("QUEST LOG (memory): not readable -- quest "
                            "status comes from the bot's records and "
                            "guesses (level, skill points, NPCs in town)")
            return
        self._qlog_unread_said = False
        words = {q: log.word(q) for q in QUEST_WORD}
        manual = sorted(getattr(getattr(self, "_char_progress", None),
                                "manual", None) or {})
        sig = (diff, act, tuple(sorted(words.items())), tuple(manual))
        if sig == getattr(self, "_qlog_sig", None):
            return
        self._qlog_sig = sig
        in_act = self.ACT_WORDS.get(act or 0, ())
        cur = ", ".join(f"{q} {w:#06x}" for q, w in words.items()
                        if QUEST_WORD[q] in in_act)
        logger.info("QUEST LOG (memory, %s): %d done, %d reward waiting; "
                    "act %s words (bit 0 done, 1 reward waiting, 2 given): "
                    "%s%s", ("normal", "nightmare", "hell")[diff]
                    if diff in (0, 1, 2) else diff,
                    len(log.done_quests()),
                    sum(1 for q in QUEST_WORD if log.reward_waiting(q)),
                    act or "?", cur or "-",
                    f"; set by hand on the Setup tab (not synced): "
                    f"{', '.join(manual)}" if manual else "")

    def _quest_done_in_memory(self, quest: str) -> bool:
        """Open the quest log (D2R marks a finished quest in its flags once
        the log has been looked at), read it from memory again, and record
        the quest as done when the game says so. True when it did."""
        from .memory.d2r_quests import QUEST_WORD
        if quest not in QUEST_WORD:
            return False
        cp = self._char_progress
        diff = getattr(cp, "difficulty", 0) or 0
        try:
            self._open_quest_log(f"{quest}: checking whether it is done")
        except Exception as exc:
            logger.debug("quest log toggle failed: %s", exc)
        log = self._mem_quest_log(diff)
        if log is None:
            logger.info("QUEST: %s -- the game's quest log could not be read "
                        "from memory", quest)
            return False
        w = log.word(quest)
        if log.done(quest):
            cp.mark_claimed(quest)
        elif log.reward_waiting(quest):
            cp.mark_done(quest)
        else:
            logger.info("QUEST: %s -- the game's quest log says not done "
                        "(word %#06x)", quest, w)
            return False
        cp.save(self._progress_path)
        logger.info("QUEST: %s -- the game's quest log says %s (word %#06x): "
                    "recorded, no failure counted", quest,
                    "done" if log.done(quest) else "reward waiting", w)
        self._last_objective = None
        return True

    def _mem_quests(self):
        """QuestReader on the attached game, or None (no memory)."""
        reader = getattr(self, "d2r", None)
        if reader is None:
            return None
        qr = getattr(self, "_quest_reader", None)
        if qr is None or qr.r is not reader:
            from .memory.d2r_quests import QuestReader
            qr = self._quest_reader = QuestReader(reader)
        return qr

    def _mem_quest_log(self, difficulty: int):
        qr = self._mem_quests()
        if qr is None:
            return None
        try:
            log = qr.quest_log(difficulty)
            if log is None or log.empty():
                return None
            return log
        except Exception as exc:
            logger.debug("quest log read failed: %s", exc)
            return None

    def _wp_known(self):
        saved = self._progress().known_waypoints()
        qr = self._mem_quests()
        if qr is not None:
            try:
                levels = qr.waypoints(self._difficulty_index())
            except Exception:
                levels = None
            if levels is not None:
                if len(levels) > 1 or saved is None:
                    merged = set(levels) | (
                        set(saved) if saved is not None else set())
                    if len(levels) > 1 and merged != saved:
                        self._wp_remember(merged)
                    return merged
                return saved
        return saved

    def _wp_remember(self, levels) -> None:
        cp = self._progress()
        if cp.known_waypoints() != set(levels):
            cp.set_waypoints(levels)
            cp.save(self._progress_path)

    def _wp_add(self, level: Optional[int]) -> None:
        if level is None:
            return
        from .memory.d2r_waypoints import LEVEL_ACT
        if level not in LEVEL_ACT:
            return
        cp = self._progress()
        known = set(cp.known_waypoints() or ())
        if level not in known:
            known.add(level)
            cp.set_waypoints(known)
            cp.save(self._progress_path)
            from .memory.d2r_map import level_name
            logger.info("WAYPOINT: recorded %s (%d) as active",
                        level_name(level), level)
        if getattr(self, "mem_nav", None) is not None:
            self.mem_nav.wp_done.add(level)

    # quests whose reward is a skill point, in the order they come
    SKILL_POINT_QUESTS = ("den_of_evil",)

    def _bonus_skill(self, points: int) -> None:
        """A skill point without a level-up: the next unclaimed skill-point
        quest has been rewarded."""
        if getattr(self, "_char_progress", None) is None:
            self._plan_objective()
        cp = getattr(self, "_char_progress", None)
        if cp is None:
            return
        for q in self.SKILL_POINT_QUESTS:
            if not cp.is_claimed(q):
                cp.mark_done(q)
                cp.claimed.append(cp.key(q))
                cp.save(self._progress_path)
                logger.info("QUEST: %d skill point(s) arrived without a "
                            "level-up -- %s reward collected", points, q)
                return

    CLAIM_TRIES_PER_GAME = 3      # reward talks for one quest in one game
    CLAIM_SET_ASIDE_SEC = 1800.0  # then left alone for this long

    def _claim_exhausted(self, quest: str) -> bool:
        """True when `quest` has used up its claim trips this game: set it
        aside so a wrong NPC or a step the game still waits for cannot loop
        town trips all night (2026-12-20: 612 trips to Malah for Anya's
        scroll, because the talk to Anya was missing from the script)."""
        st = self.__dict__.setdefault("_claim_tries", {})
        nav = getattr(self, "mem_nav", None)
        game = getattr(nav, "_game", None)
        if st.get("game") != game:
            st.clear()
            st.update(game=game, counts={}, said=set())
        if st["counts"].get(quest, 0) < self.CLAIM_TRIES_PER_GAME:
            return False
        if quest not in st["said"]:
            st["said"].add(quest)
            logger.warning("QUEST: %s -- no reward in %d claim trips this "
                           "game; set aside for %.0f min", quest,
                           self.CLAIM_TRIES_PER_GAME,
                           self.CLAIM_SET_ASIDE_SEC / 60.0)
        self._snooze(quest, self.CLAIM_SET_ASIDE_SEC,
                     f"no reward after {self.CLAIM_TRIES_PER_GAME} claim "
                     "trips this game")
        return True

    def _claim_tried(self, quest: str) -> None:
        st = self.__dict__.get("_claim_tries")
        if st is not None:
            st["counts"][quest] = st["counts"].get(quest, 0) + 1

    def _claim(self, obj) -> bool:
        """In town: talk to the quest NPC and check the reward arrived."""
        town = getattr(self, "mem_town", None)
        from .quests import SCRIPTS
        if obj.quest in SCRIPTS:
            cp = self._char_progress
            mem = self._quest_memory_state(obj.quest)
            if mem == "done":
                # the game's own quest log (memory) says done: collected,
                # whatever the script's steps still lack
                cp.mark_claimed(obj.quest)
                cp.save(self._progress_path)
                logger.info("QUEST: %s -- the game's quest log (memory) "
                            "says done", obj.quest)
                return True
            stage = getattr(obj, "stage", None) or self._quest_stage(obj.quest)
            if stage is None:
                # the script has no step left. Without the game's log that
                # is the answer (finished); with it, the log decides.
                if mem is None:
                    cp.mark_claimed(obj.quest)
                    cp.save(self._progress_path)
                    logger.info("QUEST: %s finished", obj.quest)
                    return True
                if mem == "waiting":
                    cp.mark_done(obj.quest)
                    cp.save(self._progress_path)
                logger.warning("QUEST: %s -- the script has no step left, "
                               "but the game's quest log (memory) says %s",
                               obj.quest, mem)
                return False
            return self._quest_errand(obj.quest, stage)
        npc, check = self.QUEST_CLAIMS.get(obj.quest, (None, None))
        if town is None or npc is None or self.d2r is None:
            return False
        p = self.d2r.player()
        before = p.stats.get(5, 0) if p else 0          # unspent skill pts
        if self._char_progress.is_claimed(obj.quest):
            return True
        ok = town.talk(npc)
        p = self.d2r.player()
        after = p.stats.get(5, 0) if p else 0
        cp = self._char_progress
        if ok and (check != "skill_point" or after > before):
            cp.claimed.append(cp.key(obj.quest))
            logger.info("QUEST: %s reward collected from %s", obj.quest, npc)
            if check == "skill_point" and after > before:
                # seen arriving: the quest log's "reward waiting" bit can lag
                # (planner.apply_quest_log keep_claimed)
                self.__dict__.setdefault("_claims_seen", {})[
                    (getattr(cp, "difficulty", 0) or 0, obj.quest)] = \
                    time.monotonic()
        else:
            # no reward: the quest was not really finished (monsters left)
            if cp.is_done(obj.quest):
                cp.done.remove(cp.key(obj.quest))
            cp.failed[cp.key(obj.quest)] = cp.failed.get(
                cp.key(obj.quest), 0) + 1
            nav = getattr(self, "mem_nav", None)
            if nav is not None:
                nav.cleared.discard(8 if obj.quest == "den_of_evil" else -1)
            logger.warning("QUEST: talked to %s but no reward (%s) -- the "
                           "quest is not finished; trying again", npc, check)
        cp.save(self._progress_path)
        return ok

    def _state_run_route(self) -> None:
        self._ensure_runnable_stage()
        stage = self.current_stage()
        if stage is None:
            logger.info("Campaign complete -- nothing left to run")
            self.pause()
            return

        self.session.runs_started += 1
        start_idx = int(getattr(self, "_resume_step_index", 0) or 0)
        self._resume_step_index = 0
        run_nav = getattr(self, "mem_nav", None)
        try:
            # Same guard as pause()/resume(): a lost game handle or a
            # navigator without area() must not kill the route state.
            # The ledger (learning) must have the starting area open.
            run_area = (run_nav.area() if run_nav is not None else 0) or 0
            if run_area and getattr(self, "ledger", None) is not None:
                self.ledger.enter(run_area)
        except Exception:
            pass
        finished = False

        if stage.farm_loop:
            route = FARM_LOOPS.get(stage.farm_loop)
            if route is None:
                logger.error("unknown farm loop %s", stage.farm_loop)
                self.stage_index += 1
                return
            logger.info("FARM %s (run %d) -- target level %d, currently %d",
                        stage.farm_loop, self.farm_runs_done + 1,
                        stage.farm_until_level, self.cfg.character_level)
            self.runner.level_cleared = None
            finished = (self.runner.run_route(route, start_index=start_idx)
                        if start_idx else self.runner.run_route(route))
            if not finished and getattr(self, "_pause_flag", None) is not None \
                    and self._pause_flag.is_set():
                return
            self.farm_runs_done += 1
            if finished:
                self.session.runs_completed += 1
            if stage.farm_loop == "grind_here":
                if self.farm_runs_done >= stage.max_runs:
                    self.farm_runs_done = 0
            elif (self.cfg.character_level >= stage.farm_until_level
                  or self.farm_runs_done >= stage.max_runs):
                logger.info("Farm stage done (level %d / target %d, %d runs)",
                            self.cfg.character_level, stage.farm_until_level,
                            self.farm_runs_done)
                self.stage_index += 1
                self.farm_runs_done = 0
        else:
            if stage.route is None:
                self.stage_index += 1
                return
            finished = (self.runner.run_route(stage.route,
                                              start_index=start_idx)
                        if start_idx else self.runner.run_route(stage.route))
            if finished:
                self.session.runs_completed += 1
                self.stage_index += 1
            elif getattr(self, "_pause_flag", None) is not None \
                    and self._pause_flag.is_set():
                return
            else:
                logger.warning("Stage '%s' did not complete. Pausing so you "
                               "can look at it rather than looping a broken "
                               "route.", stage.label)
                self.autodiagnose("route_failed")
                self.pause()
                return

        self._credit_areas()

        if getattr(self, "state_data", None) is not None \
                and self.state_data.chickened:
            self._transition(State.CHICKEN_COUNTDOWN)
            return
        if getattr(self, "_stop_flag", None) is not None and self._should_stop():
            return
        # Auto new game after a named farm loop clears its area: re-enter
        # instead of going to town. Skip for "grind_here" (Stage 0 in-place
        # combat loop, which finishes every ~30-40s).
        farm_loop_name = getattr(stage, "farm_loop", None)
        if (getattr(self.cfg, "auto_new_game", False)
                and farm_loop_name is not None
                and (farm_loop_name != "grind_here"
                     or self._farm_level_emptied())
                and not getattr(getattr(self, "state_data", None),
                                "chickened", False)):
            self._chicken_deadline = None
            self._chicken_cancelled = False
            self._chicken_auto_game = True
            if getattr(self, "survival", None) is not None:
                self.survival.paused.set()
            if getattr(self, "_pause_flag", None) is not None:
                self._pause_flag.set()
            self._transition(State.CHICKEN_COUNTDOWN)
            return
        self._transition(State.BETWEEN_RUNS)

    FARM_MIN_KILLS = 10          # dist/tuning.json "farm.min_kills"
    FARM_KILL_WINDOW = 180.0     # s in the farm level, "farm.kill_window_sec"

    def _farm_too_slow(self, key, seg) -> bool:
        """Fewer than FARM_MIN_KILLS kills in the last FARM_KILL_WINDOW s
        spent in the farm level: start a new game, monsters near or not
        (user, 2026-12-14: "start a new game if we dont kill (X) amount of
        enemies within (X) amount of time"). River of Flame that morning,
        180 s windows: 14-90 kills while farming, 0-5 when dry -- and a
        stray kill now and then (09:45-09:49 MT, 2 kills) kept the
        empty-run count from ever reaching three."""
        from . import tuning
        from .memory.d2r_map import level_name
        need = int(tuning.get("farm.min_kills", self.FARM_MIN_KILLS))
        span = float(tuning.get("farm.kill_window_sec",
                                self.FARM_KILL_WINDOW))
        if need <= 0 or span <= 0:
            return False
        wins = self.__dict__.setdefault("_farm_window", {})
        for k in [k for k in wins if k[0] != key[0]]:
            del wins[k]                  # an older game's runs
        win = wins.setdefault(key, [])
        win.append((float(seg.seconds or 0.0), int(seg.kills or 0)))
        # keep the newest runs that cover the window
        total, keep = 0.0, 0
        for secs, _k in reversed(win):
            keep += 1
            total += secs
            if total >= span:
                break
        del win[:len(win) - keep]
        if total < span:
            return False
        kills = sum(k for _s, k in win)
        if kills >= need:
            return False
        win.clear()
        logger.info("FARM: %s -- %d kill(s) in the last %.0f s there (want "
                    "%d): starting a new game", level_name(seg.area), kills,
                    total, need)
        runner = getattr(self, "runner", None)
        if runner is not None:
            runner.level_cleared = seg.area
            self._farm_force_restart = True
        return True

    def _farm_level_emptied(self) -> bool:
        """grind_here farming: every room of the farm level seen and
        nothing hostile left near -- a new game brings the monsters back
        (user, 2026-11-24: "if there are no remaining enemies we should run
        a restart cycle"). Before, the visited rooms were forgotten and the
        cleared level swept again."""
        from .memory.d2r_map import level_name
        force = bool(getattr(self, "_farm_force_restart", False))
        self._farm_force_restart = False
        area = getattr(self.runner, "level_cleared", None)
        if area is None:
            return False
        self.runner.level_cleared = None
        obj = getattr(self, "objective", None)
        if obj is None or getattr(obj, "kind", None) != "farm":
            return False
        nav = getattr(self, "mem_nav", None)
        try:
            if nav is not None and nav.area() != area:
                return False
            left = self.d2r.hostiles(max_dist=40.0) if self.d2r else []
        except Exception as exc:
            logger.debug("farm level check failed: %s", exc)
            return False
        if left and not force:
            logger.info("FARM: %s swept, %d monster(s) still near -- "
                        "not restarting yet", level_name(area), len(left))
            return False
        if force:
            logger.info("FARM: %s -- too few kills; %d monster(s) near are "
                        "not dying -- starting a new game", level_name(area),
                        len(left))
            return True
        logger.info("FARM: %s swept and empty -- starting a new game",
                    level_name(area))
        return True

    def _state_between_runs(self) -> None:
        if self._should_stop():
            return
        logger.info("Between runs: %d/%d stages, level %d, %d items",
                    self.stage_index, len(self.campaign),
                    self.cfg.character_level, self.stats.items_picked)
        self._transition(State.TOWN_PREP)

    def _state_chicken_countdown(self) -> None:
        """10-second cancelable countdown before re-entering the game.

        If `auto_new_game` is enabled, at zero the bot attempts to select the
        character and create a new game. Otherwise it parks at CHICKEN_RECOVERY
        and waits for the user to create the game and resume.
        """
        now = time.monotonic()
        if self._chicken_deadline is None:
            is_dead = bool(getattr(self.state_data, "dead", False))
            is_chicken = bool(getattr(self.state_data, "chickened", False))
            if is_dead:
                self._needs_corpse_pickup = True
                self.state_data.dead = False
            if is_chicken:
                self.autodiagnose("death" if is_dead else "chicken")
                if not is_dead:
                    self.session.deaths_avoided += 1
                # the fight it happened in (if any) takes the penalty; the
                # area and the scoreboard record it either way
                if getattr(self, "combat", None) is not None:
                    self.combat.end_fight("chicken")
                if getattr(self, "ledger", None) is not None:
                    self.ledger.mark_chicken(died=is_dead)
                    self.ledger.enter(None)
                if getattr(self, "scoreboard", None) is not None:
                    self.scoreboard.chicken(died=is_dead)
            self._chicken_deadline = now + self.cfg.chicken_countdown_sec
            self._chicken_cancelled = False
            self._chicken_auto_game = bool(getattr(self.cfg, "auto_new_game", False))
            if is_dead:
                logger.warning(
                    "DEATH: died in game -- %d-second cancelable countdown "
                    "to rejoin and collect corpse. Press [%s] to cancel, "
                    "[%s] to resume manually.",
                    int(self.cfg.chicken_countdown_sec),
                    self.cfg.keys.kill.upper(),
                    self.cfg.keys.pause.upper())
            elif is_chicken:
                logger.warning(
                    "CHICKEN: left the game at %.1f%% HP. "
                    "%d-second cancelable countdown to re-enter. "
                    "Press [%s] to cancel, [%s] to resume manually.",
                    self.state_data.hp_pct,
                    int(self.cfg.chicken_countdown_sec),
                    self.cfg.keys.kill.upper(),
                    self.cfg.keys.pause.upper())
            else:
                logger.info(
                    "REJOIN: %s -- %d-second cancelable countdown "
                    "to start a new game. Press [%s] to cancel, [%s] to "
                    "resume manually.",
                    self.__dict__.pop("_rejoin_reason", None)
                    or "area cleared",
                    int(self.cfg.chicken_countdown_sec),
                    self.cfg.keys.kill.upper(),
                    self.cfg.keys.pause.upper())
            self.survival.paused.set()
            # Keep _pause_flag cleared while auto-rejoin is active so the bot
            # is not shown or treated as paused during countdown / menu / load.
            self._pause_flag.clear()

        remaining = max(0.0, self._chicken_deadline - now)

        # Cancelable: kill (END/PAUSE) aborts the countdown.
        if self._stop_flag.is_set() or self._chicken_cancelled:
            self._chicken_deadline = None
            self._transition(State.CHICKEN_RECOVERY)
            return

        if remaining > 0:
            if int(remaining) != int(remaining + 0.05):
                logger.info("CHICKEN countdown: %ds remaining",
                            int(remaining) + 1)
            return

        # Countdown reached zero: try auto new game, else park.
        self._chicken_deadline = None
        if self._chicken_auto_game:
            self._pause_flag.clear()
            self.survival.paused.set()
            if self._attempt_new_game():
                logger.info("CHICKEN: new game created, returning to town prep")
                self.state_data.chickened = False
                self.input.clear_emergency()
                if hasattr(self.survival, "invalidate_town_cache"):
                    self.survival.invalidate_town_cache()
                if hasattr(self.survival, "suspend_for"):
                    self.survival.suspend_for(2.0, "new game town spawn")
                self._game_joined_at = time.monotonic()
                self.survival.paused.clear()
                self._pause_flag.clear()
                self._transition(State.TOWN_PREP)
                return
        logger.warning("CHICKEN_RECOVERY: parked at the menu. Create a "
                       "new game, then press [%s] to resume.",
                       self.cfg.keys.pause.upper())
        self._pause_flag.set()
        self._transition(State.CHICKEN_RECOVERY)

    CORPSE_TRIES_PER_GAME = 2     # rounds of 5 clicks
    CORPSE_SETTLE_SEC = 3.0       # after joining a game, before clicking

    def _corpse_blocks_leaving(self) -> bool:
        """True while the corpse (with the gear on it) is still in town:
        another round of clicks next tick, then a pause for the user.
        2026-12-18 09:29-09:31 ET: one round failed, the bot revived the
        merc, spent the last gold on a staff and a sash for the "empty"
        slots and walked into Blood Moor wearing nothing else. A resume
        while the corpse is still there is taken as "go without it"."""
        d2r = getattr(self, "d2r", None)
        try:
            corpse = d2r.corpse() if d2r is not None else None
        except Exception:
            corpse = None
        if corpse is None:
            return False
        game = getattr(getattr(self, "mem_nav", None), "_game", None)
        if getattr(self, "_corpse_left_ok", object()) == game:
            return False
        tries = getattr(self, "_corpse_tries", None)
        if tries is None or tries[0] != game \
                or tries[1] < self.CORPSE_TRIES_PER_GAME:
            return True                  # another round on the next tick
        self._corpse_left_ok = game
        logger.error("TOWN: her corpse, with the gear on it, is still in town "
                     "at %.0f,%.0f after %d rounds of clicks -- pausing. Pick "
                     "it up (click the body), then press [%s]. Resuming with "
                     "the corpse still there goes on without it.",
                     corpse.x, corpse.y, tries[1],
                     getattr(getattr(getattr(self, "cfg", None), "keys", None),
                             "pause", "home").upper())
        try:
            self.pause()
        except Exception as exc:
            logger.warning("pause failed: %s", exc)
        return True

    def _collect_corpse_if_needed(self) -> bool:
        """Pick up the character's corpse in town after a death + rejoin.

        Offline single-player has no other players, so a dead player-type
        unit that is not the character is the character's corpse, with the
        gear on it. 2026-12-14 06:16 ET: the Save & Exit chicken took 9 s
        (two unconfirmed attempts) at 23% HP; next game the character wore
        nothing and a dead player unit lay in town, and no death had been
        logged. The pickup called MemNavigator.step_toward, which does not
        exist, 1256 times in a row."""
        d2r = getattr(self, "d2r", None)
        nav = getattr(self, "mem_nav", None)
        if d2r is None:
            return False
        corpse = d2r.corpse()
        if corpse is None:
            self._needs_corpse_pickup = False
            return False
        game = getattr(nav, "_game", None)
        tries = getattr(self, "_corpse_tries", None)
        if tries is None or tries[0] != game:
            tries = [game, 0]
            self._corpse_tries = tries
            if not getattr(self, "_needs_corpse_pickup", False):
                logger.warning("DEATH (found in memory): a dead player unit "
                               "lies in town at (%.1f, %.1f) and no death was "
                               "seen -- collecting the corpse",
                               corpse.x, corpse.y)
        if tries[1] >= self.CORPSE_TRIES_PER_GAME:
            return False
        tries[1] += 1
        logger.info("TOWN: corpse detected at (%.1f, %.1f) -- collecting body",
                    corpse.x, corpse.y)
        p = d2r.player()
        if p is None:
            return False
        dist = ((corpse.x - p.x) ** 2 + (corpse.y - p.y) ** 2) ** 0.5
        deadline = time.monotonic() + 15.0
        while dist > 6.0 and nav is not None and time.monotonic() < deadline:
            if self._should_stop():
                return False
            try:
                res = nav.move_toward((corpse.x, corpse.y), why="corpse")
            except Exception as exc:
                logger.warning("TOWN: walking to the corpse failed: %s", exc)
                break
            if getattr(res, "status", "moved") not in ("moved", "arrived"):
                logger.info("TOWN: walking to the corpse: %s %s",
                            getattr(res, "status", "?"),
                            getattr(res, "detail", ""))
                break
            p = d2r.player()
            if p is None:
                return False
            dist = ((corpse.x - p.x) ** 2 + (corpse.y - p.y) ** 2) ** 0.5
        # 2026-12-18 09:29 ET: all five clicks went out within 4 s of the
        # new game being created (survival was still suspended for the
        # spawn), 0.6 s apart, and the corpse stayed. Let the game settle
        # first and give each click time to walk over and pick it up.
        joined = getattr(self, "_game_joined_at", None)
        if joined is not None:
            wait = joined + self.CORPSE_SETTLE_SEC - time.monotonic()
            if wait > 0:
                time.sleep(wait)
        for attempt in range(5):
            if self._should_stop():
                return False
            p = d2r.player()
            if p is None:
                return False
            sx, sy = d2r.world_to_screen(corpse.x, corpse.y, p.x, p.y)
            # Nudge across attempts in case the corpse's hitbox is not at
            # the projected world point (a body lies flat and wide).
            dx, dy = ((0, 0), (0, 18), (-30, 8), (30, 8), (0, -18))[attempt]
            self.input.click(sx + dx, sy + dy, button="left")
            for _ in range(15):
                time.sleep(0.1)
                corpse = d2r.corpse()
                if corpse is None:
                    self._needs_corpse_pickup = False
                    logger.info("TOWN: corpse collected successfully")
                    return True
        logger.warning("TOWN: corpse still present after 5 pickup attempts "
                       "(%d/%d this game)", tries[1],
                       self.CORPSE_TRIES_PER_GAME)
        return False

    def cancel_chicken_countdown(self) -> None:
        """Called by the GUI / hotkey to cancel the chicken countdown."""
        self._chicken_cancelled = True
        logger.info("CHICKEN countdown cancelled by user")

    def _last_character_name(self) -> Optional[str]:
        """Load the most recently played character name from
        logs/character.json. Used as the default for auto-new-game when
        the user has not set auto_new_game_character in the Setup tab.
        Persists across control panel restarts."""
        try:
            import json
            path = os.path.join("logs", "character.json")
            if not os.path.exists(path):
                return None
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            name = data.get("name", "") or ""
            return name.strip() or None
        except Exception:
            return None

    def _attempt_new_game(self) -> bool:
        """Click Play and select difficulty (if unlocked) to rejoin from character select.

        Uses the menu navigation layout (bot/menu_nav.py) which drives
        Play and difficulty selection. Returns True when the game was
        created and the bot is in a game.
        """
        from .vision import TemplateStore
        from .menu_nav import (
            T_PLAY,
            build_navigation_steps,
            execute_navigation,
            is_loading_screen,
            select_difficulty_now,
        )
        from .config import ROI

        templates = self.templates
        nav = getattr(self, "mem_nav", None)

        # If we are still in a game (e.g. area clear triggered auto-rejoin),
        # Save & Exit to the character select screen first.
        if self.d2r is not None and self.d2r.player() is not None:
            logger.info("REJOIN: still in game -- saving and exiting first")
            self.input.emergency_save_and_exit(
                verify=lambda: self.d2r.player() is None,
                attempts=3,
                menu_visible=getattr(self.survival, "menu_is_visible", None),
            )
            self.input.clear_emergency()
            time.sleep(1.5)

        # --- Gather navigation context ---
        offline = bool(getattr(self.cfg, "memory_offline_confirmed", False))
        char_name = getattr(self.cfg, "auto_new_game_character", "") or ""
        if not char_name:
            char_name = self._last_character_name() or ""
            if char_name:
                logger.info("CHICKEN: using last character '%s' for rejoin",
                            char_name)

        difficulty = str(getattr(self.cfg, "difficulty", "normal")).lower()
        if difficulty not in ("normal", "nightmare", "hell"):
            difficulty = "normal"

        # Has the character finished normal? Check all available progress &
        # character signals (not just cp.difficulty, since Nightmare/Hell chars
        # may start with default cfg.difficulty="normal" or cp.difficulty=0).
        normal_completed = (difficulty != "normal")
        cp = getattr(self, "_char_progress", None)
        if cp is None and hasattr(self, "_progress"):
            try:
                cp = self._progress()
            except Exception:
                cp = None
        if cp is not None:
            done_set = getattr(cp, "done", None) or ()
            wps = getattr(cp, "waypoints", None) or {}
            if (
                (getattr(cp, "difficulty", 0) or 0) > 0
                or "normal:baal" in done_set
                or any(str(q).startswith(("nightmare:", "hell:")) for q in done_set)
                or bool(wps.get("nightmare"))
                or bool(wps.get("hell"))
            ):
                normal_completed = True
        char = getattr(self, "character", None)
        if char is not None:
            if (getattr(char, "quest_points", 0) or 0) > 4:
                normal_completed = True
            if (getattr(char, "level", 0) or 0) >= 40:
                normal_completed = True

        # Build the ordered navigation steps
        steps = build_navigation_steps(
            offline=offline,
            char_name=char_name,
            difficulty=difficulty,
            normal_completed=normal_completed,
        )
        logger.info("CHICKEN: menu navigation -- %d steps, offline=%s, "
                    "char='%s', difficulty=%s, normal_done=%s",
                    len(steps), offline, char_name, difficulty,
                    normal_completed)

        # We need to capture frames ourselves for the find callback
        last_frame = [None]

        def _find(name):
            if last_frame[0] is None:
                return None
            return templates.find(last_frame[0], name)

        def _grab():
            frame = self.capture.grab(
                ROI(0, 0, self.cfg.screen_width, self.cfg.screen_height))
            last_frame[0] = frame
            return frame

        # Clear emergency_abort from the chicken Save & Exit so menu clicks
        # are not silently blocked, and only abort navigation on stop/cancel
        # (not on _pause_flag, which stays set during countdown).
        self.input.clear_emergency()
        _nav_should_stop = lambda: (
            self._stop_flag.is_set() or self._chicken_cancelled
        )
        _in_game = lambda: (
            nav is not None and self.d2r is not None and self.d2r.player() is not None
        )
        _press_key = getattr(self.input, "press_key", None)

        load_deadline = time.monotonic() + 5.0
        while time.monotonic() < load_deadline and not _nav_should_stop():
            if not is_loading_screen(_grab()):
                break
            time.sleep(0.25)

        ok = execute_navigation(
            steps=steps,
            find_template=_find,
            click_func=self.input.click,
            grab_func=_grab,
            should_stop=_nav_should_stop,
            screen_size=(self.cfg.screen_width, self.cfg.screen_height),
            press_key_func=_press_key,
            in_game_check=_in_game,
        )

        if not ok:
            logger.warning("CHICKEN: menu navigation failed -- parked at "
                           "the menu. Check templates in Calibration tab.")
            return False

        # Wait for the game to load: player unit appears in memory.
        # If we are still sitting on the menu/difficulty modal in offline mode,
        # retry Play or difficulty selection up to 3 times instead of idling.
        wait_start = time.monotonic()
        deadline = wait_start + 20.0
        diff_retries = 0
        play_retried = False
        k = self.cfg.screen_width / 1920.0 if self.cfg.screen_width else 1.0
        while time.monotonic() < deadline and not _nav_should_stop():
            if _in_game():
                logger.info("CHICKEN: back in game after auto new game")
                return True
            elapsed = time.monotonic() - wait_start
            if offline and diff_retries < 3 \
                    and elapsed >= 2.5 + diff_retries * 3.0:
                frame = _grab()
                if not is_loading_screen(frame):
                    if _in_game():
                        logger.info("CHICKEN: back in game after auto new game")
                        return True
                    play_m = _find(T_PLAY) if not play_retried else None
                    if play_m is not None:
                        px, py = play_m.x, play_m.y
                        logger.info("CHICKEN: Play button still visible after "
                                    "%.1fs -- re-clicking Play (%d,%d)",
                                    elapsed, px, py)
                        self.input.click(px, py)
                        play_retried = True
                        time.sleep(1.0)
                        continue
                    diff_retries += 1
                    logger.info("CHICKEN: still at menu after %.1fs -- retrying "
                                "%s difficulty selection (try %d/3)",
                                elapsed, difficulty, diff_retries)
                    select_difficulty_now(
                        difficulty=difficulty,
                        find_template=_find,
                        click_func=self.input.click,
                        press_key_func=_press_key,
                        grab_func=_grab,
                        screen_size=(self.cfg.screen_width,
                                     self.cfg.screen_height),
                        in_game_check=_in_game,
                        try_num=diff_retries,
                    )
                    time.sleep(0.5)
                    continue
            time.sleep(0.5)
        logger.warning("CHICKEN: new game created but no player appeared "
                        "in memory within 20s")
        return False

    def _state_chicken_recovery(self) -> None:
        """Parked at the menu after a chicken (countdown cancelled or auto
        new game failed). Waits for the user to create a game and resume."""
        self.session.deaths_avoided += 1
        logger.warning("CHICKEN_RECOVERY: left the game at %.1f%% HP. "
                       "Chicken count this session: %d. The bot is parked at "
                       "the menu -- create a new game, then press "
                       "[%s] to resume.",
                       self.state_data.hp_pct, self.state_data.chicken_count,
                       self.cfg.keys.pause.upper())
        self.survival.paused.set()
        self._pause_flag.set()


def _cursor_position():
    """Cursor position without depending on pydirectinput.position(), which is
    not present in every release of the package."""
    try:
        import ctypes
        from ctypes import wintypes
        pt = wintypes.POINT()
        ctypes.windll.user32.GetCursorPos(ctypes.byref(pt))
        return int(pt.x), int(pt.y)
    except Exception:
        pass
    try:
        import pydirectinput
        return pydirectinput.position()
    except Exception:
        return (0, 0)
