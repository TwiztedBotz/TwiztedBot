"""
Area, level layout, collision and the memory navigator.

Part 1 replays the real structures dumped from the user's game on
2026-11-15 (tests/data/2026-11-15_town_map.npz): the Rogue Encampment and
Blood Moor Level structs, their Room2 lists, and the collision maps of the
nine rooms loaded around the player, who was pinned against the palisade
next to Charsi's forge.

Part 2 drives the navigator through a synthetic camp -> gate -> wilderness
map with a fake game that moves the player where it clicks.
"""

import math
import os
import struct
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from bot.config import BotConfig                               # noqa: E402
from bot.memory import d2r                                      # noqa: E402
from bot.memory import d2r_map as dm                            # noqa: E402
from bot.memory.d2r import D2RReader                            # noqa: E402
from bot.memory.d2r_map import LocalMap, MapReader, RoomRect    # noqa: E402
from bot.memory.d2r_nav import (MemNavigator, backtrack,        # noqa: E402
                                distance_field, erode)
from bot.memory.process import (MemoryReadError, Module,        # noqa: E402
                                ProcessHandle, Region)

FAILS = []


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if detail else ""))
    if not cond:
        FAILS.append(name)


# ---------------------------------------------------------------------------
# Part 1: real dumps
# ---------------------------------------------------------------------------

MB = 0x7FF702900000
BLOCK = 0x239B210BBF0
HEAP = 0x23800000000
SIDE = 0x23888DE6060
PLAYER_ROOM1 = 0x1F687712670


class DumpGame(ProcessHandle):
    def __init__(self, fixture):
        self.pid, self.name, self._handle = 1, "D2R.exe", 1
        self._modules = {"d2r.exe": Module("D2R.exe", MB, 0x279C000, "")}
        self.mem = {}
        self.mem[MB + 0x1E15000] = bytearray(0x1000)
        self.mem[BLOCK] = bytearray(0x1C0 * 1024)
        self.mem[HEAP] = bytearray(0x40000)
        self._heap_next = HEAP
        pool = MB + d2r.POOL_RVA
        self.put("<I", pool + d2r.POOL_ELEM_SIZE, 0x1C0)
        self.put("<I", pool + d2r.POOL_PER_BLOCK, 1024)
        self.put("<Q", pool + d2r.POOL_BLOCK_BASE, BLOCK)
        z = np.load(fixture)
        for key in z.files:
            if key.endswith("_addr"):
                name = key[:-5]
                addr = int(z[key][0])
                self.mem[addr] = bytearray(z[name + "_bytes"].tobytes())
        self.rooms = [tuple(int(v) for v in row) for row in z["rooms"]]

    def _find(self, a):
        for base, buf in self.mem.items():
            if base <= a < base + len(buf):
                return buf, a - base
        raise MemoryReadError(f"unmapped {a:#x}")

    def read(self, a, n):
        buf, off = self._find(a)
        if off + n > len(buf):
            raise MemoryReadError(f"short {a:#x}+{n}")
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


fixture = os.path.join(HERE, "data", "2026-11-15_town_map.npz")
g = DumpGame(fixture)
# Room1 structs (only the fields the reader uses), with the real pointers.
near = g.alloc(8 * len(g.rooms))
for i, (r1, r2, coll, x, y, w, h) in enumerate(g.rooms):
    g.mem[r1] = bytearray(0xC0)        # real Room1s sit 0xC0 apart
    g.put("<Q", r1 + dm.R1_ROOM2, r2)
    g.put("<Q", r1 + dm.R1_COLL, coll)
    g.put("<Q", r1 + dm.R1_NEAR, near)
    g.put("<I", r1 + dm.R1_NNEAR, len(g.rooms))
    g.put("<4I", r1 + dm.R1_RECT, x, y, w, h)
    g.put("<Q", near + 8 * i, r1)
