"""Regression & feature tests for template-free memory navigation at any
level/progression and multi-class support."""

import json
import os
import sys
import tempfile
import time
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bot.build_id import identify                                    # noqa: E402
from bot.combat import SorceressCombat                               # noqa: E402
from bot.config import BotConfig                                     # noqa: E402
from bot.fsm import BotEngine, State                                 # noqa: E402
from bot.input_controller import InputController                     # noqa: E402
from bot.memory import d2r, d2r_waypoints as W                       # noqa: E402
from bot.memory.d2r_nav import route_len                             # noqa: E402
from bot.planner import (CharProgress, Objective, Progression,       # noqa: E402
                         next_objective, pick_farm_area,
                         progress_path_for)
from bot.quest_runner import Outcome, QuestRunner                    # noqa: E402
from bot.routes import Kind, Step, build_campaign                    # noqa: E402
from bot.skill_keys import SkillBinder, cell_center, plan_roles      # noqa: E402
from bot.targeting import Target, TargetingSystem                    # noqa: E402


def test_level_99_stays_on_stage_0_and_never_advances_to_act1():
    eng = BotEngine.__new__(BotEngine)
    eng.cfg = BotConfig()
    eng.cfg.character_level = 99
    eng.campaign = build_campaign()
    eng.stage_index = 0
    eng.farm_runs_done = 0
    eng.session = types.SimpleNamespace(runs_started=0, runs_completed=0)
    eng.mem_nav = object()
    eng.templates = types.SimpleNamespace(missing=lambda req: list(req))
    eng.runner = types.SimpleNamespace(run_route=lambda route: True)
    eng._transition = lambda st: setattr(eng, "state", st)
    eng.state = State.RUN_ROUTE

    for _ in range(3):
        BotEngine._state_run_route(eng)
        assert eng.stage_index == 0, f"expected stage 0, got {eng.stage_index}"

    # Starting on Normal Act 1 (stage 1) with mem_nav or missing templates
    # automatically returns to Stage 0.
    eng.stage_index = 1
    BotEngine._ensure_runnable_stage(eng)
    assert eng.stage_index == 0

    eng.mem_nav = None
    eng.stage_index = 1
    BotEngine._ensure_runnable_stage(eng)
    assert eng.stage_index == 0


def test_farm_rules_cover_level_99_across_difficulties_and_upgrade():
    prog = Progression()
    for diff in (0, 1, 2):
        area = pick_farm_area(prog.farm, diff, 99)
        assert area is not None and area > 0, (diff, area)
        act1_area = pick_farm_area(prog.farm, diff, 99, act=1)
        assert act1_area is not None and 1 <= act1_area <= 39, (diff, act1_area)

    cp = CharProgress()
    for diff in (0, 1, 2):
        cp.difficulty = diff
        o = next_objective(99, prog, cp, priority="farming")
        assert o.kind == "farm" and o.area is not None, o

    # Legacy progression.json with only Normal rules up to leave_level=48
    d = tempfile.mkdtemp()
    path = os.path.join(d, "progression.json")
    old = {
        "farm": [
            {"difficulty": 0, "min_level": 1, "leave_level": 30, "area": 2},
            {"difficulty": 0, "min_level": 30, "leave_level": 48, "area": 132},
        ],
        "quests": [
            {"key": "den_of_evil", "act": 1, "area": 8, "reward": "1 sp",
             "level": {"normal": 4, "nightmare": 45, "hell": 91}}
        ],
    }
    with open(path, "w", encoding="utf-8") as f:
        json.dump(old, f)
    loaded = Progression.load(path)
    assert pick_farm_area(loaded.farm, 0, 99) == 132
    assert pick_farm_area(loaded.farm, 1, 99) is not None
    assert pick_farm_area(loaded.farm, 2, 99) is not None
    den = next(q for q in loaded.quests if q.key == "den_of_evil")
    assert den.level["normal"] == 4


