"""Phase 4: the Horadric Cube (bot/cube_recipes.py, bot/memory/d2r_cube.py)
and the quest stages built on it (bot/quests.py).

The cube is used through the stash: on the Gems / Materials / Runes tabs a
3x4 cube section with a Transmute button shows while the cube is in the
bag (user's screenshots, 2026-11-23). A fake game below plays that out
with real OwnedItem records: what is clicked where, what is on the cursor,
what the cube holds.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bot.cube_recipes import CubeSettings, plan                      # noqa
from bot.memory import d2r_cube as C                                 # noqa
from bot.memory.d2r_items import (MODE_CURSOR, MODE_EQUIP,           # noqa
                                  MODE_STORED, OwnedItem, code_to_cls)
from bot.memory.d2r_town import STASH_GRID, STASH_TABS, grid_point   # noqa
from bot.quests import (QuestFacts, blackened_temple_stage,          # noqa
                        horadric_staff_stage, khalims_will_stage)

RECIPES = {frozenset(["msf", "vip"]): "hst",
           frozenset(["qey", "qbr", "qhr", "qf1"]): "qf2"}


def owned(code, iid, page=0, x=0, y=0, mode=MODE_STORED, body=0):
    return OwnedItem(addr=0, cls=code_to_cls(code), id=iid, mode=mode,
                     quality=2, flags=0x10, body=body, page=page, x=x, y=y)


class Report:
    def __init__(self):
        self.oks, self.fails = [], []

    def ok(self, what):
        self.oks.append(what)

    def fail(self, what):
        self.fails.append(what)


class Inv:
    def __init__(self, items):
        self.items = items

    def in_slot(self, slot):
        return next((i for i in self.items if i.slot == slot), None)


class Input:
    def __init__(self, game):
        self.game = game

    def click(self, x, y, button="left"):
        self.game.click((x, y), button)


class FakeGame:
    """MemTown stand-in with a game behind it."""
    k = 1.0

    def __init__(self, items, stash_shows_cube=True, transmute_works=True):
        self.items = items
        self.input = Input(self)
        self.stash = False
        self.inv_open = False
        self.tab = "personal"
        self.clicks = []
        self.stash_shows_cube = stash_shows_cube
        self.transmute_works = transmute_works
        self.cube_mod = None
        self.next_id = 900

    # ---- MemTown surface --------------------------------------------
    def inv(self):
        return Inv([i for i in self.items if i.mode != MODE_CURSOR])

    def _item(self, iid):
        return next((i for i in self.inv().items if i.id == iid), None)

    def cursor_item(self):
        return next((i for i in self.items if i.mode == MODE_CURSOR), None)

    def _held(self, expected=None):
        return self.cursor_item()

    def panels(self):
        return {"known": True, "source": "memory", "inv": self.inv_open,
                "left": self.stash, "stash": self.stash, "esc_menu": False}

    def open_inventory(self):
        self.inv_open = True
        return True

    def open_stash(self):
        self.stash = self.inv_open = True
        return True

    def close_panels(self):
        self.stash = self.inv_open = False

    def wait_until(self, pred, timeout=2.0, step=0.05):
        return bool(pred())

    def sleep(self, s):
        pass

    def _save_shot(self, name):
        pass

    def log(self, event, **kw):
        pass

    def _bag_point(self, it):
        return (2000 + it.id, 1)

    def _mod_click(self, mod, pt, button="left"):
        self.click(pt, button, mod)

    def _place_back(self, it):
        it.mode, it.page = MODE_STORED, 0

    def _clear_cursor(self, expected=None):
        c = self.cursor_item()
        if c is not None:
            self._place_back(c)
        return True

    # ---- the game -----------------------------------------------------
    def cube_item(self):
        return next((i for i in self.items if i.info.code == "box"), None)

    def in_cube(self):
        return [i for i in self.items if i.page == 3
                and i.mode == MODE_STORED]

    @staticmethod
    def cells(i):
        w, h = i.size
        return {(i.x + dx, i.y + dy) for dx in range(w) for dy in range(h)}

    def free_cube_cell(self, held=None):
        used = set().union(*[self.cells(i) for i in self.in_cube()])
        w, h = held.size if held is not None else (1, 1)
        return next(((x, y) for y in range(4 - h + 1)
                     for x in range(3 - w + 1)
                     if not any((x + dx, y + dy) in used
                                for dx in range(w) for dy in range(h))),
                    None)

    def cube_cell_at(self, pt):
        x0, y0, cw, ch = C.DEFAULT_GRID
        cx, cy = int((pt[0] - x0) // cw), int((pt[1] - y0) // ch)
        if 0 <= cx < 3 and 0 <= cy < 4:
            return cx, cy
        return None

    def click(self, pt, button="left", mod=None):
        self.clicks.append((pt, button, mod))
        held = self.cursor_item()
        tab = next((n for n, p in STASH_TABS.items() if p == pt), None)
        if tab and self.stash:
            self.tab = tab
            return
        if pt == C.DEFAULT_TRANSMUTE:
            self._transmute()
            return
        if pt[0] >= 2000:                                  # a bag item
            it = next(i for i in self.items if i.id == pt[0] - 2000)
            if held is None and it.location == "bag":
                if mod == "ctrl" and self.stash:           # bag -> stash
                    if self.tab in ("personal", "shared"):
                        it.page, it.x, it.y = 4, 8, 0
                    return
                if mod == "shift":                         # equip
                    old = next((i for i in self.items if i.mode == MODE_EQUIP
                                and i.body == 4), None)
                    if old is not None:
                        old.mode, old.body, old.page = MODE_STORED, 0, 0
                    it.mode, it.body = MODE_EQUIP, 4
                    return
                it.mode = MODE_CURSOR
            elif held is not None and it.info.code == "box":
                cell = self.free_cube_cell(held)
                if cell is not None:
                    held.mode, held.page = MODE_STORED, 3
                    held.x, held.y = cell
            return
        cube_on = self.stash and self.tab in ("gems", "materials", "runes") \
            and self.stash_shows_cube and self.cube_item().location == "bag"
        cell = self.cube_cell_at(pt) if cube_on else None
        if cell is not None:
            here = next((i for i in self.in_cube()
                         if cell in self.cells(i)), None)
            if held is None and here is not None:
                here.mode = MODE_CURSOR
            elif held is not None and here is None:
                held.mode, held.page = MODE_STORED, 3
                held.x, held.y = cell
            return
        if mod == "ctrl" and self.stash and self.tab == "personal":
            st = next((i for i in self.items if i.page == 4 and
                       grid_point(STASH_GRID, i.x, i.y, *i.size) == pt),
                      None)
            if st is not None:
                st.page, st.x, st.y = 0, 6, 2

    def _transmute(self):
        if not (self.stash and self.tab in ("gems", "materials", "runes")):
            return
        if not self.transmute_works:
            return
        inside = self.in_cube()
        codes = sorted(i.info.code for i in inside)
        out = RECIPES.get(frozenset(codes))
        from bot.cube_recipes import NEXT_GEM
        if out is None and len(inside) == 3 and len(set(codes)) == 1:
            out = NEXT_GEM.get(codes[0])
        if out is None:
            return
        for i in inside:
            self.items.remove(i)
        self.next_id += 1
        self.items.append(owned(out, self.next_id, page=3))


def bag(*codes, start=1):
    return [owned(c, start + n, x=n % 8, y=n // 8)
            for n, c in enumerate(codes)]


# ---- recipes ---------------------------------------------------------------

def test_quest_recipes_need_every_part_and_no_finished_item():
    items = bag("box", "msf", "vip")
    assert [r.output for r in plan(items)] == ["hst"]
    assert plan(bag("box", "msf")) == []
    assert plan(bag("box", "msf", "vip", "hst")) == []
    will = bag("box", "qey", "qbr", "qhr", "qf1")
    assert [r.name for r in plan(will)] == ["Khalim's Will"]


def test_three_gems_make_the_next_grade_within_settings():
    items = bag("gcr", "gcr", "gcr", "gcr", "gfb", "gfb")
    r = plan(items)
    assert [x.output for x in r] == ["gfr"] and len(r[0].inputs) == 3
    assert plan(items, CubeSettings(upgrade_gems=False)) == []
    assert plan(items, CubeSettings(gem_keep=2)) == []     # 4 - 2 < 3
    assert plan(bag("gzv", "gzv", "gzv"),
                CubeSettings(gem_top_grade="flawless")) == []
    assert plan(bag("gpv", "gpv", "gpv")) == []            # no grade above


def test_stashed_gems_are_not_planned():
    items = bag("gcr", "gcr") + [owned("gcr", 50, page=4)]
    assert plan(items) == []


def test_runes_only_when_asked_and_only_without_gems():
    items = bag("r01", "r01", "r01", "r09", "r09", "r09", "r10", "r10", "r10")
    assert plan(items) == []                                # off by default
    got = [r.output for r in plan(items, CubeSettings(rune_top=10))]
    assert got == ["r02", "r10"]                            # never r11
    assert [r.output for r in plan(items, CubeSettings(rune_top=5))] \
        == ["r02"]


# ---- the cube at the stash ---------------------------------------------------

def test_horadric_staff_is_made_at_the_stash_and_comes_out():
    g = FakeGame(bag("box", "msf", "vip"))
    cube = C.MemCube(g)
    rep = Report()
    assert C.run_recipes(cube, CubeSettings(), rep) == 1
    hst = [i for i in g.items if i.info.code == "hst"]
    assert hst and hst[0].location == "bag"
    assert g.cursor_item() is None and not g.stash
    assert not any(i.info.code in ("msf", "vip") for i in g.items)
    assert rep.oks and not rep.fails


def test_gems_cascade_chipped_to_normal():
    g = FakeGame(bag("box", *["gcy"] * 9))
    n = C.run_recipes(C.MemCube(g), CubeSettings())
    codes = sorted(i.info.code for i in g.items)
    assert n == 4 and codes == ["box", "gsy"]


def test_a_stashed_cube_is_borrowed_and_put_back():
    # user, 2026-11-23: "The cube can in fact be stashed" -- but its
    # section on the stash tabs only works with it in the bag
    items = bag("msf", "vip", start=2) + [owned("box", 1, page=4, x=8, y=0)]
    g = FakeGame(items)
    cube = C.MemCube(g)
    assert C.run_recipes(cube, CubeSettings()) == 1
    assert any(i.info.code == "hst" for i in g.items)
    assert g.cube_item().location == "page4"         # back in the stash
    assert cube.borrowed_from is None
    assert g.cursor_item() is None and not g.stash


def test_a_cube_kept_in_the_bag_stays_there():
    g = FakeGame(bag("box", "gcr", "gcr", "gcr"))
    assert C.run_recipes(C.MemCube(g), CubeSettings()) == 1
    assert g.cube_item().location == "bag"


def test_a_stashed_cube_goes_back_even_when_the_recipe_fails():
    items = bag("msf", "vip", start=2) + [owned("box", 1, page=4, x=8, y=0)]
    g = FakeGame(items, transmute_works=False)
    assert C.run_recipes(C.MemCube(g), CubeSettings()) == 0
    assert g.cube_item().location == "page4"


def test_something_else_in_the_cube_is_taken_out_first():
    items = bag("box", "msf", "vip") + [owned("rin", 40, page=3, x=0, y=0)]
    g = FakeGame(items)
    assert C.run_recipes(C.MemCube(g), CubeSettings()) == 1
    ring = next(i for i in g.items if i.id == 40)
    assert ring.location == "bag"


def test_transmute_that_does_nothing_fails_safely():
    g = FakeGame(bag("box", "msf", "vip"), transmute_works=False)
    rep = Report()
    assert C.run_recipes(C.MemCube(g), CubeSettings(), rep) == 0
    assert rep.fails and g.cursor_item() is None and not g.stash
    assert not any(i.info.code == "hst" for i in g.items)


def test_without_the_cube_section_nothing_is_lost():
    g = FakeGame(bag("box", "msf", "vip"), stash_shows_cube=False,
                 transmute_works=False)
    C.run_recipes(C.MemCube(g), CubeSettings())
    assert g.cursor_item() is None
    assert {"msf", "vip"} <= {i.info.code for i in g.items}


def test_wield_and_put_the_weapon_back():
    staff = owned("lst", 7, mode=MODE_EQUIP, body=4)
    g = FakeGame(bag("qf2") + [staff])
    ok, old = C.wield(g, "qf2")
    will = next(i for i in g.items if i.info.code == "qf2")
    assert ok and old == 7 and will.mode == MODE_EQUIP
    assert C.rewield(g, old) and staff.mode == MODE_EQUIP
    assert g.cursor_item() is None


# ---- quest stages ------------------------------------------------------------

def F(*codes, steps=()):
    return QuestFacts(75, set(codes), set(steps))


def test_staff_is_cubed_not_talked_for():
    s = horadric_staff_stage(F("box", "msf", "vip"))
    assert s.kind == "cube" and s.recipe == "Horadric Staff" \
        and s.item == "hst"
    assert horadric_staff_stage(F("box", "msf")).name == "amulet"
    # made: next the Orifice (Phase 5), then the quest is over
    assert horadric_staff_stage(F("box", "hst")).name == "orifice"
    assert horadric_staff_stage(F("box", steps=["orifice"])) is None


def test_khalims_will_flail_cube_then_orb_in_hand():
    parts = ("qey", "qbr", "qhr")
    assert khalims_will_stage(F("box", *parts)).name == "flail"
    s = khalims_will_stage(F("box", *parts, "qf1"))
    assert s.kind == "cube" and s.recipe == "Khalim's Will"
    assert khalims_will_stage(F(*parts, "qf1")).name == "cube"   # no cube
    orb = khalims_will_stage(F("box", "qf2"))
    assert orb.name == "orb" and orb.wield == "qf2"
    assert khalims_will_stage(F("box", steps=["orb"])) is None


def test_council_is_done_once_the_flail_is_carried():
    assert blackened_temple_stage(F()).name == "flail"
    assert blackened_temple_stage(F("qf1")) is None
    assert blackened_temple_stage(F("qf2")) is None


def test_recipe_names_match_the_stages():
    names = {r.name for r in plan(bag("box", "msf", "vip", "qey", "qbr",
                                      "qhr", "qf1"))}
    assert horadric_staff_stage(F("box", "msf", "vip")).recipe in names
    assert khalims_will_stage(F("box", "qey", "qbr", "qhr",
                                "qf1")).recipe in names
