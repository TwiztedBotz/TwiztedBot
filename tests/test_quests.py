"""
Quests in the game's order, and The Search for Cain as a script.

User, 2026-11-15 18:16: "We completely missed The search for Cain quest,
we should attempt to complete quests in order for acts 1-3, act 4 is a bit
different and act 5 has some prerequisites like 1-3."

The Cain run is simulated end to end with fakes: Dark Wood tree -> scroll
-> Akara -> Cairn Stones -> red portal -> Tristram gibbet -> Akara.
"""

import json
import os
import sys
import tempfile
import types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))

from bot import planner                                      # noqa: E402
from bot.planner import (CharProgress, Objective, Progression,  # noqa: E402
                         next_objective)
from bot.quests import QuestFacts, cain_stage, talk_result   # noqa: E402

FAILS = []
CAN = {"den_of_evil", "claim:den_of_evil", "cain", "countess"}


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if detail else ""))
    if not cond:
        FAILS.append(name)


# ---- order ------------------------------------------------------------------

def test_order():
    prog = Progression()
    keys = [q.key for q in prog.quests]
    check("Act 1 in the order a player does it",
          keys[:6] == ["den_of_evil", "blood_raven", "cain", "countess",
                       "tools_of_the_trade", "andariel"], keys[:6])
    check("Act 2: staff parts and the Summoner before Duriel",
          keys.index("horadric_staff") < keys.index("tainted_sun")
          < keys.index("duriel") and keys.index("summoner")
          < keys.index("duriel"))
    d = {q.key: q for q in prog.quests}
    check("the staff waits for the cube only, not for the amulet",
          d["horadric_staff"].requires == ["horadric_cube"])
    d = {q.key: q for q in prog.quests}
    check("Duriel needs the staff and the Summoner",
          set(d["duriel"].requires) == {"horadric_staff", "summoner"})
    check("Mephisto needs Khalim's Will and the council",
          set(d["mephisto"].requires) == {"khalims_will", "blackened_temple"})
    check("Baal needs the Ancients; Nihlathak needs Anya",
          d["baal"].requires == ["ancients"]
          and d["nihlathak"].requires == ["anya"])

    cp = CharProgress()
    cp.mark_claimed("den_of_evil")
    o = next_objective(10, prog, cp, can_do=CAN)
    check("level 10, Den done: Cain comes before the Countess",
          o.kind == "quest" and o.quest == "cain" and o.area == 5,
          o.describe())
    o = next_objective(7, prog, cp, can_do=CAN)
    check("level 7: level up for Cain (8), do not jump ahead",
          o.kind == "farm" and "next quest: cain" in o.reason, o.describe())
    cp.mark_claimed("cain")
    o = next_objective(10, prog, cp, can_do=CAN)
    check("Cain done: the Countess", o.quest == "countess", o.describe())
    cp2 = CharProgress()
    cp2.mark_claimed("den_of_evil")
    cp2.failed[cp2.key("cain")] = 3
    o = next_objective(10, prog, cp2, can_do=CAN)
    check("Cain given up after 3 failures: the Countess",
          o.quest == "countess", o.describe())
    o = next_objective(10, prog, cp, can_do=CAN, priority="leveling")
    check("leveling priority: no side quests", o.kind == "farm",
          o.describe())


def test_old_progression_file_gets_new_quests():
    d = tempfile.mkdtemp()
    path = os.path.join(d, "progression.json")
    old = {"level_for_nightmare": 45, "quests": [
        {"key": "den_of_evil", "act": 1, "area": 8, "reward": "x",
         "level": {"normal": 4, "nightmare": 45, "hell": 91}},
        {"key": "countess", "act": 1, "area": 20, "reward": "x",
         "level": {"normal": 11, "nightmare": 45, "hell": 80}}]}
    json.dump(old, open(path, "w"))
    prog = Progression.load(path)
    q = {x.key: x for x in prog.quests}
    check("old file: every quest present, in order",
          [x.key for x in prog.quests] == [x.key for x in
                                           planner.DEFAULT_QUESTS])
    check("old file: the user's levels kept",
          q["den_of_evil"].level["normal"] == 4
          and q["countess"].level["normal"] == 11)
    check("old file: the game's facts win (Countess in Tower Cellar 5)",
          q["countess"].area == 25)
    saved = json.load(open(path))
    check("old file rewritten with the new quests",
          len(saved["quests"]) == len(planner.DEFAULT_QUESTS))


