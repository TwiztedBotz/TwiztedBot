"""
D2R memory reader for the CURRENT game build -- every offset below was found
and verified on the user's machine on 2026-11-15 (patch 3.4, D2R.exe build
7f2b08c15c71555c), against the in-game character sheet, across a level-up
and across a full game restart. See docs/D2R_MEMORY_FINDINGS.md.

How it finds things
-------------------
D2R.exe + POOL_RVA is the allocator for unit structs. Its block base pointer
leads to 1024 slots of 0x1C0 bytes; players, monsters, objects and items all
live there and slots are reused. Single-player runs a game-logic side and a
display side in one process, so every unit exists TWICE. The qword at
unit+0x20 identifies the side; we only use units on the same side as the
player we start from.

What it does NOT do
-------------------
It never writes memory. It never "fixes" a bad read with a guess: anything
implausible returns None, and the callers fall back to the screen.
"""

from __future__ import annotations

import struct
import threading
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from ..logkit import get_logger
from .process import MemorySource

logger = get_logger("memory.d2r")

# ---- verified layout (build 7f2b08c15c71555c) ---------------------------
VERIFIED_BUILD = "7f2b08c15c71555c"
POOL_RVA = 0x1E15160
POOL_ELEM_SIZE = 0x28        # u32, must be 0x1C0
POOL_PER_BLOCK = 0x2C        # u32, must be 1024
POOL_BLOCK_BASE = 0x58       # ptr to the first block
POOL_LIST1, POOL_LIST2 = 0x38, 0x48
TR_NEXT, TR_SIZE, TR_ELEM, TR_BASE = 0x00, 0x18, 0x1C, 0x28

UNIT_SIZE = 0x1C0
SLOTS = 1024
U_TYPE, U_CLASS, U_ID, U_MODE = 0x00, 0x04, 0x08, 0x0C
U_DATA = 0x10                # player: name char[16] at +0; monster: MonsterData*
U_SIDE = 0x20                # pAct on player/objects; 0 on client-copy monsters/items
U_PATH = 0x38
U_STATS = 0x88
U_ROOM_NEXT = 0x160

U_SKILLS = 0x100             # -> Skills {first +0x00, left +0x08, right +0x10}
SK_FIRST, SK_LEFT, SK_RIGHT = 0x00, 0x08, 0x10
SKN_TXT, SKN_NEXT = 0x00, 0x08   # skill node: SkillTxt*, next node
# SkillTxt record starts with the u16 skill id (verified: Fire Bolt = 36)
# Verified live 2026-11-15 16:34 (level 7 sorceress, Fire Bolt 6 + Static
# Field 1 + Den of Evil point = 7):
#   node +0x38 u32  hard points (points spent; item/oskills read 0)
#   node +0x40 u32  quantity (tome charges: Book of TP 5)
#   SkillTxt is one 0x2EC-byte record per skills.txt row (ids 0..428):
#   +0x02 char[42] internal name ("Fire Bolt", "Fire Trauma" = Fire Blast)
#   +0x2C u8      character class (0 Ama .. 6 Ass, 7 Warlock, 0xFF none)
SKN_HARD, SKN_QTY = 0x38, 0x40
STX_NAME, STX_NAME_LEN, STX_CLASS = 0x02, 42, 0x2C

P_XFRAC, P_X, P_YFRAC, P_Y = 0x00, 0x02, 0x04, 0x06
P_ROOM1, P_UNIT = 0x20, 0x40
R1_NEAR, R1_NNEAR, R1_ACT, R1_UNIT_FIRST = 0x00, 0x40, 0x48, 0xA8

# MonStatsTxt (MonsterData +0x00 -> MonStatsTxt; guarded by u16 id == cls)
MST_FLAGS, MST_AI = 0x3C, 0x50
MST_NPC, MST_INTERACT, MST_IN_TOWN, MST_KILLABLE = 0x0100, 0x0200, 0x0400, 0x8000
MST_NON_HOSTILE_MASK = MST_NPC | MST_INTERACT | MST_IN_TOWN
FRIENDLY_MON_CLASSES = frozenset({
    146, 147, 148, 149, 150, 151, 152, 153, 154, 155, 157, 158, 159,
    289, 290, 291, 292, 351, 352, 353, 356, 357, 363, 364,
    417, 418, 419, 420, 421, 422, 423, 424, 425, 426, 427, 428,
})

SL_OWNER_TYPE, SL_OWNER_ID = 0x08, 0x0C
SL_BASE, SL_BASE_N = 0x30, 0x38
SL_OWNER = 0xE0
SL_FULL, SL_FULL_N = 0xE8, 0xF0
# The header holding all of the above, read at once (2026-12-14: memory
# reads were 42-47% of fights and exploring; a stat list took 6 reads of
# pointer/count/owner before its two arrays -- now 1).
SL_HEAD = SL_FULL_N + 8


def _ptr(v: int) -> Optional[int]:
    """As MemorySource.pointer: None for null or impossible user addresses."""
    return v if v and 0x10000 <= v <= 0x7FFFFFFFFFFF else None


def stat_list_head(src, statlist: int):
    """(owner, (base_arr, base_n), (full_arr, full_n)) of a stat list from
    one read of its header, or None when that read fails (callers then read
    field by field, as before)."""
    raw = src.read_or_none(statlist, SL_HEAD)
    if raw is None or len(raw) < SL_HEAD:
        return None
    q = lambda off: struct.unpack_from("<Q", raw, off)[0]       # noqa: E731
    d = lambda off: struct.unpack_from("<I", raw, off)[0]       # noqa: E731
    return (_ptr(q(SL_OWNER)), (_ptr(q(SL_BASE)), d(SL_BASE_N)),
            (_ptr(q(SL_FULL)), d(SL_FULL_N)))

# Stat ids (itemstatcost.txt)
STR, ENE, DEX, VIT, STATPTS, NEWSKILLS = 0, 1, 2, 3, 4, 5
LIFE, MAXLIFE, MANA, MAXMANA, STAMINA, MAXSTAMINA = 6, 7, 8, 9, 10, 11
STAT_STRENGTH = 0
LEVEL, EXPERIENCE, GOLD, GOLDBANK = 12, 13, 14, 15
BLOCK_PCT, MANA_REGEN, DEFENSE = 20, 27, 31
DAMAGE_REDUCED_FLAT, MAGIC_DAMAGE_REDUCTION, DAMAGE_REDUCED_PCT = 34, 35, 36
MAGIC_RESIST, MAX_MAGIC_RESIST = 37, 38
FIRE_RESIST, MAX_FIRE_RESIST = 39, 40
LIGHT_RESIST, MAX_LIGHT_RESIST = 41, 42
COLD_RESIST, MAX_COLD_RESIST = 43, 44
POISON_RESIST, MAX_POISON_RESIST = 45, 46
LIFE_LEECH, MANA_LEECH = 60, 62
VELOCITY_PCT, ATTACK_RATE_PCT, HP_REGEN = 67, 68, 74
GOLD_FIND, MAGIC_FIND, EXP_GAIN, LIFE_AFTER_KILL = 79, 80, 85, 86
LIGHT_RADIUS = 89
IAS, FRW, FHR, FBR, FCR = 93, 96, 99, 102, 105
ALL_SKILLS = 127
OPEN_WOUNDS, CRUSHING_BLOW, MANA_AFTER_KILL, DEADLY_STRIKE = 135, 136, 138, 141
FIRE_ABSORB_PCT, FIRE_ABSORB = 142, 143
LIGHT_ABSORB_PCT, LIGHT_ABSORB = 144, 145
MAGIC_ABSORB_PCT, MAGIC_ABSORB = 146, 147
COLD_ABSORB_PCT, COLD_ABSORB = 148, 149
CANNOT_BE_FROZEN = 153
ALIGNMENT = 172              # 0 hostile (not stored), 1 neutral, 2 friendly
FIRE_SKILL_DMG, LIGHT_SKILL_DMG, COLD_SKILL_DMG, POISON_SKILL_DMG = 329, 330, 331, 332
PIERCE_FIRE, PIERCE_LIGHT, PIERCE_COLD, PIERCE_POISON = 333, 334, 335, 336
FIXED_POINT = {LIFE, MAXLIFE, MANA, MAXMANA, STAMINA, MAXSTAMINA}