def test_per_character_progress_and_level99_sync():
    assert progress_path_for("NovaSorc") == "progress_NovaSorc.json"
    assert progress_path_for("Test Lock/1") == "progress_Test_Lock_1.json"
    assert progress_path_for("") == "progress.json"

    prog = Progression()
    # Low-level character in Act 1 keeps Act 1 quests incomplete
    cp_low = CharProgress(difficulty=0)
    cp_low.sync_for_character(prog, level=5, act=1, is_new_file=True)
    assert not cp_low.is_done("den_of_evil")
    assert not cp_low.is_done("tools_of_the_trade")

    # Newly loaded level 99 character marks low-level Normal quests done
    cp_hi = CharProgress(difficulty=0)
    changed = cp_hi.sync_for_character(prog, level=99, act=1, is_new_file=True)
    assert changed
    assert cp_hi.is_done("den_of_evil") and cp_hi.is_done("tools_of_the_trade")
    o = next_objective(99, prog, cp_hi,
                       can_do=set(BotEngine.QUESTS_POSSIBLE))
    assert o.kind == "farm" and o.area is not None, o.describe()

    # Character standing in Act 4 auto-completes Act 1-3 main/boss quests
    cp_a4 = CharProgress(difficulty=0)
    cp_a4.sync_for_character(prog, level=25, act=4, is_new_file=False)
    for k in ("andariel", "horadric_staff", "summoner", "duriel", "mephisto"):
        assert cp_a4.is_done(k), k

    # Memory signals: quest_points, cain_in_town, Rogue merc (271), waypoints
    cp_mem = CharProgress(difficulty=0, merc={"cls": 271})
    changed_mem = cp_mem.sync_for_character(
        prog, level=12, act=1, is_new_file=False, quest_points=1,
        cain_in_town=True)
    assert changed_mem
    assert cp_mem.is_claimed("den_of_evil")
    assert cp_mem.is_claimed("cain")
    assert cp_mem.is_claimed("blood_raven")
    assert not cp_mem.is_claimed("radament")

    cp_qp = CharProgress(difficulty=0)
    cp_qp.sync_for_character(prog, level=25, act=4, quest_points=4)
    for k in ("den_of_evil", "radament", "izual"):
        assert cp_qp.is_claimed(k), k

    # Later-act known waypoint infers earlier act boss/main quests done
    cp_wp = CharProgress(difficulty=0, waypoints={"normal": [1, 40]})
    cp_wp.sync_for_character(prog, level=15, act=1)
    assert cp_wp.is_done("andariel")


def test_same_act_handles_none_area_and_cross_act_waypoints():
    eng = BotEngine.__new__(BotEngine)
    eng.cfg = BotConfig()
    eng.cfg.character_level = 99
    eng._progression = Progression()
    eng._char_progress = CharProgress(difficulty=2)
    eng._wp_known = lambda: {1, 6}
    eng.d2r = types.SimpleNamespace(
        player=lambda: types.SimpleNamespace(stats={12: 99}))
    eng.waypoints = types.SimpleNamespace(_skip={(5, "checked"): 9999999.0})
    nav = types.SimpleNamespace(area=lambda: 1, waypoint_hook=lambda h, t: None)

    # Objective with area=None resolves to the Act 1 Hell farm area
    # (Cold Plains = 3; the old table's Pit Level 2 is monster level 85)
    obj_none = Objective("farm", None, "level 99")
    BotEngine._same_act(eng, obj_none, nav)
    assert obj_none.area == 3, obj_none

    # Act 5 objective when only Act 1 waypoints are known falls back to Act 1
    obj_a5 = Objective("farm", 111, "level 99")
    BotEngine._same_act(eng, obj_a5, nav)
    assert obj_a5.area == 3, obj_a5

    # Act 5 objective when Act 5 waypoint 111 IS known stays on 111
    eng._wp_known = lambda: {1, 6, 111}
    obj_wp = Objective("farm", 111, "level 99")
    BotEngine._same_act(eng, obj_wp, nav)
    assert obj_wp.area == 111, obj_wp


