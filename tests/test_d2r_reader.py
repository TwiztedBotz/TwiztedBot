"""
The D2R reader against a fake process laid out exactly as measured on the
user's machine (2026-11-15): allocator at D2R.exe+0x1E15160, 1024 x 0x1C0
unit slots, two copies of every unit (logic/display side at unit+0x20),
stat lists that point back at their owner.
"""

import os
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from bot.config import BotConfig                               # noqa: E402
from bot.memory import d2r                                      # noqa: E402
from bot.memory.d2r import D2RReader, D2RTelemetry              # noqa: E402
from bot.memory.d2r_targets import D2RTargets                   # noqa: E402
from bot.memory.process import (MemoryReadError, Module,        # noqa: E402
                                ProcessHandle, Region)
from bot.memory.telemetry import HybridTelemetry                # noqa: E402

FAILS = []


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if detail else ""))
    if not cond:
        FAILS.append(name)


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

g = FakeGame()
g.unit(0, 0, 1, 1, 5, 5413, 4043, SIDE, PLAYER_STATS)
g.unit(108, 0, 1, 1, 5, 5413, 4043, OTHER_SIDE, PLAYER_STATS)    # 2nd copy
g.unit(1, 0, 1, 2, 0, 0, 0, 0, {})                               # phantom
g.unit(129, 1, 155, 10, 1, 5412, 4058, SIDE, NPC)                # Warriv
g.unit(130, 1, 150, 9, 1, 5428, 4058, SIDE, NPC)                 # Kashya
g.unit(140, 1, 19, 30, 2, 5420, 4050, SIDE, FALLEN)              # hostile
g.unit(141, 1, 19, 30, 2, 5420, 4050, OTHER_SIDE, FALLEN)        # its copy
g.unit(142, 1, 19, 31, 12, 5418, 4047, SIDE, {67: 100})          # corpse
g.unit(143, 1, 19, 32, 1, 5600, 4300, SIDE, FALLEN)              # far away
g.unit(144, 1, 19, 33, 2, 5416, 4040, 0, FALLEN)                 # stale slot
g.unit(145, 1, 148, 6, 1, 5410, 4045, SIDE, NPC, owner_ok=False) # unreadable

r = D2RReader(g, MB)
check("allocator header validates", r.validate(), r.last_error)
p = r.player()
check("player found in slot 0 with the verified stats",
      p and p.addr == BLOCK and p.stats[12] == 2 and p.stats[6] == 41
      and p.stats[13] == 543, str(p and p.stats))
check("player position", p and (int(p.x), int(p.y)) == (5413, 4043),
      f"{p.x},{p.y}")

hs = r.hostiles()
check("exactly one hostile: the live Fallen on the player's side",
      [(u.cls, u.id) for u in hs] == [(19, 30)],
      str([(u.cls, u.id, u.side) for u in hs]))
mons = r.units()
ids = sorted(u.id for u in mons)
check("other-side copies, the stale side-0 slot are excluded",
      33 not in ids and ids.count(30) == 1, str(ids))
check("a unit on both sides is listed once, from the player's side",
      [u.side for u in mons if u.id == 30] == [SIDE])

# 14:42 live: in a new game every monster (NPCs, merc, hostiles) sat only on
# the side the player copy we read is NOT on.
g.unit(150, 1, 19, 40, 2, 5421, 4049, OTHER_SIDE, FALLEN)        # only there
g.unit(151, 1, 271, 41, 1, 5415, 4046, OTHER_SIDE,
       {0: 35, 6: fp(54), 7: fp(54), 172: 2})                    # the merc
mons = r.units()
check("monsters that exist only on the other side are still seen",
      40 in [u.id for u in mons] and 40 in [u.id for u in r.hostiles()])
g.unit(152, 1, 359, 42, 1, 5420, 4046, OTHER_SIDE,
       {6: fp(128), 7: fp(128), 12: 34})       # an Iron Wolf for hire
m = r.merc()
check("the mercenary is found on either side", m is not None
      and m.cls == 271 and m.stats.get(6) in (54, fp(54)),
      str(m and (m.cls, m.side, m.stats)))
