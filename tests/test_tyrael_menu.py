"""
Tyrael's NPC menu (Act 4) has wings drawn across its frame. find_menu()
wants a near-rectangular dark box (0.78-0.85) and Tyrael's scores
0.42-0.57, so the mercenary was never resurrected: 2026-12-14 02:07 and
06:17 ET, menu on screen both times ("Resurrect Emilio: 4680 / 5460"),
"menu did not open" logged both times. And had it been found, the lines
were tried top-down from below Talk: the first is "Travel to Harrogath".
"""

import os
import sys
import time
import types

import cv2

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from bot.memory import d2r_town                                   # noqa
from bot.memory.d2r_town import MemTown, find_menu, revive_lines  # noqa

DATA = os.path.join(HERE, "data")
TYRAEL = [("menu_tyrael_wings.jpg", (897, 480),
           ((730, 203, 346, 179), [226, 261, 294, 326, 360])),
          ("menu_tyrael_wings_2.jpg", (1050, 480),
           ((873, 246, 346, 179), [269, 304, 337, 369, 403]))]


def _img(name):
    img = cv2.imread(os.path.join(DATA, name))
    assert img is not None, name
    return img


def test_tyraels_menu_is_found_when_memory_says_a_menu_is_up():
    for name, near, want in TYRAEL:
        img = _img(name)
        assert find_menu(img, near=near) is None          # as before
        assert find_menu(img, near=near, expect_lines=5) == want, name
        assert find_menu(img, near=near, expect_lines=4) is None


def test_no_menu_is_made_up_from_a_screen_without_one():
    for name in ("no_menu_jamella.jpg", "no_panel.jpg", "trade_akara.jpg",
                 "merc_panel_rogue.png", "waypoint_menu_town.png"):
        img = _img(name)
        for n in range(3, 8):
            assert find_menu(img, expect_lines=n) is None, (name, n)


def test_the_resurrect_line_is_tried_never_travel():
    lines = [226, 261, 294, 326, 360]
    opts = ["talk", "travel to harrogath", "resurrect", "cancel"]
    assert revive_lines(lines, opts) == [326]
    assert revive_lines(lines, None) == [326, 294]       # bottom-up
    assert revive_lines([10, 40, 70, 100], None) == [70]
    assert revive_lines(lines[:4], opts) != [261]        # count mismatch:
    assert 261 not in revive_lines(lines[:4], opts)      # never Talk


def test_revive_merc_at_tyrael_clicks_resurrect():
    t = MemTown.__new__(MemTown)
    img = _img("menu_tyrael_wings.jpg")
    alive = [False]
    clicks = []
    t.nav = types.SimpleNamespace(area=lambda: 103)
    t.walk_to = lambda *a, **k: True
    tyrael = types.SimpleNamespace(x=5040.0, y=5030.0)
    me = types.SimpleNamespace(x=5045.0, y=5035.0)
    t._nearest = lambda utype, cls: (tyrael, me)
    t.r = types.SimpleNamespace(world_to_screen=lambda *a: (897, 480))
    t._npc_click_point = lambda u, p: [(897, 470)]
    t._click_npc = lambda x, y: None
    t.sleep = lambda s: None
    t._grab = lambda: img
    t._save_shot = lambda name: None
    t.close_panels = lambda: None
    t._gold = lambda: 5956 if not alive[0] else 496
    t.log = lambda *a, **k: None
    t.npc_menu = lambda: types.SimpleNamespace(
        options=["talk", "travel to harrogath", "resurrect", "cancel"])

    def click(x, y, *a, **k):
        clicks.append((x, y))
        if y == 326:
            alive[0] = True
    t.input = types.SimpleNamespace(click=click)
    t.merc_status = lambda: types.SimpleNamespace(present=alive[0],
                                                  dead=not alive[0])

    def wait_until(pred, timeout=2.0, step=0.1):
        return bool(pred())
    t.wait_until = wait_until
    report = d2r_town.TownReport()
    t0 = time.monotonic()
    assert t.revive_merc(report) is True, report.failed
    assert clicks == [(730 + 346 // 2, 326)]
    assert time.monotonic() - t0 < 10


def test_no_gear_shopping_while_the_merc_is_dead():
    # 06:18 ET: the revive failed, then a 5517-gold scepter left 439 of 5956
    t = MemTown.__new__(MemTown)
    t.hands_off = False
    t.capture = t.templates = object()
    inv = types.SimpleNamespace(level=27, total_gold=5956, gold=0,
                                gold_stash=5956)
    t.inv = lambda: inv
    stock_read = []
    t.vendor_stock = lambda addr: stock_read.append(addr) or []
    t.merc_needed = lambda: True
    assert t._wants_shop(inv) is False
    t._shop_open_vendor("jamella", 1, d2r_town.TownReport())
    assert stock_read == []
    t.merc_needed = lambda: False
    assert t._wants_shop(inv) is True

    class Reached(Exception):
        pass

    def stock(addr):
        stock_read.append(addr)
        raise Reached
    t.vendor_stock = stock
    try:
        t._shop_open_vendor("jamella", 1, d2r_town.TownReport())
    except Reached:
        pass
    assert stock_read == [1]


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("PASS", name)
    print("ok")