def test_cross_act_waypoint_choose_and_tab_click():
    import cv2
    here = os.path.dirname(os.path.abspath(__file__))
    root = os.path.dirname(here)
    town_img = cv2.imread(os.path.join(here, "data", "waypoint_menu_town.png"))
    tpl = cv2.imread(os.path.join(root, "templates", "ui", "waypoint_title.png"))

    assert W.choose(1, 111, [1, 6, 111], route_len) == 111
    assert W.choose(1, 107, [1, 107], route_len) == 107
    assert W.choose(1, 111, [1, 6], route_len) is None

    # Simulate clicking Act V tab updating the displayed waypoint list
    class CrossActTown:
        def __init__(self):
            self.k = 1.0
            self.menu = False
            self.tab = 1
            self.clicks = []
            self.input = types.SimpleNamespace(
                click=lambda x, y, button="left": self._ui_click(x, y))
            self.nav = None

        def _ui_click(self, x, y):
            self.clicks.append((x, y))
            if abs(y - W.TAB_Y) <= 10:
                self.tab = round((x - W.TAB_X0) / W.TAB_PITCH) + 1
            elif self.tab == 5:
                row = round((y - W.ROW_Y0) / W.ROW_PITCH)
                self.nav.level = W.WAYPOINT_LEVELS[5][row]

        def walk_to(self, *a, **k): return True
        def _nearest(self, *a, **k): return (types.SimpleNamespace(x=10, y=10), None)
        def _click_world(self, *a, **k): self.menu = True
        def _grab(self):
            if not self.menu:
                return town_img[:1, :1]
            # another act's tab shows other names in the rows (2026-12-19:
            # a tab that did not open is no longer read as that act)
            return town_img if self.tab == 1 else other_tab
        def wait_until(self, pred, timeout=2.0, step=0.05): return bool(pred())
        def close_panels(self): self.menu = False

    other_tab = town_img.copy()
    rows = W.rows_image(other_tab)
    rows[:] = 255 - rows
    town = CrossActTown()
    nav = types.SimpleNamespace(level=1, area=lambda: nav.level)
    town.nav = nav
    store = {"wp": {1, 111}}
    t = W.WaypointTravel(None, nav, town, known=lambda: store["wp"],
                         remember=lambda s: store.__setitem__("wp", set(s)),
                         template=tpl, clock=lambda: 1000.0)
    # Override row_states temporarily for Act 5 screenshot check
    real_rs = W.row_states
    W.row_states = lambda img, act, k=1.0: (
        {111: "active"} if act == 5 else {1: "here"})
    try:
        res = t.step(1, 111)
    finally:
        W.row_states = real_rs
    assert res is not None and res.moved and nav.level == 111
    assert any(abs(y - W.TAB_Y) <= 10 for _, y in town.clicks), town.clicks


def _skills_list(cls, pts):
    out = [{"id": 0, "name": "Attack", "cls": 255, "hard": 1},
           {"id": 220, "name": "Book of Townportal", "cls": 255, "hard": 1}]
    for sid, h in pts.items():
        out.append({"id": sid, "name": f"skill{sid}", "cls": cls, "hard": h})
    return out