# take them away again (side 0 = a free slot) for the checks below
g.unit(150, 1, 19, 40, 2, 5421, 4049, 0, FALLEN)
g.unit(151, 1, 271, 41, 1, 5415, 4046, 0, {6: fp(54), 7: fp(54)})
g.unit(152, 1, 359, 42, 1, 5420, 4046, 0, {6: fp(128), 7: fp(128)})
check("town NPCs are units but never hostile",
      all(not u.hostile for u in mons if u.cls in (150, 155)))
check("a monster whose stats cannot be verified is NOT hostile (fail closed)",
      not any(u.hostile for u in mons if u.cls == 148))
check("corpses are not targets", not any(u.id == 31 for u in hs))
check("monsters beyond 60 tiles are ignored", not any(u.id == 32 for u in hs))

# Projection calibrated in the Rogue camp
px, py = 5413, 4043
check("Warriv projects onto his feet (504,730)",
      r.world_to_screen(5412, 4058, px, py) == (504, 730),
      str(r.world_to_screen(5412, 4058, px, py)))
check("Kashya projects onto her feet (960,958)",
      r.world_to_screen(5428, 4058, px, py) == (960, 958),
      str(r.world_to_screen(5428, 4058, px, py)))
r4k = D2RReader(g, MB, 3840, 2160)
check("projection scales with resolution",
      r4k.world_to_screen(5428, 4058, px, py) == (1920, 1915))

t = D2RTelemetry(r)
check("telemetry: life and mana from memory",
      t.read_hp() == 100.0 and t.read_mana() == 100.0)
sl = struct.unpack("<Q", g.read(BLOCK + d2r.U_STATS, 8))[0]
arr = struct.unpack("<Q", g.read(sl + d2r.SL_FULL, 8))[0]
g.put("<i", arr + 4 * 8 + 4, fp(10))     # sorted ids 0,1,2,3,6: life is #4
t._cache_at = 0
check("telemetry tracks damage (10/41 -> 24.4%)", t.read_hp() == 24.4,
      str(t.read_hp()))
check("level and unspent points from memory",
      t.level() == 2 and t.unspent() == (0, 0))


class Orb:
    def read_hp(self): return 30.0
    def read_mana(self): return 50.0
    def read_merc(self): return 77.0


hy = HybridTelemetry(Orb(), t)
check("hybrid uses memory for life", hy.read_hp() == 24.4)
check("merc stays on the screen reader (not mapped in memory yet)",
      hy.read_merc() == 77.0)
check("status says memory", hy.status().startswith("memory"))
for _ in range(50):                      # orb 30%, memory 24.4%: safe side
    hy._next_cross_check = 0.0
    hy.read_hp()
check("memory reading LOWER than the orb never demotes it",
      not hy.state.demoted and hy.state.disagreements == 0)

cfg = BotConfig()
cfg.apply_resolution(1920, 1080)
tg = D2RTargets(cfg, r).scan()
check("targeting: the Fallen, on screen, aimed at the body",
      len(tg) == 1 and tg[0].source == "memory" and tg[0].type_id == 19
      and tg[0].y < r.world_to_screen(5420, 4050, px, py)[1],
      str([(x.x, x.y, x.type_id) for x in tg]))

# The remote 'units' command with a marked screenshot: the live capture is a
# strided BGRA->BGR view, which made cv2.circle throw on the user's machine.
import tempfile                                                  # noqa: E402
import numpy as np                                               # noqa: E402
from bot.remote import RemoteChannel                             # noqa: E402


class StridedCapture:
    def grab(self, roi):
        bgra = np.zeros((roi.height, roi.width, 4), np.uint8)
        return bgra[:, :, :3]                      # non-contiguous, like mss


class Eng:
    pass


eng = Eng()
eng.cfg, eng.capture, eng.d2r = cfg, StridedCapture(), r
eng.state = type("S", (), {"name": "IDLE"})()
tmpd = tempfile.mkdtemp()
ch = RemoteChannel(eng, tmpd)
out = ch.c_units({"screenshot": True}, "t1")
check("remote units snapshot draws on the live (strided) capture",
      os.path.exists(out.get("image", "")) and out["player"]["level"] == 2,
      str({k: v for k, v in out.items() if k != "units"})[:200])