def test_quest_picked_on_setup_tab():
    # user, 18:47: "a drop down list of which quest to do when questing is
    # selected" -- until the game's quest log can be read
    prog = Progression()
    cp = CharProgress()
    cp.mark_claimed("den_of_evil")
    o = next_objective(8, prog, cp, can_do=CAN, priority="questing",
                       quest_choice="countess")
    check("questing + Countess picked at level 8: the Countess first",
          o.quest == "countess" and o.area == 25, o.describe())
    o = next_objective(8, prog, cp, can_do=CAN, priority="auto",
                       quest_choice="countess")
    check("auto priority ignores the pick", o.quest == "cain", o.describe())
    o = next_objective(10, prog, cp, can_do=CAN, priority="questing",
                       quest_choice="tools_of_the_trade")
    check("a pick the bot cannot do: the game's order, with a note",
          o.quest == "cain" and "your pick" in o.reason, o.describe())
    cp.mark_claimed("countess")
    o = next_objective(10, prog, cp, can_do=CAN, priority="questing",
                       quest_choice="countess")
    check("the pick done: back to the game's order", o.quest == "cain",
          o.describe())
    cp.set_done("countess", False)
    check("Mark not done: the quest is open again (steps, failures gone)",
          not cp.is_done("countess") and not cp.is_claimed("countess"))
    cp.failed[cp.key("cain")] = 2
    cp.steps[cp.key("cain")] = ["akara"]
    cp.set_done("cain", True)
    check("Mark done: done and collected, failures cleared",
          cp.is_done("cain") and cp.is_claimed("cain")
          and cp.key("cain") not in cp.failed)


# ---- the Cain script -----------------------------------------------------------

def test_cain_stages():
    f = QuestFacts(area=1)
    check("start: the tree in Dark Wood", cain_stage(f).name == "tree"
          and cain_stage(f).area == 5)
    f.codes = {"bks"}
    check("scroll in the bag: Akara reads it",
          cain_stage(f).kind == "talk" and cain_stage(f).npc == "akara")
    f.codes = {"bkd"}
    s = cain_stage(f)
    check("key in the bag: the stones, portal to Tristram",
          s.name == "stones" and s.area == 4 and s.portal == 60
          and s.portal_to == 38 and set(s.objects) == {17, 18, 19, 20, 21})
    f.area = 38
    check("in Tristram: the gibbet", cain_stage(f).objects == (26,))
    f.steps = {"gibbet"}
    check("Cain free: Akara's reward", cain_stage(f).name == "reward")
    f.steps = {"gibbet", "reward"}
    check("rewarded: done", cain_stage(f) is None)
    st = cain_stage(QuestFacts(1, {"bks"}))
    step, _ = talk_result("cain", st, QuestFacts(1, {"bks"}),
                          QuestFacts(1, {"bkd"}))
    check("talk: scroll became the key -> step akara", step == "akara")
    step, _ = talk_result("cain", st, QuestFacts(1, {"bks"}),
                          QuestFacts(1, {"bks"}))
    check("talk: scroll unread -> no step", step is None)


class FakeWorld:
    """Just enough game for BotEngine._quest_step."""

    def __init__(self):
        self.area = 1
        self.pos = [0.0, 0.0]
        self.codes = set()
        self.objects = []          # SimpleNamespace(cls, id, mode, x, y)
        self.log = []


