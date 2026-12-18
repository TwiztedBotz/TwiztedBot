"""
Unit tests for the platform-independent logic.

These run anywhere -- they exercise the pathfinder, clustering, globe maths,
rule parser and progression plan without needing Windows, D2R, or a screen.
Run with:  python -m pytest tests -q       (or python tests/test_logic.py)
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np

from bot.config import (BotConfig, ROI, TimingConfig, frames_for_fcr,
                        TELEPORT_FCR_FRAMES)
from bot.navigation import astar, snap_to_walkable
from bot.pickit import (parse_rule_line, evaluate, DEFAULT_RULES,
                        QUALITY_ALIASES)
from bot.progression import SORC_SKILLS, UICoords, SKILL_PLANS
from bot.routes import (all_routes, required_templates, build_campaign,
                        FARM_LOOPS, immunities_for, Kind)
from bot.vision import (globe_fill_pct, bar_fill_pct, ellipse_area_px,
                        extract_walkability, find_blobs, cluster_blobs, Blob,
                        count_free_inventory_cells)

FAILURES = []


def check(name, condition, detail=""):
    if condition:
        print(f"  PASS  {name}")
    else:
        print(f"  FAIL  {name}  {detail}")
        FAILURES.append(name)


# ---------------------------------------------------------------- A*


def test_astar():
    print("\n[A* pathfinding]")
    grid = np.zeros((20, 20), np.uint8)
    path = astar(grid, (0, 0), (19, 19))
    check("open grid finds a path", len(path) > 0)
    check("path starts at start", path[0] == (0, 0))
    check("diagonal path is near-optimal", len(path) <= 21,
          f"len={len(path)}")

    # Wall across the middle with a single gap
    grid = np.zeros((20, 20), np.uint8)
    grid[10, :] = 1
    grid[10, 5] = 0
    path = astar(grid, (2, 2), (2, 18))
    check("routes through the only gap", len(path) > 0)
    check("path never crosses a wall",
          all(grid[y, x] == 0 for x, y in path))
    check("path uses the gap", any(c == (5, 10) for c in path))

    # Fully sealed goal -> no path (NOT a blind fallback)
    grid = np.zeros((20, 20), np.uint8)
    grid[8:13, 8:13] = 1
    grid[10, 10] = 0          # goal is walkable but entirely enclosed
    path = astar(grid, (0, 0), (10, 10))
    check("sealed goal returns empty, not a blind vector", path == [],
          f"got {len(path)} cells")

    # Goal inside a wall gets snapped
    grid = np.zeros((20, 20), np.uint8)
    grid[15, 15] = 1
    snapped = snap_to_walkable(grid, (15, 15))
    check("wall goal snaps to a neighbour",
          snapped is not None and grid[snapped[1], snapped[0]] == 0)

    # No diagonal corner-cutting between two walls
    grid = np.zeros((10, 10), np.uint8)
    grid[5, 4] = 1
    grid[4, 5] = 1
    path = astar(grid, (4, 4), (5, 5), goal_tolerance=0.0)
    cut = path[:2] == [(4, 4), (5, 5)]
    check("does not cut a diagonal through two walls", not cut)

    # Performance sanity on the real grid size
    import time
    grid = (np.random.rand(60, 80) < 0.18).astype(np.uint8)
    grid[30, 40] = 0
    t0 = time.perf_counter()
    for _ in range(50):
        astar(grid, (40, 30), (72, 12))
    dt = (time.perf_counter() - t0) / 50
    check("80x60 search under 20ms", dt < 0.020, f"{dt*1000:.2f}ms")


# ------------------------------------------------------- walkability


def test_walkability():
    print("\n[Minimap walkability extraction]")
    survived = 0
    for offset in range(8):
        mm = np.zeros((240, 320, 3), np.uint8)
        mm[80 + offset, 20:300] = (200, 200, 200)   # 1px wall line
        grid = extract_walkability(mm, 80, 60)
        if grid.sum() > 0:
            survived += 1
    check("1px wall lines survive at every offset", survived == 8,
          f"{survived}/8 (naive INTER_NEAREST scores 2/8)")

    mm = np.zeros((240, 320, 3), np.uint8)
    grid = extract_walkability(mm, 80, 60)
    check("empty minimap is fully walkable", grid.sum() == 0)

    mm = np.full((240, 320, 3), 255, np.uint8)
    grid = extract_walkability(mm, 80, 60)
    check("player's own tile is forced walkable", grid[30, 40] == 0)


# -------------------------------------------------------- globe maths


def test_globes():
    print("\n[Globe and bar measurement]")
    mask = np.zeros((145, 90), np.uint8)
    full = int(ellipse_area_px(90, 145))
    check("empty globe reads 0%", globe_fill_pct(mask, full) == 0.0)

    mask[:] = 255
    pct = globe_fill_pct(mask, int(np.count_nonzero(mask)))
    check("calibrated full globe reads 100%", pct == 100.0, f"{pct}")

    # Half the pixels lit against a calibrated full count
    mask = np.zeros((145, 90), np.uint8)
    mask[73:, :] = 255
    calibrated = 145 * 90
    pct = globe_fill_pct(mask, calibrated)
    check("half-lit globe reads ~50% with calibration",
          49.0 <= pct <= 51.0, f"{pct}")

    bar = np.zeros((10, 88), np.uint8)
    bar[:, :] = 255
    check("full bar reads exactly 100% (off-by-one fixed)",
          bar_fill_pct(bar) == 100.0, f"{bar_fill_pct(bar)}")
    bar = np.zeros((10, 88), np.uint8)
    bar[:, :44] = 255
    check("half bar reads ~50%", 49.0 <= bar_fill_pct(bar) <= 51.0,
          f"{bar_fill_pct(bar)}")
    check("empty bar reads 0%", bar_fill_pct(np.zeros((10, 88), np.uint8)) == 0.0)


# ------------------------------------------------------- clustering


def test_clustering():
    print("\n[Threat clustering]")
    # Two packs 600px apart.  A naive mean lands between them, on nothing.
    blobs = ([Blob(100, 500, 200) for _ in range(4)]
             + [Blob(700, 500, 200) for _ in range(4)])
    clusters = cluster_blobs(blobs, merge_radius=110)
    check("two separate packs -> two clusters", len(clusters) == 2,
          f"got {len(clusters)}")
    xs = sorted(c.x for c in clusters)
    check("neither centroid lands in the empty middle",
          all(not (300 < x < 500) for x in xs), f"{xs}")

    blobs = [Blob(400 + i * 20, 400, 150) for i in range(5)]
    clusters = cluster_blobs(blobs, merge_radius=110)
    check("one tight pack -> one cluster", len(clusters) == 1,
          f"got {len(clusters)}")
    check("cluster counts its members", clusters[0].count == 5)

    check("no blobs -> no clusters", cluster_blobs([], 110) == [])

    mask = np.zeros((200, 200), np.uint8)
    mask[20:40, 20:40] = 255
    mask[150:170, 150:170] = 255
    found = find_blobs(mask, 80, 12000)
    check("find_blobs locates both regions", len(found) == 2,
          f"got {len(found)}")


# ---------------------------------------------------------- inventory


def test_inventory():
    print("\n[Inventory grid]")
    img = np.zeros((116, 290, 3), np.uint8)
    free = count_free_inventory_cells(img, 10, 4, 60)
    check("empty inventory -> 40 free cells", free == 40, f"{free}")

    img = np.full((116, 290, 3), 200, np.uint8)
    free = count_free_inventory_cells(img, 10, 4, 60)
    check("full inventory -> 0 free cells", free == 0, f"{free}")

    img = np.zeros((116, 290, 3), np.uint8)
    img[:, :145] = 200                       # left half occupied
    free = count_free_inventory_cells(img, 10, 4, 60)
    check("half-full inventory -> ~20 free", 18 <= free <= 22, f"{free}")


# --------------------------------------------------------- pickit rules


def test_pickit_rules():
    print("\n[Pickit rule engine]")
    rule = parse_rule_line(
        "[quality] == unique && [width] >= 32 "
        "# [action] == pick && [priority] == 90")
    check("parses conditions", rule is not None and len(rule.conditions) == 2)
    check("parses action", rule.action == "pick")
    check("parses priority", rule.priority == 90)

    check("ignores comments", parse_rule_line("// nothing here") is None)
    check("ignores blank lines", parse_rule_line("   ") is None)
    check("ignores lines with no conditions",
          parse_rule_line("# [action] == pick") is None)

    rules = [parse_rule_line(l) for l in DEFAULT_RULES.splitlines()]
    rules = [r for r in rules if r]
    check("default rule set parses", len(rules) == 6, f"{len(rules)}")

    rune = {"quality": "RUNE_ORANGE", "width": 30, "height": 16,
            "distance": 200.0}
    pick, priority, _ = evaluate(rune, rules)
    check("runes are picked", pick is True)
    check("runes get top priority", priority == 100, f"{priority}")

    small_rune = dict(rune, width=10)
    pick, _, _ = evaluate(small_rune, rules)
    check("too-narrow label is rejected", pick is False)

    magic = {"quality": "MAGIC_BLUE", "width": 60, "height": 16,
             "distance": 50.0}
    pick, _, _ = evaluate(magic, rules)
    check("magic items ignored by default", pick is False)

    unknown = {"quality": "NOT_A_TIER", "width": 99, "height": 16,
               "distance": 1.0}
    pick, _, _ = evaluate(unknown, rules)
    check("unmatched item is not picked", pick is False)

    check("quality aliases cover every colour profile",
          all(v in BotConfig().loot_hsv for v in set(QUALITY_ALIASES.values())))

    # Priority ordering: a rune farther away still beats a near rare
    near_rare = {"quality": "RARE_YELLOW", "width": 40, "height": 16,
                 "distance": 10.0}
    _, rare_pri, _ = evaluate(near_rare, rules)
    check("rune priority beats rare priority", 100 > rare_pri)


# ------------------------------------------------------- progression


def test_progression():
    print("\n[Progression plans]")
    plan = SKILL_PLANS["blizzard"]()     # the Blizzard guide (Icy Veins)
    check("plan is non-empty", len(plan) > 90, f"{len(plan)}")
    check("plan is level-ordered",
          all(plan[i].at_level <= plan[i + 1].at_level
              for i in range(len(plan) - 1)))
    check("every skill in the plan exists in the tree",
          all(s.skill in SORC_SKILLS for s in plan),
          str([s.skill for s in plan if s.skill not in SORC_SKILLS]))

    blizz_points = sum(s.points for s in plan if s.skill == "blizzard")
    check("blizzard reaches 20 points", blizz_points == 20, f"{blizz_points}")
    check("blizzard starts at level 24",
          min(s.at_level for s in plan if s.skill == "blizzard") == 24)
    check("teleport taken at 18",
          any(s.at_level == 18 and s.skill == "teleport" for s in plan))
    check("telekinesis precedes teleport",
          min(s.at_level for s in plan if s.skill == "telekinesis")
          < min(s.at_level for s in plan if s.skill == "teleport"))

    for synergy in ("cold_mastery", "glacial_spike"):
        pts = sum(s.points for s in plan if s.skill == synergy)
        check(f"{synergy} maxed to 20 (guide order)", pts == 20, f"{pts}")

    total = sum(s.points for s in plan)
    # A level-99 character has exactly 110 skill points: 98 from levels 2-99
    # plus 12 from the Den of Evil / Radament / Izual quests across all three
    # difficulties.  A plan over that can never be completed.
    check("plan fits the 110-point ceiling", total <= 110, f"{total} points")
    check("no step is scheduled past level 99",
          max(s.at_level for s in plan) <= 99,
          f"top at_level={max(s.at_level for s in plan)}")

    for name, builder in SKILL_PLANS.items():
        p = builder()
        total_p = sum(s.points for s in p)
        top = max(s.at_level for s in p)
        from bot.progression import skill_slot
        check(f"{name} plan valid",
              all(skill_slot(s.skill) is not None for s in p) and len(p) > 50
              and total_p <= 110 and top <= 99,
              f"{total_p} pts, top level {top}")
    check("nova plan is actually a lightning plan",
          any(s.skill == "lightning_mastery" for s in SKILL_PLANS["nova"]()))

    ui = UICoords()
    x0, y0 = ui.skill_plus_xy(SORC_SKILLS["ice_bolt"])
    x1, y1 = ui.skill_plus_xy(SORC_SKILLS["blizzard"])
    check("tree lattice maps different skills to different pixels",
          (x0, y0) != (x1, y1))
    check("blizzard sits below ice bolt in the tree", y1 > y0)


# ------------------------------------------------------------ routes


def test_routes():
    print("\n[Routes and campaign]")
    routes = all_routes()
    check("all three difficulties x five acts, plus farm loops",
          len(routes) == 15 + len(FARM_LOOPS), f"{len(routes)}")
    check("every route has steps", all(r.steps for r in routes))
    check("every step has a known kind",
          all(isinstance(s.kind, Kind) for r in routes for s in r.steps))

    templates = required_templates()
    check("routes declare their template requirements", len(templates) > 30,
          f"{len(templates)}")
    check("template names are path-safe",
          all(" " not in t and not t.startswith("/") for t in templates))

    campaign = build_campaign()
    check("campaign covers every act of every difficulty",
          len([s for s in campaign if s.route and s.route.act]) >= 15,
          f"{len(campaign)} stages")
    check("campaign farm stages have level targets",
          all(s.farm_until_level > 0 for s in campaign if s.farm_loop))
    check("campaign is difficulty-ordered",
          [s.difficulty for s in campaign].index("hell")
          > [s.difficulty for s in campaign].index("nightmare"))

    check("Ancient Tunnels declared free of cold immunes",
          immunities_for("hell", "ancient_tunnels") == set())
    check("Hell Chaos Sanctuary declares cold immunes",
          "cold" in immunities_for("hell", "chaos_sanctuary"))

    gates = [FARM_LOOPS[k].min_level for k in
             ("tristram", "countess", "tombs", "baal_normal")]
    check("farm loop level gates ascend", gates == sorted(gates), str(gates))


# ------------------------------------------------------------ timing


def test_timing():
    print("\n[Cast timing]")
    check("105% FCR teleport is 7 frames",
          frames_for_fcr(TELEPORT_FCR_FRAMES, 105) == 7)
    check("0% FCR teleport is 13 frames",
          frames_for_fcr(TELEPORT_FCR_FRAMES, 0) == 13)
    check("63% FCR teleport is 9 frames",
          frames_for_fcr(TELEPORT_FCR_FRAMES, 63) == 9)

    t = TimingConfig(faster_cast_rate=105, network_margin_sec=0.05)
    check("teleport delay exceeds the real 0.28s cast",
          t.teleport_sec() > 0.28, f"{t.teleport_sec():.3f}s")
    check("teleport delay is not absurd", t.teleport_sec() < 0.45)
    check("skill swap settle exceeds one game frame (0.04s)",
          t.skill_swap_sec >= 0.04, f"{t.skill_swap_sec}")
    check("menu wait allows for the fade-in",
          t.menu_animation_sec >= 0.2)

    slow = TimingConfig(faster_cast_rate=0)
    check("lower FCR means longer delays",
          slow.teleport_sec() > t.teleport_sec())


# ------------------------------------------------------------ config


def test_config():
    print("\n[Config]")
    cfg = BotConfig()
    check("merc mask is red, not green",
          cfg.hsv_merc_low[0][0] <= 10 and cfg.hsv_merc_high[0][0] >= 168,
          f"{cfg.hsv_merc_low} {cfg.hsv_merc_high}")
    check("grey loot tier present", "SOCKET_GREY" in cfg.loot_hsv)
    check("all six loot tiers present", len(cfg.loot_hsv) == 6)
    check("dry run defaults ON", cfg.dry_run is True)
    check("globes start uncalibrated", cfg.hp_globe_full_pixels == 0)
    check("teleport hop is 18 cells as specified",
          cfg.nav.max_hop_cells == 18)
    check("kite radius matches spec (220px)",
          cfg.combat.danger_kite_radius_px == 220)
    check("safe cast distance matches spec (350px)",
          cfg.combat.safe_cast_distance_px == 350)
    check("engage timeout exists (escapes immune packs)",
          cfg.combat.engage_timeout_sec > 0)
    check("static field cadence is deterministic",
          isinstance(cfg.combat.static_field_every_n_casts, int))

    roi = ROI(10, 20, 30, 40)
    check("ROI centre", roi.center == (35, 30))
    check("ROI contains", roi.contains(25, 15) and not roi.contains(5, 5))
    check("ROI to_screen", roi.to_screen(5, 5) == (25, 15))
    check("ROI mss shape",
          set(roi.as_mss()) == {"top", "left", "width", "height"})

    # Round-trip through JSON
    import tempfile
    cfg.survival.chicken_hp_pct = 33.0
    # heal/mana/rejuv keys are rebuilt from the column kinds on load
    # (config.fix_belt_keys), so set the columns, not the keys
    cfg.belt.column_types = ["healing", "healing", "healing", "mana"]
    cfg.nav.max_hop_cells = 17
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "p.json")
        cfg.save(path)
        back = BotConfig.load(path)
    check("round-trip keeps nested floats",
          back.survival.chicken_hp_pct == 33.0)
    check("round-trip keeps lists", back.belt.heal_keys == ["1", "2", "3"])
    check("round-trip keeps nested ints", back.nav.max_hop_cells == 17)
    check("round-trip keeps ROIs",
          isinstance(back.hp_globe, ROI)
          and back.hp_globe.top == cfg.hp_globe.top)
    check("round-trip keeps HSV tuples",
          back.loot_hsv["RUNE_ORANGE"] == cfg.loot_hsv["RUNE_ORANGE"])


# -------------------------------------------------------------- misc


def test_navigation_transforms():
    print("\n[Coordinate transforms]")
    from bot.config import BotConfig as BC
    from bot.navigation import IsometricNavigator

    # Built without __init__ so the transforms can be tested with no screen,
    # no input device and no running game.
    nav = IsometricNavigator.__new__(IsometricNavigator)
    nav.cfg = BC()

    # Corner-minimap mode first: there the player IS at the grid centre by
    # definition, because the minimap is drawn centred on the player.
    nav.cfg.nav.automap_overlay = False

    centre = nav.grid_to_screen(40, 30)
    check("corner mode: grid centre maps to the player's feet",
          centre == (nav.cfg.player_center_x, nav.cfg.player_center_y),
          str(centre))

    for cell in [(40, 30), (50, 30), (40, 40), (60, 20), (20, 45)]:
        sx, sy = nav.grid_to_screen(*cell)
        back = nav.screen_to_grid(sx, sy)
        check(f"round-trip {cell}", back == cell, f"got {back}")

    # Overlay mode: the automap is drawn in world space over the viewport,
    # so the grid maps onto the viewport linearly and the player's cell is
    # wherever the player renders -- not the middle of the grid.
    nav.cfg.nav.automap_overlay = True
    nav.cfg.apply_resolution(1920, 1080)
    player_cell = nav.grid_center
    check("overlay player cell is inside the grid",
          0 <= player_cell[0] < nav.cfg.nav.grid_w
          and 0 <= player_cell[1] < nav.cfg.nav.grid_h, str(player_cell))
    sx, sy = nav.grid_to_screen(*player_cell)
    check("overlay player cell maps back near the player",
          abs(sx - nav.cfg.player_center_x) <= 20
          and abs(sy - nav.cfg.player_center_y) <= 20, f"({sx},{sy})")
    check("overlay transform round-trips across the grid",
          all(nav.screen_to_grid(*nav.grid_to_screen(x, y)) == (x, y)
              for x in (0, 15, 40, 60, 79) for y in (0, 12, 30, 48, 59)))
    check("overlay player cell is NOT assumed to be grid centre",
          player_cell != (nav.cfg.nav.grid_w // 2, nav.cfg.nav.grid_h // 2),
          "the bottom HUD pushes the optical centre up")
    nav.cfg.nav.automap_overlay = False

    clamped = nav.screen_to_grid(-9999, -9999)
    check("screen_to_grid clamps into the grid",
          0 <= clamped[0] < nav.cfg.nav.grid_w
          and 0 <= clamped[1] < nav.cfg.nav.grid_h, str(clamped))


def main():
    print("=" * 62)
    print(" D2R bot -- logic test suite")
    print("=" * 62)
    test_astar()
    test_walkability()
    test_globes()
    test_clustering()
    test_inventory()
    test_pickit_rules()
    test_progression()
    test_routes()
    test_timing()
    test_config()
    test_navigation_transforms()
    print("\n" + "=" * 62)
    if FAILURES:
        print(f" {len(FAILURES)} FAILURE(S): {', '.join(FAILURES)}")
        return 1
    print(" ALL CHECKS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