check("snapshot marks the hostile Fallen",
      any(u["cls"] == 19 and u["hostile"] for u in out["units"]))

# ----------------------------------------------------------------------
# First live fight (02:50): what went wrong, replayed
# ----------------------------------------------------------------------
from bot.memory.d2r_targets import clamp_to_view, seek_point   # noqa: E402
from bot import input_controller as ic                         # noqa: E402

# Skill list exactly as read from the game: default skills, scroll/book
# skills, and Fire Bolt (36). No Teleport, no Frozen Armor.
def add_skills(game, player_addr, ids):
    skills = game.alloc(0x20)
    game.put("<Q", player_addr + d2r.U_SKILLS, skills)
    prev = None
    for sid in ids:
        txt = game.alloc(0x2EC)
        game.put("<H", txt, sid)
        node = game.alloc(0x50)
        game.put("<Q", node + d2r.SKN_TXT, txt)
        if prev is None:
            game.put("<Q", skills + d2r.SK_FIRST, node)
        else:
            game.put("<Q", prev + d2r.SKN_NEXT, node)
        prev = node

add_skills(g, BLOCK, [0, 2, 1, 217, 218, 219, 220, 3, 36])
check("skill list read from memory", r.skills() == {0, 1, 2, 3, 36, 217,
                                                     218, 219, 220},
      str(r.skills()))
check("knows there is no Teleport and no Frozen Armor yet",
      r.has_skill("teleport") is False and r.has_skill("frozen_armor") is False
      and r.has_skill("fire_bolt") is True)


class RecDI:
    def __init__(self):
        self.ev = []
    def press(self, k): self.ev.append(("press", k))
    def keyDown(self, k): self.ev.append(("down", k))
    def keyUp(self, k): self.ev.append(("up", k))
    def moveTo(self, x, y): self.ev.append(("move", x, y))
    def click(self, button="left"): self.ev.append(("click", button))
    def mouseUp(self, **k): pass


rec = RecDI()
ic.pydirectinput, ic._HAS_INPUT = rec, True
ic.physically_down = lambda m: False
icfg = BotConfig(); icfg.dry_run = False
ctrl = ic.InputController(icfg)
ctrl.can_teleport = lambda: r.has_skill("teleport")
ctrl.cast_at(icfg.keys.teleport, 700, 300, settle=0)
check("no Teleport: a 'teleport' becomes a walk-click, not F4 + right-click",
      ("click", "left") in rec.ev and ("press", icfg.keys.teleport) not in rec.ev
      and ("click", "right") not in rec.ev, str(rec.ev))
rec.ev.clear()
ctrl.can_teleport = lambda: None          # unknown: old behaviour
ctrl.cast_at(icfg.keys.teleport, 700, 300, settle=0)
check("unknown skill list keeps the old teleport behaviour",
      ("press", icfg.keys.teleport) in rec.ev)

from bot.combat import SorceressCombat                        # noqa: E402
rec.ev.clear()
cmb = SorceressCombat(icfg, ctrl, None)
cmb.skill_known = r.has_skill
import time as _t                                              # noqa: E402
_t_sleep, _t.sleep = _t.sleep, (lambda s: None)
try:
    cmb.maintain_buffs(force=True)
finally:
    _t.sleep = _t_sleep
check("unlearned Frozen Armor is not cast (it fired Fire Bolt at the feet)",
      ("press", icfg.keys.frozen_armor) not in rec.ev, str(rec.ev[:6]))

