"""
Acts 4 and 5 as scripts (bot/quests.py): Prison of Ice (Anya), Betrayal of
Harrogath (Nihlathak), Rite of Passage (the Ancients), Eve of Destruction
(Baal's waves and portal) and Terror's End (the five Chaos Sanctuary
seals and their bosses). Also the ids those scripts stand on, checked
against objects.txt / monstats.txt / superuniques.txt / misc.txt
(blizzhackers d2data, *ID / *hcIdx columns), and the "hold" stage kind in
the FSM with a fake game.
"""

import os
import sys
import types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))

from bot import quests as Q                                  # noqa: E402
from bot.memory import d2r_nav as N                          # noqa: E402
from bot.memory.d2r_bosses import QUEST_BOSSES, BossWatch    # noqa: E402
from bot.quests import QuestFacts, stage_for, talk_result    # noqa: E402

FAILS = []
NS = types.SimpleNamespace


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name
          + (f"  [{detail}]" if detail else ""))
    if not cond:
        FAILS.append(name)


# ---- ids -------------------------------------------------------------------

def test_ids_match_the_game_tables():
    check("Frozen Anya is object 558 (fana); 460 is her platform preset",
          Q.OBJ_FROZEN_ANYA == 558 and Q.PRESET_ANYA == 460)
    check("the Altar of the Heavens is 546, the Keep door 547",
          Q.OBJ_ANCIENTS_ALTAR == 546 and Q.OBJ_KEEP_DOOR == 547)
    check("Baal's portal is object 563, his throne monster 543, Baal 544",
          Q.OBJ_BAAL_PORTAL == 563 and Q.MON_BAAL_THRONE == 543
          and Q.MON_BAAL_CRAB == 544)
    check("the Ancients are monsters 540-542",
          Q.MON_ANCIENTS == (540, 541, 542))
    check("seals 392-396, bosses Vizier 306 / De Seis 312 / Infector 362",
          sorted(Q.ALL_SEALS) == [392, 393, 394, 395, 396]
          and Q.SEAL_BOSSES == (306, 312, 362))
    check("the Gidbinn is g33 (g34 is the Golden Bird)",
          Q.ITEM_GIDBINN == "g33")
    check("Malah's Potion ice, the Scroll of Resistance tr2",
          Q.ITEM_MALAH_POTION == "ice" and Q.ITEM_RESIST_SCROLL == "tr2")
    shenk = QUEST_BOSSES["shenk"]
    check("Shenk is the super unique on overseer1 (479), no 'any super "
          "unique' (Dac Farren lives there too)",
          shenk.classes == frozenset({479}) and shenk.super_unique
          and not shenk.any_super_in_area)
    check("Nihlathak 526 in the Halls of Vaught, Baal 544 in the Chamber",
          QUEST_BOSSES["nihlathak"].classes == frozenset({526})
          and QUEST_BOSSES["nihlathak"].area == 124
          and QUEST_BOSSES["baal"].classes == frozenset({544})
          and QUEST_BOSSES["baal"].area == 132)


def test_dac_farren_is_not_shenk():
    units = [NS(cls=494, id=7, addr=1, dead=True, stats={6: 0}, x=0, y=0)]
    r = NS(units=lambda types_=None: units, player=lambda: None)
    w = BossWatch(r, flags=lambda uid, addr: 0x02)      # super unique
    check("a dead Dac Farren (imp3, super unique) does not finish Shenk",
          w.check("shenk", 110) == "unseen")
    units[:] = [NS(cls=479, id=9, addr=2, dead=True, stats={6: 0}, x=0, y=0)]
    check("a dead super unique overseer1 does", w.check("shenk", 110)
          == "dead")


# ---- Anya --------------------------------------------------------------------

