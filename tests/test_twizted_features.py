"""Tests for D2R Twizted Bot features: Cain identify, WP vs TP priority,
pause/unpause loop resume, menu_nav fallback coords, AI config patch,
and level-1 build detection."""

import os
import sys
import tempfile
import types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))

from bot.ai_api import apply_config_patch, extract_config_patch   # noqa: E402
from bot.build_id import identify                                 # noqa: E402
from bot.config import BotConfig                                  # noqa: E402
from bot.fsm import BotEngine, State                              # noqa: E402
from bot.memory.d2r_items import OwnedItem, code_to_cls           # noqa: E402
from bot.menu_nav import build_navigation_steps, execute_navigation  # noqa: E402
from bot.quest_runner import Outcome, QuestRunner, StepResult     # noqa: E402
from bot.routes import Kind, Route, Step                          # noqa: E402

FAILS = []


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if detail else ""))
    if not cond:
        FAILS.append(name)


def test_cain_identifies_for_free_before_akara():
    from tests.test_town import SimGame, make_town
    g = SimGame()
    g.gold = 0
    g.level = 5
    g.add("sst", mode=1, body=4, x=4, quality=4, stats={23: 1, 24: 5})
    g.add("lbl", mode=1, body=8, x=8)
    g.add("tbk", x=9, y=0, stats={70: 5})
    for slot in (0, 4, 1, 5, 2, 6):
        g.add("hp1" if slot % 4 < 2 else "mp1", mode=2, x=slot)
    cap = g.add("cap", x=2, y=0, quality=6, ident=False, stats={31: 4, 89: 1})

    t = make_town(g)
    t.log_path = os.path.join(tempfile.mkdtemp(), "cain.jsonl")
    cain_unit = types.SimpleNamespace(cls=146, id=1, x=10.0, y=10.0)
    t.r = types.SimpleNamespace(
        units=lambda utypes, with_stats=False: [cain_unit],
        player=lambda: types.SimpleNamespace(x=10.0, y=10.0),
        world_to_screen=lambda wx, wy, px, py: (960, 540),
    )
    t.walk_to = lambda *a, **kw: True
    opened = []
    orig_open = t.open_trade
    t.open_trade = lambda npc, tries=3, once_per_game=False: opened.append(npc) or orig_open(npc, tries, once_per_game)

    # Simulate clicking Cain's Identify Items menu line
    t._grab = lambda: "fake_img"
    import bot.memory.d2r_town as d2r_town
    orig_find_menu = d2r_town.find_menu
    d2r_town.find_menu = lambda img, near=None: ((900, 300, 140, 120), [315, 345, 375, 405])
    orig_click = t.input.click

    def cain_click(x, y, button="left"):
        if x == 970 and y == 375:
            cap.flags |= 0x10
            return
        orig_click(x, y, button)

    t.input.click = cain_click
    try:
        rep = t.run()
    finally:
        d2r_town.find_menu = orig_find_menu

    check("Deckard Cain identified rare cap for free (0 gold, 0 scrolls)",
          cap.identified and cap.mode == 1, cap.describe())
    check("Akara was NOT visited when Cain handled identification",
          "akara" not in opened, opened)
    check("Cain action recorded in report.done",
          any("Deckard Cain" in d for d in rep.done), rep.done)


def test_wp_prioritized_over_tp_within_x_distance():
    cfg = BotConfig()
    cfg.nav.wp_prefer_dist = 35.0
    runner = QuestRunner.__new__(QuestRunner)
    runner.cfg = cfg
    runner.should_stop = lambda: False
    runner.input = types.SimpleNamespace(yield_if_priority=lambda: False)
    runner.combat = types.SimpleNamespace(scan_threats=lambda: [])
    runner._interrupted = lambda: False
    runner.secure_area = lambda why: True
    runner.use_open_portal = lambda: True

    wp_dist = [20.0]
    hp_val = [100.0]
    events = []
    in_town_flag = [False]

    runner.hp_pct_now = lambda: hp_val[0]
    runner.mem_nav = types.SimpleNamespace(
        in_town=lambda: in_town_flag[0],
        area=lambda: 1 if in_town_flag[0] else 3,
        r=types.SimpleNamespace(
            player=lambda: types.SimpleNamespace(x=0.0, y=0.0),
            units=lambda utypes, with_stats=False: [
                types.SimpleNamespace(cls=119, x=wp_dist[0], y=0.0)],
        ),
        waypoint_hook=lambda src, dst: (
            events.append(("wp", src, dst))
            or in_town_flag.__setitem__(0, dst == 1)
            or True),
    )
    runner.mem_town = types.SimpleNamespace(
        portal_to_town=lambda: events.append(("tp",)) or True,
        run=lambda: types.SimpleNamespace(done=[], failed=[]),
        has_work=lambda: False,
    )

    # WP at 20u <= 35u -> uses WP
    events.clear()
    in_town_flag[0] = False
    runner.town_trip("test close wp")
    check("WP within 35u used instead of TP",
          events == [("wp", 3, 1), ("wp", 1, 3)], events)

    # WP at 50u > 35u -> uses TP
    events.clear()
    wp_dist[0] = 50.0
    in_town_flag[0] = False
    runner.town_trip("test far wp")
    check("WP beyond 35u falls back to TP",
          ("tp",) in events and ("wp", 3, 1) not in events, events)

    # Default wp_prefer_dist == 85.0 and remembered wp_coords reloads waypoint
    cfg_default = BotConfig()
    check("default wp_prefer_dist increased to 85.0",
          cfg_default.nav.wp_prefer_dist == 85.0,
          cfg_default.nav.wp_prefer_dist)

    runner.cfg.nav.wp_prefer_dist = cfg_default.nav.wp_prefer_dist
    events.clear()
    in_town_flag[0] = False
    reloaded_wp = [False]
    moved_to_wp = []
    runner.mem_nav.wp_coords = {3: (65.0, 0.0)}
    runner.mem_nav.move_toward = lambda goal, why="": (
        moved_to_wp.append(goal) or reloaded_wp.__setitem__(0, True)
    )
    runner.mem_nav.r = types.SimpleNamespace(
        player=lambda: types.SimpleNamespace(x=0.0, y=0.0),
        units=lambda utypes, with_stats=False: (
            [types.SimpleNamespace(cls=119, x=65.0, y=0.0)]
            if reloaded_wp[0] else []
        ),
    )
    runner.town_trip("test remembered wp")
    check("remembered wp_coords within 85u walks back and uses WP instead of TP",
          (65.0, 0.0) in moved_to_wp
          and ("wp", 3, 1) in events and ("tp",) not in events,
          (moved_to_wp, events))

    # Near death (hp=25%) even with close WP -> uses TP immediately
    events.clear()
    wp_dist[0] = 10.0
    hp_val[0] = 25.0
    in_town_flag[0] = False
    runner.town_trip("test near death")
    check("Near-death HP uses TP even when WP is close",
          ("tp",) in events and ("wp", 3, 1) not in events, events)


def test_pause_resume_keeps_loop_unless_contradicted():
    eng = BotEngine.__new__(BotEngine)
    eng.cfg = BotConfig()
    eng.state = State.RUN_ROUTE
    eng.stage_index = 2
    eng._pause_flag = types.SimpleNamespace(set=lambda: None, clear=lambda: None)
    eng._stop_flag = types.SimpleNamespace(is_set=lambda: False)
    eng.survival = types.SimpleNamespace(paused=types.SimpleNamespace(
        set=lambda: None, clear=lambda: None))
    eng.state_data = types.SimpleNamespace(chickened=False)
    eng.input = types.SimpleNamespace(clear_emergency=lambda: None)
    eng.on_state_change = None
    eng.autodiagnose = lambda why: None
    eng._memory_ready = lambda: True
    eng._ensure_runnable_stage = lambda: None
    area_now = [3]
    eng.mem_nav = types.SimpleNamespace(area=lambda: area_now[0])
    eng.runner = types.SimpleNamespace(current_step_index=4)
    eng._paused_route_ctx = None
    eng._user_contradicted = False
    eng._resume_step_index = 0

    # Pause & unpause in same area -> resumes RUN_ROUTE at step 4
    BotEngine.pause(eng)
    BotEngine.resume(eng)
    check("pause/resume without contradiction resumes RUN_ROUTE at step 4",
          eng.state is State.RUN_ROUTE and eng._resume_step_index == 4
          and eng.stage_index == 2,
          (eng.state, eng._resume_step_index, eng.stage_index))

    # Pause, user changes area -> contradicts -> TOWN_PREP at step 0
    eng.state = State.RUN_ROUTE
    eng.runner.current_step_index = 3
    BotEngine.pause(eng)
    area_now[0] = 1
    BotEngine.resume(eng)
    check("pause/resume after area change resets to TOWN_PREP step 0",
          eng.state is State.TOWN_PREP and eng._resume_step_index == 0,
          (eng.state, eng._resume_step_index))


def test_menu_nav_fallback_and_ai_patch_and_starter_warlock():
    clicks = []
    steps = build_navigation_steps(
        offline=True, char_name="TestLock", difficulty="nightmare",
        normal_completed=True)
    ok = execute_navigation(
        steps=steps,
        find_template=lambda name: None,   # 0 templates captured
        click_func=lambda x, y: clicks.append((x, y)),
        grab_func=lambda: "frame",
        should_stop=lambda: False,
        screen_size=(1920, 1080),
        timeout_per_step=0.1,
    )
    check("menu_nav succeeds with 0 templates using screenshot fallback coords",
          ok and len(steps) == 2 and clicks == [(960, 970), (960, 524)],
          (ok, len(steps), clicks))

    clicks_norm = []
    steps_norm = build_navigation_steps(
        offline=True, char_name="Sparky", difficulty="normal",
        normal_completed=False)
    ok_norm = execute_navigation(
        steps=steps_norm,
        find_template=lambda name: None,
        click_func=lambda x, y: clicks_norm.append((x, y)),
        grab_func=lambda: "frame",
        should_stop=lambda: False,
        screen_size=(1920, 1080),
        timeout_per_step=0.1,
    )
    check("menu_nav skips offline/character/difficulty when normal not completed",
          ok_norm and len(steps_norm) == 1
          and steps_norm[0].template == "ui/play"
          and clicks_norm == [(960, 970)],
          (ok_norm, steps_norm, clicks_norm))

    ans = "Here is a fix:\n```json\n{\"config\": {\"nav.wp_prefer_dist\": 42.0}}\n```"
    patch = extract_config_patch(ans)
    eng = types.SimpleNamespace(cfg=BotConfig(), save_profile=lambda: None)
    applied = apply_config_patch(eng, patch)
    check("AI config patch extracts and applies cleanly",
          eng.cfg.nav.wp_prefer_dist == 42.0 and applied == ["nav.wp_prefer_dist=42.0"],
          applied)

    prof = identify(7, 1, [], {0: 15, 2: 20, 3: 25, 1: 20}, "TestLock")
    check("level 1 Warlock with 0 points spent is ranged & supported",
          prof.class_name == "Warlock" and prof.kind == "ranged"
          and prof.support == "yes",
          (prof.class_name, prof.kind, prof.support))


def test_chicken_countdown_ticks_through_pause_and_rejoins():
    import threading
    import time as _time
    from bot.fsm import BotEngine, State

    eng = BotEngine.__new__(BotEngine)
    eng.cfg = BotConfig()
    eng.cfg.chicken_countdown_sec = 0.08
    eng.cfg.auto_new_game = True
    eng._stop_flag = threading.Event()
    eng._pause_flag = threading.Event()
    eng._chicken_deadline = None
    eng._chicken_cancelled = False
    eng._chicken_auto_game = False
    eng.state = State.RUN_ROUTE
    eng.state_data = types.SimpleNamespace(chickened=True, hp_pct=18.0,
                                           chicken_count=1)
    eng.session = types.SimpleNamespace(deaths_avoided=0)
    eng.survival = types.SimpleNamespace(
        paused=threading.Event(),
        out_of_game=lambda: False,
    )
    cleared = []
    eng.input = types.SimpleNamespace(
        yield_if_priority=lambda: False,
        user_control=False,
        clear_emergency=lambda: cleared.append(True),
    )
    eng.autodiagnose = lambda *a, **kw: None
    eng._transition = lambda s: setattr(eng, "state", s)

    attempts = []

    def _fake_attempt():
        attempts.append(True)
        eng._stop_flag.set()
        return True

    eng._attempt_new_game = _fake_attempt

    # Run _loop in a thread; it should enter CHICKEN_COUNTDOWN, set
    # _pause_flag, STILL keep ticking until remaining == 0, call
    # _attempt_new_game() once, increment deaths_avoided once, clear
    # chickened & _pause_flag, and transition to TOWN_PREP.
    t = threading.Thread(target=BotEngine._loop, args=(eng,), daemon=True)
    t.start()
    t.join(timeout=2.0)

    check("chicken countdown ticks past _pause_flag and calls _attempt_new_game",
          len(attempts) == 1 and eng.state is State.TOWN_PREP
          and not eng.state_data.chickened
          and not eng._pause_flag.is_set()
          and eng.session.deaths_avoided == 1
          and len(cleared) >= 1,
          (attempts, eng.state, eng.state_data.chickened,
           eng._pause_flag.is_set(), eng.session.deaths_avoided, cleared))


def test_attempt_new_game_clears_emergency_and_ignores_pause():
    import threading
    from bot.fsm import BotEngine

    eng = BotEngine.__new__(BotEngine)
    eng.cfg = BotConfig()
    eng.cfg.memory_offline_confirmed = True
    eng.cfg.auto_new_game_character = "TestSorc"
    eng.cfg.difficulty = "normal"
    eng._stop_flag = threading.Event()
    eng._pause_flag = threading.Event()
    eng._pause_flag.set()  # pause is set during countdown
    eng._chicken_cancelled = False
    eng.templates = types.SimpleNamespace(find=lambda frame, name: None)
    eng.capture = types.SimpleNamespace(grab=lambda roi: "frame")
    eng.mem_nav = object()
    eng.d2r = types.SimpleNamespace(player=lambda: object())

    emergency = [True]
    clicks = []

    def _click(x, y):
        if emergency[0]:
            return  # simulate emergency_abort silently blocking clicks!
        clicks.append((x, y))

    eng.input = types.SimpleNamespace(
        click=_click,
        clear_emergency=lambda: emergency.__setitem__(0, False),
        emergency_save_and_exit=lambda **kw: None,
    )
    # Note: d2r.player() returns None on first check (already at menu) then object()
    calls = [0]

    def _player():
        calls[0] += 1
        return None if calls[0] == 1 else object()

    eng.d2r = types.SimpleNamespace(player=_player)

    ok = BotEngine._attempt_new_game(eng)
    check("_attempt_new_game clears emergency_abort and clicks PLAY despite _pause_flag",
          ok and not emergency[0] and clicks == [(960, 970)],
          (ok, emergency[0], clicks))


