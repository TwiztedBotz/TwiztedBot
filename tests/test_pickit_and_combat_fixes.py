"""
Tests for:
1. Level-range (early 1-24, mid 25-59, endgame 60-99) and class-specific pickit
   rules across all 8 classes (including Warlock).
2. Dedicated multi-character farming mode pickit rules.
3. Rejecting 1-socket items, unsocketed superior trash, and duplicate runeword
   bases already carried in the bag or stash.
4. Checking bag space (find_bag_space(w, h)) before attempting ground pickup
   and flagging bag_full_for_loot -> readiness.assess() / check_readiness().
5. Combat kiting corner-lock prevention (rotating kite vector when stuck and
   attacking instead of infinite kiting).
6. Object container distance/cap (barrels limited to CLICK_RANGE and max 3).
"""

from __future__ import annotations

import os
import sys
import tempfile
import types

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, ROOT)

from bot.combat import SorceressCombat                              # noqa: E402
from bot.config import BotConfig                                    # noqa: E402
from bot.gear import BuildProfile, CLASS_IDS, KeepRules, potential_score  # noqa: E402
from bot.memory.d2r_items import (Inventory, OwnedItem,             # noqa: E402
                                  code_to_cls)
from bot.memory.d2r_loot import (F_ETHEREAL, F_IDENTIFIED,          # noqa: E402
                                 F_SOCKETED, GroundItem, MemLoot)
from bot.memory.d2r_objects import MemObjects                       # noqa: E402
from bot.pickit_rules import (ALL_CLASSES, ensure_pickit_files,     # noqa: E402
                              evaluate_ground_item, level_tier)
from bot.quest_runner import QuestRunner                            # noqa: E402
from bot.readiness import assess                                    # noqa: E402
from bot.vision import Cluster                                      # noqa: E402

FAILS = []


def check(name: str, cond: bool, detail: str = "") -> None:
    print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if detail else ""))
    if not cond:
        FAILS.append(name)


_nid = [500]


def owned(code: str, *, mode: int = 0, x: int = 0, y: int = 0, body: int = 0,
          page: int = 0, quality: int = 2, flags: int = F_IDENTIFIED,
          stats=None, layered=None) -> OwnedItem:
    _nid[0] += 1
    if mode == 1:
        page = 0xFF
    return OwnedItem(
        addr=0, cls=code_to_cls(code), id=_nid[0], mode=mode,
        quality=quality, flags=flags, body=body, page=page, x=x, y=y,
        stats=dict(stats or {}), layered=dict(layered or {}),
    )


def gi(code: str, *, x: float = 101.0, y: float = 101.0, quality: int = 2,
       flags: int = 0, stats=None, layered=None, oid: int = 0) -> GroundItem:
    _nid[0] += 1
    return GroundItem(
        addr=0, cls=code_to_cls(code), id=oid or _nid[0], x=x, y=y,
        quality=quality, flags=flags, stats=dict(stats or {}),
        layered=dict(layered or {}),
    )


def test_pickit_files_and_tiers() -> None:
    tmp = tempfile.mkdtemp()
    pdir = ensure_pickit_files(tmp)
    check("farming.json generated",
          os.path.exists(os.path.join(pdir, "farming.json")))
    for cls_name in ALL_CLASSES:
        check(f"{cls_name}.json generated",
              os.path.exists(os.path.join(pdir, "classes", f"{cls_name}.json")))
    check("level tiers",
          (level_tier(1), level_tier(24), level_tier(25),
           level_tier(59), level_tier(60), level_tier(99))
          == ("early", "early", "mid", "mid", "endgame", "endgame"))


def test_skill_ranges_and_melee_scoring() -> None:
    check("Warlock skill range starts at 373",
          391 in BuildProfile(char_class="warlock").class_skill_range
          and 373 in BuildProfile(char_class="warlock").class_skill_range)
    check("Druid and Assassin skill ranges accurate",
          248 in BuildProfile(char_class="druid").class_skill_range
          and 271 in BuildProfile(char_class="assassin").class_skill_range)

    barb_prof = BuildProfile(char_class="barbarian", main_skills={151})
    sword_good = owned("lsd", quality=4, stats={21: 15, 22: 35, 93: 20, 60: 5, 136: 15})
    sword_caster = owned("lsd", quality=4, stats={21: 3, 22: 10, 105: 20, 9: 30})
    check("Barbarian (melee) scores IAS/leech/CB/dmg higher than FCR/mana",
          potential_score(sword_good, barb_prof)
          > potential_score(sword_caster, barb_prof))