def test_anya_in_order():
    f = QuestFacts(109)
    s = stage_for("anya", f)
    check("start: find her frozen in the Frozen River (one click)",
          s.name == "found" and s.area == 114 and s.objects == (558,)
          and s.preset == (460,) and s.step_on_click)
    f.steps = {"found"}
    s = stage_for("anya", f)
    check("found: Malah's Potion", s.kind == "talk" and s.npc == "malah"
          and s.name == "potion")
    f.codes = {"ice"}
    s = stage_for("anya", f)
    check("potion in the bag: back to thaw her", s.name == "thaw"
          and s.area == 114 and s.objects == (558,))
    f.codes, f.steps = set(), {"found", "thaw"}
    s = stage_for("anya", f)
    check("thawed: Malah's reward", s.name == "reward" and s.npc == "malah")
    f.codes, f.steps = {"tr2"}, {"found", "thaw", "reward"}
    s = stage_for("anya", f)
    check("the scroll in the bag is read, even after the reward",
          s.kind == "use" and s.item == "tr2")
    f.codes = set()
    s = stage_for("anya", f)
    check("read, Malah done: the quest's last step is the talk to Anya",
          s.name == "anya_talk" and s.kind == "talk" and s.npc == "anya"
          and s.area == 109)
    f.steps = {"found", "thaw", "reward", "anya_talk"}
    check("talked to Anya: done", stage_for("anya", f) is None)
    # the progress file of that night: Malah's reward recorded, no thaw
    # step, Anya not talked to yet
    s = stage_for("anya", QuestFacts(114, set(),
                                     {"found", "potion", "potion_try",
                                      "reward"}))
    check("reward recorded without thaw: still the talk to Anya",
          s is not None and s.name == "anya_talk" and s.npc == "anya")


def test_malah_talks():
    st = stage_for("anya", QuestFacts(109, set(), {"found"}))
    step, _ = talk_result("anya", st, QuestFacts(109), QuestFacts(109, {"ice"}))
    check("Malah gave the potion: step recorded", step == "potion")
    step, _ = talk_result("anya", st, QuestFacts(109), QuestFacts(109))
    check("no potion: the talk did not do it", step is None)
    st = stage_for("anya", QuestFacts(109, set(), {"found", "thaw"}))
    step, _ = talk_result("anya", st, QuestFacts(109), QuestFacts(109, {"tr2"}))
    check("the reward talk is the reward", step == "reward")
    st = stage_for("anya", QuestFacts(109, set(),
                                      {"found", "thaw", "reward"}))
    step, _ = talk_result("anya", st, QuestFacts(109), QuestFacts(109))
    check("Anya talked to: step recorded", step == "anya_talk")


# ---- Nihlathak -----------------------------------------------------------------

def test_nihlathak_through_anyas_portal():
    s = stage_for("nihlathak", QuestFacts(109))
    check("first Anya, who opens the portal", s.kind == "talk"
          and s.npc == "anya")
    s = stage_for("nihlathak", QuestFacts(109, set(), {"anya_talk"}))
    check("then her red portal to Nihlathak's Temple", s.portal == 60
          and s.portal_to == 121 and s.area == 109)
    for lvl in (121, 122, 123):
        s = stage_for("nihlathak", QuestFacts(lvl, set(), {"anya_talk"}))
        check(f"in the temple ({lvl}): on to the Halls of Vaught",
              s.kind == "boss" and s.area == 124)
    check("rewarded: done",
          stage_for("nihlathak", QuestFacts(109, set(), {"reward"})) is None)


# ---- the Ancients ----------------------------------------------------------------

