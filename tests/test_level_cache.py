"""Level numbers are never trusted from the cache for the player's own level.

2026-11-26 (Sparky, user playing with the bot paused): after Chaos Sanctuary
the town and the fields were logged as "Kurast Docks" and "Frozen River".
The game frees an act's Level structs when the player changes act in the
same game and reuses the addresses; MapReader cached level numbers by
address and only forgot them on a new game.
"""

import os as _os  # noqa: E402
import sys as _sys  # noqa: E402
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))

import types

from bot.memory.d2r_map import LV_NO, MapReader

LEVEL_A = 0x5000
LEVEL_B = 0x6000


class Src:
    def __init__(self):
        self.mem = {}

    def u32(self, addr):
        return self.mem.get(addr)

    def pointer(self, addr):
        return None


def reader_at(src, level_addr):
    r = types.SimpleNamespace(src=src, player=lambda: None)
    m = MapReader(r)
    m.level_addr = lambda: level_addr[0]
    return m


def test_reused_address_is_read_fresh():
    src = Src()
    where = [LEVEL_A]
    m = reader_at(src, where)
    src.mem[LEVEL_A + LV_NO] = 75                  # Kurast Docks
    assert m.area() == 75
    src.mem[LEVEL_A + LV_NO] = 109                 # same address, now Harrogath
    assert m.area() == 109
    assert m.level_no(LEVEL_A) == 109


def test_act_change_drops_every_cached_level():
    src = Src()
    where = [LEVEL_A]
    m = reader_at(src, where)
    src.mem[LEVEL_A + LV_NO] = 75                  # Kurast Docks, Act 3
    src.mem[LEVEL_B + LV_NO] = 76                  # Spider Forest next door
    assert m.area() == 75
    assert m.level_no(LEVEL_B) == 76               # cached
    src.mem[LEVEL_B + LV_NO] = 109                 # Act 5 reuses LEVEL_B
    where[0] = LEVEL_B
    assert m.area() == 109
    src.mem[LEVEL_A + LV_NO] = 110                 # and LEVEL_A
    assert m.level_no(LEVEL_A) == 110              # not the cached 75


def test_same_act_keeps_the_cache():
    src = Src()
    where = [LEVEL_A]
    m = reader_at(src, where)
    src.mem[LEVEL_A + LV_NO] = 109
    src.mem[LEVEL_B + LV_NO] = 110
    assert m.area() == 109
    assert m.level_no(LEVEL_B) == 110
    where[0] = LEVEL_B
    assert m.area() == 110
    assert m._levelno_cache.get(LEVEL_A) == 109    # still cached


def test_bad_reads_give_none():
    src = Src()
    m = reader_at(src, [0])
    assert m.area() is None
    m = reader_at(src, [LEVEL_A])
    assert m.area() is None                        # nothing readable
    src.mem[LEVEL_A + LV_NO] = 999
    assert m.area() is None


if __name__ == "__main__":
    failed = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print("ok  ", name)
            except Exception as exc:               # noqa: BLE001
                failed += 1
                print("FAIL", name, exc)
    print("FAILED:", failed)
    raise SystemExit(1 if failed else 0)
