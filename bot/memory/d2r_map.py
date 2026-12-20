"""
Where am I, and where can I walk? -- read from D2R's own map structures.

Verified on the user's machine on 2026-11-15 (build 7f2b08c15c71555c):
the player path -> Room1 -> Room2 -> Level chain gave level 1 (Rogue
Encampment) while the screen said "Rogue Encampment"; the Level after it in
the act's list was 2 (Blood Moor) with a 56x96-tile rectangle directly south
of the 56x40-tile camp; the camp's Room2 list had exactly 35 rooms (7x5) and
the Blood Moor's 84 (7x12); and the nine loaded rooms' collision maps, drawn
in the game's projection, matched the palisade and Charsi's forge on screen.

Layout (64-bit)
---------------
Path    +0x20 pRoom1
Room1   +0x00 pRoomsNear (Room1*[n])   +0x18 pRoom2   +0x38 pCollMap
        +0x40 nRoomsNear               +0x80 x, y, w, h (world units)
Room2   +0x10 pRoom2Near (Room2*[n])   +0x18 nRoom2Near
        +0x48 next Room2 in the level  +0x58 pRoom1 (null if not loaded)
        +0x60 x, y, w, h (tiles)       +0x90 pLevel
Level   +0x10 first Room2              +0x24 x, y, w, h (tiles)
        +0x1B8 next Level in the act   +0x1F8 level number (Levels.txt id)
CollMap +0x00 x, y, w, h (world)       +0x20 pMap (u16 per world unit)

One tile is 5 world units; positions everywhere else in the bot are world
units ("subtiles"). Collision bit 0x1 blocks walking.

Read-only, like the rest of bot/memory.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

import numpy as np

from ..logkit import get_logger
from .d2r import D2RReader, U_PATH

logger = get_logger("memory.d2r_map")

PATH_ROOM1 = 0x20
R1_NEAR, R1_ROOM2, R1_COLL, R1_NNEAR, R1_RECT = 0x00, 0x18, 0x38, 0x40, 0x80
R2_NEAR, R2_NNEAR, R2_NEXT, R2_ROOM1 = 0x10, 0x18, 0x48, 0x58
R2_TILES, R2_LEVEL = 0x60, 0x90
# Room2 +0x98: the room's preset units (what the level layout places there:
# objects, monsters), a linked list. PresetUnit: +0x04 class, +0x08 x,
# +0x10 next, +0x20 type (1 monster, 2 object), +0x24 y; x/y in world
# units from the room's corner. Verified live 2026-11-24 in the Arcane
# Sanctuary: the waypoint (402) at 25449,5449 and four torches (102, 196)
# matched the loaded units exactly. The game fills a room's list only for
# some rooms (not all of a level at once), so a missing preset is "not
# known yet", not "not there".
R2_PRESET = 0x98
# Room2 +0x40 -> a struct whose first u32 is the layout piece the room is
# built from (its LvlPrest def). Live 2026-11-24: all 49 rooms of Lut Gholein
# read 301; the four Arcane Sanctuary arm ends read 510, 511, 513, 528 --
# each a different piece. Known for every room, filled in or not, so a
# piece learned to hold something is recognised from anywhere.
R2_PIECE = 0x40
PU_CLS, PU_X, PU_NEXT, PU_TYPE, PU_Y = 0x04, 0x08, 0x10, 0x20, 0x24
PRESET_MONSTER, PRESET_OBJECT = 1, 2
LV_ROOM2_FIRST, LV_TILES, LV_NEXT, LV_NO = 0x10, 0x24, 0x1B8, 0x1F8
COLL_RECT, COLL_MAP = 0x00, 0x20
TILE = 5

BLOCK_WALK = 0x0001
# d2mods.info "Overview of Walkable Flags" (provisional table): flag 0x04
# blocks missiles; 0x01 alone blocks walking but lets missiles pass. Not
# verified for D2R's in-memory collision: logged by tactics, not acted on.
BLOCK_MISSILE = 0x0004
NO_DATA = 0xFFFF

TOWNS = {1, 40, 75, 103, 109}
# Town -> the wilderness right outside it.
TOWN_EXIT = {1: 2, 40: 41, 75: 76, 103: 104, 109: 110}

LEVEL_NAMES = {
    1: "Rogue Encampment", 2: "Blood Moor", 3: "Cold Plains",
    4: "Stony Field", 5: "Dark Wood", 6: "Black Marsh", 7: "Tamoe Highland",
    8: "Den of Evil", 9: "Cave Level 1", 10: "Underground Passage Level 1",
    11: "Hole Level 1", 12: "Pit Level 1", 13: "Cave Level 2",
    14: "Underground Passage Level 2", 15: "Hole Level 2", 16: "Pit Level 2",
    17: "Burial Grounds", 18: "Crypt", 19: "Mausoleum",
    20: "Forgotten Tower", 21: "Tower Cellar Level 1",
    22: "Tower Cellar Level 2", 23: "Tower Cellar Level 3",
    24: "Tower Cellar Level 4", 25: "Tower Cellar Level 5",
    26: "Monastery Gate", 27: "Outer Cloister", 28: "Barracks",
    29: "Jail Level 1", 30: "Jail Level 2", 31: "Jail Level 3",
    32: "Inner Cloister", 33: "Cathedral", 34: "Catacombs Level 1",
    35: "Catacombs Level 2", 36: "Catacombs Level 3",
    37: "Catacombs Level 4", 38: "Tristram", 39: "Moo Moo Farm",
    40: "Lut Gholein", 41: "Rocky Waste", 42: "Dry Hills", 43: "Far Oasis",
    44: "Lost City", 45: "Valley of Snakes", 46: "Canyon of the Magi",
    47: "Sewers Level 1", 48: "Sewers Level 2", 49: "Sewers Level 3",
    50: "Harem Level 1", 51: "Harem Level 2", 52: "Palace Cellar Level 1",
    53: "Palace Cellar Level 2", 54: "Palace Cellar Level 3",
    55: "Stony Tomb Level 1", 56: "Halls of the Dead Level 1",
    57: "Halls of the Dead Level 2", 58: "Claw Viper Temple Level 1",
    59: "Stony Tomb Level 2", 60: "Halls of the Dead Level 3",
    61: "Claw Viper Temple Level 2", 62: "Maggot Lair Level 1",
    63: "Maggot Lair Level 2", 64: "Maggot Lair Level 3",
    65: "Ancient Tunnels",
    **{t: f"Tal Rasha's Tomb {t - 65}" for t in range(66, 73)},
    73: "Duriel's Lair", 74: "Arcane Sanctuary",
    75: "Kurast Docks", 76: "Spider Forest", 77: "Great Marsh",
    78: "Flayer Jungle", 79: "Lower Kurast", 80: "Kurast Bazaar",
    81: "Upper Kurast", 82: "Kurast Causeway", 83: "Travincal",
    84: "Arachnid Lair", 85: "Spider Cavern", 86: "Swampy Pit Level 1",
    87: "Swampy Pit Level 2", 88: "Flayer Dungeon Level 1",
    89: "Flayer Dungeon Level 2", 90: "Swampy Pit Level 3",
    91: "Flayer Dungeon Level 3", 92: "Kurast Sewers Level 1",
    93: "Kurast Sewers Level 2", 94: "Ruined Temple", 95: "Disused Fane",
    96: "Forgotten Reliquary", 97: "Forgotten Temple", 98: "Ruined Fane",
    99: "Disused Reliquary", 100: "Durance of Hate Level 1",
    101: "Durance of Hate Level 2", 102: "Durance of Hate Level 3",
    103: "The Pandemonium Fortress", 104: "Outer Steppes",
    105: "Plains of Despair", 106: "City of the Damned",
    107: "River of Flame", 108: "Chaos Sanctuary", 109: "Harrogath",
    110: "Bloody Foothills", 111: "Frigid Highlands", 112: "Arreat Plateau",
    113: "Crystalline Passage", 114: "Frozen River", 115: "Glacial Trail",
    116: "Drifter Cavern", 117: "Frozen Tundra", 118: "The Ancients' Way",
    119: "Icy Cellar", 120: "Arreat Summit", 121: "Nihlathak's Temple",
    122: "Halls of Anguish", 123: "Halls of Pain", 124: "Halls of Vaught",
    125: "Abaddon", 126: "Pit of Acheron", 127: "Infernal Pit",
    128: "Worldstone Keep Level 1",
    129: "Worldstone Keep Level 2", 130: "Worldstone Keep Level 3",
    131: "Throne of Destruction", 132: "The Worldstone Chamber",
}


def act_of(level: Optional[int]) -> Optional[int]:
    """Act of a Levels.txt id (1-39 Act 1, 40-74 Act 2, 75-102 Act 3,
    103-108 Act 4, 109-136 Act 5)."""
    if level is None or level < 1:
        return None
    for act, last in ((1, 39), (2, 74), (3, 102), (4, 108), (5, 136)):
        if level <= last:
            return act
    return None


def level_name(no: Optional[int]) -> str:
    if no is None:
        return "?"
    return LEVEL_NAMES.get(no, f"level {no}")


@dataclass
class RoomRect:
    addr: int                # Room2
    level: int
    x: int                   # world units
    y: int
    w: int
    h: int

    @property
    def center(self) -> Tuple[float, float]:
        return self.x + self.w / 2.0, self.y + self.h / 2.0

    def contains(self, wx: float, wy: float) -> bool:
        return self.x <= wx < self.x + self.w and self.y <= wy < self.y + self.h


@dataclass
class Preset:
    type: int                # 1 monster, 2 object
    cls: int
    x: float                 # world units
    y: float
    room: int                # Room2


@dataclass
class LocalMap:
    """Collision of the loaded rooms around the player, one cell per world
    unit. walk[y, x] is True where the character can stand."""
    x0: int
    y0: int
    walk: np.ndarray         # bool (h, w)
    level: np.ndarray        # int16 (h, w); -1 where no room is loaded
    rooms: List[RoomRect]
    shot: Optional[np.ndarray] = None   # bool: BLOCK_MISSILE clear

    @property
    def h(self) -> int:
        return self.walk.shape[0]

    @property
    def w(self) -> int:
        return self.walk.shape[1]

    def cell(self, wx: float, wy: float) -> Optional[Tuple[int, int]]:
        cx, cy = int(wx) - self.x0, int(wy) - self.y0
        if 0 <= cx < self.w and 0 <= cy < self.h:
            return cx, cy
        return None

    def world(self, cx: int, cy: int) -> Tuple[float, float]:
        return self.x0 + cx + 0.5, self.y0 + cy + 0.5


class MapReader:
    """Level number, level rectangles/rooms and local collision."""

    MAX_NEAR = 64
    MAX_ROOMS = 2000
    MAX_LEVELS = 256
    MAX_PRESETS = 128         # per room
    LOCAL_REACH = 200         # world units from the player's room: the map
    PRESET_TTL = 1.0          # s: rooms' lists fill in as the level loads

    def __init__(self, reader: D2RReader):
        self.r = reader
        self.src = reader.src
        self._coll_cache: Dict[Tuple[int, int, int], np.ndarray] = {}
        self._rooms_cache: Dict[int, List[RoomRect]] = {}
        self._levelno_cache: Dict[int, int] = {}
        self._last_act: Optional[int] = None
        self._preset_cache: Dict[int, Tuple[float, List[Preset]]] = {}
        self.last_error = ""

    def reset(self) -> None:
        """Forget cached rooms/levels (new game: addresses get reused)."""
        self._coll_cache.clear()
        self._rooms_cache.clear()
        self._levelno_cache.clear()
        self._preset_cache.clear()

    def game_key(self) -> Optional[Tuple[int, int]]:
        """(player address, map seed) -- changes with every new game."""
        p = self.r.player()
        lvl = self.level_addr()
        seed = self.src.u32(lvl + 0x20) if lvl else None
        if p is None or seed is None:
            return None
        return p.addr, seed

    # ---- pointers ------------------------------------------------------

    def player_room1(self) -> Optional[int]:
        p = self.r.player()
        if p is None:
            return None
        path = self.src.pointer(p.addr + U_PATH)
        return self.src.pointer(path + PATH_ROOM1) if path else None

    def _room2_level(self, room2: int) -> Optional[int]:
        return self.src.pointer(room2 + R2_LEVEL) if room2 else None

    def level_no(self, level_addr: int) -> Optional[int]:
        if not level_addr:
            return None
        no = self._levelno_cache.get(level_addr)
        if no is None:
            no = self.src.u32(level_addr + LV_NO)
            if no is None or not 0 < no < 200:
                return None
            self._levelno_cache[level_addr] = no
        return no

    def level_addr(self) -> Optional[int]:
        room1 = self.player_room1()
        room2 = self.src.pointer(room1 + R1_ROOM2) if room1 else None
        return self._room2_level(room2)

    def area(self) -> Optional[int]:
        """Levels.txt id of the level the player is standing in.

        Always read fresh, never from the cache. The game frees an act's
        Level structs when the player moves to another act in the same game
        and reuses their addresses, so a number cached by address can name
        the wrong level: on 2026-11-26 Sparky's Act 4/5 town and fields were
        logged as Kurast Docks and Frozen River. When the fresh number
        disagrees with the cache, or the act changes, every cached map read
        is dropped.

        While the reader process runs (memory/world_proc.py) its number is
        used when it is fresh and was read in the Room1 she stands in now
        -- a room lies in one level, so it is that level: two reads here
        instead of five (area() was 3% of the bot thread, PROFILE
        2026-12-19 19:14 MT)."""
        wa = getattr(self.r, "_world_area", None)
        if wa is not None and getattr(self.r, "world_live", False):
            import time as _time
            if _time.monotonic() - wa[0] <= getattr(
                    self.r, "WORLD_MAX_AGE", 0.12):
                try:
                    room1 = self.player_room1()
                except Exception:
                    room1 = None
                if room1 and room1 == wa[2]:
                    no = wa[1]
                    act = act_of(no)
                    if self._last_act is not None and act != self._last_act:
                        self.reset()
                    self._last_act = act
                    return no
        try:
            addr = self.level_addr() or 0
            if not addr:
                return None
            no = self.src.u32(addr + LV_NO)
            if no is None or not 0 < no < 200:
                return None
            act = act_of(no)
            cached = self._levelno_cache.get(addr)
            if (cached is not None and cached != no) or (
                    self._last_act is not None and act != self._last_act):
                self.reset()
            self._last_act = act
            self._levelno_cache[addr] = no
            return no
        except Exception as exc:                 # never fatal
            self.last_error = str(exc)
            return None

    def in_town(self) -> Optional[bool]:
        a = self.area()
        return None if a is None else a in TOWNS

    # ---- levels ----------------------------------------------------------

    def level_rect(self, level_addr: int) -> Optional[Tuple[int, int, int, int]]:
        raw = self.src.read_or_none(level_addr + LV_TILES, 16)
        if raw is None or len(raw) < 16:
            return None
        x, y, w, h = struct.unpack("<4I", raw)
        if not (0 < w <= 2000 and 0 < h <= 2000):
            return None
        return x * TILE, y * TILE, w * TILE, h * TILE

    def levels(self) -> Dict[int, int]:
        """level number -> Level address, for every level we can reach from
        the current one: the act's level list plus levels of rooms adjacent
        to the current level's rooms."""
        out: Dict[int, int] = {}
        start = self.level_addr()
        if not start:
            return out
        a, seen = start, set()
        while a and a not in seen and len(seen) < self.MAX_LEVELS:
            seen.add(a)
            no = self.level_no(a)
            if no:
                out.setdefault(no, a)
            a = self.src.pointer(a + LV_NEXT)
        # Neighbours of the current level's rooms (catches levels that sit
        # before the current one in the list).
        for room in self.level_rooms(start):
            for n2 in self._near_room2(room.addr):
                lv = self._room2_level(n2)
                no = self.level_no(lv) if lv else None
                if no and no not in out:
                    out[no] = lv
        return out

    def _near_room2(self, room2: int) -> List[int]:
        arr = self.src.pointer(room2 + R2_NEAR)
        n = self.src.u32(room2 + R2_NNEAR)
        if not arr or n is None or not 0 < n <= self.MAX_NEAR:
            return []
        raw = self.src.read_or_none(arr, n * 8)
        if raw is None or len(raw) < n * 8:
            return []
        return [p for p in struct.unpack(f"<{n}Q", raw) if p]

    def level_rooms(self, level_addr: int) -> List[RoomRect]:
        """Every Room2 of a level (its whole layout, loaded or not)."""
        if not level_addr:
            return []
        cached = self._rooms_cache.get(level_addr)
        if cached is not None:
            return cached
        no = self.level_no(level_addr)
        out: List[RoomRect] = []
        room = self.src.pointer(level_addr + LV_ROOM2_FIRST)
        seen = set()
        while room and room not in seen and len(out) < self.MAX_ROOMS:
            seen.add(room)
            raw = self.src.read_or_none(room, R2_LEVEL + 8)
            if raw is None or len(raw) < R2_LEVEL + 8:
                break
            if struct.unpack_from("<Q", raw, R2_LEVEL)[0] != level_addr:
                break                              # list left this level
            x, y, w, h = struct.unpack_from("<4I", raw, R2_TILES)
            if 0 < w <= 200 and 0 < h <= 200:
                out.append(RoomRect(room, no or 0, x * TILE, y * TILE,
                                    w * TILE, h * TILE))
            room = struct.unpack_from("<Q", raw, R2_NEXT)[0]
        if out:
            self._rooms_cache[level_addr] = out
        return out

    # The act's misc data: Room1 +0x48 -> Act, Act +0x70 -> act misc data,
    # +0x120 = the true Tal Rasha tomb (the one the quest log draws the
    # symbol for). Verified live 2026-11-26: read 69 (Tomb 4, the true tomb
    # per the user's quest log) both inside Tomb 4 and inside Tomb 3, so it
    # is not the current level. (+0x874 read 68 in both: something else.)
    ACT_MISC, MISC_STAFF_TOMB, MISC_ALT = 0x70, 0x120, 0x874
    TOMBS = range(66, 73)

    def staff_tomb(self) -> Optional[int]:
        """The true Tal Rasha tomb named by the game's act data, or None."""
        try:
            from .d2r import R1_ACT
            here = self.area()
            if here is None or not 40 <= here <= 74:
                return None             # Act 2 only
            room1 = self.player_room1()
            act = self.src.pointer(room1 + R1_ACT) if room1 else None
            misc = self.src.pointer(act + self.ACT_MISC) if act else None
            if not misc:
                return None
            v = self.src.u32(misc + self.MISC_STAFF_TOMB)
            alt = self.src.u32(misc + self.MISC_ALT)
        except Exception:
            return None
        if v is None or v not in self.TOMBS:
            return None
        logger.info("TOMB: act data +0x120 = %s, +0x874 = %s (in %s)", v,
                    alt, level_name(here))
        return v

    def room_piece(self, room: RoomRect) -> Optional[int]:
        """The layout piece (LvlPrest def) the room is built from."""
        ptr = self.src.pointer(room.addr + R2_PIECE)
        v = self.src.u32(ptr) if ptr else None
        return v if v is not None and 0 < v < 5000 else None

    # ---- preset units ----------------------------------------------------

    def room_presets(self, room: RoomRect) -> List[Preset]:
        """The preset units the game has filled in for this room."""
        out: List[Preset] = []
        ptr = self.src.pointer(room.addr + R2_PRESET)
        seen = set()
        while ptr and ptr not in seen and len(out) < self.MAX_PRESETS:
            seen.add(ptr)
            raw = self.src.read_or_none(ptr, PU_Y + 4)
            if raw is None or len(raw) < PU_Y + 4:
                break
            cls, px = struct.unpack_from("<2I", raw, PU_CLS)
            typ, py = struct.unpack_from("<2I", raw, PU_TYPE)
            # sanity: a preset lies inside (or on the edge of) its room
            if typ in (PRESET_MONSTER, PRESET_OBJECT) and cls < 2000 \
                    and px <= room.w + TILE and py <= room.h + TILE:
                out.append(Preset(typ, cls, room.x + px, room.y + py,
                                  room.addr))
            ptr = struct.unpack_from("<Q", raw, PU_NEXT)[0]
        return out

    def level_presets(self, level_addr: int) -> List[Preset]:
        """Every preset unit of a level known so far (re-read each second:
        rooms get their lists as the level loads)."""
        import time
        if not level_addr:
            return []
        now = time.monotonic()
        hit = self._preset_cache.get(level_addr)
        if hit is not None and now - hit[0] < self.PRESET_TTL:
            return hit[1]
        out: List[Preset] = []
        for room in self.level_rooms(level_addr):
            try:
                out.extend(self.room_presets(room))
            except Exception as exc:
                logger.debug("presets of room %x: %s", room.addr, exc)
        self._preset_cache[level_addr] = (now, out)
        return out

    def find_presets(self, classes, ptype: int = PRESET_OBJECT,
                     level_addr: Optional[int] = None) -> List[Preset]:
        """Presets of the given classes in this level (or `level_addr`)."""
        classes = set(classes)
        lvl = level_addr or self.level_addr()
        return [pr for pr in self.level_presets(lvl)
                if pr.type == ptype and pr.cls in classes]

    LINK_TOUCH = TILE            # rooms this close share a border

    def level_links(self, level_addr: int) -> Dict[int, str]:
        """Levels this level links to, read from memory: a Room2's near
        list holds the rooms across its borders AND across its entrances
        (stairs, cave mouths). "walk" when a room of the other level
        touches one of ours, else "warp". Empty when the level's rooms are
        not in memory."""
        here = self.level_no(level_addr) if level_addr else None
        rooms = self.level_rooms(level_addr) if level_addr else []
        out: Dict[int, str] = {}
        if not here or not rooms:
            return out
        t = self.LINK_TOUCH
        other_rooms: Dict[int, List[RoomRect]] = {}
        rect_of = getattr(self, "_room2_rect", None)
        for room in rooms:
            for n2 in self._near_room2(room.addr):
                lv = self._room2_level(n2)
                no = self.level_no(lv) if lv else None
                if not no or no == here:
                    continue
                if no not in other_rooms:
                    other_rooms[no] = self.level_rooms(lv)
                # the neighbour room itself first: the other level's room
                # list can be empty or partial while the game is still
                # setting it up (2026-12-19: Far Oasis -> Lost City read
                # "walk" at 06:29 MT and was saved as "warp" later, which
                # sent her looking for an entrance that does not exist)
                cand = list(other_rooms[no])
                own = rect_of(n2) if callable(rect_of) else None
                if own is not None:
                    cand.append(own)
                if not cand:
                    continue                  # nothing to tell walk from
                walk = any(room.x - t <= o.x + o.w and o.x - t <= room.x
                           + room.w and room.y - t <= o.y + o.h and o.y - t
                           <= room.y + room.h for o in cand)
                if walk or out.get(no) != "walk":
                    out[no] = "walk" if walk else "warp"
        return out

    def _room2_rect(self, room2: int) -> Optional[RoomRect]:
        """One Room2's rectangle (world units), or None."""
        try:
            raw = self.src.read_or_none(room2, R2_LEVEL + 8)
        except Exception:
            return None
        if raw is None or len(raw) < R2_LEVEL + 8:
            return None
        x, y, w, h = struct.unpack_from("<4I", raw, R2_TILES)
        if not (0 < w <= 200 and 0 < h <= 200):
            return None
        return RoomRect(room2, 0, x * TILE, y * TILE, w * TILE, h * TILE)

    @staticmethod
    def share_edge(a: RoomRect, b: RoomRect) -> bool:
        """Two rooms side by side (a shared edge, not just a corner)."""
        ox = min(a.x + a.w, b.x + b.w) - max(a.x, b.x)
        oy = min(a.y + a.h, b.y + b.h) - max(a.y, b.y)
        if a.x + a.w == b.x or b.x + b.w == a.x:
            return oy > 0
        if a.y + a.h == b.y or b.y + b.h == a.y:
            return ox > 0
        return False

    def room_graph(self, level_addr: int) -> Dict[int, List[RoomRect]]:
        """Room2 -> the rooms of the same level sharing an edge with it.
        A Room2's near list holds every room around it, so the shared
        edges are worked out from the rooms' rectangles."""
        rooms = self.level_rooms(level_addr)
        cache = self.__dict__.setdefault("_graph_cache", {})
        hit = cache.get(level_addr)
        if hit is not None and hit[0] == len(rooms):
            return hit[1]
        graph: Dict[int, List[RoomRect]] = {r.addr: [] for r in rooms}
        for i, a in enumerate(rooms):
            for b in rooms[i + 1:]:
                if self.share_edge(a, b):
                    graph[a.addr].append(b)
                    graph[b.addr].append(a)
        cache[level_addr] = (len(rooms), graph)
        return graph

    def dead_end_rooms(self, level_addr: int) -> List[RoomRect]:
        """Rooms of a level that share an edge with only one other room of
        it: the ends of its branches (the four arm ends of the Arcane
        Sanctuary)."""
        graph = self.room_graph(level_addr)
        return [r for r in self.level_rooms(level_addr)
                if len(graph.get(r.addr, ())) == 1]

    def room_path(self, level_addr: int, start: Tuple[float, float],
                  goal: Tuple[float, float]) -> List[RoomRect]:
        """Rooms from the one at `start` to the one at `goal`, over shared
        edges (breadth first); [] when either is outside the level's rooms
        or no chain of rooms joins them."""
        rooms = self.level_rooms(level_addr)
        a = next((r for r in rooms if r.contains(*start)), None)
        b = next((r for r in rooms if r.contains(*goal)), None)
        if a is None or b is None:
            return []
        if a.addr == b.addr:
            return [a]
        graph = self.room_graph(level_addr)
        prev = {a.addr: None}
        by_addr = {r.addr: r for r in rooms}
        queue = [a.addr]
        while queue:
            cur = queue.pop(0)
            if cur == b.addr:
                break
            for nb in graph.get(cur, ()):
                if nb.addr not in prev:
                    prev[nb.addr] = cur
                    queue.append(nb.addr)
        if b.addr not in prev:
            return []
        path, cur = [], b.addr
        while cur is not None:
            path.append(by_addr[cur])
            cur = prev[cur]
        return list(reversed(path))

    # ---- collision -------------------------------------------------------

    def _room1_collision(self, room1: int, raw1: bytes
                         ) -> Optional[Tuple[RoomRect, np.ndarray]]:
        x, y, w, h = struct.unpack_from("<4I", raw1, R1_RECT)
        if not (0 < w <= 400 and 0 < h <= 400):
            return None
        room2 = struct.unpack_from("<Q", raw1, R1_ROOM2)[0]
        lv = self._room2_level(room2)
        no = self.level_no(lv) if lv else None
        rect = RoomRect(room2, no or -1, x, y, w, h)
        key = (room1, x, y)
        grid = self._coll_cache.get(key)
        if grid is None:
            coll = struct.unpack_from("<Q", raw1, R1_COLL)[0]
            hdr = self.src.read_or_none(coll, COLL_MAP + 8) if coll else None
            if hdr is None or len(hdr) < COLL_MAP + 8:
                return None
            cx, cy, cw, ch = struct.unpack_from("<4I", hdr, COLL_RECT)
            if (cx, cy, cw, ch) != (x, y, w, h):
                return None                        # not this room's map
            pmap = struct.unpack_from("<Q", hdr, COLL_MAP)[0]
            data = self.src.read_or_none(pmap, w * h * 2) if pmap else None
            if data is None or len(data) < w * h * 2:
                return None
            grid = np.frombuffer(data, dtype="<u2").reshape(h, w).copy()
            if len(self._coll_cache) > 400:
                self._coll_cache.clear()
            self._coll_cache[key] = grid
        return rect, grid

    WORLD_MAP_MAX_AGE = 0.4   # s: the reader process's map is used this fresh

    def local_map(self) -> Optional[LocalMap]:
        """Collision around the player: the reader process's reading when
        it is fresh and of the room she stands in (memory/world_map.py),
        else read here. Timed (bot/looptime.py, "map")."""
        import time as _time
        from .. import looptime
        t0 = _time.perf_counter()
        try:
            wm = getattr(self.r, "_world_map", None)
            if wm is not None and getattr(self.r, "world_live", False) \
                    and _time.monotonic() - wm[0] <= self.WORLD_MAP_MAX_AGE:
                room1 = self.player_room1()
                if room1 is not None and room1 == wm[2]:
                    self.r._world_map_used = getattr(
                        self.r, "_world_map_used", 0) + 1
                    from .world_map import copy_map
                    return copy_map(wm[1])
            if getattr(self.r, "world_live", False):
                self.r._world_map_missed = getattr(
                    self.r, "_world_map_missed", 0) + 1
            return self._local_map()
        finally:
            looptime.add("map", _time.perf_counter() - t0)

    def _local_map(self) -> Optional[LocalMap]:
        room1 = self.player_room1()
        if not room1:
            self.last_error = "no player room"
            return None
        near = self.src.pointer(room1 + R1_NEAR)
        n = self.src.u32(room1 + R1_NNEAR)
        rooms = [room1]
        if near and n and 0 < n <= self.MAX_NEAR:
            raw = self.src.read_or_none(near, n * 8)
            if raw and len(raw) >= n * 8:
                rooms = [p for p in struct.unpack(f"<{n}Q", raw) if p]
                if room1 not in rooms:
                    rooms.append(room1)
        parts = []
        mine = None
        for r1 in rooms:
            raw1 = self.src.read_or_none(r1, R1_RECT + 16)
            if raw1 is None or len(raw1) < R1_RECT + 16:
                continue
            got = self._room1_collision(r1, raw1)
            if got:
                parts.append(got)
                if r1 == room1:
                    mine = got[0]
        if not parts:
            self.last_error = "no collision maps"
            return None
        # The near list also holds rooms across an entrance -- in a Tal
        # Rasha tomb that is the Canyon, ~10000 units away: the map then was
        # 10280 x 3000 cells and one distance field took 50 s (2026-11-26
        # 16:57, the "frozen in the tomb" stalls). Only rooms close to ours.
        if mine is None:
            mine = parts[0][0]

        def gap(r: RoomRect) -> float:
            dx = max(mine.x - (r.x + r.w), r.x - (mine.x + mine.w), 0)
            dy = max(mine.y - (r.y + r.h), r.y - (mine.y + mine.h), 0)
            return max(dx, dy)
        parts = [(r, g) for r, g in parts if gap(r) <= self.LOCAL_REACH]
        x0 = min(r.x for r, _ in parts)
        y0 = min(r.y for r, _ in parts)
        x1 = max(r.x + r.w for r, _ in parts)
        y1 = max(r.y + r.h for r, _ in parts)
        walk = np.zeros((y1 - y0, x1 - x0), dtype=bool)
        shot = np.zeros((y1 - y0, x1 - x0), dtype=bool)
        level = np.full((y1 - y0, x1 - x0), -1, dtype=np.int16)
        for r, g in parts:
            sl = (slice(r.y - y0, r.y - y0 + r.h), slice(r.x - x0, r.x - x0 + r.w))
            walk[sl] = ((g & BLOCK_WALK) == 0) & (g != NO_DATA)
            shot[sl] = ((g & BLOCK_MISSILE) == 0) & (g != NO_DATA)
            level[sl] = r.level
        return LocalMap(x0, y0, walk, level, [r for r, _ in parts], shot)