def test_ancients():
    s = stage_for("ancients", QuestFacts(118))
    check("first the altar on Arreat Summit, with its text box closed",
          s.name == "altar" and s.area == 120 and s.objects == (546,)
          and s.dismiss and set(s.hold) == {540, 541, 542})
    s = stage_for("ancients", QuestFacts(120, opened={546}))
    check("called: hold by the altar until they wake", s.kind == "hold"
          and s.name == "wake" and s.anchor == (546,))
    s = stage_for("ancients", QuestFacts(120, opened={546}, alive={541}))
    check("one alive: fight them by the altar", s.kind == "hold"
          and s.name == "fight")
    s = stage_for("ancients", QuestFacts(120, opened={546},
                                         dead={540, 541, 542}))
    check("all three dead: the game's log takes it from here", s is None)
    check("back after leaving (they reset): the altar again",
          stage_for("ancients", QuestFacts(120)).name == "altar")


# ---- Baal ----------------------------------------------------------------------

def test_baal_waves_then_portal_then_baal():
    s = stage_for("baal", QuestFacts(109))
    check("from town: the throne room, holding by Baal's throne",
          s.kind == "hold" and s.area == 131 and s.anchor == (543,)
          and s.anchor_is_monster and 571 in s.hold and 23 in s.hold)
    s = stage_for("baal", QuestFacts(131, loaded={543}))
    check("throne room, Baal still seated: hold for the waves",
          s.name == "waves")
    s = stage_for("baal", QuestFacts(131, loaded={543, 563}))
    check("his portal object loaded but not open: still the waves "
          "(no entering it before the waves die)",
          s.name == "waves" and s.kind == "hold")
    s = stage_for("baal", QuestFacts(131, loaded={543}, opened={563}))
    check("his portal is up: take it to the Worldstone Chamber",
          s.portal == 563 and s.portal_to == 132)
    s = stage_for("baal", QuestFacts(132))
    check("in the Chamber: fight Baal", s.kind == "boss" and s.area == 132)
    check("Baal dead: done", stage_for("baal", QuestFacts(132, dead={544}))
          is None)


# ---- Diablo's seals --------------------------------------------------------------

def test_chaos_sanctuary_seals_in_order():
    s = stage_for("diablo", QuestFacts(107))
    check("outside: to the Chaos Sanctuary", s.area == 108
          and s.kind == "boss")
    s = stage_for("diablo", QuestFacts(108))
    check("the Vizier's two seals first, bosses killed before clicks",
          s.name == "seal_vizier" and set(s.objects) == {395, 396}
          and set(s.boss_first) == {306, 312, 362} and s.preset == s.objects)
    s = stage_for("diablo", QuestFacts(108, opened={395}))
    check("one open: the other", s.objects == (396,))
    s = stage_for("diablo", QuestFacts(108, opened={395, 396}))
    check("both open: hold at the seal for the Grand Vizier",
          s.kind == "hold" and s.hold == (306,) and s.anchor == (396,))
    s = stage_for("diablo", QuestFacts(108, opened={395, 396}, dead={306}))
    check("Vizier dead: De Seis's seal", s.objects == (394,))
    f = QuestFacts(108, opened={395, 396, 394}, dead={306, 312})
    check("then the Infector's", set(stage_for("diablo", f).objects)
          == {392, 393})
    f = QuestFacts(108, opened=set(Q.ALL_SEALS), dead={306, 312, 362})
    s = stage_for("diablo", f)
    check("all open, all three dead: Diablo at the star",
          s.kind == "boss" and s.seek == "center")
    f.dead.add(243)
    check("Diablo dead: done", stage_for("diablo", f) is None)


# ---- the Golden Bird (Act 3) --------------------------------------------------------