# Player unit: path -> room1 (where it stood when the dump was taken)
addr = BLOCK
g.put("<IIII", addr, 0, 1, 1, 1)
g.put("<Q", addr + d2r.U_SIDE, SIDE)
path = g.alloc(0x50)
g.put("<HHHH", path, 0xCCCC, 5358, 0x8000, 4007)
g.put("<Q", path + dm.PATH_ROOM1, PLAYER_ROOM1)
g.put("<Q", addr + d2r.U_PATH, path)
sl = g.alloc(0x100)
g.put("<Q", addr + d2r.U_STATS, sl)
g.put("<Q", sl + d2r.SL_OWNER, addr)
arr = g.alloc(64)
for i, (sid, val) in enumerate([(6, 39 << 8), (7, 41 << 8), (8, 37 << 8),
                                (12, 2)]):
    g.put("<HHi", arr + i * 8, 0, sid, val)
g.put("<Q", sl + d2r.SL_BASE, arr)
g.put("<I", sl + d2r.SL_BASE_N, 4)

r = D2RReader(g, MB)
maps = MapReader(r)
check("player found", r.player() is not None)
check("area is 1 (Rogue Encampment) -- what the screen said",
      maps.area() == 1 and dm.level_name(maps.area()) == "Rogue Encampment",
      str(maps.area()))
check("in town", maps.in_town() is True)
lv = maps.levels()
check("level list reaches Blood Moor (2) from the camp",
      1 in lv and 2 in lv, str(sorted(lv)))
town_rooms = maps.level_rooms(lv[1])
bm_rooms = maps.level_rooms(lv[2])
check("camp has 35 rooms (7x5 of 8x8 tiles)", len(town_rooms) == 35,
      str(len(town_rooms)))
check("Blood Moor has 84 rooms (7x12)", len(bm_rooms) == 84,
      str(len(bm_rooms)))
check("camp spans x 5280..5560, y 3920..4120",
      min(x.x for x in town_rooms) == 5280
      and max(x.x + x.w for x in town_rooms) == 5560
      and min(x.y for x in town_rooms) == 3920
      and max(x.y + x.h for x in town_rooms) == 4120)
check("Blood Moor lies directly south of the camp",
      min(x.y for x in bm_rooms) == 4120)
check("level rect from the Level struct",
      maps.level_rect(lv[2]) == (5280, 4120, 280, 480),
      str(maps.level_rect(lv[2])))
m = maps.local_map()
check("local map covers the nine loaded rooms (120x120)",
      m is not None and m.w == 120 and m.h == 120 and m.x0 == 5320
      and m.y0 == 3960, m and f"{m.x0},{m.y0} {m.w}x{m.h}")
check("every loaded room is camp (level 1)",
      m is not None and set(np.unique(m.level).tolist()) == {1})
frac = float(m.walk.mean())
check("collision: about 40% walkable (palisade/forge block the rest)",
      0.3 < frac < 0.5, f"{frac:.2f}")
start = m.cell(5358.8, 4007.5)
check("player stands on a walkable cell", m.walk[start[1], start[0]])
# The palisade is the blocked band up and right of the player in the
# screenshot. Blocked cells must not be inside the computed path.
dist = distance_field(erode(m.walk), start)
check("the player's open area is reachable (>1000 cells)",
      (dist >= 0).sum() > 1000, str(int((dist >= 0).sum())))
far = np.unravel_index(int(np.argmax(dist)), dist.shape)
pth = backtrack(dist, (int(far[1]), int(far[0])))
check("a path to the farthest reachable cell never touches a wall",
      len(pth) > 10 and all(m.walk[y, x] for x, y in pth), str(len(pth)))


class Clicks:
    def __init__(self):
        self.clicks, self.casts = [], []

    def click(self, x, y, button="left"):
        self.clicks.append((x, y))

    def cast_at(self, key, x, y, settle=None):
        self.casts.append((key, x, y))


cfg = BotConfig()
cfg.apply_resolution(1920, 1080)
inp = Clicks()
nav = MemNavigator(cfg, r, inp, maps=maps, sleep=lambda s: None)
res = nav.explore_step()
check("in town, explore heads for the exit level (a click, not a teleport)",
      len(inp.clicks) == 1 and not inp.casts, f"{res} {inp.clicks}")
cw = nav.last_click
cell = m.cell(*cw) if cw else None
check("the click lands on a walkable cell of the camp",
      cell is not None and m.walk[cell[1], cell[0]], str(cw))