def test_rl_learner_learns_and_persists():
    import tempfile
    from bot.rl_learner import AdaptiveBotLearner, build_combat_features

    with tempfile.TemporaryDirectory() as td:
        brain = os.path.join(td, "ai_brain.json")
        learner = AdaptiveBotLearner(brain_path=brain, alpha=0.05)

        close_feats = build_combat_features(
            hp_pct=45.0, mp_pct=80.0, monster_count=5,
            closest_dist_px=90.0, combat_kind="ranged",
        )
        # Train: aggressive_aoe gets hurt (-2.0), kite_defensive wins (+1.5)
        for _ in range(15):
            learner.record_combat_outcome(
                -2.0, stance="aggressive_aoe", features=close_feats, episode_done=True)
            learner.record_combat_outcome(
                1.5, stance="kite_defensive", features=close_feats, episode_done=True)
            learner.record_combat_outcome(
                0.1, stance="balanced", features=close_feats, episode_done=True)
            learner.record_combat_outcome(
                0.0, stance="support_first", features=close_feats, episode_done=True)

        chosen = learner.select_combat_stance(close_feats)
        learner.record_area_outcome(
            17, "normal", elapsed_sec=60.0, xp_gained=12000, items_picked=2)
        learner.record_area_outcome(
            33, "normal", elapsed_sec=60.0, xp_gained=1000, chickened=True)
        learner.save()

        reloaded = AdaptiveBotLearner(brain_path=brain, alpha=0.05)
        chosen_after = reloaded.select_combat_stance(close_feats)
        best_area = reloaded.best_area([17, 33], "normal")
        summary = reloaded.summary()

        check("RL learner prefers kite_defensive after training and persists across reload",
              chosen == "kite_defensive" and chosen_after == "kite_defensive"
              and best_area == 17 and summary["updates"] == 60,
              (chosen, chosen_after, best_area, summary))


def test_death_recovery_and_corpse_collection():
    import threading
    from bot.survival import SurvivalMonitor, TelemetryState
    from bot.fsm import BotEngine

    cfg = BotConfig()
    state = TelemetryState()
    clicks = []
    exits = []
    dead_flag = [True]

    fake_input = types.SimpleNamespace(
        begin_emergency=lambda: None,
        clear_emergency=lambda: None,
        click=lambda x, y, button="left": clicks.append((x, y, button)),
        tap=lambda k: None,
        emergency_save_and_exit=lambda **kw: (exits.append(True), True)[1],
        priority_pending=threading.Event(),
        emergency_abort=threading.Event(),
    )
    mon = SurvivalMonitor(cfg, fake_input, state, capture=None, telemetry=None)
    mon.is_player_dead = lambda: dead_flag[0]
    mon.verify_out_of_game = lambda: True
    mon.menu_is_visible = lambda: True

    # Simulate clicking Continue clearing the dead state
    def _click_respawn(x, y, button="left"):
        clicks.append((x, y, button))
        if (x, y) == (960, 585):
            dead_flag[0] = False

    fake_input.click = _click_respawn
    mon.trigger_death("test death")

    check("trigger_death clicks Continue (960,585), Save & Exits, and flags dead+chickened",
          (960, 585, "left") in clicks and len(exits) == 1
          and state.dead and state.chickened and state.death_count == 1,
          (clicks, exits, state.dead, state.chickened, state.death_count))

    # Now test corpse collection in town
    corpse_present = [True]
    corpse_clicks = []

    def _corpse():
        if corpse_present[0]:
            return types.SimpleNamespace(x=105.0, y=205.0)
        return None

    def _corpse_click(x, y, button="left"):
        corpse_clicks.append((x, y, button))
        corpse_present[0] = False

    eng = BotEngine.__new__(BotEngine)
    eng._stop_flag = threading.Event()
    eng._pause_flag = threading.Event()
    eng._should_stop = lambda: False
    eng.mem_nav = None
    eng.d2r = types.SimpleNamespace(
        corpse=_corpse,
        player=lambda: types.SimpleNamespace(x=100.0, y=200.0),
        world_to_screen=lambda cx, cy, px, py: (980, 510),
    )
    eng.input = types.SimpleNamespace(click=_corpse_click)
    eng._needs_corpse_pickup = True

    picked = BotEngine._collect_corpse_if_needed(eng)
    check("corpse collection clicks projected corpse and clears flag",
          picked and not eng._needs_corpse_pickup
          and (980, 510, "left") in corpse_clicks,
          (picked, eng._needs_corpse_pickup, corpse_clicks))


def test_act2_quests_enabled_and_scripted():
    from bot.fsm import BotEngine
    from bot.memory.d2r_bosses import QUEST_BOSSES
    from bot.memory.d2r_town import NPCS
    from bot.quests import QuestFacts, stage_for

    expected = {
        "radament", "claim:radament", "horadric_staff",
        "arcane_sanctuary", "summoner", "duriel",
    }
    check("Act 2 quests are enabled in BotEngine.QUESTS_POSSIBLE",
          expected.issubset(BotEngine.QUESTS_POSSIBLE),
          BotEngine.QUESTS_POSSIBLE)
    check("Act 2 bosses & NPCs registered",
          all(k in QUEST_BOSSES for k in ("radament", "summoner", "duriel"))
          and all(n in NPCS for n in ("atma", "drognan", "fara")),
          (list(QUEST_BOSSES), list(NPCS)))

    s1 = stage_for("horadric_staff", QuestFacts(area=40))
    s2 = stage_for("horadric_staff", QuestFacts(area=40, codes={"box"}))
    s3 = stage_for("horadric_staff", QuestFacts(area=40, codes={"box", "msf"}))
    s4 = stage_for("horadric_staff", QuestFacts(area=40, codes={"box", "msf", "vip"}))
    s5 = stage_for("arcane_sanctuary", QuestFacts(area=74))
    check("Act 2 scripted quest stages advance cleanly",
          (s1 and s1.name == "cube" and s1.area == 60
           and s2 and s2.name == "staff" and s2.area == 64
           and s3 and s3.name == "amulet" and s3.area == 61
           # the staff is made in the cube, not by talking to Drognan
           and s4 and s4.kind == "cube" and s4.item == "hst"
           and s5 and s5.name == "journal" and s5.portal_to == 46),
          (s1, s2, s3, s4, s5))

    from bot.planner import QUEST_TITLES
    all_quest_keys = set(QUEST_TITLES)
    check("All Acts 1-5 quests are enabled in BotEngine.QUESTS_POSSIBLE",
          all_quest_keys.issubset(BotEngine.QUESTS_POSSIBLE),
          all_quest_keys - BotEngine.QUESTS_POSSIBLE)
    check("Acts 3-5 bosses & town NPCs registered",
          all(k in QUEST_BOSSES for k in ("mephisto", "izual", "diablo",
                                          "shenk", "nihlathak", "baal"))
          and all(n in NPCS for n in ("ormus", "hratli", "jamella",
                                      "halbu", "malah", "larzuk")),
          (list(QUEST_BOSSES), list(NPCS)))


def test_failed_chicken_dark_hud_breaks_loop():
    import threading
    from bot.survival import SurvivalMonitor, TelemetryState

    cfg = BotConfig()
    state = TelemetryState()
    fake_input = types.SimpleNamespace(
        begin_emergency=lambda: None,
        clear_emergency=lambda: None,
        click=lambda x, y, button="left": None,
        tap=lambda k: None,
        emergency_save_and_exit=lambda **kw: False,
        priority_pending=threading.Event(),
        emergency_abort=threading.Event(),
    )
    mon = SurvivalMonitor(cfg, fake_input, state, capture=None, telemetry=None)
    mon.verify_out_of_game = lambda: False
    mon.menu_is_visible = lambda: False
    mon._screen_orbs_dark = lambda: True

    for _ in range(5):
        mon.trigger_chicken("test stale player")

    check("5 failed chickens with dark orbs & no ESC menu breaks loop into chickened",
          state.chickened and not state.in_game and mon.paused.is_set(),
          (state.chickened, state.in_game, mon.paused.is_set(), mon._failed_chickens))

    # Also test: failed chicken with HP dark & Mana lit (death screen) triggers death recovery
    state2 = TelemetryState()
    death_calls = []
    mon2 = SurvivalMonitor(cfg, fake_input, state2, capture=None, telemetry=None)
    mon2.verify_out_of_game = lambda: False
    mon2.menu_is_visible = lambda: False
    mon2._hp_dark_mana_lit = lambda: True
    mon2.trigger_death = lambda reason="": (
        death_calls.append(reason),
        setattr(state2, "dead", True),
        setattr(state2, "chickened", True),
    )
    mon2.trigger_chicken("test death screen fallback")
    check("failed chicken with HP dark & mana lit triggers trigger_death",
          len(death_calls) == 1 and state2.dead and state2.chickened,
          (death_calls, state2.dead, state2.chickened))


def test_rl_multi_domain_and_smooth_town():
    import tempfile
    from bot.rl_learner import AdaptiveBotLearner
    from bot.memory.d2r_town import MemTown

    with tempfile.TemporaryDirectory() as td:
        brain = os.path.join(td, "ai_brain.json")
        learner = AdaptiveBotLearner(brain_path=brain)

        # Gear outcomes & priority
        learner.record_gear_outcome("r08", "stash")
        learner.record_gear_outcome("r08", "stash")
        learner.record_gear_outcome("cap", "drop")
        learner.record_gear_outcome("cap", "drop")
        learner.record_npc_offset(1, 148, 25.0, -15.0)
        learner.record_area_outcome(17, "normal", elapsed_sec=45.0,
                                    xp_gained=8000, items_picked=3)
        learner.record_town_trip(6.4, done_count=4, failed_count=0)

        # Reload and verify persistence + insights
        reloaded = AdaptiveBotLearner(brain_path=brain)
        s = reloaded.summary()
        imps = reloaded.find_improvements()
        off = reloaded.predict_npc_offset(1, 148)
        check("RL learner tracks gear, town, NPC offsets, areas, and insights across reload",
              reloaded.score_item_priority("r08") > 0.5
              and reloaded.score_item_priority("cap") < 0.0
              and off == (25.0, -15.0)
              and s["gear_efficiency_pct"] > 0.0
              and s["avg_town_sec"] == 6.4
              and len(imps) >= 3,
              (reloaded.score_item_priority("r08"),
               reloaded.score_item_priority("cap"), off, s, imps))

        # Verify MemTown.walk_to uses predicted NPC offset & skips duplicate sleep
        sleeps = []
        moved_goals = []
        units_call = [0]

        class _FakeNav:
            maps = types.SimpleNamespace(
                level_addr=lambda: 1,
                level_rect=lambda addr: (0.0, 0.0, 200.0, 200.0),
            )
            def area(self):
                return 1
            def in_town(self):
                return True
            def move_toward(self, goal, why=""):
                moved_goals.append(goal)
                return types.SimpleNamespace(moved=True, status="moved")

        class _FakeReader:
            def player(self):
                return types.SimpleNamespace(x=100.0, y=100.0)
            def units(self, types_tup, with_stats=False):
                units_call[0] += 1
                if units_call[0] == 1:
                    return []  # first check out of range -> uses learned offset
                return [types.SimpleNamespace(cls=148, x=102.0, y=101.0)]

        mt = MemTown(
            BotConfig(), _FakeReader(),
            input_ctl=types.SimpleNamespace(click=lambda *a, **kw: None),
            capture=None, nav=_FakeNav(),
            sleep=lambda sec: sleeps.append(sec),
        )
        mt.learner = reloaded
        ok = mt.walk_to(1, {148}, near=5.0, timeout=2.0)
        check("MemTown.walk_to uses learned NPC offset (125, 85) with zero extra sleeps",
              ok and moved_goals and moved_goals[0] == (125.0, 85.0) and sleeps == [],
              (ok, moved_goals, sleeps))

        report = reloaded.detailed_report()
        reloaded.reset()
        after_reset = reloaded.summary()
        check("RL detailed_report and reset work cleanly",
              "ONBOARD ADAPTIVE AI BRAIN" in report
              and "Area Performance (UCB1)" in report
              and after_reset["updates"] == 0
              and after_reset["areas_tracked"] == 0,
              (report[:120], after_reset))


def test_sorc_no_melee_after_level_15():
    from bot.combat import SorceressCombat

    cfg = BotConfig()
    clicks = []
    kites = []
    fake_input = types.SimpleNamespace(
        click=lambda x, y, button="left": clicks.append((x, y, button)),
        cast_at=lambda key, x, y: kites.append((key, x, y)),
    )
    combat = SorceressCombat(cfg, fake_input, capture=None, targeting=None)
    combat.skill_known = lambda s: False  # skip buff casts
    combat.mana_now = lambda: 1           # out of mana (< min_cast_mana=3)
    cluster = types.SimpleNamespace(x=1020, y=520, distance_px=100.0, area=10, count=1)
    combat.scan_threats = lambda: [cluster]

    # Level 16 Sorceress (ranged, OOM=1 mana): should walk-kite away, NOT melee monster or cast 24-mana Teleport
    combat.character = types.SimpleNamespace(
        level=16, kind="ranged", attack="fire_bolt", buffs=[])
    combat.begin_engagement()
    combat.tick()
    check("level 16 Sorc out of mana does NOT melee attack monster",
          len(clicks) == 1 and clicks[0][:2] != (1020, 520)
          and len(kites) == 0 and not combat._meleeing,
          (clicks, kites, combat._meleeing))

    # Level 10 Sorceress (<= 15): still allows OOM staff melee
    clicks.clear()
    kites.clear()
    combat.character = types.SimpleNamespace(
        level=10, kind="ranged", attack="fire_bolt", buffs=[])
    combat.begin_engagement()
    combat.tick()
    check("level 10 Sorc out of mana still uses OOM staff melee",
          (1020, 520, "left") in clicks and combat._meleeing,
          (clicks, combat._meleeing))


def test_mana_management_and_memory_resist_tactics():
    from bot.gear import BuildProfile
    from bot.memory.d2r_items import Inventory, OwnedItem, code_to_cls
    from bot.memory.d2r_tactics import Tactics
    from bot.readiness import assess, plan_supplies

    def mk(code, *, mode=0, x=0, y=0, body=0):
        return OwnedItem(
            addr=0, cls=code_to_cls(code), id=100 + x * 10 + y,
            mode=mode, quality=2, flags=0x10, body=body, page=0, x=x, y=y,
        )

    # Wearing sash (2 rows: 2 hp, 1 mp, 1 rv), 900 gold, free bag -> buys bag reserve mp
    items = [
        mk("lbl", mode=1, body=8, x=8),
        mk("tbk", x=9, y=0),
        mk("ibk", x=8, y=0),
        mk("hp1", mode=2, x=0), mk("hp1", mode=2, x=4),
        mk("hp1", mode=2, x=1), mk("hp1", mode=2, x=5),
    ]
    from bot.belt_plan import BAG_RESERVE
    inv = Inventory(items=items, gold=900, level=12, char_class=1)
    need = plan_supplies(inv)
    check("plan_supplies buys belt mp (2) + bag reserve mp",
          need.mp == 2 + BAG_RESERVE["mp"], need.as_dict())

    # 0 mp at 30% mana -> urgent town trip; 1 mp at 30% mana -> proactive town trip
    inv_no_mp = Inventory(items=items, gold=300, level=12, char_class=1)
    r_urgent = assess(inv_no_mp, BuildProfile(), hp_pct=100.0, mana_pct=30.0)
    inv_one_mp = Inventory(items=items + [mk("mp1", mode=2, x=2)],
                           gold=300, level=12, char_class=1)
    r_low = assess(inv_one_mp, BuildProfile(), hp_pct=100.0, mana_pct=30.0)
    check("assess marks empty mp + low mana as urgent and 1 mp + low mana as go_town",
          r_urgent.go_town and r_urgent.urgent and r_low.go_town,
          (r_urgent.as_dict(), r_low.as_dict()))

    # Memory monster resist awareness: deprioritize immune (100% fire res) behind vulnerable target
    class _FakeTacticsReader:
        def units(self):
            return []

        def stats_of(self, addr):
            return {39: 100} if addr == 1001 else {39: 0}

    tactics = Tactics(
        _FakeTacticsReader(),
        addresses=lambda: {101: 1001, 102: 1002},
    )
    t_immune = types.SimpleNamespace(
        unit_id=101, type_id=30, world=(105.0, 100.0), life=50, life_pct=1.0, confidence=1.0
    )
    t_vuln = types.SimpleNamespace(
        unit_id=102, type_id=30, world=(110.0, 100.0), life=50, life_pct=1.0, confidence=1.0
    )
    choice = tactics.choose([t_immune, t_vuln], (100.0, 100.0))
    check("Tactics deprioritizes 100% immune monster behind vulnerable target",
          choice is not None and choice.target.unit_id == 102,
          choice)