def make_engine(w: FakeWorld):
    from bot import fsm
    from bot.memory.d2r_objects import WorldObject
    e = fsm.BotEngine.__new__(fsm.BotEngine)
    e.d2r = types.SimpleNamespace(player=lambda: types.SimpleNamespace(
        x=w.pos[0], y=w.pos[1], stats={12: 10}))

    class Nav:
        target_area = None
        cleared = set()
        visited = {}
        _game = 1

        def area(self):
            return w.area

        def in_town(self):
            return w.area == 1

        def move_toward(self, goal, why=""):
            w.log.append(("move", why))
            w.pos[:] = [goal[0] - 2, goal[1] - 2]
            return types.SimpleNamespace(moved=True)
    e.mem_nav = Nav()

    class Objs:
        def find(self, classes):
            return [WorldObject(0, o.cls, o.id, o.mode, o.x, o.y)
                    for o in w.objects if o.cls in set(classes)]

        def operate(self, o, wait=3.0):
            for x in w.objects:
                if x.id == o.id:
                    x.mode = 1
                    w.log.append(("click", x.cls))
                    if x.cls == 30:            # the tree drops the scroll
                        w.ground = "bks"
            return True

        def operate_once(self, o, up, wait=1.2):
            w.log.append(("touch", o.cls, up))
            order = getattr(w, "stone_order", None)
            need_up = getattr(w, "stone_up", None)
            for x in w.objects:
                if x.id == o.id:
                    if need_up is not None and up != need_up:
                        return False             # missed the sprite
                    if order and x.cls != order[0]:
                        return False             # out of turn: nothing
                    if order:
                        order.pop(0)
                    x.mode = 1
                    w.log.append(("click", x.cls))
            return True

        def enter(self, o, arrived, wait=6.0):
            w.log.append(("portal", o.cls))
            w.area = 38
            w.objects = [types.SimpleNamespace(cls=26, id=90, mode=0,
                                               x=5.0, y=5.0)]
            return arrived()
    e.mem_objects = Objs()

    def sweep(max_items=10, budget_sec=25.0):
        g = getattr(w, "ground", None)
        if g:
            w.codes.add(g)
            w.ground = None
            return 1
        return 0
    from bot.memory.d2r_items import code_to_cls
    from bot.memory.d2r_loot import GroundItem

    def ground_items():
        g = getattr(w, "ground", None)
        return [GroundItem(0, code_to_cls(g), 555, 1.0, 1.0, 2, 0, {})] \
            if g else []

    def pick_one(it, reason=""):
        w.log.append(("pick", it.cls))
        w.codes.add(w.ground)
        w.ground = None
        return True
    e.mem_loot = types.SimpleNamespace(sweep=sweep, ground_items=ground_items,
                                       pick_one=pick_one)

    def talk(npc):
        w.log.append(("talk", npc))
        if "bks" in w.codes:
            w.codes.discard("bks")
            w.codes.add("bkd")
        return True
    e.mem_town = types.SimpleNamespace(talk=talk)

    def town_trip(why, force=False, in_town=None, stay=False):
        w.log.append(("town_trip", stay))
        w.area = 1
        if in_town:
            in_town()
        return True
    e.runner = types.SimpleNamespace(town_trip=town_trip)
    d = tempfile.mkdtemp()
    e._progress_path = os.path.join(d, "progress.json")
    e._char_progress = CharProgress()
    e._plan_objective = lambda: None
    e.objective = Objective("quest", 5, "test", "cain")
    return e