check("and it heads south toward Blood Moor (y grows)",
      nav.last_goal is not None and nav.last_goal[1] > 4120,
      str(nav.last_goal))

# ---------------------------------------------------------------------------
# Part 2: synthetic world, moving player
# ---------------------------------------------------------------------------

W, H = 400, 360
WALK = np.ones((H, W), dtype=bool)
LEVEL = np.where(np.arange(H)[:, None] < 120, 1, 2).repeat(W, axis=1).astype(np.int16)
WALK[118:122, :] = False                  # palisade along the border
WALK[118:122, 300:308] = True             # the gate, far east
WALK[200:204, 40:260] = False             # a cliff inside Blood Moor
WALK[:, :2] = WALK[:, -2:] = False
WALK[:2, :] = WALK[-2:, :] = False


class World:
    def __init__(self):
        self.px, self.py = 40.5, 40.5
        self.hostiles = []
        self.npcs = []
        self.teleport = False
        self.frozen = False


world = World()


class P:
    def __init__(self, x, y):
        self.x, self.y = x, y
        self.addr = 1
        self.stats = {d2r.MANA: 120, d2r.MAXMANA: 160, d2r.LEVEL: 24}


class U:
    def __init__(self, x, y, hostile=True, cls=19):
        self.x, self.y, self.cls = x, y, cls
        self._h = hostile
        self.dead = False
        self.type = 1

    @property
    def hostile(self):
        return self._h


class SimReader(D2RReader):
    def __init__(self):
        super().__init__(None, 0)

    def player(self):
        return P(world.px, world.py)

    def hostiles(self, max_dist=60.0):
        return [u for u in world.hostiles
                if math.hypot(u.x - world.px, u.y - world.py) <= max_dist]

    def units(self, types=(1,), with_stats=True):
        return list(world.hostiles) + list(world.npcs)

    def has_skill(self, name):
        return world.teleport if name == "teleport" else False


ROOMS = {lvl: [RoomRect(1000 * lvl + i, lvl, x, y, 40, 40)
               for i, (x, y) in enumerate(
                   (x, y) for y in range(0, H, 40) for x in range(0, W, 40)
                   if (LEVEL[y, x] == lvl))]
         for lvl in (1, 2)}


class SimMaps:
    last_error = ""

    def reset(self):
        pass

    def game_key(self):
        return None

    def area(self):
        return int(LEVEL[int(world.py), int(world.px)])

    def in_town(self):
        return self.area() == 1

    def level_addr(self):
        return self.area()

    def level_rooms(self, addr):
        return ROOMS.get(addr, [])

    def levels(self):
        return {1: 1, 2: 2}

    def local_map(self):
        rx = int(world.px) // 40 * 40
        ry = int(world.py) // 40 * 40
        x0, y0 = max(0, rx - 40), max(0, ry - 40)
        x1, y1 = min(W, rx + 80), min(H, ry + 80)
        rooms = [rr for lvl in ROOMS.values() for rr in lvl
                 if x0 <= rr.x < x1 and y0 <= rr.y < y1]
        return LocalMap(x0, y0, WALK[y0:y1, x0:x1].copy(),
                        LEVEL[y0:y1, x0:x1].copy(), rooms)


sim_r = SimReader()


class SimInput:
    def __init__(self):
        self.clicks = 0
        self.casts = 0
        self.blocked_clicks = 0

    def _target(self, sx, sy):
        a = (sx - 960) / 28.5
        b = (sy - 530) / 14.25
        return world.px + (a + b) / 2, world.py + (b - a) / 2

    def click(self, sx, sy, button="left"):
        self.clicks += 1
        if world.frozen:
            return
        tx, ty = self._target(sx, sy)
        n = int(max(abs(tx - world.px), abs(ty - world.py)) * 2) + 1
        x, y = world.px, world.py
        for i in range(1, n + 1):
            nx = world.px + (tx - world.px) * i / n
            ny = world.py + (ty - world.py) * i / n
            if not WALK[int(ny), int(nx)]:
                self.blocked_clicks += 1
                break
            x, y = nx, ny
        world.px, world.py = x, y

    def cast_at(self, key, sx, sy, settle=None):
        self.casts += 1
        tx, ty = self._target(sx, sy)
        if WALK[int(ty), int(tx)]:
            world.px, world.py = tx, ty