def test_barrel_kick_not_death_vitals_scaling_and_bag_reserve():
    from bot.memory.d2r import UNIT_MONSTER, UNIT_PLAYER, Unit
    from bot.memory.d2r_items import Inventory, OwnedItem, code_to_cls
    from bot.memory.d2r_town import MemTown
    from bot.memory.vitals import LEVEL, LIFE, MANA, MAXLIFE, MAXMANA, VitalsSampler
    from bot.readiness import plan_supplies
    from bot.survival import SurvivalMonitor, TelemetryState

    # 1. Player mode 12 is KK (barrel kick), NOT dead; player mode 17 IS dead; monster mode 12 IS dead
    p_kick = Unit(addr=1, type=UNIT_PLAYER, cls=1, id=1, mode=12, stats={LIFE: 150, MAXLIFE: 177})
    p_dead = Unit(addr=2, type=UNIT_PLAYER, cls=1, id=2, mode=17, stats={LIFE: 0, MAXLIFE: 177})
    m_dead = Unit(addr=3, type=UNIT_MONSTER, cls=30, id=3, mode=12, stats={LIFE: 0, MAXLIFE: 50})
    check("Player mode 12 (kick barrel) is NOT dead; mode 17 & monster mode 12 are dead",
          (not p_kick.dead) and p_dead.dead and m_dead.dead,
          (p_kick.dead, p_dead.dead, m_dead.dead))

    # 2. VitalsSampler scales base mana against base->full max mana instead of clamping to naked pool
    sampler = VitalsSampler.__new__(VitalsSampler)
    sampler._addr = 0x1000
    sampler._side = 1
    sampler.health = types.SimpleNamespace(reads=0, failures=0, reacquires=0, last_ok=0.0,
                                           avg_read_ms=0.0, max_read_ms=0.0, in_game=True,
                                           split_seen=0)
    sampler._arrays = lambda addr: (
        {LIFE: 150, MAXLIFE: 150, MANA: 34, MAXMANA: 34, LEVEL: 18},
        {LIFE: 177, MAXLIFE: 177, MANA: 87, MAXMANA: 87, LEVEL: 18},
        1,
    )
    v = VitalsSampler.read_once(sampler)
    check("VitalsSampler scales base mana 34/34 -> 87/87 (100.0%) instead of 39.1%",
          v is not None and v.mana_pct == 100.0 and v.hp_pct == 100.0,
          (v.mana_pct if v else None, v.mana if v else None, v.maxmana if v else None))

    # 3. 490g (empty mp cols) plans 4 belt + 3 bag mp; 300g with full belt plans bag reserve & _needs_akara True
    def mk(code, *, mode=0, x=0, y=0, body=0):
        return OwnedItem(
            addr=0, cls=code_to_cls(code), id=200 + x * 10 + y,
            mode=mode, quality=2, flags=0x10, body=body, page=0, x=x, y=y,
        )

    cols = ("hp", "hp", "mp", "mp")
    base_items = [
        mk("vbl", mode=1, body=8, x=8),
        mk("tbk", x=9, y=0),
        mk("ibk", x=8, y=0),
        mk("hp1", mode=2, x=0), mk("hp1", mode=2, x=4),
        mk("hp1", mode=2, x=1), mk("hp1", mode=2, x=5),
    ]
    inv_490 = Inventory(items=base_items, gold=490, level=18, char_class=1)
    need_490 = plan_supplies(inv_490, columns=cols)
    inv_full_belt = Inventory(
        items=base_items + [mk("mp1", mode=2, x=2), mk("mp1", mode=2, x=6),
                            mk("mp1", mode=2, x=3), mk("mp1", mode=2, x=7)],
        gold=300, level=18, char_class=1,
    )
    need_full = plan_supplies(inv_full_belt, columns=cols)
    mt = MemTown(BotConfig(), reader=None,
                 input_ctl=types.SimpleNamespace(click=lambda *a, **k: None),
                 capture=None, columns=cols)
    from bot.belt_plan import BAG_RESERVE
    from bot.gear import plan_gear
    needs_akara_bag = mt._needs_akara(inv_full_belt, plan_gear(inv_full_belt), need_full)
    check("490g stocks belt+bag mana and full belt @300g triggers _needs_akara for bag reserve",
          need_490.mp == 4 + BAG_RESERVE["mp"] and need_full.mp == BAG_RESERVE["mp"] and needs_akara_bag,
          (need_490.mp, need_full.mp, needs_akara_bag))

    # 4. SurvivalMonitor requires 3 consecutive dead reads & handles press_key('esc') cleanly
    esc_presses = []
    fake_input = types.SimpleNamespace(
        user_control=False,
        begin_emergency=lambda: None,
        clear_emergency=lambda: None,
        click=lambda *a, **k: None,
        press_key=lambda k: esc_presses.append(k),
        emergency_save_and_exit=lambda **kw: True,
    )
    sm = SurvivalMonitor(BotConfig(), fake_input,
                         TelemetryState(hp_pct=90.0, mana_pct=90.0),
                         capture=None, telemetry=None)
    sm.in_town = lambda: False
    sm.out_of_game = lambda: False
    deaths = []
    sm.trigger_death = lambda reason="": deaths.append(reason)
    sm.is_player_dead = lambda: True
    sm._evaluate()
    sm._evaluate()
    check("SurvivalMonitor does not trigger death on 1-2 transient dead reads",
          len(deaths) == 0 and sm._dead_reads == 2, (deaths, sm._dead_reads))
    sm._evaluate()
    check("SurvivalMonitor triggers death on 3rd consecutive dead read",
          len(deaths) == 1, deaths)

    # 5. SurvivalMonitor skips duplicate mana potion while mana is actively ticking up
    import time
    sm.is_player_dead = lambda: False
    sm._last_pot["mana"] = time.monotonic() - 4.0  # past cooldown (3.5s), inside 4.5s regen window
    sm._prev_mana = 20.0
    sm.state.mana_pct = 28.0  # rising from active potion
    drunk = []
    sm._drink = lambda kind, with_shift=False: (drunk.append(kind), True)[1]
    sm._evaluate()
    check("SurvivalMonitor waits instead of double-chugging while mana is ticking up",
          len(drunk) == 0, drunk)


def test_smart_teleport_gating():
    from bot.combat import SorceressCombat
    from bot.memory.d2r import LEVEL, MANA, MAXMANA
    from bot.memory.d2r_nav import MemNavigator

    cfg = BotConfig()
    player_stats = {LEVEL: 18, MANA: 87, MAXMANA: 87}
    fake_reader = types.SimpleNamespace(
        has_skill=lambda s: s == "teleport",
        player=lambda: types.SimpleNamespace(x=100.0, y=100.0, stats=dict(player_stats)),
    )
    nav = MemNavigator.__new__(MemNavigator)
    nav.cfg = cfg
    nav.r = fake_reader
    nav._area = 17  # Burial Grounds (not town)
    nav.stuck = 0

    # Level 18, max mana 87 (<150): skip Teleport for normal exploring & loot, allow when stuck or wall-blocked
    check("lv18 maxmana=87 does NOT Teleport for normal exploration or loot",
          (not nav._can_teleport(why="explore", dist=25.0)
           and not nav._can_teleport(why="loot", dist=25.0)),
          player_stats)
    check("lv18 DOES allow Teleport when wall-blocked or stuck>=1 (mana>=25)",
          nav._can_teleport(why="explore", dist=20.0, force_wall=True),
          player_stats)

    # Situational teleport before mana is stable: tight space or nearby enemies -> teleport; open & safe -> walk
    import numpy as np
    from bot.memory.d2r_map import LocalMap
    open_walk = np.ones((30, 30), dtype=bool)
    open_map = LocalMap(x0=85, y0=85, walk=open_walk, level=np.full((30, 30), 17, dtype=np.int32), rooms=[])
    tight_walk = np.zeros((30, 30), dtype=bool)
    tight_walk[14:16, :] = True  # 2-unit narrow corridor (<45% walkable in 11x11)
    tight_map = LocalMap(x0=85, y0=85, walk=tight_walk, level=np.full((30, 30), 17, dtype=np.int32), rooms=[])
    check("lv18 walks across open ground when no enemies are around",
          not nav._can_teleport(why="explore", dist=22.0, m=open_map),
          player_stats)
    check("lv18 teleports in tight spaces (narrow corridor/doorway)",
          nav._can_teleport(why="explore", dist=22.0, m=tight_map),
          player_stats)
    fake_reader.hostiles = lambda max_dist=12.0: [types.SimpleNamespace(x=104.0, y=100.0)]
    check("lv18 teleports on open ground when enemies are nearby",
          nav._can_teleport(why="explore", dist=22.0, m=open_map),
          player_stats)
    fake_reader.hostiles = lambda max_dist=12.0: []

    # Level 24 with >= 60% mana & dist >= 14: allows Teleport, but blocks short (<14) hops & low mana% (<60%)
    player_stats.update({LEVEL: 24, MANA: 120, MAXMANA: 160})
    check("lv24 maxmana=160 mana=120 allows Teleport for long travel, skips short <14 hops",
          (nav._can_teleport(why="explore", dist=22.0)
           and not nav._can_teleport(why="explore", dist=10.0)
           and not nav._can_teleport(why="loot", dist=22.0)),
          player_stats)
    player_stats[MANA] = 60  # 37.5% < 60%
    check("lv24 blocks non-urgent Teleport when below 60% mana",
          not nav._can_teleport(why="explore", dist=22.0),
          player_stats)

    # Combat kiting: lv18 walks away from medium threats (160px) or low mana (30), teleports when close (90px) & mana>=45
    clicks, casts = [], []
    fake_input = types.SimpleNamespace(
        click=lambda x, y, button="left": clicks.append((x, y, button)),
        cast_at=lambda k, x, y: casts.append((k, x, y)),
    )
    cmb = SorceressCombat(cfg, fake_input, capture=None, targeting=None)
    cmb.skill_known = lambda s: s == "teleport"
    cmb.character = types.SimpleNamespace(level=18, kind="ranged", attack="fire_bolt", buffs=[])
    cmb.hp_pct_now = lambda: 100.0
    cmb.mana_now = lambda: 60
    cmb._kite_from(types.SimpleNamespace(x=1020, y=530, distance_px=160.0))
    check("lv18 walk-kites medium-range threat (160px > 115px)",
          len(clicks) == 1 and len(casts) == 0, (clicks, casts))
    clicks.clear()
    cmb._kite_from(types.SimpleNamespace(x=1020, y=530, distance_px=90.0))
    check("lv18 teleport-kites close threat (90px <= 115px) when mana>=45",
          len(casts) == 1 and casts[0][0] == cfg.keys.teleport, (clicks, casts))
    casts.clear()
    cmb.mana_now = lambda: 30
    cmb._kite_from(types.SimpleNamespace(x=1020, y=530, distance_px=90.0))
    check("walk-kites close threat when mana < 45",
          len(clicks) == 1 and len(casts) == 0, (clicks, casts))


def test_memory_only_no_screen_fallbacks_and_real_xp():
    from bot.memory.d2r import D2RReader, D2RTelemetry, SLOTS, UNIT_SIZE
    from bot.memory.d2r_targets import D2RTargets
    from bot.memory.telemetry import HybridTelemetry
    from bot.survival import SurvivalMonitor, TelemetryState

    # 1. D2RTargets stays available even after 25 player()==None scans (loading/menu)
    dt = D2RTargets(BotConfig(), types.SimpleNamespace(player=lambda: None))
    for _ in range(25):
        dt.scan()
    check("D2RTargets stays available=True after 25 loading-screen scans",
          dt.available and dt._failures == 0, (dt.available, dt._failures))

    # 2. HybridTelemetry(..., memory_only=True) NEVER calls vision.read_hp/read_mana/read_merc
    vision_calls = []
    fake_vision = types.SimpleNamespace(
        read_hp=lambda: (vision_calls.append("hp"), 99.0)[1],
        read_mana=lambda: (vision_calls.append("mana"), 99.0)[1],
        read_merc=lambda: (vision_calls.append("merc"), 99.0)[1],
    )
    fake_mem = types.SimpleNamespace(
        available=True,
        authoritative=True,
        read_hp=lambda: -1.0,
        read_mana=lambda: -1.0,
        can_read_merc=lambda: True,
        read_merc=lambda: 0.0,
    )
    hy = HybridTelemetry(fake_vision, fake_mem, memory_only=True)
    hp, mp, mc = hy.read_hp(), hy.read_mana(), hy.read_merc()
    check("HybridTelemetry memory_only=True returns (-1,-1,0) without calling vision",
          (hp, mp, mc) == (-1.0, -1.0, 0.0) and not vision_calls,
          (hp, mp, mc, vision_calls))

    # 3. D2RReader._pool_raw caches within TTL across multiple scans
    reads = [0]

    class _CountingSrc:
        pid = 1234

        def pointer(self, addr):
            return 0x10000

        def read_or_none(self, addr, size):
            reads[0] += 1
            return b"\x00" * (UNIT_SIZE * SLOTS)

    r = D2RReader(_CountingSrc(), 0x400000)
    r._pool_ttl = 1.0
    r._pool_raw()
    r._pool_raw()
    r._pool_raw()
    check("D2RReader._pool_raw caches unit pool block within TTL (1 ReadProcessMemory call)",
          reads[0] == 1, reads[0])

    # 4. SurvivalMonitor._evaluate treats hp=-1.0 as out of game/loading (no chicken)
    chickens = []
    sm = SurvivalMonitor(
        BotConfig(),
        types.SimpleNamespace(user_control=False),
        TelemetryState(hp_pct=-1.0, mana_pct=-1.0),
        capture=None, telemetry=hy,
    )
    sm.in_town = lambda: False
    sm.out_of_game = lambda: False
    sm.is_player_dead = lambda: False
    sm.trigger_chicken = lambda reason: chickens.append(reason)
    sm._evaluate()
    check("SurvivalMonitor skips chicken when memory returns hp=-1.0 (loading/menu)",
          len(chickens) == 0, chickens)

    # 5. SurvivalMonitor.refill_belt reads BeltView cols/columns without error
    from bot.belt_plan import BeltLayout, BeltView, BeltView
    bv = BeltView.of(2, "hp hp", "hp", "mp mp", "rv")
    sm.belt_layout = BeltLayout(("hp", "hp", "mp", "rv"))
    sm.mem_belt = lambda: bv
    sm.refill_belt()
    check("SurvivalMonitor.refill_belt populates belt_remaining from BeltView",
          sm.state.belt_remaining == {"healing": 3, "mana": 2, "rejuv": 1, "empty": 2},
          sm.state.belt_remaining)