def test_class_and_tier_rules_all_8_classes() -> None:
    tmp = tempfile.mkdtemp()
    ensure_pickit_files(tmp)

    # Sorceress lv 13 (early) with comfortable gold
    sorc_worn = [
        owned("cap", mode=1, body=1, x=1, quality=4, stats={31: 10, 7: 15}),
        owned("lea", mode=1, body=3, x=3, quality=4, stats={31: 20, 39: 15}),
        owned("sst", mode=1, body=4, x=4, quality=4, stats={23: 1, 24: 5, 105: 10},
              layered={(107, 36): 2}),
    ]
    inv_sorc = Inventory(items=list(sorc_worn), level=13, strength=40,
                         dexterity=26, gold=13000, char_class="sorceress")
    prof_sorc = BuildProfile(char_class="sorceress")

    # Rejects 1-socket weapon & unsocketed superior armor
    one_os = gi("ssd", quality=2, flags=F_SOCKETED, stats={21: 2, 22: 7, 194: 1})
    sup_junk = gi("qui", quality=3, flags=0, stats={31: 14})
    worse_magic_axe = gi("axe", quality=4, flags=0, stats={21: 4, 22: 11})
    check("1-socket weapon is rejected",
          evaluate_ground_item(one_os, inv_sorc, prof_sorc, mode="leveling",
                               base_dir=tmp) is None)
    check("unsocketed superior armor is rejected",
          evaluate_ground_item(sup_junk, inv_sorc, prof_sorc, mode="leveling",
                               base_dir=tmp) is None)
    check("worse magic axe with comfortable gold is rejected",
          evaluate_ground_item(worse_magic_axe, inv_sorc, prof_sorc,
                               mode="leveling", base_dir=tmp) is None)

    # Picks 2os Leaf staff / Stealth armor, orb, jewellery
    leaf_base = gi("lst", quality=2, flags=F_SOCKETED, stats={23: 2, 24: 8, 194: 2})
    stealth_base = gi("lea", quality=2, flags=F_SOCKETED, stats={31: 18, 194: 2})
    sorc_orb = gi("ob1", quality=4, flags=0, stats={21: 2, 22: 5},
                  layered={(107, 47): 2})
    check("Sorc early picks 2os staff (Leaf)",
          evaluate_ground_item(leaf_base, inv_sorc, prof_sorc, mode="leveling",
                               base_dir=tmp) is not None)
    check("Sorc early picks 2os armor (Stealth)",
          evaluate_ground_item(stealth_base, inv_sorc, prof_sorc, mode="leveling",
                               base_dir=tmp) is not None)
    check("Sorc early picks magic Orb",
          evaluate_ground_item(sorc_orb, inv_sorc, prof_sorc, mode="leveling",
                               base_dir=tmp) is not None)

    # Duplicate runeword base already in bag is rejected
    inv_with_stealth = Inventory(
        items=sorc_worn + [owned("qui", x=0, y=0, quality=2, flags=F_SOCKETED,
                                 stats={31: 10, 194: 2})],
        level=13, strength=40, dexterity=26, gold=13000, char_class="sorceress",
    )
    check("duplicate 2os body armor is rejected when already in bag",
          evaluate_ground_item(stealth_base, inv_with_stealth, prof_sorc,
                               mode="leveling", base_dir=tmp) is None)

    # Class-specific picks for all other 7 classes
    checks_per_class = [
        ("amazon", 15, {35}, gi("am1", quality=4, layered={(83, 0): 1}), True),
        ("necromancer", 15, {84}, gi("ne1", quality=2, flags=F_SOCKETED, stats={31: 12, 194: 2}), True),
        ("paladin", 30, {112}, gi("pab", quality=2, flags=F_SOCKETED, stats={31: 130, 194: 4}), True),
        ("barbarian", 18, {151}, gi("ba1", quality=2, flags=F_SOCKETED, stats={31: 30, 194: 2}), True),
        ("druid", 18, {245}, gi("dr1", quality=2, flags=F_SOCKETED, stats={31: 20, 194: 2}), True),
        ("assassin", 20, {271}, gi("ktr", quality=2, flags=F_SOCKETED, stats={21: 4, 22: 7, 194: 3}), True),
        ("warlock", 25, {388}, gi("wa1", quality=2, flags=F_SOCKETED, stats={194: 2}), True),
    ]
    for cls_name, lvl, mskills, g_item, expect_pick in checks_per_class:
        c_inv = Inventory(items=[], level=lvl, strength=60, dexterity=60,
                          gold=20000, char_class=cls_name)
        c_prof = BuildProfile(char_class=cls_name, main_skills=mskills)
        got = evaluate_ground_item(g_item, c_inv, c_prof, mode="leveling",
                                   base_dir=tmp)
        check(f"{cls_name} lv{lvl} class base/item evaluated ({got})",
              (got is not None) == expect_pick)

    # Endgame level 75 leveling skips chipped gems, keeps Ist/Monarch and
    # EVERY rune: 2026-12-20, a Countess run almost left its low runes
    # behind (endgame asked rune #18+) -- the RotW stash has a stackable
    # Runes tab, so every rune is collected now.
    inv_end = Inventory(items=[], level=75, strength=156, dexterity=80,
                        gold=500000, char_class="sorceress")
    check("endgame leveling skips Chipped Amethyst",
          evaluate_ground_item(gi("gcv"), inv_end, prof_sorc, mode="leveling",
                               base_dir=tmp) is None)
    for code, n in (("r01", 1), ("r04", 4), ("r14", 14), ("r17", 17),
                    ("r07", 7), ("r24", 24), ("r33", 33)):
        got = evaluate_ground_item(gi(code), inv_end, prof_sorc,
                                   mode="leveling", base_dir=tmp)
        check(f"endgame leveling keeps rune #{n} ({code})",
              got == f"rune #{n}", str(got))
    check("endgame leveling keeps 4os Monarch",
          evaluate_ground_item(gi("uit", quality=2, flags=F_SOCKETED,
                                  stats={31: 140, 194: 4}),
                               inv_end, prof_sorc, mode="leveling",
                               base_dir=tmp) is not None)


