"""
The memory town trip: screen checks on the user's real captures, and the
whole sell / buy / identify / equip / repair / stash flow against a
simulated game that reacts to clicks the way D2R did on 2026-11-15.
"""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))

import cv2                                                         # noqa: E402

from bot.memory import d2r_town                                    # noqa: E402
from bot.memory.d2r_items import (BAG_W, Inventory, OwnedItem,     # noqa: E402
                                  code_to_cls)
from bot.memory.d2r_town import (BAG_GRID, REPAIR_ALL, VENDOR_GRID,  # noqa: E402
                                 VENDOR_TABS, MemTown, TownReport,
                                 find_menu, grid_point)
from bot.gear import Decision                                      # noqa: E402
from bot.vision import TemplateStore                               # noqa: E402

FAILS = []


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if detail else ""))
    if not cond:
        FAILS.append(name)


def frame(name):
    img = cv2.imread(os.path.join(HERE, "data", name))
    return cv2.resize(img, (1920, 1080), interpolation=cv2.INTER_CUBIC)


# ------------------------------------------------------------ screen checks
def test_screen():
    m = find_menu(frame("menu_akara.jpg"))
    check("Akara's menu found with 4 lines", m is not None and len(m[1]) == 4,
          m)
    check("no menu on a plain frame", find_menu(frame("no_panel.jpg")) is None)
    # the user's own 1920x1080 screenshots, 12:49 (night, dark ground)
    m = find_menu(frame("menu_charsi_night.jpg"))
    check("Charsi's menu at night: 4 lines, Trade/Repair is the 3rd",
          m is not None and len(m[1]) == 4 and abs(m[1][2] - 235) < 6, m)
    m = find_menu(frame("menu_akara_night.jpg"), near=(1040, 540))
    check("Akara's menu at night, near her: Trade at y~324",
          m is not None and abs(m[1][2] - 324) < 6
          and m[0][0] < 1124 < m[0][0] + m[0][2], m)
    check("no menu with the trade window open",
          find_menu(frame("trade_akara.jpg")) is None)

    class Cap:
        img = None

        def grab(self, roi):
            return self.img

    class Cfg:
        screen_width, screen_height = 1920, 1080

    cap = Cap()
    t = MemTown(Cfg(), reader=None, input_ctl=None, capture=cap,
                templates=TemplateStore(os.path.join(os.path.dirname(HERE),
                                                     "templates")))
    cap.img = frame("trade_akara.jpg")
    p = t.panels()
    check("trade window: both panels seen", p["left"] and p["inv"], p)
    cap.img = frame("no_panel.jpg")
    p = t.panels()
    check("plain game: no panels", not p["left"] and not p["inv"], p)


def test_geometry():
    # cell centres measured on the user's 1920x1080 screen
    def near(a, b):
        return all(abs(p - q) <= 2 for p, q in zip(a, b))
    check("bag cell (0,0)", near(grid_point(BAG_GRID, 0, 0), (1328, 550)),
          grid_point(BAG_GRID, 0, 0))
    check("bag cell (9,3)", near(grid_point(BAG_GRID, 9, 3), (1838, 719)),
          grid_point(BAG_GRID, 9, 3))
    check("vendor 1x3 item at column 9",
          near(grid_point(VENDOR_GRID, 9, 0, 1, 3), (590, 221)),
          grid_point(VENDOR_GRID, 9, 0, 1, 3))