# The real positions from the fight: player (5431.5,4145.5), Fallen pack
# 30-40 tiles south, just below the screen.
g4 = FakeGame()
g4.unit(0, 0, 1, 1, 5, 5431, 4145, SIDE, PLAYER_STATS)
g4.unit(10, 1, 19, 11, 1, 5453, 4175, SIDE, FALLEN)       # ~37 tiles
g4.unit(11, 1, 19, 12, 1, 5462, 4158, SIDE, FALLEN)       # ~33 tiles
g4.unit(12, 1, 19, 13, 1, 5445, 4158, SIDE, FALLEN)       # ~19 tiles
r4 = D2RReader(g4, MB)
targets = D2RTargets(cfg, r4).scan()
on = [(t.x, t.y) for t in targets]
check("off-screen Fallen within 30 tiles are aimed at via the screen edge",
      len(targets) >= 1 and all(40 <= x <= 1880 and 40 <= y <= 821
                                for x, y in on), str(on))
check("aim points DOWN-RIGHT toward the pack, not somewhere random",
      all(x > cfg.player_center_x and y > cfg.player_center_y for x, y in on),
      str(on))
check("monsters beyond 30 tiles off-screen are not shot at",
      not any(t.unit_id == 11 for t in targets),
      str([t.unit_id for t in targets]))
sp = seek_point(cfg, r4)
check("explore walks toward the nearest monster (down-right)",
      sp is not None and sp[0] > cfg.player_center_x
      and sp[1] > cfg.player_center_y, str(sp))
check("clamp keeps an inside point unchanged",
      clamp_to_view(960, 500, 1000, 600, 40, 40, 1880, 820) == (1000, 600,
                                                                 False))

# ----------------------------------------------------------------------
# Second live fight (03:01): out of mana, then a pointless element switch
# ----------------------------------------------------------------------
from bot.targeting import Target                               # noqa: E402


class OneTarget:
    confidence_floor = 1.0                # memory: exact
    active = None

    def __init__(self, x, y):
        self.t = Target(x=x, y=y, kind="monster", confidence=1.0,
                        source="memory", distance_px=300.0)

    def scan(self):
        return [self.t]


rec.ev.clear()
mcfg = BotConfig(); mcfg.dry_run = False
mcfg.apply_resolution(1920, 1080)
mctrl = ic.InputController(mcfg)
mana = [2]
cmb2 = SorceressCombat(mcfg, mctrl, None, targeting=OneTarget(1171, 732))
cmb2.mana_now = lambda: mana[0]
cmb2.skill_known = lambda s: False
cmb2.begin_engagement()
_t_sleep, _t.sleep = _t.sleep, (lambda s: None)
try:
    cmb2.tick()
    melee = list(rec.ev)
    check("mana below one cast (2 < 3): left-click the monster, no spell",
          ("click", "left") in melee and ("click", "right") not in melee
          and ("press", mcfg.keys.primary_aoe) not in melee, str(melee))
    rec.ev.clear(); mana[0] = 6
    cmb2.tick()
    check("still meleeing until mana covers a few casts (hysteresis)",
          ("click", "left") in rec.ev and ("click", "right") not in rec.ev)
    rec.ev.clear(); mana[0] = 20
    cmb2.tick()
    check("mana refilled: back to Fire Bolt",
          ("press", mcfg.keys.primary_aoe) in rec.ev
          and ("click", "right") in rec.ev, str(rec.ev))
    # 12+ s on exact targets must not flip to the secondary key
    cmb2.engage.started -= 30
    rec.ev.clear(); mana[0] = 30
    cmb2.tick()
    check("exact targets: a slow kill does not switch to the secondary key",
          ("press", mcfg.keys.secondary_aoe) not in rec.ev
          and not cmb2.engage.using_secondary, str(rec.ev))
finally:
    _t.sleep = _t_sleep

# Player not in slot 0 (different allocation order)
g2 = FakeGame()
g2.unit(5, 0, 1, 1, 5, 5000, 5000, SIDE, PLAYER_STATS)
r2 = D2RReader(g2, MB)
check("player found by scanning when not in slot 0",
      r2.player() is not None and r2.player().addr == BLOCK + 5 * 0x1C0)

# Patched game: allocator header moved
g3 = FakeGame()
g3.put("<I", MB + d2r.POOL_RVA + d2r.POOL_ELEM_SIZE, 0x1D0)
r3 = D2RReader(g3, MB)
check("a changed allocator layout fails closed",
      not r3.validate() and "build changed" in r3.last_error, r3.last_error)

