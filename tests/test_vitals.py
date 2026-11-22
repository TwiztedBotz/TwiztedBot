"""
Memory health: the 100/s vitals loop, recovery without lockouts, and the
orb guard.

2026-11-15: two doubtful readings switched memory off for 60 s at a time,
and the menu did the same; the bot spent minutes on the slower orb reading.
"""

import os
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))

from fake_d2r import (BLOCK, MB, OTHER_SIDE, PLAYER_STATS, SIDE,  # noqa: E402
                      FakeGame, fp)
from bot.memory import d2r                                       # noqa: E402
from bot.memory.d2r import D2RReader, D2RTelemetry               # noqa: E402
from bot.memory.telemetry import HybridTelemetry                 # noqa: E402
from bot.memory.vitals import VitalsSampler                      # noqa: E402

FAILS = []


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if detail else ""))
    if not cond:
        FAILS.append(name)


def set_life(g, addr, base_life, full_life=None):
    """Rewrite current life in both stat lists of the unit at addr."""
    import struct
    sl = struct.unpack("<Q", g.read(addr + d2r.U_STATS, 8))[0]
    for ptr_off, n_off, val in ((d2r.SL_BASE, d2r.SL_BASE_N, base_life),
                                (d2r.SL_FULL, d2r.SL_FULL_N,
                                 base_life if full_life is None else full_life)):
        arr = struct.unpack("<Q", g.read(sl + ptr_off, 8))[0]
        n = struct.unpack("<I", g.read(sl + n_off, 4))[0]
        for i in range(n):
            layer, sid, _ = struct.unpack("<HHi", g.read(arr + i * 8, 8))
            if sid == d2r.LIFE:
                g.put("<HHi", arr + i * 8, layer, sid, fp(val))


# ---- one read -------------------------------------------------------------
g = FakeGame()
p_addr = g.unit(0, 0, 1, 1, 5, 5413, 4043, SIDE, PLAYER_STATS)
g.unit(108, 0, 1, 1, 5, 5413, 4043, OTHER_SIDE, PLAYER_STATS)
r = D2RReader(g, MB)
s = VitalsSampler(r, hz=100)
v = s.read_once()
check("a read gives life/mana/level", v is not None and
      (v.life, v.maxlife, v.mana, v.level) == (41, 41, 37, 2), str(v))
check("a read is fast (well under 5 ms here)", v.read_ms < 5.0,
      f"{v.read_ms:.3f} ms")
set_life(g, p_addr, 10, 30)
v = s.read_once()
check("when the two life copies differ the lower is used",
      v.life == 10 and (v.life_base, v.life_full) == (10, 30)
      and s.health.split_seen == 1)
set_life(g, p_addr, 41)

# ---- new game: the character moves to another slot --------------------
g.put("<I", p_addr, 4)                      # old slots now hold items
g.put("<I", BLOCK + 108 * 0x1C0, 4)
new_addr = g.unit(300, 0, 1, 1, 5, 6000, 6000, SIDE,
                  {**PLAYER_STATS, 6: fp(20)})
v = s.read_once()
check("a moved character is found again on the very next read",
      v is not None and v.life == 20 and s._addr == new_addr
      and s.health.reacquires >= 2, str(v))

# ---- menu: no character -------------------------------------------------
g2 = FakeGame()
r2 = D2RReader(g2, MB)
check("the reader attaches at the menu (no character yet)", r2.validate())
s2 = VitalsSampler(r2, hz=100, menu_retry_sec=0.1)
check("no character -> no reading", s2.read_once() is None)
calls = []
orig = r2.player
r2.player = lambda: calls.append(1) or orig()
for _ in range(20):
    s2.read_once()
check("at the menu the allocator is scanned at most every 100 ms, not "
      "every tick", len(calls) <= 1, f"{len(calls)} scans in 20 ticks")
time.sleep(0.11)
g2.unit(0, 0, 1, 1, 5, 5413, 4043, SIDE, PLAYER_STATS)
v = s2.read_once()
check("...and the character is picked up within ~100 ms of a game "
      "starting", v is not None and v.life == 41)

# ---- the thread -----------------------------------------------------------
s3 = VitalsSampler(r, hz=200)
s3.start()
t0 = time.monotonic()
time.sleep(0.25)
h = s3.health
check("the loop runs ~200 reads/s", 30 <= h.reads <= 70,
      f"{h.reads} reads in 0.25 s")
before = s3.latest
set_life(g, new_addr, 5)
newer = s3.wait_newer(before.t, timeout=0.1)
check("a waiter is woken by the next reading (<10 ms at 200/s)",
      newer is not None and newer.t > before.t and newer.life == 5)
check("fresh() gives the newest reading", s3.fresh(50) is not None)

tel = D2RTelemetry(r, sampler=s3)
check("D2RTelemetry answers from the loop",
      abs(tel.read_hp() - round(100 * 5 / 41, 1)) < 0.11, str(tel.read_hp()))
s3.stop()
time.sleep(0.05)
s3.latest = type(s3.latest)(time.monotonic() - 1.0, 5, 41, 1, 37, 2, 5, 5, 0.1)
check("a reading older than 100 ms is not trusted (-1 -> orb this tick)",
      tel.read_hp() == -1.0)

# ---- trace ------------------------------------------------------------------
g.unit(108, 0, 1, 1, 5, 6000, 6000, OTHER_SIDE, PLAYER_STATS)   # 2nd copy
s4 = VitalsSampler(r, hz=200)
s4.read_once()
s4.start_trace(0.5)
check("trace finds the other in-memory copy of the player",
      s4._trace_other == BLOCK + 108 * 0x1C0 and s4._addr == new_addr,
      hex(s4._trace_other or 0))