def test_golden_bird():
    s = stage_for("golden_bird", QuestFacts(75))
    check("start: a unique in Spider Forest for the Jade Figurine",
          s.area == 76 and s.loot and s.item == "j34" and s.objects == ())
    s = stage_for("golden_bird", QuestFacts(76, {"j34"}))
    check("figurine: Meshif", s.kind == "talk" and s.npc == "meshif")
    s = stage_for("golden_bird", QuestFacts(75, {"g34"}, {"meshif"}))
    check("the bird: Cain first", s.npc == "cain" and s.name == "cain")
    s = stage_for("golden_bird", QuestFacts(75, {"g34"}, {"meshif", "cain"}))
    check("then Alkor", s.npc == "alkor" and s.name == "alkor")
    s = stage_for("golden_bird", QuestFacts(75, set(), {"meshif", "cain"}))
    check("Cain kept the bird: Alkor for the potion", s.name == "potion")
    s = stage_for("golden_bird", QuestFacts(75, {"xyz"}, {"meshif", "alkor"}))
    check("the potion: drink it", s.kind == "use" and s.item == "xyz")
    s = stage_for("golden_bird", QuestFacts(75, set(), {"meshif", "alkor"}))
    check("bird given, no potion yet: ask Alkor again", s.name == "potion"
          and s.npc == "alkor")
    check("drunk: done", stage_for("golden_bird", QuestFacts(
        75, set(), {"meshif", "alkor", "reward"})) is None)
    st = stage_for("golden_bird", QuestFacts(75, {"j34"}))
    check("Meshif's trade recorded only when the bird arrives",
          talk_result("golden_bird", st, QuestFacts(75, {"j34"}),
                      QuestFacts(75, {"g34"}))[0] == "meshif"
          and talk_result("golden_bird", st, QuestFacts(75, {"j34"}),
                          QuestFacts(75, {"j34"}))[0] is None)
    st = stage_for("golden_bird", QuestFacts(75, set(), {"alkor"}))
    check("Alkor still brewing: 'not yet', asked again later (2 min+)",
          talk_result("golden_bird", st, QuestFacts(75),
                      QuestFacts(75))[0] == Q.WAIT and st.retry_sec >= 120)
    check("...and the potion when it is ready",
          talk_result("golden_bird", st, QuestFacts(75),
                      QuestFacts(75, {"xyz"}))[0] == "alkor")
    from bot.memory.d2r_town import MemTown
    check("Meshif is found at the Kurast Docks too (meshif2, class 264)",
          MemTown._npc_classes("meshif") == {210, 264})
    check("other NPCs unchanged", MemTown._npc_classes("alkor") == {254})
    check("Cain in every act, Kurast Docks (245) and Lut Gholein (244) too",
          {244, 245} <= MemTown._npc_classes("cain"))
    from bot.fsm import BotEngine
    check("scripted: no longer just 'talk to Cain'",
          "golden_bird" in Q.SCRIPTS
          and "golden_bird" in BotEngine.QUESTS_POSSIBLE)


def test_kill_stages_clear_their_level():
    s = stage_for("golden_bird", QuestFacts(76))
    check("the figurine stage clears Spider Forest", s.clear)
    s = stage_for("blackened_temple", QuestFacts(83))
    check("the council stage clears Travincal", s.clear)
    s = stage_for("anya", QuestFacts(114))
    check("an object stage does not", not s.clear)
    from bot.quest_runner import QuestRunner
    r = QuestRunner.__new__(QuestRunner)
    nav = NS(area=lambda: 76, target_area=76, needs_waypoint=lambda: False,
             objective_kind="quest", objective_quest="golden_bird",
             objective_clear=True)
    r.mem_nav = nav
    check("figurine stage in Spider Forest: fights (no skipping)",
          r._skip_clearing_here(76) is False)
    nav.objective_clear = False
    check("an object stage there: skips fights not in its way",
          r._skip_clearing_here(76) is True)
    nav.objective_clear, nav.area = True, (lambda: 75)
    check("on the way (another level): still skips",
          r._skip_clearing_here(75) is True)


def test_a_quest_set_aside_comes_back_by_itself():
    import time as _t
    from bot.fsm import BotEngine
    e = BotEngine.__new__(BotEngine)
    e._snooze("golden_bird", 0.3, "Alkor is still brewing")
    check("set aside: the planner does not get it",
          "golden_bird" in e._snoozed_now())
    _t.sleep(0.35)
    check("then it is back", "golden_bird" not in e._snoozed_now())


