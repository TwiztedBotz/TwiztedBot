"""Phase 5, the end of Act 2: the Horadric Staff into the Orifice in the true
tomb, Duriel's Lair entered through its object, Tyrael and Jerhyn after."""

import os
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bot.fsm import BotEngine                                        # noqa
from bot.memory import d2r_nav as N                                  # noqa
from bot.memory.d2r_cube import SLOT_POINTS, place_in_object         # noqa
from bot.memory.d2r_items import (MODE_CURSOR, MODE_STORED,          # noqa
                                  OwnedItem, code_to_cls)
from bot.memory.d2r_town import NPCS                                 # noqa
from bot.planner import CharProgress, Progression, next_objective    # noqa
from bot.quests import (OBJ_ORIFICE, QuestFacts,                     # noqa
                        horadric_staff_stage, stage_for)

NS = types.SimpleNamespace


def owned(code, iid):
    return OwnedItem(addr=0, cls=code_to_cls(code), id=iid, mode=MODE_STORED,
                     quality=2, flags=0x10, body=0, page=0, x=0, y=0)


# ---- the Orifice stage -------------------------------------------------------

def test_staff_made_goes_to_the_orifice_in_the_true_tomb():
    f = QuestFacts(46, {"box", "hst"}, set(), true_tomb=69)
    s = horadric_staff_stage(f)
    assert s.name == "orifice" and s.area == 69
    assert s.objects == (OBJ_ORIFICE,) and s.insert == "hst"
    # true tomb not known yet: head for the lair, the router searches
    s = horadric_staff_stage(QuestFacts(46, {"box", "hst"}, set()))
    assert s.area == N.DURIELS_LAIR
    assert horadric_staff_stage(QuestFacts(69, {"box"}, {"orifice"})) is None


def test_the_staff_is_not_made_twice_after_it_is_placed():
    # the staff left the bag into the Orifice: no cube stage again
    assert stage_for("horadric_staff",
                     QuestFacts(69, {"box"}, {"orifice"})) is None


# ---- putting the staff in ------------------------------------------------------

class Game:
    """MemTown + MemObjects stand-in: the Orifice panel opens on a click,
    and its slot takes the staff at one of the slot points."""
    k = 1.0

    def __init__(self, slot, ground_at=None, opens=True):
        self.staff = owned("hst", 5)
        self.items = [self.staff]
        self.slot, self.ground_at, self.opens = slot, ground_at, opens
        self.left = self.inv_open = False
        self.ground = []
        self.input = NS(click=self.click)
        self.shots = []

    # town
    def inv(self):
        return NS(items=[i for i in self.items if i.mode != MODE_CURSOR])

    def _item(self, iid):
        return next((i for i in self.inv().items if i.id == iid), None)

    def cursor_item(self):
        return next((i for i in self.items if i.mode == MODE_CURSOR), None)

    def _held(self, expected=None):
        return self.cursor_item()

    def _clear_cursor(self, expected=None):
        c = self.cursor_item()
        if c is not None:
            c.mode = MODE_STORED
        return True

    def panels(self):
        return {"left": self.left, "inv": self.inv_open}

    def open_inventory(self):
        self.inv_open = True
        return True

    def close_panels(self):
        self.left = self.inv_open = False

    def wait_until(self, pred, timeout=2.0, step=0.05):
        return bool(pred())

    def _bag_point(self, it):
        return (1500, 600)

    def _save_shot(self, name):
        self.shots.append(name)

    def log(self, *a, **k):
        pass

    # objects
    def operate_once(self, o, up, wait=1.2):
        if self.opens:
            self.left = True
        return False

    def find(self, classes):
        # the hole into the lair appears once the button is pressed with
        # the staff in the slot
        if 100 in set(classes) and getattr(self, "pressed", False):
            return [NS(cls=100, id=7, mode=0, x=5, y=5)]
        return []

    def click(self, x, y, button="left"):
        from bot.memory.d2r_cube import SLOT_BUTTON
        held = self.cursor_item()
        if (x, y) == SLOT_BUTTON:
            self.pressed = self.staff not in self.items
            return
        if (x, y) == (1500, 600) and held is None:
            self.staff.mode = MODE_CURSOR
        elif held is not None and (x, y) == self.slot:
            self.items.remove(held)
        elif held is not None and (x, y) == self.ground_at:
            self.items.remove(held)
            self.ground.append(held.id)


