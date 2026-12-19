"""
Everything a unit owns, from memory: equipped, bag, belt, stash, cube --
by walking the unit's own inventory list. Works for the player and for a
vendor NPC (whose list holds the trade window's stock).

Why not the unit pool: on 2026-11-15 the pool listing (filtered to the
player's "side") showed only some of the carried items (cap, armor and
staff were missing). The inventory list is the game's own record.

Layout (build 7f2b08c15c71555c):
  unit        +0x90            -> Inventory
  Inventory   +0x10 / +0x18    first / last item unit
  item unit   +0x0C mode       0 stored (grid), 1 equipped, 2 belt,
                               3 ground, 4 cursor          (verified 11:45)
  ItemData    +0x00 u32 quality, +0x18 u32 flags
              +0x54 u8 body location (1 head .. 10 gloves)
              +0x55 u8 page (0 = bag, 4 = stash: personal, shared and
                    stacking tabs, verified 2026-12-18)
              +0x9C u8 count of a stacking-tab slot item (see below)
              +0xA0 owning Inventory, +0xA8 previous, +0xB0 next item
  item path   +0x10/+0x14: grid cell (stored), body location (equipped),
              belt slot 0..15 (belt; row = slot // 4)      (verified 11:45)
  stats 72/73 = durability current/max; 0/x means BROKEN (gives nothing)

Item sizes and requirements come from the game's own ItemsTxt, dumped
from memory once (item_table.py).
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from .d2r import (D2RReader, FIXED_POINT, SL_BASE, SL_BASE_N, SL_FULL,
                  SL_FULL_N, SL_OWNER, U_DATA, U_PATH, U_STATS,
                  stat_list_head)
from .item_table import ROWS

U_INVENTORY = 0x90
INV_FIRST, INV_LAST = 0x10, 0x18
ID_QUALITY, ID_FLAGS, ID_BODYLOC, ID_PAGE = 0x00, 0x18, 0x54, 0x55
ID_INV, ID_PREV, ID_NEXT = 0xA0, 0xA8, 0xB0

MODE_STORED, MODE_EQUIP, MODE_BELT, MODE_GROUND, MODE_CURSOR = 0, 1, 2, 3, 4
PAGE_BAG = 0
PAGE_NONE = 0xFF

BODY_SLOTS = {1: "head", 2: "neck", 3: "torso", 4: "right_hand",
              5: "left_hand", 6: "right_ring", 7: "left_ring", 8: "belt",
              9: "feet", 10: "gloves"}
SLOT_BODY = {v: k for k, v in BODY_SLOTS.items()}

Q_LOW, Q_NORMAL, Q_SUPERIOR, Q_MAGIC, Q_SET, Q_RARE, Q_UNIQUE, Q_CRAFTED = \
    1, 2, 3, 4, 5, 6, 7, 8
QUALITY_NAMES = {1: "low", 2: "normal", 3: "superior", 4: "magic", 5: "set",
                 6: "rare", 7: "unique", 8: "crafted"}

STAT_DUR, STAT_MAXDUR = 72, 73
STAT_DEFENSE = 31
STAT_QUANTITY = 70
STAT_SOCKETS = 194
F_IDENTIFIED, F_SOCKETED, F_ETHEREAL, F_RUNEWORD = 0x10, 0x800, 0x400000, 0x4000000

BAG_W, BAG_H = 10, 4
STASH_W, STASH_H = 10, 10

# ---- item table ------------------------------------------------------------
FIRST_ARMOR, FIRST_MISC = 306, 508   # weapons 0..305, armor 306..507

# item type -> body slots it can go in (types of this build's ItemTypes)
TYPE_SLOTS: Dict[int, Tuple[str, ...]] = {
    37: ("head",), 72: ("head",), 73: ("head",), 76: ("head",),
    3: ("torso",),
    2: ("left_hand",), 70: ("left_hand",), 71: ("left_hand",),
    5: ("left_hand",), 6: ("left_hand",),          # quivers
    16: ("gloves",), 15: ("feet",), 19: ("belt",),
    10: ("right_ring", "left_ring"), 12: ("neck",),
}
CLASS_ONLY_TYPES = {69: "sorceress", 70: "necromancer", 71: "paladin",
                    72: "barbarian", 73: "druid", 68: "assassin",
                    89: "assassin", 86: "amazon", 87: "amazon",
                    88: "amazon"}
HP_POT, MP_POT, RV_POT = 77, 78, 79
POTION_TYPES = {HP_POT: "hp", MP_POT: "mp", RV_POT: "rv"}
T_RUNE, T_JEWEL, T_TOME, T_SCROLL, T_KEY, T_GOLD = 75, 58, 18, 22, 41, 4
GEM_TYPES = {97, 98, 99, 100, 101, 102, 103}
CHARM_TYPES = {83, 84, 85}
THROW_POTION_TYPE = 38
BOW_TYPES = {27, 35, 86}

# belt rows by belt code (sash/light belt 2, belt/heavy 3, plated+ 4)
BELT_ROWS = {"lbl": 2, "vbl": 2, "mbl": 3, "tbl": 3, "hbl": 4,
             "zlb": 3, "zvb": 3, "zmb": 4, "ztb": 4, "zhb": 4,
             "ulc": 4, "uvc": 4, "umc": 4, "utc": 4, "uhc": 4}


@dataclass(frozen=True)
class ItemInfo:
    cls: int
    code: str
    type: int
    w: int
    h: int
    level_req: int
    str_req: int
    dex_req: int
    max_dur: int
    min_ac: int
    max_ac: int
    dmg1: Tuple[int, int]
    dmg2: Tuple[int, int]

    @property
    def known_size(self) -> bool:
        return self.w > 0 and self.h > 0

    @property
    def category(self) -> str:
        if self.cls < FIRST_ARMOR:
            return "weapon"
        if self.cls < FIRST_MISC:
            return "armor"
        return "misc"

    @property
    def slots(self) -> Tuple[str, ...]:
        if 508 <= self.cls <= 522:
            return ("left_hand",)
        if self.type in TYPE_SLOTS:
            return TYPE_SLOTS[self.type]
        if self.category == "weapon" and self.type != THROW_POTION_TYPE:
            return ("right_hand",)
        return ()

    @property
    def two_handed(self) -> bool:
        return (self.category == "weapon" and self.dmg1 == (0, 0)
                and self.dmg2 != (0, 0))

    @property
    def class_only(self) -> Optional[str]:
        if 508 <= self.cls <= 522:
            return "warlock"
        return CLASS_ONLY_TYPES.get(self.type)

    @property
    def potion(self) -> Optional[str]:
        return POTION_TYPES.get(self.type)


UNKNOWN = ItemInfo(-1, "?", -1, 0, 0, 0, 0, 0, 0, 0, 0, (0, 0), (0, 0))


def item_info(cls: Optional[int]) -> ItemInfo:
    if cls is None or not 0 <= cls < len(ROWS):
        return UNKNOWN
    r = ROWS[cls]
    return ItemInfo(cls, r[0], r[1], r[2], r[3], r[4], r[5], r[6], r[7],
                    r[8], r[9], (r[10], r[11]), (r[12], r[13]))


def code_to_cls(code: str) -> Optional[int]:
    for i, r in enumerate(ROWS):
        if r[0] == code:
            return i
    return None


# ---- items -----------------------------------------------------------------

@dataclass
class OwnedItem:
    addr: int
    cls: int
    id: int
    mode: int
    quality: int
    flags: int
    body: int
    page: int
    x: int
    y: int
    stats: Dict[int, int] = field(default_factory=dict)
    # (stat id, layer) -> value, for stats whose layer matters (skills)
    layered: Dict[Tuple[int, int], int] = field(default_factory=dict)

    @property
    def info(self) -> ItemInfo:
        return item_info(self.cls)

    @property
    def location(self) -> str:
        if self.mode == MODE_EQUIP:
            return "equipped"
        if self.mode == MODE_BELT:
            return "belt"
        if self.mode == MODE_CURSOR:
            return "cursor"
        if self.mode == MODE_GROUND:
            return "ground"
        if self.page == PAGE_BAG:
            return "bag"
        return f"page{self.page}"   # stash / cube (numbers unverified)

    @property
    def slot(self) -> Optional[str]:
        if self.mode != MODE_EQUIP:
            return None
        return BODY_SLOTS.get(self.body) or BODY_SLOTS.get(self.x)

    @property
    def belt_slot(self) -> Optional[int]:
        return self.x if self.mode == MODE_BELT else None

    @property
    def identified(self) -> bool:
        return bool(self.flags & F_IDENTIFIED)

    @property
    def socketed(self) -> bool:
        return bool(self.flags & F_SOCKETED)

    @property
    def ethereal(self) -> bool:
        return bool(self.flags & F_ETHEREAL)

    @property
    def runeword(self) -> bool:
        return bool(self.flags & F_RUNEWORD)

    @property
    def sockets(self) -> int:
        return self.stats.get(STAT_SOCKETS, 0)

    @property
    def durability(self) -> Optional[Tuple[int, int]]:
        if STAT_MAXDUR in self.stats:
            return self.stats.get(STAT_DUR, 0), self.stats[STAT_MAXDUR]
        return None

    @property
    def broken(self) -> bool:
        d = self.durability
        return bool(d and d[1] > 0 and d[0] <= 0)

    @property
    def worn_pct(self) -> float:
        """Durability used up, 0..1 (0 for items without durability)."""
        d = self.durability
        if not d or d[1] <= 0:
            return 0.0
        return max(0.0, 1.0 - d[0] / d[1])

    @property
    def quantity(self) -> int:
        return self.stats.get(STAT_QUANTITY, 0)

    @property
    def size(self) -> Tuple[int, int]:
        i = self.info
        return (i.w, i.h) if i.known_size else (1, 1)

    def describe(self) -> str:
        i = self.info
        q = QUALITY_NAMES.get(self.quality, str(self.quality))
        where = self.slot or self.location
        extra = "" if self.identified or self.quality < Q_MAGIC else " unid"
        if self.broken:
            extra += " BROKEN"
        return f"{q} {i.code}#{self.id}@{where}{extra}"

    def as_dict(self) -> dict:
        return {"cls": self.cls, "code": self.info.code, "id": self.id,
                "mode": self.mode, "quality": self.quality,
                "flags": hex(self.flags), "location": self.location,
                "slot": self.slot, "page": self.page, "grid": [self.x, self.y],
                "identified": self.identified, "broken": self.broken,
                "durability": self.durability,
                "stats": {str(k): v for k, v in self.stats.items()},
                "layered": {f"{s}:{l}": v for (s, l), v in self.layered.items()}}


LAYERED_STATS = {83, 97, 107, 126, 188, 195, 196, 197, 198, 199, 201, 204}


def _stat_entries(reader: D2RReader, unit_addr: int
                  ) -> Tuple[Dict[int, int], Dict[Tuple[int, int], int]]:
    """Plain stats (layer 0) and layered stats (skills etc.) of a unit."""
    src = reader.src
    statlist = src.pointer(unit_addr + U_STATS)
    if not statlist:
        return {}, {}
    head = stat_list_head(src, statlist)      # one read for the header
    if head is not None:
        if head[0] != unit_addr:
            return {}, {}
        lists = [head[1], head[2]]
    else:
        if src.pointer(statlist + SL_OWNER) != unit_addr:
            return {}, {}
        lists = [(src.pointer(statlist + o), src.u32(statlist + c))
                 for o, c in ((SL_BASE, SL_BASE_N), (SL_FULL, SL_FULL_N))]
    plain: Dict[int, int] = {}
    layered: Dict[Tuple[int, int], int] = {}
    for arr, n in lists:
        if not arr or n is None or not 0 < n <= 512:
            continue
        raw = src.read_or_none(arr, n * 8)
        if raw is None or len(raw) < n * 8:
            continue
        for i in range(n):
            layer, sid, val = struct.unpack_from("<HHi", raw, i * 8)
            if sid in FIXED_POINT:
                val >>= 8
            if layer == 0 and sid not in LAYERED_STATS:
                plain[sid] = val
            else:
                layered[(sid, layer)] = val
    return plain, layered


def items_of(reader: D2RReader, owner_addr: int, limit: int = 400
             ) -> List[OwnedItem]:
    """Walk a unit's inventory list. Empty list if it cannot be read."""
    src = reader.src
    inv = src.pointer(owner_addr + U_INVENTORY)
    if not inv:
        return []
    item = src.pointer(inv + INV_FIRST)
    out: List[OwnedItem] = []
    seen = set()
    while item and item not in seen and len(out) < limit:
        seen.add(item)
        got = _item_at(reader, item)
        if got is None:
            break
        it, owner_inv, nxt = got
        if owner_inv != inv:
            break                      # left this inventory: list is stale
        out.append(it)
        item = nxt
    return out


