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

UNIT_SIZE = 0x1C0
SLOTS = 1024
U_TYPE, U_CLASS, U_ID, U_MODE = 0x00, 0x04, 0x08, 0x0C
U_DATA = 0x10                # player: name char[16] at +0
U_SIDE = 0x20                # identifies logic/display copy
U_PATH = 0x38
U_STATS = 0x88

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

SL_OWNER_TYPE, SL_OWNER_ID = 0x08, 0x0C
SL_BASE, SL_BASE_N = 0x30, 0x38
SL_OWNER = 0xE0
SL_FULL, SL_FULL_N = 0xE8, 0xF0

# Stat ids (itemstatcost.txt)
STR, ENE, DEX, VIT, STATPTS, NEWSKILLS = 0, 1, 2, 3, 4, 5
LIFE, MAXLIFE, MANA, MAXMANA, STAMINA, MAXSTAMINA = 6, 7, 8, 9, 10, 11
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
        """Monsters with alignment 0. D2 does not store zero-valued stats,
        so an absent alignment IS 0. Town NPCs and hirelings carry 2.

        Fails closed: a monster whose stat list could not be read is NOT
        hostile. Unreadable stats would otherwise look like alignment 0 and
        turn Akara into a target."""
        return (self.type == UNIT_MONSTER and bool(self.stats)
                and self.alignment == 0)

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
        self._pool_ttl: Optional[float] = None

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

    # ------------------------------------------------------------------
    # Units
    # ------------------------------------------------------------------

    def _stat_array(self, statlist: int, which: str) -> Dict[int, int]:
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

    def _static_position(self, path: int) -> Optional[Tuple[float, float]]:
        """World position of an object/item/warp, or None if it is not
        placed in the world (an item in a bag or on the body)."""
        raw = self.src.read_or_none(path, 0x18)
        if raw is None or len(raw) < 0x18:
            return None
        room = struct.unpack_from("<Q", raw, SP_ROOM)[0]
        if not room:
            return None
        x, y = struct.unpack_from("<II", raw, SP_X)
        if not (0 < x < 100000 and 0 < y < 100000):
            return None
        return float(x), float(y)

    def _parse(self, addr: int, raw: bytes, off: int) -> Unit:
        t, c, uid, mode = struct.unpack_from("<IIII", raw, off)
        side = struct.unpack_from("<Q", raw, off + U_SIDE)[0]
        return Unit(addr, t, c, uid, mode, side=side)

    def player(self) -> Optional[Unit]:
        base = self.block_base()
        if not base:
            return None
        candidates = [base]
        if self._player_addr and self._player_addr != base:
            candidates.insert(0, self._player_addr)
        for addr in candidates:
            u = self._player_at(addr)
            if u:
                return u
        # Not in slot 0 (e.g. a different allocation order): scan the block.
        _, raw = self._pool_raw()
        if raw is None:
            return None
        for i in range(SLOTS):
            if struct.unpack_from("<I", raw, i * UNIT_SIZE)[0] == UNIT_PLAYER:
                u = self._player_at(base + i * UNIT_SIZE)
                if u:
                    return u
        return None

    def _player_at(self, addr: int) -> Optional[Unit]:
        raw = self.src.read_or_none(addr, UNIT_SIZE)
        if raw is None or len(raw) < UNIT_SIZE:
            return None
        u = self._parse(addr, raw, 0)
        if u.type != UNIT_PLAYER or not u.side:
            return None
        stats = self.stats_of(addr)
        if not u.dead and (LEVEL not in stats or MAXLIFE not in stats):
            return None
        path = struct.unpack_from("<Q", raw, U_PATH)[0]
        pos = self._position(path) if path else None
        if not u.dead and (not path or pos is None
                           or (pos[0] == 0.0 and pos[1] == 0.0)):
            return None
        u.x, u.y = pos if pos is not None else (0.0, 0.0)
        u.stats = stats
        self._player_addr, self._side = addr, u.side
        return u

    def skills(self) -> Optional[set]:
        """Skill ids the player has (None if the list cannot be read)."""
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

    def units(self, types=(UNIT_MONSTER,), with_stats: bool = True
              ) -> List[Unit]:
        """Live units on the player's side of the given types."""
        if self._side is None and self.player() is None:
            return []
        base, raw = self._pool_raw()
        if not base or raw is None:
            return []
        out: List[Unit] = []
        seen = set()
        # Both copies of the game, the player's side first. 2026-11-15
        # 14:42 (new game): every monster -- the camp NPCs, the mercenary,
        # and in Blood Moor every hostile -- was ONLY on the other side, so
        # a player-side-only list had no monsters at all: no targets, no
        # Charsi, no merc. A unit on both sides is taken once (same id).
        for pass_ in (0, 1):
            for i in range(SLOTS):
                off = i * UNIT_SIZE
                t = struct.unpack_from("<I", raw, off)[0]
                if t not in types:
                    continue
                u = self._parse(base + off, raw, off)
                if not u.side or (u.type, u.id) in seen:
                    continue
                if (u.side == self._side) != (pass_ == 0):
                    continue
                path = struct.unpack_from("<Q", raw, off + U_PATH)[0]
                if not path:
                    continue
                pos = (self._static_position(path) if t in STATIC_TYPES
                       else self._position(path))
                if pos is None:
                    continue
                u.x, u.y = pos
                if with_stats:
                    u.stats = self.stats_of(u.addr)
                seen.add((u.type, u.id))
                out.append(u)
        return out

    MERC_CLASSES = frozenset({271, 338, 359, 560, 561})   # act 1/2/3/5 hires

    def merc(self) -> Optional[Unit]:
        """The hired mercenary, from either copy of the unit (the copy on the
        player's side first). None when there is no merc unit."""
        if self._side is None and self.player() is None:
            return None
        base, raw = self._pool_raw()
        if not base or raw is None:
            return None
        found: List[Unit] = []
        for i in range(SLOTS):
            off = i * UNIT_SIZE
            t, c = struct.unpack_from("<II", raw, off)
            if t != UNIT_MONSTER or c not in self.MERC_CLASSES:
                continue
            u = self._parse(base + off, raw, off)
            if not u.side:
                continue
            u.stats = self.stats_of(u.addr)
            found.append(u)
        if not found:
            return None
        found.sort(key=lambda u: (MAXLIFE not in u.stats,
                                  u.side != self._side,
                                  LIFE not in u.stats))
        return found[0]

    def pool_census(self) -> dict:
        """(type, class) counts in the unit block, split by side -- for the
        remote `pool` command when a unit seems to be missing."""
        if self._side is None:
            self.player()
        base, raw = self._pool_raw()
        if not base or raw is None:
            return {}
        mine, other = {}, {}
        for i in range(SLOTS):
            off = i * UNIT_SIZE
            t, c = struct.unpack_from("<II", raw, off)
            side = struct.unpack_from("<Q", raw, off + U_SIDE)[0]
            if not side or t > 5:
                continue
            key = f"{t}:{c}"
            d = mine if side == self._side else other
            d[key] = d.get(key, 0) + 1
        return {"player_side": mine, "other_side": other}

    def hostiles(self, max_dist: float = 60.0) -> List[Unit]:
        p = self.player()
        if p is None:
            return []
        out = []
        for u in self.units((UNIT_MONSTER,)):
            if u.dead or not u.hostile:
                continue
            if u.stats.get(LIFE, 1) <= 0:
                continue
            if ((u.x - p.x) ** 2 + (u.y - p.y) ** 2) ** 0.5 > max_dist:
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
                seen = getattr(self, "_merc_max", {})
                if mx and mx > 0:
                    seen[u.id] = max(seen.get(u.id, 0), mx, cur)
                    self._merc_max = seen
                    val = round(min(100.0, 100.0 * cur / mx), 1)
                else:
                    top = 128 if 0 < cur <= 128 else max(
                        seen.get(u.id, 0), cur)
                    seen[u.id] = max(seen.get(u.id, 0), cur)
                    self._merc_max = seen
                    val = round(min(100.0, 100.0 * cur / top), 1) if top else -1.0
        self._merc_val = val
        return val

    def level(self) -> Optional[int]:
        return self._stats().get(LEVEL)

    def unspent(self) -> Tuple[int, int]:
        s = self._stats()
        return s.get(STATPTS, 0), s.get(NEWSKILLS, 0)
