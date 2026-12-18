"""
Overnight 2026-12-14 (times ET). At 06:16 the Save & Exit chicken took 9 s
(two unconfirmed attempts) at 23% HP. Next game the character wore nothing,
a dead player unit lay in town, and no death had been logged:
- for 40 s the reader took that corpse for the character (a dead mode lets
  a player unit through without stats): level 0, an empty belt, and an
  objective in Blood Moor planned at "level 1";
- then TOWN_PREP found the corpse and called MemNavigator.step_toward,
  which does not exist: 1256 failures in a row until the bot was paused.
"""

import logging
import os
import struct
import sys
import threading
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bot.memory import d2r                                       # noqa: E402
from bot.memory.d2r import D2RReader                             # noqa: E402
from bot.memory.process import (MemoryReadError, Module,         # noqa: E402
                                ProcessHandle, Region)

MB = 0x7FF702900000
BLOCK = 0x239B210BBF0
HEAP = 0x23800000000
SIDE = 0x23888DE6060


class FakeGame(ProcessHandle):
    """The layout of tests/test_d2r_reader.py (measured 2026-11-15)."""

    def __init__(self):
        self.pid, self.name, self._handle = 1, "D2R.exe", 1
        self._modules = {"d2r.exe": Module("D2R.exe", MB, 0x279C000, "")}
        self.mem = {MB + 0x1E15000: bytearray(0x1000),
                    BLOCK: bytearray(0x1C0 * 1024),
                    HEAP: bytearray(0x100000)}
        self._heap_next = HEAP
        pool = MB + d2r.POOL_RVA
        self.put("<I", pool + d2r.POOL_ELEM_SIZE, 0x1C0)
        self.put("<I", pool + d2r.POOL_PER_BLOCK, 1024)
        self.put("<Q", pool + d2r.POOL_BLOCK_BASE, BLOCK)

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

    def unit(self, slot, utype, cls, uid, mode, x, y, stats):
        addr = BLOCK + slot * 0x1C0
        self.put("<IIII", addr, utype, cls, uid, mode)
        self.put("<Q", addr + d2r.U_SIDE, SIDE)
        path = self.alloc(0x50)
        self.put("<HHHH", path, 0x8000, x, 0x8000, y)
        self.put("<Q", addr + d2r.U_PATH, path)
        sl = self.alloc(0x100)
        self.put("<Q", addr + d2r.U_STATS, sl)
        self.put("<II", sl + d2r.SL_OWNER_TYPE, utype, uid)
        self.put("<Q", sl + d2r.SL_OWNER, addr)
        for ptr_off, n_off in ((d2r.SL_BASE, d2r.SL_BASE_N),
                               (d2r.SL_FULL, d2r.SL_FULL_N)):
            arr = self.alloc(8 * max(1, len(stats)))
            for i, (sid, val) in enumerate(sorted(stats.items())):
                self.put("<HHi", arr + i * 8, 0, sid, val)
            self.put("<Q", sl + ptr_off, arr)
            self.put("<I", sl + n_off, len(stats))
        return addr


ALIVE = {0: 60, 1: 34, 2: 97, 3: 35, 6: 269 << 8, 7: 269 << 8, 8: 113 << 8,
         9: 113 << 8, 12: 27, 13: 2747959}


def _game_after_a_death():
    g = FakeGame()
    corpse = g.unit(0, 0, 1, 7, 17, 5047, 5042, {})      # dead, no stats
    alive = g.unit(5, 0, 1, 8, 1, 5093, 5031, ALIVE)
    return g, corpse, alive


def test_the_living_character_is_read_not_its_corpse():
    g, corpse_addr, alive_addr = _game_after_a_death()
    r = D2RReader(g, MB)
    r._player_addr = corpse_addr          # the address read before the exit
    p = r.player()
    assert p is not None and p.addr == alive_addr, p
    assert p.stats.get(12) == 27
    c = r.corpse()
    assert c is not None and c.addr == corpse_addr
    assert (int(c.x), int(c.y)) == (5047, 5042)


def test_a_dead_character_with_no_one_else_is_still_read():
    g = FakeGame()
    addr = g.unit(0, 0, 1, 7, 0, 5047, 5042, {12: 27})
    r = D2RReader(g, MB)
    p = r.player()
    assert p is not None and p.addr == addr and p.dead