def _item_at(reader: D2RReader, item: int):
    """(OwnedItem, its inventory pointer, next item in that list) for the
    item unit at `item`, or None."""
    src = reader.src
    hdr = src.read_or_none(item, U_PATH + 8)
    if hdr is None or len(hdr) < U_PATH + 8:
        return None
    utype, cls, uid, mode = struct.unpack_from("<IIII", hdr, 0)
    if utype != 4:
        return None
    data = struct.unpack_from("<Q", hdr, U_DATA)[0]
    path = struct.unpack_from("<Q", hdr, U_PATH)[0]
    raw = src.read_or_none(data, ID_NEXT + 8) if data else None
    if raw is None or len(raw) < ID_NEXT + 8:
        return None
    x = y = 0
    sp = src.read_or_none(path, 0x18) if path else None
    if sp is not None and len(sp) >= 0x18:
        x, y = struct.unpack_from("<II", sp, 0x10)
    try:
        plain, layered = _stat_entries(reader, item)
    except Exception:
        plain, layered = {}, {}
    it = OwnedItem(
        addr=item, cls=cls, id=uid, mode=mode,
        quality=struct.unpack_from("<I", raw, ID_QUALITY)[0],
        flags=struct.unpack_from("<I", raw, ID_FLAGS)[0],
        body=raw[ID_BODYLOC], page=raw[ID_PAGE], x=x, y=y,
        stats=plain, layered=layered)
    return (it, struct.unpack_from("<Q", raw, ID_INV)[0],
            struct.unpack_from("<Q", raw, ID_NEXT)[0])