def test_farming_mode_multi_class() -> None:
    tmp = tempfile.mkdtemp()
    ensure_pickit_files(tmp)
    # Sorceress farming at level 85 picks drops for Paladin, Barbarian, Warlock, etc.
    farm_worn = [
        owned("cap", mode=1, body=1, x=1, quality=7, stats={31: 120, 127: 2}),
        owned("ob1", mode=1, body=4, x=4, quality=7, stats={105: 30, 127: 3}),
    ]
    inv_farm = Inventory(items=farm_worn, level=85, strength=156, dexterity=100,
                         gold=800000, char_class="sorceress")
    prof = BuildProfile(char_class="sorceress", keep=KeepRules(my_classes=["sorceress"]))

    pala_4os = gi("pab", quality=2, flags=F_SOCKETED, stats={31: 140, 194: 4})
    eth_4os_thresher = gi("7s8", quality=2, flags=F_SOCKETED | F_ETHEREAL,
                          stats={23: 18, 24: 211, 194: 4})
    rare_grimoire = gi("wa1", quality=6, flags=0)
    magic_claw = gi("7tw", quality=4, flags=0, layered={(83, 6): 2})
    magic_trash_axe = gi("axe", quality=4, flags=0, stats={21: 4, 22: 11})
    large_charm_magic = gi("cm2", quality=4, flags=0, stats={7: 15})
    torch_unique = gi("cm2", quality=7, flags=0)

    check("farming mode on Sorc picks 4os Paladin Shield",
          evaluate_ground_item(pala_4os, inv_farm, prof, mode="farming",
                               base_dir=tmp) is not None)
    check("farming mode picks 4os Ethereal Thresher",
          evaluate_ground_item(eth_4os_thresher, inv_farm, prof, mode="farming",
                               base_dir=tmp) is not None)
    check("farming mode picks Rare Warlock Grimoire",
          evaluate_ground_item(rare_grimoire, inv_farm, prof, mode="farming",
                               base_dir=tmp) is not None)
    check("farming mode picks Magic +2 Assassin Elite Claw",
          evaluate_ground_item(magic_claw, inv_farm, prof, mode="farming",
                               base_dir=tmp) is not None)
    check("farming mode skips generic magic Axe & magic Large Charm",
          evaluate_ground_item(magic_trash_axe, inv_farm, prof, mode="farming",
                               base_dir=tmp) is None
          and evaluate_ground_item(large_charm_magic, inv_farm, prof,
                                   mode="farming", base_dir=tmp) is None)
    check("farming mode keeps Unique Large Charm (Torch)",
          evaluate_ground_item(torch_unique, inv_farm, prof, mode="farming",
                               base_dir=tmp) is not None)


def test_bag_full_prevents_ground_click_and_triggers_readiness() -> None:
    tmp = tempfile.mkdtemp()
    ensure_pickit_files(tmp)
    # Fill rows 0..3 with 2x3 armors leaving scattered 1x2 space only (no 2x3 space)
    items = [
        owned("qui", x=0, y=0, quality=6, flags=0, stats={31: 12}),  # 2x3
        owned("qui", x=2, y=0, quality=6, flags=0, stats={31: 12}),  # 2x3
        owned("qui", x=4, y=0, quality=6, flags=0, stats={31: 12}),  # 2x3
        owned("qui", x=6, y=0, quality=6, flags=0, stats={31: 12}),  # 2x3
        owned("qui", x=8, y=0, quality=6, flags=0, stats={31: 12}),  # 2x3
        # Bottom row (y=3): fill x=0..7 with rings/potions, leaving x=8..9 empty (2 cells free)
        owned("rin", x=0, y=3, quality=4, flags=0),
        owned("rin", x=1, y=3, quality=4, flags=0),
        owned("rin", x=2, y=3, quality=4, flags=0),
        owned("rin", x=3, y=3, quality=4, flags=0),
        owned("rin", x=4, y=3, quality=4, flags=0),
        owned("hp1", mode=2, x=0), owned("hp1", mode=2, x=1),
        owned("hp1", mode=2, x=4), owned("hp1", mode=2, x=5),
    ]
    inv = Inventory(items=items, level=13, strength=40, dexterity=26,
                    gold=10000, char_class="sorceress")
    check("bag has 5 free cells and no 2x3 slot",
          inv.bag_free_cells() == 5 and inv.find_bag_space(2, 3) is None,
          f"free={inv.bag_free_cells()}")

    flagged = []
    rare_armor = gi("lea", quality=6, stats={31: 20})
    ring_1x1 = gi("rin", quality=4)
    check("bag full skips 2x3 rare armor and invokes on_bag_full",
          evaluate_ground_item(rare_armor, inv, mode="leveling", base_dir=tmp,
                               on_bag_full=lambda g, r: flagged.append(r)) is None
          and len(flagged) == 1)
    check("bag still allows 1x1 magic ring when 1x1 slots remain",
          evaluate_ground_item(ring_1x1, inv, mode="leveling", base_dir=tmp) is not None)

    r = assess(inv, BuildProfile(), mana_pct=100.0)
    check("readiness.assess triggers go_town when no 2x3 space and sell/id items exist",
          r.go_town and any("bag" in x for x in r.reasons), r.reasons)

    # MemLoot integration with bag_full_for_loot -> QuestRunner.check_readiness
    loot = MemLoot.__new__(MemLoot)
    loot.nav = types.SimpleNamespace(_game=1)
    loot.never_ids = set()
    loot._given_up = set()
    loot._logged = set()
    loot.log_path = os.path.join(tmp, "loot.jsonl")
    loot.belt_layout = None
    loot.extra_rule = None
    loot.rule = lambda g, l: "rare"
    loot.bag_full_for_loot = True
    loot._last_reasons = {}

    trips = []
    runner = QuestRunner.__new__(QuestRunner)
    runner.TOWN_CHECK_SEC = 0.0
    runner.mem_loot = loot
    runner.mem_nav = types.SimpleNamespace(in_town=lambda: False)
    runner.mem_town = types.SimpleNamespace(
        prof=BuildProfile(), columns=("hp", "hp", "mp", "rv"),
        inv=lambda: inv, failed_equips=(),
        _belt_fillable=lambda i: False, merc_ready=lambda: False,
        field_tidy=lambda: None,
    )
    runner.town_trip = lambda why, **k: trips.append(why) or True
    res = runner.check_readiness(threats_present=False)
    check("QuestRunner.check_readiness triggers town_trip when bag_full_for_loot",
          res is not None and res.go_town and len(trips) == 1 and not loot.bag_full_for_loot,
          f"trips={trips}")


