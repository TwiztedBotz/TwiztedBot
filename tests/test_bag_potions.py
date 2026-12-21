"""
Potions in the bag (2026-12-19). The user, after the Horadric Staff stuck on
the cursor at 10:33 ET: "it didnt have inventory space, almost the entire
inventory was full of rejuv potions lol so yeah its something that needs
addressed". The town plan at 10:32 ET kept 14 rejuvenation potions, 4
healing and 3 mana in the bag as "supplies" with the belt full.

  - the field picks up rejuvenation only to belt_plan.BAG_CARRY_MAX (it was
    99);
  - town cubes 3 rejuvenation into 1 full rejuvenation (the game's cubemain
    row) and sells what is still past belt_plan.BAG_RESERVE, the best kept;
  - a cube result the bag has no room for stays in the cube (never picked
    up onto the cursor), and a quest item left there comes out next time.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bot.belt_plan import (BAG_CARRY_MAX, BAG_RESERVE, BeltLayout,   # noqa
                           BeltView, pickup_decision, rejuv_cubes)
from bot.cube_recipes import plan as cube_plan                       # noqa
from bot.gear import BuildProfile, plan_gear, potion_surplus         # noqa
from bot.memory import d2r_cube as C                                 # noqa
from bot.memory.d2r_items import (MODE_BELT, MODE_CURSOR, MODE_EQUIP,  # noqa
                                  MODE_STORED, Inventory, OwnedItem,
                                  code_to_cls)


def item(code, iid, mode=MODE_STORED, x=0, y=0, body=0, page=0):
    return OwnedItem(addr=0, cls=code_to_cls(code), id=iid, mode=mode,
                     quality=2, flags=0x10, body=body, page=page, x=x, y=y)


def morning_bag(full_belt=True):
    """The bag of the 10:32 ET town plan (potions, cube, tomes, key, staff
    parts), a 3-row belt worn and full."""
    codes = ["rvs"] * 14 + ["hp5", "hp5", "hp4", "hp4", "mp5", "mp5", "mp4",
                            "box", "ibk", "tbk", "key", "msf", "vip"]
    items = [item(c, 100 + n) for n, c in enumerate(codes)]
    items.append(item("mbl", 50, mode=MODE_EQUIP, body=8))
    if full_belt:
        items += [item("hp5" if s % 4 < 2 else "mp5", 10 + s, mode=MODE_BELT,
                       x=s) for s in range(12)]
    return Inventory(items=items, level=50, gold=200000)


def ids(inv, code):
    return {i.id for i in inv.bag() if i.info.code == code}


def test_the_same_rule_for_town_and_cube():
    assert rejuv_cubes(14, 0) == 4          # 14 -> 2 small + 4 full
    assert rejuv_cubes(6, 0) == 1           # 6 -> 3 small + 1 full = 4
    assert rejuv_cubes(4, 0) == 0           # at the reserve: left alone
    assert rejuv_cubes(3, 2) == 1           # 5 > 4 -> 0 small + 3 full
    assert rejuv_cubes(2, 9) == 0           # no three small to cube
    assert BAG_RESERVE["rv"] == 4 and BAG_CARRY_MAX["rv"] == 6


def test_morning_bag_keeps_four_rejuvenation_and_the_best_two_of_each():
    inv = morning_bag()
    out = potion_surplus(inv)
    sold = {i.info.code: 0 for i in inv.bag()}
    for i in inv.bag():
        if i.id in out:
            sold[i.info.code] += 1
    # 14 rejuvenation: 12 go into the cube (4 full), 2 more are sold
    assert sold["rvs"] == 2
    assert sold["hp4"] == 2 and sold["hp5"] == 0     # the best kept
    assert sold["mp4"] == 1 and sold["mp5"] == 0
    assert all(sold[c] == 0 for c in ("box", "ibk", "tbk", "key", "msf",
                                      "vip"))
    why = out[next(i for i in sorted(ids(inv, "rvs"), reverse=True))]
    assert "after cubing 12 into 4 full" in why and "keeps 4" in why
    # the cube makes 4 full from the 12 the sale leaves
    left = [i for i in inv.items if i.id not in out]
    made = 0
    while True:
        r = [x for x in cube_plan(left) if x.output == "rvl"]
        if not r:
            break
        gone = {i.id for i in r[0].inputs}
        left = [i for i in left if i.id not in gone] + [item("rvl", 900 + made)]
        made += 1
    assert made == 4
    assert sum(1 for i in left if i.info.code in ("rvs", "rvl")
               and i.mode == MODE_STORED) == 4


def test_town_sells_them_but_the_field_keeps_them():
    inv = morning_bag()
    town = plan_gear(inv, BuildProfile(), where="town")
    sold = sorted(d.item.info.code for d in town.sell if d.item.info.potion)
    assert sold == ["hp4", "hp4", "mp4", "rvs", "rvs"]
    assert not any(d.item.info.potion for d in town.drop)
    field = plan_gear(inv, BuildProfile(), where="field")
    assert not any(d.item.info.potion for d in field.sell + field.drop)


def test_empty_belt_slots_are_kept_for():
    inv = morning_bag(full_belt=False)           # 12 empty belt slots
    out = potion_surplus(inv)
    assert not any(i.info.code in ("hp4", "mp4") for i in inv.bag()
                   if i.id in out)


def test_without_a_cube_nothing_is_kept_for_cubing():
    inv = morning_bag()
    inv.items = [i for i in inv.items if i.info.code != "box"]
    out = potion_surplus(inv)
    assert sum(1 for i in inv.bag() if i.id in out
               and i.info.code == "rvs") == 10      # 14 - 4


def test_field_pickup_stops_at_the_carry_cap():
    layout = BeltLayout(("hp", "hp", "mp", "rv"))
    full = BeltView.of(3, "hp hp hp", "hp hp hp", "mp mp mp", "rv rv rv")
    assert pickup_decision(full, layout, "rv", {"rv": 5}, 10).pick
    call = pickup_decision(full, layout, "rv", {"rv": 6}, 10)
    assert not call.pick and "6 rejuvenation" in call.reason
    assert not pickup_decision(full, layout, "hp", {"hp": 2}, 10).pick


# ---- past level 65 no extra potion goes into the bag (user, 2026-12-20) ----

def test_past_65_the_field_leaves_a_beltless_potion_on_the_ground():
    layout = BeltLayout(("hp", "hp", "mp", "rv"))
    full = BeltView.of(3, "hp hp hp", "hp hp hp", "mp mp mp", "rv rv rv")
    call = pickup_decision(full, layout, "hp", {"hp": 0}, 20, level=66)
    assert not call.pick and "belt only" in call.reason
    call = pickup_decision(full, layout, "rv", {"rv": 0}, 20, level=66)
    assert not call.pick
    # before it, and into its own column, the old behaviour stands
    assert pickup_decision(full, layout, "hp", {"hp": 0}, 20, level=64).pick
    open_hp = BeltView.of(3, "hp hp hp", "hp hp", "mp mp mp", "rv rv rv")
    assert pickup_decision(open_hp, layout, "hp", {"hp": 0}, 20,
                           level=66).pick


def test_past_65_town_sells_the_bag_potions_it_keeps_below():
    inv = morning_bag()                       # belt full, level 50
    inv.level = 66
    out = potion_surplus(inv)
    sold = {i.info.code: 0 for i in inv.bag()}
    for i in inv.bag():
        if i.id in out:
            sold[i.info.code] += 1
    assert sold["hp4"] == 2 and sold["hp5"] == 2     # all four, best or not
    assert sold["mp4"] == 1 and sold["mp5"] == 2     # all three
    assert sold["rvs"] >= 2                          # past the cube's take


def test_past_65_town_buys_potions_for_the_belt_only():
    from bot.readiness import plan_supplies

    def inv(level):
        items = [item("mbl", 50, mode=MODE_EQUIP, body=8)]
        items += [item("hp5" if s % 4 < 2 else "mp5", 10 + s,
                       mode=MODE_BELT, x=s) for s in range(12)]
        items += [item(c, 200 + n) for n, c in enumerate(
            ("tbk", "ibk", "box", "key"))]
        return Inventory(items=items, level=level, gold=200000)

    young = plan_supplies(inv(50), None, ("hp", "hp", "mp", "rv"))
    old = plan_supplies(inv(66), None, ("hp", "hp", "mp", "rv"))
    assert young.hp == 2 and young.mp == 2      # the bag reserve, as before
    assert old.hp == 0 and old.mp == 0          # the belt is full: nothing


# ---- the cube result and a full bag ----------------------------------------

class Room:
    """Inventory stand-in whose bag has room or not."""

    def __init__(self, items, room):
        self.items, self.room = items, room

    def find_bag_space(self, w, h):
        return (0, 0) if self.room else None

    def in_slot(self, slot):
        return None


class Town:
    k = 1.0

    def __init__(self, items, room=True, bag_takes=True):
        self.items, self.room, self.bag_takes = items, room, bag_takes
        self.clicks = []
        self.stash = False

    def inv(self):
        return Room([i for i in self.items if i.mode != MODE_CURSOR],
                    self.room)

    def cursor_item(self):
        return next((i for i in self.items if i.mode == MODE_CURSOR), None)

    def _held(self, expected=None):
        return self.cursor_item()

    def wait_until(self, pred, timeout=1.0, step=0.05):
        return bool(pred())

    def _place_back(self, it):
        if self.bag_takes:
            it.mode, it.page = MODE_STORED, 0

    def _clear_cursor(self, expected=None):
        return self.cursor_item() is None

    def panels(self):
        return {"stash": self.stash, "left": self.stash}

    def open_stash(self):
        self.stash = True
        return True

    def close_panels(self):
        self.stash = False

    def _save_shot(self, name):
        pass

    def click(self, pt):
        self.clicks.append(pt)
        held = self.cursor_item()
        x0, y0, cw, ch = C.DEFAULT_GRID
        cx, cy = int((pt[0] - x0) // cw), int((pt[1] - y0) // ch)
        def covers(i):
            w, h = i.size
            return i.x <= cx < i.x + w and i.y <= cy < i.y + h
        here = next((i for i in self.items if i.page == 3
                     and i.mode == MODE_STORED and covers(i)), None)
        if held is None and here is not None:
            here.mode = MODE_CURSOR
        elif held is not None and here is None:
            w, h = held.size              # the click is the item's centre
            held.mode, held.page = MODE_STORED, 3
            held.x, held.y = cx - (w - 1) // 2, cy - h // 2

    @property
    def input(self):
        town = self

        class I:
            def click(self, x, y, button="left"):
                town.click((x, y))
        return I()


def test_no_room_in_the_bag_it_is_not_picked_up():
    staff = item("hst", 7, page=3)
    t = Town([item("box", 1), staff], room=False)
    cube = C.MemCube(t)
    assert cube.take_out(staff) is False
    assert t.clicks == [] and staff.location == "page3"


def test_the_bag_would_not_take_it_back_into_the_cube():
    staff = item("hst", 7, page=3, x=1, y=0)
    t = Town([item("box", 1), staff], room=True, bag_takes=False)
    cube = C.MemCube(t)
    assert cube.take_out(staff) is False
    assert staff.location == "page3" and t.cursor_item() is None
    assert (staff.x, staff.y) == (1, 0)


def test_a_quest_item_left_in_the_cube_comes_out_when_there_is_room():
    staff = item("hst", 7, page=3)
    t = Town([item("box", 1), staff], room=True)
    cube = C.MemCube(t)
    cube.stash_open = lambda: t.stash
    cube._tab = lambda name: None
    assert [i.id for i in cube.quest_items_inside()] == [7]
    assert cube.take_out_quest_items() == 1
    assert staff.location == "bag" and not t.stash


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
