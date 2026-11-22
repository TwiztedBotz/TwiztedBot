"""NPC menus read from memory (bot/memory/d2r_npc_menu.py), laid out as seen
live on 2026-11-22: Warriv, Deckard Cain and Kashya in NovaSorc's Hell
game."""

import os
import struct
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bot.memory import d2r_npc_menu as nm      # noqa: E402

BASE = 0x7FF700000000
OBJ = 0x1F449CB8650


def menu_bytes(name, options, stale=()):
    b = bytearray(nm.M_FIRST + nm.M_STRIDE * nm.MAX_OPTIONS)
    struct.pack_into("<I", b, 4, 1)
    struct.pack_into("<I", b, nm.M_COUNT, len(options))
    b[nm.M_NAME:nm.M_NAME + len(name)] = name.encode()
    for i, opt in enumerate(list(options) + list(stale)):
        at = nm.M_FIRST + nm.M_STRIDE * i + nm.M_TEXT
        b[at:at + len(opt)] = opt.encode()
    return bytes(b)


class Src:
    def __init__(self, raw, ptr=OBJ, check=OBJ):
        self.mem = {BASE + nm.MENU_PTR_RVA: struct.pack("<Q", ptr),
                    BASE + nm.MENU_PTR_CHECK_RVA: struct.pack("<Q", check)}
        self.raw = raw

    def pointer(self, a):
        v = self.mem.get(a)
        return struct.unpack("<Q", v)[0] if v else None

    def read_or_none(self, a, n):
        return self.raw[:n] if a == OBJ and self.raw is not None else None


def read(raw, **kw):
    return nm.NpcMenuReader(Src(raw, **kw), BASE).current()


def test_warriv_go_east():
    m = read(menu_bytes("Warriv", ["talk", "go east", "cancel"]))
    assert m.npc == "Warriv" and m.options == ["talk", "go east", "cancel"]
    assert m.index("go east") == 1 and m.has("talk")


def test_stale_slots_past_the_count_are_ignored():
    # Cain after Kashya: slot 2 still says "cancel"/"hire" from before
    m = read(menu_bytes("Deckard Cain", ["talk", "cancel"], stale=["hire"]))
    assert m.options == ["talk", "cancel"] and not m.has("hire")


def test_missing_option_is_none_not_a_guess():
    m = read(menu_bytes("Warriv", ["talk", "cancel"]))   # before Andariel
    assert m.index("go east") is None


def test_substring_match_for_vendor_wording():
    m = read(menu_bytes("Charsi", ["talk", "trade/repair", "imbue",
                                   "cancel"]))
    assert m.index("trade") == 1 and m.index("imbue") == 2


def test_no_menu_while_the_npc_is_talking():
    assert read(None, ptr=0, check=0) is None


def test_mismatched_pointers_or_garbage_are_refused():
    assert read(menu_bytes("Kashya", ["talk", "hire", "cancel"]),
                check=OBJ + 0x10) is None
    junk = bytearray(menu_bytes("Kashya", ["talk", "hire", "cancel"]))
    struct.pack_into("<I", junk, nm.M_COUNT, 40)
    assert read(bytes(junk)) is None
    assert read(menu_bytes("Kashya", ["talk", "hire"])) is None   # no cancel


def test_option_y_uses_the_seen_lines():
    from bot.memory.d2r_town import MemTown
    t = MemTown.__new__(MemTown)
    t.k = 1.0
    t.npc_menu = lambda: nm.NpcMenu("Warriv", ["talk", "go east", "cancel"])
    lines = [160, 190, 220, 250]            # name, talk, go east, cancel
    assert t.option_y(lines, "go east") == 220
    # a line missed by the screen scan: spaced from the name line
    assert t.option_y([160, 190], "cancel") == 250
    t.npc_menu = lambda: None
    assert t.option_y(lines, "go east") is None