def merc_items(reader: D2RReader) -> List[OwnedItem]:
    """The mercenary's items (its inventory list: what it wears)."""
    try:
        u = reader.merc()
    except Exception:
        return []
    return items_of(reader, u.addr) if u is not None else []


def cursor_item(reader: D2RReader) -> Optional[OwnedItem]:
    """The item held on the mouse cursor, or None.

    2026-11-15 16:39 / 16:47: an item on the cursor is NOT in the
    inventory's item list -- it is taken out while it is held. A failed
    identify left a leather armor and an amulet on the cursor; the bot
    could not see them there, and the next click in town (walking to the
    portal) dropped them on the ground. The unit pool still has the item,
    in mode 4 (cursor).

    The scan reads the unit block directly: D2RReader.units() skips units
    without a map position, and a held item has none (17:41 live: every
    "drop" reported "could not pick it up" although the click had worked).

    Every block of the pool is scanned, not only the first: 2026-12-18
    23:31 and 23:46 MT a rune clicked out of the Runes tab (its count went
    down by one) was found neither in the bag nor on the cursor with only
    the first block read; the runeword was given up.
    """
    from .d2r import SLOTS, UNIT_SIZE, U_SIDE
    blocks = []
    try:
        pool = getattr(reader, "_pool_blocks", None)
        blocks = list(pool()) if callable(pool) else []
    except Exception:
        blocks = []
    if not blocks:
        try:
            base = reader.block_base()
            raw = reader.src.read_or_none(base, UNIT_SIZE * SLOTS) if base \
                else None
        except Exception:
            return None
        if not raw:
            return None
        blocks = [(base, raw)]
    for base, raw in blocks:
        for i in range(SLOTS):
            off = i * UNIT_SIZE
            if len(raw) < off + 16:
                break
            t, _c, _uid, mode = struct.unpack_from("<IIII", raw, off)
            if t != 4 or mode != MODE_CURSOR:
                continue
            if not struct.unpack_from("<Q", raw, off + U_SIDE)[0]:
                continue
            got = _item_at(reader, base + off)
            if got is not None:
                return got[0]
    return None