# ---- the level graph ---------------------------------------------------------------

def test_act5_object_entrances():
    check("Summit -> Keep 1 is the door object 547",
          N.entrance_object_classes(120, 128) == frozenset({547}))
    check("Keep 2 -> Keep 1 is stairs, not the door",
          N.entrance_object_classes(129, 128) is None)
    check("Throne -> Chamber is Baal's portal 563",
          N.entrance_object_classes(131, 132) == frozenset({563}))
    check("Palace Cellar 3 -> Arcane Sanctuary unchanged (from anywhere)",
          N.entrance_object_classes(54, 74) == frozenset({298}))
    check("the Chamber has no way back to the throne by memory",
          (131, 132) in N.ONE_WAY)


# ---- the FSM's hold stage -----------------------------------------------------------

class World:
    def __init__(self):
        self.area = 131
        self.pos = [0.0, 0.0]
        self.monsters = []        # NS(cls, x, y, dead, stats, id)
        self.objects = []         # NS(cls, id, mode, x, y)
        self.log = []


def engine(w):
    from bot import fsm
    from bot.memory.d2r_objects import WorldObject
    e = fsm.BotEngine.__new__(fsm.BotEngine)

    def units(types_=(), with_stats=True):
        from bot.memory.d2r import UNIT_MONSTER, UNIT_OBJECT
        out = []
        if UNIT_MONSTER in types_:
            out += [m for m in w.monsters]
        if UNIT_OBJECT in types_:
            out += [o for o in w.objects]
        return out

    e.d2r = NS(player=lambda: NS(x=w.pos[0], y=w.pos[1], stats={12: 40}),
               units=units,
               hostiles=lambda max_dist=60.0: [
                   m for m in w.monsters if not m.dead
                   and ((m.x - w.pos[0]) ** 2 + (m.y - w.pos[1]) ** 2) ** .5
                   <= max_dist])

    class Nav:
        _game = 1
        target_area = None

        def area(self):
            return w.area

        def move_toward(self, goal, why=""):
            w.log.append(("move", why))
            w.pos[:] = [goal[0] - 1, goal[1] - 1]
            return NS(moved=True)
        move_far = move_toward

        def preset_goal(self, classes, why=""):
            return None
    e.mem_nav = Nav()

    class Objs:
        QUEST_CLICK_UPS = (22, 55, 95)

        def find(self, classes):
            return [WorldObject(0, o.cls, o.id, o.mode, o.x, o.y)
                    for o in w.objects if o.cls in set(classes)]

        def operate_once(self, o, up, wait=1.2):
            w.log.append(("click", o.cls, up))
            if getattr(w, "altar_calls", False):
                w.monsters += [NS(cls=c, x=5, y=5, dead=False, stats={6: 10},
                                  id=c) for c in (540, 541, 542)]
                w.altar_calls = False
            return False                      # the altar keeps its mode
    e.mem_objects = Objs()
    e.mem_town = NS(_dismiss_blockers=lambda: w.log.append(("dismiss",)))
    e._char_progress = NS(failed={}, key=lambda q: "normal:" + q)
    e._progress_path = os.devnull
    e._char_progress.save = lambda path: None
    e._plan_objective = lambda *a, **k: None
    return e


def test_hold_walks_to_baal_and_waits():
    import time as _t
    w = World()
    w.monsters = [NS(cls=543, x=100, y=100, dead=False, stats={6: 1}, id=1)]
    e = engine(w)
    st = stage_for("baal", QuestFacts(131, loaded={543}))
    p = e.d2r.player()
    check("far from the throne: walks there", e._quest_hold("baal", st, p)
          and w.log[-1][0] == "move")
    p = e.d2r.player()
    t0 = _t.monotonic()
    held = e._quest_hold("baal", st, p)
    check("at the throne, nothing in sight: holds (and waits a moment)",
          held and _t.monotonic() - t0 >= 0.3 and len(w.log) == 1)
    w.monsters.append(NS(cls=571, x=w.pos[0] + 30, y=w.pos[1], dead=False,
                         stats={6: 50}, id=2))
    e._quest_hold("baal", st, e.d2r.player())
    check("a wave monster in sight: goes at it", w.log[-1][0] == "move")


