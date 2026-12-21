"""
Walking with the game's own map: leave town, sweep a level room by room,
go to the next level, and go to monsters -- planned on the collision map of
the loaded rooms (bot/memory/d2r_map.py), executed with ordinary clicks.

Why this exists: on 2026-11-15 the screen-based explorer walked the
character back into the Rogue Encampment and then spent 70+ "runs" pressing
it against the palisade next to Charsi, because nothing told it which area
it was in or where the walls were. Memory tells us both.

Plan per step:
  1. read the collision of the loaded rooms (about 120x120 world units),
  2. flood-fill a distance field from the player over walkable cells
     (shrunk by one cell so paths keep off walls),
  3. pick a goal cell -- the target itself if it is in the loaded area and
     reachable, otherwise the reachable cell that best trades closeness to
     the target against path length and against places we keep revisiting,
  4. walk back down the distance field to get the path, and click the
     farthest point on it that is in a straight walkable line and on
     screen. Teleport replaces the click when the skill is learned and we
     are not in town.

Nothing here writes memory or injects anything; it only decides where to
click.
"""

from __future__ import annotations

import contextlib
import hashlib
import math
import random
import time
from collections import Counter, OrderedDict
from dataclasses import dataclass, field
from typing import Callable, Dict, FrozenSet, List, Optional, Set, Tuple

import numpy as np

from ..config import BotConfig
from .. import looptime as _looptime
from ..logkit import get_logger
from .d2r import D2RReader, LEVEL, MANA, MAXMANA, UNIT_MONSTER, UNIT_OBJECT
from .. import tuning
from ..lvlwarp_table import warp_select_box
from .d2r_map import (TOWN_EXIT, TOWNS, LocalMap, MapReader, RoomRect,
                      level_name)

logger = get_logger("memory.d2r_nav")

Cell = Tuple[int, int]

# Act 1..5 wilderness, in the order a levelling character clears them.
NEXT_LEVEL = {2: 3, 3: 4, 4: 5, 5: 6, 6: 7,
              41: 42, 42: 43, 76: 77, 77: 78,
              104: 105, 105: 106, 110: 111, 111: 112}

# Side areas lead nowhere new: once cleared, walk back to where they hang
# off the main path (2026-11-15 13:19: the bot re-swept an empty Burial
# Grounds every few seconds because it had no "next" level).
SIDE_RETURN = {17: 3, 8: 2, 9: 3, 13: 9, 18: 17, 19: 17, 10: 4, 14: 10,
               11: 6, 15: 11, 12: 7, 16: 12}

# Levels joined by a walkable border (no cave entrance or waypoint needed).
# Phase 2 (2026-11-22): checked against Levels.txt; added the missing way
# back from Barracks, Valley of Snakes, Travincal and Ancients' Way, and the
# Frozen Tundra -> Ancients' Way border. Arreat Plateau -> Crystalline
# Passage moved to WARP_LINKS (it is a cave entrance).
WALK_LINKS = {1: [2], 2: [1, 3], 3: [2, 4, 17], 4: [3], 17: [3],
              5: [6], 6: [5, 7], 7: [6, 26], 26: [7, 27], 27: [26, 28],
              28: [27],
              40: [41], 41: [40, 42], 42: [41, 43], 43: [42, 44],
              44: [43, 45], 45: [44],
              75: [76], 76: [75, 77], 77: [76, 78],
              78: [77, 79], 79: [78, 80], 80: [79, 81], 81: [80, 82],
              82: [81, 83], 83: [82],
              103: [104], 104: [103, 105], 105: [104, 106],
              106: [105, 107], 107: [106, 108], 108: [107],
              109: [110], 110: [109, 111], 111: [110, 112],
              112: [111], 117: [118], 118: [117]}


# Tal Rasha's seven tombs hang off the Canyon of the Magi. Only one of them
# (the "true" tomb, random per game) leads on to Duriel's Lair, so the link
# to the lair is not in the table: it is added per game by set_true_tomb()
# once memory has shown which tomb it is (find_true_tomb below).
CANYON_OF_THE_MAGI = 46
TAL_RASHA_TOMBS = tuple(range(66, 73))
DURIELS_LAIR = 73

# Cave and dungeon entrances, tower doors and stairs: WARPS, not walkable
# borders. The character clicks the entrance (a tile unit, type 5) and the
# game moves it to the other level. Acts 1-5 (Levels.txt ids).
WARP_LINKS = {2: [8], 8: [2], 3: [9], 9: [3, 13], 13: [9],
              17: [18, 19], 18: [17], 19: [17],
              4: [10], 10: [4, 5, 14], 5: [10], 14: [10],
              6: [11, 20], 11: [6, 15], 15: [11],
              20: [6, 21], 21: [20, 22], 22: [21, 23], 23: [22, 24],
              24: [23, 25], 25: [24],
              7: [12], 12: [7, 16], 16: [12],
              27: [28], 28: [27, 29], 29: [28, 30], 30: [29, 31],
              31: [30, 32], 32: [31],
              33: [34], 34: [33, 35], 35: [34, 36], 36: [35, 37], 37: [36],
              # Act 2
              40: [47, 50], 47: [40, 48], 48: [47, 49], 49: [48],
              41: [55], 55: [41, 59], 59: [55],
              42: [56], 56: [42, 57], 57: [56, 60], 60: [57],
              43: [62], 62: [43, 63], 63: [62, 64], 64: [63],
              44: [65], 65: [44],
              45: [58], 58: [45, 61], 61: [58],
              50: [40, 51], 51: [50, 52], 52: [51, 53], 53: [52, 54],
              # Palace Cellar 3 <-> Arcane Sanctuary is a portal object, and
              # so is the Summoner's red portal to the Canyon (one way).
              54: [53, 74], 74: [54, 46],
              46: list(TAL_RASHA_TOMBS),
              **{t: [CANYON_OF_THE_MAGI] for t in TAL_RASHA_TOMBS},
              # Act 3
              76: [84, 85], 84: [76], 85: [76],
              78: [86, 88], 86: [78, 87], 87: [86, 90], 90: [87],
              88: [78, 89], 89: [88, 91], 91: [89],
              80: [92, 94, 95], 81: [92, 96, 97], 82: [98, 99],
              92: [80, 81, 93], 93: [92],
              94: [80], 95: [80], 96: [81], 97: [81], 98: [82], 99: [82],
              83: [100], 100: [83, 101], 101: [100, 102], 102: [101],
              # Act 5
              112: [113], 113: [112, 114, 115], 114: [113],
              115: [113, 116, 117], 116: [115], 117: [115],
              118: [119, 120], 119: [118], 120: [118, 128], 128: [120, 129],
              121: [122], 122: [121, 123], 123: [122, 124], 124: [123],
              129: [128, 130], 130: [129, 131], 131: [130, 132], 132: [131]}
WALK_EXTRA = {32: [33], 33: [32]}          # Inner Cloister -> Cathedral

# Portals that are objects the quest scripts click (bot/quests.py), not
# entrance tiles: the router does not use them, but they make the quest
# areas behind them reachable (tests/test_level_graph.py). Quest-gated:
# the Cairn Stones open after Cain's scroll, Anya's portal after Anya.
PORTAL_LINKS = {4: [38], 38: [4], 109: [121], 121: [109]}

# Warps whose way in is an object, not an entrance tile: target level ->
# object classes. Duriel's Lair: placing the Horadric Staff in the Orifice
# blasts a hole in the wall of the true tomb, next to the Orifice (user,
# 2026-11-24); the hole is object 100 (the class kolbot's Duriel script
# takes -- TODO verify live). warp_step clicks it like a portal.
# The Arcane Sanctuary portal in Palace Cellar 3 is object 298 (kolbot's
# class -- TODO verify live; any other object whose interact byte reads
# 74 is taken too, see _object_entrance). 2026-11-24 15:25: with no
# entry here the bot clicked the stairs back to Palace Cellar 2 "for the
# Arcane Sanctuary" and then wandered the level.
OBJECT_ENTRANCES = {73: frozenset({100}), 74: frozenset({298}),
                    # Act 5: the door Arreat Summit opens once the Ancients
                    # are dead ("To The Worldstone Keep Level 1", 547), and
                    # Baal's portal from his throne room after the waves
                    # (563, "The Worldstone Chamber")
                    128: frozenset({547}), 132: frozenset({563})}
# Object entrances that are the way in from these levels only: Worldstone
# Keep 1 is entered by stairs from Keep 2, by the door only from the
# Summit.
OBJECT_ENTRANCE_FROM = {128: frozenset({120}), 132: frozenset({131})}


def entrance_object_classes(here: Optional[int], target: int
                            ) -> Optional[FrozenSet[int]]:
    """The object classes that are the way from `here` into `target`, or
    None when that way is an ordinary entrance tile or border."""
    classes = OBJECT_ENTRANCES.get(target)
    if not classes:
        return None
    via = OBJECT_ENTRANCE_FROM.get(target)
    if via is not None and here not in via:
        return None
    return classes
# Where in the level to look for such an object first: the Arcane portal
# stands in the middle of Palace Cellar 3; the hole into Duriel's Lair
# opens beside the Orifice (object 152).
OBJECT_ENTRANCE_SEEK = {74: "center", 73: ("object", 152)}

# Links whose way back is not the same way: the Summoner's portal only goes
# to the Canyon; the true tomb -> Duriel's Lair link is added per game.
ONE_WAY = {(74, 46), (131, 132)}

# The true tomb of this game (set_true_tomb), or None while unknown, and the
# tombs already looked into and found not to lead to the lair.
_true_tomb: Optional[int] = None
_tombs_ruled_out: Set[int] = set()


def set_true_tomb(level: Optional[int]) -> None:
    """Tell the router which tomb leads to Duriel's Lair in this game."""
    global _true_tomb
    _true_tomb = level if level in TAL_RASHA_TOMBS else None


def reset_tombs() -> None:
    """New game: the true tomb is drawn again."""
    set_true_tomb(None)
    _tombs_ruled_out.clear()


def rule_out_tomb(level: int) -> None:
    if level in TAL_RASHA_TOMBS:
        _tombs_ruled_out.add(level)


def true_tomb() -> Optional[int]:
    return _true_tomb


def _tomb_search_hop(here: int) -> Optional[Tuple[int, str]]:
    """Route toward Duriel's Lair while the true tomb is unknown: to the
    Canyon, then into the next tomb not yet ruled out. Inside an unchecked
    tomb there is no hop (the bot stays until memory has been read, which
    takes a moment; find_true_tomb needs no sweep), and from a tomb that is
    ruled out the way is back to the Canyon."""
    if here in TAL_RASHA_TOMBS:
        return (CANYON_OF_THE_MAGI, "warp") if here in _tombs_ruled_out \
            else None
    if here == CANYON_OF_THE_MAGI:
        left = [t for t in TAL_RASHA_TOMBS if t not in _tombs_ruled_out]
        return (left[0], "warp") if left else None
    return route_hop(here, CANYON_OF_THE_MAGI)


def find_true_tomb(maps, levels: Optional[Dict[int, int]] = None
                   ) -> Optional[int]:
    """Which of the seven tombs leads to Duriel's Lair, read from memory.

    The game lists the rooms on the far side of an entrance as neighbours of
    the rooms next to it (warp_rooms relies on the same thing), so Duriel's
    Lair shows up as a neighbour only of the true tomb's rooms -- no tomb has
    to be visited or swept to tell them apart. Returns None while neither
    the lair nor that tomb's rooms are known yet (seen from the Canyon or
    from inside a tomb)."""
    try:
        if levels is None:
            levels = maps.levels()
    except Exception:
        return None

    def neighbour_levels(level_addr: int) -> Set[int]:
        out: Set[int] = set()
        for room in maps.level_rooms(level_addr):
            for n2 in maps._near_room2(room.addr):
                lv = maps._room2_level(n2)
                no = maps.level_no(lv) if lv else None
                if no:
                    out.add(no)
        return out

    lair = levels.get(DURIELS_LAIR)
    if lair:
        hits = neighbour_levels(lair) & set(TAL_RASHA_TOMBS)
        if len(hits) == 1:
            return hits.pop()
    hits = {t for t in TAL_RASHA_TOMBS
            if levels.get(t) and DURIELS_LAIR in neighbour_levels(levels[t])}
    return hits.pop() if len(hits) == 1 else None


# ---- layout pieces: what each piece was seen to hold -------------------
# A room is built from a layout piece whose number is in memory for every
# room of the level from the start (MapReader.room_piece). Once a room's
# placements are filled in, the objects seen there are recorded per piece
# and saved, so in later games the piece that holds, say, Horazon's Journal
# is known from anywhere in the level (user, 2026-11-24: "we should be able
# to locate him from anywhere on the map ... we just know").
PIECES_FILE = "room_pieces.json"
_pieces: Dict[str, List[int]] = {}       # "level:piece" -> object classes
_pieces_loaded = False


def _load_pieces(path: str = PIECES_FILE) -> None:
    global _pieces_loaded
    _pieces_loaded = True
    try:
        import json
        import os
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as f:
                _pieces.update({k: [int(c) for c in v]
                                for k, v in json.load(f).items()})
    except Exception as exc:
        logger.debug("room pieces not read: %s", exc)


def record_piece(level: int, piece: int, classes,
                 path: Optional[str] = PIECES_FILE) -> bool:
    """Objects seen placed in a room built from `piece`. True if new."""
    if not _pieces_loaded and path:
        _load_pieces(path)
    key = f"{level}:{piece}"
    have = set(_pieces.get(key, []))
    new = set(int(c) for c in classes) - have
    if not new and key in _pieces:
        return False
    _pieces[key] = sorted(have | new)
    if path:
        try:
            import json
            with open(path, "w", encoding="utf-8", newline="\n") as f:
                json.dump(_pieces, f, indent=1, sort_keys=True)
        except Exception as exc:
            logger.debug("room pieces not saved: %s", exc)
    return True


def piece_holds(level: int, piece: Optional[int], classes) -> Optional[bool]:
    """True/False when the piece has been seen with/without one of
    `classes`, None when it has never been seen filled in. A quest room
    the game names (lvlprest_table.QUEST_PIECES: "Arcane Summoner N" holds
    the Summoner and Horazon's Journal) counts as seen."""
    if piece is None:
        return None
    if not _pieces_loaded:
        _load_pieces()
    got = _pieces.get(f"{level}:{piece}")
    if got is None:
        from ..lvlprest_table import QUEST_PIECES
        named = QUEST_PIECES.get(piece)
        if named is None:
            return None
        got = list(named[1])
    return any(int(c) in got for c in classes)


# ---- the level graph: read from memory, the tables above only suggest ----
# Each level the character stands in has its links read from memory
# (MapReader.level_links: Room2 near lists across borders and entrances) and
# saved to LEVEL_LINKS_FILE. For a level read from memory the tables above
# are not used, except for links memory cannot show (an object portal, a
# one-way quest portal). For a level never visited the tables are a
# suggestion, logged when a route uses one (user, 2026-11-24: "Nothing
# should be hard coded routes ... we can soft code or suggest things").
LEVEL_LINKS_FILE = "level_links.json"
LINK_READS_COMPLETE = 2      # reads a few seconds apart: the level's list
_mem_links: Dict[int, Dict[int, str]] = {}
_crossed: set = set()        # (from, to) the character went through
_mem_reads: Dict[int, int] = {}
_links_loaded = False
_suggest_logged: set = set()


def _suggested_links(a: int) -> List[Tuple[int, str]]:
    out = [(b, "walk") for b in WALK_LINKS.get(a, [])]
    out += [(b, "walk") for b in WALK_EXTRA.get(a, [])]
    out += [(b, "warp") for b in WARP_LINKS.get(a, [])]
    return out


def contact(a: "RoomRect", b: "RoomRect", touch: float = 5.0
            ) -> Optional[Tuple[float, float, float, float]]:
    """Where room `a` touches room `b` (their rectangles share part of an
    edge, within `touch`): (x, y, nx, ny), the middle of the shared part and
    the unit step from a into b. None when they do not touch."""
    ox0, ox1 = max(a.x, b.x), min(a.x + a.w, b.x + b.w)
    oy0, oy1 = max(a.y, b.y), min(a.y + a.h, b.y + b.h)
    if oy1 - oy0 > 0:
        if abs((a.x + a.w) - b.x) <= touch:
            return (a.x + a.w, (oy0 + oy1) / 2.0, 1.0, 0.0)
        if abs((b.x + b.w) - a.x) <= touch:
            return (a.x, (oy0 + oy1) / 2.0, -1.0, 0.0)
    if ox1 - ox0 > 0:
        if abs((a.y + a.h) - b.y) <= touch:
            return ((ox0 + ox1) / 2.0, a.y + a.h, 0.0, 1.0)
        if abs((b.y + b.h) - a.y) <= touch:
            return ((ox0 + ox1) / 2.0, a.y, 0.0, -1.0)
    return None


def note_crossing(a: int, b: int) -> None:
    """The character went from level a to level b (an entrance, a border
    or a portal): proof of a link both ways, unless one side is a town
    (a town portal or a waypoint jump)."""
    if a in TOWNS or b in TOWNS:
        return
    _crossed.add((a, b))
    _crossed.add((b, a))


def plausible_link(a: int, b: int, kind: str) -> bool:
    """An open town portal makes the rooms near it list town rooms too
    (2026-11-24 17:12: "Arcane Sanctuary -> Lut Gholein (warp)" was read
    with our portal standing there). A warp into a town is taken only when
    the level graph suggests it (the sewers, the palace)."""
    if kind != "walk":
        # rooms merely close by in the act's map are listed as neighbours
        # too (17:58: "Tal Rasha's Tomb 7 -> Tal Rasha's Tomb 6"), so an
        # entrance read from memory counts only when the level graph
        # suggests it or the bot has gone through it (_crossed)
        if (a, b) not in _crossed and not any(
                nb == b for nb, _k in _suggested_links(a)):
            return False
    # the acts are separate maps: a room link never crosses one (17:28:
    # "Arcane Sanctuary -> Tower Cellar Level 4" from a stale room)
    try:
        from .d2r_map import act_of
        if act_of(a) != act_of(b):
            return False
    except Exception:
        pass
    return True


def load_level_links(path: str = LEVEL_LINKS_FILE) -> None:
    global _links_loaded
    _links_loaded = True
    try:
        import json
        import os
        if not os.path.exists(path):
            return
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        for a, nbs in data.get("links", {}).items():
            _mem_links[int(a)] = {int(b): str(k) for b, k in nbs.items()
                                  if plausible_link(int(a), int(b), str(k))}
        for a in data.get("complete", []):
            _mem_reads[int(a)] = max(_mem_reads.get(int(a), 0),
                                     LINK_READS_COMPLETE)
    except Exception as exc:
        logger.debug("level links not read: %s", exc)


def save_level_links(path: str = LEVEL_LINKS_FILE) -> None:
    try:
        import json
        data = {"links": {str(a): {str(b): k for b, k in sorted(n.items())}
                          for a, n in sorted(_mem_links.items())},
                "complete": sorted(a for a, n in _mem_reads.items()
                                   if n >= LINK_READS_COMPLETE)}
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            json.dump(data, f, indent=1)
    except Exception as exc:
        logger.debug("level links not saved: %s", exc)


def record_level_links(a: int, links: Dict[int, str],
                       path: Optional[str] = LEVEL_LINKS_FILE) -> bool:
    """Links of level `a` as read from memory. Memory wins over what was
    there; a link seen once is kept (a neighbour level not set up yet on
    one read is not taken as no link). True when something changed."""
    if not _links_loaded and path:
        load_level_links(path)
    links = {b: k for b, k in links.items() if plausible_link(a, b, k)}
    if not links:
        return False
    cur = _mem_links.setdefault(a, {})
    changed = False
    for b, kind in links.items():
        if cur.get(b) != kind:
            if cur.get(b) == "walk" and kind == "warp":
                # "walk" was read from rooms that touch; "warp" only from
                # rooms not seen touching, which is also what a level not
                # set up yet looks like. 2026-12-19: Far Oasis -> Lost City
                # read "walk" at 06:29 MT, was overwritten with "warp", and
                # from 09:03 to 09:55 ET she looked for an entrance there.
                continue
            if b not in cur:
                logger.info("LINKS: %s -> %s (%s), read from memory",
                            _lname(a), _lname(b), kind)
            else:
                logger.info("LINKS: %s -> %s is %s, not %s (read from "
                            "memory)", _lname(a), _lname(b), kind, cur[b])
            cur[b] = kind
            changed = True
    before = _mem_reads.get(a, 0)
    _mem_reads[a] = before + 1
    if path and (changed or (before < LINK_READS_COMPLETE
                             <= _mem_reads[a])):
        save_level_links(path)
    return changed


def _lname(no: int) -> str:
    try:
        return level_name(no)
    except Exception:
        return str(no)


# Links that did not take the character across in this game: the level
# layout changes every game, and a border remembered from another game may
# not be there (2026-12-19 16:30-16:44 ET: Spider Forest -> Flayer Jungle,
# crossed on the top edge in an earlier game; this game every top-edge room
# was given up, Flayer Jungle was never set up, and the search started over
# again and again while Great Marsh -- set up, next door, its waypoint
# known -- was never tried). Cleared on a new game.
_not_this_game: set = set()