# Sorceress frame breakpoints (standard D2/D2R tables)
_SORC_FCR_BPS = ((0, 13), (9, 12), (20, 11), (37, 10), (63, 9), (105, 8), (200, 7))
_SORC_FHR_BPS = (
    (0, 15), (5, 14), (9, 13), (14, 12), (20, 11),
    (30, 10), (42, 9), (60, 8), (86, 7), (142, 6), (280, 5),
)
_SORC_FBR_BPS = ((0, 9), (7, 8), (15, 7), (27, 6), (48, 5), (86, 4))


def _bp_tier(val: int, table) -> Tuple[int, Optional[int]]:
    """Return (current_frames, next_breakpoint) for a breakpoint table."""
    frames = table[0][1]
    next_bp: Optional[int] = None
    for bp, fr in table:
        if val >= bp:
            frames = fr
        else:
            next_bp = bp
            break
    return frames, next_bp

UNIT_PLAYER, UNIT_MONSTER, UNIT_OBJECT, UNIT_MISSILE, UNIT_ITEM = 0, 1, 2, 3, 4
UNIT_TILE = 5                # warps: cave/dungeon entrances, stairs
# Objects, items and warps do not move and use a "static path": +0x00
# Room1 (null for an item that is carried, not on the ground), +0x10 x,
# +0x14 y as whole world units. Verified 2026-11-15 in the Rogue camp:
# waypoint (object 119) at 5399,4014, stash (267) at 5406,4044 -- both next
# to where they stand on screen; carried items read room 0 and x,y = their
# inventory/belt cell instead.
STATIC_TYPES = (UNIT_OBJECT, UNIT_ITEM, UNIT_TILE)
SP_ROOM, SP_X, SP_Y = 0x00, 0x10, 0x14
OBJ_WAYPOINTS = {119, 145, 156, 157, 237, 238, 288, 323, 324, 398, 402,
                 430, 495, 497, 512, 540}
OBJ_STASH = 267

# Sorceress skill ids (skills.txt). A skill is in the unit's skill list
# only once it has a point (or an item grants it), so membership == usable.
SORC_SKILL_IDS = {
    "fire_bolt": 36, "warmth": 37, "charged_bolt": 38, "ice_bolt": 39,
    "frozen_armor": 40, "inferno": 41, "static_field": 42,
    "telekinesis": 43, "frost_nova": 44, "ice_blast": 45, "blaze": 46,
    "fire_ball": 47, "nova": 48, "lightning": 49, "shiver_armor": 50,
    "fire_wall": 51, "enchant": 52, "chain_lightning": 53, "teleport": 54,
    "glacial_spike": 55, "meteor": 56, "thunder_storm": 57,
    "energy_shield": 58, "blizzard": 59, "chilling_armor": 60,
    "fire_mastery": 61, "hydra": 62, "lightning_mastery": 63,
    "frozen_orb": 64, "cold_mastery": 65,
}
MODE_DEATH, MODE_DEAD = 0, 12
PLAYER_MODE_DEAD = (0, 17)   # PlrMode.txt: 0=DT (death anim), 17=DD (dead); 12 is KK (Kick!)

# Screen projection, measured with Warriv and Kashya in the Rogue camp:
# 28.5 px per tile across, 14.25 px down, player's feet at (960, 530).
ISO_A_1080 = 28.5
ISO_B_1080 = 14.25
FEET_Y_1080 = 530


@dataclass
class Unit:
    addr: int
    type: int
    cls: int
    id: int
    mode: int
    x: float = 0.0
    y: float = 0.0
    side: int = 0
    stats: Dict[int, int] = field(default_factory=dict)
    non_hostile: bool = False

    @property
    def alignment(self) -> int:
        return self.stats.get(ALIGNMENT, 0)

    @property
    def dead(self) -> bool:
        if self.type == UNIT_PLAYER:
            return self.mode in PLAYER_MODE_DEAD
        return self.mode in (MODE_DEATH, MODE_DEAD)

    @property
    def hostile(self) -> bool:
        """Monsters with alignment 0 and killable/hostile MonStatsTxt. D2
        does not store zero-valued stats, so an absent alignment IS 0, while
        client-copy town NPCs/critters may also omit stat 172 and are excluded
        by MonStatsTxt flags / known non-hostile class ids.

        Fails closed: a monster whose stat list could not be read is NOT
        hostile."""
        return (self.type == UNIT_MONSTER and bool(self.stats)
                and self.alignment == 0 and not self.non_hostile)

    @property
    def life_pct(self) -> float:
        cur, mx = self.stats.get(LIFE), self.stats.get(MAXLIFE)
        if cur is None or not mx:
            return -1.0
        return round(100.0 * max(0, cur) / mx, 1)