def test_objective_first_quest_navigation():
    from bot.memory.d2r import Unit, UNIT_MONSTER
    from bot.memory.d2r_nav import MemNavigator, NavResult, ROOM_FAIL_LIMIT, RoomRect

    # Fake world in Cold Plains (3) heading to Stony Field (4) or Countess (25)
    p = types.SimpleNamespace(x=100.0, y=100.0)
    distant = Unit(0x2000, UNIT_MONSTER, 10, 10, 1, x=145.0, y=100.0, stats={6: 10, 172: 0})
    boss = Unit(0x3000, UNIT_MONSTER, 45, 11, 1, x=190.0, y=100.0, stats={6: 50, 172: 0})

    class _FakeReader:
        def player(self):
            return p

        def hostiles(self, max_dist=60.0):
            import math
            return [u for u in self._mobs
                    if math.hypot(u.x - p.x, u.y - p.y) <= max_dist]

        def units(self, types=(1,), with_stats=True):
            return []

    class _FakeMaps:
        def game_key(self):
            return None

        def area(self):
            return self._area

        def level_addr(self):
            return 1

        def level_rooms(self, lvl):
            return [RoomRect(101, self._area, 80, 80, 40, 40),
                    RoomRect(102, self._area, 200, 200, 40, 40)]

    r = _FakeReader()
    r._mobs = [distant]
    m = _FakeMaps()
    m._area = 3  # Cold Plains

    nav = MemNavigator(BotConfig(), r, types.SimpleNamespace(), maps=m, sleep=lambda s: None)
    nav.target_area = 25  # Tower Cellar 5
    nav.objective_kind = "boss"
    nav.objective_quest = "countess"
    known_wps = set()
    nav.wp_known = lambda: set(known_wps)  # Cold Plains WP not active yet

    travels = []
    moves = []
    nav.travel = lambda lvl: (travels.append(lvl), NavResult("moved", True, detail=f"travel {lvl}"))[1]
    nav.move_toward = lambda xy, why="": (moves.append((xy, why)), NavResult("moved", True, detail=why))[1]

    # Phase 1 (navtowaypoint): missing WP in entered area -> finds WP first
    res_wp = nav.explore_step()
    check("transit area with uncollected WP collects WP first (navtowaypoint)",
          res_wp.moved and len(moves) == 1 and "waypoint" in moves[0][1] and not travels,
          (res_wp, moves, travels))

    # Phase 2 (navtoquest): once WP is collected, skips remaining rooms &
    # distant mob (45u) and travels straight toward quest target (4)
    known_wps.add(3)
    nav.wp_done.add(3)
    moves.clear()
    res = nav.explore_step()
    check("after WP collected, transit quest mode skips remaining rooms & distant mob (45u) and travels toward target",
          res.moved and len(travels) == 1 and travels[0] == 4 and not moves,
          (res, travels, moves))

    # Even a close mob (10u) is skipped in transit -- go straight for the objective
    blocker = Unit(0x2001, UNIT_MONSTER, 10, 12, 1, x=110.0, y=100.0, stats={6: 10, 172: 0})
    r._mobs = [blocker, distant]
    travels.clear()
    moves.clear()
    res2 = nav.explore_step()
    check("transit quest mode skips even close mob (10u) and keeps travelling",
          res2.moved and len(travels) == 1 and travels[0] == 4 and not moves,
          (res2, moves, travels))

    # In boss target area (25), loaded boss at 90u is prioritized directly, and normal mobs clear up to 90u
    m._area = 25
    r._mobs = [distant, boss]
    moves.clear()
    res3 = nav.explore_step()
    check("boss objective mode targets loaded boss (90u) straight away",
          res3.moved and len(moves) == 1 and "quest boss 45" in moves[0][1],
          (res3, moves))

    r._mobs = [distant]
    moves.clear()
    res4 = nav.explore_step()
    check("boss objective area hunts regular monsters (45u <= 90u) to clear everything there",
          res4.moved and len(moves) == 1 and "monster 10" in moves[0][1],
          (res4, moves))

    # QuestRunner skips _do_clear, _do_loot, and threat-exit in _explore_memory while in transit,
    # and clears all monsters once in the boss target area.
    from bot.quest_runner import Outcome, QuestRunner
    from bot.routes import Kind, Step

    q = QuestRunner.__new__(QuestRunner)
    q.cfg = BotConfig()
    q.input = types.SimpleNamespace(yield_if_priority=lambda: False)
    q.should_stop = lambda: False
    q.mem_nav = nav
    q.mem_objects = None
    q.mem_loot = types.SimpleNamespace(sweep=lambda: 99)
    q.pickit = types.SimpleNamespace(items_picked=0, sweep=lambda: 99)
    q.stats = types.SimpleNamespace(items_picked=0)
    combat_ticks = [0]
    opened_objs = [0]
    q._open_objects = lambda **kw: opened_objs.__setitem__(0, opened_objs[0] + 1)
    q.combat = types.SimpleNamespace(
        scan_threats=lambda: [types.SimpleNamespace(distance_px=80.0)],
        begin_engagement=lambda: None,
        tick=lambda: (combat_ticks.__setitem__(0, combat_ticks[0] + 1), False)[1],
        engage=types.SimpleNamespace(abandoned=False),
    )

    m._area = 3  # back in transit (Cold Plains != 25)
    nav.explore_step = lambda: NavResult("moved", True, detail="transit")
    ticks_now = [0.0]

    def _clock():
        ticks_now[0] += 0.5
        return ticks_now[0]

    q._clock = _clock
    r_clr = q._do_clear(Step(Kind.CLEAR, timeout_sec=10))
    r_loot = q._do_loot(Step(Kind.LOOT))
    r_exp = q._explore_memory(Step(Kind.EXPLORE, "wander", timeout_sec=1.6))
    check("QuestRunner skips _do_clear/_do_loot, takes opportunistic drive-by shot, and keeps moving to objective",
          r_clr.outcome is Outcome.OK and "skipping clear" in r_clr.detail
          and r_loot.outcome is Outcome.OK
          and "on the way to the objective" in r_loot.detail
          and "explored" in r_exp.detail
          and 1 <= combat_ticks[0] <= 2 and opened_objs[0] == 0,
          (r_clr.detail, r_loot.detail, r_exp.detail, combat_ticks[0], opened_objs[0]))

    # Once in boss target area (25), _do_clear and _explore_memory engage all threats
    m._area = 25
    before_boss_ticks = combat_ticks[0]
    r_exp_boss = q._explore_memory(Step(Kind.EXPLORE, "wander", timeout_sec=5.0))
    r_clr_boss = q._do_clear(Step(Kind.CLEAR, timeout_sec=10))
    check("QuestRunner clears all threats once inside the main boss target area",
          "monsters in range" in r_exp_boss.detail and combat_ticks[0] == before_boss_ticks + 1
          and r_clr_boss.detail == "clear",
          (r_exp_boss.detail, combat_ticks[0], before_boss_ticks, r_clr_boss.detail))


def test_character_stats_sheet_hidden_stats_and_gui_tab():
    from bot.memory import d2r as d2r_mod
    from gui.app import BotGUI

    stats = {
        d2r_mod.LEVEL: 42,
        d2r_mod.EXPERIENCE: 12345678,
        d2r_mod.STR: 95,
        d2r_mod.DEX: 50,
        d2r_mod.VIT: 160,
        d2r_mod.ENE: 45,
        d2r_mod.LIFE: 620,
        d2r_mod.MAXLIFE: 650,
        d2r_mod.MANA: 310,
        d2r_mod.MAXMANA: 400,
        d2r_mod.FCR: 105,
        d2r_mod.FHR: 60,
        d2r_mod.FRW: 40,
        d2r_mod.IAS: 20,
        d2r_mod.FBR: 30,
        d2r_mod.MAGIC_FIND: 180,
        d2r_mod.GOLD_FIND: 250,
        d2r_mod.FIRE_RESIST: 75,
        d2r_mod.COLD_RESIST: 65,
        d2r_mod.LIGHT_RESIST: 75,
        d2r_mod.POISON_RESIST: 40,
        d2r_mod.DAMAGE_REDUCED_PCT: 15,
        d2r_mod.CANNOT_BE_FROZEN: 1,
        d2r_mod.ALL_SKILLS: 4,
    }
    p = d2r_mod.Unit(0x1000, d2r_mod.UNIT_PLAYER, 1, 1, 1, stats=stats)
    r = d2r_mod.D2RReader(None, 0)
    r.player = lambda: p
    sheet = r.character_stats_sheet()
    check("character_stats_sheet returns core + hidden FCR/FHR/FRW/IAS/MF/resists & breakpoints",
          sheet["available"]
          and sheet["core"]["level"] == 42
          and sheet["core"]["all_skills"] == 4
          and sheet["hidden"]["fcr"] == 105
          and sheet["hidden"]["fcr_frames"] == 8
          and sheet["hidden"]["fcr_next_bp"] == 200
          and sheet["hidden"]["fhr"] == 60
          and sheet["hidden"]["fhr_frames"] == 8
          and sheet["hidden"]["fhr_next_bp"] == 86
          and sheet["hidden"]["frw"] == 40
          and sheet["hidden"]["ias"] == 20
          and sheet["hidden"]["fbr"] == 30
          and sheet["resistances"]["physical_dr_pct"] == 15
          and sheet["resistances"]["cannot_be_frozen"] is True
          and sheet["magic_combat"]["magic_find"] == 180
          and sheet["magic_combat"]["gold_find"] == 250,
          sheet)
    check("BotGUI defines _tab_char_stats and _repaint_char_stats",
          hasattr(BotGUI, "_tab_char_stats") and hasattr(BotGUI, "_repaint_char_stats"))


def test_element_specific_resist_penalty_and_planner_learner():
    from bot.memory.d2r_tactics import Tactics
    from bot.planner import FarmRule, pick_farm_area
    from bot.rl_learner import AdaptiveBotLearner

    # Fire immune monster vs cold immune monster when casting fire
    unit_stats = {
        0x1: {39: 110, 43: 0},   # fire immune
        0x2: {39: 0, 43: 110},   # cold immune (vulnerable to fire)
    }
    fake_r = types.SimpleNamespace(
        units=lambda: [],
        stats_of=lambda addr: unit_stats.get(addr, {}),
    )
    tac = Tactics(fake_r, addresses=lambda: {1: 0x1, 2: 0x2})
    tac.active_element = "fire"
    p_fire_imm = tac.resist_penalty(1)
    p_cold_imm = tac.resist_penalty(2)
    tac.active_element = "cold"
    p_cold_for_cold = tac.resist_penalty(2)
    check("element-specific resist_penalty penalizes active-element immunity higher",
          p_fire_imm >= 3.0 and p_cold_imm < p_fire_imm and p_cold_for_cold >= 3.0,
          (p_fire_imm, p_cold_imm, p_cold_for_cold))

    import tempfile
    with tempfile.TemporaryDirectory() as td:
        learner = AdaptiveBotLearner(brain_path=os.path.join(td, "b.json"))
        rules = [
            FarmRule(0, 12, 18, 36),
            FarmRule(0, 15, 22, 65),
        ]
        # Make area 65 (Ancient Tunnels) clearly higher value than area 36
        learner.record_area_outcome(65, "normal", elapsed_sec=60.0, xp_gained=20000, items_picked=3)
        learner.record_area_outcome(36, "normal", elapsed_sec=60.0, xp_gained=100, chickened=True)
        picked = pick_farm_area(rules, 0, 16, learner=learner)
        check("pick_farm_area uses learner UCB1 score across overlapping rules",
              picked == 65, picked)


def test_obstacle_flanking_fast_portal_and_shopping():
    import numpy as np
    from bot.memory.d2r_tactics import NO_PROGRESS_CASTS, Tactics, line_clear
    from bot.targeting import Target
    from bot.quest_runner import QuestRunner
    from bot.shopping import budget
    from bot.memory.d2r_items import Inventory

    check("NO_PROGRESS_CASTS lowered to 2 for faster repositioning",
          NO_PROGRESS_CASTS == 2, NO_PROGRESS_CASTS)

    # Wall spanning y=0..38 at x=30: direct line from (22, 34) to (38, 34) blocked,
    # while south around y=40 has clear LOS to (38, 34).
    walk = np.ones((60, 60), dtype=bool)
    walk[0:38, 30] = False
    m = types.SimpleNamespace(x0=0, y0=0, walk=walk)
    tac = Tactics(reader=None, maps=types.SimpleNamespace(local_map=lambda: m))
    tgt = Target(x=0, y=0, kind="monster", confidence=1.0, source="memory",
                 distance_px=150.0, unit_id=99, type_id=19, life_pct=1.0,
                 world=(38.0, 34.0), life=100)
    tac.flags = lambda uid, addr=None: 0
    choice = tac.choose([tgt], (22.0, 34.0))
    check("blocked target produces move Choice with clear-LOS flanking vantage",
          choice is not None and choice.action == "move"
          and choice.vantage is not None and choice.vantage != tgt.world
          and line_clear(walk, 0, 0, choice.vantage, tgt.world) is True,
          (choice,))

    # 2. Fast pre-portal secure_area skips distant mobs and never opens barrels
    q = QuestRunner.__new__(QuestRunner)
    q.cfg = BotConfig()
    far_mob = Target(x=100, y=100, kind="monster", confidence=1.0, source="memory",
                     distance_px=650.0, unit_id=1, type_id=19, life_pct=1.0,
                     world=(50.0, 50.0), life=50)
    ticks = [0]
    opened = [0]
    q.combat = types.SimpleNamespace(
        scan_threats=lambda: [far_mob],
        tick=lambda: ticks.__setitem__(0, ticks[0] + 1) or False,
        begin_engagement=lambda: None,
    )
    q.hp_pct_now = lambda: 100.0
    q._interrupted = lambda: False
    q.mem_loot = None
    q.stats = types.SimpleNamespace(items_picked=0)
    q._open_objects = lambda **kw: opened.__setitem__(0, opened[0] + 1)
    ok_tp = q.secure_area("before portal", fast_for_portal=True)
    check("fast_for_portal secure_area skips far mobs (650px) and barrels",
          ok_tp is True and ticks[0] == 0 and opened[0] == 0,
          (ok_tp, ticks[0], opened[0]))

    # 3. Shopping budget includes stash gold (total_gold)
    inv = Inventory(items=[], level=6, strength=20, dexterity=20,
                    gold=500, gold_stash=3000)
    check("shopping budget includes gold in stash (3500 - reserve)",
          budget(inv) == 3500 - (300 + 150 * 6), budget(inv))