def unit_copies(reader: D2RReader, utype: int, cls: int) -> List[Tuple[int, int]]:
    """(address, side) of every copy of a unit class in the unit pool --
    both the logic and the display copy (reader.units() keeps only one)."""
    base = reader.block_base()
    if not base:
        return []
    raw = reader.src.read_or_none(base, 0x1C0 * 1024)
    if raw is None:
        return []
    out = []
    for i in range(1024):
        off = i * 0x1C0
        t, c = struct.unpack_from("<II", raw, off)
        if t != utype or c != cls:
            continue
        side = struct.unpack_from("<Q", raw, off + 0x20)[0]
        if side:
            out.append((base + off, side))
    return out


ID_OWNER = 0x0C              # owning unit id; -1 for a vendor's stock
F_STORE = 0x2000             # set on items a vendor is selling


def store_item_groups(reader: D2RReader) -> Dict[int, List[OwnedItem]]:
    """All store inventories currently present in the unit pool, keyed by
    their store inventory pointer. Each visited vendor in a game keeps its
    own inventory group (owner id -1, flag 0x2000 for stock)."""
    base = reader.block_base()
    if not base or reader.player() is None:
        return {}
    # Either copy of the game: 14:42 the NPCs (and so, likely, their
    # stores) were only on the side the player copy we read is not on.
    raw = reader.src.read_or_none(base, 0x1C0 * 1024)
    if raw is None:
        return {}
    groups: Dict[int, List[OwnedItem]] = {}
    seen = set()
    for i in range(1024):
        off = i * 0x1C0
        t, cls, uid, mode = struct.unpack_from("<IIII", raw, off)
        if t != 4 or mode != MODE_STORED:
            continue
        data = struct.unpack_from("<Q", raw, off + U_DATA)[0]
        path = struct.unpack_from("<Q", raw, off + U_PATH)[0]
        d = reader.src.read_or_none(data, ID_NEXT + 8) if data else None
        if d is None or len(d) < ID_NEXT + 8:
            continue
        if struct.unpack_from("<i", d, ID_OWNER)[0] != -1:
            continue
        inv = struct.unpack_from("<Q", d, ID_INV)[0]
        if not inv or (inv, uid) in seen:
            continue
        sp = reader.src.read_or_none(path, 0x18) if path else None
        x = y = 0
        if sp is not None and len(sp) >= 0x18:
            x, y = struct.unpack_from("<II", sp, 0x10)
        seen.add((inv, uid))
        try:
            plain, layered = _stat_entries(reader, base + off)
        except Exception:
            plain, layered = {}, {}
        groups.setdefault(inv, []).append(OwnedItem(
            addr=base + off, cls=cls, id=uid, mode=mode,
            quality=struct.unpack_from("<I", d, ID_QUALITY)[0],
            flags=struct.unpack_from("<I", d, ID_FLAGS)[0],
            body=d[ID_BODYLOC], page=d[ID_PAGE], x=x, y=y,
            stats=plain, layered=layered))
    return groups