ORIFICE = NS(cls=OBJ_ORIFICE, x=0, y=0)


def test_staff_goes_into_the_slot_found_among_the_points():
    g = Game(slot=SLOT_POINTS[2])
    assert place_in_object(g, g, ORIFICE, "hst")
    assert g.staff not in g.items and g.cursor_item() is None
    assert not g.left and "object_slot_panel" in g.shots


def test_the_button_is_pressed_and_the_lair_must_open():
    """2026-11-24 18:16: the staff sat in the slot, the panel's button was
    never pressed and the quest was counted done."""
    g = Game(slot=SLOT_POINTS[0])
    assert place_in_object(g, g, ORIFICE, "hst") and g.pressed
    # already in the slot from an earlier try: open the panel, press it
    g2 = Game(slot=SLOT_POINTS[0])
    g2.items.remove(g2.staff)
    assert place_in_object(g2, g2, ORIFICE, "hst") and g2.pressed


def test_no_panel_no_clicks_with_the_staff():
    g = Game(slot=SLOT_POINTS[0], opens=False)
    assert not place_in_object(g, g, ORIFICE, "hst")
    assert g.staff in g.items and g.staff.mode == MODE_STORED


def test_staff_that_fell_to_the_ground_is_not_counted():
    g = Game(slot=None, ground_at=SLOT_POINTS[0])
    picked = []

    def on_ground(iid):
        if iid in g.ground:
            picked.append(iid)
            return True
        return False
    assert not place_in_object(g, g, ORIFICE, "hst", on_ground=on_ground)
    assert picked == [5]


def test_a_slot_that_never_takes_it_leaves_the_staff_in_the_bag():
    g = Game(slot=(9999, 9999))
    assert not place_in_object(g, g, ORIFICE, "hst")
    assert g.staff in g.items and g.cursor_item() is None
    assert "object_slot_failed" in g.shots


# ---- into Duriel's Lair --------------------------------------------------------

class Objs:
    def __init__(self, at, nav):
        self.at, self.nav, self.entered = at, nav, False

    def find(self, classes):
        if self.at is None or 100 not in set(classes):
            return []
        return [NS(cls=100, x=self.at[0], y=self.at[1])]

    def enter(self, o, arrived, wait=6.0):
        self.entered = True
        self.nav.here = N.DURIELS_LAIR
        return arrived()


def nav_at(here, portal):
    nav = NS(here=here, moves=[])
    nav.area = lambda: nav.here
    nav.move_toward = lambda goal, why="": (nav.moves.append(goal) or
                                            N.NavResult("moved", True))
    nav.objects = Objs(portal, nav)
    nav._objects_leading_to = lambda target: []
    nav.OBJECT_ENTRANCE_REACH = N.MemNavigator.OBJECT_ENTRANCE_REACH
    return nav


def test_lair_entrance_is_an_object_walked_to_then_clicked():
    p = NS(x=0.0, y=0.0)
    nav = nav_at(69, (40.0, 0.0))
    res = N.MemNavigator._object_entrance(nav, N.DURIELS_LAIR, p)
    assert res.moved and nav.moves == [(40.0, 0.0)] and not nav.objects.entered
    nav = nav_at(69, (5.0, 0.0))
    res = N.MemNavigator._object_entrance(nav, N.DURIELS_LAIR, p)
    assert res.status == "arrived" and nav.here == N.DURIELS_LAIR
    # not loaded yet / other targets: the tile search carries on
    assert N.MemNavigator._object_entrance(nav_at(69, None),
                                           N.DURIELS_LAIR, p) is None
    assert N.MemNavigator._object_entrance(nav_at(46, (5.0, 0.0)), 66,
                                           p) is None


# ---- after Duriel ----------------------------------------------------------------