def test_smart_kiting_avoids_packs_elites_and_prefers_clear_ground():
    from bot.combat import SorceressCombat
    from bot.vision import Cluster

    cfg = BotConfig()
    cfg.apply_resolution(1920, 1080)
    kites = []
    fake_input = types.SimpleNamespace(
        click=lambda x, y, button="left": kites.append(("click", x, y)),
        cast_at=lambda k, x, y: kites.append(("cast", x, y)),
    )
    cmb = SorceressCombat(cfg, fake_input, capture=None, targeting=None)
    cmb.skill_known = lambda s: s == "teleport"
    cmb.hp_pct_now = lambda: 100.0
    cmb.mana_now = lambda: 120
    cmb.player_world = lambda: (100.0, 100.0)
    # Mock tactics marking uid=2 as Unique (flags & 0x08)
    cmb.tactics = types.SimpleNamespace(
        flags=lambda uid: 0x08 if uid == 2 else 0,
        local_map=lambda: None,
    )
    # Normal mob right of player (1080, 530); Unique mob directly in opposite
    # direction left of player (650, 530).
    normal_right = types.SimpleNamespace(
        x=1080, y=530, unit_id=1, type_id=19, distance_px=120.0)
    unique_left = types.SimpleNamespace(
        x=650, y=530, unit_id=2, type_id=19, distance_px=310.0)
    cmb._targets = [normal_right, unique_left]

    orig_sleep = sys.modules["bot.combat"].time.sleep
    sys.modules["bot.combat"].time.sleep = lambda s: None
    try:
        cmb._kite_from(Cluster(x=1080, y=530, area=10, count=1, distance_px=120.0))
    finally:
        sys.modules["bot.combat"].time.sleep = orig_sleep
    check("kite avoids unique pack at x=650 by angling vertically off y=530",
          len(kites) == 1 and abs(kites[0][2] - 530) > 120
          and ((kites[0][1] - 650) ** 2 + (kites[0][2] - 530) ** 2) ** 0.5 >= 200,
          kites)

    # Known-clear ground preference: only one pack on the right, up-left vs
    # down-left equidistant from pack, up-left marked visited/clear
    kites.clear()
    cmb._targets = [normal_right]
    # Note: screen north (y < 530) corresponds to smaller (wx + wy) around (100,100)
    cmb.is_clear_ground = lambda wx, wy: True if (wx + wy) < 200.0 else False
    sys.modules["bot.combat"].time.sleep = lambda s: None
    try:
        cmb._kite_from(Cluster(x=1080, y=530, area=10, count=1, distance_px=120.0))
    finally:
        sys.modules["bot.combat"].time.sleep = orig_sleep
    check("kite prefers visited/clear ground (upward on screen, y < 530) over unexplored",
          len(kites) == 1 and kites[0][2] < 530, kites)


def test_skill_tree_dropped_open_and_close():
    import bot.progression as prog
    from bot.progression import ProgressionManager, SORC_SKILLS, UICoords

    class _FakeGame:
        def __init__(self, drop_first_t: bool = True, locked: bool = False):
            self.ui = UICoords()
            self.s = {0: 50, 1: 35, 2: 25, 3: 58, 4: 0, 5: 1, 12: 19}
            self.tree_open = False
            self.char_open = False
            self.tab = 0
            self.keys = []
            self.clicks = []
            self.drop_first_t = drop_first_t
            self.locked = locked
            self.t_count = 0
            self.learned = None

        def press_key(self, k, with_shift=False):
            self.keys.append(k)
            if k == "space":
                self.tree_open = False
                self.char_open = False
            elif k == "t":
                self.t_count += 1
                if self.drop_first_t and self.t_count == 1:
                    return
                self.tree_open = not self.tree_open
            elif k == "c":
                self.char_open = not self.char_open

        def click(self, x, y, button="left"):
            self.clicks.append((x, y))
            if not self.tree_open or self.locked:
                return
            for i, (tx, ty) in enumerate(self.ui.tree_tabs):
                if abs(x - tx) < 20 and abs(y - ty) < 15:
                    self.tab = i
                    return
            # any Sorceress cell (2026-12-17: the plan comes from the build
            # guide, so the level-19 skill is the guide's, not Fire Ball)
            for name, cell in SORC_SKILLS.items():
                sx, sy = self.ui.skill_plus_xy(cell)
                if (cell.tree == self.tab and abs(x - sx) < 25
                        and abs(y - sy) < 25 and self.s[5] > 0):
                    self.s[5] -= 1
                    self.learned = name
                    return

        def stats(self):
            return dict(self.s)

    orig_sleep = prog.time.sleep
    prog.time.sleep = lambda s: None
    try:
        # 1. Dropped initial 't' at level 19 -> retry re-opens, spends the plan's point, closes tree
        cfg = BotConfig()
        cfg.auto_spend_points = True
        g1 = _FakeGame(drop_first_t=True, locked=False)
        pm1 = ProgressionManager(cfg, g1)
        pm1.mem_stats = g1.stats
        want = prog.choose_skills(pm1.plan, 19, 1)[0]
        spent = pm1.spend_all(19)
        check("level 19 dropped initial T recovers, spends the plan's skill, "
              "and closes tree",
              spent == 1 and g1.s[5] == 0 and g1.learned == want
              and not g1.tree_open and not g1.char_open and "space" in g1.keys,
              (spent, g1.s, g1.learned, g1.tree_open, g1.keys))

        # 2. Failed skill click (e.g. prereq locked) still leaves skill tree and char panels closed
        g2 = _FakeGame(drop_first_t=True, locked=True)
        pm2 = ProgressionManager(cfg, g2)
        pm2.mem_stats = g2.stats
        spent2 = pm2.spend_all(19)
        check("failed skill click closes skill tree & char screen via clear_screen",
              spent2 == 0 and g2.s[5] == 1 and not g2.tree_open and not g2.char_open
              and g2.keys[-1] == "space",
              (spent2, g2.s, g2.tree_open, g2.char_open, g2.keys))
    finally:
        prog.time.sleep = orig_sleep


def test_act2_sewers_warp_and_maggot_lair_corridor():
    import numpy as np
    from bot.memory.d2r_map import LocalMap
    from bot.memory.d2r_nav import MemNavigator, NavResult, ROOM_FAIL_LIMIT, distance_field, route_hop

    # 1. Act 2 warp links route Lut Gholein (40) -> Sewers Level 1 (47) and Far Oasis (43) -> Maggot Lair 1 (62)
    h_sewers = route_hop(40, 49)
    h_maggot = route_hop(43, 64)
    check("route_hop connects Lut Gholein -> Sewers 1 (warp) and Far Oasis -> Maggot Lair 1 (warp)",
          h_sewers == (47, "warp") and h_maggot == (62, "warp"),
          (h_sewers, h_maggot))

    # 2. explore_step in Lut Gholein (40) targeting Sewers 3 (49) travels to Sewers 1 (47), not Rocky Waste (41)
    r = types.SimpleNamespace(player=lambda: types.SimpleNamespace(x=100.0, y=100.0, stats={}))
    m = types.SimpleNamespace(game_key=lambda: None, area=lambda: 40)
    nav = MemNavigator(BotConfig(), r, types.SimpleNamespace(), maps=m, sleep=lambda s: None)
    nav.target_area = 49
    travels = []
    nav.travel = lambda lvl: (travels.append(lvl), NavResult("moved", True, detail=f"travel {lvl}"))[1]
    res = nav.explore_step()
    check("explore_step in Lut Gholein for Radament takes Sewers warp (47), not Rocky Waste (41)",
          res.moved and travels == [47], (res, travels))

    # 3. Narrow 2-cell Maggot Lair corridor: erode(walk) is all False, _toward falls back to raw walk
    walk = np.zeros((30, 30), dtype=bool)
    walk[14:16, 2:28] = True
    lm = LocalMap(x0=100, y0=100, walk=walk, level=np.full((30, 30), 62, dtype=np.int32), rooms=[])
    p = types.SimpleNamespace(x=104.5, y=114.5, stats={})
    start = lm.cell(p.x, p.y)
    safe = nav._walk_grid(lm, start)
    dist = distance_field(safe, start)
    followed = []
    nav._follow = lambda mp, pl, wk, ds, goal_cell, why: (
        followed.append(goal_cell), NavResult("moved", True, detail="ok")
    )[1]
    nav._toward(lm, p, safe, dist, (125.5, 114.5), "maggot")
    check("_toward falls back to raw m.walk in 2-cell Maggot Lair corridors",
          followed == [(25, 14)], followed)


def test_act1_to_5_npcs_and_act2_potion_vendor():
    from bot.fsm import BotEngine
    from bot.memory.d2r_items import Inventory, OwnedItem, code_to_cls
    from bot.memory.d2r_town import ACT_NPCS, CAIN_CLASSES, MemTown, NPCS
    from bot.planner import DEFAULT_QUESTS

    # 1. All 5 acts have potions, scrolls, repair, merc NPCs, and every quest NPC is in NPCS
    all_roles_ok = all(
        set(ACT_NPCS[a].keys()) == {"potions", "scrolls", "repair", "merc"}
        and all(n in NPCS for n in ACT_NPCS[a].values())
        for a in (1, 2, 3, 4, 5)
    )
    quest_npcs = {npc for npc, _ in BotEngine.QUEST_CLAIMS.values()} | {
        q.npc for q in DEFAULT_QUESTS if q.npc
    }
    check("Acts 1-5 town roles and all quest reward NPCs are configured in NPCS",
          all_roles_ok
          and quest_npcs.issubset(set(NPCS.keys()))
          and {"hp", "mp", "tsc", "isc"}.issubset(NPCS["drognan"]["sells"])
          and {"hp", "mp"}.issubset(NPCS["lysander"]["sells"])
          and MemTown.MERC_NPCS == {1: "kashya", 2: "greiz", 3: "asheara", 4: "tyrael", 5: "qual_kehk"}
          and MemTown._npc_classes("cain") == CAIN_CLASSES,
          (ACT_NPCS, sorted(quest_npcs - set(NPCS.keys())), MemTown.MERC_NPCS))

    # 2. In Act 2 (Lut Gholein, area 40), MemTown.run buys potions from Drognan (and falls back to Lysander if needed)
    inv = Inventory(
        items=[
            OwnedItem(addr=0, cls=code_to_cls("vbl"), id=3, mode=1, quality=2, flags=0x10,
                      body=8, page=0, x=8, y=0),
            OwnedItem(addr=0, cls=code_to_cls("tbk"), id=1, mode=0, quality=2, flags=0x10,
                      body=0, page=0, x=9, y=0, stats={70: 10}),
            OwnedItem(addr=0, cls=code_to_cls("ibk"), id=2, mode=0, quality=2, flags=0x10,
                      body=0, page=0, x=8, y=0, stats={70: 10}),
        ],
        gold=1000, level=19, char_class=1,
    )
    opened = []
    bought = []
    mt = MemTown(BotConfig(), reader=None,
                 input_ctl=types.SimpleNamespace(click=lambda *a, **k: None),
                 capture=None,
                 nav=types.SimpleNamespace(area=lambda: 40, in_town=lambda: True))
    mt.inv = lambda: inv
    mt._focus = lambda: None
    mt.close_panels = lambda: None
    mt._gold = lambda: 1000
    mt._wants_shop = lambda i: False
    mt.merc_needed = lambda: False
    mt.merc_gear = lambda r: 0
    mt.open_trade = lambda npc, tries=3, once_per_game=False: (opened.append(npc), 0x1000)[1]
    mt.buy = lambda addr, codes, count, rep, shift_ok=True: (bought.append((opened[-1], codes, count)), 0)[1]
    mt.run()
    check("Act 2 town trip buys HP & MP potions from Drognan",
          opened == ["drognan"] and any(b[0] == "drognan" for b in bought),
          (opened, bought))

    opened.clear()
    bought.clear()
    mt.open_trade = lambda npc, tries=3, once_per_game=False: (
        opened.append(npc), None if npc == "drognan" else 0x1000
    )[1]
    mt.run()
    check("Act 2 town trip falls back to Lysander for potions if Drognan fails",
          opened == ["drognan", "lysander"] and any(b[0] == "lysander" for b in bought),
          (opened, bought))


def test_dead_player_unit_and_survival_death_priority():
    import struct
    import threading
    from bot.memory.d2r import D2RReader, U_MODE, U_PATH, U_SIDE, U_TYPE, UNIT_PLAYER, UNIT_SIZE
    from bot.survival import SurvivalMonitor, TelemetryState

    # 1. D2RReader._player_at still returns dead player (mode=17) even with zero path/missing MAXLIFE
    raw = bytearray(UNIT_SIZE)
    struct.pack_into("<I", raw, U_TYPE, UNIT_PLAYER)
    struct.pack_into("<I", raw, U_MODE, 17)
    struct.pack_into("<Q", raw, U_SIDE, 1)
    struct.pack_into("<Q", raw, U_PATH, 0)
    r = D2RReader.__new__(D2RReader)
    r.src = types.SimpleNamespace(read_or_none=lambda a, n: bytes(raw))
    r.stats_of = lambda addr: {}
    r._position = lambda path: None
    u = D2RReader._player_at(r, 0x1000)
    check("D2RReader._player_at returns dead player unit even when path/stats are cleared",
          u is not None and u.dead and (u.x, u.y) == (0.0, 0.0),
          (u,))

    # 2. SurvivalMonitor._evaluate checks is_player_dead BEFORE out_of_game
    cfg = BotConfig()
    state = TelemetryState(hp_pct=-1.0, mana_pct=-1.0)
    deaths = []
    fake_input = types.SimpleNamespace(
        user_control=False,
        begin_emergency=lambda: None,
        clear_emergency=lambda: None,
        click=lambda *a, **k: None,
        tap=lambda *a, **k: None,
        emergency_save_and_exit=lambda **kw: True,
        priority_pending=threading.Event(),
        emergency_abort=threading.Event(),
    )
    mon = SurvivalMonitor(cfg, fake_input, state, capture=None, telemetry=None)
    mon.mem_in_game = lambda: False
    mon._gone_since = 0.0
    mon._gone_checked = 1e18  # force out_of_game() == True
    mon.is_player_dead = lambda: True
    mon.trigger_death = lambda reason="": deaths.append(reason)
    for _ in range(3):
        mon._evaluate()
    check("SurvivalMonitor detects dead player even if out_of_game() would be True",
          len(deaths) == 1, deaths)


def test_town_exit_sweeps_lut_gholein_when_rocky_waste_unloaded():
    import numpy as np
    from bot.memory.d2r_map import LocalMap, RoomRect
    from bot.memory.d2r_nav import MemNavigator, NavResult, ROOM_FAIL_LIMIT

    walk = np.ones((30, 30), dtype=bool)
    lm = LocalMap(x0=100, y0=100, walk=walk,
                  level=np.full((30, 30), 40, dtype=np.int32), rooms=[])
    r = types.SimpleNamespace(
        player=lambda: types.SimpleNamespace(x=105.0, y=105.0, stats={}),
    )
    m = types.SimpleNamespace(
        game_key=lambda: None,
        area=lambda: 40,
        local_map=lambda: lm,
        levels=lambda: {},
        level_addr=lambda: 0x100,
        level_rooms=lambda addr: (
            [RoomRect(1, 40, 100, 100, 10, 10), RoomRect(2, 40, 150, 150, 10, 10)]
            if addr == 0x100 else []
        ),
    )
    nav = MemNavigator(BotConfig(), r, types.SimpleNamespace(), maps=m, sleep=lambda s: None)
    goals = []
    nav._toward = lambda mp, pl, wk, ds, goal, why: (
        goals.append((goal, why)), NavResult("moved", True, detail=why)
    )[1]
    res = nav.goto_level(41)  # Rocky Waste not loaded yet from Lut Gholein (40)
    check("goto_level(41) in Lut Gholein sweeps town rooms instead of blocking when Rocky Waste is unloaded",
          res.moved and len(goals) == 1 and "looking for Rocky Waste" in goals[0][1],
          (res, goals))

    # When map memory provides border rooms (Room2._near_room2), go straight to border rooms (never sweep interior)
    nav2 = MemNavigator(BotConfig(), r, types.SimpleNamespace(), maps=m, sleep=lambda s: None)
    b1 = RoomRect(10, 40, 200, 100, 10, 10)
    b2 = RoomRect(11, 40, 260, 100, 10, 10)
    nav2.warp_rooms = lambda tgt: [b1, b2] if tgt == 41 else []
    goals2 = []
    nav2._toward = lambda mp, pl, wk, ds, goal, why: (
        goals2.append((goal, why)), NavResult("blocked", False, detail=why)
    )[1]
    nav2.goto_level(41)
    nav2.room_fail[b1.addr] = ROOM_FAIL_LIMIT  # simulate wall blocking b1 -> advances to b2
    nav2.goto_level(41)
    check("goto_level(41) uses map-memory border rooms directly and advances if first border room is walled",
          len(goals2) == 2 and goals2[0][0] == b1.center and goals2[1][0] == b2.center
          and "border" in goals2[0][1],
          goals2)