def store_items(reader: D2RReader) -> List[OwnedItem]:
    """The open trade window's stock. Verified 2026-11-15 13:05 with
    Akara's window open: the stock is NOT in Akara's unit inventory (her
    pointer is 0). The items are ordinary item units in the unit pool,
    owner id -1, flag 0x2000, all pointing at one store inventory; page =
    vendor tab (Misc = 3), grid cell at path +0x10/+0x14 (TP scroll 9,3,
    Identify 9,4, healing 9,6, mana 9,7). Things we sold sit there too,
    without the 0x2000 flag."""
    groups = store_item_groups(reader)
    if not groups:
        return []
    # the open store: the inventory with the most items for sale
    return max(groups.values(),
               key=lambda g: sum(1 for it in g if it.flags & F_STORE))


# ---- stash tabs: shared tabs and the Gems / Materials / Runes tabs -----------
#
# Verified live 2026-12-18 03:40-04:30 ET (build 7f2b08c15c71555c, offline,
# Sparky level 44, through the remote channel, read-only):
#
#  * The shared stash tabs and the stacking tabs are held by hidden PLAYER
#    units (type 0, the character's class and name in PlayerData) in the unit
#    pool next to the real character: side (+0x20) 0, mode 0, an inventory
#    at +0x90. There were 12 of them, 9 empty; the character itself is the
#    one unit with a side (mode 1). Its own inventory still holds the bag
#    (page 0) and the personal stash (page 4).
#  * One proxy holds every stacking-tab slot: ONE item unit per item class
#    (gems, skulls, runes; essences and other materials would sit there too),
#    mode 0, page 4. How many the slot holds is a byte at ItemData+0x9c:
#    gsv 3, glg 4, gsg 4, r12 (Sol) 3, r09 (Ort) 3, r10 (Thul) 2 ... A class
#    whose last one was taken out keeps its slot with 0 (gcy, gcb, r02, r06).
#    pd2-resurrected (stash_stacks.cpp) reads the same byte; D2R refuses a
#    deposit at 99.
#  * The other two proxies with items are shared tabs: ordinary units (count
#    byte 0), e.g. the Insight Colossus Voulge and its socketed runes.
#  * Every count in memory was at least the number of deposits the bot's own
#    logs show for that class (r12 3 >= 2 logged, r09 3 >= 1, glw 2 >= 1 ...).
#
# Gear never goes into a stacking tab, so only misc classes are counted.