def test_jerhyn_collects_duriel_so_meshif_sails():
    assert BotEngine.QUEST_CLAIMS["duriel"] == ("jerhyn", "talk")
    assert "claim:duriel" in BotEngine.QUESTS_POSSIBLE
    prog = Progression()
    cp = CharProgress()
    for q in prog.quests:
        if q.key == "duriel":
            break
        cp.mark_claimed(q.key)
    cp.mark_done("duriel")
    o = next_objective(24, prog, cp, can_do=set(BotEngine.QUESTS_POSSIBLE))
    assert o.kind == "claim" and o.quest == "duriel", o.describe()


def test_tyrael_in_the_lair_is_his_own_npc():
    assert NPCS["tyrael_lair"]["cls"] == 251
    assert NPCS["tyrael"]["cls"] == 367          # Act 4 town Tyrael
    assert BotEngine.AFTER_BOSS_TALK["duriel"] == "tyrael_lair"


# ---- the palace: Drognan, then Jerhyn ---------------------------------------------

def test_palace_needs_drognan_then_jerhyn_then_the_journal():
    s = stage_for("arcane_sanctuary", QuestFacts(40, set(), set()))
    assert s.kind == "talk" and s.npc == "drognan"
    s = stage_for("arcane_sanctuary", QuestFacts(40, set(), {"drognan"}))
    assert s.kind == "talk" and s.npc == "jerhyn"
    s = stage_for("arcane_sanctuary",
                  QuestFacts(40, set(), {"drognan", "jerhyn"}))
    assert s.name == "journal" and s.area == 74
    # already inside the palace (an earlier session): no talks
    s = stage_for("arcane_sanctuary", QuestFacts(52, set(), set()))
    assert s.name == "journal"



# ---- Tyrael after Duriel: walked to, then talked to (2026-12-19 14:01 ET) --
# He stood 80 away in his chamber, not loaded; the talk found no one and the
# step was marked done for the game. The Seven Tombs stayed open in the
# game's quest log (0x0024).

def _engine_at_lair(units_after_walk, talk_ok=True):
    import types
    from bot.fsm import BotEngine
    e = BotEngine.__new__(BotEngine)
    e.AFTER_BOSS_WALK_SEC = 2.0
    pos = {"x": 100.0, "y": 100.0}
    walks = []
    loaded = {"on": False}

    def units(types_, with_stats=False):
        if not loaded["on"]:
            return []
        return [types.SimpleNamespace(cls=251, x=40.0, y=60.0)]

    def move_far(goal, why=""):
        walks.append(goal)
        pos["x"], pos["y"] = (pos["x"] + goal[0]) / 2, (pos["y"] + goal[1]) / 2
        if len(walks) >= units_after_walk:
            loaded["on"] = True
            pos["x"], pos["y"] = 42.0, 61.0
        return types.SimpleNamespace(moved=True)
    e.d2r = types.SimpleNamespace(
        player=lambda: types.SimpleNamespace(x=pos["x"], y=pos["y"]),
        units=units)
    talked = []
    e.mem_town = types.SimpleNamespace(
        _npc_classes=lambda npc: {251}, interrupted=lambda: False,
        talk=lambda npc: talked.append(npc) or talk_ok)
    nav = types.SimpleNamespace(
        _game=7, move_far=move_far, move_toward=move_far,
        preset_goal=lambda classes, ptype=1, why="":
            types.SimpleNamespace(x=40.0, y=60.0))
    return e, nav, walks, talked


def test_tyrael_is_walked_to_from_his_placement_then_talked_to():
    e, nav, walks, talked = _engine_at_lair(units_after_walk=3)
    e._after_boss_talk("duriel", nav)
    assert walks and walks[0] == (40.0, 60.0)
    assert talked == ["tyrael_lair"]
    assert (7, "duriel") in e._after_boss_talked


def test_a_talk_that_did_not_happen_is_tried_again():
    e, nav, walks, talked = _engine_at_lair(units_after_walk=1,
                                            talk_ok=False)
    e._after_boss_talk("duriel", nav)
    assert (7, "duriel") not in e._after_boss_talked
    e._after_boss_talk("duriel", nav)
    assert talked == ["tyrael_lair", "tyrael_lair"]