def test_lut_gholein_nav_and_town_survival_fixes():
    import math
    import time
    import numpy as np
    from bot.belt_plan import BeltLayout, BeltView
    from bot.memory.d2r import UNIT_OBJECT
    from bot.memory.d2r_map import LocalMap, RoomRect
    from bot.memory.d2r_nav import MemNavigator, NavResult, ROOM_FAIL_LIMIT
    from bot.memory.d2r_town import MemTown
    from bot.survival import SurvivalMonitor, TelemetryState
    from tests.test_town import SimGame, make_town

    # 1a. MemTown.walk_to keeps walking toward a learned predicted waypoint across multiple steps
    pos = [100.0, 100.0]
    moves_log = []
    maps_mock = types.SimpleNamespace(
        level_addr=lambda: 0x100,
        level_rect=lambda addr: (80.0, 80.0, 80.0, 80.0),  # center = (120, 120)
    )

    def _move_pred(goal, why=""):
        moves_log.append((goal, why))
        dx, dy = goal[0] - pos[0], goal[1] - pos[1]
        d = math.hypot(dx, dy)
        step = min(20.0, d)
        if d > 0:
            pos[0] += dx / d * step
            pos[1] += dy / d * step
        return NavResult("moved", True, detail=why)

    nav_pred = types.SimpleNamespace(
        _game=1, area=lambda: 40, in_town=lambda: True,
        maps=maps_mock, wp_coords={}, move_toward=_move_pred)
    reader_pred = types.SimpleNamespace(
        player=lambda: types.SimpleNamespace(x=pos[0], y=pos[1]),
        units=lambda utypes, with_stats=False: (
            [types.SimpleNamespace(cls=156, id=1, x=200.0, y=200.0)]
            if math.hypot(200.0 - pos[0], 200.0 - pos[1]) < 45.0 else []),
    )
    mt_pred = MemTown(BotConfig(), reader_pred,
                      types.SimpleNamespace(click=lambda *a, **k: None),
                      capture=None, nav=nav_pred, sleep=lambda s: None)
    mt_pred.learner = types.SimpleNamespace(
        predict_npc_offset=lambda area, c: (80.0, 80.0) if c == 156 else None,
        record_npc_offset=lambda *a: None)
    mt_pred._click_world = lambda *a, **k: None
    ok_pred = mt_pred.walk_to(UNIT_OBJECT, {156}, near=5.0, timeout=5.0)
    pred_calls = [g for g in moves_log if g[1] == "town npc/wp"]
    check("MemTown.walk_to persists predicted learned NPC/waypoint goal across multiple steps",
          ok_pred and len(pred_calls) >= 3 and all(g[0] == (200.0, 200.0) for g in pred_calls),
          (ok_pred, pred_calls))

    # 1b. MemTown.walk_to advances past a blocked search point after 3 stalled attempts
    pos_b = [100.0, 100.0]
    search_goals = []

    def _move_stalled(goal, why=""):
        search_goals.append(goal)
        return NavResult("blocked", False, detail=why)

    nav_blk = types.SimpleNamespace(
        _game=1, area=lambda: 40, in_town=lambda: True,
        maps=types.SimpleNamespace(level_addr=lambda: 0x100, level_rect=lambda a: (0, 0, 1, 1)),
        wp_coords={}, move_toward=_move_stalled)
    reader_blk = types.SimpleNamespace(
        player=lambda: types.SimpleNamespace(x=pos_b[0], y=pos_b[1]),
        units=lambda utypes, with_stats=False: [],
    )
    mt_blk = MemTown(BotConfig(), reader_blk,
                     types.SimpleNamespace(click=lambda *a, **k: None),
                     capture=None, nav=nav_blk, sleep=lambda s: None)
    mt_blk._town_search_points = lambda: [(150.0, 150.0), (220.0, 150.0)]
    mt_blk._click_world = lambda *a, **k: None
    ok_blk = mt_blk.walk_to(UNIT_OBJECT, {156}, near=5.0, timeout=0.4)
    check("MemTown.walk_to advances past a walled/stalled town search point",
          (not ok_blk) and (150.0, 150.0) in search_goals and (220.0, 150.0) in search_goals,
          search_goals[:10])

    # 2. MemNavigator.goto_level(41) skips walled border room and stops oscillating after 4 stalls
    walk = np.ones((80, 80), dtype=bool)
    walk[:, 40] = False  # solid vertical wall at x=140
    lm = LocalMap(x0=100, y0=100, walk=walk,
                  level=np.full((80, 80), 40, dtype=np.int32), rooms=[])
    b_walled = RoomRect(10, 40, 150, 130, 20, 20)     # center (160, 140) behind wall
    b_reachable = RoomRect(11, 40, 100, 100, 10, 10)  # center (105, 105) left of wall, >22 away
    m_nav = types.SimpleNamespace(
        game_key=lambda: None, area=lambda: 40, local_map=lambda: lm,
        levels=lambda: {}, level_addr=lambda: 0x100,
        level_rooms=lambda a: [RoomRect(12, 40, 100, 170, 10, 10)],
    )
    r_nav = types.SimpleNamespace(
        player=lambda: types.SimpleNamespace(x=110.5, y=140.5, area=40),
        world_to_screen=lambda wx, wy, px, py: (960, 540),
        units=lambda *a, **k: [], objects=lambda: [], warps=lambda: [],
    )
    nav_w = MemNavigator(BotConfig(), r_nav, types.SimpleNamespace(), maps=m_nav, sleep=lambda s: None)
    nav_w.warp_rooms = lambda tgt: [b_walled, b_reachable] if tgt == 41 else []
    goals_w = []
    nav_w._toward = lambda mp, pl, wk, ds, goal, why: (
        goals_w.append((goal, why)), NavResult("moved", True, detail=why)
    )[1]
    nav_w.goto_level(41)
    check("goto_level(41) immediately skips border room whose center is behind a wall",
          len(goals_w) == 1 and goals_w[0][0] == b_reachable.center
          and nav_w.room_fail[b_walled.addr] >= ROOM_FAIL_LIMIT,
          (goals_w, dict(nav_w.room_fail)))

    # 2b. Oscillating with moved=True toward a border room outside local map falls through to sweep after 4 stalls
    b_far = RoomRect(20, 40, 220, 100, 10, 10)  # outside lm
    osc_pos = [110.5, 140.5]
    r_osc = types.SimpleNamespace(
        player=lambda: types.SimpleNamespace(x=osc_pos[0], y=osc_pos[1], area=40),
        world_to_screen=lambda wx, wy, px, py: (960, 540),
        units=lambda *a, **k: [], objects=lambda: [], warps=lambda: [],
    )
    nav_osc = MemNavigator(BotConfig(), r_osc, types.SimpleNamespace(), maps=m_nav, sleep=lambda s: None)
    nav_osc.warp_rooms = lambda tgt: [b_far] if tgt == 41 else []
    goals_osc = []

    def _osc_toward(mp, pl, wk, ds, goal, why):
        goals_osc.append((goal, why))
        osc_pos[0] = 111.0 if osc_pos[0] < 110.8 else 110.5
        return NavResult("moved", True, detail=why)

    nav_osc._toward = _osc_toward
    for _ in range(5):
        nav_osc.goto_level(41)
    check("goto_level(41) detects oscillating border progress and falls back to town sweep",
          len(goals_osc) == 5 and all("border" in g[1] for g in goals_osc[:4])
          and "looking for Rocky Waste" in goals_osc[4][1],
          goals_osc)

    # 3. SurvivalMonitor must NOT chicken inside town even with a stale False _town_cache
    cfg = BotConfig()
    cfg.survival.chicken_hp_pct = 30.0
    cfg.survival.rejuv_hp_pct = 50.0
    cfg.survival.heal_hp_pct = 75.0
    cfg.survival.dry_run = True
    state = TelemetryState(hp_pct=41.9, mana_pct=100.0, merc_hp_pct=100.0)
    chickened = []
    inp = types.SimpleNamespace(
        user_control=False, press_key=lambda *a, **k: None,
        begin_emergency=lambda: None,
        emergency_save_and_exit=lambda **kw: chickened.append("exit") or True,
    )
    tel = types.SimpleNamespace(
        read_hp=lambda: 41.9, read_mana=lambda: 100.0, read_merc=lambda: 100.0,
        memory=None,
    )
    mon = SurvivalMonitor(cfg, inp, state, capture=types.SimpleNamespace(), telemetry=tel)
    mon.belt = types.SimpleNamespace(
        available=lambda *a, **k: None,
        state=types.SimpleNamespace(summary=lambda: "empty"),
        _last_read=0.0,
    )
    mon.mem_belt = lambda: BeltView.of(3, "", "", "", "")
    mon.belt_layout = BeltLayout(("hp", "hp", "mp", "mp"))
    mon.in_town = lambda: True
    mon._town_cache = (time.monotonic(), False)  # simulate stale menu-time cache
    mon._evaluate()
    check("SurvivalMonitor does not chicken at 41.9% HP with empty belt when in_town() is True",
          not state.chickened and not chickened,
          (state.chickened, chickened))

    # 4. MemTown.has_work and MemTown.run heal at act healer (Fara in Act 2) when HP < 85%
    g = SimGame()
    g.gold = 0
    g.level = 21
    g.add("lbl", mode=1, body=8, x=8)
    g.add("tbk", x=9, y=0, stats={70: 5})
    g.add("ibk", x=8, y=0, stats={70: 5})
    mt_h = make_town(g)
    mt_h.log_path = os.path.join(tempfile.mkdtemp(), "heal.jsonl")
    mt_h.nav = types.SimpleNamespace(_game=1, area=lambda: 40, in_town=lambda: True)
    hp_state = [80]
    mt_h.r = types.SimpleNamespace(
        player=lambda: types.SimpleNamespace(x=10.0, y=10.0, stats={6: hp_state[0], 7: 200}),
        units=lambda *a, **k: [],
        world_to_screen=lambda wx, wy, px, py: (960, 540),
    )
    talked = []

    def _fake_talk(npc, tries=3):
        talked.append(npc)
        hp_state[0] = 200
        return True

    mt_h.talk = _fake_talk
    has_w = mt_h.has_work()
    rep_h = mt_h.run()
    check("MemTown.has_work and MemTown.run visit Act 2 healer Fara when HP < 85%",
          has_w and talked == ["fara"] and any("healed at Fara" in d for d in rep_h.done),
          (has_w, talked, rep_h.done, rep_h.failed))