ID_TAB_COUNT = 0x9C          # u8: how many a stacking-tab slot item holds
TAB_MAX = 99
PAGE_STASH = 4


def stash_proxies(reader: D2RReader) -> List[int]:
    """Addresses of the hidden player units that hold the shared stash tabs
    and the stacking tabs (type 0, no side, an inventory). Not the
    character: it is the player unit with a side."""
    from .d2r import SLOTS, UNIT_SIZE, U_SIDE
    try:
        blocks = reader._pool_blocks()
    except Exception:
        return []
    me = None
    try:
        p = reader.player()
        me = p.addr if p is not None else None
    except Exception:
        me = None
    out: List[int] = []
    for base, raw in blocks:
        for i in range(SLOTS):
            off = i * UNIT_SIZE
            if len(raw) < off + U_INVENTORY + 8:
                break
            if struct.unpack_from("<I", raw, off)[0] != 0:
                continue
            if struct.unpack_from("<Q", raw, off + U_SIDE)[0]:
                continue
            if not struct.unpack_from("<Q", raw, off + U_INVENTORY)[0]:
                continue
            if base + off == me:
                continue
            out.append(base + off)
    return out


@dataclass
class TabSlot:
    """One stacking-tab slot: the slot item and how many it holds."""
    item: OwnedItem
    count: int

    @property
    def code(self) -> str:
        return self.item.info.code


def stash_tab_slots(reader: D2RReader) -> List[TabSlot]:
    """Every stacking-tab slot item (count 0 included), from the stash
    proxy that holds them. Empty when nothing can be read (no game, the
    stash not loaded yet)."""
    src = reader.src
    out: List[TabSlot] = []
    seen = set()
    for owner in stash_proxies(reader):
        slots: List[TabSlot] = []
        for it in items_of(reader, owner):
            if it.mode != MODE_STORED or it.page != PAGE_STASH:
                continue
            if it.cls < FIRST_MISC or it.addr in seen:
                continue
            data = src.pointer(it.addr + U_DATA)
            raw = src.read_or_none(data + ID_TAB_COUNT, 1) if data else None
            if not raw or raw[0] > TAB_MAX:
                continue
            seen.add(it.addr)
            slots.append(TabSlot(it, raw[0]))
        # The stacking proxy is the one with counted slots. A shared tab's
        # misc items (a charm, a key) read 0 and are not slots.
        if any(s.count > 0 for s in slots):
            out.extend(slots)
    return out


def stash_tab_counts(reader: D2RReader) -> Dict[str, int]:
    """{item code: how many} in the Gems / Materials / Runes stash tabs,
    classes with at least one only. One slot per class; should two copies
    of a slot ever show up, the larger count is kept (never summed)."""
    counts: Dict[str, int] = {}
    for s in stash_tab_slots(reader):
        if s.count > 0:
            counts[s.code] = max(counts.get(s.code, 0), s.count)
    return counts


def vendor_items(reader: D2RReader, npc_cls: int) -> List[OwnedItem]:
    """A vendor's stock while its trade window is open."""
    for addr, _side in unit_copies(reader, 1, npc_cls):
        try:
            items = items_of(reader, addr)
        except Exception:
            items = []
        if items:
            return items
    return store_items(reader)


# ---- the whole picture -----------------------------------------------------