def test_combat_kiting_corner_lock_recovery() -> None:
    cfg = BotConfig()
    cfg.dry_run = False
    cfg.apply_resolution(1920, 1080)
    cfg.combat.danger_kite_radius_px = 220.0
    cfg.keys.primary_aoe = "f1"
    cfg.keys.teleport = "f4"

    events = []
    inp = types.SimpleNamespace(
        cast_at=lambda k, x, y: events.append((k, x, y)),
        cast_self=lambda k: events.append(("self", k)),
        click=lambda x, y, button="left": events.append(("click", x, y)),
        yield_if_priority=lambda: False,
    )
    cmb = SorceressCombat(cfg, inp, None, targeting=None)
    cmb.skill_known = lambda s: s != "static_field"
    cmb.in_town = lambda: False
    cmb.mana_now = lambda: 100
    cmb.player_world = lambda: (15000.0, 5000.0)   # pinned in place (never moves!)

    # Threat right to the right of player (1020, 530) -> raw kite vector is left
    tgt = types.SimpleNamespace(x=1020, y=530, hostile=True, confidence=1.0,
                                unit_id=1, distance_px=74.0, world=(15002, 5000))
    cmb.targeting = types.SimpleNamespace(
        scan=lambda: [tgt], confidence_floor=1.0, describe_quality=lambda: "mem")
    cmb.begin_engagement()
    orig_sleep = sys.modules["bot.combat"].time.sleep
    sys.modules["bot.combat"].time.sleep = lambda s: None
    try:
        for _ in range(4):
            cmb.tick()
    finally:
        sys.modules["bot.combat"].time.sleep = orig_sleep

    kite_coords = [(ev[1], ev[2]) for ev in events if ev[0] == "f4"]
    cast_coords = [(ev[1], ev[2]) for ev in events if ev[0] == "f1"]
    check("kiting rotates escape angle when world position did not change",
          len(kite_coords) >= 2 and kite_coords[0] != kite_coords[1],
          f"kites={kite_coords}")
    check("combat stops kiting after 2 consecutive kites and casts at threat",
          len(cast_coords) >= 1, f"events={events}")


def test_objects_container_radius_and_cap() -> None:
    class U:
        def __init__(self, cls, oid, x, y):
            self.cls, self.id, self.x, self.y, self.mode = cls, oid, x, y, 0
            self.addr = 0x1000 + oid

    # 5 barrels: 1 at dist 25 (beyond CLICK_RANGE 14), 4 within CLICK_RANGE 14
    barrels = [
        U(7, 1, 25.0, 0.0),
        U(7, 2, 3.0, 0.0),
        U(7, 3, 5.0, 0.0),
        U(7, 4, 7.0, 0.0),
        U(7, 5, 9.0, 0.0),
    ]
    r = types.SimpleNamespace(
        screen_h=1080,
        us=barrels,
        src=types.SimpleNamespace(
            pointer=lambda a: 0x9000, read_or_none=lambda a, n: bytes(n)),
        units=lambda t, with_stats=False: list(barrels),
        player=lambda: types.SimpleNamespace(x=0.0, y=0.0),
        world_to_screen=lambda wx, wy, px, py: (960 + wx * 10, 540 + wy * 10),
    )

    def click(x, y, button="left"):
        t = min((u for u in barrels if u.mode == 0),
                key=lambda u: abs(960 + u.x * 10 - x))
        t.mode = 2

    mo = MemObjects(r, types.SimpleNamespace(click=click, yield_if_priority=lambda: False),
                    sleep=lambda s: None,
                    log_path=os.path.join(tempfile.mkdtemp(), "obj.jsonl"))
    cands = mo.candidates(radius=30.0)
    check("far barrel (25u) skipped; only barrels within 14u included",
          all(o.id != 1 for o in cands) and len(cands) == 4, [o.id for o in cands])
    n = mo.sweep(max_objects=8, radius=30.0)
    check("at most 3 minor containers opened per sweep", n == 3, f"opened={n}")