s4.start()
time.sleep(0.7)
s4.stop()
rows = s4.trace_result() or []
check("trace records both copies each tick",
      len(rows) > 20 and "other_base" in rows[0], f"{len(rows)} rows")

# ---- hybrid: no lockouts, lower value wins -----------------------------------


class Orb:
    def __init__(self):
        self.hp = 100.0
        self.reads = 0

    def read_hp(self):
        self.reads += 1
        return self.hp

    def read_mana(self):
        return 50.0

    def read_merc(self):
        return 0.0


class Mem:
    available = True

    def __init__(self):
        self.hp = 100.0
        self.ok = True

    def read_hp(self):
        return self.hp if self.ok else -1.0

    def read_mana(self):
        return 40.0 if self.ok else -1.0


orb, mem = Orb(), Mem()
hy = HybridTelemetry(orb, mem, disagreement_tolerance=20.0)
check("agreeing memory is used as is", hy.read_hp() == 100.0)
orb.hp, mem.hp = 16.0, 56.0               # the 04:12 fight
hy._next_cross_check = 0.0
got = hy.read_hp()
check("memory 56% vs orb 16%: the lower (16%) is what survival gets",
      got == 16.0, str(got))
check("...memory is NOT switched off", hy.using_memory and hy.suspect)
reads_before = orb.reads
t_end = time.time() + 0.6
while time.time() < t_end:
    hy.read_hp()
    time.sleep(0.01)
check("while in doubt the orb is re-checked about 4x/s",
      2 <= orb.reads - reads_before <= 4, str(orb.reads - reads_before))
mem.hp = 15.0
check("when memory reads lower than the orb, memory wins",
      hy.read_hp() == 15.0)

mem.ok = False
for _ in range(HybridTelemetry.FAILURES_BEFORE_DEMOTION):
    hy.read_hp()
check("a run of failed reads falls back to the orb", hy.state.demoted)
mem.ok, mem.hp, orb.hp = True, 90.0, 90.0
time.sleep(HybridTelemetry.RETRY_AFTER_SEC + 0.05)
check("memory is back after ~1 s, not 60 s",
      hy.read_hp() == 90.0 and not hy.state.demoted)

# 2026-11-15 12:32: portal load in town -> orb black (0%), memory 100%.
# The guard took the 0% and the survival thread chickened at full life.
orb2, mem2 = Orb(), Mem()
hy2 = HybridTelemetry(orb2, mem2, disagreement_tolerance=20.0)
orb2.hp, mem2.hp = 0.0, 100.0
hy2._next_cross_check = 0.0
vals = []
t_end = time.time() + 0.6
while time.time() < t_end:
    vals.append(hy2.read_hp())
    time.sleep(0.01)
check("loading screen (orb 0%, memory 100%): survival keeps 100%",
      min(vals) == 100.0 and not hy2.suspect, f"min {min(vals)}")
orb2.hp, mem2.hp = 10.0, 60.0           # a real disagreement still counts
hy2._next_cross_check = 0.0
check("...but a dim orb (10%) vs memory 60% is still taken",
      hy2.read_hp() == 10.0)

import types                                                     # noqa: E402
from bot.survival import SurvivalMonitor                         # noqa: E402
sm = SurvivalMonitor.__new__(SurvivalMonitor)
sm.in_town = lambda: True
sm._town_cache = (0.0, False)
check("survival knows it is in town (no chicken there)", sm._safe_in_town())
sm.mem_in_game = lambda: True          # loading screen: orbs dark, still in
check("chicken exit is NOT confirmed while memory still sees the player",
      sm.verify_out_of_game() is False)
sm.mem_in_game = lambda: False
check("...and confirmed once the player unit is gone",
      sm.verify_out_of_game() is True)


# 13:55:36: at the menu after a chicken -> no character -> no second chicken
sm2 = SurvivalMonitor.__new__(SurvivalMonitor)
sm2.mem_in_game = lambda: False
sm2._gone_since, sm2._gone_checked = None, 0.0
check("one missing read is not 'out of game' (a real fight keeps its chicken)",
      sm2.out_of_game() is False)
sm2._gone_since -= 1.5
sm2._gone_checked = 0.0
check("no character for over a second: out of game, survival stands down",
      sm2.out_of_game() is True)
sm2.mem_in_game = lambda: True
sm2._gone_checked = 0.0
check("character back: survival active again", sm2.out_of_game() is False)

# 13:55:28: the verified reader read 61%, the orb 27%; lower-wins chickened.
class AuthMem(Mem):
    authoritative = True
orb3, mem3 = Orb(), AuthMem()
hy3 = HybridTelemetry(orb3, mem3, disagreement_tolerance=20.0)
orb3.hp, mem3.hp = 27.3, 61.3
vals = []
for _ in range(50):
    hy3._next_cross_check = 0.0
    vals.append(hy3.read_hp())
check("verified reader 61% vs orb 27%: survival gets 61% (no false chicken)",
      min(vals) == 61.3 and hy3.state.disagreements > 0, f"min {min(vals)}")
mem3.ok = False
check("...and when memory cannot read, that read uses the orb",
      hy3.read_hp() == 27.3)

print()
print("ALL PASS" if not FAILS else f"{len(FAILS)} FAILED: {FAILS}")
sys.exit(1 if FAILS else 0)