class D2RReader:
    def __init__(self, source: MemorySource, module_base: int,
                 screen_w: int = 1920, screen_h: int = 1080):
        self.src = source
        self.module_base = module_base
        self.screen_w, self.screen_h = screen_w, screen_h
        self._player_addr: Optional[int] = None
        self._side: Optional[int] = None
        self.last_error = ""
        self.vital_split = None        # (stat, base, full, when) if they differ
        self._pool_lock = threading.Lock()
        self._pool_cache: Tuple[float, Optional[int], Optional[bytes]] = (
            0.0, None, None)
        self._blocks_cache: Tuple[float, List[Tuple[int, bytes]]] = (0.0, [])
        self._pool_ttl: Optional[float] = None
        self._mon_non_hostile_cache: Dict[int, bool] = {}

    # ------------------------------------------------------------------
    # Validation
    # ------------------------------------------------------------------

    def validate(self) -> bool:
        """The allocator header must look exactly as measured. A patch that
        moves it makes this fail closed (screen reading) instead of reading
        whatever now sits at that address."""
        pool = self.module_base + POOL_RVA
        elem = self.src.u32(pool + POOL_ELEM_SIZE)
        per = self.src.u32(pool + POOL_PER_BLOCK)
        if elem != UNIT_SIZE or per != SLOTS:
            self.last_error = (f"unit allocator not found (elem={elem}, "
                               f"per_block={per}); game build changed?")
            return False
        if self.block_base() is None:
            self.last_error = "unit allocator has no block yet"
            return False
        # No character yet (menu) is fine: the readers find it when a game
        # starts. Before, starting the bot at the menu meant screen-only
        # for the whole session.
        return True

    def block_base(self) -> Optional[int]:
        return self.src.pointer(self.module_base + POOL_RVA + POOL_BLOCK_BASE)

    def block_bases(self) -> List[int]:
        """All unit pool block bases reachable from the allocator's block
        trailer lists (+0x38 / +0x48), starting with block_base()."""
        first = self.block_base()
        if not first:
            return []
        bases = [first]
        seen = {first}
        block_bytes = UNIT_SIZE * SLOTS
        pool = self.module_base + POOL_RVA
        for list_off in (POOL_LIST1, POOL_LIST2):
            sentinel = pool + list_off
            node = self.src.pointer(sentinel)
            visited = set()
            while (node and node != sentinel and node not in visited
                   and len(bases) < 16 and len(visited) < 32):
                visited.add(node)
                if node == first + block_bytes:
                    node = self.src.pointer(node + TR_NEXT)
                    continue
                tr = self.src.read_or_none(node, TR_BASE + 8)
                if tr is None or len(tr) < TR_BASE + 8:
                    break
                nxt = struct.unpack_from("<Q", tr, TR_NEXT)[0]
                sz, elem = struct.unpack_from("<II", tr, TR_SIZE)
                blk = struct.unpack_from("<Q", tr, TR_BASE)[0]
                if (sz != block_bytes or elem != UNIT_SIZE
                        or not blk or blk != node - block_bytes):
                    break
                if blk not in seen:
                    seen.add(blk)
                    bases.append(blk)
                node = nxt
        return bases

    def _pool_raw(self) -> Tuple[Optional[int], Optional[bytes]]:
        """Read the unit pool block with a thread lock and short TTL cache
        on live ProcessHandle reads so concurrent threads share one read per frame."""
        lock = getattr(self, "_pool_lock", None)
        if lock is None:
            base = self.block_base()
            raw = self.src.read_or_none(base, UNIT_SIZE * SLOTS) if base else None
            return base, raw
        ttl = self._pool_ttl
        if ttl is None:
            is_live_proc = (getattr(self.src, "pid", None) is not None
                            and not hasattr(self.src, "mem"))
            ttl = 0.010 if is_live_proc else 0.0
        now = time.monotonic()
        with lock:
            t0, base0, raw0 = self._pool_cache
            if ttl > 0.0 and raw0 is not None and base0 and now - t0 < ttl:
                return base0, raw0
            base = self.block_base()
            raw = self.src.read_or_none(base, UNIT_SIZE * SLOTS) if base else None
            if base and raw is not None:
                self._pool_cache = (now, base, raw)
            else:
                self._pool_cache = (0.0, None, None)
            return base, raw

    def _pool_blocks(self) -> List[Tuple[int, bytes]]:
        """Read all blocks of the unit pool with short TTL caching."""
        lock = getattr(self, "_pool_lock", None)
        if lock is None:
            out: List[Tuple[int, bytes]] = []
            for blk in self.block_bases():
                raw = self.src.read_or_none(blk, UNIT_SIZE * SLOTS)
                if raw is not None and len(raw) >= UNIT_SIZE * SLOTS:
                    out.append((blk, raw))
            return out
        ttl = self._pool_ttl
        if ttl is None:
            is_live_proc = (getattr(self.src, "pid", None) is not None
                            and not hasattr(self.src, "mem"))
            ttl = 0.010 if is_live_proc else 0.0
        now = time.monotonic()
        with lock:
            t0, blocks0 = getattr(self, "_blocks_cache", (0.0, []))
            if ttl > 0.0 and blocks0 and now - t0 < ttl:
                return blocks0
            first = self.block_base()
            raw0 = (self.src.read_or_none(first, UNIT_SIZE * SLOTS)
                    if first else None)
            if not first or raw0 is None or len(raw0) < UNIT_SIZE * SLOTS:
                self._pool_cache = (0.0, None, None)
                self._blocks_cache = (0.0, [])
                return []
            self._pool_cache = (now, first, raw0)
            out = [(first, raw0)]
            for blk in self.block_bases():
                if blk == first:
                    continue
                raw = self.src.read_or_none(blk, UNIT_SIZE * SLOTS)
                if raw is not None and len(raw) >= UNIT_SIZE * SLOTS:
                    out.append((blk, raw))
            self._blocks_cache = (now, out)
            return out

    # ------------------------------------------------------------------
    # Units
    # ------------------------------------------------------------------

    def _stat_array(self, statlist: int, which: str,
                    arr_n=None) -> Dict[int, int]:
        if arr_n is not None:
            arr, n = arr_n
        else:
            ptr_off, n_off = ((SL_FULL, SL_FULL_N) if which == "full"
                              else (SL_BASE, SL_BASE_N))
            arr = self.src.pointer(statlist + ptr_off)
            n = self.src.u32(statlist + n_off)
        if not arr or n is None or not 0 < n <= 512:
            return {}
        raw = self.src.read_or_none(arr, n * 8)
        if raw is None or len(raw) < n * 8:
            return {}
        out: Dict[int, int] = {}
        for i in range(n):
            layer, sid, val = struct.unpack_from("<HHi", raw, i * 8)
            if layer == 0:
                out[sid] = (val >> 8) if sid in FIXED_POINT else val
        return out

    def stats_of(self, unit_addr: int) -> Dict[int, int]:
        statlist = self.src.pointer(unit_addr + U_STATS)
        if not statlist:
            return {}
        # The stat list must point back at this unit; anything else means the
        # slot is stale or the layout moved.
        head = stat_list_head(self.src, statlist)
        if head is not None:
            if head[0] != unit_addr:
                return {}
            base = self._stat_array(statlist, "base", head[1])
            full = self._stat_array(statlist, "full", head[2])
        else:
            if self.src.pointer(statlist + SL_OWNER) != unit_addr:
                return {}
            base = self._stat_array(statlist, "base")
            full = self._stat_array(statlist, "full")
        stats = dict(base)
        stats.update(full)
        # Current life/mana/stamina exist in both lists. In a fight on
        # 2026-11-15 the merged value read 56% while the orb showed 16% (and
        # the bot chickened on the orb). Until it is proven which list lags,
        # take the LOWER one: an early potion beats a late one.
        for sid, max_sid in ((LIFE, MAXLIFE), (MANA, MAXMANA),
                             (STAMINA, MAXSTAMINA)):
            if sid in base and sid in full and base[sid] != full[sid]:
                if (max_sid in base and base[max_sid] > 0
                        and full.get(max_sid, 0) > 0):
                    if base[max_sid] == full[max_sid]:
                        cand = base[sid]
                    else:
                        cand = int(round(
                            base[sid] * full[max_sid] / base[max_sid]))
                    stats[sid] = min(cand, full[sid])
                    self.vital_split = (sid, base[sid], full[sid], time.time())
                else:
                    stats[sid] = full[sid]
        return stats

    def _position(self, path: int) -> Optional[Tuple[float, float]]:
        raw = self.src.read_or_none(path, 8)
        if raw is None or len(raw) < 8:
            return None
        xf, x, yf, y = struct.unpack("<HHHH", raw)
        return x + xf / 65536.0, y + yf / 65536.0

    def _room_act(self, room1: int, cache: Dict[int, int]) -> int:
        if not room1:
            return 0
        act = cache.get(room1)
        if act is None:
            act = self.src.pointer(room1 + R1_ACT) or 0
            cache[room1] = act
        return act

    def _dynamic_pos_and_side(
        self, unit_addr: int, path: int, side: int,
        room_act_cache: Dict[int, int],
    ) -> Tuple[Optional[Tuple[float, float]], int]:
        """Resolve world coords and pAct side for a moving unit. Live
        client-copy monsters often leave unit+0x20 == 0, so we validate via
        DynamicPath +0x40 == unit_addr and Room1 +0x48 (pAct)."""
        if not path:
            return None, 0
        if side:
            pos = self._position(path)
            return (pos, side) if pos is not None else (None, 0)
        raw_p = self.src.read_or_none(path, P_UNIT + 8)
        if raw_p is None or len(raw_p) < P_UNIT + 8:
            return None, 0
        if struct.unpack_from("<Q", raw_p, P_UNIT)[0] != unit_addr:
            return None, 0
        room1 = struct.unpack_from("<Q", raw_p, P_ROOM1)[0]
        act = self._room_act(room1, room_act_cache)
        if not act:
            return None, 0
        xf, x, yf, y = struct.unpack_from("<HHHH", raw_p, 0)
        return (x + xf / 65536.0, y + yf / 65536.0), act

    def _static_pos_and_side(
        self, path: int, side: int, room_act_cache: Dict[int, int],
    ) -> Tuple[Optional[Tuple[float, float]], int]:
        if not path:
            return None, 0
        raw = self.src.read_or_none(path, 0x18)
        if raw is None or len(raw) < 0x18:
            return None, 0
        room1 = struct.unpack_from("<Q", raw, SP_ROOM)[0]
        if not room1:
            return None, 0
        x, y = struct.unpack_from("<II", raw, SP_X)
        if not (0 < x < 100000 and 0 < y < 100000):
            return None, 0
        if not side:
            side = self._room_act(room1, room_act_cache)
            if not side:
                return None, 0
        return (float(x), float(y)), side

    def _resolve_pos_side(
        self, unit_addr: int, utype: int, side: int, path: int,
        room_act_cache: Dict[int, int],
    ) -> Tuple[Optional[Tuple[float, float]], int]:
        if utype in STATIC_TYPES:
            return self._static_pos_and_side(path, side, room_act_cache)
        return self._dynamic_pos_and_side(unit_addr, path, side, room_act_cache)

    def _mon_non_hostile(self, unit_addr: int, cls: int) -> bool:
        """True for mercenaries, town NPCs, ambient critters, and summons
        even when client copies omit Stat 172 (ALIGNMENT)."""
        if cls in self.MERC_CLASSES or cls in FRIENDLY_MON_CLASSES:
            return True
        cached = self._mon_non_hostile_cache.get(cls)
        if cached is not None:
            return cached
        mdata = self.src.pointer(unit_addr + U_DATA)
        if not mdata:
            return False
        mtxt = self.src.pointer(mdata)
        if not mtxt:
            return False
        raw_ms = self.src.read_or_none(mtxt, MST_AI + 2)
        if (raw_ms is None or len(raw_ms) < MST_AI + 2
                or struct.unpack_from("<H", raw_ms, 0)[0] != cls):
            return False
        fl = struct.unpack_from("<I", raw_ms, MST_FLAGS)[0]
        ai = struct.unpack_from("<H", raw_ms, MST_AI)[0]
        res = bool((fl & MST_NON_HOSTILE_MASK) or not (fl & MST_KILLABLE)
                   or ai == 0)
        self._mon_non_hostile_cache[cls] = res
        return res

    def _populate_unit_stats(self, u: Unit) -> None:
        u.stats = self.stats_of(u.addr)
        if u.type == UNIT_MONSTER:
            u.non_hostile = self._mon_non_hostile(u.addr, u.cls)

    def _room_units(
        self, types, with_stats: bool, seen: set,
        room_act_cache: Dict[int, int],
    ) -> List[Unit]:
        """Supplement pool scan by walking near Room1 -> R1_UNIT_FIRST ->
        Unit +0x160 so units outside block0 are never missed."""
        if not self._player_addr:
            return []
        p_path = self.src.pointer(self._player_addr + U_PATH)
        room1 = self.src.pointer(p_path + P_ROOM1) if p_path else None
        if not room1:
            return []
        near_ptr = self.src.pointer(room1 + R1_NEAR)
        n = self.src.u32(room1 + R1_NNEAR)
        rooms = [room1]
        if near_ptr and n and 0 < n <= 64:
            raw_r = self.src.read_or_none(near_ptr, n * 8)
            if raw_r and len(raw_r) >= n * 8:
                rooms = [p for p in struct.unpack(f"<{n}Q", raw_r) if p]
                if room1 not in rooms:
                    rooms.append(room1)
        out: List[Unit] = []
        visited_units = set()
        for r1 in rooms:
            uaddr = self.src.pointer(r1 + R1_UNIT_FIRST)
            steps = 0
            while uaddr and uaddr not in visited_units and steps < 256:
                visited_units.add(uaddr)
                steps += 1
                hdr = self.src.read_or_none(uaddr, U_ROOM_NEXT + 8)
                if hdr is None or len(hdr) < U_ROOM_NEXT + 8:
                    break
                nxt = struct.unpack_from("<Q", hdr, U_ROOM_NEXT)[0]
                t, c, uid, mode = struct.unpack_from("<IIII", hdr, 0)
                if t in types and (t, uid) not in seen:
                    raw_side = struct.unpack_from("<Q", hdr, U_SIDE)[0]
                    path = struct.unpack_from("<Q", hdr, U_PATH)[0]
                    pos, eff_side = self._resolve_pos_side(
                        uaddr, t, raw_side, path, room_act_cache)
                    if pos is not None and eff_side:
                        u = Unit(uaddr, t, c, uid, mode, x=pos[0], y=pos[1],
                                 side=eff_side)
                        if with_stats:
                            self._populate_unit_stats(u)
                        seen.add((u.type, u.id))
                        out.append(u)
                uaddr = nxt
        return out

    def _parse(self, addr: int, raw: bytes, off: int) -> Unit:
        t, c, uid, mode = struct.unpack_from("<IIII", raw, off)
        side = struct.unpack_from("<Q", raw, off + U_SIDE)[0]
        return Unit(addr, t, c, uid, mode, side=side)

    # s: while the reader process runs (memory/world_proc.py), her own unit
    # read this recently there is used instead of reading it here
    WORLD_PLAYER_MAX_AGE = 0.06

    def player(self) -> Optional[Unit]:
        if getattr(self, "world_live", False):
            hit = getattr(self, "_world_player", None)
            if hit is not None and hit[1] is not None and \
                    time.monotonic() - hit[0] <= self.WORLD_PLAYER_MAX_AGE:
                u = hit[1]
                if not u.dead:
                    self._player_addr, self._side = u.addr, u.side
                    return Unit(u.addr, u.type, u.cls, u.id, u.mode, u.x,
                                u.y, u.side, dict(u.stats), u.non_hostile)
        base = self.block_base()
        if not base:
            return None
        candidates = [base]
        if self._player_addr and self._player_addr != base:
            candidates.insert(0, self._player_addr)
        # A living unit before a dead one: offline the only other player
        # units are the character's own corpse (gear on it), which a dead
        # mode lets through without stats. 2026-12-14 06:16 ET it was read
        # as the character for 40 s after a rejoin: level 0, no stats, an
        # empty belt, an objective in Blood Moor.
        dead = None
        for addr in candidates:
            u = self._player_at(addr)
            if u and not u.dead:
                return u
            if u and dead is None:
                dead = u
        now = time.monotonic()
        if dead is not None and now - getattr(self, "_dead_scan_t", 0.0) < 1.0:
            self._player_addr, self._side = dead.addr, dead.side
            return dead
        # Not in slot 0 (e.g. a different allocation order): scan all blocks.
        for blk_base, raw in self._pool_blocks():
            for i in range(SLOTS):
                if struct.unpack_from("<I", raw, i * UNIT_SIZE)[0] == UNIT_PLAYER:
                    u = self._player_at(blk_base + i * UNIT_SIZE)
                    if u and not u.dead:
                        return u
                    if u and dead is None:
                        dead = u
        if dead is not None:
            self._dead_scan_t = now
            self._player_addr, self._side = dead.addr, dead.side
        return dead

    def _player_at(self, addr: int) -> Optional[Unit]:
        raw = self.src.read_or_none(addr, UNIT_SIZE)
        if raw is None or len(raw) < UNIT_SIZE:
            return None
        u = self._parse(addr, raw, 0)
        if u.type != UNIT_PLAYER:
            return None
        path = struct.unpack_from("<Q", raw, U_PATH)[0]
        if u.side:
            pos = self._position(path) if path else None
        else:
            pos, eff_side = self._dynamic_pos_and_side(addr, path, 0, {})
            if not eff_side:
                return None
            u.side = eff_side
        stats = self.stats_of(addr)
        if not u.dead and (LEVEL not in stats or MAXLIFE not in stats):
            return None
        if not u.dead and (not path or pos is None
                           or (pos[0] == 0.0 and pos[1] == 0.0)):
            return None
        u.x, u.y = pos if pos is not None else (0.0, 0.0)
        u.stats = stats
        self._player_addr, self._side = addr, u.side
        return u

    SKILLS_MAX_AGE = 1.0      # s: the reader process's skill list is used

    def skills(self) -> Optional[set]:
        """Skill ids the player has (None if the list cannot be read).
        While the reader process runs, its list when at most SKILLS_MAX_AGE
        old (memory/world_child.py, SKILLS_EVERY): a skill learned a moment
        ago shows up within a second."""
        ws = getattr(self, "_world_skills", None)
        if ws is not None and getattr(self, "world_live", False):
            if time.monotonic() - ws[0] <= self.SKILLS_MAX_AGE:
                return set(ws[1])
        p = self.player()
        if p is None:
            return None
        sk = self.src.pointer(p.addr + U_SKILLS)
        node = self.src.pointer(sk + SK_FIRST) if sk else None
        if not node:
            return None
        out = set()
        for _ in range(128):
            txt = self.src.pointer(node + SKN_TXT)
            sid = self.src.u16(txt) if txt else None
            if sid is None or sid > 1000:
                return None                  # implausible: layout moved
            out.add(sid)
            node = self.src.pointer(node + SKN_NEXT)
            if not node:
                break
        return out

    def player_name(self) -> str:
        """Character name (PlayerData +0x00, char[16])."""
        p = self.player()
        data = self.src.pointer(p.addr + U_DATA) if p else None
        raw = self.src.read_or_none(data, 16) if data else None
        return raw.split(b"\0")[0].decode("latin-1") if raw else ""

    def skill_info(self) -> Optional[list]:
        """Every skill in the player's list: dicts with id, name (skills.txt
        internal name), cls (owning class, 255 = none), hard (points
        spent) and qty. Item-granted skills (Enigma's Teleport) are in the
        list with hard 0. None if the list cannot be read."""
        p = self.player()
        if p is None:
            return None
        sk = self.src.pointer(p.addr + U_SKILLS)
        node = self.src.pointer(sk + SK_FIRST) if sk else None
        if not node:
            return None
        out = []
        for _ in range(256):
            txt = self.src.pointer(node + SKN_TXT)
            rec = self.src.read_or_none(txt, STX_CLASS + 1) if txt else None
            if not rec:
                return None
            sid = int.from_bytes(rec[0:2], "little")
            if sid > 1000:
                return None                  # implausible: layout moved
            name = rec[STX_NAME:STX_NAME + STX_NAME_LEN].split(b"\0")[0]
            hard = self.src.u32(node + SKN_HARD)
            qty = self.src.u32(node + SKN_QTY)
            out.append({"id": sid, "name": name.decode("latin-1"),
                        "cls": rec[STX_CLASS],
                        "hard": int(hard or 0) if (hard or 0) < 100 else 0,
                        "qty": int(qty or 0)})
            node = self.src.pointer(node + SKN_NEXT)
            if not node:
                break
        return out

    def skill_nodes(self, raw_len: int = 0x60) -> Optional[list]:
        """Diagnostics: each skill node as (skill id, u32 words from +0x10
        to raw_len). Used to find where the hard points live (so quest
        skill points can be counted from memory)."""
        p = self.player()
        if p is None:
            return None
        sk = self.src.pointer(p.addr + U_SKILLS)
        node = self.src.pointer(sk + SK_FIRST) if sk else None
        out = []
        for _ in range(128):
            if not node:
                break
            txt = self.src.pointer(node + SKN_TXT)
            sid = self.src.u16(txt) if txt else None
            raw = self.src.read_or_none(node + 0x10, raw_len - 0x10)
            words = ([int.from_bytes(raw[i:i + 4], "little")
                      for i in range(0, len(raw) - 3, 4)] if raw else None)
            out.append({"id": sid, "words_from_0x10": words})
            node = self.src.pointer(node + SKN_NEXT)
        return out

    def active_skill(self, right: bool = True) -> Optional[int]:
        """Skill id on the right (or left) mouse button, None if unreadable.
        Skills +0x10 right / +0x08 left -> skill node -> SkillTxt (u16 id
        first)."""
        p = self.player()
        if p is None:
            return None
        sk = self.src.pointer(p.addr + U_SKILLS)
        node = self.src.pointer(sk + (SK_RIGHT if right else SK_LEFT)) \
            if sk else None
        txt = self.src.pointer(node + SKN_TXT) if node else None
        sid = self.src.u16(txt) if txt else None
        return sid if sid is not None and 0 <= sid <= 500 else None

    def has_skill(self, name) -> Optional[bool]:
        ids = self.skills()
        if isinstance(name, int):
            return None if ids is None else (name in ids)
        sid = SORC_SKILL_IDS.get(name)
        if sid is None or ids is None:
            return None                      # unknown: caller decides
        return sid in ids

    UNITS_TTL = 0.04             # s: one game frame (the game runs at 25)
    # s: while the background reader runs (memory/world.py), a reading this
    # old is used rather than stopping to read: three game frames
    WORLD_MAX_AGE = 0.12

    def units(self, types=(UNIT_MONSTER,), with_stats: bool = True
              ) -> List[Unit]:
        """Live units of the given types (see _units_read), read from memory
        at most once per game frame: within UNITS_TTL every caller gets the
        same reading. 2026-12-14 03:15 PROFILE: in fights ~15% of the bot
        thread re-read the same monsters (rooms, stats, positions) several
        times a tick. Fake sources (tests) are always read afresh."""
        live = (getattr(self.src, "pid", None) is not None
                and not hasattr(self.src, "mem"))
        if not live:
            return self._units_read(types, with_stats)
        key = (tuple(types), bool(with_stats))
        now = time.monotonic()
        # what is asked for: the background reader (memory/world.py) keeps
        # these readings fresh
        self.__dict__.setdefault("_units_wanted", {})[key] = now
        cache = self.__dict__.setdefault("_units_cache", {})
        hit = cache.get(key)
        if hit is None and not with_stats:
            hit = cache.get((key[0], True))     # a reading with stats will do
        max_age = (self.WORLD_MAX_AGE if getattr(self, "world_live", False)
                   else self.UNITS_TTL)
        if hit is not None and now - hit[0] < max_age:
            return list(hit[1])
        out = self._units_read(types, with_stats)
        cache[key] = (now, out)
        return list(out)

    def _units_read(self, types=(UNIT_MONSTER,), with_stats: bool = True
                    ) -> List[Unit]:
        """Live units on the player's side (plus other-side / client-copy
        units validated via DynamicPath/Room1) of the given types."""
        if self._side is None and self.player() is None:
            return []
        blocks = self._pool_blocks()
        if not blocks:
            return []
        mine_cands: List[Unit] = []
        other_cands: List[Unit] = []
        room_act_cache: Dict[int, int] = {}
        # Scan all blocks once, preserving player-side priority before
        # other-side copies so units present in both copies pick player side.
        for blk_base, raw in blocks:
            for i in range(SLOTS):
                off = i * UNIT_SIZE
                t = struct.unpack_from("<I", raw, off)[0]
                if t not in types:
                    continue
                path = struct.unpack_from("<Q", raw, off + U_PATH)[0]
                if not path:
                    continue
                u = self._parse(blk_base + off, raw, off)
                pos, eff_side = self._resolve_pos_side(
                    u.addr, t, u.side, path, room_act_cache)
                if pos is None or not eff_side:
                    continue
                u.x, u.y = pos
                u.side = eff_side
                if eff_side == self._side:
                    mine_cands.append(u)
                else:
                    other_cands.append(u)
        out: List[Unit] = []
        seen = set()
        for u in mine_cands + other_cands:
            key = (u.type, u.id)
            if key in seen:
                continue
            seen.add(key)
            if with_stats:
                self._populate_unit_stats(u)
            out.append(u)
        out.extend(self._room_units(types, with_stats, seen, room_act_cache))
        return out

    MERC_CLASSES = frozenset({271, 338, 359, 560, 561})   # act 1/2/3/5 hires

    def merc(self) -> Optional[Unit]:
        """The hired mercenary, from either copy of the unit (the copy on the
        player's side first). None when there is no merc unit."""
        if self._side is None and self.player() is None:
            return None
        blocks = self._pool_blocks()
        if not blocks:
            return None
        found: List[Unit] = []
        room_act_cache: Dict[int, int] = {}
        for blk_base, raw in blocks:
            for i in range(SLOTS):
                off = i * UNIT_SIZE
                t, c = struct.unpack_from("<II", raw, off)
                if t != UNIT_MONSTER or c not in self.MERC_CLASSES:
                    continue
                u = self._parse(blk_base + off, raw, off)
                if not u.side:
                    path = struct.unpack_from("<Q", raw, off + U_PATH)[0]
                    pos, eff_side = self._dynamic_pos_and_side(
                        u.addr, path, 0, room_act_cache)
                    if not eff_side:
                        continue
                    u.side = eff_side
                    if pos is not None:
                        u.x, u.y = pos
                u.stats = self.stats_of(u.addr)
                found.append(u)
        # A hireling standing in town is not ours: 2026-12-19 20:24 ET,
        # Kurast Docks, the merc dead -- an Iron Wolf for hire (level 34,
        # str 0, dex 0, resists 0, no gear) was read as the merc, alive, and
        # the town trip "to resurrect it" did not go to Asheara. The hired
        # merc carries hireling stats (Desert Guard: str 152-159, dex
        # 109-115, read 14:55, 19:16 and 20:27 ET); its unit id is kept
        # while it lives, so a copy of it holding only its life bar (or its
        # body) is still known -- never by class: a character who hired an
        # Iron Wolf would take Asheara's for its own (user, 20:38 ET: "if
        # another character or class hires a iron wolf").
        hired = [u for u in found if (u.stats or {}).get(STAT_STRENGTH)]
        if hired:
            self._merc_id = hired[0].id
        else:
            mid = getattr(self, "_merc_id", None)
            hired = [u for u in found if mid is not None and u.id == mid]
        found = hired
        if not found:
            return None
        found.sort(key=lambda u: (MAXLIFE not in u.stats,
                                  u.side != self._side,
                                  LIFE not in u.stats))
        return found[0]

    def pool_census(self) -> dict:
        """(type, class) counts across the unit pool blocks, split by side --
        for the remote `pool` command when a unit seems to be missing."""
        if self._side is None:
            self.player()
        blocks = self._pool_blocks()
        if not blocks:
            return {}
        mine, other = {}, {}
        resolved = 0
        room_act_cache: Dict[int, int] = {}
        for blk_base, raw in blocks:
            for i in range(SLOTS):
                off = i * UNIT_SIZE
                t, c = struct.unpack_from("<II", raw, off)
                if t > 5:
                    continue
                side = struct.unpack_from("<Q", raw, off + U_SIDE)[0]
                if not side:
                    path = struct.unpack_from("<Q", raw, off + U_PATH)[0]
                    _pos, side = self._resolve_pos_side(
                        blk_base + off, t, 0, path, room_act_cache)
                    if not side:
                        continue
                    resolved += 1
                key = f"{t}:{c}"
                d = mine if side == self._side else other
                d[key] = d.get(key, 0) + 1
        return {
            "player_side": mine,
            "other_side": other,
            "blocks": len(blocks),
            "side_zero_resolved": resolved,
        }

    # s: the level rectangle behind hostiles() is re-read at most this
    # often (it is four pointers and 16 bytes, but hostiles() itself runs
    # several times a second across combat, nav and the watchers)
    LEVEL_RECT_TTL = 0.25

    def _level_rect(self) -> Optional[Tuple[int, int, int, int]]:
        """(x, y, w, h) in world units of the level the player stands in,
        or None when the chain cannot be read -- None means hostiles() is
        NOT filtered (fail open, like _tiles_of_this_level in d2r_nav)."""
        now = time.monotonic()
        hit = getattr(self, "_lvl_rect_cache", None)
        if hit is not None and now - hit[0] <= self.LEVEL_RECT_TTL:
            return hit[1]
        rect = None
        try:
            from .d2r_map import MapReader   # d2r_map imports this module
            maps = getattr(self, "_maps", None)
            if maps is None:
                maps = self._maps = MapReader(self)
            addr = maps.level_addr()
            rect = maps.level_rect(addr) if addr else None
        except Exception:
            rect = None
        self._lvl_rect_cache = (now, rect)
        return rect

    def _foreign_monster(self, u: Unit) -> None:
        """Say once per monster why it was left alone: a unit from another
        level, loaded with the rooms across an entrance -- not a detection
        bug, and not a target either."""
        said = self.__dict__.setdefault("_foreign_said", set())
        if u.id in said:
            return
        if len(said) >= 64:
            said.clear()
        said.add(u.id)
        logger.info("HOSTILE: monster %d (class %d) at %.0f,%.0f is outside "
                    "this level's rectangle -- another level's, loaded with "
                    "the rooms across an entrance; not ours to fight",
                    u.id, u.cls, u.x, u.y)

    def hostiles(self, max_dist: float = 60.0) -> List[Unit]:
        """Live hostile monsters near the player -- and only THIS level's:
        the rooms across an entrance stay loaded with their monsters, whose
        coordinates are in the other level's space. When those land within
        cast range of the player (level coordinate ranges overlap heavily)
        the bot shot at empty ground for minutes -- 2026-12-20 22:47 ET,
        'took no damage from 6 casts -- not really there?' and the same
        'AoE [f1] on cluster of 1' at one spot over and over. Navigation
        already refuses foreign entrance tiles for the same reason
        (_tiles_of_this_level in d2r_nav.py); the monster scan now does
        too. Fails open: no level rectangle readable, no filter."""
        p = self.player()
        if p is None:
            return []
        rect = self._level_rect()
        out = []
        for u in self.units((UNIT_MONSTER,)):
            if u.dead or not u.hostile:
                continue
            if u.stats.get(LIFE, 1) <= 0:
                continue
            if ((u.x - p.x) ** 2 + (u.y - p.y) ** 2) ** 0.5 > max_dist:
                continue
            if rect is not None and not (
                    rect[0] - 2 <= u.x <= rect[0] + rect[2] + 2
                    and rect[1] - 2 <= u.y <= rect[1] + rect[3] + 2):
                self._foreign_monster(u)
                continue
            out.append(u)
        return out

    def objects(self) -> List[Unit]:
        """Objects in the loaded rooms (waypoints, stash, chests, shrines)."""
        return self.units((UNIT_OBJECT,), with_stats=False)

    def ground_items(self) -> List[Unit]:
        """Items lying in the world (not carried)."""
        return self.units((UNIT_ITEM,), with_stats=False)

    def warps(self) -> List[Unit]:
        """Cave/dungeon entrances and stairs in the loaded rooms."""
        return self.units((UNIT_TILE,), with_stats=False)

    def corpse(self) -> Optional[Unit]:
        """Player's own corpse in the current area, or None if none."""
        p = self.player()
        for u in self.units((UNIT_PLAYER,), with_stats=False):
            if not u.dead:
                continue
            if p is not None and u.addr == p.addr:
                continue
            if u.x == 0.0 and u.y == 0.0:
                continue
            return u
        return None

    # ------------------------------------------------------------------
    # Projection
    # ------------------------------------------------------------------

    def world_to_screen(self, wx: float, wy: float, px: float, py: float
                        ) -> Tuple[int, int]:
        kx, ky = self.screen_w / 1920.0, self.screen_h / 1080.0
        dx, dy = wx - px, wy - py
        sx = self.screen_w / 2 + (dx - dy) * ISO_A_1080 * kx
        sy = FEET_Y_1080 * ky + (dx + dy) * ISO_B_1080 * ky
        return int(round(sx)), int(round(sy))

    # ------------------------------------------------------------------
    # Snapshot for diagnostics / the remote channel
    # ------------------------------------------------------------------

    def snapshot(self, max_units: int = 80) -> dict:
        p = self.player()
        if p is None:
            return {"player": None, "error": self.last_error or "no player"}
        s = p.stats
        units = []
        for u in self.units((UNIT_MONSTER, UNIT_OBJECT, UNIT_ITEM,
                             UNIT_TILE), with_stats=True):
            if len(units) >= max_units:
                break
            sx, sy = self.world_to_screen(u.x, u.y, p.x, p.y)
            units.append({"type": u.type, "cls": u.cls, "id": u.id,
                          "mode": u.mode, "x": round(u.x, 1),
                          "y": round(u.y, 1), "align": u.alignment,
                          "hostile": u.hostile, "dead": u.dead,
                          "life": u.stats.get(LIFE),
                          "maxlife": u.stats.get(MAXLIFE),
                          "screen": [sx, sy]})
        try:
            skills = sorted(self.skills() or [])
        except Exception:
            skills = []
        return {
            "time": time.strftime("%H:%M:%S"),
            "skills": skills,
            "player": {"addr": hex(p.addr), "x": round(p.x, 1),
                       "y": round(p.y, 1), "level": s.get(LEVEL),
                       "exp": s.get(EXPERIENCE),
                       "life": [s.get(LIFE), s.get(MAXLIFE)],
                       "mana": [s.get(MANA), s.get(MAXMANA)],
                       "stat_points": s.get(STATPTS, 0),
                       "skill_points": s.get(NEWSKILLS, 0),
                       "str_dex_vit_ene": [s.get(STR), s.get(DEX),
                                           s.get(VIT), s.get(ENE)],
                       "gold": s.get(GOLD, 0)},
            "vital_split": self.vital_split,
            "units": units,
        }

    def character_stats_sheet(self) -> dict:
        """Full live character stat sheet (visible + hidden stats like FCR,
        FHR, FRW, IAS, FBR, resistances, absorb, MF, GF, elemental pierce)."""
        p = self.player()
        if p is None:
            return {"available": False, "error": self.last_error or "no player"}
        s = p.stats
        fcr = int(s.get(FCR, 0))
        fhr = int(s.get(FHR, 0))
        frw = int(s.get(FRW, 0) or s.get(VELOCITY_PCT, 0))
        ias = int(s.get(IAS, 0) or s.get(ATTACK_RATE_PCT, 0))
        fbr = int(s.get(FBR, 0))
        fcr_frames, fcr_next = _bp_tier(fcr, _SORC_FCR_BPS)
        fhr_frames, fhr_next = _bp_tier(fhr, _SORC_FHR_BPS)
        fbr_frames, fbr_next = _bp_tier(fbr, _SORC_FBR_BPS)
        return {
            "available": True,
            "core": {
                "level": int(s.get(LEVEL, 0)),
                "experience": int(s.get(EXPERIENCE, 0)),
                "strength": int(s.get(STR, 0)),
                "dexterity": int(s.get(DEX, 0)),
                "vitality": int(s.get(VIT, 0)),
                "energy": int(s.get(ENE, 0)),
                "stat_points": int(s.get(STATPTS, 0)),
                "skill_points": int(s.get(NEWSKILLS, 0)),
                "life": int(s.get(LIFE, 0)),
                "max_life": int(s.get(MAXLIFE, 0)),
                "mana": int(s.get(MANA, 0)),
                "max_mana": int(s.get(MAXMANA, 0)),
                "stamina": int(s.get(STAMINA, 0)),
                "max_stamina": int(s.get(MAXSTAMINA, 0)),
                "gold": int(s.get(GOLD, 0)),
                "gold_stash": int(s.get(GOLDBANK, 0)),
                "defense": int(s.get(DEFENSE, 0)),
                "block_pct": int(s.get(BLOCK_PCT, 0)),
                "all_skills": int(s.get(ALL_SKILLS, 0)),
            },
            "hidden": {
                "fcr": fcr,
                "fcr_frames": fcr_frames,
                "fcr_next_bp": fcr_next,
                "fhr": fhr,
                "fhr_frames": fhr_frames,
                "fhr_next_bp": fhr_next,
                "frw": frw,
                "ias": ias,
                "fbr": fbr,
                "fbr_frames": fbr_frames,
                "fbr_next_bp": fbr_next,
                "mana_regen": int(s.get(MANA_REGEN, 0)),
                "hp_regen": int(s.get(HP_REGEN, 0)),
                "exp_gain": int(s.get(EXP_GAIN, 0)),
                "light_radius": int(s.get(LIGHT_RADIUS, 0)),
            },
            "resistances": {
                "fire": int(s.get(FIRE_RESIST, 0)),
                "max_fire": 75 + int(s.get(MAX_FIRE_RESIST, 0)),
                "cold": int(s.get(COLD_RESIST, 0)),
                "max_cold": 75 + int(s.get(MAX_COLD_RESIST, 0)),
                "lightning": int(s.get(LIGHT_RESIST, 0)),
                "max_lightning": 75 + int(s.get(MAX_LIGHT_RESIST, 0)),
                "poison": int(s.get(POISON_RESIST, 0)),
                "max_poison": 75 + int(s.get(MAX_POISON_RESIST, 0)),
                "physical_dr_pct": int(s.get(DAMAGE_REDUCED_PCT, 0)),
                "physical_dr_flat": int(s.get(DAMAGE_REDUCED_FLAT, 0)),
                "magic_resist": int(s.get(MAGIC_RESIST, 0)),
                "max_magic_resist": 75 + int(s.get(MAX_MAGIC_RESIST, 0)),
                "magic_dr_flat": int(s.get(MAGIC_DAMAGE_REDUCTION, 0)),
                "fire_absorb_pct": int(s.get(FIRE_ABSORB_PCT, 0)),
                "fire_absorb": int(s.get(FIRE_ABSORB, 0)),
                "cold_absorb_pct": int(s.get(COLD_ABSORB_PCT, 0)),
                "cold_absorb": int(s.get(COLD_ABSORB, 0)),
                "light_absorb_pct": int(s.get(LIGHT_ABSORB_PCT, 0)),
                "light_absorb": int(s.get(LIGHT_ABSORB, 0)),
                "cannot_be_frozen": bool(s.get(CANNOT_BE_FROZEN, 0)),
            },
            "magic_combat": {
                "magic_find": int(s.get(MAGIC_FIND, 0)),
                "gold_find": int(s.get(GOLD_FIND, 0)),
                "mana_after_kill": int(s.get(MANA_AFTER_KILL, 0)),
                "life_after_kill": int(s.get(LIFE_AFTER_KILL, 0)),
                "life_leech": int(s.get(LIFE_LEECH, 0)),
                "mana_leech": int(s.get(MANA_LEECH, 0)),
                "crushing_blow": int(s.get(CRUSHING_BLOW, 0)),
                "deadly_strike": int(s.get(DEADLY_STRIKE, 0)),
                "open_wounds": int(s.get(OPEN_WOUNDS, 0)),
                "fire_skill_dmg": int(s.get(FIRE_SKILL_DMG, 0)),
                "cold_skill_dmg": int(s.get(COLD_SKILL_DMG, 0)),
                "light_skill_dmg": int(s.get(LIGHT_SKILL_DMG, 0)),
                "pierce_fire": int(s.get(PIERCE_FIRE, 0)),
                "pierce_cold": int(s.get(PIERCE_COLD, 0)),
                "pierce_light": int(s.get(PIERCE_LIGHT, 0)),
            },
            "raw_stats": {int(k): int(v) for k, v in sorted(s.items()) if v},
        }