def test_cain_end_to_end():
    from bot.memory import d2r_items
    w = FakeWorld()
    real_read = d2r_items.Inventory.read
    d2r_items.Inventory.read = staticmethod(lambda r, *a, **k: types.SimpleNamespace(
        items=[types.SimpleNamespace(info=types.SimpleNamespace(code=c))
               for c in w.codes]))
    try:
        e = make_engine(w)
        nav = e.mem_nav
        obj = e._scripted_objective(e.objective, nav)
        check("planner points the nav at Dark Wood", nav.target_area == 5
              and obj.area == 5, obj.describe())
        check("in town: the hook leaves exploring to the nav",
              e._quest_step() is False)
        w.area = 5
        w.pos[:] = [100.0, 100.0]
        w.objects = [types.SimpleNamespace(cls=30, id=7, mode=0, x=0.0,
                                           y=0.0)]
        e._quest_step()
        check("tree far away: walk to it", w.log[-1][0] == "move", w.log)
        e._quest_step()
        check("next to the tree: click it, the scroll drops",
              ("click", 30) in w.log and w.ground == "bks", w.log)
        e._quest_step()
        check("the scroll is picked up first (19:05 live: it was left)",
              ("pick", 539) in w.log and "bks" in w.codes, w.codes)
        e._quest_inv = None
        e._quest_step()
        check("scroll: town trip that stays in town, Akara reads it",
              ("town_trip", True) in w.log and ("talk", "akara") in w.log
              and "bkd" in w.codes
              and "akara" in e._char_progress.quest_steps("cain"),
              w.log[-3:])
        e._quest_inv = None
        e._quest_step()
        check("then: the stones in Stony Field", nav.target_area == 4)
        w.area = 4
        w.pos[:] = [0.0, 0.0]
        w.objects = [types.SimpleNamespace(cls=c, id=20 + c, mode=0,
                                           x=float(c - 17) * 3, y=0.0)
                     for c in (17, 18, 19, 20, 21)]
        for _ in range(8):
            e._quest_step()
        clicked = [x[1] for x in w.log if x[0] == "click"]
        check("all five stones touched",
              set(clicked) >= {17, 18, 19, 20, 21}, clicked)
        w.objects.append(types.SimpleNamespace(cls=60, id=60, mode=0,
                                               x=6.0, y=6.0))
        e._quest_step()
        check("red portal: taken to Tristram", ("portal", 60) in w.log
              and w.area == 38)
        e._quest_inv = None
        for _ in range(3):
            e._quest_step()
        check("Tristram: gibbet clicked, step saved",
              ("click", 26) in w.log
              and "gibbet" in e._char_progress.quest_steps("cain"))
        e._quest_step()
        check("Cain free: back to Akara for the reward",
              e._char_progress.is_claimed("cain")
              and e._char_progress.is_done("cain"), w.log[-3:])
        check("finished: no stage left", e._quest_stage("cain") is None)
        saved = json.load(open(e._progress_path))
        check("progress saved", "normal:cain" in saved["claimed"], saved)
    finally:
        d2r_items.Inventory.read = real_read


def test_cairn_stones_in_a_hidden_order():
    # user, 19:34: the stones light only in the order on the scroll, which
    # changes; 19:16 live the bot kept clicking the first one
    from bot.memory import d2r_items
    w = FakeWorld()
    real_read = d2r_items.Inventory.read
    d2r_items.Inventory.read = staticmethod(lambda r, *a, **k: types.SimpleNamespace(
        items=[types.SimpleNamespace(info=types.SimpleNamespace(code=c))
               for c in w.codes]))
    try:
        e = make_engine(w)
        e.STONE_WAIT = 0.0
        w.codes = {"bkd"}
        w.area = 4
        w.objects = [types.SimpleNamespace(cls=c, id=20 + c, mode=0,
                                           x=float(c - 17) * 3, y=0.0)
                     for c in (17, 18, 19, 20, 21)]
        w.stone_order = [20, 18, 21, 17, 19]       # Delta, Beta, ...
        w.stone_up = 50                             # only 50 px reaches
        e._quest_inv = None
        for _ in range(200):
            if all(o.mode for o in w.objects):
                break
            e._quest_step()
        lit = [x[1] for x in w.log if x[0] == "click"]
        touches = [x for x in w.log if x[0] == "touch"]
        check("hidden order + one working height: all five stones lit",
              lit == [20, 18, 21, 17, 19], lit)
        check("the height that worked is kept",
              all(t[2] == 50 for t in touches[-5:]), touches[-5:])
        check("done well inside the pass limit",
              e._stones["pass"] < e.STONE_PASSES,
              f"{e._stones['pass']} passes, {len(touches)} touches")
        w.objects.append(types.SimpleNamespace(cls=60, id=60, mode=0,
                                               x=6.0, y=6.0))
        e._quest_step()
        check("then the red portal to Tristram", w.area == 38)
    finally:
        d2r_items.Inventory.read = real_read