sim_in = SimInput()
nav = MemNavigator(cfg, sim_r, sim_in, maps=SimMaps(), sleep=lambda s: None)

steps = 0
crossed = None
while steps < 200 and SimMaps().area() == 1:
    nav.explore_step()
    steps += 1
check("leaves the camp through the gate (not through the palisade)",
      SimMaps().area() == 2, f"{steps} steps, at {world.px:.0f},{world.py:.0f}")
check("came out at the gate", 296 <= world.px <= 312 or world.py > 122,
      f"{world.px:.0f},{world.py:.0f}")
check("never walked into a wall", sim_in.blocked_clicks <= steps // 4,
      f"{sim_in.blocked_clicks} blocked of {sim_in.clicks}")
check("no teleport in town", sim_in.casts == 0)
nav.area()                                # next step notices the crossing
check("the gate is remembered once crossed",
      (1, 2) in nav.exits and 290 <= nav.exits[(1, 2)][0] <= 315,
      str(nav.exits))

# Sweep Blood Moor: rooms get visited, nothing gets stuck for long.
seen, last = 0, None
for i in range(400):
    last = nav.explore_step()
    seen = max(seen, len(nav.visited.get(2, set())))
    if last.status not in ("moved", "blocked"):
        break
check("sweeps Blood Moor room by room (>=80% of rooms seen)",
      seen >= 0.8 * len(ROOMS[2]), f"{seen}/{len(ROOMS[2])} rooms, {i} steps")
check("a swept level with no next level reports 'cleared' and starts over",
      last.status == "cleared" and not nav.visited.get(2), str(last))
check("keeps out of town while sweeping", SimMaps().area() == 2)

# Monsters: goes to the nearest one.
world.px, world.py = 100.5, 250.5
world.hostiles = [U(150.5, 290.5)]
d0 = math.hypot(150 - world.px, 290 - world.py)
for _ in range(4):
    nav.explore_step()
d1 = math.hypot(150 - world.px, 290 - world.py)
check("walks toward a loaded monster", d1 < d0 - 15, f"{d0:.0f} -> {d1:.0f}")
world.hostiles = []

# Teleport outside town when learned.
world.teleport = True
c0 = sim_in.casts
nav.explore_step()
check("teleports outside town once Teleport is learned",
      sim_in.casts == c0 + 1)
world.teleport = False

# A wall between here and the goal, the way round far away: Teleport crosses
# it in one jump instead of walking to the door first (user, 2026-12-20).
wall = np.zeros_like(WALK)
wall[130:230, 156:162] = True
WALK &= ~wall
world.px, world.py = 150.5, 180.5
world.hostiles = []
world.teleport = True
c0, k0 = sim_in.casts, sim_in.clicks
res = nav.move_toward((170.5, 180.5), why="wall test")
check("a wall one jump wide is crossed by Teleport, not walked round",
      sim_in.casts == c0 + 1 and world.px > 162,
      f"{res.status} casts+{sim_in.casts - c0} clicks+{sim_in.clicks - k0} "
      f"at {world.px:.0f},{world.py:.0f}")
check("the jump landed near the goal, east of the wall",
      math.hypot(world.px - 170.5, world.py - 180.5) < 8,
      f"{world.px:.0f},{world.py:.0f}")
# without Teleport the same move walks the long way round: no cast, west
world.px, world.py = 150.5, 180.5
world.teleport = False
c1 = sim_in.casts
nav.move_toward((170.5, 180.5), why="wall test")
check("without Teleport the way round is walked, not jumped",
      sim_in.casts == c1 and world.px < 162,
      f"casts+{sim_in.casts - c1} at {world.px:.0f},{world.py:.0f}")
WALK |= wall

# Stuck: the game ignores the clicks -> side-steps, does not loop forever.
world.frozen = True
c0 = sim_in.clicks
results = [nav.explore_step().status for _ in range(6)]
world.frozen = False
check("no progress is reported as blocked", results.count("blocked") >= 5,
      str(results))
check("after 3 blocked clicks it tries a side-step",
      sim_in.clicks - c0 >= 7, str(sim_in.clicks - c0))

