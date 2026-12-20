"""
A panel left open in the field (d2r_nav.MemNavigator._clear_panels).
2026-12-19 21:27-21:53 ET, River of Flame: the quest log stood open on the
left half of the screen for 25 minutes; the view was shifted, teleports
moved her on 5-8 of 20 casts, then she walked back and forth over 7 units
through 36 runs that found nothing. The game's UI flags (d2r_ui.py) said
"left: true" the whole time.
"""

import os
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bot.memory import d2r_ui                                      # noqa: E402
from bot.memory.d2r_nav import MemNavigator                        # noqa: E402

NS = types.SimpleNamespace
BASE = 0x7ff7cadb0000


class UISrc:
    """Only the UI flag bytes and the side byte."""

    def __init__(self):
        self.flags = bytearray(d2r_ui.UI_FLAG_COUNT)
        self.flags[d2r_ui.IN_GAME] = 1
        self.side = 0

    def read_or_none(self, addr, size):
        if addr == BASE + d2r_ui.UI_FLAGS_RVA:
            return bytes(self.flags[:size])
        return None

    def u8(self, addr):
        return self.side if addr == BASE + d2r_ui.UI_SIDE_RVA else None


def nav(src):
    n = MemNavigator.__new__(MemNavigator)
    n._area = 107
    n.r = NS(src=src, module_base=BASE)
    n.keys = []
    n.input = NS(press_key=lambda k, **kw: n.keys.append(k))
    n.sleep = lambda s: None
    return n


def test_the_quest_log_is_closed_before_moving():
    src = UISrc()
    src.flags[d2r_ui.QUEST_LOG] = 1
    src.side = d2r_ui.SIDE_LEFT
    n = nav(src)
    assert n._clear_panels() is True and n.keys == ["space"]
    # read again only after half a second
    assert n._clear_panels() is False and n.keys == ["space"]


def test_nothing_open_presses_nothing():
    n = nav(UISrc())
    assert n._clear_panels() is False and n.keys == []


def test_the_game_menu_is_closed_with_esc():
    src = UISrc()
    src.flags[d2r_ui.ESC_MENU] = 1
    n = nav(src)
    assert n._clear_panels() is True and n.keys == ["esc"]


def test_the_inventory_on_the_right_is_closed():
    src = UISrc()
    src.flags[d2r_ui.INVENTORY] = 1
    src.side = d2r_ui.SIDE_RIGHT
    n = nav(src)
    assert n._clear_panels() is True and n.keys == ["space"]


def test_a_panel_the_flags_do_not_name_is_closed_too():
    src = UISrc()
    src.side = d2r_ui.SIDE_LEFT                # e.g. the mercenary panel
    n = nav(src)
    assert n._clear_panels() is True and n.keys == ["space"]


def test_flags_that_do_not_read_sane_press_nothing():
    src = UISrc()
    src.flags[d2r_ui.IN_GAME] = 0              # not in a game / other build
    src.side = d2r_ui.SIDE_LEFT
    n = nav(src)
    assert n._clear_panels() is False and n.keys == []
    # no game handle at all
    n2 = MemNavigator.__new__(MemNavigator)
    n2.r = NS()
    assert n2._clear_panels() is False


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