# Base and full lists disagree on current life (live, 2026-11-15): lower wins
g5 = FakeGame()
g5.unit(0, 0, 1, 1, 5, 5000, 5000, SIDE,
        base_stats={**PLAYER_STATS, 6: fp(10)},
        full_stats={**PLAYER_STATS, 6: fp(30)})
r5 = D2RReader(g5, MB)
p5 = r5.player()
check("current life: the lower of base/full is used (10, not 30)",
      p5 is not None and p5.stats[6] == 10 and r5.vital_split[1:3] == (10, 30),
      str(p5 and p5.stats.get(6)))

# Objects, items and warps: static path (+0x10 x, +0x14 y, room at +0)
g4 = FakeGame()
g4.unit(0, 0, 1, 1, 5, 5395, 4007, SIDE, PLAYER_STATS)


def static_unit(g, slot, utype, cls, uid, x, y, room=0x1F687712670):
    addr = BLOCK + slot * 0x1C0
    g.put("<IIII", addr, utype, cls, uid, 0)
    g.put("<Q", addr + d2r.U_SIDE, SIDE)
    path = g.alloc(0x40)
    g.put("<Q", path + d2r.SP_ROOM, room)
    g.put("<II", path + d2r.SP_X, x, y)
    g.put("<Q", addr + d2r.U_PATH, path)


static_unit(g4, 329, 2, 119, 87, 0x1517, 0xFAE)          # the real waypoint
static_unit(g4, 328, 2, 267, 76, 0x151E, 0xFCC)          # the real stash
static_unit(g4, 138, 4, 328, 24, 7, 0, room=0)           # carried item
static_unit(g4, 200, 4, 543, 40, 5420, 4060)             # item on the ground
static_unit(g4, 201, 5, 7, 41, 5600, 4300)               # a warp
r4 = D2RReader(g4, MB)
objs = {u.cls: (u.x, u.y) for u in r4.objects()}
check("waypoint read at its real position (5399,4014)",
      objs.get(119) == (5399.0, 4014.0), str(objs))
check("stash read at its real position (5406,4044)",
      objs.get(267) == (5406.0, 4044.0), str(objs))
gi = [(u.cls, u.x, u.y) for u in r4.ground_items()]
check("only the item on the ground is a ground item (carried one excluded)",
      gi == [(543, 5420.0, 4060.0)], str(gi))
check("warps (unit type 5) are listed with positions",
      [(u.cls, u.x) for u in r4.warps()] == [(7, 5600.0)])


# ---- skill names, classes and hard points (layout verified 2026-11-15) ----
g5 = FakeGame()
p5 = g5.unit(0, 0, 1, 1, 5, 5413, 4043, SIDE, {**PLAYER_STATS, 12: 7})
pdata = g5.alloc(0x40)
g5.put("<16s", pdata, b"Masim")
g5.put("<Q", p5 + d2r.U_DATA, pdata)
sk5 = g5.alloc(0x20)
g5.put("<Q", p5 + d2r.U_SKILLS, sk5)
prev = None
for sid, name, cls, hard, qty in ((0, b"Attack", 255, 1, 0),
                                  (220, b"Book of Townportal", 255, 1, 5),
                                  (36, b"Fire Bolt", 1, 6, 0),
                                  (42, b"Static Field", 1, 1, 0),
                                  (54, b"Teleport", 1, 0, 0)):   # Enigma
    txt = g5.alloc(0x2EC)
    g5.put("<H", txt, sid)
    g5.put(f"<{len(name)}s", txt + d2r.STX_NAME, name)
    g5.put("<B", txt + d2r.STX_CLASS, cls)
    node = g5.alloc(0x50)
    g5.put("<Q", node + d2r.SKN_TXT, txt)
    g5.put("<II", node + d2r.SKN_HARD, hard, 0)
    g5.put("<I", node + d2r.SKN_QTY, qty)
    g5.put("<Q", (sk5 + d2r.SK_FIRST) if prev is None
           else (prev + d2r.SKN_NEXT), node)
    prev = node