def test_hold_gives_up_after_its_time():
    w = World()
    w.monsters = [NS(cls=543, x=1, y=1, dead=False, stats={6: 1}, id=1)]
    e = engine(w)
    st = stage_for("baal", QuestFacts(131, loaded={543}))
    e._quest_hold("baal", st, e.d2r.player())
    key = (1, "baal", "waves")
    e._hold_since[key] -= st.hold_sec + 1
    check("past hold_sec: stops holding", not e._quest_hold(
        "baal", st, e.d2r.player()))
    check("and counts a failure", e._char_progress.failed.get(
        "normal:baal") == 1)
    check("and stays off for this game", not e._quest_hold(
        "baal", st, e.d2r.player()))


def test_a_seal_boss_never_seen_lets_the_seals_go_on():
    w = World()
    w.area = 108
    w.objects = [NS(cls=396, id=5, mode=2, x=1, y=1)]
    e = engine(w)
    e._qworld = {"game": 1, "opened": {395, 396}, "dead": set()}
    st = stage_for("diablo", QuestFacts(108, opened={395, 396}))
    e._quest_hold("diablo", st, e.d2r.player())
    e._hold_since[(1, "diablo", "vizier")] -= st.hold_sec + 1
    e._quest_hold("diablo", st, e.d2r.player())
    nxt = stage_for("diablo", QuestFacts(108, opened={395, 396},
                                         dead=e._qworld["dead"]))
    check("the Vizier counted gone: De Seis's seal next",
          nxt.objects == (394,), nxt.name)


def test_altar_click_closes_the_text_and_sees_the_ancients():
    w = World()
    w.area = 120
    w.objects = [NS(cls=546, id=3, mode=0, x=0, y=0)]
    w.altar_calls = True
    e = engine(w)
    e.CALL_WAIT = 0.5
    e._close_quest_text = lambda: w.log.append(("dismiss",))
    e._qworld = {"game": 1, "opened": set(), "dead": set()}
    st = stage_for("ancients", QuestFacts(120))
    from bot.memory.d2r_objects import WorldObject
    o = WorldObject(0, 546, 3, 0, 0, 0)
    e._quest_call("ancients", st, o, (1, {}, {}))
    check("clicked once, the text box closed",
          ("click", 546, 22) in w.log and ("dismiss",) in w.log)
    check("Ancients alive: the altar counts as used",
          546 in e._qworld["opened"])
    check("only one click was needed", sum(1 for x in w.log
                                           if x[0] == "click") == 1)


def test_quest_world_keeps_what_unloaded():
    w = World()
    w.area = 108
    w.objects = [NS(cls=395, id=1, mode=2, x=0, y=0)]
    w.monsters = [NS(cls=306, x=0, y=0, dead=True, stats={6: 0}, id=4)]
    e = engine(w)
    opened, dead, alive, loaded = e._quest_world(108)
    check("an opened seal and a dead Vizier are seen",
          395 in opened and 306 in dead and 395 in loaded)
    w.objects, w.monsters = [], []
    e._qworld["cache"] = None
    opened, dead, alive, loaded = e._quest_world(108)
    check("walked away (unloaded): still remembered this game",
          395 in opened and 306 in dead and not loaded)
    e.mem_nav._game = 2
    opened, dead, _a, _l = e._quest_world(108)
    check("a new game forgets them", not opened and not dead)


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
    print("\nALL PASS" if not FAILS else f"\n{len(FAILS)} FAILED: {FAILS}")
    sys.exit(1 if FAILS else 0)