# Back in town (e.g. after a death): the remembered gate gets us out fast.
world.px, world.py = 40.5, 40.5
steps2 = 0
while steps2 < 200 and SimMaps().area() == 1:
    nav.explore_step()
    steps2 += 1
check("second exit from town uses the remembered gate (faster)",
      SimMaps().area() == 2 and steps2 < steps, f"{steps2} vs {steps} steps")

# New game: the remembered gate and swept rooms belong to the old map
nav.exits[(1, 2)] = (1.0, 2.0)
nav.visited[2] = {1, 2, 3}
nav._game = (111, 222)
SimMaps.game_key = lambda self: (333, 444)
nav.area()
check("a new game forgets the old gate and the swept rooms",
      not nav.exits and not nav.visited.get(2))
SimMaps.game_key = lambda self: None

# Town NPC clearance: never click on top of an NPC (that opens dialogue).
world.px, world.py = 40.5, 40.5
world.npcs = [U(52.5, 52.5, hostile=False, cls=154)]
nav2 = MemNavigator(cfg, sim_r, Clicks(), maps=SimMaps(),
                    sleep=lambda s: None)
nav2.explore_step()
lc = nav2.last_click
check("waypoints keep clear of town NPCs",
      lc is not None and math.hypot(lc[0] - 52.5, lc[1] - 52.5) >= 3.5,
      str(lc))

# ---------------------------------------------------------------------------
# Part 3: the route's EXPLORE step uses the navigator
# ---------------------------------------------------------------------------
from bot.memory.d2r_nav import NavResult                      # noqa: E402
from bot.quest_runner import Outcome, QuestRunner              # noqa: E402
from bot.routes import Kind, Step                              # noqa: E402


class FakeNav:
    def __init__(self, script):
        self.script = list(script)
        self.calls = 0

    def explore_step(self):
        self.calls += 1
        return self.script.pop(0) if self.script else NavResult("moved", True)


class FakeCombat:
    def __init__(self, threats_after):
        self.n = 0
        self.after = threats_after

    def scan_threats(self):
        self.n += 1
        return ["fallen"] if self.after is not None and self.n > self.after else []


class FakeIn:
    def yield_if_priority(self):
        return False


def runner(nav, combat):
    q = QuestRunner.__new__(QuestRunner)
    q.cfg, q.input, q.combat, q.mem_nav = cfg, FakeIn(), combat, nav
    q.should_stop = lambda: False
    q.templates = None
    return q


step = Step(Kind.EXPLORE, "wander", grid_goal=(60, 20), max_steps=4)
q = runner(FakeNav([]), FakeCombat(threats_after=3))
res = q._do_explore(step)
check("explore ends OK as soon as a monster is in range (CLEAR fights it)",
      res.outcome is Outcome.OK and "monsters in range" in res.detail
      and q.mem_nav.calls == 3, f"{res.detail} after {q.mem_nav.calls}")
q = runner(FakeNav([NavResult("cleared", detail="Blood Moor swept")]),
           FakeCombat(None))
res = q._do_explore(step)
check("a swept level ends the step", res.outcome is Outcome.OK
      and "swept" in res.detail, res.detail)
q = runner(FakeNav([NavResult("blocked")] * 20), FakeCombat(None))
res = q._do_explore(step)
check("12 blocked moves in a row end the step instead of spinning",
      res.outcome is Outcome.OK and q.mem_nav.calls == 12,
      f"{res.detail} {q.mem_nav.calls}")
q = runner(FakeNav([NavResult("no_map", detail="x")]), FakeCombat(None))
q.nav = type("N", (), {"teleport_step": lambda self, g: type(
    "H", (), {"reached": True})()})()
q.input.cast_at = lambda *a, **k: None
q.combat.begin_engagement = lambda: None
q.seek_target = None
q._locate = lambda t: None
cfg.timing.teleport_sec = lambda: 0.0
res = q._do_explore(step)
check("no map -> returns cleanly without falling back to screen explorer",
      res.outcome is Outcome.OK and "no_map" in res.detail, res.detail)

print()
print("ALL PASS" if not FAILS else f"{len(FAILS)} FAILED: {FAILS}")
sys.exit(1 if FAILS else 0)
