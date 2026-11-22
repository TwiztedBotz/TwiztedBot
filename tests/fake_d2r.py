"""Fake D2R process for tests: the verified allocator, units and stat lists
(shared by test_vitals.py)."""

import os
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from bot.memory import d2r                                      # noqa: E402
from bot.memory.process import (MemoryReadError, Module,        # noqa: E402
                                ProcessHandle, Region)


MB = 0x7FF702900000
BLOCK = 0x239B210BBF0
HEAP = 0x23800000000
SIDE = 0x23888DE6060
OTHER_SIDE = 0x23888E33210


class FakeGame(ProcessHandle):
    def __init__(self):
        self.pid, self.name, self._handle = 1, "D2R.exe", 1
        self._modules = {"d2r.exe": Module("D2R.exe", MB, 0x279C000, "")}
        self.mem = {}                 # base -> bytearray
        self.mem[MB + 0x1E15000] = bytearray(0x1000)
        self.mem[BLOCK] = bytearray(0x1C0 * 1024)
        self.mem[HEAP] = bytearray(0x100000)
        self._heap_next = HEAP
        pool = MB + d2r.POOL_RVA
        self.put("<I", pool + d2r.POOL_ELEM_SIZE, 0x1C0)
        self.put("<I", pool + d2r.POOL_PER_BLOCK, 1024)
        self.put("<Q", pool + d2r.POOL_BLOCK_BASE, BLOCK)

    # -- memory --
    def _find(self, a):
        for base, buf in self.mem.items():
            if base <= a < base + len(buf):
                return buf, a - base
        raise MemoryReadError(f"unmapped {a:#x}")

    def read(self, a, n):
        buf, off = self._find(a)
        return bytes(buf[off:off + n])

    def put(self, fmt, a, *v):
        buf, off = self._find(a)
        struct.pack_into(fmt, buf, off, *v)

    def regions(self, writable_only=True):
        return [Region(b, len(m), 4, 0) for b, m in self.mem.items()]

    def modules(self, refresh=False):
        return self._modules

    def alloc(self, n):
        a = self._heap_next
        self._heap_next += (n + 15) & ~15
        return a

    # -- authoring --
    def unit(self, slot, utype, cls, uid, mode, x, y, side, base_stats=None,
             full_stats=None, owner_ok=True):
        addr = BLOCK + slot * 0x1C0
        self.put("<IIII", addr, utype, cls, uid, mode)
        self.put("<Q", addr + d2r.U_SIDE, side)
        path = self.alloc(0x50)
        self.put("<HHHH", path, 0x8000, x, 0x8000, y)
        self.put("<Q", addr + d2r.U_PATH, path)
        sl = self.alloc(0x100)
        self.put("<Q", addr + d2r.U_STATS, sl)
        self.put("<II", sl + d2r.SL_OWNER_TYPE, utype, uid)
        self.put("<Q", sl + d2r.SL_OWNER, addr if owner_ok else addr + 8)
        for which, stats in (("base", base_stats or {}),
                             ("full", full_stats or base_stats or {})):
            ptr_off, n_off = ((d2r.SL_FULL, d2r.SL_FULL_N) if which == "full"
                              else (d2r.SL_BASE, d2r.SL_BASE_N))
            arr = self.alloc(8 * max(1, len(stats)))
            for i, (sid, val) in enumerate(sorted(stats.items())):
                self.put("<HHi", arr + i * 8, 0, sid, val)
            self.put("<Q", sl + ptr_off, arr)
            self.put("<I", sl + n_off, len(stats))
        return addr


def fp(v):
    return v << 8


PLAYER_STATS = {0: 15, 1: 35, 2: 25, 3: 10, 6: fp(41), 7: fp(41), 8: fp(37),
                9: fp(37), 10: fp(75), 11: fp(75), 12: 2, 13: 543, 14: 6,
                172: 2}
NPC = {67: 75, 68: 100, 69: 100, 172: 2}
FALLEN = {6: fp(8), 7: fp(10), 67: 100}