class _Seen(logging.Handler):
    def __init__(self):
        super().__init__()
        self.msgs = []

    def emit(self, rec):
        self.msgs.append(rec.getMessage())


def _engine(corpse_at, player_at, needs_pickup, picks_up=True):
    from bot.fsm import BotEngine
    e = BotEngine.__new__(BotEngine)
    e._stop_flag = threading.Event()
    e._pause_flag = threading.Event()
    e._should_stop = lambda: False
    present = [True]
    pos = list(player_at)
    e.clicks, e.moves = [], []

    def corpse():
        if not present[0]:
            return None
        return types.SimpleNamespace(x=corpse_at[0], y=corpse_at[1], mode=17)

    def click(x, y, button="left"):
        e.clicks.append((x, y))
        if picks_up:
            present[0] = False

    def move_toward(goal, why=""):
        e.moves.append((goal, why))
        dx, dy = goal[0] - pos[0], goal[1] - pos[1]
        d = (dx * dx + dy * dy) ** 0.5
        k = min(1.0, 10.0 / d) if d else 0.0
        pos[0] += dx * k
        pos[1] += dy * k
        return types.SimpleNamespace(status="moved", detail="")

    e.d2r = types.SimpleNamespace(
        corpse=corpse,
        player=lambda: types.SimpleNamespace(x=pos[0], y=pos[1]),
        world_to_screen=lambda cx, cy, px, py: (900, 500))
    e.mem_nav = types.SimpleNamespace(_game=1, move_toward=move_toward)
    e.input = types.SimpleNamespace(click=click)
    e._needs_corpse_pickup = needs_pickup
    return e


def test_a_corpse_with_no_death_seen_is_collected_and_logged():
    from bot import fsm
    from bot.fsm import BotEngine
    e = _engine((5047.5, 5042.5), (5093.5, 5031.5), needs_pickup=False)
    seen, old = _Seen(), fsm.logger.level
    fsm.logger.addHandler(seen)
    fsm.logger.setLevel(logging.INFO)
    try:
        assert BotEngine._collect_corpse_if_needed(e) is True
    finally:
        fsm.logger.removeHandler(seen)
        fsm.logger.setLevel(old)
    assert any("DEATH (found in memory)" in m for m in seen.msgs), seen.msgs
    assert len(e.moves) >= 4                 # walked the 47 units
    assert all(g == (5047.5, 5042.5) and w == "corpse" for g, w in e.moves)
    assert e.clicks and e._needs_corpse_pickup is False


def test_a_corpse_that_stays_is_tried_twice_a_game_not_every_tick():
    from bot import fsm
    from bot.fsm import BotEngine
    e = _engine((5047.5, 5042.5), (5050.0, 5042.0), needs_pickup=True,
                picks_up=False)
    old = fsm.logger.level
    fsm.logger.setLevel(logging.CRITICAL)
    real_sleep = fsm.time.sleep
    fsm.time.sleep = lambda s: None
    try:
        for _ in range(6):
            assert BotEngine._collect_corpse_if_needed(e) is False
        assert len(e.clicks) == 10           # 2 rounds of 5
        e.mem_nav._game = 2                  # next game: try again
        BotEngine._collect_corpse_if_needed(e)
        assert len(e.clicks) == 15
    finally:
        fsm.time.sleep = real_sleep
        fsm.logger.setLevel(old)


def test_the_bot_does_not_leave_town_without_its_corpse():
    """2026-12-18 09:29-09:31 ET: one round of clicks failed, the bot spent
    the last gold on a staff and a sash and walked into Blood Moor."""
    from bot import fsm
    from bot.fsm import BotEngine
    e = _engine((5047.5, 5042.5), (5050.0, 5042.0), needs_pickup=True,
                picks_up=False)
    paused = []
    e.pause = lambda: paused.append(1)
    e.cfg = types.SimpleNamespace(keys=types.SimpleNamespace(pause="home"))
    old = fsm.logger.level
    fsm.logger.setLevel(logging.CRITICAL)
    real_sleep = fsm.time.sleep
    fsm.time.sleep = lambda s: None
    try:
        BotEngine._collect_corpse_if_needed(e)
        assert BotEngine._corpse_blocks_leaving(e) is True   # round 2 next
        assert not paused
        BotEngine._collect_corpse_if_needed(e)
        assert BotEngine._corpse_blocks_leaving(e) is True
        assert paused == [1]                                 # user's turn
        # resumed with the corpse still there: go on without it
        assert BotEngine._corpse_blocks_leaving(e) is False
        assert paused == [1]
        e.mem_nav._game = 2                                  # a new game
        assert BotEngine._corpse_blocks_leaving(e) is True
    finally:
        fsm.time.sleep = real_sleep
        fsm.logger.setLevel(old)
    gone = _engine((5047.5, 5042.5), (5050.0, 5042.0), needs_pickup=True)
    gone.pause = lambda: paused.append(2)
    assert BotEngine._collect_corpse_if_needed(gone) is True
    assert BotEngine._corpse_blocks_leaving(gone) is False