def test_multiclass_roles_binder_and_combat():
    # Warlock (Abyss + Levitate + Psychic Ward)
    warlock = identify(7, 95, _skills_list(7, {402: 20, 399: 20, 397: 20,
                                               395: 20, 383: 1, 387: 1}),
                       name="TestLock")
    assert warlock.support == "yes"
    roles = plan_roles({0, 220, 402, 399, 383, 387}, profile=warlock).roles
    assert roles["primary_aoe"] == 402
    assert roles["secondary_aoe"] == 399
    assert roles["teleport"] == 383
    assert roles["frozen_armor"] == 387

    # Barbarian (Whirlwind melee): no kiting, uses buff Battle Orders
    barb = identify(4, 90, _skills_list(4, {151: 20, 149: 20, 155: 1}),
                    name="Spin")
    roles_b = plan_roles({0, 220, 151, 149, 155}, profile=barb).roles
    assert roles_b["primary_aoe"] == 151
    assert roles_b["frozen_armor"] == 149

    # SkillBinder sets done_for even if one skill is missing from popup
    import numpy as np
    events = []

    class PopupStub:
        def __init__(self):
            self.popup = False
            self.right = 0
            self.cells = {(0, 1): 402}
            self.binds = {}

        def screen(self):
            img = np.zeros((1080, 1920, 3), np.uint8)
            if self.popup:
                for c, r in self.cells:
                    x, y = cell_center(c, r)
                    img[y - 28:y + 28, x - 28:x + 28] = 200
            return img

        def click(self, x, y, button="left"):
            events.append(("click", x, y))
            if abs(x - 1030) < 30 and abs(y - 1040) < 30:
                self.popup = not self.popup
                return
            if self.popup:
                for (c, r), sid in self.cells.items():
                    cx, cy = cell_center(c, r)
                    if abs(cx - x) < 30 and abs(cy - y) < 30:
                        self.right = sid
                self.popup = False

        def move_to(self, x, y): pass
        def press_key(self, k):
            if k in self.binds:
                self.right = self.binds[k]
            elif self.popup:
                self.binds[k] = 402

    stub = PopupStub()
    reader = types.SimpleNamespace(
        skills=lambda: {0, 220, 402, 387},
        active_skill=lambda right=True: stub.right)
    keys = types.SimpleNamespace(primary_aoe="f1", frozen_armor="f5",
                                 town_portal="f8")
    binder = SkillBinder(reader, stub, stub.screen, keys, sleep=lambda s: None)
    out = binder.run(profile=warlock)
    assert "not in the popup" in out["frozen_armor"]
    assert not binder.due()  # does not re-loop on every town prep

    # Combat: melee does not kite, level 1 with no attack clicks basic attack,
    # Nova closes in before casting.
    cfg = BotConfig()
    cfg.dry_run = False
    cfg.apply_resolution(1920, 1080)
    actions = []
    inp = types.SimpleNamespace(
        click=lambda x, y, button="left": actions.append(("click", button, x, y)),
        cast_at=lambda k, x, y: actions.append(("cast", k, x, y)),
        cast_self=lambda k: actions.append(("self", k)),
        press_key=lambda k: actions.append(("press", k)),
    )

    class OneTarget:
        confidence_floor = 1.0
        def __init__(self, x, y):
            self.t = Target(x, y, kind="monster", confidence=0.99,
                            source="memory",
                            distance_px=((x - 960) ** 2 + (y - 530) ** 2) ** 0.5,
                            unit_id=1)
        def scan(self): return [self.t]

    # Melee barb at close range (distance 80 < danger_kite_radius_px): casts, no kite
    cmb = SorceressCombat(cfg, inp, None, targeting=OneTarget(1020, 560))
    cmb.character = barb
    cmb.begin_engagement()
    _sl = time.sleep
    time.sleep = lambda s: None
    try:
        cmb.tick()
        assert any(a[0] == "cast" and a[1] == cfg.keys.primary_aoe
                   for a in actions), actions
        assert not any(a[0] == "cast" and a[1] == cfg.keys.teleport
                       for a in actions), actions

        # Fresh level 1 character (attack is None): basic left-click attack
        actions.clear()
        fresh = identify(7, 1, _skills_list(7, {}), name="TestLock")
        cmb.character = fresh
        cmb.tick()
        assert actions == [("click", "left", 1020, 560)], actions

        # Nova Sorc far away (distance 350 > 180): teleports closer first
        actions.clear()
        nova = identify(1, 99, _skills_list(1, {48: 20, 63: 20, 42: 20, 54: 1}),
                        name="NovaSorc")
        cmb2 = SorceressCombat(cfg, inp, None, targeting=OneTarget(1310, 530))
        cmb2.character = nova
        cmb2.begin_engagement()
        cmb2.tick()
        assert any(a[0] == "cast" and a[1] == cfg.keys.teleport
                   for a in actions), actions
    finally:
        time.sleep = _sl


def test_quest_runner_uses_mem_nav_when_template_missing():
    cfg = BotConfig()
    inp = InputController(cfg)
    tpls = types.SimpleNamespace(has=lambda name: False)
    called = []
    runner = QuestRunner(cfg, inp, None, None, None, None, None, tpls)
    runner.mem_nav = object()
    runner._explore_memory = lambda step: called.append(step) or types.SimpleNamespace(
        step=step, outcome=Outcome.OK, detail="mem", elapsed=0.0)
    step = Step(Kind.EXPLORE, "den_of_evil", template="entrances/den_of_evil")
    res = runner._do_explore(step)
    assert res.outcome is Outcome.OK and called == [step]