r5 = D2RReader(g5, MB)
info = {s["id"]: (s["name"], s["cls"], s["hard"], s["qty"])
        for s in (r5.skill_info() or [])}
check("skill names/classes/hard points read",
      info.get(36) == ("Fire Bolt", 1, 6, 0)
      and info.get(42) == ("Static Field", 1, 1, 0)
      and info.get(220) == ("Book of Townportal", 255, 1, 5)
      and info.get(54) == ("Teleport", 1, 0, 0), str(info))
check("player name read from PlayerData", r5.player_name() == "Masim",
      r5.player_name())
from bot.build_id import identify  # noqa: E402
prof = identify(r5.player().cls, 7, r5.skill_info(), r5.player().stats,
                r5.player_name())
check("identified: level 7 Fire Bolt sorceress, 1 quest point",
      prof.build == "fire_bolt" and prof.class_name == "Sorceress"
      and prof.quest_points == 1 and "Teleport" in prof.movement,
      "; ".join(prof.summary()))

# ----------------------------------------------------------------------
# Live client-copy units (U_SIDE == 0) + MonStatsTxt + multi-block + Room1
# ----------------------------------------------------------------------
g6 = FakeGame()
room1 = g6.alloc(0xC0)
g6.put("<Q", room1 + d2r.R1_ACT, SIDE)
p6 = g6.unit(0, 0, 1, 1, 5, 5334, 5810, SIDE, PLAYER_STATS)
g6.put("<Q", g6.u64(p6 + d2r.U_PATH) + d2r.P_ROOM1, room1)


def attach_monstats(game, uaddr, cls, flags, ai):
    ms = game.alloc(0x80)
    game.put("<H", ms, cls)
    game.put("<I", ms + d2r.MST_FLAGS, flags)
    game.put("<H", ms + d2r.MST_AI, ai)
    md = game.alloc(0x40)
    game.put("<Q", md, ms)
    game.put("<Q", uaddr + d2r.U_DATA, md)


def client_monster(game, slot, cls, uid, x, y, stats, flags=0x12018001, ai=0x13,
                   back_ok=True, with_room=True):
    u = game.unit(slot, d2r.UNIT_MONSTER, cls, uid, 1, x, y, 0, stats)
    upath = game.u64(u + d2r.U_PATH)
    game.put("<Q", upath + d2r.P_ROOM1, room1 if with_room else 0)
    game.put("<Q", upath + d2r.P_UNIT, u if back_ok else 0)
    attach_monstats(game, u, cls, flags, ai)
    return u


# Quill Rat (hostile, client-side side==0)
client_monster(g6, 10, 63, 501, 5342, 5814, FALLEN, flags=0x12018001, ai=0x13)
# Chicken (ambient critter in town, side==0, NO stat 172!)
client_monster(g6, 11, 149, 502, 5330, 5805, {6: fp(128), 7: fp(128), 67: 75},
               flags=0x82010402, ai=0x0)
# Act 2 town NPC (not in FRIENDLY_MON_CLASSES, NO stat 172, side==0!)
client_monster(g6, 12, 178, 503, 5336, 5808, {6: fp(128), 7: fp(128), 67: 75},
               flags=0x83010703, ai=0x4)
# Stale slot with side==0 and P_UNIT==0
client_monster(g6, 13, 19, 504, 5340, 5812, FALLEN, back_ok=False)
# Mercenary with side==0 and P_ROOM1/P_UNIT valid
client_monster(g6, 14, 271, 505, 5335, 5811, {0: 35, 6: fp(50), 7: fp(50)},
               flags=0x02018001, ai=0x4)

r6 = D2RReader(g6, MB)
hs6 = r6.hostiles()
check("side==0 live hostile Quill Rat is detected; Chicken, Act2 NPC, stale, merc excluded",
      [(u.cls, u.id) for u in hs6] == [(63, 501)],
      str([(u.cls, u.id, u.hostile) for u in r6.units()]))
tg6 = D2RTargets(cfg, r6).scan()
check("D2RTargets scans the live side==0 Quill Rat",
      len(tg6) == 1 and tg6[0].unit_id == 501 and tg6[0].type_id == 63,
      str(tg6))