def test_corpse_clicks_wait_for_the_new_game_to_settle():
    import time as _t
    from bot import fsm
    from bot.fsm import BotEngine
    e = _engine((5047.5, 5042.5), (5050.0, 5042.0), needs_pickup=True)
    e._game_joined_at = _t.monotonic()
    sleeps = []
    real_sleep = fsm.time.sleep
    fsm.time.sleep = lambda s: sleeps.append(s)
    old = fsm.logger.level
    fsm.logger.setLevel(logging.CRITICAL)
    try:
        assert BotEngine._collect_corpse_if_needed(e) is True
    finally:
        fsm.time.sleep = real_sleep
        fsm.logger.setLevel(old)
    assert sleeps and 2.5 < sleeps[0] <= 3.0, sleeps
    # each click is given time: the body clicked at five different spots
    e2 = _engine((5047.5, 5042.5), (5050.0, 5042.0), needs_pickup=True,
                 picks_up=False)
    fsm.time.sleep = lambda s: None
    fsm.logger.setLevel(logging.CRITICAL)
    try:
        BotEngine._collect_corpse_if_needed(e2)
    finally:
        fsm.time.sleep = real_sleep
        fsm.logger.setLevel(old)
    assert len(e2.clicks) == 5 and len(set(e2.clicks)) == 5, e2.clicks


def test_no_objective_is_planned_without_the_level_in_memory():
    from bot import fsm
    from bot.fsm import BotEngine
    e = BotEngine.__new__(BotEngine)
    e.mem_nav = types.SimpleNamespace()
    e.d2r = types.SimpleNamespace(
        player=lambda: types.SimpleNamespace(stats={}))
    e._quest_log_pending = None
    e._progression = object()
    e._progress = lambda: None
    e._sync_cast_timing = lambda: None
    e.objective = "previous"
    old = fsm.logger.level
    fsm.logger.setLevel(logging.CRITICAL)
    try:
        assert BotEngine._plan_objective(e) == "previous"
    finally:
        fsm.logger.setLevel(old)


def test_the_character_is_not_identified_without_a_level():
    from bot.fsm import BotEngine
    e = BotEngine.__new__(BotEngine)
    e._char_key = None
    called = []
    e._identify_character = lambda why: called.append(why)
    e.d2r = types.SimpleNamespace(
        player=lambda: types.SimpleNamespace(cls=1, stats={}),
        player_name=lambda: "Sparky")
    BotEngine._char_check(e)
    assert called == []
    e.d2r.player = lambda: types.SimpleNamespace(cls=1, stats={12: 27})
    BotEngine._char_check(e)
    assert called == ["start"]


def test_the_same_tick_error_twenty_times_pauses_the_bot():
    from bot import fsm
    from bot.fsm import BotEngine
    e = BotEngine.__new__(BotEngine)
    paused = []
    e.pause = lambda: paused.append(True)
    e._pause_flag = threading.Event()
    old = fsm.logger.level
    fsm.logger.setLevel(logging.CRITICAL)
    try:
        for i in range(19):
            BotEngine._note_tick_failure(e, AttributeError("no step_toward"))
        assert paused == []
        BotEngine._note_tick_failure(e, ValueError("other"))
        for i in range(19):
            BotEngine._note_tick_failure(e, AttributeError("no step_toward"))
        assert paused == []          # a different error broke the streak
        BotEngine._note_tick_failure(e, AttributeError("no step_toward"))
        assert paused == [True]
    finally:
        fsm.logger.setLevel(old)


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("PASS", name)
    print("ok")