def _add_skills(game, player_addr, ids):
    skills = game.alloc(0x20)
    game.put("<Q", player_addr + d2r.U_SKILLS, skills)
    prev = None
    for sid in ids:
        txt = game.alloc(0x2EC)
        game.put("<H", txt, sid)
        node = game.alloc(0x50)
        game.put("<Q", node + d2r.SKN_TXT, txt)
        if prev is None:
            game.put("<Q", skills + d2r.SK_FIRST, node)
        else:
            game.put("<Q", prev + d2r.SKN_NEXT, node)
        prev = node


def test_d2r_reader_warlock_skill_id_and_has_skill_int():
    from tests.fake_d2r import BLOCK, FakeGame, MB, PLAYER_STATS, SIDE
    g = FakeGame()
    g.unit(0, 0, 7, 1, 5, 5000, 5000, SIDE, PLAYER_STATS)
    _add_skills(g, BLOCK, [0, 383, 402])
    r = d2r.D2RReader(g, MB)
    # Point Skills+0x10 right skill at Abyss (402)
    sk_ptr = g.u64(BLOCK + d2r.U_SKILLS)
    first = g.u64(sk_ptr + d2r.SK_FIRST)
    abyss = g.u64(g.u64(first + d2r.SKN_NEXT) + d2r.SKN_NEXT)
    g.put("<Q", sk_ptr + d2r.SK_RIGHT, abyss)
    assert r.active_skill(right=True) == 402
    assert r.has_skill(402) is True
    assert r.has_skill(387) is False


def test_merc_hp_scale_mismatch_fixed():
    from tests.fake_d2r import FakeGame, MB, OTHER_SIDE, PLAYER_STATS, SIDE, fp
    # 1) Single unit where base has client 0..128 bar (no MAXLIFE) and
    #    full has real 2497/2497 HP (live 23:51 bug: 128/2497 read as 5.1%).
    g = FakeGame()
    g.unit(0, 0, 1, 1, 5, 5000, 5000, SIDE, PLAYER_STATS)
    g.unit(50, 1, 338, 99, 1, 5002, 5002, SIDE,
           base_stats={6: fp(128), 172: 2},
           full_stats={0: 150, 6: fp(2497), 7: fp(2497), 172: 2})
    r = d2r.D2RReader(g, MB)
    m = r.merc()
    assert m is not None and m.stats[6] == 2497 and m.stats[7] == 2497
    assert d2r.D2RTelemetry(r).read_merc() == 100.0

    # 2) Two-copy merc: player-side copy only has 0..128, other copy has 2497/2497.
    g2 = FakeGame()
    g2.unit(0, 0, 1, 1, 5, 5000, 5000, SIDE, PLAYER_STATS)
    g2.unit(50, 1, 338, 99, 1, 5002, 5002, SIDE, {6: fp(128), 172: 2})
    g2.unit(51, 1, 338, 99, 1, 5002, 5002, OTHER_SIDE,
            {0: 150, 6: fp(2497), 7: fp(2497), 172: 2})
    r2 = d2r.D2RReader(g2, MB)
    assert d2r.D2RTelemetry(r2).read_merc() == 100.0

    # 3) Lone 0..128 copy with no MAXLIFE still reports 100.0% at 128.
    g3 = FakeGame()
    g3.unit(0, 0, 1, 1, 5, 5000, 5000, SIDE, PLAYER_STATS)
    g3.unit(50, 1, 338, 99, 1, 5002, 5002, SIDE, {6: fp(128), 172: 2})
    r3 = d2r.D2RReader(g3, MB)
    r3._merc_id = 99          # seen with its hireling stats before
    assert d2r.D2RTelemetry(r3).read_merc() == 100.0