# ------------------------------------------------------------ simulation
class SimGame:
    """A tiny D2R: bag, belt, body, gold, a vendor and the stash. Clicks are
    interpreted with the measured grid geometry."""

    def __init__(self):
        self.items = []
        self.gold = 206
        self.level = 5
        self.next_id = 500
        self.trade = None          # npc name while trading
        self.stash_open = False
        self.cursor_id = False     # identify cursor
        self.clicks = []
        self.vendor = {"akara": [], "charsi": []}
        self.drunk = []
        self.shift_fills = 0
        self.held = None           # item on the mouse cursor
        self.tome_ignores = 0      # right-clicks on the tome to ignore
        self.dropped = []          # items dropped on the ground

    def add(self, code, mode=0, x=0, y=0, body=0, quality=2, ident=True,
            stats=None, layered=None, page=0):
        self.next_id += 1
        it = OwnedItem(addr=0, cls=code_to_cls(code), id=self.next_id,
                       mode=mode, quality=quality,
                       flags=0x10 if ident else 0, body=body,
                       page=0xFF if mode in (1, 2) else page, x=x, y=y,
                       stats=dict(stats or {}), layered=dict(layered or {}))
        self.items.append(it)
        return it

    def inventory(self):
        return Inventory(items=[i for i in self.items], level=self.level,
                         strength=21, dexterity=25, gold=self.gold)

    def bag_item_at(self, px, py):
        x0, y0, cw, ch = BAG_GRID
        cx, cy = int((px - x0) // cw), int((py - y0) // ch)
        for it in self.items:
            if it.location != "bag":
                continue
            w, h = it.size
            if it.x <= cx < it.x + w and it.y <= cy < it.y + h:
                return it
        return None

    def free_spot(self, w, h):
        return self.inventory().find_bag_space(w, h)

    def column(self, c):
        return sorted((i for i in self.items if i.mode == 2 and i.x % 4 == c),
                      key=lambda i: i.x)

    def column_len(self, c):
        return len(self.column(c))

    def landing(self, kind):
        rows = self.inventory().belt_rows
        for c in range(4):
            col = self.column(c)
            if col and col[-1].info.potion == kind and len(col) < rows:
                return c
        for c in range(4):
            if not self.column(c):
                return c
        return None

    def drink(self, c):
        col = self.column(c)
        if not col:
            return
        self.items.remove(col[0])
        self.drunk.append(col[0].info.potion)
        for i in col[1:]:
            i.x -= 4

    # what the game does with a click
    def click(self, x, y, button, mods):
        self.clicks.append((x, y, button, tuple(sorted(mods))))
        if self.held is not None and button == "left":
            x0, y0, cw, ch = BAG_GRID
            cx, cy = int((x - x0) // cw), int((y - y0) // ch)
            w, h = self.held.size
            if 0 <= cx <= 10 - w and 0 <= cy <= 4 - h \
                    and self.bag_item_at(x, y) is None:
                self.held.mode, self.held.x, self.held.y = 0, cx, cy
                self.items.append(self.held)
            else:                       # outside the bag: on the ground
                self.dropped.append(self.held)
            self.held = None
            return
        it = self.bag_item_at(x, y)
        if self.cursor_id and button == "left" and it is not None:
            it.flags |= 0x10
            self.cursor_id = False
            return
        if it is not None and button == "right" and it.info.code in ("isc",
                                                                      "ibk"):
            if self.tome_ignores > 0:  # clicked too soon: the game ignores it
                self.tome_ignores -= 1
                return
            self.cursor_id = True
            if it.info.code == "isc":
                self.items.remove(it)
            return
        if it is not None and "ctrl" in mods and self.trade:
            self.items.remove(it)
            self.gold += 10
            return
        if it is not None and "ctrl" in mods and self.stash_open:
            it.page = 4
            return
        if it is not None and "shift" in mods:
            if it.info.potion:
                # the game's rule: a column of the same kind with room,
                # else the first EMPTY column, else it stays in the bag
                c = self.landing(it.info.potion)
                if c is not None:
                    it.mode, it.x, it.page = 2, self.column_len(c) * 4 + c, 0xFF
                return
            slots = it.info.slots
            eq = self.inventory().equipped()
            slot = next((s for s in slots if s not in eq), slots[0])
            old = eq.get(slot)
            if old is not None:
                old.mode, old.page, old.x, old.y, old.body = 0, 0, it.x, it.y, 0
            body = {"head": 1, "neck": 2, "torso": 3, "right_hand": 4,
                    "left_hand": 5, "right_ring": 6, "left_ring": 7,
                    "belt": 8, "feet": 9, "gloves": 10}[slot]
            it.mode, it.page, it.body, it.x = 1, 0xFF, body, body
            return
        if self.trade and button == "right" and x < 700:
            x0, y0, cw, ch = VENDOR_GRID
            cx, cy = int((x - x0) // cw), int((y - y0) // ch)
            for v in self.vendor[self.trade]:
                w, h = v.size
                if v.x <= cx < v.x + w and v.y <= cy < v.y + h:
                    tome = {"tsc": "tbk", "isc": "ibk"}.get(v.info.code)
                    if "shift" in mods and tome:
                        # the game: buy enough to fill the first tome
                        for t in self.items:
                            if t.info.code == tome and t.location == "bag":
                                missing = 20 - t.stats.get(70, 0)
                                self.gold -= 100 * missing
                                t.stats[70] = 20
                                self.shift_fills += 1
                                return
                        return
                    if tome:
                        for t in self.items:
                            if t.info.code == tome and t.location == "bag" \
                                    and t.stats.get(70, 0) < 20:
                                t.stats[70] = t.stats.get(70, 0) + 1
                                self.gold -= 100
                                return
                    spot = self.free_spot(w, h)
                    if spot is None or self.gold < 25:
                        return
                    self.gold -= 25
                    self.add(v.info.code, x=spot[0], y=spot[1],
                             stats=dict(v.stats))
                    return
        if it is not None and button == "left" and not mods \
                and not self.cursor_id:
            # a plain left-click picks the item up; while it is held it is
            # NOT in the inventory list (16:39 live)
            self.items.remove(it)
            it.mode = 4
            self.held = it
            return
        if self.trade == "charsi" and button == "left" and \
                abs(x - REPAIR_ALL[0]) < 20 and abs(y - REPAIR_ALL[1]) < 20:
            for i in self.items:
                if i.mode == 1 and 73 in i.stats:
                    i.stats[72] = i.stats[73]
            self.gold -= 12


class SimInput:
    def __init__(self, game):
        self.g = game
        self.mods = set()

    def click(self, x, y, button="left"):
        self.g.click(x, y, button, self.mods)

    def move_to(self, x, y):
        pass

    def hold_key(self, k):
        self.mods.add(k)

    def release_key(self, k):
        self.mods.discard(k)

    def press_key(self, k, with_shift=False):
        if k == "space":
            self.g.trade = None
            self.g.stash_open = False
        elif k in ("1", "2", "3", "4"):
            self.g.drink(int(k) - 1)


def make_town(game):
    class Cfg:
        screen_width, screen_height = 1920, 1080

        class keys:
            inventory = "i"

        class belt:
            column_types = ["healing", "healing", "mana", "rejuv"]

    t = MemTown(Cfg(), reader=None, input_ctl=SimInput(game), capture=None,
                sleep=lambda s: None, log_path="/tmp/town_test.jsonl")
    t.inv = game.inventory
    t.cursor_item = lambda: game.held
    t.open_inventory = lambda: True
    t.panels = lambda: {"left": game.trade is not None or game.stash_open,
                        "inv": True}

    def open_trade(npc, tries=3, once_per_game=False):
        game.trade = npc
        return npc
    t.open_trade = open_trade
    t.vendor_stock = lambda npc: game.vendor[npc]

    def open_stash(tries=3):
        game.stash_open = True
        return True
    t.open_stash = open_stash
    return t


def test_blood_raven_trip():
    g = SimGame()
    # what the character carried into Blood Raven
    g.add("cap", mode=1, body=1, x=1, stats={31: 3, 72: 0, 73: 3})
    g.add("qui", mode=1, body=3, x=3, stats={31: 9, 72: 15, 73: 20})
    g.add("sst", mode=1, body=4, x=4, quality=4,
          stats={23: 1, 24: 5, 72: 18, 73: 20}, layered={(107, 36): 1})
    ring = g.add("rin", x=5, y=3, quality=4, ident=False,
                 stats={19: 10, 89: 1})
    g.add("hax", x=0, y=0, quality=3, stats={21: 3, 22: 6, 72: 31, 73: 31})
    g.add("buc", x=1, y=0, stats={31: 5, 72: 12, 73: 12})
    g.add("sbw", x=3, y=0, stats={23: 1, 24: 4})
    g.add("r01", x=7, y=0)
    tome = g.add("tbk", x=9, y=0, stats={70: 4})
    # Akara's stock (Misc tab = page 3 assumed), Charsi has a sash
    for code, x, y in (("hp1", 9, 5), ("mp1", 9, 6), ("isc", 9, 2),
                       ("tsc", 9, 3)):
        it = OwnedItem(addr=0, cls=code_to_cls(code), id=900 + x * 10 + y,
                       mode=0, quality=2, flags=0x10, body=0, page=3,
                       x=x, y=y)
        g.vendor["akara"].append(it)
    g.vendor["charsi"].append(OwnedItem(addr=0, cls=code_to_cls("lbl"),
                                        id=990, mode=0, quality=2,
                                        flags=0x10, body=0, page=0, x=0,
                                        y=8, stats={31: 2}))
    # Akara (scrolls, potions) comes before Charsi since the town order
    # change: with 206 gold the potions leave 24, short of the sash. Survival
    # first is intended, so give the trip enough for both.
    g.gold = 300
    t = make_town(g)
    rep = t.run()
    print("done:", rep.done)
    print("failed:", rep.failed)
    inv = g.inventory()
    print(inv.summary())
    check("junk sold (hand axe, buckler, short bow)",
          not any(i.info.code in ("hax", "buc", "sbw") for i in g.items))
    check("ring identified and worn", ring.identified and ring.mode == 1,
          ring.describe())
    check("cap repaired (still worn)",
          inv.in_slot("head") is not None
          and inv.in_slot("head").durability == (3, 3))
    check("belt bought and worn", inv.in_slot("belt") is not None)
    check("potions in the belt", inv.potions("belt")["hp"] >= 2
          and inv.potions("belt")["mp"] >= 1, inv.potions("belt"))
    check("El rune stashed", any(i.info.code == "r01" and
                                 i.location.startswith("page")
                                 for i in g.items))
    check("tome kept", tome in g.items)
    check("no failures", not rep.failed, rep.failed)
    mods_used = {c[3] for c in g.clicks}
    check("used ctrl (sell/stash) and shift (equip/belt) clicks",
          ("ctrl",) in mods_used and ("shift",) in mods_used, mods_used)


def test_refused_equip_is_remembered():
    g = SimGame()
    g.add("sst", mode=1, body=4, x=4, stats={23: 1, 24: 5})
    big = g.add("cap", x=0, y=0, quality=4, stats={31: 5, 105: 10})
    t = make_town(g)
    orig = g.click

    def refuse(x, y, button, mods):       # the game will not let us wear it
        if "shift" in mods:
            g.clicks.append((x, y, button, tuple(mods)))
            return
        orig(x, y, button, mods)
    g.click = refuse
    rep = t.run()
    check("refused equip is reported, not claimed",
          any("refused" in f for f in rep.failed), rep.failed)
    check("and not retried forever", big.id in t.failed_equips)
    check("refused upgrade is stashed for later, not sold",
          big in g.items and big.location.startswith("page"),
          big.describe())


def test_identify_before_selling():
    """12:57: an unidentified rare scimitar was sold for 137 gold."""
    g = SimGame()
    g.add("sst", mode=1, body=4, x=4, stats={23: 1, 24: 5},
          layered={(107, 36): 1})
    scm = g.add("scm", x=0, y=0, quality=6, ident=False,
                stats={21: 2, 22: 6, 19: 20})
    g.add("ibk", x=9, y=0, stats={70: 3})
    sold_unid = []
    orig = g.click

    def watch(x, y, button, mods):
        it = g.bag_item_at(x, y)
        if it is scm and "ctrl" in mods and g.trade:
            sold_unid.append(not scm.identified)
        orig(x, y, button, mods)
    g.click = watch
    t = make_town(g)
    t.run()
    check("the rare was identified before it was sold",
          sold_unid == [False], sold_unid)
    check("and it was sold", scm not in g.items)




def test_stray_potions_drunk_and_mana_bought():
    """13:53 live: a sash (2 rows) with 7 healing potions -- both healing
    columns full, 2 more in the mana column, 1 in the rejuv column -- and a
    rejuvenation potion in the bag. The trip bought no mana."""
    g = SimGame()
    g.gold = 1789
    g.add("lbl", mode=1, body=8, x=8)
    g.add("sst", mode=1, body=4, x=4, stats={23: 1, 24: 5})
    g.add("tbk", x=9, y=0, stats={70: 10})
    g.add("ibk", x=8, y=0, stats={70: 10})   # (tomes are tested below)
    for slot in (0, 4, 1, 5, 2, 6, 3):
        g.add("hp1", mode=2, x=slot)
    g.add("rvs", x=0, y=0)
    for code, x, y in (("hp1", 9, 5), ("mp1", 9, 6), ("tsc", 9, 3)):
        g.vendor["akara"].append(OwnedItem(
            addr=0, cls=code_to_cls(code), id=900 + x * 10 + y, mode=0,
            quality=2, flags=0x10, body=0, page=3, x=x, y=y))
    t = make_town(g)
    rep = t.run()
    print("done:", rep.done, "failed:", rep.failed)
    cols = [[i.info.potion for i in g.column(c)] for c in range(4)]
    print("belt:", cols, "drunk:", g.drunk)
    check("drank the 3 strays (healing in the mana and rejuv columns)",
          g.drunk == ["hp", "hp", "hp"], g.drunk)
    check("healing columns untouched", cols[0] == ["hp", "hp"]
          and cols[1] == ["hp", "hp"], cols)
    check("mana column filled with mana", cols[2] == ["mp", "mp"], cols)
    check("rejuvenation potion moved into the rejuv column",
          cols[3] == ["rv"], cols)
    check("no failures", not rep.failed, rep.failed)


def test_walk_to_never_explores_out_of_town():
    """14:19: looking for Akara (not loaded), the explorer walked the
    character out of the camp into Blood Moor."""
    import types
    g = SimGame()
    t = make_town(g)
    goals, explored = [], []
    player = types.SimpleNamespace(x=5414.0, y=4044.0)
    maps = types.SimpleNamespace(level_addr=lambda: 1,
                                 level_rect=lambda a: (5280, 3920, 280, 200))

    def move_toward(goal, why=""):
        goals.append(goal)
        player.x += (goal[0] - player.x) * 0.5
        player.y += (goal[1] - player.y) * 0.5
        return types.SimpleNamespace(moved=True)
    t.nav = types.SimpleNamespace(maps=maps, move_toward=move_toward,
                                  explore_step=lambda: explored.append(1),
                                  in_town=lambda: True)
    t._nearest = lambda utype, cls_set: (None, player)
    assert t.walk_to(1, {148}, timeout=5) is False
    check("never explores while looking for an NPC", not explored, explored)
    check("walks toward the middle of town", goals
          and goals[0] == (5420.0, 4020.0), goals[:1])


def test_an_npc_out_of_sight_is_walked_to_where_the_town_places_him():
    """2026-12-13 Kurast Docks: Meshif stands at the far end of the docks
    and is never loaded from the middle of town ("could not talk"). His
    placement in the town's layout (a monster preset) is walked to first,
    through the room chain when it is far."""
    import types
    g = SimGame()
    t = make_town(g)
    player = types.SimpleNamespace(x=5100.0, y=5080.0)
    meshif = types.SimpleNamespace(x=5300.0, y=5020.0, cls=264)
    far_goals, near_goals, asked = [], [], []
    maps = types.SimpleNamespace(level_addr=lambda: 75,
                                 level_rect=lambda a: (5000, 4900, 360, 260))

    def step(goal, frac):
        player.x += (goal[0] - player.x) * frac
        player.y += (goal[1] - player.y) * frac
        return types.SimpleNamespace(moved=True)

    def preset_goal(classes, ptype=2, why=""):
        asked.append((set(classes), ptype))
        return types.SimpleNamespace(x=5300.0, y=5020.0) if 264 in classes \
            else None
    t.nav = types.SimpleNamespace(
        maps=maps, in_town=lambda: True, area=lambda: 75,
        preset_goal=preset_goal,
        move_far=lambda goal, why="": far_goals.append(goal) or step(goal, .5),
        move_toward=lambda goal, why="": near_goals.append(goal)
        or step(goal, .5))

    def nearest(utype, cls_set):
        loaded = abs(player.x - meshif.x) < 40
        return (meshif if loaded and 264 in cls_set else None), player
    t._nearest = nearest
    t.walk_to(1, {210, 264}, near=5.0, timeout=3)
    check("asked the layout for Meshif (monster preset)",
          asked and asked[0] == ({210, 264}, 1), asked)
    check("walked there through the room chain first (far)",
          far_goals and far_goals[0] == (5300.0, 5020.0), far_goals[:1])
    check("reached him", abs(player.x - meshif.x) < 6, (player.x, player.y))


def test_an_npc_who_cannot_be_reached_is_clicked_from_near_by():
    """2026-12-13 Kurast Docks: Meshif on his boat, the pier ends 9 away;
    30 s of walking in place, then "could not talk"."""
    import types
    g = SimGame()
    t = make_town(g)
    player = types.SimpleNamespace(x=5291.0, y=5020.0)
    meshif = types.SimpleNamespace(x=5300.0, y=5020.0, cls=264)
    maps = types.SimpleNamespace(level_addr=lambda: 75,
                                 level_rect=lambda a: (5000, 4900, 360, 260))
    t.nav = types.SimpleNamespace(
        maps=maps, in_town=lambda: True, area=lambda: 75,
        preset_goal=lambda *a, **k: None,
        move_toward=lambda goal, why="": types.SimpleNamespace(moved=False))
    t._nearest = lambda utype, cls_set: (meshif, player)
    t._click_world = lambda *a, **k: None
    import time as _t
    t0 = _t.monotonic()
    ok = t.walk_to(1, {210, 264}, near=5.0, timeout=10)
    check("near enough to click: done, not 30 s in place",
          ok and _t.monotonic() - t0 < 5, _t.monotonic() - t0)


def _akara_with_scrolls(g):
    for code, x, y in (("hp1", 9, 5), ("mp1", 9, 6), ("tsc", 9, 3),
                       ("isc", 9, 4)):
        g.vendor["akara"].append(OwnedItem(
            addr=0, cls=code_to_cls(code), id=900 + x * 10 + y, mode=0,
            quality=2, flags=0x10, body=0, page=3, x=x, y=y))


def test_tomes_filled_to_20_with_shift_right_click():
    """User 15:15: keep the tomes between 5 and 20; Shift + right-click on
    the scroll fills the tome."""
    g = SimGame()
    g.gold = 6000
    g.add("lbl", mode=1, body=8, x=8)
    g.add("sst", mode=1, body=4, x=4, stats={23: 1, 24: 5})
    tp = g.add("tbk", x=9, y=0, stats={70: 3})
    idb = g.add("ibk", x=8, y=0, stats={70: 2})
    for slot in range(8):
        g.add("hp1" if slot % 4 < 2 else "mp1", mode=2, x=slot)
    _akara_with_scrolls(g)
    t = make_town(g)
    rep = t.run()
    print("done:", rep.done, "failed:", rep.failed)
    check("TP tome filled to 20", tp.stats[70] == 20, tp.stats)
    check("ID tome filled to 20", idb.stats[70] == 20, idb.stats)
    check("with Shift + right-click (2 fills)", g.shift_fills == 2,
          g.shift_fills)


def test_short_on_gold_buys_up_to_five():
    g = SimGame()
    g.gold = 1500
    g.add("lbl", mode=1, body=8, x=8)
    g.add("sst", mode=1, body=4, x=4, stats={23: 1, 24: 5})
    tp = g.add("tbk", x=9, y=0, stats={70: 3})
    g.add("ibk", x=8, y=0, stats={70: 9})
    for slot in range(8):
        g.add("hp1" if slot % 4 < 2 else "mp1", mode=2, x=slot)
    _akara_with_scrolls(g)
    t = make_town(g)
    rep = t.run()
    print("done:", rep.done, "failed:", rep.failed)
    check("TP tome topped up to the minimum of 5", tp.stats[70] == 5,
          tp.stats)
    check("no fill bought (it would eat the gold reserve)",
          g.shift_fills == 0, g.shift_fills)


def test_hands_off_keeps_the_gear():
    """A character the bot did not build (level 60+ / another class): no
    identifying, equipping or dropping -- gear it keeps goes to the stash,
    so the bag can still be emptied (2026-12-20: without that the bag
    filled up and the boss gate said 'no room for the drop' on every run
    for 206 runs). An accidental pickup the pickit would leave on the
    ground (the hand axe) is sold in town even so."""
    g = SimGame()
    g.add("cap", mode=1, body=1, x=1, stats={31: 3, 72: 10, 73: 10})
    g.add("sst", mode=1, body=4, x=4, quality=4,
          stats={23: 1, 24: 5, 72: 18, 73: 20})
    ring = g.add("rin", x=5, y=3, quality=4, ident=False,
                 stats={19: 10, 89: 1})
    hax = g.add("hax", x=0, y=0, quality=3,
                stats={21: 3, 22: 6, 72: 31, 73: 31})
    rune = g.add("r01", x=7, y=0)
    g.add("tbk", x=9, y=0, stats={70: 4})
    for code, x, y in (("hp1", 9, 5), ("mp1", 9, 6), ("isc", 9, 2),
                       ("tsc", 9, 3)):
        it = OwnedItem(addr=0, cls=code_to_cls(code), id=900 + x * 10 + y,
                       mode=0, quality=2, flags=0x10, body=0, page=3,
                       x=x, y=y)
        g.vendor["akara"].append(it)
    g.gold = 300
    t = make_town(g)
    t.hands_off = "level 99 (60+): endgame gear is yours"
    rep = t.run()
    print("done:", rep.done, "failed:", rep.failed)
    check("hand axe (junk the pickit would leave) IS sold", hax not in g.items)
    # 2026-12-21: hands off keeps gear that beats what is worn (strict
    # upgrade only -- here the ring slots are empty, so the ring counts),
    # but still never identifies or wears it
    check("ring (upgrade over the empty ring slot) kept, not worn",
          not ring.identified and ring.mode != 1 and ring in g.items)
    check("rune kept: stashed, not sold or dropped",
          rune in g.items and rune.page == 4)
    check("potions still bought", any("hp1" in d or "mp1" in d
                                      for d in rep.done), rep.done)


def test_ignored_tome_click_does_not_lose_the_item():
    """16:39 / 16:47 live: the second identify of a trip picked the item up
    (the tome right-click was ignored), the bot could not see it on the
    cursor, and it was dropped in town at the portal. Now: the held item is
    found, put back, and the identify is tried again."""
    g = SimGame()
    g.gold = 900
    g.add("ibk", x=8, y=0, stats={70: 10})
    g.add("tbk", x=9, y=0, stats={70: 10})
    g.add("cap", mode=1, body=1, x=1, stats={31: 3, 72: 10, 73: 10})
    lgl = g.add("lgl", x=0, y=0, quality=6, ident=False,
                stats={31: 4, 72: 10, 73: 12})
    lea = g.add("lea", x=2, y=0, quality=4, ident=False,
                stats={31: 14, 72: 24, 73: 24})
    t = make_town(g)
    rep = TownReport()
    assert t.identify(Decision(lgl, "identify", "test"), rep)
    g.tome_ignores = 1                    # the next tome click is too soon
    ok = t.identify(Decision(lea, "identify", "test"), rep)
    print("done:", rep.done, "failed:", rep.failed)
    check("second identify recovered and succeeded", ok and lea.identified,
          rep.failed)
    check("nothing left on the cursor", g.held is None)
    check("nothing dropped on the ground", not g.dropped, g.dropped)
    check("the leather armor is back in the bag", lea in g.items
          and lea.location == "bag")


def test_held_item_found_by_its_absence_from_the_list():
    """17:41 live: the unit-pool scan did not see the held item. An item we
    just clicked that has left the inventory list is held: drops work and a
    failed identify still puts the item back."""
    g = SimGame()
    g.gold = 9000
    g.add("ibk", x=8, y=0, stats={70: 10})
    lea = g.add("lea", x=2, y=0, quality=4, ident=False,
                stats={31: 14, 72: 24, 73: 24})
    junk = g.add("lxb", x=0, y=0)
    t = make_town(g)
    t.cursor_item = lambda: None              # the scan misses it
    rep = TownReport()
    assert t.drop(Decision(junk, "drop", "junk"), rep), rep.failed
    check("dropped on the ground on purpose", g.dropped == [junk])
    g.tome_ignores = 1
    assert t.identify(Decision(lea, "identify", "test"), rep)
    check("identify recovered without the scan", lea.identified
          and lea in g.items and g.held is None, rep.failed)


if __name__ == "__main__":
    for _name, _fn in list(globals().items()):
        if _name.startswith("test_") and callable(_fn):
            _fn()
    print("\n%d failures" % len(FAILS))
    sys.exit(1 if FAILS else 0)