def test_tristram_head_for_the_middle():
    # 19:44-19:46 live: room by room round the edge of Tristram, no gibbet
    from bot.memory import d2r_items
    w = FakeWorld()
    real_read = d2r_items.Inventory.read
    d2r_items.Inventory.read = staticmethod(
        lambda r, *a, **k: types.SimpleNamespace(items=[]))
    try:
        e = make_engine(w)
        w.area = 38
        w.pos[:] = [25000.0, 5100.0]
        w.objects = []
        e.mem_nav.maps = types.SimpleNamespace(
            level_addr=lambda: 1,
            level_rect=lambda a: (25000, 5000, 200, 200))   # middle 25100,5100
        moved = e._quest_step()
        check("no gibbet in sight: walk toward the middle of Tristram",
              moved is True and w.log[-1] == ("move", "quest: free Cain from "
                                              "the gibbet in Tristram"),
              w.log[-1:])
        w.pos[:] = [25098.0, 5098.0]
        check("middle reached without it: ordinary exploring",
              e._quest_step() is False)
        w.objects = [types.SimpleNamespace(cls=26, id=90, mode=0, x=25120.0,
                                           y=5100.0)]
        e._quest_step()
        check("gibbet in memory: straight to it", w.log[-1][0] == "move")
    finally:
        d2r_items.Inventory.read = real_read


def test_ring_put_in_the_other_slot_settles():
    # 19:47 live: rare rin#3095 and magic rin#127 swapped each other nine
    # times -- Shift+click let the game replace the right ring, not the
    # weaker left one the plan chose
    from bot.memory import d2r_town as T
    town = T.MemTown.__new__(T.MemTown)
    town.failed_equips = set()
    town.log = lambda *a, **k: None
    rare = types.SimpleNamespace(id=3095, slot="right_ring",
                                 describe=lambda: "rare rin#3095",
                                 as_dict=lambda: {})
    strong = types.SimpleNamespace(id=127, slot="right_ring",
                                   describe=lambda: "magic rin#127",
                                   as_dict=lambda: {})
    weak = types.SimpleNamespace(id=9, slot="left_ring",
                                 describe=lambda: "magic rin#9",
                                 as_dict=lambda: {})
    town._item = lambda i: rare if i == 3095 else None
    d = types.SimpleNamespace(slot="left_ring", replaces=weak)
    town._check_slot(rare, d, {"right_ring": strong, "left_ring": weak})
    check("the ring the game pushed out is left alone (no swap loop)",
          town.failed_equips == {127}, town.failed_equips)
    town.failed_equips = set()
    d2 = types.SimpleNamespace(slot="right_ring", replaces=strong)
    town._check_slot(rare, d2, {"right_ring": strong, "left_ring": weak})
    check("the planned slot: nothing to note", town.failed_equips == set())


def test_tools_of_the_trade_and_andariel_next():
    # user, 20:45: Countess and Cain done -- "so we are off to the
    # monastery next"
    from bot.quests import tools_stage
    s = tools_stage(QuestFacts(area=1))
    check("Tools of the Trade: the Malus stand (108) in the Barracks",
          s.area == 28 and s.objects == (108,) and s.item == "hdm")
    s = tools_stage(QuestFacts(area=28, codes={"hdm"}))
    check("Malus in the bag: to Charsi", s.kind == "talk"
          and s.npc == "charsi")
    step, _ = talk_result("tools_of_the_trade", s,
                          QuestFacts(1, {"hdm"}), QuestFacts(1, set()))
    check("Charsi took the Malus: done", step == "reward")
    from bot.fsm import BotEngine
    can = set(BotEngine.QUESTS_POSSIBLE)
    prog = Progression()
    cp = CharProgress()
    for q in ("den_of_evil", "blood_raven", "cain", "countess"):
        cp.mark_claimed(q)
    o = next_objective(13, prog, cp, can_do=can)
    check("level 13: Tools of the Trade", o.quest == "tools_of_the_trade"
          and o.area == 28, o.describe())
    cp.mark_claimed("tools_of_the_trade")
    o = next_objective(15, prog, cp, can_do=can)
    check("level 15: Andariel (a boss objective)", o.kind == "boss"
          and o.quest == "andariel" and o.area == 37, o.describe())