def test_akara_necessity_and_town_quadrant_walk():
    from bot.readiness import assess
    from tests.test_town import SimGame, make_town
    g = SimGame()
    g.gold = 5000
    g.add("lbl", mode=1, body=8, x=8)
    g.add("tbk", x=9, y=0, stats={70: 19})
    g.add("ibk", x=8, y=0, stats={70: 2})
    # Stocked 3-row belt matching columns (hp, hp, mp, rv)
    for slot in range(12):
        col = slot % 4
        code = "hp5" if col < 2 else ("mp5" if col == 2 else "rvs")
        g.add(code, mode=2, x=slot)
    t = make_town(g)
    t.hands_off = "level 99 (60+): endgame gear is yours"
    inv, plan, need = t.plan("town")
    assert t._needs_akara(inv, plan, need) is False
    assert t.has_work() is False

    # High-level hands-off character with all-HP/RV belt (no mana pots)
    g_nomp = SimGame()
    g_nomp.gold = 5000
    g_nomp.add("lbl", mode=1, body=8, x=8)
    g_nomp.add("tbk", x=9, y=0, stats={70: 19})
    for slot in range(12):
        g_nomp.add("hp5", mode=2, x=slot)
    t_nomp = make_town(g_nomp)
    t_nomp.hands_off = t.hands_off
    inv_nomp, plan_nomp, need_nomp = t_nomp.plan("town")
    # Readiness should NOT force a town trip for "no mana potions" when mana is 100%
    assert assess(inv_nomp, t.prof, hp_pct=100.0, columns=t.columns,
                  mana_pct=100.0).go_town is False
    assert assess(inv_nomp, t.prof, hp_pct=100.0, columns=t.columns,
                  mana_pct=30.0).go_town is True
    # ...but once in town, a configured mana column with no mana potion
    # anywhere IS worth an Akara visit: hands-off covers gear only --
    # "Potions, scrolls, repair and the belt are still handled"
    # (MemTown.plan). Updated to the documented behaviour; the old
    # expectation (False) contradicted it.
    assert "mp" in t.columns
    assert t._needs_akara(inv_nomp, plan_nomp, need_nomp) is True

    # Tome below 5 charges triggers Akara
    g.items[1].stats[70] = 3
    inv2, plan2, need2 = t.plan("town")
    assert t._needs_akara(inv2, plan2, need2) is True
    assert t.has_work() is True

    # Quadrant search when player spawns right at _town_center()
    player = types.SimpleNamespace(x=5420.0, y=4020.0)
    akara = types.SimpleNamespace(x=5480.0, y=3990.0, cls=148)
    maps = types.SimpleNamespace(level_addr=lambda: 1,
                                 level_rect=lambda a: (5280, 3920, 280, 200))
    visited = []

    def move_toward(goal, why=""):
        visited.append(goal)
        player.x, player.y = goal
        return types.SimpleNamespace(moved=True)
    t.nav = types.SimpleNamespace(maps=maps, move_toward=move_toward,
                                  in_town=lambda: True)
    t.sleep = lambda s: None
    t._nearest = lambda utype, cls_set: (
        (akara, player) if any(abs(g[0] - 5481.6) < 2 for g in visited)
        else (None, player))
    assert t.walk_to(1, {148}, near=100.0, timeout=5) is True
    assert len(visited) >= 1 and visited[0] != (5420.0, 4020.0)


def test_combat_skips_buffs_while_in_town():
    cfg = BotConfig()
    cfg.dry_run = False
    cfg.apply_resolution(1920, 1080)
    casts = []
    inp = types.SimpleNamespace(
        cast_self=lambda k: casts.append(k),
        press_key=lambda k: casts.append(k),
    )
    cmb = SorceressCombat(cfg, inp, None, targeting=None)
    cmb.skill_known = lambda s: True
    in_town_flag = [True]
    cmb.in_town = lambda: in_town_flag[0]

    assert cmb.maintain_buffs(force=True) is False
    assert casts == []

    in_town_flag[0] = False
    assert cmb.maintain_buffs(force=True) is True
    assert len(casts) >= 1