m6 = r6.merc()
check("merc() finds side==0 live mercenary via DynamicPath",
      m6 is not None and m6.cls == 271 and m6.id == 505, str(m6))

# Room1 unit-list supplement (hostile Zombie chained off Room1 +0xA8 -> +0x160)
zaddr = g6.alloc(d2r.UNIT_SIZE)
g6.put("<IIII", zaddr, d2r.UNIT_MONSTER, 5, 701, 1)
zpath = g6.alloc(0x50)
g6.put("<HHHH", zpath, 0x8000, 5345, 0x8000, 5815)
g6.put("<Q", zpath + d2r.P_ROOM1, room1)
g6.put("<Q", zpath + d2r.P_UNIT, zaddr)
g6.put("<Q", zaddr + d2r.U_PATH, zpath)
zsl = g6.alloc(0x100)
g6.put("<Q", zaddr + d2r.U_STATS, zsl)
g6.put("<II", zsl + d2r.SL_OWNER_TYPE, d2r.UNIT_MONSTER, 701)
g6.put("<Q", zsl + d2r.SL_OWNER, zaddr)
zarr = g6.alloc(32)
for i, (sid, val) in enumerate(sorted(FALLEN.items())):
    g6.put("<HHi", zarr + i * 8, 0, sid, val)
g6.put("<Q", zsl + d2r.SL_FULL, zarr)
g6.put("<I", zsl + d2r.SL_FULL_N, len(FALLEN))
attach_monstats(g6, zaddr, 5, 0x02418803, 0x9)
near_arr = g6.alloc(16)
g6.put("<Q", near_arr, room1)
g6.put("<Q", room1 + d2r.R1_NEAR, near_arr)
g6.put("<I", room1 + d2r.R1_NNEAR, 1)
g6.put("<Q", room1 + d2r.R1_UNIT_FIRST, zaddr)
hs6_room = r6.hostiles()
check("Room1 supplement detects hostile Zombie chained via R1_UNIT_FIRST",
      sorted(u.id for u in hs6_room) == [501, 701],
      str([u.id for u in hs6_room]))

# Multi-block pool allocator (POOL_LIST1 -> block0 trailer -> block2 trailer)
gm = FakeGame()
BLOCK_BYTES = d2r.UNIT_SIZE * d2r.SLOTS
BLOCK2 = 0x239B2200000
gm.mem[BLOCK] = bytearray(BLOCK_BYTES + 0x40)
gm.mem[BLOCK2] = bytearray(BLOCK_BYTES + 0x40)
gm.put("<I", MB + d2r.POOL_RVA + d2r.POOL_ELEM_SIZE, d2r.UNIT_SIZE)
gm.put("<I", MB + d2r.POOL_RVA + d2r.POOL_PER_BLOCK, d2r.SLOTS)
gm.put("<Q", MB + d2r.POOL_RVA + d2r.POOL_BLOCK_BASE, BLOCK)
sentinel1 = MB + d2r.POOL_RVA + d2r.POOL_LIST1
tr0 = BLOCK + BLOCK_BYTES
tr2 = BLOCK2 + BLOCK_BYTES
gm.put("<Q", sentinel1, tr0)
gm.put("<Q", tr0 + d2r.TR_NEXT, tr2)
gm.put("<II", tr0 + d2r.TR_SIZE, BLOCK_BYTES, d2r.UNIT_SIZE)
gm.put("<Q", tr0 + d2r.TR_BASE, BLOCK)
gm.put("<Q", tr2 + d2r.TR_NEXT, sentinel1)
gm.put("<II", tr2 + d2r.TR_SIZE, BLOCK_BYTES, d2r.UNIT_SIZE)
gm.put("<Q", tr2 + d2r.TR_BASE, BLOCK2)
gm.unit(0, 0, 1, 1, 5, 5400, 4050, SIDE, PLAYER_STATS)
# Write a hostile Fallen into BLOCK2 slot 10
f2 = BLOCK2 + 10 * d2r.UNIT_SIZE
gm.put("<IIII", f2, d2r.UNIT_MONSTER, 19, 601, 2)
gm.put("<Q", f2 + d2r.U_SIDE, SIDE)
f2_path = gm.alloc(0x50)
gm.put("<HHHH", f2_path, 0x8000, 5405, 0x8000, 4052)
gm.put("<Q", f2 + d2r.U_PATH, f2_path)
f2_sl = gm.alloc(0x100)
gm.put("<Q", f2 + d2r.U_STATS, f2_sl)
gm.put("<Q", f2_sl + d2r.SL_OWNER, f2)
f2_arr = gm.alloc(32)
for i, (sid, val) in enumerate(sorted(FALLEN.items())):
    gm.put("<HHi", f2_arr + i * 8, 0, sid, val)