def test_all_class_gear_management_and_low_gold_buy_guard() -> None:
    from bot.fsm import BotEngine
    from bot.readiness import plan_supplies

    eng = BotEngine.__new__(BotEngine)
    eng.cfg = BotConfig()
    eng.d2r = types.SimpleNamespace(
        player=lambda: types.SimpleNamespace(
            cls=7, stats={12: 3, 0: 15, 2: 20, 3: 25, 1: 20}),
        skill_info=lambda: [{"id": 399, "name": "Miasma", "cls": 7, "hard": 1}],
        player_name=lambda: "TestLock",
    )
    eng._progress = lambda: None
    eng._char_key = None
    eng._unknown_character = lambda: None
    eng.combat = None
    eng.mem_town = types.SimpleNamespace(
        prof=BuildProfile(), hands_off="initial")
    BotEngine._identify_character(eng, "start")
    check("Warlock lv 3 has gear management enabled (hands_off is None)",
          eng.mem_town.hands_off is None, repr(eng.mem_town.hands_off))

    poor_inv = Inventory(items=[], level=3, gold=57, char_class="warlock")
    sup = plan_supplies(poor_inv)
    check("57 gold with no sell items does not plan unaffordable TP scrolls",
          sup.tp_scrolls == 0, sup.as_dict())


def test_town_sells_before_buying_and_guards_low_gold() -> None:
    from tests.test_town import SimGame, make_town
    from bot.memory.d2r_items import OwnedItem, code_to_cls
    from bot.readiness import plan_supplies

    # 1. 62 gold, unidentified rare cap, superior hax (worth 90g) to sell first
    g = SimGame()
    g.gold = 62
    g.level = 3
    g.add("sst", mode=1, body=4, x=4, quality=4,
          stats={23: 1, 24: 5}, layered={(107, 36): 1})
    g.add("lbl", mode=1, body=8, x=8)
    g.add("hax", x=0, y=0, quality=3, stats={21: 3, 22: 6})
    cap = g.add("cap", x=2, y=0, quality=6, ident=False, stats={31: 4, 89: 1})
    for slot in (0, 4, 1, 5, 2, 6):
        g.add("hp1" if slot % 4 < 2 else "mp1", mode=2, x=slot)
    g.add("tbk", x=9, y=0, stats={70: 5})
    for code, x, y in (("hp1", 9, 5), ("mp1", 9, 6), ("isc", 9, 2),
                       ("tsc", 9, 3)):
        g.vendor["akara"].append(OwnedItem(
            addr=0, cls=code_to_cls(code), id=900 + x * 10 + y, mode=0,
            quality=2, flags=0x10, body=0, page=3, x=x, y=y))
    # Simulate real Act 1 pricing: hax sells for 90g, isc costs 80g
    orig_click = g.click

    def real_act1_click(x, y, button, mods):
        before_gold = g.gold
        orig_click(x, y, button, mods)
        if "ctrl" in mods and g.trade and g.gold > before_gold:
            g.gold = before_gold + 90
        elif g.trade == "akara" and button == "right" and x < 700:
            if g.gold < before_gold and (before_gold - g.gold) == 25:
                g.gold = before_gold - 80

    g.click = real_act1_click
    t = make_town(g)
    t.log_path = os.path.join(tempfile.mkdtemp(), "town_sell_first.jsonl")
    rep = t.run()
    sold_idx = next((i for i, d in enumerate(rep.done) if "sold superior hax" in d), -1)
    buy_idx = next((i for i, d in enumerate(rep.done) if "bought 1 x isc" in d), -1)
    check("superior hax is sold FIRST before buying isc",
          sold_idx != -1 and buy_idx != -1 and sold_idx < buy_idx, rep.done)
    check("rare cap identified and equipped after selling hax",
          cap.identified and cap.mode == 1, cap.describe())
    check("62g + 90g sell finishes with no failed buys", not rep.failed, rep.failed)

    # 2. 48 gold, 1-row belt (2 hp1), unid magic cm2, no sell items -> no Akara trip or failures
    g2 = SimGame()
    g2.gold = 48
    g2.level = 3
    g2.add("sst", mode=1, body=4, x=4, quality=4,
           stats={23: 1, 24: 5}, layered={(107, 36): 1})
    g2.add("cap", mode=1, body=1, x=1, stats={31: 3})
    g2.add("hp1", mode=2, x=0)
    g2.add("hp1", mode=2, x=1)
    g2.add("tbk", x=9, y=0, stats={70: 5})
    # a charm the bot keeps (bot/charms.py, 2026-12-18): +7 lightning
    # resistance is weak but the bag has room. (It was +5 attack rating,
    # which a caster now sells as worthless -- a sell item.)
    g2.add("cm2", x=0, y=1, quality=4, ident=False, stats={41: 7})
    for code, x, y in (("hp1", 9, 5), ("mp1", 9, 6), ("isc", 9, 2),
                       ("tsc", 9, 3)):
        g2.vendor["akara"].append(OwnedItem(
            addr=0, cls=code_to_cls(code), id=900 + x * 10 + y, mode=0,
            quality=2, flags=0x10, body=0, page=3, x=x, y=y))
    t2 = make_town(g2)
    t2.log_path = os.path.join(tempfile.mkdtemp(), "town_low_gold.jsonl")
    opened_vendors = []
    orig_open = t2.open_trade
    t2.open_trade = lambda npc, tries=3, once_per_game=False: (opened_vendors.append(npc)
                                         or orig_open(npc, tries, once_per_game))

    inv2, plan2, need2 = t2.plan("town")
    check("48g with no sell plans 0 supplies (hp=0, mp=0, tp=0, id=0)",
          need2.hp == 0 and need2.mp == 0 and need2.tp_scrolls == 0
          and need2.id_scrolls == 0, need2.as_dict())
    check("48g _needs_akara is False", not t2._needs_akara(inv2, plan2, need2))
    check("48g has_work is False", not t2.has_work())
    r2 = assess(inv2, BuildProfile(), hp_pct=100.0, mana_pct=10.0)
    check("48g readiness does not force town trip for unaffordable mp/id",
          not r2.go_town, r2.reasons)
    rep2 = t2.run()
    check("48g town run opens zero vendors and has zero failures",
          not opened_vendors and not rep2.failed,
          f"vendors={opened_vendors} failed={rep2.failed}")