def test_new_area_prioritizes_waypoint_before_continuing():
    from bot.memory.d2r import UNIT_OBJECT
    from bot.memory.d2r_map import RoomRect
    from bot.memory.d2r_nav import MemNavigator, NavResult
    from bot.memory.d2r_objects import MemObjects

    cfg = BotConfig()
    cfg.apply_resolution(1920, 1080)
    known = {1, 6}
    units_mem = []
    hostiles_mem = []
    player = types.SimpleNamespace(x=1005.0, y=1005.0, addr=1, stats={8: 100})
    area_box = [27]  # Outer Cloister

    rooms_by_area = {
        27: [RoomRect(101, 27, 1000, 1000, 40, 40),
             RoomRect(102, 27, 1200, 1000, 40, 40)],
        29: [RoomRect(201, 29, 2000, 2000, 40, 40)],
    }

    maps = types.SimpleNamespace(
        game_key=lambda: 1,
        area=lambda: area_box[0],
        level_addr=lambda: area_box[0],
        level_rooms=lambda addr: rooms_by_area.get(addr, []),
        reset=lambda: None,
    )
    reader = types.SimpleNamespace(
        screen_h=1080,
        player=lambda: player,
        hostiles=lambda max_dist=90.0: list(hostiles_mem),
        units=lambda types_, with_stats=False: list(units_mem),
        world_to_screen=lambda wx, wy, px, py: (960 + (wx - px) * 20,
                                                530 + (wy - py) * 10),
        src=types.SimpleNamespace(pointer=lambda a: 0,
                                  read_or_none=lambda a, n: None),
    )

    actions = []

    class TestInput:
        def click(self, x, y, button="left"):
            actions.append(("click", button, x, y))
            for u in units_mem:
                if u.cls == 119:
                    u.mode = 2

        def press_key(self, k):
            actions.append(("key", k))

        def yield_if_priority(self):
            return False

    inp = TestInput()
    moves = []
    travels = []

    class TestNav(MemNavigator):
        def move_toward(self, goal, why=""):
            moves.append((goal, why))
            return NavResult("moved", True, detail=why, target=goal)

        def travel(self, level_no):
            travels.append(level_no)
            return NavResult("moved", True, detail=f"travel {level_no}")

    nav = TestNav(cfg, reader, inp, maps=maps, sleep=lambda s: None)
    nav.target_area = 36  # Catacombs Level 3
    nav.wp_known = lambda: known
    nav.on_waypoint_active = lambda lvl: known.add(lvl)

    # 1. Waypoint not yet in memory & distant monster present: searches rooms
    #    for the Outer Cloister waypoint instead of chasing or leaving for Barracks (28).
    hostiles_mem.append(types.SimpleNamespace(x=1040.0, y=1040.0, cls=19))
    res = nav.explore_step()
    assert res.moved and not travels, (res, travels)
    assert "waypoint" in res.detail.lower(), res.detail
    hostiles_mem.clear()

    # 2. Unactivated waypoint loads at (1120, 1020): nav & MemObjects prioritize it.
    wp = types.SimpleNamespace(addr=0x5000, type=UNIT_OBJECT, cls=119,
                               id=777, mode=0, x=1120.0, y=1020.0)
    units_mem.append(wp)
    res2 = nav.explore_step()
    assert res2.moved and moves[-1][0] == (1120.0, 1020.0), moves[-1]
    assert not travels

    mo = MemObjects(reader, inp, nav=nav, sleep=lambda s: None,
                    log_path=os.path.join(tempfile.mkdtemp(), "obj.jsonl"))
    mo.on_waypoint_activated = lambda lvl: (known.add(lvl),
                                            nav.wp_done.add(lvl))
    # Far -> walks toward it; near -> clicks, closes menu with space, records 27
    assert mo.activate_waypoint() is True and wp.mode == 0
    player.x, player.y = 1117.0, 1018.0
    assert mo.activate_waypoint() is True
    assert wp.mode == 2
    assert ("key", "space") in actions
    assert 27 in known

    # Now Outer Cloister's WP is active -> proceeds toward Catacombs 3 (via Barracks 28)
    res3 = nav.explore_step()
    assert res3.moved and travels == [28], (res3, travels)

    # 3. Entering Jail Level 1 (29) where an already-active waypoint (mode=2) is loaded:
    #    records 29 immediately and proceeds without delay.
    travels.clear()
    area_box[0] = 29
    player.x, player.y = 2005.0, 2005.0
    units_mem[:] = [types.SimpleNamespace(addr=0x6000, type=UNIT_OBJECT, cls=119,
                                        id=888, mode=2, x=2010.0, y=2010.0)]
    res4 = nav.explore_step()
    assert 29 in known
    assert res4.moved and travels == [30], (res4, travels)


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
