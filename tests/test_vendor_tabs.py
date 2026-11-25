"""Vendor tabs: click the tab whose items on screen match the stock memory
has for the item's page (17:30 live: a dagger was bought instead of a
staff because the page -> tab guess was wrong)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import cv2                                                    # noqa: E402
import numpy as np                                            # noqa: E402

from bot.memory.d2r_items import OwnedItem, code_to_cls       # noqa: E402
from bot.memory.d2r_town import VENDOR_GRID, VENDOR_TABS     # noqa: E402
from tests.test_town import SimGame, make_town                # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))


def stock_item(code, page, x, y, iid):
    return OwnedItem(addr=0, cls=code_to_cls(code), id=iid, mode=0,
                     quality=2, flags=0x2010, body=0, page=page, x=x, y=y)


STOCK = [stock_item("hax", 1, 0, 0, 1), stock_item("clb", 1, 1, 0, 2),
         stock_item("ssd", 1, 2, 0, 3),                       # page 1
         stock_item("sst", 2, 0, 0, 4), stock_item("bsd", 2, 3, 0, 5),
         stock_item("spr", 2, 5, 0, 6), stock_item("lbw", 2, 7, 0, 7),
         stock_item("cap", 0, 0, 0, 8), stock_item("qui", 0, 2, 0, 9)]


def draw(page):
    img = np.full((1080, 1920, 3), 16, np.uint8)
    x0, y0, cw, ch = VENDOR_GRID
    for s in STOCK:
        if s.page != page:
            continue
        w, h = s.size
        cv2.rectangle(img, (int(x0 + cw * s.x), int(y0 + ch * s.y)),
                      (int(x0 + cw * (s.x + w)) - 1,
                       int(y0 + ch * (s.y + h)) - 1), (37, 11, 17), -1)
    return img


def test_real_screen_occupancy():
    img = cv2.imread(os.path.join(HERE, "data", "charsi_weapons_tab.jpg"))
    t = make_town(SimGame())
    occ = t._screen_occupancy(img)
    assert (0, 0) in occ and (9, 0) not in occ          # top right empty
    assert (9, 4) in occ                                # the red axe
    assert all((c, 9) not in occ for c in (0, 1, 2, 3, 4, 6, 7, 8, 9))
    assert len(occ) == 83                               # counted by eye


def test_wrong_guess_is_corrected_by_the_screen():
    g = SimGame()
    t = make_town(g)
    shown = {"tab": 0}
    tab_to_page = [0, 2, 1, 3]          # the game's order differs from ours

    def click(x, y, button="left"):
        for i, (tx, ty) in enumerate(VENDOR_TABS):
            if abs(x - tx) < 30 and abs(y - ty) < 20:
                shown["tab"] = i
    t.input.click = click
    t._grab = lambda: draw(tab_to_page[shown["tab"]])
    t._save_shot = lambda name: None
    staff = STOCK[3]                    # page 2
    assert t._show_tab_for(staff, STOCK)
    assert shown["tab"] == 1 and t._tab_map[2] == 1
    assert t._vendor_tab(staff) == 1    # remembered for next time
    axe = STOCK[0]                      # page 1 -> tab 2
    assert t._show_tab_for(axe, STOCK) and shown["tab"] == 2


def test_no_matching_tab_means_no_click_on_the_grid():
    g = SimGame()
    t = make_town(g)
    t.input.click = lambda *a, **k: None
    t._grab = lambda: draw(99)          # nothing on any tab
    t._save_shot = lambda name: None
    assert not t._show_tab_for(STOCK[3], STOCK)


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)


def test_other_vendors_stock_is_left_out():
    # 19:13 live: Akara's two staffs were offered at Charsi (fallback = all
    # store items in memory), no tab matched, a warning was raised
    import types
    from bot.memory import d2r_town as T
    staff1 = types.SimpleNamespace(id=2964, flags=0x2000)
    staff2 = types.SimpleNamespace(id=2965, flags=0x2000)
    axe = types.SimpleNamespace(id=3001, flags=0x2000)
    lists = {0xA: [staff1, staff2], 0xC: []}           # Akara, Charsi
    real = (T.items_of, T.vendor_items, T.unit_copies, T.store_item_groups)
    T.items_of = lambda r, addr, *a: list(lists.get(addr, []))
    T.vendor_items = lambda r, cls: [staff1, staff2, axe]
    # no other unit copies and no store groups: the legacy fallback
    # (the stub reader has no unit table; without these the scan raised
    # and vendor_stock returned [])
    T.unit_copies = lambda r, utype, cls: []
    T.store_item_groups = lambda r: {}
    try:
        town = T.MemTown.__new__(T.MemTown)
        town.r = types.SimpleNamespace(src=types.SimpleNamespace(
            u32=lambda a: {0xA + 4: 148, 0xC + 4: 154}[a]))
        town.nav = types.SimpleNamespace(_game=1)
        assert [s.id for s in town.vendor_stock(0xA)] == [2964, 2965]
        assert [s.id for s in town.vendor_stock(0xC)] == [3001]
        town.nav._game = 2                       # new game: ids restart
        assert [s.id for s in town.vendor_stock(0xC)] == [2964, 2965, 3001]
    finally:
        (T.items_of, T.vendor_items, T.unit_copies,
         T.store_item_groups) = real


def test_store_groups_of_another_vendor_are_left_out_until_a_new_game():
    # the store-group scan: Akara's group is not offered at Charsi in the
    # same game, and is again once a new game restarts the ids
    import types
    from bot.memory import d2r_town as T
    staff = types.SimpleNamespace(id=2964, flags=0x2000)
    staff2 = types.SimpleNamespace(id=2965, flags=0x2000)
    axe = types.SimpleNamespace(id=3001, flags=0x2000)
    lists = {0xA: [staff, staff2], 0xC: []}            # Akara, Charsi
    real = (T.items_of, T.unit_copies, T.store_item_groups)
    T.items_of = lambda r, addr, *a: list(lists.get(addr, []))
    T.unit_copies = lambda r, utype, cls: []
    T.store_item_groups = lambda r: {0x100: [staff, staff2], 0x200: [axe]}
    try:
        town = T.MemTown.__new__(T.MemTown)
        town.r = types.SimpleNamespace(src=types.SimpleNamespace(
            u32=lambda a: {0xA + 4: 148, 0xC + 4: 154}[a]))
        town.nav = types.SimpleNamespace(_game=1)
        assert [s.id for s in town.vendor_stock(0xA)] == [2964, 2965]
        # the bigger group is Akara's: left out at Charsi
        assert [s.id for s in town.vendor_stock(0xC)] == [3001]
        town.nav._game = 2                       # new game: ids restart
        # nothing known yet this game: the bigger group is offered again
        assert [s.id for s in town.vendor_stock(0xC)] == [2964, 2965]
        assert 148 not in town._stock_ids        # Akara forgotten
    finally:
        T.items_of, T.unit_copies, T.store_item_groups = real