def test_merc_gold_guard_and_new_char_no_legacy_progress() -> None:
    from bot.fsm import BotEngine
    from bot.memory.d2r_town import MemTown
    from bot.planner import CharProgress

    gold_val = [48]
    eng = BotEngine.__new__(BotEngine)
    eng.cfg = BotConfig()
    eng.d2r = types.SimpleNamespace(
        player=lambda: types.SimpleNamespace(
            cls=7, stats={12: 3, 14: gold_val[0], 15: 0}))
    eng._progress = lambda: CharProgress(difficulty=0, merc={"cls": 271})
    eng.merc_status = lambda max_age=0.0: types.SimpleNamespace(
        present=False, dead=True, cls=271)
    eng.mem_town = types.SimpleNamespace(
        merc_revive_cost=MemTown.merc_revive_cost, _merc_cooldown_until=0.0)
    eng._merc_alive_at = 0.0

    check("_merc_needed is False at 48 gold (< 150)",
          not BotEngine._merc_needed(eng))
    check("_merc_dead is False at 48 gold (< 150)",
          not BotEngine._merc_dead(eng))

    gold_val[0] = 200
    check("_merc_needed is True at 200 gold (>= 150)",
          BotEngine._merc_needed(eng))
    check("_merc_dead is True at 200 gold (>= 150)",
          BotEngine._merc_dead(eng))

    # New low-level character (level 3) must not inherit legacy progress.json
    tmp = tempfile.mkdtemp()
    orig_cwd = os.getcwd()
    try:
        os.chdir(tmp)
        CharProgress(
            difficulty=0, done=["normal:den_of_evil"],
            waypoints={"normal": [1, 3, 4, 5, 6]}, merc={"cls": 271}
        ).save("progress.json")
        eng2 = BotEngine.__new__(BotEngine)
        eng2.cfg = BotConfig()
        eng2.d2r = None
        eng2._merc_cache = None
        eng2.character = types.SimpleNamespace(
            name="FreshLock", level=3, quest_points=0)
        cp = BotEngine._progress(eng2)
        check("level 3 new character does not inherit legacy merc or Act1 WPs",
              not cp.merc and cp.waypoints.get("normal", [1]) == [1],
              f"merc={cp.merc} wps={cp.waypoints}")
    finally:
        os.chdir(orig_cwd)


def test_pickit_keep_lists_leave_junk_and_other_classes_alone() -> None:
    """2026-12-20: "filling up the bag with junk still ... we need well
    defined pickit lists". A unique Poleaxe (pax), Razor Bow (8hb), Double
    Axe (2ax) and Giant Sword (gis) were picked up by a level 69
    Sorceress: every unique and set was kept, and from level 60 on the
    multi-class farming list was used automatically."""
    import json
    tmp = tempfile.mkdtemp()
    pdir = ensure_pickit_files(tmp)
    sorc = BuildProfile(char_class="sorceress")
    inv = Inventory(items=[owned("crs", mode=1, body=4, x=4, quality=2,
                                 stats={194: 4})],
                    level=69, strength=60, dexterity=55, gold=1329,
                    char_class="sorceress")

    for code in ("pax", "8hb", "2ax", "gis", "axe"):
        got = evaluate_ground_item(gi(code, quality=7), inv, sorc,
                                   mode="auto", base_dir=tmp)
        check(f"unique {code} (not on the Sorceress list) is left alone",
              got is None, str(got))
    for code in ("uap", "oba", "uit", "rin"):
        got = evaluate_ground_item(gi(code, quality=7), inv, sorc,
                                   mode="auto", base_dir=tmp)
        check(f"unique {code} is on the keep list", got == "unique (keep list)",
              str(got))
    check("Tal Rasha's amulet (set) is kept",
          evaluate_ground_item(gi("amu", quality=5), inv, sorc, mode="auto",
                               base_dir=tmp) == "set (keep list)")
    check("a set piece not on the list (Heavy Boots) is left alone",
          evaluate_ground_item(gi("vbt", quality=5), inv, sorc, mode="auto",
                               base_dir=tmp) is None)
    check("a rare polearm with high ED is left alone (not hers)",
          evaluate_ground_item(gi("pax", quality=6, stats={17: 150}), inv,
                               sorc, mode="auto", base_dir=tmp) is None)
    check("a magic orb without skills is left alone at level 69",
          evaluate_ground_item(gi("ob3", quality=4), inv, sorc, mode="auto",
                               base_dir=tmp) is None)
    check("a magic orb with +2 skills is picked",
          evaluate_ground_item(gi("ob3", quality=4,
                                  layered={(107, 47): 2}), inv, sorc,
                               mode="auto", base_dir=tmp) is not None)

    # the lists are in the JSON files
    doc = json.load(open(os.path.join(pdir, "classes", "sorceress.json"),
                         encoding="utf-8"))
    check("sorceress.json carries the keep lists",
          "uap" in doc["unique_keep_codes"] and "pax" not in doc["unique_keep_codes"]
          and "amu" in doc["set_keep_codes"])

    # a file written before the lists existed gets them from the defaults
    old_dir = tempfile.mkdtemp()
    ensure_pickit_files(old_dir)
    path = os.path.join(old_dir, "pickit", "classes", "sorceress.json")
    d = json.load(open(path, encoding="utf-8"))
    for k in ("unique_keep_codes", "set_keep_codes", "unique_keep_types"):
        d.pop(k, None)
    json.dump(d, open(path, "w", encoding="utf-8"))
    got = evaluate_ground_item(gi("uap", quality=7), inv, sorc, mode="auto",
                               base_dir=old_dir)
    check("an old pickit file still gets the keep lists", got == "unique (keep list)",
          str(got))

    # every rune at every level, both modes, even with an old min_rune
    for mode in ("auto", "farming"):
        got = evaluate_ground_item(gi("r01"), inv, sorc, mode=mode,
                                   base_dir=old_dir)
        check(f"El rune (#1) is collected at level 69 ({mode})",
              got == "rune #1", str(got))
    d2 = json.load(open(os.path.join(old_dir, "pickit", "classes",
                                     "sorceress.json"), encoding="utf-8"))
    for t in ("early", "mid", "endgame"):
        d2["tiers"][t]["min_rune"] = 18
        d2["tiers"][t]["utility_runes"] = [7, 8, 9]
    json.dump(d2, open(os.path.join(old_dir, "pickit", "classes",
                                    "sorceress.json"), "w", encoding="utf-8"))
    got = evaluate_ground_item(gi("r01"), inv, sorc, mode="auto",
                               base_dir=old_dir)
    check("an old min_rune 18 does not skip El either", got == "rune #1",
          str(got))

    # pickit mode: the class list by default, farming only when chosen
    from bot.fsm import BotEngine
    eng = BotEngine.__new__(BotEngine)
    eng.cfg = BotConfig()
    eng.cfg.character_level = 69
    eng.cfg.priority = "farming"
    eng.cfg.farm_area = 25
    check("auto rules at level 69 stay on the character's class list",
          eng._pickit_mode() == "leveling", eng._pickit_mode())
    eng.cfg.pickit.mode = "farming"
    check("pickit.mode = farming chooses the multi-class list",
          eng._pickit_mode() == "farming", eng._pickit_mode())