def test_quest_items_are_kept_and_never_worn():
    from bot.gear import BuildProfile, plan_gear
    from bot.memory.d2r_items import Inventory, OwnedItem, code_to_cls
    from bot.memory.d2r_loot import GroundItem, default_rule
    malus = OwnedItem(addr=0, cls=code_to_cls("hdm"), id=77, mode=0,
                      quality=2, flags=0x10, body=0, page=0, x=0, y=0,
                      stats={21: 6, 22: 15}, layered={})
    inv = Inventory(items=[malus], level=13, gold=20000)
    plan = plan_gear(inv, BuildProfile(char_class="sorceress"),
                     where="field")
    kept = [d.item.id for d in plan.keep]
    check("the Horadric Malus stays in the bag, not sold, dropped or worn",
          77 in kept and not plan.equip and not plan.drop and not plan.sell,
          [(d.action, d.reason) for d in plan.keep + plan.drop + plan.sell])
    g = GroundItem(0, code_to_cls("hdm"), 9, 0.0, 0.0, 2, 0, {21: 6, 22: 15})
    check("the Malus on the ground is picked up", default_rule(g, 13)
          == "quest item")


def test_unfound_object_counts_failures():
    w = FakeWorld()
    e = make_engine(w)
    nav = e.mem_nav
    from bot.memory import d2r_items
    real_read = d2r_items.Inventory.read
    d2r_items.Inventory.read = staticmethod(
        lambda r, *a, **k: types.SimpleNamespace(items=[]))
    try:
        nav.cleared = {5}
        e._scripted_objective(e.objective, nav)
        check("Dark Wood swept without the tree: sweep again",
              5 not in nav.cleared
              and not e._char_progress.failed.get("normal:cain"))
        nav.cleared = {5}
        e._scripted_objective(e.objective, nav)
        check("second sweep without it: a failure is counted",
              e._char_progress.failed.get("normal:cain") == 1)
        check("a swept quest level is never taken as 'quest done'",
              not e._char_progress.is_done("cain"))
    finally:
        d2r_items.Inventory.read = real_read


def test_open_portal_only_when_it_is_the_quick_way():
    # 18:56 live: a portal left in Tower Cellar 5 was taken while the
    # objective was Dark Wood
    from bot.quest_runner import QuestRunner
    r = QuestRunner.__new__(QuestRunner)
    r.wp_known = lambda: {1, 3, 4}
    nav = types.SimpleNamespace(target_area=5, area=lambda: 1)
    r.portal_from = 25
    check("portal to Cellar 5, target Dark Wood, Stony Field waypoint known:"
          " skip the portal", r._portal_worth_it(nav) is False)
    r.portal_from = None
    check("portal of unknown origin (bot start): skip it when a waypoint "
          "route is known", r._portal_worth_it(nav) is False)
    r.portal_from = 5
    check("portal back to Dark Wood itself: take it",
          r._portal_worth_it(nav) is True)
    r.portal_from = 10
    check("portal to the Underground Passage next door: take it",
          r._portal_worth_it(nav) is True)
    nav.target_area = None
    r.portal_from = 25
    check("no target (collecting a reward): take it",
          r._portal_worth_it(nav) is True)


def test_loot_leaves_what_the_bot_dropped():
    # 19:01-19:02 live: magic spear dropped, picked up again, dropped again
    from bot.memory.d2r_loot import GroundItem, MemLoot
    loot = MemLoot.__new__(MemLoot)
    loot.nav = types.SimpleNamespace(_game=7)
    loot.never_ids = {(7, 2836)}
    loot._given_up = set()
    loot._logged = set()
    loot.log_path = os.path.join(tempfile.mkdtemp(), "loot.jsonl")
    loot.belt_layout = None
    loot.extra_rule = None
    loot.rule = lambda it, lvl: "magic"
    spear = GroundItem(0, 18, 2836, 1.0, 1.0, 4, 0, {})
    other = GroundItem(0, 18, 2900, 2.0, 2.0, 4, 0, {})
    loot.ground_items = lambda: [spear, other]
    loot.r = types.SimpleNamespace(player=lambda: types.SimpleNamespace(
        x=0.0, y=0.0, stats={12: 11}))
    ids = [i.id for i in loot.wanted()]
    check("the dropped spear stays on the ground, others are picked",
          ids == [2900], ids)
    loot.nav._game = 8
    ids = [i.id for i in loot.wanted()]
    check("a new game: the same id is a different item", 2836 in ids, ids)


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
    print("\nALL PASS" if not FAILS else f"\n{len(FAILS)} FAILED: {FAILS}")
    sys.exit(1 if FAILS else 0)
