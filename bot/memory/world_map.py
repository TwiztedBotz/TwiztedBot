"""
The local map (collision of the rooms around the player) read in the reader
process and handed to the bot -- task 1 of the order agreed on 2026-12-19
(user: "Let's proceed with the new order 1-4"): map reading and a path
planner in background processes. Map reads were 2.3% of exploring and part
of the bot thread's direct memory reads (6-58% of its time).

pack_map() runs in the reader process, unpack_map() in the bot. The packed
form is small: walk and shot as bits, the level grid zlib-compressed (it is
a few rectangles), the rooms as tuples. A reading is sent only when it
changed (hash); otherwise just its hash, which keeps the bot's copy fresh.
"""

from __future__ import annotations

import hashlib
import zlib
from typing import Optional, Tuple

import numpy as np


def pack_map(lm, room1: Optional[int]) -> dict:
    h, w = lm.walk.shape
    walk = np.packbits(lm.walk.astype(bool)).tobytes()
    shot = (np.packbits(lm.shot.astype(bool)).tobytes()
            if lm.shot is not None else None)
    level = zlib.compress(np.ascontiguousarray(lm.level, dtype=np.int16)
                          .tobytes(), 1)
    rooms = tuple((int(r.addr), int(r.level), int(r.x), int(r.y), int(r.w),
                   int(r.h)) for r in lm.rooms)
    dig = hashlib.blake2b(digest_size=16)
    for part in (repr((lm.x0, lm.y0, h, w, rooms)).encode(), walk,
                 shot or b"", level):
        dig.update(part)
    return {"x0": int(lm.x0), "y0": int(lm.y0), "shape": (h, w),
            "walk": walk, "shot": shot, "level": level, "rooms": rooms,
            "room1": room1, "hash": dig.digest()}


def unpack_map(d: dict):
    """LocalMap from pack_map()'s dict."""
    from .d2r_map import LocalMap, RoomRect
    h, w = d["shape"]
    n = h * w
    walk = np.unpackbits(np.frombuffer(d["walk"], dtype=np.uint8),
                         count=n).reshape(h, w).astype(bool)
    shot = None
    if d.get("shot") is not None:
        shot = np.unpackbits(np.frombuffer(d["shot"], dtype=np.uint8),
                             count=n).reshape(h, w).astype(bool)
    level = np.frombuffer(zlib.decompress(d["level"]),
                          dtype=np.int16).reshape(h, w).copy()
    rooms = [RoomRect(*t) for t in d["rooms"]]
    return LocalMap(d["x0"], d["y0"], walk, level, rooms, shot)


def copy_map(lm):
    """A copy for one caller, as a read from memory would give: the bot
    hands the reader's map out many times while it is fresh, and no
    caller should see another's changes."""
    from .d2r_map import LocalMap
    return LocalMap(lm.x0, lm.y0, lm.walk.copy(), lm.level.copy(),
                    list(lm.rooms),
                    lm.shot.copy() if lm.shot is not None else None)


class MapPacker:
    """Reader-process side: read the local map at most every `every`
    seconds; the whole map when it changed, else ("same", room1, hash).
    Its own MapReader caches are dropped when the game changes (room
    addresses are reused in a new game)."""

    def __init__(self, reader, every: float = 0.2):
        from .d2r_map import MapReader
        self.maps = MapReader(reader)
        self.every = float(every)
        self.at = -1e9
        self.last_hash = None
        self.game = None

    def maybe(self, now: float) -> Optional[Tuple[str, object]]:
        if now - self.at < self.every:
            return None
        self.at = now
        try:
            game = self.maps.game_key()
        except Exception:
            game = None
        if game is not None and game != self.game:
            self.maps.reset()
            self.game = game
            self.last_hash = None
        room1 = self.maps.player_room1()
        lm = self.maps.local_map()
        if lm is None:
            return ("none", room1)
        packed = pack_map(lm, room1)
        if packed["hash"] == self.last_hash:
            return ("same", (room1, packed["hash"]))
        self.last_hash = packed["hash"]
        return ("map", packed)