gm.put("<Q", f2_sl + d2r.SL_FULL, f2_arr)
gm.put("<I", f2_sl + d2r.SL_FULL_N, len(FALLEN))
rm = D2RReader(gm, MB)
check("multi-block allocator finds hostile Fallen in block2",
      [u.id for u in rm.hostiles()] == [601],
      str([u.id for u in rm.hostiles()]))

# ----------------------------------------------------------------------
# Another level's monsters, loaded with the rooms across an entrance
# (2026-12-20: casts for minutes at a monster that was never there)
# ----------------------------------------------------------------------
from bot.memory import d2r_map                              # noqa: E402

g7 = FakeGame()
p7 = g7.unit(0, 0, 1, 1, 5, 5490, 4055, SIDE, PLAYER_STATS)
# her path -> Room1 -> Room2 -> Level: the rectangle the map reader walks
# (tiles 1080,800 24x12 -> world 5400,4000 120x60: the player stands near
# its south edge, an entrance in front of her)
room1 = g7.alloc(0xC0)
room2 = g7.alloc(0x100)
level = g7.alloc(0x200)
p7_path = struct.unpack("<Q", g7.read(p7 + d2r.U_PATH, 8))[0]
g7.put("<Q", p7_path + d2r_map.PATH_ROOM1, room1)
g7.put("<Q", room1 + d2r_map.R1_ROOM2, room2)
g7.put("<Q", room2 + d2r_map.R2_LEVEL, level)
g7.put("<I", level + d2r_map.LV_NO, 1)                # Rogue Encampment
g7.put("<IIII", level + d2r_map.LV_TILES, 1080, 800, 24, 12)
g7.unit(10, 1, 19, 60, 1, 5495, 4058, SIDE, FALLEN)   # this level: 9 away
g7.unit(11, 1, 19, 61, 1, 5500, 4075, SIDE, FALLEN)   # the level beyond the
                                                       # entrance: 22 away,
                                                       # inside cast range
r7 = D2RReader(g7, MB)
check("a monster from another level, well within cast range, is not a target",
      [u.id for u in r7.hostiles()] == [60],
      str([(u.id, u.x, u.y) for u in r7.hostiles()]))
tg7 = D2RTargets(cfg, r7).scan()
check("targeting leaves the foreign-level monster out",
      [t.unit_id for t in tg7] == [60], str([t.unit_id for t in tg7]))
check("the local monster beside her is still a target",
      any(u.id == 60 for u in r7.hostiles(max_dist=60.0)))

# no level rectangle readable (the Room2 chain broken): fail open, the
# old behaviour, so a layout change never blinds the bot
g7.put("<Q", room1 + d2r_map.R1_ROOM2, 0)
r7.__dict__.pop("_lvl_rect_cache", None)
check("no level rectangle readable: fail open (both monsters seen)",
      sorted(u.id for u in r7.hostiles()) == [60, 61],
      str([(u.id, u.x, u.y) for u in r7.hostiles()]))
r7.__dict__.pop("_lvl_rect_cache", None)
g7.put("<Q", room1 + d2r_map.R1_ROOM2, room2)
check("the rectangle read again after the chain is back: filtered once more",
      [u.id for u in r7.hostiles()] == [60])

print()
print("ALL PASS" if not FAILS else f"{len(FAILS)} FAILED")
sys.exit(1 if FAILS else 0)
