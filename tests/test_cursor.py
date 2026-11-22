"""The item held on the mouse cursor is found from the raw unit block: it
has no map position (D2RReader.units() skips it) and it is out of the
inventory list (17:41 live: drops reported "could not pick it up")."""
import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bot.memory import d2r                                       # noqa: E402
from bot.memory.d2r_items import (ID_FLAGS, ID_NEXT, ID_QUALITY,  # noqa: E402
                                  code_to_cls, cursor_item)

BLOCK, HEAP = 0x10000000, 0x20000000


class Src:
    def __init__(self):
        self.mem = {BLOCK: bytearray(d2r.UNIT_SIZE * d2r.SLOTS),
                    HEAP: bytearray(0x10000)}

    def _find(self, a):
        for base, buf in self.mem.items():
            if base <= a < base + len(buf):
                return buf, a - base
        return None, None

    def read_or_none(self, a, n):
        buf, off = self._find(a)
        return None if buf is None else bytes(buf[off:off + n])

    def put(self, fmt, a, *v):
        buf, off = self._find(a)
        struct.pack_into(fmt, buf, off, *v)

    def pointer(self, a):
        raw = self.read_or_none(a, 8)
        return struct.unpack("<Q", raw)[0] if raw else None

    def u32(self, a):
        raw = self.read_or_none(a, 4)
        return struct.unpack("<I", raw)[0] if raw else None


class Reader:
    def __init__(self, src):
        self.src = src

    def block_base(self):
        return BLOCK


def put_item(src, slot, code, uid, mode, data_off, side=0x1234):
    addr = BLOCK + slot * d2r.UNIT_SIZE
    src.put("<IIII", addr, 4, code_to_cls(code), uid, mode)
    src.put("<Q", addr + d2r.U_SIDE, side)
    data = HEAP + data_off
    src.put("<Q", addr + d2r.U_DATA, data)
    src.put("<I", data + ID_QUALITY, 4)
    src.put("<I", data + ID_FLAGS, 0x10)
    src.put("<Q", data + ID_NEXT, 0)
    return addr


def test_held_item_without_a_position_is_found():
    src = Src()
    put_item(src, 3, "lea", 1975, 0, 0x100)        # in the bag
    put_item(src, 9, "lxb", 1980, 4, 0x300)        # held, path = 0
    it = cursor_item(Reader(src))
    assert it is not None and it.id == 1980 and it.info.code == "lxb"


def test_nothing_held():
    src = Src()
    put_item(src, 3, "lea", 1975, 0, 0x100)
    assert cursor_item(Reader(src)) is None
    put_item(src, 4, "cap", 7, 4, 0x200, side=0)   # no game side: ignored
    assert cursor_item(Reader(src)) is None


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