def test_rune_list_is_editable_and_filters_runes() -> None:
    """The Pickit tab's rune list (pickit/runes.json): every rune by
    default; the user can narrow it (codes, numbers, names, ranges)."""
    import json
    from bot.pickit_rules import (format_rune_list, parse_rune_list,
                                  rune_list_path, save_rune_list)
    check("rune list parsing: codes, numbers, names, range",
          parse_rune_list("r01-r03, 7, Lem, Zod")
          == ["r01", "r02", "r03", "r07", "r20", "r33"])
    check("'all' is the 33 runes", len(parse_rune_list("all")) == 33)
    check("format folds runs",
          format_rune_list(["r01", "r02", "r03", "r07", "r08", "r33"])
          == "r01-r03, r07-r08, r33")
    bad = False
    try:
        parse_rune_list("xyz")
    except ValueError:
        bad = True
    check("a token that is not a rune is refused", bad)

    tmp = tempfile.mkdtemp()
    ensure_pickit_files(tmp)
    inv = Inventory(items=[], level=69, strength=60, dexterity=55,
                    gold=1000, char_class="sorceress")
    prof = BuildProfile(char_class="sorceress")
    check("default runes.json: every rune picked",
          evaluate_ground_item(gi("r01"), inv, prof, mode="auto",
                               base_dir=tmp) == "rune #1")
    save_rune_list("r15-r33", tmp)
    check("edited list: El left out, Lem kept",
          evaluate_ground_item(gi("r01"), inv, prof, mode="auto",
                               base_dir=tmp) is None
          and evaluate_ground_item(gi("r20"), inv, prof, mode="auto",
                                   base_dir=tmp) == "rune #20")
    saved = json.load(open(rune_list_path(tmp), encoding="utf-8"))
    check("runes.json holds the codes", saved["runes"][0] == "r15"
          and saved["runes"][-1] == "r33", saved["runes"][:3])
    save_rune_list("", tmp)
    check("an empty list picks no rune",
          evaluate_ground_item(gi("r01"), inv, prof, mode="auto",
                               base_dir=tmp) is None)
    save_rune_list("all", tmp)
    check("'all' picks every rune",
          evaluate_ground_item(gi("r33"), inv, prof, mode="auto",
                               base_dir=tmp) == "rune #33")


# ---------------------------------------------------------------------------
# Accidental pickups: field left-clicks are nudged off unwanted ground items
# (user, 2026-12-20: "still accidentally picking up trash while looting/
# killing" -- a click on an item picks it up in D2, town then sold it as
# "pickit would leave it: accidental pickup")
# ---------------------------------------------------------------------------

class NudgeReader:
    screen_w, screen_h = 1920, 1080

    class P:
        x, y = 100.0, 100.0
        stats = {}

    def __init__(self):
        self.foes = []

    def player(self):
        return self.P()

    def hostiles(self, max_dist=60.0):
        return list(self.foes)

    def world_to_screen(self, wx, wy, px, py):
        dx, dy = wx - px, wy - py
        return int(960 + (dx - dy) * 28.5), int(530 + (dx + dy) * 14.25)


