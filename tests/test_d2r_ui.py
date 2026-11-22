"""UI panel flags from memory (bot/memory/d2r_ui.py), on byte patterns read
live on 2026-11-22 (build 7f2b08c15c71555c)."""

import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bot.memory import d2r_ui as ui  # noqa: E402

BASE = 0x7FF700000000


class Mem:
    def __init__(self, flags: bytes, side: int):
        self.data = {BASE + ui.UI_FLAGS_RVA: flags,
                     BASE + ui.UI_SIDE_RVA: bytes([side])}

    def read_or_none(self, addr, size):
        for start, blob in self.data.items():
            if start <= addr and addr + size <= start + len(blob):
                return blob[addr - start:addr - start + size]
        return None

    def u8(self, addr):
        raw = self.read_or_none(addr, 1)
        return None if raw is None else struct.unpack("<B", raw)[0]


def flags(*idx):
    b = bytearray(ui.UI_FLAG_COUNT)
    for i in (0, 0x0A, 0x14, 0x1D) + idx:     # in game + HUD bits seen live
        b[i] = 1
    return bytes(b)


def test_nothing_open():
    s = ui.UIState(Mem(flags(), 0), BASE)
    p = s.panels()
    assert p["known"] and not p["inv"] and not p["left"]
    assert s.any_blocking() is False


def test_inventory_right_side():
    p = ui.UIState(Mem(flags(ui.INVENTORY), 1), BASE).panels()
    assert p["inv"] and p["right"] and not p["left"]


def test_stash_opens_both_sides():
    p = ui.UIState(Mem(flags(ui.INVENTORY, ui.STASH), 3), BASE).panels()
    assert p["stash"] and p["inv"] and p["left"] and p["right"]


def test_trade_window_live_pattern():
    # Charsi's trade window, read live: 00 01 08 0a 0b 14 1d, side 3
    s = ui.UIState(Mem(flags(ui.INVENTORY, ui.NPC_MENU, ui.TRADE), 3), BASE)
    p = s.panels()
    assert p["trade"] and p["npc_menu"] and p["inv"]
    assert s.any_blocking() is True


def test_waypoint_and_esc():
    assert ui.UIState(Mem(flags(ui.WAYPOINT), 2), BASE).panels()["waypoint"]
    assert ui.UIState(Mem(flags(ui.ESC_MENU), 0), BASE).is_open(ui.ESC_MENU)


def test_wrong_build_is_refused():
    # Non-boolean bytes = the address is not the flag array on this build:
    # the caller must fall back to the screen, never act on garbage.
    junk = bytes([1, 213, 228] + [0] * (ui.UI_FLAG_COUNT - 3))
    s = ui.UIState(Mem(junk, 0), BASE)
    assert s.panels() is None and s.is_open(ui.INVENTORY) is None
    assert ui.UIState(Mem(flags(), 7), BASE).panels() is None   # bad side
    # all zero: not in a game (or not the flag array) -- not "nothing open"
    zero = ui.UIState(Mem(bytes(ui.UI_FLAG_COUNT), 0), BASE)
    assert zero.panels() is None and zero.any_blocking() is None