@dataclass
class Inventory:
    items: List[OwnedItem]
    level: int = 1
    strength: int = 0
    dexterity: int = 0
    gold: int = 0
    gold_stash: int = 0
    char_class: str = "sorceress"

    @classmethod
    def read(cls, reader: D2RReader, char_class: str = "sorceress",
             max_age: float = 0.0) -> Optional["Inventory"]:
        """The character's items, read now. max_age > 0: the reader
        process's reading (memory/world_proc.py) up to that old will do --
        for checks that only look (gold, belt, bag room), never for a
        click that is checked against the inventory."""
        if max_age > 0 and getattr(reader, "world_live", False):
            import time as _time
            hit = getattr(reader, "_world_inv", None)
            if hit is not None and hit[1] is not None and \
                    _time.monotonic() - hit[0] <= max_age:
                inv = hit[1]
                return cls(items=list(inv.items), level=inv.level,
                           strength=inv.strength, dexterity=inv.dexterity,
                           gold=inv.gold, gold_stash=inv.gold_stash,
                           char_class=char_class)
        p = reader.player()
        if p is None:
            return None
        s = p.stats
        return cls(items=items_of(reader, p.addr),
                   level=int(s.get(12, 1)), strength=int(s.get(0, 0)),
                   dexterity=int(s.get(2, 0)), gold=int(s.get(14, 0)),
                   gold_stash=int(s.get(15, 0)), char_class=char_class)

    # -- where things are
    def equipped(self) -> Dict[str, OwnedItem]:
        return {i.slot: i for i in self.items if i.slot}

    def in_slot(self, slot: str) -> Optional[OwnedItem]:
        return self.equipped().get(slot)

    def bag(self) -> List[OwnedItem]:
        return [i for i in self.items if i.location == "bag"]

    def belt(self) -> Dict[int, OwnedItem]:
        return {i.x: i for i in self.items if i.mode == MODE_BELT}

    def stored_elsewhere(self) -> List[OwnedItem]:
        return [i for i in self.items if i.location.startswith("page")]

    # -- gold
    @property
    def gold_cap(self) -> int:
        return max(1, self.level) * 10000

    @property
    def total_gold(self) -> int:
        return int(self.gold or 0) + int(self.gold_stash or 0)

    # -- bag space
    def bag_grid(self) -> List[List[Optional[OwnedItem]]]:
        g: List[List[Optional[OwnedItem]]] = [[None] * BAG_W
                                              for _ in range(BAG_H)]
        for it in self.bag():
            w, h = it.size
            for yy in range(it.y, min(BAG_H, it.y + h)):
                for xx in range(it.x, min(BAG_W, it.x + w)):
                    if 0 <= xx < BAG_W and 0 <= yy < BAG_H:
                        g[yy][xx] = it
        return g

    def bag_free_cells(self) -> int:
        return sum(1 for row in self.bag_grid() for c in row if c is None)

    def find_bag_space(self, w: int, h: int) -> Optional[Tuple[int, int]]:
        g = self.bag_grid()
        for x in range(BAG_W - w + 1):
            for y in range(BAG_H - h + 1):
                if all(g[yy][xx] is None for yy in range(y, y + h)
                       for xx in range(x, x + w)):
                    return x, y
        return None

    # -- belt
    @property
    def belt_rows(self) -> int:
        b = self.in_slot("belt")
        return BELT_ROWS.get(b.info.code, 2) if b else 1

    def belt_columns(self) -> List[List[OwnedItem]]:
        cols: List[List[OwnedItem]] = [[] for _ in range(4)]
        for slot, it in sorted(self.belt().items()):
            cols[slot % 4].append(it)
        return cols

    def potions(self, where: str = "all") -> Dict[str, int]:
        """Potion counts by kind: 'belt', 'bag' or 'all'."""
        out = {"hp": 0, "mp": 0, "rv": 0}
        for it in self.items:
            kind = it.info.potion
            if not kind:
                continue
            if where == "belt" and it.mode != MODE_BELT:
                continue
            if where == "bag" and it.location != "bag":
                continue
            if where == "all" and it.location not in ("bag", "belt"):
                continue
            out[kind] += 1
        return out

    def belt_free(self) -> int:
        return self.belt_rows * 4 - len(self.belt())

    def tome(self, code: str) -> Optional[OwnedItem]:
        for it in self.bag():
            if it.info.code == code:
                return it
        return None

    def charges(self, tome_code: str, scroll_code: str) -> int:
        n = sum(1 for it in self.bag() if it.info.code == scroll_code)
        t = self.tome(tome_code)
        return n + (t.quantity if t else 0)

    def summary(self) -> dict:
        eq = self.equipped()
        return {
            "level": self.level, "gold": self.gold, "gold_cap": self.gold_cap,
            "equipped": {k: v.describe() for k, v in sorted(eq.items())},
            "bag_free": self.bag_free_cells(),
            "belt": f"{len(self.belt())}/{self.belt_rows * 4}",
            "potions_belt": self.potions("belt"),
            "potions_all": self.potions("all"),
            "tp": self.charges("tbk", "tsc"),
            "id": self.charges("ibk", "isc"),
            "bag": [i.describe() for i in self.bag()],
            "other": [i.describe() for i in self.stored_elsewhere()],
        }