def test_difficulty_detection_and_selection_recovery():
    import threading
    import time as _time
    import cv2
    import numpy as np
    from bot.fsm import BotEngine
    from bot.menu_nav import (
        detect_ingame_difficulty,
        is_loading_screen,
        build_navigation_steps,
        execute_navigation,
    )
    from bot.planner import CharProgress

    # 1. Live HUD difficulty detection on real screenshots + synthetic nightmare
    hell_path = os.path.join("dist", "diagnostics", "20261121-061809-start", "01_screen.png")
    if os.path.isfile(hell_path):
        im_hell = cv2.imread(hell_path)
        check("detect_ingame_difficulty reads Hell from live HUD screenshot",
              detect_ingame_difficulty(im_hell) == "hell",
              detect_ingame_difficulty(im_hell))

    norm_path = os.path.join("dist", "diagnostics", "20261119-141526-start", "01_screen.png")
    if os.path.isfile(norm_path):
        im_norm = cv2.imread(norm_path)
        check("detect_ingame_difficulty reads Normal from live HUD screenshot",
              detect_ingame_difficulty(im_norm) == "normal",
              detect_ingame_difficulty(im_norm))

    menu_path = os.path.join("dist", "templates", "Rejoin resources", "Screenshot 2026-11-16 133249.png")
    if os.path.isfile(menu_path):
        im_menu = cv2.imread(menu_path)
        check("detect_ingame_difficulty returns None and is_loading_screen is False on menu",
              detect_ingame_difficulty(im_menu) is None and not is_loading_screen(im_menu),
              (detect_ingame_difficulty(im_menu), is_loading_screen(im_menu)))

    # Synthetic 1920x1080 HUD with L1 clock, L2 area, L3 wide Nightmare bar
    syn = np.zeros((1080, 1920, 3), dtype=np.uint8)
    syn[:, :, :] = (40, 40, 40)  # bright enough not to look like black loading screen
    hud_col = (109, 165, 183)    # D2R parchment-gold HSV (H~22, S~103, V~183)
    syn[40:54, 1800:1890] = hud_col   # L1 clock (w=90, rx=1889)
    syn[65:79, 1750:1891] = hud_col   # L2 area (w=141, rx=1890)
    syn[90:103, 1670:1893] = hud_col  # L3 wide Nightmare text (w=223, rx=1892)
    check("detect_ingame_difficulty reads Nightmare on wide line 3 HUD",
          detect_ingame_difficulty(syn) == "nightmare",
          detect_ingame_difficulty(syn))
    check("detect_ingame_difficulty handles None and string mocks safely",
          detect_ingame_difficulty(None) is None
          and detect_ingame_difficulty("frame") is None
          and not is_loading_screen("frame"),
          detect_ingame_difficulty(None))

    black_load = np.zeros((1080, 1920, 3), dtype=np.uint8)
    door_load = np.full((1080, 1920, 3), 2, dtype=np.uint8)
    door_load[200:800, 750:1150] = 90  # bright center door, black sidebars
    check("is_loading_screen detects black and door loading screens",
          is_loading_screen(black_load) and is_loading_screen(door_load),
          (is_loading_screen(black_load), is_loading_screen(door_load)))

    # 2. execute_navigation uses hotkey first and skips fallback click if loading starts
    keys_pressed = []
    clicks_load = []
    grab_frames = [np.full((1080, 1920, 3), 60, dtype=np.uint8)] * 2 + [black_load]
    steps = build_navigation_steps(offline=True, char_name="Sorceress", difficulty="hell", normal_completed=True)
    ok_hk = execute_navigation(
        steps=steps,
        find_template=lambda name: None,
        click_func=lambda x, y: clicks_load.append((x, y)),
        grab_func=lambda: grab_frames.pop(0) if grab_frames else black_load,
        should_stop=lambda: False,
        screen_size=(1920, 1080),
        timeout_per_step=0.1,
        press_key_func=lambda k: keys_pressed.append(k),
        in_game_check=lambda: False,
    )
    check("execute_navigation uses 'h' hotkey and omits (960, 592) click once loading starts",
          ok_hk and keys_pressed == ["h"] and clicks_load == [(960, 970)],
          (ok_hk, keys_pressed, clicks_load))

    # 3. execute_navigation falls back to (960, 592) if still on bright menu after hotkey
    keys_pressed2 = []
    clicks_fb = []
    bright_menu = np.full((1080, 1920, 3), 65, dtype=np.uint8)
    ok_fb = execute_navigation(
        steps=steps,
        find_template=lambda name: None,
        click_func=lambda x, y: clicks_fb.append((x, y)),
        grab_func=lambda: bright_menu,
        should_stop=lambda: False,
        screen_size=(1920, 1080),
        timeout_per_step=0.1,
        press_key_func=lambda k: keys_pressed2.append(k),
        in_game_check=lambda: False,
    )
    check("execute_navigation clicks Hell fallback (960, 592) when hotkey leaves menu open",
          ok_fb and keys_pressed2 == ["h"] and clicks_fb == [(960, 970), (960, 592)],
          (ok_fb, keys_pressed2, clicks_fb))

    # 4. Matriarch with normal:baal done + quest_points=12 + cfg.difficulty="normal" still triggers Normal difficulty step
    eng = BotEngine.__new__(BotEngine)
    eng.cfg = BotConfig()
    eng.cfg.memory_offline_confirmed = True
    eng.cfg.difficulty = "normal"
    eng._stop_flag = threading.Event()
    eng._pause_flag = threading.Event()
    eng._chicken_cancelled = False
    eng.templates = types.SimpleNamespace(find=lambda frame, name: None)
    eng.capture = types.SimpleNamespace(grab=lambda roi: bright_menu)
    eng.mem_nav = object()
    eng._char_progress = CharProgress(difficulty=0, done=["normal:baal"])
    eng.character = types.SimpleNamespace(name="Sorceress", level=99, quest_points=12)
    eng._last_character_name = lambda: "Sorceress"

    p_calls = [0]

    def _player_matriarch():
        p_calls[0] += 1
        # call 1: initial in-game check (already at menu -> None)
        # call 2: before hotkey on step 5 (menu -> None)
        # call 3+: entered game once 'r' pressed!
        return object() if "r" in eng_keys else None

    eng.d2r = types.SimpleNamespace(player=_player_matriarch)
    eng_keys = []
    eng_clicks = []
    eng.input = types.SimpleNamespace(
        click=lambda x, y: eng_clicks.append((x, y)),
        press_key=lambda k: eng_keys.append(k),
        clear_emergency=lambda: None,
        emergency_save_and_exit=lambda **kw: None,
    )
    ok_mat = BotEngine._attempt_new_game(eng)
    check("_attempt_new_game triggers Normal difficulty step for completed Matriarch even when cfg.difficulty='normal'",
          ok_mat and eng_keys == ["r"] and eng_clicks == [(960, 970)],
          (ok_mat, eng_keys, eng_clicks))

    # 5. Post-Play retry recovers even if initial normal_completed was False
    eng2 = BotEngine.__new__(BotEngine)
    eng2.cfg = BotConfig()
    eng2.cfg.memory_offline_confirmed = True
    eng2.cfg.difficulty = "normal"
    eng2._stop_flag = threading.Event()
    eng2._pause_flag = threading.Event()
    eng2._chicken_cancelled = False
    eng2.templates = types.SimpleNamespace(find=lambda frame, name: None)
    eng2.capture = types.SimpleNamespace(grab=lambda roi: bright_menu)
    eng2.mem_nav = object()
    eng2._char_progress = CharProgress(difficulty=0)  # empty progress, lvl < 40 -> normal_completed=False
    eng2.character = None
    eng2._last_character_name = lambda: "Lowbie"
    retry_keys = []
    retry_clicks = []
    eng2.d2r = types.SimpleNamespace(
        player=lambda: object() if ("r" in retry_keys or (960, 456) in retry_clicks) else None
    )
    eng2.input = types.SimpleNamespace(
        click=lambda x, y: retry_clicks.append((x, y)),
        press_key=lambda k: retry_keys.append(k),
        clear_emergency=lambda: None,
        emergency_save_and_exit=lambda **kw: None,
    )
    # Speed up retry wait for unit test via fake clock or observe 2.5s real wait cleanly
    ok_retry = BotEngine._attempt_new_game(eng2)
    check("post-Play stuck-menu retry sends difficulty selection when modal persists",
          ok_retry and ("r" in retry_keys or (960, 456) in retry_clicks)
          and (1790, 50) not in retry_clicks
          and (1725, 124) not in retry_clicks,
          (ok_retry, retry_keys, retry_clicks))


def test_sparky_fixes_belt_planner_den_and_walk_to_town():
    import tempfile
    from bot.belt_plan import BeltLayout
    from bot.memory.d2r_items import OwnedItem, code_to_cls
    from bot.planner import FarmRule, pick_farm_area
    from bot.quest_runner import QuestRunner
    from bot.readiness import BOSS_AREAS
    from bot.rl_learner import AdaptiveBotLearner
    from tests.test_town import SimGame, make_town

    # 1. Sparky town trip: 34g + 4x hp1 in belt + mp1 & sbw (+50g) in bag -> sells sbw, clears strays, buys mp1 -> 2hp+2mp belt
    g = SimGame()
    g.gold = 34
    g.level = 2
    g.add("sst", mode=1, body=4, x=4, quality=4,
          stats={23: 1, 24: 5}, layered={(107, 36): 1})
    for slot in range(4):
        g.add("hp1", mode=2, x=slot)
    g.add("mp1", x=0, y=1)
    g.add("sbw", x=3, y=0, stats={23: 1, 24: 4})
    for code, x, y in (("hp1", 9, 5), ("mp1", 9, 6), ("tsc", 9, 3)):
        g.vendor["akara"].append(OwnedItem(
            addr=0, cls=code_to_cls(code), id=950 + x * 10 + y, mode=0,
            quality=2, flags=0x10, body=0, page=3, x=x, y=y))
    orig_click = g.click

    def _sparky_click(x, y, button, mods):
        g0 = g.gold
        orig_click(x, y, button, mods)
        if "ctrl" in mods and g.trade and g.gold == g0 + 10:
            g.gold = g0 + 50
        elif g.trade == "akara" and button == "right" and x < 700 and g.gold == g0 - 25:
            g.gold = g0 - 60

    g.click = _sparky_click
    t = make_town(g)
    t.columns = ("hp", "hp", "mp", "mp")
    t.layout = BeltLayout(t.columns)
    t.log_path = os.path.join(tempfile.mkdtemp(), "sparky_town.jsonl")
    rep = t.run()
    belt_after = g.inventory().potions("belt")
    check("Sparky town trip clears stray belt slots, sells sbw, buys mp1 -> 2 hp + 2 mp belt",
          belt_after == {"hp": 2, "mp": 2, "rv": 0},
          (belt_after, rep.done, rep.failed, g.gold))

    # 2. Level-2 farm rule does not get pulled to level-4+ Cold Plains by RL learner
    with tempfile.TemporaryDirectory() as td:
        learner = AdaptiveBotLearner(brain_path=os.path.join(td, "b2.json"))
        learner.record_area_outcome(3, "normal", elapsed_sec=30.0, xp_gained=50000, items_picked=5)
        rules = [FarmRule(0, 1, 4, 2), FarmRule(0, 4, 6, 3)]
        picked = pick_farm_area(rules, 0, 2, learner=learner)
        check("level 2 stays in Blood Moor (area 2) despite high Cold Plains RL score",
              picked == 2, picked)

    # 3. Den of Evil (area 8) is not in BOSS_AREAS; boss_gate skips when transiting through a boss area
    check("Den of Evil removed from BOSS_AREAS",
          8 not in BOSS_AREAS and 17 in BOSS_AREAS, BOSS_AREAS)
    qr = QuestRunner.__new__(QuestRunner)
    qr.mem_nav = types.SimpleNamespace(area=lambda: 17, target_area=3)
    qr.mem_town = object()
    check("boss_gate allows transiting through a boss area when target_area != area",
          qr.boss_gate() is None)

    # 4. Walk to town from Blood Moor (area 2) with 0 TP scrolls without failing portal or stranding
    state = {"area": 2, "travels": [], "portals": 0, "town_runs": 0, "stranded": []}
    qr2 = QuestRunner.__new__(QuestRunner)
    qr2._interrupted = lambda: False
    qr2._clock = lambda: 0.0
    qr2.secure_area = lambda *a, **kw: None
    qr2.use_open_portal = lambda: True

    def _travel(target):
        state["travels"].append(target)
        state["area"] = target
        return types.SimpleNamespace(moved=True)

    qr2.mem_nav = types.SimpleNamespace(
        area=lambda: state["area"],
        in_town=lambda: state["area"] == 1,
        travel=_travel,
    )
    fake_inv = types.SimpleNamespace(charges=lambda *a: 0)
    qr2.mem_town = types.SimpleNamespace(
        inv=lambda: fake_inv,
        portal_to_town=lambda: state.__setitem__("portals", state["portals"] + 1) or False,
        run=lambda: state.__setitem__("town_runs", state["town_runs"] + 1) or types.SimpleNamespace(done=["walked"], failed=[]),
    )
    qr2.on_stranded = lambda msg: state["stranded"].append(msg)
    ok_walk = qr2.town_trip("low mana")
    check("town_trip walks back to Rogue Encampment from Blood Moor when carrying 0 TP scrolls",
          ok_walk and state["travels"] == [1] and state["town_runs"] == 1
          and state["portals"] == 0 and not state["stranded"],
          state)


def test_play_button_template_matches_shifted_position():
    import cv2
    from bot.vision import TemplateStore

    fb_clicks = []
    ok_fb = execute_navigation(
        steps=build_navigation_steps(offline=False, difficulty="normal", normal_completed=False),
        find_template=lambda name: None,
        click_func=lambda x, y: fb_clicks.append((x, y)),
        grab_func=lambda: "frame",
        should_stop=lambda: False,
        screen_size=(1920, 1080),
        timeout_per_step=0.1,
    )
    check("online Play step falls back to (800, 970) when ui/play template is absent",
          ok_fb and fb_clicks == [(800, 970)],
          (ok_fb, fb_clicks))

    off_shot = os.path.join("dist", "templates", "Rejoin resources", "Screenshot 2026-11-16 133249.png")
    on_shot = os.path.join("dist", "templates", "Rejoin resources", "Screenshot 2026-11-16 133303.png")
    if os.path.isfile(off_shot) and os.path.isfile(on_shot):
        for tdir in ("templates", os.path.join("dist", "templates")):
            store = TemplateStore(tdir)
            for label, path, exp_x, exp_y in (
                ("centered", off_shot, 960, 967),
                ("shifted-left", on_shot, 800, 967),
            ):
                im = cv2.imread(path)
                clicks = []
                frame_box = [None]

                def _grab():
                    frame_box[0] = im
                    return im

                ok = execute_navigation(
                    steps=build_navigation_steps(
                        offline=True, char_name="Sparky",
                        difficulty="normal", normal_completed=False),
                    find_template=lambda n: store.find(frame_box[0], n) if frame_box[0] is not None else None,
                    click_func=lambda x, y: clicks.append((x, y)),
                    grab_func=_grab,
                    should_stop=lambda: False,
                    screen_size=(1920, 1080),
                    timeout_per_step=0.1,
                )
                check(f"{tdir} ui/play tracks {label} Play button near ({exp_x},{exp_y})",
                      ok and len(clicks) == 1
                      and abs(clicks[0][0] - exp_x) <= 3
                      and abs(clicks[0][1] - exp_y) <= 3,
                      (ok, clicks))


def test_nav_border_no_ping_pong():
    import numpy as np
    from bot.memory.d2r_map import LocalMap, RoomRect
    from bot.memory.d2r_nav import MemNavigator, NavResult

    walk = np.ones((40, 80), dtype=bool)
    level = np.empty((40, 80), dtype=np.int16)
    level[:, :40] = 2   # Blood Moor
    level[:, 40:] = 3   # Cold Plains
    bm_rooms = [
        RoomRect(1, 2, 28, 0, 12, 40),
        RoomRect(2, 2, 0, 0, 8, 40),
    ]
    lm = LocalMap(x0=0, y0=0, walk=walk, level=level, rooms=bm_rooms)

    # 1. goto_level(2) from Cold Plains steps deep into Blood Moor instead of stopping on the seam
    pos = [42.5, 20.5]
    area_box = [3]
    hostiles_box = [[]]
    r = types.SimpleNamespace(
        player=lambda: types.SimpleNamespace(x=pos[0], y=pos[1], stats={}),
        hostiles=lambda max_dist=90.0: hostiles_box[0],
        warps=lambda: [],
        units=lambda *a, **k: [],
        objects=lambda: [],
        has_skill=lambda *a: False,
        world_to_screen=lambda wx, wy, px, py: (960, 540),
        screen_w=1920,
        screen_h=1080,
    )
    m = types.SimpleNamespace(
        game_key=lambda: 1,
        area=lambda: area_box[0],
        local_map=lambda: lm,
        levels=lambda: {},
        level_addr=lambda: 0x100,
        level_rooms=lambda addr: bm_rooms if addr == 0x100 else [],
        last_error="",
    )
    nav = MemNavigator(BotConfig(), r, types.SimpleNamespace(), maps=m, sleep=lambda s: None)
    follow_goals = []
    nav._follow = lambda mp, pl, wk, ds, goal, why: (
        follow_goals.append((goal, why)), NavResult("moved", True, detail=why)
    )[1]
    res_cross = nav.goto_level(2)
    check("goto_level crosses deep past border (>=10 steps inside Blood Moor)",
          res_cross.moved and len(follow_goals) == 1 and follow_goals[0][0][0] <= 32,
          (res_cross, follow_goals))

    # 2. explore_step in Blood Moor ignores hostiles standing across border in Cold Plains
    pos[0], pos[1] = 35.5, 20.5
    area_box[0] = 2
    nav2 = MemNavigator(BotConfig(), r, types.SimpleNamespace(), maps=m, sleep=lambda s: None)
    nav2.target_area = 2
    nav2.wp_done = {2}
    hostiles_box[0] = [types.SimpleNamespace(cls=10, x=50.5, y=20.5)]
    mt_goals = []
    nav2.move_toward = lambda goal, why="": (
        mt_goals.append((goal, why)), NavResult("moved", True, detail=why)
    )[1]
    res_exp = nav2.explore_step()
    check("explore_step ignores Cold Plains monster across border while farming Blood Moor",
          res_exp.moved and len(mt_goals) == 1
          and mt_goals[0][0][0] < 40.0 and "monster" not in mt_goals[0][1],
          (res_exp, mt_goals))

    # 3. move_toward keeps internal target_area path inside Blood Moor instead of cutting into Cold Plains
    walk2 = np.ones((40, 80), dtype=bool)
    walk2[18:23, 29:40] = False  # barrier right next to seam: shortest unconstrained path cuts into x>=40
    lm2 = LocalMap(x0=0, y0=0, walk=walk2, level=level, rooms=bm_rooms)
    pos[0], pos[1] = 33.5, 16.5
    m2 = types.SimpleNamespace(
        game_key=lambda: 1,
        area=lambda: 2,
        local_map=lambda: lm2,
        levels=lambda: {},
        level_addr=lambda: 0x100,
        level_rooms=lambda addr: bm_rooms if addr == 0x100 else [],
        last_error="",
    )
    nav3 = MemNavigator(BotConfig(), r, types.SimpleNamespace(), maps=m2, sleep=lambda s: None)
    nav3._area = 2
    nav3.target_area = 2
    nav3._go = lambda mp, pl, wp, why: NavResult("moved", True, detail=why, target=wp)
    res_stay = nav3.move_toward((33.5, 24.5), why="stay_in_bm")
    path_levels = {int(lm2.level[lm2.cell(wx, wy)[1], lm2.cell(wx, wy)[0]])
                   for wx, wy in nav3.last_path}
    check("move_toward inside target_area does not shortcut across border into Cold Plains",
          res_stay.moved and bool(nav3.last_path) and path_levels == {2},
          (res_stay, path_levels, len(nav3.last_path)))