def rule_out_link(a: int, b: int) -> None:
    _not_this_game.add((a, b))


def clear_ruled_out_links(target: Optional[int] = None) -> None:
    if target is None:
        _not_this_game.clear()
    else:
        for k in [k for k in _not_this_game if k[1] == target]:
            _not_this_game.discard(k)


def links_of(a: int) -> List[Tuple[int, str, str]]:
    """(neighbour, "walk" | "warp", "memory" | "suggested") for level a."""
    if not _links_loaded:
        load_level_links()
    if _not_this_game:
        return [t for t in _links_of(a) if (a, t[0]) not in _not_this_game]
    return _links_of(a)


def _links_of(a: int) -> List[Tuple[int, str, str]]:
    mem = _mem_links.get(a)
    out: List[Tuple[int, str, str]] = []
    if mem:
        # memory adds links; it never removes a suggested one: the level
        # past an entrance is set up only when the character comes near
        # (2026-11-26 16:47: Harem Level 1 read only its town link, the
        # suggested Harem Level 2 was dropped and the bot wandered)
        # "walk" means rooms of the two levels touch: the same seen from
        # either side, so a "walk" read from the other level wins. Saved
        # 2026-12-14: River of Flame -> Chaos Sanctuary "warp", Chaos
        # Sanctuary -> River of Flame "walk"; the character walked across
        # at 09:40 MT, and the bot looked for an entrance tile that does
        # not exist (10:32, stuck).
        out = [(b, "walk" if k == "warp" and
                _mem_links.get(b, {}).get(a) == "walk" else k, "memory")
               for b, k in mem.items()]
        for b, k in _suggested_links(a):
            if b not in mem:
                out.append((b, k, "suggested"))
    else:
        out = [(b, k, "suggested") for b, k in _suggested_links(a)]
    if _true_tomb is not None and a == _true_tomb \
            and all(b != DURIELS_LAIR for b, _k, _s in out):
        out.append((DURIELS_LAIR, "warp", "memory"))
    return out


def all_links(include_portals: bool = False
              ) -> Dict[int, List[Tuple[int, str]]]:
    """Every known link as level -> [(level, "walk" | "warp" | "portal")]:
    read from memory where the level has been visited, else suggested."""
    if not _links_loaded:
        load_level_links()
    levels = (set(WALK_LINKS) | set(WALK_EXTRA) | set(WARP_LINKS)
              | set(_mem_links))
    if _true_tomb is not None:
        levels.add(_true_tomb)
    links: Dict[int, List[Tuple[int, str]]] = {}
    for a in levels:
        for b, k, _src in links_of(a):
            links.setdefault(a, []).append((b, k))
    if include_portals:
        for a, bs in PORTAL_LINKS.items():
            for b in bs:
                links.setdefault(a, []).append((b, "portal"))
    return links


def _log_suggested(path: List[int]) -> None:
    """Log, once each, the suggested (not memory-read) links a route
    leans on."""
    for a, b in zip(path, path[1:]):
        src = next((s for nb, _k, s in links_of(a) if nb == b), None)
        if src == "suggested" and (a, b) not in _suggest_logged:
            _suggest_logged.add((a, b))
            logger.info("ROUTE: %s -> %s is a suggested link (not read from "
                        "memory yet)", _lname(a), _lname(b))


# Where a warp tile leads, by (level, tile class). The tile's position
# changes every game but its class does not: in the Tower Cellars class 8 is
# the way up and 9 the way down, in the Forgotten Tower 11 is the door out
# to Black Marsh and 12 the stairs down. Verified live 2026-11-15 (17:44,
# 18:04, 18:19, 18:56-18:57). Classes learned in play are added to
# warp_classes.json; a class seen leading to two places is not used.
WARP_CLASS_SEED = {(20, 11): 6, (20, 12): 21,
                   (21, 8): 20, (21, 9): 22, (22, 8): 21, (22, 9): 23,
                   (23, 8): 22, (23, 9): 24, (24, 8): 23, (24, 9): 25,
                   (25, 8): 24}
WARP_CLASS_FILE = "warp_classes.json"
WARP_LIFT_FILE = "warp_lifts.json"
CONFLICT = -1


def _load_pair_int_map(path: str, label: str) -> Dict[Tuple[int, int], int]:
    out: Dict[Tuple[int, int], int] = {}
    try:
        import json
        import os
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as f:
                for k, v in json.load(f).items():
                    lv, cl = (int(x) for x in k.split(":"))
                    out[(lv, cl)] = int(v)
    except Exception as exc:
        logger.debug("%s not read: %s", label, exc)
    return out


def load_warp_classes(path: str = WARP_CLASS_FILE) -> Dict[Tuple[int, int],
                                                           int]:
    out = dict(WARP_CLASS_SEED)
    out.update(_load_pair_int_map(path, "warp classes"))
    return out


def load_warp_lifts(path: str = WARP_LIFT_FILE) -> Dict[Tuple[int, int], int]:
    """Load learned screen-space Y click lifts per (level, tile class)."""
    return _load_pair_int_map(path, "warp lifts")


def route_hop(here: int, target: int) -> Optional[Tuple[int, str]]:
    """Next level on the way from here to target over walkable borders AND
    warps: (level, "walk" | "warp"), or None."""
    if here == target:
        return None
    if target == DURIELS_LAIR and _true_tomb is None:
        return _tomb_search_hop(here)
    links = all_links()
    prev: Dict[int, Optional[Tuple[int, str]]] = {here: None}
    queue = [here]
    while queue:
        cur = queue.pop(0)
        for nb, kind in links.get(cur, []):
            if nb in prev:
                continue
            prev[nb] = (cur, kind)
            if nb == target:
                path = [nb]
                step = nb
                while prev[step][0] != here:
                    step = prev[step][0]
                    path.append(step)
                path.append(here)
                _log_suggested(list(reversed(path)))
                return step, prev[step][1]
            queue.append(nb)
    return None


def route_len(here: int, target: int) -> Optional[int]:
    """Number of level changes from here to target (walk + warp), or None
    when there is no known way."""
    if target == DURIELS_LAIR and _true_tomb is None and here != target:
        # unknown true tomb: Canyon, one tomb, the lair
        if here in TAL_RASHA_TOMBS:
            return 1 if here not in _tombs_ruled_out else 3
        base = route_len(here, CANYON_OF_THE_MAGI)
        return None if base is None else base + 2
    n, cur, seen = 0, here, set()
    while cur != target:
        hop = route_hop(cur, target)
        if hop is None or hop[0] in seen or n > 60:
            return None
        seen.add(cur)
        cur = hop[0]
        n += 1
    return n


def warp_linked(a: Optional[int], b: Optional[int]) -> bool:
    """Are two levels joined by a warp (entrance, door, stairs)?"""
    if a is None or b is None:
        return False
    if _true_tomb is not None and {a, b} == {_true_tomb, DURIELS_LAIR}:
        return True
    return any(nb == b and k == "warp" for nb, k, _s in links_of(a)) or \
        any(nb == a and k == "warp" for nb, k, _s in links_of(b))


def walk_linked(a: Optional[int], b: Optional[int]) -> bool:
    """Are two levels joined by a walkable border?"""
    if a is None or b is None:
        return False
    return any(nb == b and k == "walk" for nb, k, _s in links_of(a))


REACH_WALK = 18          # world units per click when walking
WALK_RECLICK = 0.4       # re-click when this share of the step is left
REACH_TELE = 30          # per teleport
VISIT_RADIUS = 22        # a room counts as seen once we pass this close
HEAT_BLOCK = 8           # world units per heat cell
HEAT_WEIGHT = 15.0
HEAT_CAP = 90.0
PATH_WEIGHT = 0.1
STUCK_MOVE = 1.0
CLOSEST_HERE = 3.0      # an unreachable goal's nearest reachable point this
                        # close: nothing to walk to
ROOM_FAIL_LIMIT = 6
WARP_ROOMS_RETRY = 5.0  # s before an empty warp_rooms() is asked again
SCREEN_MARGIN = 60
HUD_TOP_FRACTION = 0.76
NPC_CLEARANCE = 3.5      # never click this close to a town NPC (talks)
# Teleport pads: a walking click on one sends the character to another
# platform. 2026-11-24 17:39 Arcane Sanctuary: object 192 (user: "teleport
# pad"); the bot did not know them and hopped platforms instead of taking
# the stairs. More classes: tuning.json "nav.pad_classes": [..].
PAD_CLASSES = frozenset({192})
PAD_CLEARANCE = 4.0      # world units kept clear of a pad (path and clicks)
# ... but the platforms of an Arcane Sanctuary arm are joined ONLY by pads
# (or the sorceress' Teleport): "if you want to move through the arm without
# using sorc teleport you must use the teleport pads" (user, 17:4x). When
# walking gets no closer to a far goal, a pad is taken on purpose.
PAD_AFTER_STALLS = 4     # moves without getting closer before a pad
PAD_REACH = 40.0         # pads this close are considered
# ... and pads farther off that the character can walk up to. 2026-12-19
# 10:56 and 11:54 ET, Nightmare: the Journal's arm (south) starts with two
# pads 44-46 units from where the bot stood at the edge of the centre
# platform; none was within 40, so no pad was taken and the arm's end was
# skipped after 15 tries -- twice.
PAD_WALK_REACH = 120.0
PAD_JUMPS_PER_END = 12   # pad rides toward one branch end that are not
                         # counted as "no closer" (bad pads are not retaken)
PAD_JUMP = 15.0          # a move this long after the click: the pad worked


@dataclass
class NavResult:
    status: str               # moved | arrived | blocked | no_map | cleared
    moved: bool = False
    detail: str = ""
    target: Optional[Tuple[float, float]] = None


# ---------------------------------------------------------------- grid ops

def _shift(a: np.ndarray, dy: int, dx: int, fill=False) -> np.ndarray:
    out = np.full_like(a, fill)
    h, w = a.shape
    ys = slice(max(dy, 0), h + min(dy, 0))
    xs = slice(max(dx, 0), w + min(dx, 0))
    yd = slice(max(-dy, 0), h + min(-dy, 0))
    xd = slice(max(-dx, 0), w + min(-dx, 0))
    out[ys, xs] = a[yd, xd]
    return out


def erode(walk: np.ndarray) -> np.ndarray:
    """Walkable cells whose four neighbours are walkable too."""
    out = walk.copy()
    for dy, dx in ((1, 0), (-1, 0), (0, 1), (0, -1)):
        out &= _shift(walk, dy, dx, False)
    return out


