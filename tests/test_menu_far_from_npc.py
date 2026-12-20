"""
Asheara's menu, 2026-12-19 19:09 ET (tests/data/menu_far_from_npc_asheara.jpg,
the bot's own screenshot): Talk / Resurrect Emilio: 22680 / Hire / Trade /
Cancel, open in memory and on screen, and "not found on screen" -- the merc
stayed dead. Two reasons, both measured on the screenshot:
- the menu's box is 362 px wide (the long Resurrect line); find_menu took
  nothing wider than 360;
- the game drew it near the middle of the screen, 580 px from Asheara;
  revive_merc only looked within 420 px of the NPC.
"""

import os
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import cv2                                                          # noqa
from bot.memory.d2r_town import MemTown, find_menu, revive_lines    # noqa

IMG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data",
                   "menu_far_from_npc_asheara.jpg")
OPTIONS = ["talk", "resurrect emilio: 22680", "hire", "trade", "cancel"]


def test_a_wide_menu_is_found():
    img = cv2.imread(IMG)
    menu = find_menu(img, near=None, expect_lines=len(OPTIONS) + 1)
    assert menu is not None
    (x, y, w, h), lines = menu
    assert 355 <= w <= 370 and len(lines) == 6
    ys = revive_lines(lines, OPTIONS)
    assert len(ys) == 1 and abs(ys[0] - 292) <= 4      # the Resurrect line


def test_far_from_the_npc_it_is_found_when_memory_says_it_is_up():
    img = cv2.imread(IMG)
    assert find_menu(img, near=(320, 290)) is None      # 580 px from her
    town = MemTown.__new__(MemTown)
    town.npc_menu = lambda: types.SimpleNamespace(options=OPTIONS)
    menu = town._menu_on_screen(img, 320, 290)
    assert menu is not None and len(menu[1]) == 6
    town.npc_menu = lambda: None                        # no menu in memory
    assert town._menu_on_screen(img, 320, 290) is None


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