def test_responsiveness_transit_combat_kiting_and_skill_cache():
    import numpy as np
    from bot.combat import EngageState, SorceressCombat
    from bot.input_controller import InputController
    import bot.input_controller as ic_mod
    from bot.memory.d2r_map import LocalMap
    from bot.memory.d2r_nav import MemNavigator
    from bot.quest_runner import QuestRunner
    from bot.routes import Kind, Step

    # 1. MemNavigator._wait_arrival aborts early on melee hostile without stuck++;
    #    _go jiggles after 2 terrain-blocked steps (was 3).
    walk = np.ones((20, 20), dtype=bool)
    level = np.full((20, 20), 2, dtype=np.int16)
    lm = LocalMap(x0=0, y0=0, walk=walk, level=level, rooms=[])
    px_box = [5.5, 5.5]
    host_box = [[types.SimpleNamespace(cls=19, x=7.0, y=5.5)]]
    sleeps = []
    clicks = []
    r_nav = types.SimpleNamespace(
        player=lambda: types.SimpleNamespace(x=px_box[0], y=px_box[1], stats={}),
        hostiles=lambda max_dist=6.5: host_box[0],
        warps=lambda: [],
        objects=lambda: [],
        has_skill=lambda *a: False,
        world_to_screen=lambda wx, wy, px, py: (
            960 + int((wx - px) * 20), 540 + int((wy - py) * 10)),
        screen_w=1920,
        screen_h=1080,
    )
    inp_nav = types.SimpleNamespace(
        click=lambda x, y, button="left": clicks.append((x, y)),
        cast_at=lambda k, x, y: None,
        invalidate_active_skill=lambda: None,
    )
    m_nav = types.SimpleNamespace(
        game_key=lambda: 1, area=lambda: 2, local_map=lambda: lm,
        levels=lambda: {}, level_addr=lambda: None, level_rooms=lambda a: [],
    )
    nav = MemNavigator(BotConfig(), r_nav, inp_nav, maps=m_nav,
                       sleep=lambda s: sleeps.append(s))
    nav._area = 2
    jiggles = []
    nav._jiggle = lambda m, p: jiggles.append((p.x, p.y))
    # Simulate moving >= STUCK_MOVE while hostile closes in
    orig_player = r_nav.player
    calls = [0]

    def _moving_player():
        calls[0] += 1
        if calls[0] >= 3:
            return types.SimpleNamespace(x=7.0, y=5.5, stats={})
        return types.SimpleNamespace(x=5.5, y=5.5, stats={})

    r_nav.player = _moving_player
    res_thr = nav._go(lm, types.SimpleNamespace(x=5.5, y=5.5),
                      (14.5, 5.5), "explore")
    check("_wait_arrival breaks promptly when hostile closes after step start",
          res_thr.moved and len(sleeps) <= 4 and nav.stuck == 0,
          (res_thr, len(sleeps), nav.stuck))

    # Terrain block with no hostiles triggers _jiggle on 2nd blocked click
    r_nav.player = orig_player
    host_box[0] = []
    nav._go(lm, types.SimpleNamespace(x=5.5, y=5.5), (14.5, 5.5), "explore")
    check("1st terrain-blocked click increments stuck to 1 without jiggle",
          nav.stuck == 1 and len(jiggles) == 0, (nav.stuck, jiggles))
    nav._go(lm, types.SimpleNamespace(x=5.5, y=5.5), (14.5, 5.5), "explore")
    check("2nd terrain-blocked click triggers _jiggle immediately",
          nav.stuck == 0 and len(jiggles) == 1, (nav.stuck, jiggles))

    # 2. QuestRunner._explore_memory clears attackers near warp entrance and
    #    does not bail after 1 kite without casting or stall on loot.sweep().
    sweeps = [0]
    q = QuestRunner.__new__(QuestRunner)
    q.cfg = BotConfig()
    q.input = types.SimpleNamespace(yield_if_priority=lambda: False)
    q.should_stop = lambda: False
    q.mem_nav = types.SimpleNamespace(
        area=lambda: 2, in_town=lambda: False, target_area=8,
        objective_kind="quest", objective_quest="den_of_evil", stuck=0,
        near_warp_entrance=lambda: True,
        explore_step=lambda: types.SimpleNamespace(
            moved=False, status="cleared", detail="done"),
    )
    q.mem_objects = None
    q.check_readiness = lambda **kw: None
    q.mem_loot = types.SimpleNamespace(
        sweep=lambda: (sweeps.__setitem__(0, sweeps[0] + 1), 1)[1])
    q.mem_town = types.SimpleNamespace(
        inv=lambda: types.SimpleNamespace(
            gold=0, gold_stash=0, potions=lambda b: {"hp": 1, "mp": 0}))
    q.stats = types.SimpleNamespace(items_picked=0)
    q.boss_check = None
    q.quest_hook = None
    q._open_objects = lambda **kw: None
    t_box = [[types.SimpleNamespace(distance_px=280.0)]]
    engage = EngageState()

    def _tick():
        # Tick 1 simulates a walk-kite (casts stays 0); tick 2 casts and leaves
        # a monster at 260px; tick 3 finishes clearing it -> sweeps runs once cleared.
        if _tick.calls == 0:
            _tick.calls += 1
            t_box[0] = [types.SimpleNamespace(distance_px=310.0)]
            return True
        engage.casts += 1
        _tick.calls += 1
        t_box[0] = [types.SimpleNamespace(distance_px=260.0)] if _tick.calls == 2 else []
        return _tick.calls < 3

    _tick.calls = 0
    q.combat = types.SimpleNamespace(
        engage=engage,
        scan_threats=lambda: list(t_box[0]),
        begin_engagement=lambda: setattr(engage, "casts", 0),
        tick=_tick,
    )
    t_now = [0.0]

    def _qclock():
        t_now[0] += 0.2
        return t_now[0]

    q._clock = _qclock
    q._explore_memory(Step(Kind.EXPLORE, "wander", timeout_sec=5.0))
    check("transit combat near warp keeps fighting past kite until cast and sweeps once clear",
          _tick.calls == 3 and engage.casts == 2 and sweeps[0] == 1,
          (_tick.calls, engage.casts, sweeps[0]))

    # If combat aborts/times out with a monster still at 260px (<= close_r+140),
    # transit loot.sweep() must NOT run and stall.
    sweeps[0] = 0
    t_box[0] = [types.SimpleNamespace(distance_px=260.0)]
    engage.abandoned = False
    q.combat.tick = lambda: (setattr(engage, "abandoned", True), True)[1]
    q._explore_memory(Step(Kind.EXPLORE, "wander", timeout_sec=5.0))
    check("transit loot.sweep() skipped while threats remain within close_r+140",
          sweeps[0] == 0, sweeps[0])

    # 3. Non-teleport SorceressCombat caps consecutive walk-kites to 1
    ev_c = []
    cfg_c = BotConfig()
    cfg_c.dry_run = False
    cfg_c.apply_resolution(1920, 1080)
    cfg_c.combat.danger_kite_radius_px = 220.0
    inp_c = types.SimpleNamespace(
        click=lambda x, y, button="left": ev_c.append(("left", x, y)),
        cast_at=lambda k, x, y: ev_c.append((k, x, y)),
        cast_self=lambda k: None,
        yield_if_priority=lambda: False,
    )
    cmb = SorceressCombat(cfg_c, inp_c, capture=None, targeting=None)
    cmb.skill_known = lambda s: s == "fire_bolt"
    cmb.in_town = lambda: False
    cmb.mana_now = lambda: 50
    cmb.player_world = lambda: (100.0, 100.0)
    tgt_c = types.SimpleNamespace(
        x=1040, y=530, hostile=True, confidence=1.0,
        unit_id=1, distance_px=100.0, world=(103.0, 100.0),
    )
    cmb.targeting = types.SimpleNamespace(
        scan=lambda: [tgt_c], confidence_floor=1.0,
        describe_quality=lambda: "mem",
    )
    cmb.begin_engagement()
    orig_csleep = sys.modules["bot.combat"].time.sleep
    sys.modules["bot.combat"].time.sleep = lambda s: None
    try:
        cmb.tick()
        cmb.tick()
    finally:
        sys.modules["bot.combat"].time.sleep = orig_csleep
    check("walking build does 1 walk-kite then casts f1 on tick 2",
          ev_c[0][0] == "left" and ev_c[1][0] == cfg_c.keys.primary_aoe,
          ev_c)

    # 4. InputController skips redundant skill hotkey taps, survives potions,
    #    and invalidates on weapon swap / release_all.
    class _FakeDI:
        def __init__(self):
            self.events = []

        def press(self, k):
            self.events.append(("press", k))

        def keyDown(self, k):
            pass

        def keyUp(self, k):
            pass

        def moveTo(self, x, y):
            self.events.append(("move", x, y))

        def click(self, button="left"):
            self.events.append(("click", button))

        def mouseUp(self, **k):
            pass

    old_di, old_has, old_phys = (
        ic_mod.pydirectinput, ic_mod._HAS_INPUT, ic_mod.physically_down)
    fdi = _FakeDI()
    ic_mod.pydirectinput = fdi
    ic_mod._HAS_INPUT = True
    ic_mod.physically_down = lambda m: False
    try:
        cfg_ic = BotConfig()
        cfg_ic.dry_run = False
        ctrl = InputController(cfg_ic)
        ctrl.cast_at("f1", 500, 400, settle=0)
        ctrl.cast_at("f1", 520, 410, settle=0)
        ctrl.press_key("1")   # potion must NOT invalidate active skill
        ctrl.cast_at("f1", 530, 420, settle=0)
        ctrl.press_key("w")   # weapon swap MUST invalidate active skill
        ctrl.cast_at("f1", 540, 430, settle=0)
        ctrl.release_all()
        ctrl.cast_at("f1", 550, 440, settle=0)
        ctrl.cast_at("f2", 560, 450, settle=0)
    finally:
        ic_mod.pydirectinput = old_di
        ic_mod._HAS_INPUT = old_has
        ic_mod.physically_down = old_phys
    presses = [e[1] for e in fdi.events if e[0] == "press"]
    rclicks = [e for e in fdi.events if e == ("click", "right")]
    check("cast_at caches active skill across casts/potions and invalidates on swap/release",
          presses == ["f1", "1", "w", "f1", "f1", "f2"] and len(rclicks) == 6,
          (presses, len(rclicks)))


def test_quest_tracking_empty_log_recursion_setup_override_and_waypoints():
    import tempfile
    from bot.fsm import BotEngine
    from bot.memory.d2r_quests import QuestLog
    from bot.planner import CharProgress, Progression

    tmp = tempfile.mkdtemp()
    orig_cwd = os.getcwd()
    try:
        os.chdir(tmp)
        qwords_box = [[0] * 48]
        wp_box = [{1}]
        d2r_mock = types.SimpleNamespace(
            player=lambda: types.SimpleNamespace(stats={12: 6}),
            merc=lambda: None,
            units=lambda *a, **k: [],
        )
        eng = BotEngine.__new__(BotEngine)
        eng.cfg = BotConfig()
        eng._progression = Progression()
        eng._progress_managed = True
        eng._progress_path = "progress_Sparky.json"
        CharProgress(
            difficulty=0,
            waypoints={"normal": [1, 3]},
            merc={"cls": 271},
        ).save("progress_Sparky.json")
        eng._char_progress = None
        eng._merc_cache = None
        eng._last_objective = None
        eng._cain_in_town = lambda: False
        eng._quest_reader = types.SimpleNamespace(
            r=d2r_mock,
            quest_log=lambda d: QuestLog(qwords_box[0]),
            waypoints=lambda d: wp_box[0],
        )
        eng.d2r = d2r_mock
        eng.boss_watch = None
        eng.learner = None
        eng.character = types.SimpleNamespace(
            name="Sparky", level=6, quest_points=1)
        eng.mem_nav = types.SimpleNamespace(
            area=lambda: 8, in_town=lambda: False, cleared=set(),
            target_area=None, objective_kind="", objective_quest="",
            waypoint_hook=None, act_travel=None,
        )

        # 1. Empty memory quest log returns None and does NOT wipe merc / sync_for_character
        check("_mem_quest_log rejects all-zero quest log",
              eng._mem_quest_log(0) is None, eng._mem_quest_log(0))
        cp = eng._progress()
        check("_progress keeps merc and infers den_of_evil + blood_raven on empty quest log",
              cp.merc.get("cls") == 271 and cp.is_claimed("den_of_evil")
              and cp.is_claimed("blood_raven"),
              (cp.merc, cp.done, cp.claimed))

        # 2. Clearing Den (area 8) with empty quest log discards nav.cleared and does NOT recurse
        CharProgress(difficulty=0, waypoints={"normal": [1, 3]}).save(
            "progress_Sparky.json")
        eng._char_progress = None
        eng.character = types.SimpleNamespace(
            name="Sparky", level=6, quest_points=0)
        eng.mem_nav.cleared = {8}
        obj = eng._plan_objective()
        check("_plan_objective discards cleared quest area and advances to claim without loop",
              obj is not None and obj.kind == "claim"
              and obj.quest == "den_of_evil" and 8 not in eng.mem_nav.cleared,
              (obj, eng.mem_nav.cleared))

        # 3. Setup-tab override persists even when a populated QuestLog says not done
        non_empty = [0] * 48
        non_empty[4] = 0x1001   # cain done, den_of_evil (word 1) still 0
        qwords_box[0] = non_empty
        eng.set_quest_done("den_of_evil", True)
        cp2 = eng._progress()
        rows = {k: done for k, _a, _t, done, _c, _f in eng.quest_list()}
        check("set_quest_done survives _progress and quest_list under populated QuestLog",
              cp2.is_done("den_of_evil") and rows.get("den_of_evil") is True,
              (cp2.done, rows.get("den_of_evil")))

        # 4. Waypoints preserve saved {1, 3} against {1}, then merge + persist {1, 3, 4}
        wp_box[0] = {1}
        check("_wp_known keeps saved {1, 3} when memory sees only rogue camp {1}",
              eng._wp_known() == {1, 3}, eng._wp_known())
        wp_box[0] = {1, 4}
        merged = eng._wp_known()
        check("_wp_known merges and persists {1, 3, 4}",
              merged == {1, 3, 4} and eng._progress().known_waypoints() == {1, 3, 4},
              (merged, eng._progress().known_waypoints()))
    finally:
        os.chdir(orig_cwd)


if __name__ == "__main__":
    for _n, _fn in list(globals().items()):
        if _n.startswith("test_") and callable(_fn):
            _fn()
    print("\nALL PASS" if not FAILS else f"\n{len(FAILS)} FAILED: {FAILS}")
    sys.exit(1 if FAILS else 0)