class D2RTelemetry:
    """read_hp / read_mana for HybridTelemetry, from the player's stats.

    Returns -1.0 on any implausible read so the hybrid falls back to the orb
    for that tick (and demotes after a run of them)."""

    # The player unit's own stats: with no player the read fails (-1), it
    # cannot go stale the way a pointer chain does. HybridTelemetry uses it
    # as is and only logs the orb (2026-11-15 13:55: orb 27% at a true 61%).
    authoritative = True

    def __init__(self, reader: D2RReader, sampler=None):
        self.reader = reader
        self.sampler = sampler          # bot.memory.vitals.VitalsSampler
        self._cache: Dict[int, int] = {}
        self._cache_at = 0.0

    def health_text(self) -> str:
        if self.sampler is None:
            return "direct reads"
        h = self.sampler.health.summary(self.sampler.latest)
        age = h["last_good_read_ms_ago"]
        return (f"{1.0 / self.sampler.period:.0f} reads/s, last "
                f"{age:.0f} ms ago, {h['avg_read_ms']:.2f} ms per read"
                if age is not None else "no character yet")

    @property
    def available(self) -> bool:
        return True

    def can_read_merc(self) -> bool:
        return True

    def _stats(self) -> Dict[int, int]:
        now = time.monotonic()
        if now - self._cache_at > 0.015:     # one read per survival tick
            p = self.reader.player()
            self._cache = p.stats if p else {}
            self._cache_at = now
        return self._cache

    def _pct(self, cur_id: int, max_id: int) -> float:
        if self.sampler is not None:
            # Newest reading from the 100/s loop. Older than 100 ms means
            # the loop lost the character: -1 so this read uses the orb.
            v = self.sampler.fresh(100.0)
            if v is None:
                return -1.0
            return v.hp_pct if cur_id == LIFE else v.mana_pct
        s = self._stats()
        cur, mx = s.get(cur_id), s.get(max_id)
        if cur is None or not mx or mx <= 0 or cur < 0 or cur > mx * 1.2:
            return -1.0
        return round(min(100.0, 100.0 * cur / mx), 1)

    def read_hp(self) -> float:
        return self._pct(LIFE, MAXLIFE)

    def read_mana(self) -> float:
        return self._pct(MANA, MAXMANA)

    def read_merc(self) -> float:
        """Mercenary life % from its unit (user, 14:31: the control panel's
        merc bar never registered). -1 when there is no merc (the screen
        reader is used then), 0 when it is dead."""
        now = time.monotonic()
        at = getattr(self, "_merc_at", None)
        if at is not None and now - at < 0.3:
            return getattr(self, "_merc_val", -1.0)
        self._merc_at = now
        val = -1.0
        try:
            u = self.reader.merc()
        except Exception:
            u = None
        if u is not None:
            cur, mx = u.stats.get(LIFE), u.stats.get(MAXLIFE)
            if u.dead or (cur is not None and cur <= 0):
                val = 0.0
            elif cur is not None:
                # current life is out of 128, not points (merc.LIFE_SCALE)
                from ..merc import life_pct
                pct = life_pct(cur, mx)
                val = pct if pct is not None else -1.0
        self._merc_val = val
        return val

    def level(self) -> Optional[int]:
        return self._stats().get(LEVEL)

    def unspent(self) -> Tuple[int, int]:
        s = self._stats()
        return s.get(STATPTS, 0), s.get(NEWSKILLS, 0)