def test_hands_off_leaves_unidentifiable_jewellery_on_the_ground() -> None:
    """2026-12-20: hands off (level 60+) may not identify gear, so an unid
    ring cannot be judged -- but the pickit took every one ("magic
    jewellery/circlet"), and they piled up in the bag unsold. 2026-12-21:
    hands off still looks to improve her gear, but only a strict upgrade
    over what she wears counts -- the loose low-level gear rules are off."""
    tmp = tempfile.mkdtemp()
    ensure_pickit_files(tmp)
    inv = Inventory(
        items=[owned("rin", mode=1, body=6, stats={7: 40}),
               owned("rin", mode=1, body=7, stats={9: 30})],
        level=69, strength=60, dexterity=55, gold=50000,
        char_class="sorceress")
    prof = BuildProfile(char_class="sorceress")
    unid = gi("rin", quality=4)                      # unid: stats unreadable
    check("hands off: an unid magic ring is left on the ground",
          evaluate_ground_item(unid, inv, prof, mode="auto", base_dir=tmp,
                               hands_off=True) is None)
    check("bot-managed: the same ring is picked to identify later",
          evaluate_ground_item(unid, inv, prof, mode="auto", base_dir=tmp)
          == "magic jewellery/circlet")
    up = gi("rin", quality=4, flags=F_IDENTIFIED, stats={7: 120})
    why = evaluate_ground_item(up, inv, prof, mode="auto", base_dir=tmp,
                               hands_off=True)
    check("hands off: an identified ring that beats what is worn is picked",
          why is not None and "upgrade" in why, str(why))
    weak = gi("rin", quality=4, flags=F_IDENTIFIED, stats={7: 5})
    check("hands off: a ring weaker than what is worn is left",
          evaluate_ground_item(weak, inv, prof, mode="auto", base_dir=tmp,
                               hands_off=True) is None)
    armor = gi("hlm", quality=4, stats={31: 50})     # beats an empty head
    why3 = evaluate_ground_item(armor, inv, prof, mode="auto", base_dir=tmp,
                                hands_off=True)
    check("hands off: an armor upgrade is picked",
          why3 is not None and "upgrade" in why3, str(why3))
    base = gi("hlm", quality=2, flags=F_SOCKETED, stats={194: 2})
    check("hands off: a socket base (low-level gear rule) is left",
          evaluate_ground_item(base, inv, prof, mode="auto", base_dir=tmp,
                               hands_off=True) is None)


def test_sk_prefixed_items_are_not_gems() -> None:
    """2026-12-21 live: skr (an assassin claw) and skp (Skull Cap) start
    with 'sk' and were read as gems with no grade -- taken every time
    ("gem gem") and never sold."""
    tmp = tempfile.mkdtemp()
    ensure_pickit_files(tmp)
    inv = Inventory(items=[owned("cap", mode=1, body=1, stats={31: 50})],
                    level=69, strength=60, dexterity=55,
                    gold=50000, char_class="sorceress")
    prof = BuildProfile(char_class="sorceress")
    claw = gi("skr", quality=3, stats={31: 10})
    check("an assassin claw (skr) is not a gem",
          evaluate_ground_item(claw, inv, prof, mode="auto", base_dir=tmp,
                               hands_off=True) is None)
    cap = gi("skp", quality=4, stats={31: 5})
    why = evaluate_ground_item(cap, inv, prof, mode="auto", base_dir=tmp,
                               hands_off=True)
    check("a Skull Cap (skp) is not a gem", why is None, str(why))
    skull = gi("skz", quality=2, stats={})
    why2 = evaluate_ground_item(skull, inv, prof, mode="auto", base_dir=tmp,
                                hands_off=True)
    check("a real skull gem (skz) is still a gem",
          why2 == "perfect gem", str(why2))


def test_field_clicks_are_nudged_off_unwanted_ground_items() -> None:
    reader = NudgeReader()
    ml = MemLoot(reader, types.SimpleNamespace())
    junk = (7, 103.0, 100.0)                 # 3 east of the player
    ml._junk_near = lambda p: [junk]
    ix, iy = reader.world_to_screen(103.0, 100.0, 100.0, 100.0)
    nx, ny = ml.nudge_click(ix, iy, reader.player())
    check("a click on an unwanted item is moved off it",
          nx != ix and abs(nx - ix) > 28 and ny == iy, f"({ix},{iy})->({nx},{ny})")
    check("a click on empty ground is left alone",
          ml.nudge_click(ix + 200, iy, reader.player()) == (ix + 200, iy))
    reader.foes = [types.SimpleNamespace(x=103.0, y=100.0)]
    check("a click on a monster standing over the junk is left alone",
          ml.nudge_click(ix, iy, reader.player()) == (ix, iy))

    # combat's melee / walk-kite clicks go through the same nudge
    reader.foes = []
    events = []
    inp = types.SimpleNamespace(
        click=lambda x, y, button="left": events.append((x, y)))
    cmb = SorceressCombat(BotConfig(), inp, None, targeting=None)
    cmb.item_click_nudge = lambda sx, sy: ml.nudge_click(sx, sy)
    cmb._field_click(ix, iy)
    check("combat field clicks are nudged too",
          events and events[0] == (nx, ny), str(events))


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
    print("\nALL PASS" if not FAILS else f"\n{len(FAILS)} FAILED: {FAILS}")
    sys.exit(1 if FAILS else 0)