_N8 = ((1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (1, -1), (-1, 1), (-1, -1))


def distance_field(walk: np.ndarray, start: Cell, limit: int = 4000,
                   prefetch: bool = False) -> np.ndarray:
    """Steps from start (8-connected) to every reachable cell, -1 elsewhere.
    start is (cx, cy). Timed (bot/looptime.py, "path"). The same ground
    and start give the same answer: the last few are kept (read-only), so a
    step that asks again gets it at once ("from cache" in TIMING lines).
    prefetch: worked out ahead, during a teleport's jump (timed as
    "prefetch"; "N worked out during the jump" when a step uses it)."""
    t0 = time.perf_counter()
    try:
        try:
            key = (walk.shape, (int(start[0]), int(start[1])), int(limit),
                   hashlib.blake2b(np.packbits(walk).tobytes(),
                                   digest_size=16).digest())
        except Exception:
            key = None
        if key is not None:
            hit = _DF_CACHE.get(key)
            if hit is not None:
                _DF_CACHE.move_to_end(key)
                if prefetch:
                    return hit
                _looptime.add("path_hit", 0.0)
                if key in _PREFETCHED:
                    del _PREFETCHED[key]
                    _PRE_STATS[1] += 1
                    _looptime.add("path_pre", 0.0)
                return hit
        out = _distance_field(walk, start, limit)
        if not prefetch:
            _LAST_DF_SEC[0] = time.perf_counter() - t0
        if key is not None:
            out.setflags(write=False)
            _DF_CACHE[key] = out
            while len(_DF_CACHE) > _DF_CACHE_MAX:
                _DF_CACHE.popitem(last=False)
            if prefetch:
                _PREFETCHED[key] = None
                _PRE_STATS[0] += 1
                while len(_PREFETCHED) > _DF_CACHE_MAX:
                    _PREFETCHED.popitem(last=False)
        return out
    finally:
        _looptime.add("prefetch" if prefetch else "path",
                      time.perf_counter() - t0)


_DF_CACHE: "OrderedDict[tuple, np.ndarray]" = OrderedDict()
_DF_CACHE_MAX = 8

# Path maps worked out while a teleport is in the air (Nav._prefetch_landing):
# the bot only waits for the jump then (0.23-0.45 s), and the next step asks
# for the path map from the cell she lands on. Keys made that way, and how
# many were made / used, for the TIMING and teleport lines.
_PREFETCHED: "OrderedDict[tuple, None]" = OrderedDict()
_PRE_STATS = [0, 0]              # made, used
_LAST_DF_SEC = [0.0]             # the last path map worked out for a step
PREFETCH_MAX_SEC = 0.15          # slower than this: none during a jump


def _distance_field(walk: np.ndarray, start: Cell, limit: int = 4000
                    ) -> np.ndarray:
    """The wavefront, one step at a time, only over the box around the
    frontier, with buffers reused in place. Same result as the full-grid
    version it replaced (tests/test_distance_field.py); on the test VM
    1.8x faster on open maps and 10x on corridors (2026-12-14: path maps
    were 4.8-10 s of every 30 s of exploring on the user's PC)."""
    h, w = walk.shape
    dist = np.full((h, w), -1, dtype=np.int32)
    sx, sy = start
    if not (0 <= sx < w and 0 <= sy < h):
        return dist
    open_ = walk.copy()                    # passable, not reached yet
    open_[sy, sx] = False
    dist[sy, sx] = 0
    front = np.zeros((h, w), dtype=bool)
    front[sy, sx] = True
    g = np.zeros_like(front)
    g2 = np.zeros_like(front)
    y0 = y1 = sy
    x0 = x1 = sx                           # the frontier's box (inclusive)
    d = 0
    while d < limit:
        d += 1
        a0, a1 = max(y0 - 1, 0), min(y1 + 2, h)
        b0, b1 = max(x0 - 1, 0), min(x1 + 2, w)
        F = front[a0:a1, b0:b1]
        G = g[a0:a1, b0:b1]
        G2 = g2[a0:a1, b0:b1]
        np.copyto(G, F)                    # 3x3: up/down, then left/right
        G[1:, :] |= F[:-1, :]
        G[:-1, :] |= F[1:, :]
        np.copyto(G2, G)
        G2[:, 1:] |= G[:, :-1]
        G2[:, :-1] |= G[:, 1:]
        np.logical_and(G2, open_[a0:a1, b0:b1], out=F)
        rows = np.flatnonzero(F.any(axis=1))
        if rows.size == 0:
            break
        cols = np.flatnonzero(F.any(axis=0))
        y0, y1 = a0 + int(rows[0]), a0 + int(rows[-1])
        x0, x1 = b0 + int(cols[0]), b0 + int(cols[-1])
        np.putmask(dist[a0:a1, b0:b1], F, d)
        open_[a0:a1, b0:b1] ^= F           # the frontier lies inside open_
    return dist


def backtrack(dist: np.ndarray, goal: Cell) -> List[Cell]:
    """Path start..goal by walking down the distance field."""
    gx, gy = goal
    if dist[gy, gx] < 0:
        return []
    h, w = dist.shape
    path = [(gx, gy)]
    x, y = gx, gy
    d = dist[gy, gx]
    while d > 0:
        best = None
        for dy, dx in _N8:            # orthogonal first: straighter paths
            nx, ny = x + dx, y + dy
            if 0 <= nx < w and 0 <= ny < h and dist[ny, nx] == d - 1:
                best = (nx, ny)
                break
        if best is None:
            return []
        x, y = best
        d -= 1
        path.append(best)
    path.reverse()
    return path


def line_walkable(walk: np.ndarray, a: Cell, b: Cell) -> bool:
    (x0, y0), (x1, y1) = a, b
    n = max(abs(x1 - x0), abs(y1 - y0))
    if n == 0:
        return True
    for i in range(n + 1):
        x = int(round(x0 + (x1 - x0) * i / n))
        y = int(round(y0 + (y1 - y0) * i / n))
        if not walk[y, x]:
            return False
    return True


# ------------------------------------------------------------- navigator

class MemNavigator:
    def __init__(self, cfg: BotConfig, reader: D2RReader, input_ctl,
                 maps: Optional[MapReader] = None,
                 interrupted: Optional[Callable[[], bool]] = None,
                 sleep: Callable[[float], None] = time.sleep):
        self.cfg = cfg
        self.r = reader
        self.input = input_ctl
        self.maps = maps or MapReader(reader)
        self.interrupted = interrupted or (lambda: False)
        self.sleep = sleep
        self._area: Optional[int] = None
        self.visited: Dict[int, Set[int]] = {}
        self.heat: Dict[int, Counter] = {}
        self.room_fail: Counter = Counter()
        self.stuck = 0
        self.last_path: List[Tuple[float, float]] = []
        self.last_goal: Optional[Tuple[float, float]] = None
        self.last_click: Optional[Tuple[float, float]] = None
        self._rng = random.Random(7)
        self._levels: Dict[int, int] = {}
        self._levels_at = 0.0
        # (from level, to level) -> last point we stood on before crossing
        self.exits: Dict[Tuple[int, int], Tuple[float, float]] = {}
        # warps: (level, tile class, x, y) -> level it led to (learned)
        self.warp_dest: Dict[Tuple[int, int, int, int], int] = {}
        # warp_dest keys only GUESSED on arrival (the tile next to where we
        # appeared), not seen by clicking -- a last resort, not a fact
        self._guessed: Set[Tuple[int, int, int, int]] = set()
        # (level, tile class) -> destination, kept across games
        self.warp_class = load_warp_classes()
        self.warp_lift: Dict[Tuple[int, int], int] = load_warp_lifts()
        self._warp_click: Optional[Tuple[int, Tuple[int, int, int, int],
                                         float]] = None
        self._warp_click_lift: Optional[int] = None
        self._warp_tries: Counter = Counter()
        self._warp_rooms: Dict[Tuple[int, int], list] = {}
        self._warp_miss: Dict[Tuple[int, int], float] = {}
        self._border_prog: Dict[int, Tuple[float, int]] = {}
        self._last_pos: Optional[Tuple[float, float]] = None
        self._last_wait_threat: bool = False
        # set by the planner: the level to level up in
        self.target_area: Optional[int] = None
        self.objective_kind: str = ""
        self.objective_quest: str = ""
        self.cleared: Set[int] = set()
        # (town level, target level) -> NavResult or None (walk)
        self.waypoint_hook: Optional[Callable] = None
        # d2r_acts.ActTravel: first trip into a new act (Warriv, Meshif ...)
        self.act_travel = None
        # d2r_objects.MemObjects (find, enter): entrances that are objects
        self.objects = None
        self.wp_known: Optional[Callable[[], Optional[set]]] = None
        self.on_waypoint_active: Optional[Callable[[int], None]] = None
        # (new area) -> None on every area change (bot/run_ledger.py)
        self.on_area_change: Optional[Callable[[int], None]] = None
        self.wp_done: Set[int] = set()
        self._wp_announced: Set[int] = set()
        self.wp_coords: Dict[int, Tuple[float, float]] = {}

    def _known_levels(self) -> Dict[int, int]:
        now = time.monotonic()
        if now - self._levels_at > 2.0 or not self._levels:
            self._levels = self.maps.levels()
            self._levels_at = now
            self._note_new_levels()
        return self._levels

    def _note_new_levels(self) -> None:
        """Log when the game builds a level (it appears in memory): to
        learn how near the character is when that happens."""
        game = getattr(self, "_game", None)
        have = set(self._levels or {})
        prev = self.__dict__.get("_levels_seen")
        if prev is None or prev[0] != game:
            self._levels_seen = (game, have)
            return
        new = have - prev[1]
        if new:
            p = self.r.player()
            logger.info("MEMORY: the game built %s -- the character is in %s "
                        "at %s", ", ".join(level_name(n) for n in sorted(new)),
                        level_name(self._area),
                        f"{p.x:.0f},{p.y:.0f}" if p is not None else "?")
            self._levels_seen = (game, prev[1] | have)

    # ---- state ---------------------------------------------------------

    def reset(self) -> None:
        """New game: the map, the gate and every address are different."""
        clear_ruled_out_links()
        self.visited.clear()
        self.heat.clear()
        self.room_fail.clear()
        self.__dict__.setdefault("_room_retried", set()).clear()
        self.exits.clear()
        self.cleared.clear()
        self.wp_done.clear()
        self._wp_announced.clear()
        self.wp_coords.clear()
        self.warp_dest.clear()
        self._guessed.clear()
        self._warp_tries.clear()
        self._warp_rooms.clear()
        self.__dict__.get("_warp_miss", {}).clear()
        self.__dict__.get("_warp_room_checked", set()).clear()
        # branch-end tries are kept by room address: new game, new rooms
        self.__dict__.get("_end_fails", {}).clear()
        self.__dict__.get("_end_pad_rides", {}).clear()
        self._border_prog.clear()
        self._warp_click = None
        self._warp_click_lift = None
        self._arrival = None
        self._levels.clear()
        self._area = None
        self._last_pos = None
        self._last_wait_threat = False
        self.stuck = 0
        self._tomb_checked_at = 0.0
        self._tomb_misses: Counter = Counter()
        reset_tombs()
        self.maps.reset()

    TOMB_AREAS = frozenset((CANYON_OF_THE_MAGI, DURIELS_LAIR)
                           + TAL_RASHA_TOMBS)

    def _resolve_true_tomb(self, area: int) -> None:
        """In the Canyon or a tomb, look (every 2 s) for the tomb that leads
        to Duriel's Lair until memory shows it."""
        if area not in self.TOMB_AREAS or true_tomb() is not None \
                or area in _tombs_ruled_out:
            return
        now = time.monotonic()
        if now - getattr(self, "_tomb_checked_at", 0.0) < 2.0:
            return
        self._tomb_checked_at = now
        named = None
        fn = getattr(self.maps, "staff_tomb", None)
        if callable(fn):
            try:
                named = fn()
            except Exception:
                named = None
        if named is not None:
            set_true_tomb(named)
            logger.info("TOMB: the game's act data names %s as the true tomb",
                        level_name(named))
            self._tomb_named = named
            return
        if area in TAL_RASHA_TOMBS:
            # only the true tomb has the Orifice (object 152): its unit or
            # its placement in memory names this tomb (2026-11-24 18:11:
            # the bot stood in Tomb 7's Orifice room and waited, because the
            # lair is not in memory before the staff goes in)
            orifice = []
            objs = getattr(self, "objects", None)
            try:
                orifice = objs.find({152}) if objs is not None else []
            except Exception:
                orifice = []
            if not orifice:
                orifice = self.maps.find_presets({152})                     if hasattr(self.maps, "find_presets") else []
            if orifice:
                named = getattr(self, "_tomb_named", None)
                if named is not None and named != area:
                    logger.warning("TOMB: the act data named %s but the "
                                   "Orifice is in %s -- going by the Orifice",
                                   level_name(named), level_name(area))
                set_true_tomb(area)
                logger.info("TOMB: the Orifice is in %s -- the true tomb",
                            level_name(area))
                return
        try:
            t = find_true_tomb(self.maps, self._known_levels())
        except Exception as exc:
            logger.debug("true tomb check failed: %s", exc)
            return
        if t is not None:
            set_true_tomb(t)
            logger.info("TOMB: the true tomb is %s (level %d) -- it leads to "
                        "Duriel's Lair", level_name(t), t)
            return
        if area in TAL_RASHA_TOMBS:
            # A tomb is ruled out only when the ends of its branches are in
            # memory with their placements and none holds the Orifice (152).
            # The lair is NOT in memory before the staff goes in, so "no lair
            # as a neighbour" ruled out every tomb, the true one too
            # (2026-11-26 17:08: all seven ruled out).
            lvl = self.maps.level_addr()
            try:
                ends = self.maps.dead_end_rooms(lvl) if lvl else []
                placed = self.maps.level_presets(lvl) if lvl else []
            except Exception:
                ends, placed = [], []
            if ends:
                filled = {pr.room for pr in placed}
                if all(r.addr in filled for r in ends) and                         not any(pr.cls == 152 for pr in placed):
                    rule_out_tomb(area)
                    logger.info("TOMB: %s does not hold the Orifice (all %d "
                                "branch ends seen) -- not the true tomb",
                                level_name(area), len(ends))

    def _check_new_game(self) -> None:
        try:
            key = self.maps.game_key()
        except Exception:
            return
        if key is None:
            return
        if getattr(self, "_game", None) not in (None, key):
            logger.info("New game detected -- map memory reset")
            self.reset()
        self._game = key

    LINK_READ_EVERY = 3.0        # s between reads of a level's links

    def _learn_links(self, a: int) -> None:
        """Read this level's links from memory (a few times, seconds
        apart: a neighbour level is set up a moment after we arrive)."""
        fn = getattr(self.maps, "level_links", None)
        if not callable(fn):
            return
        reads = self.__dict__.setdefault("_link_reads", {})
        key = (getattr(self, "_game", None), a)
        n, last = reads.get(key, (0, 0.0))
        now = time.monotonic()
        if n >= LINK_READS_COMPLETE or now - last < tuning.get(
                "nav.link_read_every", self.LINK_READ_EVERY):
            return
        try:
            links = fn(self.maps.level_addr())
        except Exception as exc:
            logger.debug("level links read failed: %s", exc)
            return
        if links:
            reads[key] = (n + 1, now)
            record_level_links(a, links)
        else:
            # empty: look again in LINK_READ_EVERY s, not on the next call.
            # 2026-12-14 09:00-09:01 MT, River of Flame (links never found
            # in memory): every area() call re-read all its rooms' near
            # lists -- 65% of the bot thread for a minute, mid-fight.
            reads[key] = (n, now)

    def area(self) -> Optional[int]:
        self._check_new_game()
        a = self.maps.area()
        if a is not None:
            self._learn_links(a)
        if a is not None and a != self._area:
            logger.info("AREA: %s -> %s", level_name(self._area),
                        level_name(a))
            if self._area is not None:
                note_crossing(self._area, a)
                # which level this one was entered from (this game): its
                # "Prev" rooms lead back there (exit_rooms_by_piece)
                self.__dict__.setdefault("_entered_from", {})[
                    (getattr(self, "_game", None), a)] = self._area
            inv_fn = getattr(getattr(self, "input", None),
                             "invalidate_active_skill", None)
            if callable(inv_fn):
                inv_fn()
            if self._warp_click is not None and \
                    self._warp_click[0] == self._area and \
                    time.monotonic() - self._warp_click[2] < 15.0:
                key = self._warp_click[1]
                self.warp_dest[key] = a
                self._guessed.discard(key)            # seen, not guessed
                self._learn_class(key, a)
                used_lift = getattr(self, "_warp_click_lift", None)
                if used_lift is not None:
                    self._learn_lift(key, used_lift)
                logger.info("WARP: the entrance at %d,%d in %s leads to %s",
                            key[2], key[3], level_name(self._area),
                            level_name(a))
                self._warp_click = None
                # we stand next to the way back: learn it as soon as the
                # tile loads (18:04 live: in the one-room Forgotten Tower
                # the bot clicked the nearest tile -- the way back to Black
                # Marsh -- instead of the stairs down)
                self._arrival = (a, self._area, time.monotonic(), 0.0)
            elif self._area is not None and warp_linked(self._area, a):
                # Came through a warp the bot did not click (the user did,
                # or the character walked onto it): the tile it stands next
                # to is still the way back. User 20:45: moved into the tower
                # by hand, the bot then clicked the exit instead of the
                # stairs -- it only learned arrivals after its own clicks.
                self._arrival = (a, self._area, time.monotonic(), 0.0)
            elif self._area is not None and self._last_pos is not None \
                    and self._walked_across():
                # Walked across: remember where, for next time (after a
                # death or a town visit the gate is then found at once).
                # Only when the position carries on from the last one: a
                # town portal or a waypoint jumps far (22:41 live: the
                # portal out of Spider Forest was logged as its exit).
                self.exits[(self._area, a)] = self._last_pos
                self._record_crossing(self._area, a, self._last_pos)
            self._warp_click_lift = None
            self._area = a
            self.stuck = 0
            cb = getattr(self, "on_area_change", None)
            if callable(cb):
                try:
                    cb(a)               # RunLedger.enter: credit per area
                except Exception as exc:
                    logger.debug("area change hook failed: %s", exc)
        if a is not None:
            p = self.r.player()
            if p is not None:
                self._last_pos = (p.x, p.y)
                self._learn_arrival(a, p)
            self._resolve_true_tomb(a)
            self._note_level_rect(a)
            try:
                self._known_levels()     # logs a level the game just built
            except Exception:
                pass
        return a

    def _only_levels(self, m, walk, start, level_no):
        """On the way from this level to `level_no`, only their own ground:
        no path through a third level. 23:04-23:06 live: walking to the
        Great Marsh border rooms of Spider Forest, the path went through
        Kurast Docks; there the next level was Spider Forest again -- 20
        round trips across that border. Unchanged when the character's own
        cell is neither level (never boxed in)."""
        here = self._area
        lv = getattr(m, "level", None)
        if here is None or here == level_no or lv is None:
            return walk
        keep = (lv == here) | (lv == level_no)
        try:
            if not keep[start[1], start[0]]:
                return walk
        except Exception:
            return walk
        cut = walk & ~keep & (lv >= 0)
        if cut.any():
            key = (getattr(self, "_game", None), here, level_no)
            done = self.__dict__.setdefault("_only_logged", set())
            if key not in done:
                done.add(key)
                others = sorted({int(v) for v in np.unique(lv[cut])})
                logger.info("nav: %s -> %s keeps to those two levels (not "
                            "through %s)", level_name(here),
                            level_name(level_no),
                            ", ".join(level_name(o) for o in others))
        return walk & keep

    # ---- border crossings, learned (memory/border_stats.py) ------------

    WALK_JUMP = 25.0             # world units between two reads, walking

    def _walked_across(self) -> bool:
        p = self.r.player()
        if p is None or self._last_pos is None:
            return False
        return math.hypot(p.x - self._last_pos[0],
                          p.y - self._last_pos[1]) <= self.WALK_JUMP

    def _level_is_here(self, lvl) -> bool:
        """The level the character stands in now is the one the bot thinks
        it is in. Right at a border the fresh read can already be the next
        level (22:33 live: Kurast Docks' town waypoint was taken as Spider
        Forest's, one second before the area change was seen)."""
        try:
            no = self.maps.level_no(lvl) if lvl else None
        except Exception:
            return False
        return no is not None and no == self._area

    def _border_stats(self):
        bs = getattr(self, "_bstats", None)
        if bs is None:
            from .border_stats import BorderStats
            bs = self._bstats = BorderStats()
        return bs

    def _note_level_rect(self, a: int) -> None:
        """Keep each level's rectangle for this game (read once): the
        crossing is placed on it after the character has left it."""
        game = getattr(self, "_game", None)
        rects = self.__dict__.setdefault("_level_rects", {})
        if (game, a) in rects:
            return
        try:
            lvl = self.maps.level_addr()
            rect = self.maps.level_rect(lvl) if lvl else None
        except Exception:
            rect = None
        if rect is not None:
            rects[(game, a)] = rect

    def _record_crossing(self, a: int, b: int, pos) -> None:
        game = getattr(self, "_game", None)
        rect = self.__dict__.get("_level_rects", {}).get((game, a))
        if rect is None:
            return
        counted = self.__dict__.setdefault("_crossed", set())
        if (game, a, b) in counted:
            return            # once per game: where the border is this game
        counted.add((game, a, b))
        try:
            from .border_stats import edge_of
            edge, frac = edge_of(rect, pos[0], pos[1])
            pred = self.__dict__.get("_edge_pred", {}).pop((a, b), None)
            row = self._border_stats().record(a, b, edge, frac, pred)
            logger.info("nav: crossed %s -> %s on its %s edge (%.0f%% along)"
                        "%s -- %s", level_name(a), level_name(b), edge,
                        frac * 100,
                        "" if pred is None else
                        f"; the edge tried first ({pred}) was "
                        f"{'right' if pred == edge else 'wrong'}",
                        ", ".join(f"{k} {v}" for k, v in
                                  sorted(row["edges"].items(),
                                         key=lambda kv: -kv[1])))
        except Exception as exc:
            logger.debug("crossing not recorded: %s", exc)

    ARRIVAL_RANGE = 12.0

    def _learn_arrival(self, a: int, p) -> None:
        arr = getattr(self, "_arrival", None)
        if arr is None:
            return
        level, came_from, at, last_try = arr
        now = time.monotonic()
        if level != a or now - at > 10.0:
            self._arrival = None
            return
        if now - last_try < 0.5:
            return
        self._arrival = (level, came_from, at, now)
        try:
            tiles = self.r.warps()
        except Exception:
            return
        near = [t for t in tiles
                if math.hypot(t.x - p.x, t.y - p.y) <= self.ARRIVAL_RANGE]
        if not near:
            return
        if len({(t.cls, int(t.x), int(t.y)) for t in near}) > 1:
            # Two entrances by the arrival point: which is the way back is
            # a guess. 2026-11-23 Sewers Level 1: the town ladder and the
            # stairs to Level 2 sit together; the stairs were taken for the
            # way back (and saved for every game as tile class 23 -> Lut
            # Gholein), so the bot never used them and paced the room.
            logger.info("WARP: %d entrances next to the arrival point in %s "
                        "-- not guessing which is the way back", len(near),
                        level_name(a))
            self._arrival = None
            return
        t = near[0]
        key = (a, t.cls, int(t.x), int(t.y))
        if key not in self.warp_dest:
            self.warp_dest[key] = came_from
            self._guessed.add(key)
            self._learn_class(key, came_from)
            logger.info("WARP: arrived next to the way back -- the entrance "
                        "at %d,%d in %s leads to %s", key[2], key[3],
                        level_name(a), level_name(came_from))
        self._arrival = None

    def _learn_class(self, key, dest: int) -> None:
        """Remember (level, tile class) -> dest for every later game."""
        ck = (key[0], key[1])
        old = self.warp_class.get(ck)
        if old == dest or old == CONFLICT:
            return
        self.warp_class[ck] = dest if old is None else CONFLICT
        if old is not None:
            logger.info("WARP: tile class %d in %s leads to more than one "
                        "place -- not trusting the class", ck[1],
                        level_name(ck[0]))
        try:
            import json
            seed = {k: v for k, v in self.warp_class.items()
                    if WARP_CLASS_SEED.get(k) != v}
            with open(WARP_CLASS_FILE, "w", encoding="utf-8") as f:
                json.dump({f"{lv}:{cl}": v for (lv, cl), v in seed.items()},
                          f, indent=1)
        except Exception as exc:
            logger.debug("warp classes not saved: %s", exc)

    def tile_dest(self, here: int, t) -> Optional[int]:
        """Where a tile leads: this game's own record, else its class."""
        dest = self.warp_dest.get((here, t.cls, int(t.x), int(t.y)))
        if dest is not None:
            return dest
        dest = self.warp_class.get((here, t.cls))
        return None if dest in (None, CONFLICT) else dest

    def _learn_lift(self, key, lift: int) -> None:
        """Remember the screen Y lift that entered a (level, tile class)."""
        ck = (int(key[0]), int(key[1]))
        wl = self.__dict__.setdefault("warp_lift", {})
        if wl.get(ck) == int(lift):
            return
        wl[ck] = int(lift)
        try:
            import json
            with open(WARP_LIFT_FILE, "w", encoding="utf-8") as f:
                json.dump({f"{lv}:{cl}": v for (lv, cl), v in wl.items()},
                          f, indent=1)
        except Exception as exc:
            logger.debug("warp lifts not saved: %s", exc)

    def _has_close_hostile(self, max_dist: float = 5.5) -> bool:
        """True when a live hostile stands within `max_dist` world units."""
        area_now = getattr(self, "_area", None)
        if area_now is not None and area_now in TOWNS:
            return False
        hostiles_fn = getattr(getattr(self, "r", None), "hostiles", None)
        if not callable(hostiles_fn):
            return False
        try:
            return bool(hostiles_fn(max_dist=max_dist))
        except Exception:
            return False

    def near_warp_entrance(self, max_dist: float = 14.0) -> bool:
        """True when approaching a warp tile along the current objective."""
        try:
            tgt = getattr(self, "target_area", None)
            here = getattr(self, "_area", None)
            if here is None:
                here = self.area()
            if tgt is None or here is None or here == tgt or \
                    tgt in getattr(self, "cleared", ()):
                return False
            hop = route_hop(here, tgt)
            if not hop or hop[1] != "warp":
                return False
            p = self.r.player()
            if p is None:
                return False
            tiles = self.r.warps()
            return any(
                self.tile_dest(here, t) in (None, hop[0])
                and math.hypot(t.x - p.x, t.y - p.y) <= max_dist
                for t in tiles
            )
        except Exception:
            return False

    def in_town(self) -> bool:
        return self.area() in TOWNS

    def _heat(self, level: int) -> Counter:
        return self.heat.setdefault(level, Counter())

    def _mark(self, level: int, px: float, py: float, amount: float = 1.0):
        """Heat the block we are in and, more lightly, its neighbours: when
        the target is behind a wall this is what pushes the next goal along
        the wall instead of back to the same spot (gate found ~3x faster
        than heating one block, measured on the test map)."""
        heat = self._heat(level)
        bx, by = int(px) // HEAT_BLOCK, int(py) // HEAT_BLOCK
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                heat[(bx + dx, by + dy)] += amount * (1.0 if dx == dy == 0
                                                      else 0.6)

    def _mark_visited(self, level: int, rooms: List[RoomRect],
                      px: float, py: float) -> None:
        seen = self.visited.setdefault(level, set())
        for r in rooms:
            if r.addr in seen:
                continue
            nx = min(max(px, r.x), r.x + r.w)
            ny = min(max(py, r.y), r.y + r.h)
            if math.hypot(nx - px, ny - py) <= VISIT_RADIUS:
                seen.add(r.addr)

    def _heat_grid(self, m: LocalMap, level: int) -> np.ndarray:
        heat = self.heat.get(level)
        pen = np.zeros((m.h, m.w), dtype=np.float32)
        if not heat:
            return pen
        bx0, by0 = m.x0 // HEAT_BLOCK, m.y0 // HEAT_BLOCK
        for (bx, by), v in heat.items():
            x0 = bx * HEAT_BLOCK - m.x0
            y0 = by * HEAT_BLOCK - m.y0
            if x0 + HEAT_BLOCK <= 0 or y0 + HEAT_BLOCK <= 0 or \
                    x0 >= m.w or y0 >= m.h:
                continue
            pen[max(y0, 0):max(0, y0 + HEAT_BLOCK),
                max(x0, 0):max(0, x0 + HEAT_BLOCK)] += v
        del bx0, by0
        return np.minimum(pen * HEAT_WEIGHT, HEAT_CAP)

    # ---- high level steps ---------------------------------------------

    def explore_step(self) -> NavResult:
        """One move of 'find something to kill': out of town first, then
        toward loaded monsters, then toward the nearest room of this level
        we have not passed yet, then on to the next level."""
        p = self.r.player()
        if p is None:
            return NavResult("no_map", detail="no player")
        area = self.area()
        if area is None:
            return NavResult("no_map", detail="area unknown")
        tgt = self.target_area
        act = getattr(self, "act_travel", None)
        if act is not None and tgt and tgt not in self.cleared:
            # A target in an act never visited: take this act's exit first
            # (d2r_acts.py), walking to where that exit is.
            try:
                res = act.step(area, tgt)
            except Exception as exc:
                logger.warning("act travel failed: %s", exc)
                res = None
            if res is not None:
                return res
            try:
                tgt = act.redirect(area, tgt)
            except Exception as exc:
                logger.debug("act redirect failed: %s", exc)
        if area in TOWNS:
            # waypoint to the level nearest the goal (d2r_waypoints.py)
            wp = self.waypoint_hook
            if wp is not None and tgt and tgt not in self.cleared:
                try:
                    res = wp(area, tgt)
                except Exception as exc:
                    logger.warning("waypoint travel failed: %s", exc)
                    res = None
                if res is not None:
                    return res
            hop = route_hop(area, tgt) if tgt and tgt not in self.cleared \
                else None
            if hop:
                return self.travel(hop[0])
            return self.goto_level(TOWN_EXIT[area])
        lvl = self.maps.level_addr()
        rooms = self.maps.level_rooms(lvl) if lvl else []
        # Mark what we pass on the way to monsters too (live 04:05: the
        # bot fought its way across Blood Moor with 0/84 rooms marked).
        self._mark_visited(area, rooms, p.x, p.y)
        in_transit = bool(tgt and tgt != area and tgt not in self.cleared)
        obj_kind = getattr(self, "objective_kind", "")
        obj_quest = getattr(self, "objective_quest", "")
        obj_mode = bool(obj_kind in ("quest", "boss")
                        and obj_quest != "den_of_evil")
        # navtowaypoint first: collect this area's waypoint if still missing,
        # then continue navtoquest toward the objective.
        wp_res = self._waypoint_step(area, p, rooms)
        if wp_res is not None:
            return wp_res
        if in_transit:
            # Objective-first transit: skip all unnecessary fights in
            # intermediate zones and head straight for the next exit/waypoint.
            res = self._field_waypoint(area, tgt, p)
            if res is not None:
                return res
            hop = route_hop(area, tgt)
            if hop:
                return self.travel(hop[0])
        else:
            is_scripted = False
            if obj_mode and obj_quest:
                from .d2r_bosses import QUEST_BOSSES
                spec = QUEST_BOSSES.get(obj_quest)
                if spec is not None and spec.area == area:
                    try:
                        boss_pool = [
                            u for u in self.r.hostiles(max_dist=120.0)
                            if u.cls in spec.classes
                        ]
                    except Exception:
                        boss_pool = []
                    if boss_pool:
                        b = min(boss_pool,
                                key=lambda m: (m.x - p.x) ** 2 + (m.y - p.y) ** 2)
                        return self.move_toward(
                            (b.x, b.y), why=f"quest boss {b.cls}")
                from ..quests import SCRIPTS
                is_scripted = obj_quest in SCRIPTS
            hostile_range = 0.0 if is_scripted else 90.0
            if hostile_range > 0.0:
                hs = [u for u in self.r.hostiles(max_dist=hostile_range)]
                if tgt == area:
                    lm_fn = getattr(self.maps, "local_map", None)
                    lm = lm_fn() if callable(lm_fn) else None
                    if lm is not None and getattr(lm, "level", None) is not None:
                        kept = []
                        for u in hs:
                            c = lm.cell(u.x, u.y)
                            if c is not None:
                                lvl_at = int(lm.level[c[1], c[0]])
                                if lvl_at > 0 and lvl_at != area:
                                    continue
                            kept.append(u)
                        hs = kept
                if hs:
                    u = min(hs, key=lambda m: (m.x - p.x) ** 2 + (m.y - p.y) ** 2)
                    return self.move_toward((u.x, u.y), why=f"monster {u.cls}")
        if tgt and tgt != area and tgt not in self.cleared:
            res = self._field_waypoint(area, tgt, p)
            if res is not None:
                return res
            hop = route_hop(area, tgt)
            if hop:
                return self.travel(hop[0])
        if not rooms:
            return NavResult("no_map", detail="no rooms for this level")
        seen = self.visited.get(area, set())
        todo = [r for r in rooms if r.addr not in seen
                and self.room_fail[r.addr] < ROOM_FAIL_LIMIT]
        if not todo:
            # Rooms given up on are often only out of reach from where the
            # bot was standing (2026-11-24 14:48-14:56 Ancient Tunnels: a
            # corner left unexplored while it swept cleared rooms again).
            # Each gets one more try per game before the level is done.
            retried = self.__dict__.setdefault("_room_retried", set())
            again = [r for r in rooms if r.addr not in seen
                     and r.addr not in retried]
            if again:
                for r in again:
                    retried.add(r.addr)
                    self.room_fail[r.addr] = 0
                    getattr(self, "_border_prog", {}).pop(r.addr, None)
                logger.info("nav: %d room(s) of %s left unexplored -- "
                            "trying them again", len(again), level_name(area))
                todo = again
        if not todo:
            self.cleared.add(area)
            nxt = self._next_level_after(area, tgt)
            if nxt:
                return self.travel(nxt)
            self.visited[area] = set()
            return NavResult("cleared", detail=level_name(area))
        target = min(todo, key=lambda r: math.hypot(r.center[0] - p.x,
                                                    r.center[1] - p.y))
        res = self.move_toward(target.center,
                               why=f"room {len(seen)}/{len(rooms)}")
        if not res.moved:
            self.room_fail[target.addr] += 1
            if self.room_fail[target.addr] == ROOM_FAIL_LIMIT:
                logger.info("nav: giving up on the room at %.0f,%.0f in %s "
                            "for now (%s)", *target.center, level_name(area),
                            res.detail)
        return res

    def _next_level_after(self, area: int, tgt: Optional[int]
                          ) -> Optional[int]:
        """Where to go once this level is cleared. NEXT_LEVEL / SIDE_RETURN
        are only suggestions: one is taken when this level's links (read
        from memory, or suggested when not read yet) include it. With no
        objective, an uncleared neighbour from memory comes next. None: the
        level is done (a farm level then starts a new game)."""
        nbs = {b: src for b, _k, src in links_of(area)}
        said = self.__dict__.setdefault("_next_said", set())
        key = (getattr(self, "_game", None), area)
        quiet = key in said
        said.add(key)

        def say(*a):
            if not quiet:
                logger.info(*a)
        for sug in (NEXT_LEVEL.get(area), SIDE_RETURN.get(area)):
            if sug is None:
                continue
            if sug in nbs:
                say("NEXT: %s cleared -- on to %s (suggested order, "
                            "link %s)", level_name(area), level_name(sug),
                            "read from memory" if nbs[sug] == "memory"
                            else "suggested")
                return sug
            say("NEXT: the suggested %s is not linked to %s in "
                        "memory -- not taken", level_name(sug),
                        level_name(area))
        if tgt:
            return None
        fresh = [b for b, src in nbs.items() if src == "memory"
                 and b not in self.cleared and b not in TOWNS]
        if fresh:
            b = min(fresh)
            say("NEXT: %s cleared -- on to %s (an uncleared "
                        "neighbour, from memory)", level_name(area),
                        level_name(b))
            return b
        return None

    def is_visited_world(self, wx: float, wy: float) -> Optional[bool]:
        """True if (wx, wy) lies in a room already visited in the current
        area, False if it lies in an unvisited room, None if unknown."""
        area = self._area
        if area is None:
            return None
        seen = self.visited.get(area)
        if not seen:
            return False
        try:
            lvl = self.maps.level_addr()
            rooms = self.maps.level_rooms(lvl) if lvl else []
        except Exception:
            rooms = []
        for r in rooms:
            if r.contains(wx, wy):
                return r.addr in seen
        return None

    def _loaded_waypoints(self) -> list:
        from .d2r_objects import WAYPOINTS
        try:
            units = self.r.units((UNIT_OBJECT,), with_stats=False)
        except Exception:
            return []
        wp_set = set(WAYPOINTS)
        found = [u for u in units
                 if getattr(u, "type", UNIT_OBJECT) == UNIT_OBJECT
                 and u.cls in wp_set]
        if found:
            area = self._area or self.area()
            if area is not None and not hasattr(self, "wp_coords"):
                self.wp_coords = {}
            if area is not None:
                self.wp_coords[area] = (found[0].x, found[0].y)
        return found

    def needs_waypoint(self, area: Optional[int] = None) -> bool:
        """True when this area has an unactivated waypoint (or we haven't
        verified it active yet)."""
        area = area if area is not None else self.area()
        if area is None or area in TOWNS:
            return False
        wps = self._loaded_waypoints()
        if any(getattr(u, "mode", 0) != 0 for u in wps):
            wp_done = getattr(self, "wp_done", None)
            if wp_done is not None:
                wp_done.add(area)
            cb = getattr(self, "on_waypoint_active", None)
            if callable(cb):
                try:
                    cb(area)
                except Exception:
                    pass
            return False
        if any(getattr(u, "mode", 0) == 0 for u in wps):
            return True
        from .d2r_waypoints import LEVEL_ACT
        wp_done = getattr(self, "wp_done", set())
        wp_known = getattr(self, "wp_known", None)
        if area not in LEVEL_ACT or area in wp_done or wp_known is None:
            return False
        try:
            known = wp_known()
        except Exception:
            known = None
        if known is not None and area in known:
            if isinstance(wp_done, set):
                wp_done.add(area)
            return False
        return True

    def _waypoint_step(self, area: int, p, rooms: List[RoomRect]
                       ) -> Optional[NavResult]:
        if area in TOWNS:
            return None
        wp_done = self.__dict__.setdefault("wp_done", set())
        announced = self.__dict__.setdefault("_wp_announced", set())
        cb = getattr(self, "on_waypoint_active", None)
        wps = self._loaded_waypoints()
        if any(getattr(u, "mode", 0) != 0 for u in wps):
            if area not in wp_done:
                wp_done.add(area)
                if callable(cb):
                    try:
                        cb(area)
                    except Exception:
                        pass
                logger.info("WAYPOINT: %s waypoint is already active",
                            level_name(area))
            return None
        unlit = [u for u in wps if getattr(u, "mode", 0) == 0]
        if unlit:
            u = min(unlit, key=lambda item: math.hypot(item.x - p.x,
                                                       item.y - p.y))
            if area not in announced:
                announced.add(area)
                logger.info("WAYPOINT: %s waypoint spotted at %.0f,%.0f "
                            "(%.0f away) -- prioritizing it",
                            level_name(area), u.x, u.y,
                            math.hypot(u.x - p.x, u.y - p.y))
            return self.move_toward((u.x, u.y),
                                    why=f"to the {level_name(area)} waypoint")
        if not self.needs_waypoint(area) or not rooms:
            return None
        if area not in announced:
            announced.add(area)
            logger.info("WAYPOINT: entered %s without its waypoint -- "
                        "searching for the waypoint before continuing",
                        level_name(area))
        from .d2r_objects import WAYPOINTS
        placed = self.preset_goal(WAYPOINTS, why=f"the {level_name(area)} "
                                  "waypoint")
        if placed is not None:
            return self.move_far((placed.x, placed.y), why=f"to the "
                                 f"{level_name(area)} waypoint (placed "
                                 "in memory)")
        seen = self.visited.get(area, set())
        todo = [r for r in rooms if r.addr not in seen
                and self.room_fail[r.addr] < ROOM_FAIL_LIMIT]
        if not todo:
            wp_done.add(area)
            logger.info("WAYPOINT: swept all rooms of %s without finding the "
                        "waypoint -- continuing", level_name(area))
            return None
        target = min(todo, key=lambda r: math.hypot(r.center[0] - p.x,
                                                    r.center[1] - p.y))
        res = self.move_toward(
            target.center,
            why=f"finding {level_name(area)} waypoint ({len(seen)}/{len(rooms)})")
        if not res.moved:
            self.room_fail[target.addr] += 1
        return res

    FIELD_WP_RANGE = 85.0        # world units: a waypoint "right here"

    def _field_waypoint(self, area: int, tgt: int, p) -> Optional[NavResult]:
        """A waypoint standing near the character in the field: take it
        when it beats walking (user, 19:15: after Akara the bot walked from
        Dark Wood back to Stony Field past the Dark Wood waypoint). Only a
        waypoint already loaded nearby is used -- walk_to would otherwise
        go looking for one. WaypointTravel.choose compares with walking."""
        wp = self.waypoint_hook
        if wp is None:
            return None
        n = route_len(area, tgt)
        if n is not None and n < 2:
            return None                  # next door: just walk
        from .d2r_objects import WAYPOINTS
        try:
            near = [u for u in self.r.units((UNIT_OBJECT,), with_stats=False)
                    if u.cls in WAYPOINTS and math.hypot(
                        u.x - p.x, u.y - p.y) <= self.FIELD_WP_RANGE]
        except Exception:
            near = []
        if not near:
            return None
        try:
            return wp(area, tgt)
        except Exception as exc:
            logger.warning("field waypoint failed: %s", exc)
            return None

    def travel(self, level_no: int) -> NavResult:
        """One step toward a neighbouring level, over its border or through
        its entrance, whichever links them."""
        here = self.area()
        hop = route_hop(here, level_no) if here is not None else None
        if hop is not None and hop[0] == level_no and hop[1] == "warp":
            return self.warp_step(level_no)
        return self.goto_level(level_no)

    def warp_rooms(self, target: int) -> list:
        """Rooms of this level that touch a room of `target` (the game lists
        rooms across a warp as neighbours too) -- where its entrance is."""
        here = self.area()
        key = (here or -1, target)
        if key in self._warp_rooms:
            return self._warp_rooms[key]
        # An empty answer is asked again after a few seconds: the rooms of a
        # level next door are linked once the game has built it, and the
        # Lost City never found the Valley of Snakes from a cached [].
        misses = self.__dict__.setdefault("_warp_miss", {})
        miss = misses.get(key)
        if miss is not None and time.monotonic() - miss < WARP_ROOMS_RETRY:
            return []
        if not hasattr(self.maps, "_near_room2"):
            return []
        out = []
        lvl = self.maps.level_addr()
        for room in (self.maps.level_rooms(lvl) if lvl else []):
            for n2 in self.maps._near_room2(room.addr):
                lv = self.maps._room2_level(n2)
                if lv and self.maps.level_no(lv) == target:
                    out.append(room)
                    break
        if not out:
            misses[key] = time.monotonic()
            return out
        misses.pop(key, None)
        self._warp_rooms[key] = out
        if out:
            logger.info("WARP: %s entrance is in %d room(s) of %s, nearest "
                        "at %.0f,%.0f", level_name(target), len(out),
                        level_name(here), *out[0].center)
        return out

    # ---- map reading: the game's names for rooms (bot/lvlprest_table.py)

    def _room_pieces(self) -> Dict[int, Optional[int]]:
        """Room2 address -> LvlPrest Def for every room of this level, read
        once per level (the layout does not change within a game)."""
        maps = getattr(self, "maps", None)
        piece_fn = getattr(maps, "room_piece", None)
        if maps is None or not callable(piece_fn):
            return {}
        try:
            lvl = maps.level_addr()
            if not lvl or not self._level_is_here(lvl):
                return {}
            rooms = maps.level_rooms(lvl)
        except Exception:
            return {}
        cache = self.__dict__.setdefault("_pieces_cache", {})
        key = (getattr(self, "_game", None), lvl, len(rooms))
        hit = cache.get(key)
        if hit is not None:
            return hit
        out: Dict[int, Optional[int]] = {}
        for r in rooms:
            try:
                out[r.addr] = piece_fn(r)
            except Exception:
                out[r.addr] = None
        if len(cache) > 64:
            cache.clear()
        cache[key] = out
        return out

    def _piece_label(self, room) -> str:
        from ..lvlprest_table import PIECES
        piece = self._room_pieces().get(room.addr)
        hit = PIECES.get(piece)
        return hit[0] if hit else f"piece {piece}"

    EXIT_KIND_ORDER_ON = ("next", "down", "entrance", "prev")
    EXIT_KIND_ORDER_BACK = ("prev", "next", "down", "entrance")

    def exit_rooms_by_piece(self, target: int) -> list:
        """Rooms of this level whose LvlPrest name marks a way out (next,
        down, prev, entrance), the likely one for `target` first: the way
        back ("prev") when `target` is the level this one was entered from,
        else the way on; nearest first within a kind. [] when the level's
        rooms carry no such names."""
        from ..lvlprest_table import piece_kind
        here = self.area()
        pieces = self._room_pieces()
        if not pieces:
            return []
        try:
            lvl = self.maps.level_addr()
            rooms = self.maps.level_rooms(lvl) if lvl else []
        except Exception:
            return []
        game = getattr(self, "_game", None)
        came = self.__dict__.get("_entered_from", {}).get((game, here))
        order = self.EXIT_KIND_ORDER_BACK if target == came \
            else self.EXIT_KIND_ORDER_ON
        p = self.r.player()
        found = []
        for r in rooms:
            kind = piece_kind(pieces.get(r.addr))
            if kind in order:
                d = math.hypot(r.center[0] - p.x, r.center[1] - p.y) \
                    if p is not None else 0.0
                found.append((order.index(kind), d, r))
        found.sort(key=lambda t: (t[0], t[1]))
        out = [r for _k, _d, r in found]
        said = self.__dict__.setdefault("_exit_named_said", set())
        if out and (game, here, target) not in said:
            said.add((game, here, target))
            logger.info("MAP: %s names %d way(s) out: %s -- for %s, the %s "
                        "room at %.0f,%.0f first", level_name(here), len(out),
                        ", ".join(sorted({self._piece_label(r)
                                          for r in out})),
                        level_name(target), self._piece_label(out[0]),
                        *out[0].center)
        return out

    WARP_CLICK_RANGE = 6.0
    WARP_ROOM_REACHED = 8.0       # this close to a linked room's centre
    WARP_LIFTS = (45, 20, 70, 0, 95, -15)
    # where inside an entrance's clickable area to click, try by try
    # (fractions of its width and height from the top-left corner)
    WARP_BOX_POINTS = ((0.5, 0.5), (0.5, 0.3), (0.5, 0.7), (0.3, 0.5),
                       (0.7, 0.5), (0.5, 0.15))
    # the original game's pixels -> this screen's at 1080p: 16 px per
    # tile step across there, ISO_A_1080 (28.5) here
    WARP_BOX_SCALE = 28.5 / 16.0

    def _warp_box_point(self, t, p, box, n: int):
        """Screen point inside tile `t`'s clickable area for try `n`."""
        try:
            sx, sy = self.r.world_to_screen(t.x, t.y, p.x, p.y)
        except Exception:
            return None
        fx, fy = self.WARP_BOX_POINTS[n % len(self.WARP_BOX_POINTS)]
        w = float(getattr(self.r, "screen_w", 1920) or 1920)
        h = float(getattr(self.r, "screen_h", 1080) or 1080)
        k = self.WARP_BOX_SCALE
        bx = box[0] + fx * box[2]
        by = box[1] + fy * box[3]
        return (int(round(sx + bx * k * w / 1920.0)),
                int(round(sy + by * k * h / 1080.0)))

    def _on_play_area(self, sx: float, sy: float) -> bool:
        """On screen, clear of the edges and the bottom panel."""
        w = float(getattr(self.r, "screen_w", 1920) or 1920)
        h = float(getattr(self.r, "screen_h", 1080) or 1080)
        return 40 <= sx <= w - 40 and 40 <= sy <= h * 0.85

    OBJECT_ENTRANCE_REACH = 10.0

    def _object_entrance(self, target: int, p) -> Optional[NavResult]:
        """An entrance that is an object (OBJECT_ENTRANCES): walk to it and
        click it. None when there is none, or it is not loaded yet (the
        tile search then sweeps the level, which loads it)."""
        try:
            here = self.area()
        except Exception:
            here = None
        classes = entrance_object_classes(here, target)
        objs = getattr(self, "objects", None)
        if not classes or objs is None:
            return None
        try:
            found = objs.find(classes)
        except Exception as exc:
            logger.debug("object entrance scan failed: %s", exc)
            return None
        if not found:
            found = self._objects_leading_to(target)
        if not found:
            return None
        o = min(found, key=lambda o: math.hypot(o.x - p.x, o.y - p.y))
        d = math.hypot(o.x - p.x, o.y - p.y)
        if d > tuning.get("nav.object_entrance_reach",
                          self.OBJECT_ENTRANCE_REACH):
            res = self.move_toward((o.x, o.y), why=f"to the "
                                   f"{level_name(target)} entrance")
            # an entrance in a wall (the hole into Duriel's Lair) stands on
            # tiles that cannot be walked: when no step gets closer, click
            # it from here if it is near enough to be on screen
            if getattr(res, "moved", False) or d > 16.0:
                return res
        logger.info("WARP: taking the %s entrance (object %d)",
                    level_name(target), o.cls)
        if objs.enter(o, lambda: self.area() == target):
            return NavResult("arrived", True, detail=level_name(target))
        return NavResult("blocked", False, detail=f"the {level_name(target)}"
                         " entrance did not take us")

    def _objects_leading_to(self, target: int) -> list:
        """Loaded objects of a class we do not know whose interact byte
        (ObjectData +0x08, a portal's destination) reads `target`: the
        way in when OBJECT_ENTRANCES has the wrong class."""
        try:
            from .d2r import U_DATA
            from .d2r_objects import OBJECTS
            units = self.r.units((UNIT_OBJECT,), with_stats=False)
        except Exception:
            return []
        out = []
        for u in units:
            if u.cls in OBJECTS:
                continue
            try:
                data = self.r.src.pointer(u.addr + U_DATA)
                raw = self.r.src.read_or_none(data, 0x10) if data else None
            except Exception:
                raw = None
            if raw and len(raw) > 0x08 and raw[0x08] == target:
                if getattr(self, "_obj_dest_logged", None) != u.cls:
                    self._obj_dest_logged = u.cls
                    logger.info("WARP: object %d reads as the way to %s "
                                "(not the class we expected)", u.cls,
                                level_name(target))
                out.append(u)
        return out

    def _seek_object_entrance(self, here: int, target: int, p
                              ) -> NavResult:
        """The way into `target` is an object that is not loaded yet:
        walk the level's rooms to load it -- never an entrance tile, which
        leads somewhere else."""
        if getattr(self, "_obj_seek_logged", None) != (here, target):
            self._obj_seek_logged = (here, target)
            logger.info("WARP: the way into %s is a portal object -- "
                        "searching %s for it%s", level_name(target),
                        level_name(here),
                        " (middle first)" if OBJECT_ENTRANCE_SEEK.get(target)
                        == "center" else
                        " (beside the Orifice)" if target == 73 else "")
        placed = self.preset_goal(OBJECT_ENTRANCES.get(target, ()),
                                  why=f"the {level_name(target)} entrance")
        if placed is not None and math.hypot(placed.x - p.x,
                                             placed.y - p.y) > 6.0:
            return self.move_far((placed.x, placed.y), why=f"to the "
                                 f"{level_name(target)} entrance "
                                 "(placed in memory)")
        seek = OBJECT_ENTRANCE_SEEK.get(target)
        objs = getattr(self, "objects", None)
        if isinstance(seek, tuple) and seek[0] == "object" \
                and objs is not None:
            # the entrance opens beside this object: go and stand there
            try:
                near = objs.find({seek[1]})
            except Exception:
                near = []
            if not near:
                pr = self.preset_goal({seek[1]}, why=f"object {seek[1]}, "
                                      f"where the {level_name(target)} "
                                      "entrance opens")
                near = [pr] if pr is not None else []
            if near:
                o = near[0]
                if math.hypot(o.x - p.x, o.y - p.y) > 6.0:
                    return self.move_toward((o.x, o.y), why=f"to where the "
                                            f"{level_name(target)} entrance "
                                            "opens")
                return NavResult("blocked", detail=f"at the {seek[1]} object;"
                                 f" no {level_name(target)} entrance open")
        lvl = self.maps.level_addr()
        rooms = self.maps.level_rooms(lvl) if lvl else []
        if not rooms:
            return NavResult("no_map", detail="no rooms for this level")
        self._mark_visited(here, rooms, p.x, p.y)
        seen = self.visited.get(here, set())
        todo = [r for r in rooms if r.addr not in seen
                and self.room_fail[r.addr] < ROOM_FAIL_LIMIT]
        if not todo:
            self.visited[here] = set()
            for r in rooms:
                self.room_fail[r.addr] = 0
            return NavResult("blocked", detail=f"{level_name(target)} "
                             "portal not found -- searching again")
        if OBJECT_ENTRANCE_SEEK.get(target) == "center":
            cx = sum(r.center[0] for r in rooms) / len(rooms)
            cy = sum(r.center[1] for r in rooms) / len(rooms)
            goal = min(todo, key=lambda r: math.hypot(r.center[0] - cx,
                                                      r.center[1] - cy))
        else:
            goal = min(todo, key=lambda r: math.hypot(r.center[0] - p.x,
                                                      r.center[1] - p.y))
        res = self.move_toward(goal.center, why=f"looking for the "
                               f"{level_name(target)} portal")
        if not res.moved:
            self.room_fail[goal.addr] += 1
        return res

    # ---- placements and dead ends: where things are, from memory --------

    def far_dist(self, goal: Tuple[float, float]) -> Optional[float]:
        """How far the goal is along the chain of rooms (centre to centre,
        then straight in the last room); straight-line when no chain is
        known."""
        p = self.r.player()
        if p is None:
            return None
        straight = math.hypot(goal[0] - p.x, goal[1] - p.y)
        maps = getattr(self, "maps", None)
        path_fn = getattr(maps, "room_path", None)
        if not callable(path_fn):
            return straight
        try:
            lvl = maps.level_addr()
            path = path_fn(lvl, (p.x, p.y), goal) if lvl else []
        except Exception:
            path = []
        if len(path) <= 1:
            return straight
        pts = [(p.x, p.y)] + [r.center for r in path[1:-1]] + [goal]
        return sum(math.hypot(b[0] - a[0], b[1] - a[1])
                   for a, b in zip(pts, pts[1:]))

    def move_far(self, goal: Tuple[float, float], why: str = "") -> NavResult:
        """Toward a goal anywhere in this level: through the chain of rooms
        that joins ours to the goal's (from the level layout in memory), one
        room at a time. Straight toward the goal fails when the closest
        walkable spot is a ledge (2026-11-24 17:12-17:13 Arcane Sanctuary:
        from the east arm the north end is "closer" over the void, and two
        branch ends were given up 380 away)."""
        p = self.r.player()
        maps = getattr(self, "maps", None)
        path_fn = getattr(maps, "room_path", None)
        if p is None or not callable(path_fn):
            return self.move_toward(goal, why=why)
        try:
            lvl = maps.level_addr()
            path = path_fn(lvl, (p.x, p.y), goal) if lvl else []
        except Exception as exc:
            logger.debug("room path failed: %s", exc)
            path = []
        # no closer for a few moves: the way on may be a teleport pad
        d_now = self.far_dist(goal)
        prog = self.__dict__.setdefault("_far_prog", {})
        key = (getattr(self, "_game", None), self._area,
               int(goal[0]) // 5, int(goal[1]) // 5)
        best, stalls = prog.get(key, (d_now, 0))
        if d_now is not None and best is not None and d_now < best - 3.0:
            best, stalls = d_now, 0
        else:
            stalls += 1
        prog[key] = (best if best is not None else d_now, stalls)
        if stalls >= tuning.get("nav.pad_after_stalls", PAD_AFTER_STALLS):
            res = self.pad_step(goal, why)
            if res is not None:
                if getattr(res, "status", "") == "arrived":
                    prog[key] = (self.far_dist(goal), 0)
                return res
        if len(path) <= 2:
            return self.move_toward(goal, why=why)
        nxt = path[2] if len(path) > 3 else path[1]
        return self.move_toward(nxt.center, why=f"{why} (room {len(path)-1} "
                                "rooms away)")

    def pad_step(self, goal: Tuple[float, float], why: str = ""
                 ) -> Optional[NavResult]:
        """Take the teleport pad that leads toward `goal`: walk up to it and
        left-click it. Skips the pad we just arrived on and pads that took
        us farther from the goal this game. None when there is no pad to
        try."""
        p = self.r.player()
        objs = getattr(self, "objects", None)
        if p is None or objs is None or not hasattr(objs, "enter"):
            return None
        classes = set(PAD_CLASSES) | {
            int(c) for c in tuning.get("nav.pad_classes", [])
            if isinstance(c, (int, float))}
        reach = tuning.get("nav.pad_reach", PAD_REACH)
        walk_reach = tuning.get("nav.pad_walk_reach", PAD_WALK_REACH)
        try:
            near_by = [u for u in self.r.units((UNIT_OBJECT,),
                                               with_stats=False)
                       if u.cls in classes
                       and math.hypot(u.x - p.x, u.y - p.y) <= walk_reach]
        except Exception:
            return None
        # only pads in the rooms that join ours to the goal's: 12:25 ET a
        # pad up the north arm was ridden on the way to the south end
        path_fn = getattr(getattr(self, "maps", None), "room_path", None)
        if callable(path_fn):
            try:
                lvl = self.maps.level_addr()
                chain = path_fn(lvl, (p.x, p.y), goal) if lvl else []
            except Exception:
                chain = []
            if chain:
                near_by = [u for u in near_by
                           if any(r.contains(u.x, u.y) for r in chain)]
        # only pads the character can walk up to: 10:13 and 10:16 ET the
        # pad nearest the goal (28 away) stood on the next platform, and the
        # bot walked at it until the arm's end was given up. Without a map
        # to check, the pads within PAD_REACH as before.
        ok = self._walkable_to([(u.x, u.y) for u in near_by])
        if ok is None:
            pads = [u for u in near_by
                    if math.hypot(u.x - p.x, u.y - p.y) <= reach]
        else:
            pads = [u for u, good in zip(near_by, ok) if good]
        game = getattr(self, "_game", None)
        st = self.__dict__.setdefault("_pad_state", {})
        if st.get("game") != game:
            st.clear()
            st.update(game=game, bad=set(), landed=None)
        landed = st.get("landed")
        pads = [u for u in pads
                if (int(u.x), int(u.y)) not in st["bad"]
                and (landed is None
                     or math.hypot(u.x - landed[0], u.y - landed[1]) > 8.0)]
        if not pads:
            return None
        pad = min(pads, key=lambda u: math.hypot(u.x - goal[0],
                                                 u.y - goal[1]))
        d_pad = math.hypot(pad.x - p.x, pad.y - p.y)
        from .d2r_objects import CLICK_RANGE
        if d_pad > CLICK_RANGE:
            return self.move_toward((pad.x, pad.y),
                                    why=f"{why} (to the teleport pad)")
        before = self.far_dist(goal)
        x0, y0 = p.x, p.y
        logger.info("NAV: %s -- walking gets no closer: taking the teleport "
                    "pad at %.0f,%.0f", why or "goal", pad.x, pad.y)

        def jumped() -> bool:
            q = self.r.player()
            return q is not None and math.hypot(q.x - x0, q.y - y0) > PAD_JUMP
        ok = objs.enter(pad, jumped, wait=2.0)
        q = self.r.player()
        if not ok or q is None:
            st["bad"].add((int(pad.x), int(pad.y)))
            logger.info("NAV: the teleport pad at %.0f,%.0f did not take us "
                        "anywhere -- not trying it again", pad.x, pad.y)
            return NavResult("blocked", detail="teleport pad did nothing")
        st["landed"] = (q.x, q.y)
        after = self.far_dist(goal)
        if before is not None and after is not None and after > before + 10:
            st["bad"].add((int(pad.x), int(pad.y)))
            logger.info("NAV: the pad at %.0f,%.0f took us to %.0f,%.0f, "
                        "farther from the goal (%.0f -> %.0f) -- not taking "
                        "it again", pad.x, pad.y, q.x, q.y, before, after)
        else:
            logger.info("NAV: the pad at %.0f,%.0f took us to %.0f,%.0f "
                        "(%s -> %s from the goal)", pad.x, pad.y, q.x, q.y,
                        "?" if before is None else f"{before:.0f}",
                        "?" if after is None else f"{after:.0f}")
        return NavResult("arrived", True, detail="teleport pad")

    def _walkable_to(self, points) -> Optional[List[bool]]:
        """For each point (a pad, cut out of the walk grid with its
        clearance): can the character walk up next to it on the ground
        loaded now? None when there is no map to tell."""
        if not points:
            return []
        out = [False] * len(points)
        try:
            p = self.r.player()
            m = self.maps.local_map()
            start = m.cell(p.x, p.y) if (m is not None and p is not None) \
                else None
            if start is None:
                return None
            walk = self._walk_grid(m, start)
            dist = distance_field(walk, start)
        except Exception as exc:
            logger.debug("pad reach check failed: %s", exc)
            return None
        ring = int(math.ceil(PAD_CLEARANCE)) + 3
        h, w = dist.shape
        for i, (x, y) in enumerate(points):
            c = m.cell(x, y)
            if c is None:
                continue
            win = dist[max(0, c[1] - ring):min(h, c[1] + ring + 1),
                       max(0, c[0] - ring):min(w, c[0] + ring + 1)]
            out[i] = bool((win >= 0).any())
        return out

    def preset_goal(self, classes, ptype: int = 2, why: str = ""):
        """The nearest placement (Room2 preset unit) of one of `classes` in
        this level, or None while the game has not filled it in. Logged
        once per game and level."""
        maps = getattr(self, "maps", None)
        find = getattr(maps, "find_presets", None)
        p = self.r.player()
        if not callable(find) or p is None or not classes:
            return None
        try:
            lvl = maps.level_addr()
            if not self._level_is_here(lvl):
                return None
            found = find(classes, ptype, level_addr=lvl)
        except Exception as exc:
            logger.debug("preset lookup failed: %s", exc)
            return None
        if not found:
            return None
        g = min(found, key=lambda pr: math.hypot(pr.x - p.x, pr.y - p.y))
        self._learn_piece_of(g.room)
        key = (getattr(self, "_game", None), self._area, g.cls)
        logged = self.__dict__.setdefault("_preset_logged", set())
        if key not in logged:
            logged.add(key)
            logger.info("MEMORY: %s placed at %.0f,%.0f (%s %d, %.0f away)",
                        why or f"object {g.cls}", g.x, g.y,
                        "monster" if ptype == 1 else "object", g.cls,
                        math.hypot(g.x - p.x, g.y - p.y))
        return g

    def _learn_piece_of(self, room_addr: int) -> None:
        """Record what the room's layout piece holds (its placements)."""
        maps = getattr(self, "maps", None)
        piece_fn = getattr(maps, "room_piece", None)
        if not callable(piece_fn) or self._area is None:
            return
        try:
            lvl = maps.level_addr()
            if not self._level_is_here(lvl):
                return
            room = next((r for r in maps.level_rooms(lvl)
                         if r.addr == room_addr), None)
            piece = piece_fn(room) if room is not None else None
            here = [pr.cls for pr in maps.level_presets(lvl)
                    if pr.room == room_addr]
        except Exception as exc:
            logger.debug("piece of room failed: %s", exc)
            return
        if piece is not None and here and record_piece(self._area, piece,
                                                       here):
            logger.info("MEMORY: %s layout piece %d holds objects %s -- "
                        "remembered", level_name(self._area), piece,
                        sorted(set(here)))

    END_REACHED = 12.0           # world units from a dead-end room's centre
    END_STALLS = 15              # tries without getting closer to an end

    def seek_dead_ends(self, why: str, classes=()) -> Optional[NavResult]:
        """Walk to the ends of this level's branches (from the room layout
        in memory), nearest first: where a quest object or a boss that is
        not placed yet usually is. None once every end has been reached."""
        maps = getattr(self, "maps", None)
        p = self.r.player()
        if maps is None or p is None or not hasattr(maps, "dead_end_rooms"):
            return None
        lvl = maps.level_addr()
        try:
            ends = maps.dead_end_rooms(lvl) if lvl else []
        except Exception as exc:
            logger.debug("dead ends failed: %s", exc)
            return None
        if not ends:
            return None
        key = (getattr(self, "_game", None), self._area)
        done = self.__dict__.setdefault("_ends_done", {}).setdefault(key, set())
        fails = self.__dict__.setdefault("_end_fails", {})
        # an end whose placements are in memory without what we look for
        # is ruled out without walking there (2026-11-24 17:22: the west
        # and east ends were filled in, neither with the Journal -- the
        # Summoner was up the north or south arm)
        known_end = None
        if classes:
            try:
                placed = maps.level_presets(lvl)
            except Exception:
                placed = []
            want = set(classes)
            piece_fn = getattr(maps, "room_piece", None)
            for r in ends:
                piece = None
                if callable(piece_fn):
                    try:
                        piece = piece_fn(r)
                    except Exception:
                        piece = None
                here = [pr for pr in placed if pr.room == r.addr]
                if here and piece is not None:
                    record_piece(self._area, piece, [pr.cls for pr in here])
                holds = piece_holds(self._area, piece, want)
                if holds is True and r.addr not in done:
                    known_end = r
                    if getattr(self, "_piece_logged", None) != (key, r.addr):
                        self._piece_logged = (key, r.addr)
                        logger.info("NAV: %s -- the branch end at %.0f,%.0f "
                                    "is layout piece %d, seen holding it "
                                    "before: going there", why, r.center[0],
                                    r.center[1], piece)
                elif r.addr not in done and (
                        (here and not any(pr.cls in want for pr in here))
                        or holds is False):
                    done.add(r.addr)
                    logger.info("NAV: the branch end at %.0f,%.0f%s does not "
                                "hold %s -- ruled out", r.center[0],
                                r.center[1], f" (piece {piece})"
                                if piece is not None else "", why)
        for r in ends:
            if r.contains(p.x, p.y) or math.hypot(
                    r.center[0] - p.x, r.center[1] - p.y) < tuning.get(
                    "nav.end_reached", self.END_REACHED):
                done.add(r.addr)
        todo = [r for r in ends if r.addr not in done]
        if known_end is not None and known_end.addr not in done:
            todo = [known_end]
        if not todo:
            return None
        if getattr(self, "_ends_logged", None) != key:
            self._ends_logged = key
            logger.info("NAV: %s -- checking the %d branch end(s) of %s, "
                        "nearest first", why, len(todo),
                        level_name(self._area))
        r = min(todo, key=lambda r: math.hypot(r.center[0] - p.x,
                                               r.center[1] - p.y))
        d0 = self.far_dist(r.center) or 0.0
        res = self.move_far(r.center, why=f"{why} (branch end)")
        # given up only when no step gets closer for a while: an end far
        # off is not loaded yet and single moves fail during fights
        # (2026-11-24 16:57:58: skipped the east end, 280 away, after six
        # failed moves spread over two runs)
        d1 = self.far_dist(r.center)
        d1 = d0 if d1 is None else d1
        best, stalls = fails.get(r.addr, (d0, 0))
        rides = self.__dict__.setdefault("_end_pad_rides", {})
        if getattr(res, "detail", "") == "teleport pad" and \
                rides.get(r.addr, 0) < tuning.get("nav.pad_jumps_per_end",
                                                  PAD_JUMPS_PER_END):
            # a pad ride is a try of another way along the arm, not a step
            # that got nowhere (a pad that led away is not taken again)
            rides[r.addr] = rides.get(r.addr, 0) + 1
            if d1 < best - 2.0:
                fails[r.addr] = (d1, 0)
            return res
        if d1 < best - 2.0:
            fails[r.addr] = (d1, 0)
        else:
            fails[r.addr] = (best, stalls + 1)
            limit = tuning.get("nav.end_stalls", self.END_STALLS)
            if stalls + 1 >= limit:
                done.add(r.addr)
                logger.info("NAV: no closer to the branch end at %.0f,%.0f "
                            "in %d tries (%.0f away) -- skipping it",
                            r.center[0], r.center[1], limit, best)
        return res

    def _sweep_todo(self, here, p) -> list:
        """Rooms of this level not walked through yet (marks the ones near
        the player as visited)."""
        maps = getattr(self, "maps", None)
        if maps is None:
            return []
        lvl = maps.level_addr()
        all_rooms = maps.level_rooms(lvl) if lvl else []
        self._mark_visited(here, all_rooms, p.x, p.y)
        seen = self.visited.get(here, set())
        return [r for r in all_rooms if r.addr not in seen]

    def _tiles_of_this_level(self, tiles: list) -> list:
        """Entrance tiles inside this level's rectangle. The rooms across
        an entrance are loaded too, and their tiles with them: 2026-12-19
        17:29-17:35 ET, Flayer Dungeon Level 2 (10000-11000, 9500-10500):
        the bot went for "Act 3 Dungeon Down" at 10186,8089 -- Level 1's
        stairs, inside Level 1 (10000-11000, 8000-9000) -- found it could
        not be reached, and tried again 300 times in 5 minutes; the room the
        game links to Level 3 was never walked to."""
        maps = getattr(self, "maps", None)
        if maps is None or not tiles:
            return tiles
        try:
            lvl = maps.level_addr()
            rect = maps.level_rect(lvl) if lvl else None
        except Exception:
            rect = None
        if not rect:
            return tiles
        x0, y0, w, h = rect
        out = [t for t in tiles
               if x0 - 2 <= t.x <= x0 + w + 2 and y0 - 2 <= t.y <= y0 + h + 2]
        if len(out) < len(tiles):
            said = self.__dict__.setdefault("_foreign_tiles_said", set())
            for t in tiles:
                if t in out:
                    continue
                k = (getattr(self, "_game", None), t.cls, int(t.x), int(t.y))
                if k not in said:
                    said.add(k)
                    logger.info("WARP: tile %d at %.0f,%.0f is outside %s "
                                "(another level's, loaded with the rooms "
                                "across an entrance) -- not ours to take",
                                t.cls, t.x, t.y, level_name(self.area()))
        return out

    def warp_step(self, target: int) -> NavResult:
        """Go into a cave/dungeon/tower/stairs: find the entrance tile,
        walk to it, click it. The area change is seen by area() (and the
        tile's destination learned)."""
        here = self.area()
        if here == target:
            return NavResult("arrived", detail=level_name(target))
        p = self.r.player()
        if p is None or here is None:
            return NavResult("no_map", detail="no player")
        res = self._object_entrance(target, p)
        if res is not None:
            return res
        if entrance_object_classes(here, target) is not None:
            return self._seek_object_entrance(here, target, p)
        rooms = self.warp_rooms(target)

        def near_rooms(t) -> bool:
            return any(r.x - 15 <= t.x <= r.x + r.w + 15
                       and r.y - 15 <= t.y <= r.y + r.h + 15 for r in rooms)
        cands = []
        exhausted = []
        # tiles only GUESSED to lead elsewhere: tried when nothing else is
        # left (3: by the saved tile-class table, 4: by this game's arrival
        # guess). A clicked tile's result is a fact and is never retried.
        guessed_away = []
        try:
            tiles = self.r.warps()
        except Exception:
            tiles = []
        tiles = self._tiles_of_this_level(tiles)
        max_tries = 2 * len(self.WARP_LIFTS)
        for t in tiles:
            key = (here, t.cls, int(t.x), int(t.y))
            dest = self.tile_dest(here, t)
            if dest is not None and dest != target:
                own = self.warp_dest.get(key)
                rank = 3 if own is None else (4 if key in self._guessed
                                              else None)
                if rank is not None \
                        and self._warp_tries[key] < max_tries:
                    guessed_away.append(
                        (rank, math.hypot(t.x - p.x, t.y - p.y), t, key))
                continue                       # known to lead elsewhere
            rank = 0 if dest == target else (1 if near_rooms(t) else 2)
            entry = (rank, math.hypot(t.x - p.x, t.y - p.y), t, key)
            if self._warp_tries[key] >= max_tries:
                if rank <= 1:
                    exhausted.append(entry)
                continue
            cands.append(entry)
        # Never permanently blacklist the only known exit(s) to our target
        # (e.g. Maggot Lair Level 1 -> Far Oasis): reset retries and keep
        # trying after repositioning instead of spinning in place forever.
        if not cands and exhausted:
            for _rank, _d, _t, key in exhausted:
                self._warp_tries[key] = 0
            cands = exhausted
        if not cands and guessed_away:
            # 2026-11-23 14:19: arrived in Sewers Level 2 by waypoint, only
            # the stairs back up were loaded, and the bot went for them
            # instead of walking to the room the Level 3 stairs are in.
            # A guess is a last resort only at the target's own entrance
            # rooms, or -- where those are unknown -- once the whole level
            # has been searched.
            if rooms:
                guessed_away = [g for g in guessed_away if near_rooms(g[2])]
            elif self._sweep_todo(here, p):
                guessed_away = []
        if not cands and guessed_away:
            r0 = min(guessed_away, key=lambda c: (c[0], c[1]))
            if getattr(self, "_guess_logged", None) != r0[3]:
                self._guess_logged = r0[3]
                logger.info("WARP: no other way to %s here -- trying the "
                            "entrance at %.0f,%.0f, only guessed to lead "
                            "elsewhere (%s)", level_name(target), r0[2].x,
                            r0[2].y, "saved tile class" if r0[0] == 3
                            else "arrival guess")
            cands = guessed_away
        if cands:
            rank, d, t, key = min(cands, key=lambda c: (c[0], c[1]))
            n = self._warp_tries[key]
            box = warp_select_box(t.cls)
            box_pt = self._warp_box_point(t, p, box, n) if box else None
            if d > self.WARP_CLICK_RANGE:
                res = self.move_toward((t.x, t.y),
                                       why=f"to the {level_name(target)} "
                                       "entrance")
                if res.moved:
                    return res
                # Walking gets no closer. A click on the entrance's own
                # clickable area makes the game walk there by itself:
                # 2026-12-19 15:07-15:13 ET Spider Forest, 171 side-steps
                # 13-60 away from the Spider Cavern entrance; the user then
                # walked there in 6 s and clicked it from 3.5 away.
                if d > 14.0 and not (box_pt is not None
                                     and self._on_play_area(*box_pt)):
                    return res
            intr = getattr(self, "interrupted", None)
            if callable(intr) and intr():
                return NavResult("blocked", False, detail="interrupted")
            if box_pt is not None:
                # inside the area the game takes a click on (LvlWarp
                # SelectX/Y/DX/DY): 2026-12-19 15:15-15:26 ET the bot clicked
                # Spider Cavern's way out 528 times at the tile's ground
                # point, which is left of that area, and never got out
                sx, sy = box_pt
                lift = None
                fx, fy = self.WARP_BOX_POINTS[n % len(self.WARP_BOX_POINTS)]
                how = f"point {fx:.2f},{fy:.2f} of its clickable area"
            else:
                learned_lift = getattr(self, "warp_lift", {}).get(
                    (here, t.cls))
                if learned_lift is not None:
                    lifts = (learned_lift,) + tuple(
                        v for v in self.WARP_LIFTS if v != learned_lift)
                else:
                    lifts = self.WARP_LIFTS
                lift = lifts[n % len(lifts)]
                sx, sy = self.r.world_to_screen(t.x, t.y, p.x, p.y)
                sy -= int(lift * self.r.screen_h / 1080)
                how = f"lift {lift}"
            logger.info("WARP: clicking the entrance (tile %d at %.0f,%.0f, "
                        "%.0f away, try %d, %s) for %s", t.cls, t.x, t.y,
                        d, n + 1, how, level_name(target))
            if self.input is not None:
                self.input.move_to(int(sx), int(sy))
                self.sleep(0.08)
                self.input.click(int(sx), int(sy), button="left")
            self._warp_tries[key] += 1
            self._warp_click = (here, key, time.monotonic())
            self._warp_click_lift = lift
            poll_end = time.monotonic() + 1.0
            for _ in range(20):
                self.sleep(0.05)
                if callable(intr) and intr():
                    break
                cur_area = self.area()
                if cur_area is not None and cur_area != here:
                    if cur_area == target:
                        return NavResult("arrived", True,
                                         detail=level_name(target))
                    break
                if self._has_close_hostile(max_dist=5.5):
                    logger.info("WARP: hostile closed to melee during enter "
                                "wait -- yielding to combat")
                    break
                if time.monotonic() >= poll_end:
                    break
            return NavResult("moved", True,
                             detail=f"entering {level_name(target)}")
        # Rooms the game links to the target, reached without an entrance
        # tile loaded in them: 2026-12-17 23:11 ET to 12-18 04:30 ET, Tower
        # Cellar Level 1 -- the room at 12560,5140 was the only one
        # linked to Level 2, the character stood in its centre for five
        # hours, and the only tile loaded was the way back up (8 of 14 rooms
        # never walked). Why the game linked that room is not known. Once
        # such a room is reached with no entrance in it, the rest of the
        # level is searched.
        checked = self.__dict__.setdefault("_warp_room_checked", set())
        left = [r for r in rooms if (here, target, r.addr) not in checked]
        if left:
            r = min(left, key=lambda r: math.hypot(r.center[0] - p.x,
                                                   r.center[1] - p.y))
            res = self.move_toward(r.center, why=f"to the "
                                   f"{level_name(target)} entrance")
            if res.moved:
                return res
            near = math.hypot(r.center[0] - p.x, r.center[1] - p.y) <= \
                self.WARP_ROOM_REACHED
            if not near and res.status != "arrived":
                return res
            checked.add((here, target, r.addr))
            # ...and ask the game again: after the restart at 09:16 ET the
            # same game linked a different room (12560,5020) -- the one with
            # the stairs. The first answer had been cached for five hours.
            self._warp_rooms.pop((here, target), None)
            logger.info("WARP: no %s entrance loaded in the room at "
                        "%.0f,%.0f the game links to it -- asking again and "
                        "searching the rest of %s", level_name(target),
                        *r.center, level_name(here))
        # Rooms the game's own tile names mark as a way out of this level
        # (bot/lvlprest_table.py: "Crypt Next W" holds the stairs down,
        # "Crypt Prev W" the way back): walked to straight, nearest first,
        # before any search -- what players call map reading (user,
        # 2026-12-19: "in the black marsh tower if you always go left you
        # will find the next level entrance").
        named = [r for r in self.exit_rooms_by_piece(target)
                 if (here, target, r.addr) not in checked
                 and self.room_fail[r.addr] < ROOM_FAIL_LIMIT]
        if named:
            r = named[0]
            res = self.move_far(r.center, why=f"to the {level_name(target)} "
                                f"entrance ({self._piece_label(r)})")
            if res.moved:
                return res
            near = r.contains(p.x, p.y) or math.hypot(
                r.center[0] - p.x, r.center[1] - p.y) <= self.WARP_ROOM_REACHED
            if not near:
                self.room_fail[r.addr] += 1
                return res
            checked.add((here, target, r.addr))
            logger.info("WARP: no %s entrance loaded in the %s room at "
                        "%.0f,%.0f -- trying the next one", level_name(target),
                        self._piece_label(r), *r.center)
        # where the entrance is is not known: sweep this level until a tile
        # shows up (rooms load as we pass)
        # rooms it could not get to are given up on, as in explore_step: the
        # nearest unreachable room was picked on every call (10:32, River
        # of Flame: "the closest reachable point to the goal is here")
        todo = [r for r in self._sweep_todo(here, p)
                if self.room_fail[r.addr] < ROOM_FAIL_LIMIT]
        if todo:
            r = min(todo, key=lambda r: math.hypot(r.center[0] - p.x,
                                                   r.center[1] - p.y))
            res = self.move_toward(r.center, why=f"looking for the "
                                   f"{level_name(target)} entrance")
            if not res.moved:
                self.room_fail[r.addr] += 1
            return res
        self.visited[here] = set()
        for k in [k for k in checked if k[0] == here and k[1] == target]:
            checked.discard(k)
        try:
            lvl = self.maps.level_addr()
            for r in (self.maps.level_rooms(lvl) if lvl else []):
                self.room_fail[r.addr] = 0
        except Exception:
            pass
        return NavResult("blocked", detail=f"{level_name(target)} entrance "
                         "not found")

    def _walk_to_rooms(self, m: LocalMap, p, walk, dist, start, here,
                       rooms: list, why: str) -> Optional[NavResult]:
        """Walk toward the nearest of `rooms` not yet visited. A room whose
        centre cannot be reached, or that the character gets no closer to
        in four tries, is given up (room_fail). None when none is left."""
        self._mark_visited(here, rooms, p.x, p.y)
        seen = self.visited.get(here, set())
        raw_dist_cache = None
        for r in rooms:
            if r.addr in seen or self.room_fail[r.addr] >= ROOM_FAIL_LIMIT:
                continue
            gc = m.cell(*r.center)
            if gc is not None and dist[gc[1], gc[0]] < 0:
                if raw_dist_cache is None:
                    raw_dist_cache = distance_field(m.walk, start)
                if raw_dist_cache[gc[1], gc[0]] < 0:
                    self.room_fail[r.addr] = ROOM_FAIL_LIMIT
        todo = [r for r in rooms if r.addr not in seen
                and self.room_fail[r.addr] < ROOM_FAIL_LIMIT]
        if not todo:
            return None
        target = min(todo, key=lambda r: math.hypot(
            r.center[0] - p.x, r.center[1] - p.y))
        # 2026-12-13 21:10 Kurast Docks: both rooms bordering Spider Forest
        # were given up "no closer in 4 tries" -- the way there goes round
        # the water first, and straight-line distance grows on the way.
        # Through the chain of rooms when one joins us to the target, and
        # progress counted along it (as move_far does for placements).
        chain = self._room_chain_len(target.center)
        d0 = (self.far_dist(target.center) if chain > 2 else None) \
            or math.hypot(target.center[0] - p.x, target.center[1] - p.y)
        with self._frontier_walk():
            if chain > 2:
                res = self.move_far(target.center, why=why)
            else:
                res = self._toward(m, p, walk, dist, target.center, why=why)
        round_ = self._frontier_used and getattr(res, "moved", False)
        tries = self.__dict__.setdefault("_room_tries", {})
        tries[target.addr] = tries.get(target.addr, 0) + 1
        p2 = self.r.player()
        d1 = ((self.far_dist(target.center) if chain > 2 else None)
              or (math.hypot(target.center[0] - p2.x,
                             target.center[1] - p2.y)
                  if p2 is not None else d0))
        if not hasattr(self, "_border_prog"):
            self._border_prog = {}
        best_d, stalls = self._border_prog.get(target.addr, (d0, 0))
        if d1 < best_d - 3.0:
            self._border_prog[target.addr] = (d1, 0)
        elif not round_:                 # going round is not a stall
            stalls += 1
            self._border_prog[target.addr] = (best_d, stalls)
        if not res.moved or self.stuck >= 2:
            self.room_fail[target.addr] += 1
        if stalls >= 4 or tries[target.addr] >= self.FAR_TRIES:
            self.room_fail[target.addr] = ROOM_FAIL_LIMIT
            logger.info("nav: giving up on the room at %.0f,%.0f (%s) -- "
                        "%s", *target.center, why,
                        "no closer in 4 tries" if stalls >= 4
                        else f"{self.FAR_TRIES} moves going round")
        return res

    # ---- level borders from memory ------------------------------------
    EXIT_REACH = 8.0           # world units: at the contact, step across
    EXIT_STEP = 6.0            # ... this far into the next level
    EXIT_FAIL = 4              # tries at one contact before the next one

    def walk_exits(self, target: int) -> List[Tuple[float, float, float,
                                                    float]]:
        """Where rooms of this level touch rooms of `target`, from the
        level layout in memory: (x, y, nx, ny) -- the middle of the shared
        edge and the unit step from our room into theirs. Nearest first.
        2026-12-13 Kurast Docks: the bot walked to the centres of rooms
        that merely list a Spider Forest room as a neighbour, and gave
        both up; the contacts themselves were never tried."""
        here = self.area()
        key = (getattr(self, "_game", None), here, target)
        cache = self.__dict__.setdefault("_exit_cache", {})
        if key in cache:
            pts = cache[key]
        else:
            pts = []
            maps = self.maps
            lvl = maps.level_addr()
            rooms = maps.level_rooms(lvl) if lvl else []
            other: Dict[int, RoomRect] = {}
            for room in rooms:
                for n2 in maps._near_room2(room.addr):
                    lv = maps._room2_level(n2)
                    if not lv or maps.level_no(lv) != target:
                        continue
                    if n2 not in other:
                        for o in maps.level_rooms(lv):
                            other[o.addr] = o
                    o = other.get(n2)
                    c = contact(room, o) if o is not None else None
                    if c is not None and c not in pts:
                        pts.append(c)
            if pts:
                cache[key] = pts
                logger.info("EXIT: %s meets %s at %d place(s) in memory: %s",
                            level_name(here), level_name(target), len(pts),
                            ", ".join(f"{x:.0f},{y:.0f}"
                                      for x, y, _a, _b in pts[:6]))
        p = self.r.player()
        if p is None:
            return list(pts)
        return sorted(pts, key=lambda c: math.hypot(c[0] - p.x,
                                                    c[1] - p.y))

    def _walk_to_exits(self, m, p, walk, dist, here: int,
                       target: int) -> Optional[NavResult]:
        """Walk to the nearest contact with `target` not given up yet
        (through the room chain), then step across it. None when every
        contact has been tried."""
        try:
            exits = self.walk_exits(target)
        except Exception as exc:
            logger.debug("exits from memory failed: %s", exc)
            return None
        fails = self.__dict__.setdefault("_exit_fail", {})
        game = getattr(self, "_game", None)
        todo = [c for c in exits
                if fails.get((game, here, int(c[0]), int(c[1])), 0)
                < self.EXIT_FAIL]
        if not todo:
            return None
        # One contact at a time, the one crossed at before first. 2026-12-19
        # 14:16 ET Kurast Docks: the first pick (5180,5000) was where every
        # earlier crossing had been (top edge, ~45% along, 28 times); 5 s
        # later another contact was nearer as the crow flies and the bot
        # switched, then again and again -- "its weird town exploration
        # thing", also seen in Normal.
        cur = self.__dict__.setdefault("_exit_current", {})
        ck = (game, here, target)
        pick = cur.get(ck)
        if pick is None or pick not in todo:
            pick = self._exits_by_crossings(here, target, todo)[0]
            cur[ck] = pick
        x, y, nx, ny = pick
        k = (game, here, int(x), int(y))
        why = f"the {level_name(target)} border at {x:.0f},{y:.0f}"
        said = self.__dict__.setdefault("_exit_said", set())
        if k not in said:
            said.add(k)
            logger.info("EXIT: heading for %s (where the rooms meet)", why)
        d = math.hypot(x - p.x, y - p.y)
        if d <= self.EXIT_REACH:
            goal = (x + nx * self.EXIT_STEP, y + ny * self.EXIT_STEP)
            res = self.move_toward(goal, why=f"across {why}")  # noqa
            fails[k] = fails.get(k, 0) + 1
        else:
            d0 = self.far_dist((x, y)) or d
            with self._frontier_walk():
                res = self.move_far((x, y), why=f"to {why}")
            round_ = self._frontier_used and getattr(res, "moved", False)
            d1 = self.far_dist((x, y)) or d
            prog = self.__dict__.setdefault("_exit_prog", {})
            best, stalls = prog.get(k, (d0, 0))
            tries = self.__dict__.setdefault("_exit_tries", {})
            tries[k] = tries.get(k, 0) + 1
            if d1 < best - 3.0:
                prog[k] = (d1, 0)
            elif round_:
                prog[k] = (best, stalls)     # going round: not a stall
            else:
                prog[k] = (best, stalls + 1)
                if stalls + 1 >= 4:
                    fails[k] = self.EXIT_FAIL
            if tries[k] >= self.FAR_TRIES:
                fails[k] = self.EXIT_FAIL
        if fails.get(k, 0) >= self.EXIT_FAIL:
            logger.info("nav: giving up on %s -- not crossed (%s)", why,
                        "stood at it, no way across" if d <= self.EXIT_REACH
                        else f"{self.FAR_TRIES} moves going round"
                        if self.__dict__.get("_exit_tries", {}).get(k, 0)
                        >= self.FAR_TRIES else "no closer in 4 tries")
        return res

    def _exits_by_crossings(self, here: int, target: int, todo: list) -> list:
        """Contacts with `target` ordered by the character's own crossings
        (memory/border_stats.py): on the edge crossed most often, nearest
        to where along it the crossings were. Without stats, as given
        (nearest first)."""
        try:
            ranked = self._border_stats().ranked(here, target)
            row = self._border_stats().data.get(f"{here}>{target}") or {}
            fracs = [float(f) for f in row.get("fracs", [])]
            lvl = self.maps.level_addr()
            rect = self.maps.level_rect(lvl) if lvl else None
        except Exception:
            return list(todo)
        if not ranked or not fracs or rect is None:
            return list(todo)
        from .border_stats import edge_of
        edge0 = ranked[0][0]

        def score(c):
            edge, frac = edge_of(rect, c[0], c[1])
            return (edge != edge0, min(abs(frac - f) for f in fracs))
        out = sorted(todo, key=score)          # stable: nearest among equals
        if out and out[0] is not todo[0]:
            edge, frac = edge_of(rect, out[0][0], out[0][1])
            logger.info("EXIT: %s -> %s: crossed on the %s edge %d time(s), "
                        "about %.0f%% along -- trying %.0f,%.0f first",
                        level_name(here), level_name(target), edge0,
                        ranked[0][1], 100 * sum(fracs) / len(fracs),
                        out[0][0], out[0][1])
        return out

    def _likely_edge_first(self, lvl, left, here, level_no) -> list:
        """Of the edge rooms left, those on the edge the character crossed
        from `here` into `level_no` most often in earlier games (all of
        them while none is left there, or nothing has been learned)."""
        try:
            ranked = self._border_stats().ranked(here, level_no)
            rect = self.maps.level_rect(lvl) if lvl else None
        except Exception:
            return left
        if not ranked or rect is None:
            return left
        from .border_stats import on_edge
        total = sum(n for _e, n in ranked)
        for edge, n in ranked:
            on = [r for r in left if on_edge(r, rect, edge)]
            if on:
                preds = self.__dict__.setdefault("_edge_pred", {})
                if (here, level_no) not in preds:
                    preds[(here, level_no)] = edge
                    logger.info("nav: looking for %s -- trying the %s edge "
                                "first (crossed there %d of %d times)",
                                level_name(level_no), edge, n, total)
                return on
        return left

    def _edge_rooms(self, lvl, rooms, here) -> list:
        """Rooms on the edge of the level's rectangle that do not already
        meet a level we know (the side we came in by)."""
        try:
            rect = self.maps.level_rect(lvl) if lvl else None
        except Exception:
            rect = None
        if rect is None or not rooms:
            return []
        x0, y0, w, h = rect
        x1, y1 = x0 + w, y0 + h
        t = 1.0
        out = []
        for r in rooms:
            if not (r.x <= x0 + t or r.y <= y0 + t or r.x + r.w >= x1 - t
                    or r.y + r.h >= y1 - t):
                continue
            known = False
            try:
                for n2 in self.maps._near_room2(r.addr):
                    lv = self.maps._room2_level(n2)
                    no = self.maps.level_no(lv) if lv else None
                    if no and no != here:
                        known = True
                        break
            except Exception:
                pass
            if not known:
                out.append(r)
        return out

    def _room_chain_len(self, goal: Tuple[float, float]) -> int:
        """Rooms in the chain from ours to the one at `goal` (0 when the
        layout gives none)."""
        p = self.r.player()
        maps = getattr(self, "maps", None)
        path_fn = getattr(maps, "room_path", None)
        if p is None or not callable(path_fn):
            return 0
        try:
            lvl = maps.level_addr()
            return len(path_fn(lvl, (p.x, p.y), goal)) if lvl else 0
        except Exception:
            return 0

    def goto_level(self, level_no: int) -> NavResult:
        if self.area() == level_no:
            return NavResult("arrived", detail=level_name(level_no))
        p = self.r.player()
        m = self.maps.local_map()
        if p is None or m is None:
            return NavResult("no_map", detail=self.maps.last_error)
        start = m.cell(p.x, p.y)
        if start is None:
            return NavResult("no_map", detail="player outside loaded rooms")
        walk = self._only_levels(m, self._walk_grid(m, start), start,
                                 level_no)
        self._recipe = ("only", level_no)
        dist = distance_field(walk, start)
        inside = (m.level == level_no) & (dist > 0)
        if not inside.any() or int((dist >= 0).sum()) < 25:
            raw_walk = self._only_levels(m, m.walk, start, level_no)
            raw_dist = distance_field(raw_walk, start)
            raw_inside = (m.level == level_no) & (raw_dist > 0)
            if raw_inside.any() or int((raw_dist >= 0).sum()) > int((dist >= 0).sum()):
                walk, dist, inside = raw_walk, raw_dist, raw_inside
        if inside.any():
            ys, xs = np.nonzero(inside)
            d_in = dist[ys, xs]
            min_d = int(d_in.min())
            deep = np.nonzero(d_in >= min_d + 10)[0]
            if len(deep):
                i = int(deep[int(np.argmin(d_in[deep]))])
            else:
                i = int(np.argmax(d_in))
            # a few cells past the border, so we actually cross it
            goal = (int(xs[i]), int(ys[i]))
            return self._follow(m, p, walk, dist, goal,
                                why=f"into {level_name(level_no)}")
        here = self.area()
        known_exit = self.exits.get((here, level_no)) if here else None
        if known_exit is not None:
            return self._toward(m, p, walk, dist, known_exit,
                                why=f"to the {level_name(level_no)} exit")
        # Not loaded yet: where this level's rooms touch the next level's
        # rooms (both rectangles are in memory, loaded or not) -- the
        # walkable border is one of those contacts.
        if here is not None:
            res = self._walk_to_exits(m, p, walk, dist, here, level_no)
            if res is not None:
                return res
        # Not loaded yet: use map memory (Room2._near_room2) to find the exact
        # rooms of the current level that border `level_no`, instead of sweeping.
        border = self.warp_rooms(level_no) if here is not None else []
        if border:
            res = self._walk_to_rooms(m, p, walk, dist, start, here, border,
                                      why=f"to {level_name(level_no)} border")
            if res is not None:
                return res
        addr = self._known_levels().get(level_no)
        if addr is None:
            self._levels_at = time.monotonic() - 1.0   # look again in 1 s
        rooms = self.maps.level_rooms(addr) if addr else []
        if rooms and not (here in TOWNS and self.stuck >= 2):
            target = min(rooms, key=lambda r: math.hypot(
                r.center[0] - p.x, r.center[1] - p.y))
            return self._toward(m, p, walk, dist, target.center,
                                why=f"to {level_name(level_no)}")
        # Unknown level: sweep this level's rooms until the border loads.
        if here is not None and (here not in TOWNS
                                 or level_no == TOWN_EXIT.get(here)):
            lvl = self.maps.level_addr()
            rooms = self.maps.level_rooms(lvl) if lvl else []
            # A border with another level can only be on the edge of this
            # level's rectangle: look there first, not on the side that
            # already meets a known level. 2026-12-13 22:19 Spider Forest:
            # the game had not built the next level yet ("levels [75, 76]"),
            # and the sweep went nearest-first through all 192 rooms (18
            # seen), logging nothing.
            res = self._set_up_way_first(here, level_no, lvl)
            if res is not None:
                return res
            edge = self._edge_rooms(lvl, rooms, here)
            seen = self.visited.get(here, set())
            left = [r for r in edge if r.addr not in seen
                    and self.room_fail[r.addr] < ROOM_FAIL_LIMIT]
            left = self._likely_edge_first(lvl, left, here, level_no)
            if left:
                res = self._walk_to_rooms(
                    m, p, walk, dist, start, here, left,
                    why=f"looking for {level_name(level_no)} along the edge")
                if res is not None:
                    key = (getattr(self, "_game", None), here, level_no,
                           len(left))
                    said = self.__dict__.setdefault("_edge_said", set())
                    if key not in said:
                        said.add(key)
                        logger.info("nav: looking for %s -- %d of %d edge "
                                    "rooms of %s left to check",
                                    level_name(level_no), len(left),
                                    len(edge), level_name(here))
                    return res
            if edge:
                res = self._other_way(here, level_no, len(edge))
                if res is not None:
                    return res
            # 2026-11-23 Lost City: the nearest unvisited room could not be
            # reached and the sweep tried it again for an hour. Rooms that
            # make no progress are given up like border rooms are.
            res = self._walk_to_rooms(m, p, walk, dist, start, here, rooms,
                                      why=f"looking for {level_name(level_no)}")
            if res is not None:
                return res
            # Swept everything and the next level never loaded: start over.
            self.visited[here] = set()
            self.room_fail.clear()
            if hasattr(self, "_border_prog"):
                self._border_prog.clear()
            return NavResult("cleared", detail=f"{level_name(here)} swept; "
                             f"{level_name(level_no)} not found")
        return NavResult("blocked", detail=f"{level_name(level_no)} unknown")

    def _set_up_way_first(self, here: int, level_no: int, lvl
                          ) -> Optional[NavResult]:
        """`level_no` is not set up, and this game's links of `here` (read
        from memory now) do not reach it -- the link is only remembered
        from another game. When another route starts with a level that
        this game's links do reach, go that way first; the edge search
        here comes back if that way fails (_other_way). User, 2026-12-19:
        "the great marsh comes after the spider forest" -- Flayer Jungle
        was never set up from Spider Forest this game, nor next to it in
        the game before (links read 13:13 MT: Docks, Great Marsh, Spider
        Cavern)."""
        fn = getattr(self.maps, "level_links", None)
        if not callable(fn) or not lvl:
            return None
        try:
            now = fn(lvl) or {}
        except Exception:
            return None
        if level_no in now:
            _not_this_game.discard((here, level_no))   # read this game: fact
            return None
        if (here, level_no) in _not_this_game:
            return None
        if any(b == level_no for b, _k in _suggested_links(here)):
            # the usual layout (the link tables) has it: not to be ruled
            # out on links read before the level is set up. 2026-12-19
            # 18:03-18:06 ET: in Great Marsh, Flayer Jungle not set up yet,
            # this rule sent her back to Spider Forest, and Spider Forest
            # sent her back -- 62 crossings each way in 3 minutes
            return None
        rule_out_link(here, level_no)
        hop = route_hop(here, level_no)
        if hop is None or hop[0] not in now:
            _not_this_game.discard((here, level_no))
            return None
        logger.info("ROUTE: %s is not set up and %s does not reach it in "
                    "this game (its links now: %s) -- going by %s first",
                    level_name(level_no), level_name(here),
                    ", ".join(level_name(b) for b in sorted(now)) or "none",
                    level_name(hop[0]))
        return NavResult("blocked", moved=False,
                         detail=f"{level_name(level_no)} not next door; "
                         f"going by {level_name(hop[0])}")

    def _other_way(self, here: int, level_no: int, n_edge: int
                   ) -> Optional[NavResult]:
        """Every edge room of `here` checked or given up, and `level_no`
        never set up: the border is not where it was in another game. When
        the level graph has another way there, that link is ruled out for
        this game and the route goes the other way (the next route_hop
        picks it). None when there is no other way: then everything is
        tried again."""
        rule_out_link(here, level_no)
        hop = route_hop(here, level_no)
        if hop is None:
            clear_ruled_out_links(level_no)
            return None
        logger.info("ROUTE: all %d edge rooms of %s checked or given up and "
                    "%s was never set up -- not next door this game; going "
                    "by %s instead", n_edge, level_name(here),
                    level_name(level_no), level_name(hop[0]))
        return NavResult("blocked", moved=False,
                         detail=f"{level_name(level_no)} not next door; "
                         f"going by {level_name(hop[0])}")

    def move_toward(self, goal: Tuple[float, float], why: str = ""
                    ) -> NavResult:
        p = self.r.player()
        m = self.maps.local_map()
        if p is None or m is None:
            return NavResult("no_map", detail=self.maps.last_error)
        start = m.cell(p.x, p.y)
        if start is None:
            return NavResult("no_map", detail="player outside loaded rooms")
        walk = self._walk_grid(m, start)
        stay = self.target_area
        self._recipe = ("plain",)
        if (stay is not None and self._area == stay
                and getattr(m, "level", None) is not None):
            gcell = m.cell(*goal)
            g_in_stay = (gcell is None
                         or int(m.level[gcell[1], gcell[0]]) == stay)
            if g_in_stay:
                self._recipe = ("stay", stay)
                stay_walk = walk & (m.level == stay)
                stay_walk[start[1], start[0]] = True
                stay_dist = distance_field(stay_walk, start)
                if ((gcell is not None and stay_dist[gcell[1], gcell[0]] >= 0)
                        or (gcell is None and int((stay_dist >= 0).sum()) >= 25)):
                    return self._toward(m, p, stay_walk, stay_dist, goal, why)
        dist = distance_field(walk, start)
        return self._toward(m, p, walk, dist, goal, why)

    # ---- planning ------------------------------------------------------

    def _pad_positions(self) -> List[Tuple[float, float]]:
        """Teleport pads of this level: loaded objects and the level's
        placements, read from memory (cached half a second)."""
        now = time.monotonic()
        hit = getattr(self, "_pads_cache", None)
        if hit is not None and now - hit[0] < 0.5 and hit[1] == self._area:
            return hit[2]
        classes = set(PAD_CLASSES) | {
            int(c) for c in tuning.get("nav.pad_classes", [])
            if isinstance(c, (int, float))}
        pts: List[Tuple[float, float]] = []
        try:
            pts += [(u.x, u.y) for u in self.r.units((UNIT_OBJECT,),
                                                      with_stats=False)
                    if u.cls in classes]
        except Exception:
            pass
        find = getattr(getattr(self, "maps", None), "find_presets", None)
        if callable(find):
            try:
                pts += [(pr.x, pr.y) for pr in find(classes, 2)]
            except Exception:
                pass
        self._pads_cache = (now, self._area, pts)
        return pts

    def _walk_grid(self, m: LocalMap, start: Cell) -> np.ndarray:
        safe = erode(m.walk)
        # teleport pads: their cells are not walked on (the stairs are)
        r = int(math.ceil(PAD_CLEARANCE))
        for wx, wy in self._pad_positions():
            c = m.cell(wx, wy)
            if c is None:
                continue
            cx, cy = c
            yy0, yy1 = max(0, cy - r), min(m.h, cy + r + 1)
            xx0, xx1 = max(0, cx - r), min(m.w, cx + r + 1)
            ys, xs = np.ogrid[yy0:yy1, xx0:xx1]
            disk = (xs - cx) ** 2 + (ys - cy) ** 2 <= PAD_CLEARANCE ** 2
            safe[yy0:yy1, xx0:xx1] &= ~disk
        # Hugging a wall: let the first steps use the unshrunk grid.
        sx, sy = start
        y0, y1 = max(0, sy - 2), min(m.h, sy + 3)
        x0, x1 = max(0, sx - 2), min(m.w, sx + 3)
        safe[y0:y1, x0:x1] |= m.walk[y0:y1, x0:x1]
        return safe

    def _toward(self, m: LocalMap, p, walk, dist, goal, why: str
                ) -> NavResult:
        self.last_goal = goal
        gcell = m.cell(*goal)
        if gcell is not None and dist[gcell[1], gcell[0]] >= 0:
            # The way there on foot may be the long way round, through a
            # door: with Teleport, cross the wall in one jump instead of
            # walking to the door first (user, 2026-12-20).
            res = self._teleport_across(m, p, walk, dist, goal, why)
            if res is not None:
                return res
            return self._follow(m, p, walk, dist, gcell, why)
        start = m.cell(p.x, p.y)
        if start is not None and (
                int((dist >= 0).sum()) < 25
                or (gcell is not None and dist[gcell[1], gcell[0]] < 0)):
            raw_dist = distance_field(m.walk, start)
            if (gcell is not None and raw_dist[gcell[1], gcell[0]] >= 0):
                return self._follow(m, p, m.walk, raw_dist, gcell, why)
            if int((raw_dist >= 0).sum()) > int((dist >= 0).sum()) * 2:
                walk, dist = m.walk, raw_dist
        reach = dist >= 0
        if reach.sum() < 2:
            return NavResult("blocked", detail="no reachable cells")
        if getattr(self, "_prefer_frontier", False):
            res = self._toward_frontier(m, p, walk, dist, goal, why)
            if res is not None:
                return res
        ys, xs = np.nonzero(reach)
        wx = xs + m.x0 + 0.5
        wy = ys + m.y0 + 0.5
        level = self._area if self._area is not None else -1
        pen = self._heat_grid(m, level)[ys, xs]
        score = (np.hypot(wx - goal[0], wy - goal[1])
                 + PATH_WEIGHT * dist[ys, xs] + pen)
        i = int(np.argmin(score))
        target = (int(xs[i]), int(ys[i]))
        tx, ty = m.world(*target)
        if math.hypot(tx - p.x, ty - p.y) < CLOSEST_HERE:
            res = self._teleport_across(m, p, walk, dist, goal, why)
            if res is not None:
                return res
            # the goal is not reachable and the nearest reachable point is
            # where we stand: no click. 2026-12-14 09:26-09:31 MT, River of
            # Flame, the middle of the level across the lava: clicks 1-2
            # units away counted as moves, so the quest step's 8-fail
            # give-up never came -- four and a half minutes in place.
            if getattr(self, "_closest_here_goal", None) != goal:
                self._closest_here_goal = goal
                logger.info("nav: %s -- %.0f,%.0f cannot be reached on the "
                            "ground loaded so far, and this is the closest "
                            "point to it", why, goal[0], goal[1])
            return NavResult("blocked", moved=False,
                             detail=f"{why}: the closest reachable point to "
                                    "the goal is here", target=goal)
        return self._follow(m, p, walk, dist, target, why)

    ACROSS_GAIN = 5.0            # a jump must bring the goal this much closer
    DETOUR_FACTOR = 2.0          # walking there costs this many times the
                                 # jump: the long way round, through the door

    def _teleport_across(self, m: LocalMap, p, walk, dist, goal, why: str
                         ) -> Optional[NavResult]:
        """Teleport goes over walls: jump to the walkable spot within one
        teleport and on screen that brings the goal closest, when the way
        there on foot is no way at all (cut off on the ground loaded so
        far) or the long way round -- on foot more than DETOUR_FACTOR
        times the jump, round through the door, when the wall is one jump
        wide. 2026-12-19 17:44-17:48 ET, Flayer Dungeon Level 3: she had
        teleported over a wall from the stairs up, and could not walk back
        to them (52 away, a wall between); 75 tries in 3 minutes, "the
        closest reachable point to the goal is here", mana full.
        2026-12-20: the bot walked to the door and teleported on the far
        side when the goal was one jump over the wall (user)."""
        if not self._can_teleport(why=why, force_wall=True, m=m, p=p):
            return None
        here_d = math.hypot(goal[0] - p.x, goal[1] - p.y)
        ys, xs = np.nonzero(walk)
        if len(xs) == 0:
            return None
        wx = xs + m.x0 + 0.5
        wy = ys + m.y0 + 0.5
        jump = np.hypot(wx - p.x, wy - p.y)
        to_goal = np.hypot(wx - goal[0], wy - goal[1])
        walk_d = dist[ys, xs]     # -1 where no footpath reaches from here
        ok = ((jump <= REACH_TELE) & (to_goal <= here_d - self.ACROSS_GAIN)
              & ((walk_d < 0) | (walk_d >= self.DETOUR_FACTOR * jump)))
        if not ok.any():
            return None
        idx = np.nonzero(ok)[0]
        for i in idx[np.argsort(to_goal[idx])][:40]:
            sx, sy = self.r.world_to_screen(float(wx[i]), float(wy[i]),
                                            p.x, p.y)
            if not self._on_play_area(sx, sy):
                continue
            key = (getattr(self, "_game", None), self._area,
                   int(goal[0]) // 10, int(goal[1]) // 10)
            said = self.__dict__.setdefault("_across_said", set())
            if key not in said:
                said.add(key)
                logger.info("nav: %s -- the way on foot is %s: teleporting "
                            "over the wall to %.0f,%.0f (%.0f jump, %.0f "
                            "from the goal, was %.0f)", why or "goal",
                            "cut off on the ground loaded so far"
                            if walk_d[i] < 0
                            else f"{int(walk_d[i])} units round (through "
                                 f"the door)",
                            float(wx[i]), float(wy[i]), float(jump[i]),
                            float(to_goal[i]), here_d)
            return self._go(m, p, (float(wx[i]), float(wy[i])), why)
        return None

    FRONTIER_NEAR = 3            # cells from ground not loaded yet
    FAR_TRIES = 40               # moves at one border goal, going round

    @contextlib.contextmanager
    def _frontier_walk(self):
        """Within: a goal cut off on the loaded ground is walked toward by
        where that ground runs on into rooms not loaded yet."""
        self._prefer_frontier, self._frontier_used = True, False
        try:
            yield
        finally:
            self._prefer_frontier = False

    def _toward_frontier(self, m, p, walk, dist, goal, why: str
                         ) -> Optional[NavResult]:
        """The goal cannot be reached on the ground loaded so far: head for
        where that ground runs on into rooms not loaded yet (or past the
        local map), scored by the walk there plus the straight line on.
        23:12-23:15 live: the reachable spot nearest the Great Marsh border
        was a dead-end corner of Spider Forest; the bot stood in it until it
        gave up, every border point and room in turn."""
        lv = getattr(m, "level", None)
        if lv is None:
            return None
        reach = dist >= 0
        unk = lv < 0
        # within FRONTIER_NEAR steps of unloaded ground over ground one can
        # stand on -- not through a wall to it
        open_ = m.walk
        near = unk.copy()
        for _ in range(self.FRONTIER_NEAR):
            g = near.copy()
            g[1:, :] |= near[:-1, :]
            g[:-1, :] |= near[1:, :]
            g[:, 1:] |= near[:, :-1]
            g[:, :-1] |= near[:, 1:]
            near = near | (g & open_)
        b = self.FRONTIER_NEAR
        near[:b, :] = True
        near[-b:, :] = True
        near[:, :b] = True
        near[:, -b:] = True
        front = reach & near & ~unk
        if not front.any():
            return None
        ys, xs = np.nonzero(front)
        wx = xs + m.x0 + 0.5
        wy = ys + m.y0 + 0.5
        level = self._area if self._area is not None else -1
        pen = self._heat_grid(m, level)[ys, xs]
        score = np.hypot(wx - goal[0], wy - goal[1]) + dist[ys, xs] + pen
        i = int(np.argmin(score))
        target = (int(xs[i]), int(ys[i]))
        self._frontier_used = True
        key = (getattr(self, "_game", None), self._area,
               int(goal[0]) // 10, int(goal[1]) // 10)
        said = self.__dict__.setdefault("_frontier_said", set())
        if key not in said:
            said.add(key)
            logger.info("nav: %s -- not reachable on the ground loaded so "
                        "far; heading for where it runs on, at %.0f,%.0f "
                        "(%d steps)", why or "goal", float(wx[i]),
                        float(wy[i]), int(dist[ys[i], xs[i]]))
        return self._follow(m, p, walk, dist, target, why)

    def _follow(self, m: LocalMap, p, walk, dist, goal: Cell, why: str
                ) -> NavResult:
        path = backtrack(dist, goal)
        if len(path) < 2:
            self.stuck += 1
            if self._area is not None:
                self._mark(self._area, p.x, p.y, 3)
            return NavResult("blocked", detail=f"{why}: already there")
        self.last_path = [m.world(*c) for c in path]
        wp = self._waypoint(m, p, path, why)
        return self._go(m, p, wp, why)

    def _waypoint(self, m: LocalMap, p, path: List[Cell], why: str = ""
                  ) -> Tuple[float, float]:
        teleport = self._can_teleport(why=why, m=m, p=p)
        reach = REACH_TELE if teleport else REACH_WALK
        start = path[0]
        npcs = self._npc_positions() if self._area in TOWNS else []
        pads = [] if teleport else self._pad_positions()
        w, h = self.cfg.screen_width, self.cfg.screen_height
        y_max = int(h * HUD_TOP_FRACTION)
        best = path[min(2, len(path) - 1)]
        for c in path[1:]:
            wx, wy = m.world(*c)
            if math.hypot(wx - p.x, wy - p.y) > reach:
                break
            sx, sy = self.r.world_to_screen(wx, wy, p.x, p.y)
            if not (SCREEN_MARGIN <= sx <= w - SCREEN_MARGIN
                    and SCREEN_MARGIN <= sy <= y_max):
                break
            if any(math.hypot(wx - nx, wy - ny) < NPC_CLEARANCE
                   for nx, ny in npcs):
                continue
            if any(math.hypot(wx - ax, wy - ay) < PAD_CLEARANCE
                   for ax, ay in pads):
                continue                 # a click there takes the pad
            if teleport or line_walkable(m.walk, start, c):
                best = c
        return m.world(*best)

    def _npc_positions(self) -> List[Tuple[float, float]]:
        """Things a town click must not land on: NPCs (opens dialogue) and
        objects such as the stash and waypoint (opens their panel)."""
        out: List[Tuple[float, float]] = []
        try:
            out += [(u.x, u.y) for u in self.r.units((UNIT_MONSTER,))
                    if not u.hostile]
        except Exception:
            pass
        try:
            out += [(u.x, u.y) for u in self.r.objects()]
        except Exception:
            pass
        return out

    @staticmethod
    def _is_tight_space(m: Optional[LocalMap], p) -> bool:
        """True when the local 11x11 map patch around the player has <45%
        walkable cells (narrow corridors, doorways, dungeon rooms)."""
        if m is None or p is None:
            return False
        cell = m.cell(p.x, p.y)
        if cell is None:
            return False
        cx, cy = cell
        y0, y1 = max(0, cy - 5), min(m.h, cy + 6)
        x0, x1 = max(0, cx - 5), min(m.w, cx + 6)
        patch = m.walk[y0:y1, x0:x1]
        if patch.size == 0:
            return False
        return float(patch.mean()) < 0.45

    def _can_teleport(self, why: str = "", dist: float = 999.0,
                      force_wall: bool = False,
                      m: Optional[LocalMap] = None,
                      p=None) -> bool:
        if self._area in TOWNS:
            return False                       # skills do not work in town
        try:
            if not self.r.has_skill("teleport"):
                return False
            if p is None:
                p = self.r.player()
            if p is None:
                return False
            mana = int(p.stats.get(MANA, 0) or 0)
            if mana < 25:
                return False
            if self.stuck >= 1 or force_wall:
                # Not below half mana: being stuck is no fight, and a wall
                # that Teleport cannot pass took a mana potion every few
                # side-steps (2026-11-23 Lost City).
                maxmana = int(p.stats.get(MAXMANA, 0) or 0)
                return not maxmana or mana >= 0.5 * maxmana
            if why in ("loot", "tactics", "jiggle"):
                return False
            nav_cfg = getattr(self.cfg, "nav", None)
            min_dist = float(getattr(nav_cfg, "teleport_min_dist", 14.0))
            if dist < min_dist:
                return False
            if why.startswith("quest:") and dist < 22.0:
                return False
            # Situational teleport before mana is stable: use Teleport in
            # tight spaces (corridors/doorways) or when enemies are nearby;
            # walk across open, safe ground.
            if self._is_tight_space(m, p):
                return True
            hostiles_fn = getattr(self.r, "hostiles", None)
            if callable(hostiles_fn):
                try:
                    if hostiles_fn(max_dist=12.0):
                        return True
                except Exception:
                    pass
            maxmana = int(p.stats.get(MAXMANA, 0) or 0)
            lvl = int(p.stats.get(LEVEL, 0)
                      or getattr(self.cfg, "character_level", 1) or 1)
            min_lvl = int(getattr(nav_cfg, "teleport_min_level", 24))
            min_max_mana = int(getattr(nav_cfg, "teleport_min_max_mana", 150))
            min_mana_pct = float(getattr(nav_cfg, "teleport_min_mana_pct", 60.0))
            if lvl < min_lvl and maxmana < min_max_mana:
                return False
            if mana < 55:
                return False
            if maxmana > 0 and (100.0 * mana / maxmana) < min_mana_pct:
                return False
            return True
        except Exception:
            return False

    # ---- acting --------------------------------------------------------

    def _avoid_portal_click(self, sx: int, sy: int, p, why: str
                            ) -> Tuple[int, int]:
        """Nudge a walking left-click away from any open Town Portal (cls 59)
        hitbox or unwanted dungeon warp tile so walking never accidentally
        re-enters a portal in town or drops into a side dungeon in the field."""
        why_l = (why or "").lower()
        k = float(getattr(self.r, "screen_h", 1080) or 1080) / 1080.0
        sw = int(getattr(self.r, "screen_w", 1920) or 1920)
        if "portal" not in why_l:
            try:
                objs = self.r.objects()
            except Exception:
                objs = []
            half_w = int(125 * k)
            top_h = int(230 * k)
            bot_h = int(75 * k)
            for u in objs:
                if getattr(u, "cls", None) != 59:
                    continue
                if math.hypot(u.x - p.x, u.y - p.y) > 25.0:
                    continue
                px, py = self.r.world_to_screen(u.x, u.y, p.x, p.y)
                if abs(sx - px) <= half_w and (py - top_h) <= sy <= (py + bot_h):
                    side = 1 if sx >= px else -1
                    nx = int(px + side * (half_w + int(75 * k)))
                    if nx < 80 or nx > sw - 80:
                        nx = int(px - side * (half_w + int(75 * k)))
                    nx = max(60, min(sw - 60, nx))
                    logger.info("nav: nudging click (%d,%d) -> (%d,%d) away "
                                "from Town Portal at (%d,%d)",
                                sx, sy, nx, sy, int(px), int(py))
                    sx = nx
                    break
        if "entrance" not in why_l and "warp" not in why_l and "entering" not in why_l:
            try:
                warps = self.r.warps()
            except Exception:
                warps = []
            w_half = int(45 * k)
            w_top = int(95 * k)
            w_bot = int(25 * k)
            for t in warps:
                if math.hypot(t.x - p.x, t.y - p.y) > 20.0:
                    continue
                px, py = self.r.world_to_screen(t.x, t.y, p.x, p.y)
                if abs(sx - px) <= w_half and (py - w_top) <= sy <= (py + w_bot):
                    side = 1 if sx >= px else -1
                    nx = int(px + side * (w_half + int(30 * k)))
                    sx = max(60, min(sw - 60, nx))
                    break
        return sx, sy

    PANEL_CHECK_EVERY = 0.5        # s between reads of the game's UI flags

    def _clear_panels(self) -> bool:
        """Close any panel or menu open over the game world before a click:
        with one open the view shifts and clicks land beside their target
        (or on the panel). 2026-12-19 21:27-21:53 ET, River of Flame: the
        quest log stood open on the left half for 25 min; teleports moved
        her on 5-8 of 20 casts, then she walked back and forth over 7 units
        and 36 runs found nothing -- the UI flags said "left: true" all the
        while. Read from memory (d2r_ui.py) at most every PANEL_CHECK_EVERY
        s; Space closes panels, Esc the game menu. True when one was
        closed."""
        now = time.monotonic()
        if now - getattr(self, "_panel_checked_at", 0.0) < \
                self.PANEL_CHECK_EVERY:
            return False
        self._panel_checked_at = now
        try:
            ui = getattr(self, "_ui", None)
            if ui is None:
                from .d2r_ui import UIState
                base = getattr(self.r, "module_base", None)
                src = getattr(self.r, "src", None)
                if not base or src is None:
                    return False
                ui = self._ui = UIState(src, base)
            from . import d2r_ui
            raw = ui.flags()
            side = ui.side()
        except Exception as exc:
            logger.debug("nav: UI flags unreadable: %s", exc)
            return False
        if not d2r_ui.UIState._sane(raw) or side is None or side > 3:
            return False
        open_ = [d2r_ui.NAMES[i] for i in d2r_ui.BLOCKING if raw[i]]
        if not open_:
            # a panel the flags do not name yet (cube, mercenary, ...)
            open_ = [f"a panel on the {h} half" for bit, h in (
                (d2r_ui.SIDE_LEFT, "left"), (d2r_ui.SIDE_RIGHT, "right"))
                if side & bit]
        if not open_:
            return False
        key = "esc" if raw[d2r_ui.ESC_MENU] else "space"
        logger.info("UI: %s open while moving in %s -- closing it (%s)",
                    ", ".join(open_), level_name(self._area), key)
        try:
            self.input.press_key(key)
            self.sleep(0.15)
        except Exception as exc:
            logger.debug("nav: closing panels failed: %s", exc)
            return False
        self.__dict__["_panels_closed"] = \
            self.__dict__.get("_panels_closed", 0) + 1
        return True

    def _go(self, m: LocalMap, p, wp: Tuple[float, float], why: str
            ) -> NavResult:
        self._clear_panels()
        sx, sy = self.r.world_to_screen(wp[0], wp[1], p.x, p.y)
        dist = math.hypot(wp[0] - p.x, wp[1] - p.y)
        start = m.cell(p.x, p.y)
        goal_c = m.cell(wp[0], wp[1])
        force_wall = bool(start and goal_c
                          and not line_walkable(m.walk, start, goal_c))
        teleport = self._can_teleport(why=why, dist=dist, force_wall=force_wall,
                                      m=m, p=p)
        self.last_click = wp
        if teleport:
            self.input.cast_at(self.cfg.keys.teleport, sx, sy)
        else:
            sx, sy = self._avoid_portal_click(sx, sy, p, why)
            nudge = getattr(self, "item_click_nudge", None)
            if callable(nudge):
                # off any unwanted ground item the click would land on
                # (picking it up by accident, 2026-12-20)
                try:
                    sx, sy = nudge(sx, sy, p)
                except Exception:
                    pass
            self.input.click(sx, sy, button="left")
        t_click = time.monotonic()
        pre = ((lambda: self._prefetch_landing(m, goal_c))
               if teleport and goal_c is not None else None)
        moved = self._wait_arrival(p.x, p.y, wp, teleport, why=why,
                                   prefetch=pre)
        q = self.r.player()
        if not teleport:
            self._note_pace(moved, time.monotonic() - t_click)
        else:
            on_aim = None
            if q is not None and goal_c is not None:
                on_aim = m.cell(q.x, q.y) == tuple(goal_c)
            self._note_teleport(moved, getattr(self, "_tele_landed", None),
                                on_aim)
        level = self._area if self._area is not None else -1
        if q is not None:
            self._mark(level, q.x, q.y, 1.0)
        if moved < STUCK_MOVE:
            if getattr(self, "_last_wait_threat", False):
                return NavResult("blocked", moved=False,
                                 detail=f"{why} (threat)", target=wp)
            self._log_no_progress(m, p, wp, teleport, force_wall, why)
            self.stuck += 1
            self._mark(level, wp[0], wp[1], 4.0)
            logger.debug("nav: no progress toward %s (%s) x%d", wp, why,
                         self.stuck)
            if self.stuck >= 2:
                self.stuck = 0
                self._jiggle(m, p)
            return NavResult("blocked", moved=False, detail=why, target=wp)
        self.stuck = 0
        return NavResult("moved", moved=True, detail=why, target=wp)

    def _prefetch_landing(self, m: LocalMap, cell: Cell) -> None:
        """While the teleport is in the air: the path map the next step
        will ask for if she lands on the cell aimed at and the map stays
        the same -- the same ground as the step that sent her (move_toward
        or goto_level, self._recipe). Kept in the path-map cache; nothing
        else changes. dist/tuning.json "nav.prefetch_paths": 0 turns it
        off."""
        if not tuning.get("nav.prefetch_paths", 1):
            return
        rec = getattr(self, "_recipe", None)
        if rec is None or _LAST_DF_SEC[0] > PREFETCH_MAX_SEC:
            return
        cx, cy = cell
        if not (0 <= cx < m.w and 0 <= cy < m.h):
            return
        walk = self._walk_grid(m, cell)
        if rec[0] == "stay":
            if getattr(m, "level", None) is None:
                return
            walk = walk & (m.level == rec[1])
            walk[cy, cx] = True
        elif rec[0] == "only":
            walk = self._only_levels(m, walk, cell, rec[1])
        distance_field(walk, cell, prefetch=True)

    def _wait_arrival(self, x0: float, y0: float, wp, teleport: bool,
                      why: str = "", prefetch=None) -> float:
        """Poll the player until it reaches the click point or stops.
        prefetch: work for the first 0.08 s, while she cannot have moved
        yet (a teleport's jump is seen 0.23 s after the cast at the
        earliest); the wait is the same unless it takes longer."""
        started = time.monotonic()
        deadline = started + (0.6 if teleport else 2.2)
        last = (x0, y0)
        still_since = started
        moved = 0.0
        arrive_dist = 3.0 if teleport else 4.5
        if not teleport and why != "jiggle":
            # the next click goes out while still walking, once this share
            # of the way is left: a click redirects a walking character
            # without a stop. 2026-12-13, user: "The clicking to move is
            # super jagged while exploring, slow and clunky" -- it waited
            # until within 4.5 of each point, so it stopped every step.
            # dist/tuning.json "nav.walk_reclick_left" (0 = old behaviour)
            left = float(tuning.get("nav.walk_reclick_left", WALK_RECLICK))
            total = math.hypot(wp[0] - x0, wp[1] - y0)
            arrive_dist = max(arrive_dist, total * left)
        self._last_wait_threat = False
        self._tele_landed = None
        if prefetch is not None:
            try:
                prefetch()
            except Exception as exc:
                logger.debug("nav: path map ahead of the jump failed: %s",
                             exc)
            left = 0.08 - (time.monotonic() - started)
            if left > 0:
                self.sleep(left)
        else:
            self.sleep(0.08)
        while time.monotonic() < deadline and not self.interrupted():
            q = self.r.player()
            if q is None:
                break
            moved = math.hypot(q.x - x0, q.y - y0)
            if teleport and moved >= STUCK_MOVE and self._tele_landed is None:
                self._tele_landed = time.monotonic() - started
            if math.hypot(q.x - wp[0], q.y - wp[1]) < arrive_dist:
                break
            if (not teleport and why != "jiggle"
                    and (moved >= STUCK_MOVE
                         or (time.monotonic() - started) >= 0.25)
                    and self._has_close_hostile(max_dist=6.5)):
                self._last_wait_threat = True
                break
            if math.hypot(q.x - last[0], q.y - last[1]) > 0.3:
                last = (q.x, q.y)
                still_since = time.monotonic()
                if teleport:
                    break                   # landed: a teleport is one jump
            elif not teleport and time.monotonic() - still_since > 0.12:
                # standing still while walking: the click is done. Not for
                # a teleport: it stands still until the cast lands, all at
                # once (2026-12-19: 451 side-steps in Spider Forest, where
                # she teleported; the wait for the jump was cut at 0.2 s)
                break
            self.sleep(0.05)
        return moved

    TELE_EVERY = 20                # teleports between summary lines

    def _note_teleport(self, moved: float, landed, on_aim=None) -> None:
        """How teleports went, every TELE_EVERY casts: how many moved her,
        after how long the jump was seen, how many landed on the cell aimed
        at, and how many path maps worked out during the jump were used."""
        acc = self.__dict__.setdefault("_tele_acc", [0, 0, [], 0])
        if len(acc) < 4:
            acc.append(0)
        acc[0] += 1
        if moved >= STUCK_MOVE:
            acc[1] += 1
        if landed is not None:
            acc[2].append(landed)
        if on_aim:
            acc[3] += 1
        if acc[0] >= self.TELE_EVERY:
            ts = sorted(acc[2])
            logger.info("nav: teleport -- %d casts, %d moved her, %d landed "
                        "on the cell aimed at; jump seen after %s s (median "
                        "%s); path maps worked out during the jump: %d, used "
                        "on landing: %d", acc[0], acc[1], acc[3],
                        "%.2f-%.2f" % (ts[0], ts[-1]) if ts else "-",
                        "%.2f" % ts[len(ts) // 2] if ts else "-",
                        _PRE_STATS[0], _PRE_STATS[1])
            acc[:] = [0, 0, [], 0]
            _PRE_STATS[:] = [0, 0]

    def _log_no_progress(self, m, p, wp, teleport: bool, force_wall: bool,
                         why: str) -> None:
        """A click or a teleport that moved her less than STUCK_MOVE: what
        was tried, from where, and what the map said about it (at most one
        line in 2 s). The debug line this replaces never reached the log:
        2026-12-19, 451 side-steps in Spider Forest with no word on why."""
        now = time.monotonic()
        if now - getattr(self, "_nop_logged_at", 0.0) < 2.0:
            return
        self._nop_logged_at = now
        q = self.r.player()
        cell = m.cell(wp[0], wp[1])
        on_map = cell is not None
        walk_ok = bool(on_map and m.walk[cell[1], cell[0]])
        logger.info("nav: no progress -- %s from %.1f,%.1f to %.0f,%.0f "
                    "(%.0f away, %s): now at %s; target on the loaded map: "
                    "%s, walkable there: %s, straight line walkable: %s",
                    "teleport" if teleport else "walk", p.x, p.y, wp[0],
                    wp[1], math.hypot(wp[0] - p.x, wp[1] - p.y), why or "-",
                    "%.1f,%.1f" % (q.x, q.y) if q is not None else "?",
                    "yes" if on_map else "no", "yes" if walk_ok else "no",
                    "no" if force_wall else "yes")

    PACE_EVERY = 30.0          # seconds of walking between pace lines

    def _note_pace(self, moved: float, secs: float) -> None:
        """Walking pace, logged every PACE_EVERY s of walking: world units
        per second and per click -- to compare movement changes by
        numbers."""
        _looptime.add("walk", secs)
        acc = self.__dict__.setdefault("_pace", [0.0, 0.0, 0])
        acc[0] += moved
        acc[1] += secs
        acc[2] += 1
        if acc[1] >= self.PACE_EVERY:
            logger.info("nav: pace %.1f units/s walking -- %d clicks, %.1f "
                        "units and %.2f s per click", acc[0] / acc[1],
                        acc[2], acc[0] / acc[2], acc[1] / acc[2])
            acc[:] = [0.0, 0.0, 0]

    SIDESTEP_CLEAR = 10.0   # world units from any live hostile

    def _jiggle(self, m: LocalMap, p) -> None:
        """Three clicks without progress: step somewhere random nearby, but
        not toward monsters. Both deaths on 2026-12-14 came 1-2 s after a
        side-step (10:43:27 MT, then "FIGHT: 19 monsters 1 away" and 51.6 ->
        15.3% life in that second; 04:16:20 MT, then 57.4 -> 23.2%). A spot
        within SIDESTEP_CLEAR (dist/tuning.json "nav.sidestep_clear") of a
        live hostile is not picked; with none clear, the spot farthest from
        them is taken only if it is farther than where the character
        stands -- else no side-step."""
        start = m.cell(p.x, p.y)
        if start is None:
            return
        dist = distance_field(m.walk, start, limit=14)
        ys, xs = np.nonzero((dist >= 5) & (dist <= 14))
        if len(xs) == 0:
            return
        try:
            mons = [(u.x, u.y) for u in self.r.hostiles(max_dist=40.0)]
        except Exception:
            mons = []
        if mons:
            wxs = xs + m.x0 + 0.5
            wys = ys + m.y0 + 0.5
            mx = np.array([q[0] for q in mons], dtype=float)
            my = np.array([q[1] for q in mons], dtype=float)
            near = np.sqrt((wxs[:, None] - mx[None, :]) ** 2
                           + (wys[:, None] - my[None, :]) ** 2).min(axis=1)
            clear = float(tuning.get("nav.sidestep_clear",
                                     self.SIDESTEP_CLEAR))
            ok = np.nonzero(near >= clear)[0]
            if len(ok):
                i = int(ok[self._rng.randrange(len(ok))])
            else:
                i = int(np.argmax(near))
                here = min(math.hypot(p.x - x, p.y - y) for x, y in mons)
                if near[i] <= here:
                    logger.info("nav: stuck -- no side-step: every spot "
                                "nearby is closer to the %d monster(s) "
                                "around", len(mons))
                    return
        else:
            i = self._rng.randrange(len(xs))
        wx, wy = m.world(int(xs[i]), int(ys[i]))
        sx, sy = self.r.world_to_screen(wx, wy, p.x, p.y)
        sx, sy = self._avoid_portal_click(sx, sy, p, "jiggle")
        logger.info("nav: stuck -- side-step to (%.0f, %.0f)%s", wx, wy,
                    " away from %d monster(s)" % len(mons) if mons else "")
        self.input.click(sx, sy, button="left")
        self._wait_arrival(p.x, p.y, (wx, wy), False)

    # ---- diagnostics -----------------------------------------------------

    def status(self) -> dict:
        p = self.r.player()
        a = self.area()
        lvl = self.maps.level_addr()
        rooms = self.maps.level_rooms(lvl) if lvl else []
        return {"area": a, "area_name": level_name(a),
                "in_town": a in TOWNS if a is not None else None,
                "rooms": len(rooms),
                "rooms_seen": len(self.visited.get(a, set())) if a else 0,
                "player": [round(p.x, 1), round(p.y, 1)] if p else None,
                "last_goal": self.last_goal, "last_click": self.last_click,
                "levels": sorted(self.maps.levels().keys())}

    def render(self, scale: int = 5) -> Optional[np.ndarray]:
        """Top-down picture of the local map for the remote channel."""
        m = self.maps.local_map()
        p = self.r.player()
        if m is None or p is None:
            return None
        img = np.zeros((m.h, m.w, 3), dtype=np.uint8)
        img[m.walk] = (70, 70, 70)
        img[~m.walk & (m.level >= 0)] = (0, 0, 150)
        if self._area is not None:
            img[m.walk & (m.level != self._area) & (m.level >= 0)] = (60, 90, 60)
        img = np.repeat(np.repeat(img, scale, axis=0), scale, axis=1)
        import cv2

        def pt(wx, wy):
            return (int((wx - m.x0) * scale), int((wy - m.y0) * scale))
        for a, b in zip(self.last_path, self.last_path[1:]):
            cv2.line(img, pt(*a), pt(*b), (0, 200, 255), 1)
        for u in self.r.units((UNIT_MONSTER,)):
            col = (0, 0, 255) if u.hostile and not u.dead else (255, 200, 0)
            cv2.circle(img, pt(u.x, u.y), scale + 1, col, -1)
        if self.last_click:
            cv2.drawMarker(img, pt(*self.last_click), (255, 0, 255),
                           cv2.MARKER_CROSS, scale * 4, 2)
        cv2.circle(img, pt(p.x, p.y), scale + 2, (0, 255, 0), -1)
        return img
