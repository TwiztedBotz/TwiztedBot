"""
The character's quest log and active waypoints, read from the game.

Found 2026-11-22 on build 7f2b08c15c71555c (patch 3.4), offline character
NovaSorc. PlayerData (player unit +0x10) holds, per difficulty:

  +0x40 / +0x48 / +0x50   ptr -> BitBuffer {ptr data, u32 bits = 0x300 ...}
                          data = 96 bytes: 48 u16 quest words
  +0x58 / +0x60 / +0x68   ptr -> {u8 2, u8 1, u8 flags[5] ...}
                          39 waypoint bits

Both are byte-for-byte the .d2s save format (the "Woo!" and "WS" sections):
Nightmare and Hell matched NovaSorc.d2s exactly, Normal differed only where
the live game was ahead of the last save. So the word layout and bit
meanings are the save format's:

  word: Act I   0 intro  1 Den of Evil  2 Sisters' Burial Grounds
                3 Tools of the Trade  4 Search for Cain  5 Forgotten Tower
                6 Sisters to the Slaughter  7 act done
        Act II  8 intro  9 Radament  10 Horadric Staff  11 Tainted Sun
                12 Arcane Sanctuary  13 Summoner  14 Seven Tombs  15 done
        Act III 16 intro  17 Lam Esen  18 Khalim's Will  19 Gidbinn
                20 Golden Bird  21 Blackened Temple  22 Guardian  23 done
        Act IV  24 intro  25 Fallen Angel  26 Terror's End  27 Hellforge
                28 done
        Act V   32 intro  35 Shenk  36 Barbarians  37 Anya  38 Nihlathak
                39 Ancients  40 Baal
  bit 0 completed, bit 1 requirement met / reward waiting, bit 2 given.

The current game's difficulty is read too (QuestReader.difficulty; see
PD_GAME below).

Waypoint bits follow the waypoint menu order (d2r_waypoints.WAYPOINT_LEVELS,
checked against the in-game Act V tab). NOTE: online (Battle.net) clients
keep these records EMPTY -- the server owns them. Never attach to an online
character; this reader returns nothing useful there anyway.
"""

from __future__ import annotations

import struct
from typing import Dict, List, Optional, Set

from .d2r import U_DATA
from .d2r_waypoints import WAYPOINT_LEVELS

PD_QUESTS = 0x40
PD_WAYPOINTS = 0x58
# Game difficulty (0 normal, 1 nightmare, 2 hell): one byte in D2R.exe's
# static data, kept in two copies 0x920 apart (a game-settings block; the
# bytes after it look like the game's creation options). Found 2026-11-22
# on build 7f2b08c15c71555c: of everything that read 0 / 1 / 2 in three
# fresh NovaSorc games (Normal, Nightmare, Hell), only these kept the right
# value in two later games too -- one of them a Nightmare game after
# waypoint and portal trips, where an earlier pointer-based candidate
# (PlayerData +0x5C0 -> +0x1E8) had gone null. Both copies must agree.
DIFFICULTY_RVAS = (0x1D67948, 0x1D68268)
QUEST_BYTES = 96
WAYPOINT_COUNT = 39
# The live quest flags of the game being played (its difficulty only): a
# static pointer in D2R.exe -> BitBuffer {ptr data, u32 bits = 0x300} -> 48
# quest words. Found 2026-12-19 on build 7f2b08c15c71555c with Sparky in
# Nightmare: every PlayerData copy's records (+0x40..) read all zero, while
# one BitBuffer in the heap held exactly that day's state (Arcane Sanctuary
# 0x3181 and Summoner 0x9005 done minutes earlier, Seven Tombs 0x4 given);
# the only pointer to it is at this RVA. The next qword points to a second
# 0x300-bit buffer holding only per-game high bits (0x8000/0x2000).
QUEST_LIVE_RVA = 0x1EDAF78

DONE, REWARD_WAITING, GIVEN = 0x1, 0x2, 0x4

# planner.py quest keys -> quest word
QUEST_WORD: Dict[str, int] = {
    "den_of_evil": 1, "blood_raven": 2, "tools_of_the_trade": 3,
    "cain": 4, "countess": 5, "andariel": 6,
    "radament": 9, "horadric_staff": 10, "tainted_sun": 11,
    "arcane_sanctuary": 12, "summoner": 13, "duriel": 14,
    "lam_esen": 17, "khalims_will": 18, "gidbinn": 19, "golden_bird": 20,
    "blackened_temple": 21, "mephisto": 22,
    "izual": 25, "diablo": 26, "hellforge": 27,
    "shenk": 35, "rescue_barbarians": 36, "anya": 37, "nihlathak": 38,
    "ancients": 39, "baal": 40,
}
ACT_INTRO_WORD = {1: 0, 2: 8, 3: 16, 4: 24, 5: 32}

# waypoint bit -> Levels.txt id, in menu order
WAYPOINT_BIT_LEVEL: List[int] = [lvl for act in sorted(WAYPOINT_LEVELS)
                                 for lvl in WAYPOINT_LEVELS[act]]
assert len(WAYPOINT_BIT_LEVEL) == WAYPOINT_COUNT


class QuestLog:
    """One difficulty's 48 quest words."""

    def __init__(self, words: List[int]):
        self.words = list(words)

    @classmethod
    def from_bytes(cls, raw: bytes) -> "QuestLog":
        return cls(list(struct.unpack("<48H", raw[:QUEST_BYTES])))

    def word(self, quest: str) -> int:
        return self.words[QUEST_WORD[quest]]

    def done(self, quest: str) -> bool:
        return bool(self.word(quest) & DONE)

    def given(self, quest: str) -> bool:
        return bool(self.word(quest) & (GIVEN | REWARD_WAITING | DONE))

    def reward_waiting(self, quest: str) -> bool:
        w = self.word(quest)
        return bool(w & REWARD_WAITING) and not (w & DONE)

    def done_quests(self) -> Set[str]:
        return {q for q in QUEST_WORD if self.done(q)}

    def act_reached(self) -> int:
        """Highest act whose intro flag is set (1 when none is)."""
        return max([1] + [a for a, w in ACT_INTRO_WORD.items()
                          if self.words[w] & DONE])

    def empty(self) -> bool:
        return not any(self.words)


def waypoint_levels(raw: bytes) -> Optional[Set[int]]:
    """{Levels.txt id} of active waypoints from the 7-byte record, or None
    when the record does not look like one (header 02 01)."""
    if raw is None or len(raw) < 7 or raw[0] != 2 or raw[1] != 1:
        return None
    bits = int.from_bytes(raw[2:7], "little")
    return {lvl for i, lvl in enumerate(WAYPOINT_BIT_LEVEL) if bits >> i & 1}


class QuestReader:
    """reader: D2RReader (needs .src and .player())."""

    def __init__(self, reader):
        self.r = reader

    def _pdata(self) -> Optional[int]:
        p = self.r.player()
        if p is None:
            return None
        return self.r.src.pointer(p.addr + U_DATA)

    def difficulty(self) -> Optional[int]:
        """0 normal, 1 nightmare, 2 hell -- or None when it cannot be
        trusted (not in a game, or the two copies disagree)."""
        if self.r.player() is None:
            return None
        base = getattr(self.r, "module_base", None)
        if base is None:
            return None
        vals = {self.r.src.u8(base + rva) for rva in DIFFICULTY_RVAS}
        if len(vals) != 1:
            return None
        d = vals.pop()
        return d if d in (0, 1, 2) else None

    def _all_pdata(self) -> List[int]:
        """PlayerData of every live copy of OUR player in the unit pool.

        Single player keeps two copies of the player (logic and display).
        Only one carries the real quest and waypoint records; the other's
        are blank -- and which copy D2RReader.player() returns varies from
        game to game, may live in a secondary allocator block, or may have
        unit+0x20 == 0 on the client side. Scan all pool blocks and merge
        records for every Player unit matching our player's name."""
        out: List[int] = []
        first = self._pdata()
        if first:
            out.append(first)
        blocks_fn = getattr(self.r, "_pool_blocks", None)
        pool = getattr(self.r, "_pool_raw", None)
        try:
            from .d2r import SLOTS, UNIT_PLAYER, UNIT_SIZE
            name = self.r.src.read_or_none(first, 16) if first else None
            if callable(blocks_fn):
                blocks = blocks_fn()
            elif callable(pool):
                base, raw = pool()
                blocks = [(base, raw)] if base and raw is not None else []
            else:
                return out
        except Exception:
            return out
        if not name:
            return out
        for base, raw in blocks:
            if not base or raw is None or len(raw) < SLOTS * UNIT_SIZE:
                continue
            for i in range(SLOTS):
                off = i * UNIT_SIZE
                if struct.unpack_from("<I", raw, off)[0] != UNIT_PLAYER:
                    continue
                pd = self.r.src.pointer(base + off + U_DATA)
                if pd and pd not in out \
                        and self.r.src.read_or_none(pd, 16) == name:
                    out.append(pd)
        return out

    def _quest_bytes(self, pd: int, difficulty: int) -> Optional[bytes]:
        src = self.r.src
        bb = src.pointer(pd + PD_QUESTS + 8 * difficulty)
        if not bb or src.u32(bb + 8) != QUEST_BYTES * 8:   # size in bits
            return None
        data = src.pointer(bb)
        return src.read_or_none(data, QUEST_BYTES) if data else None

    def live_quest_log(self) -> Optional[QuestLog]:
        """The quest flags of the game being played (QUEST_LIVE_RVA), or
        None when the pointer does not lead to a 0x300-bit buffer of
        plausible quest words (another build, or not in a game)."""
        base = getattr(self.r, "module_base", None)
        if not base:
            return None
        src = self.r.src
        bb = src.pointer(base + QUEST_LIVE_RVA)
        if not bb or src.u32(bb + 8) != QUEST_BYTES * 8:
            return None
        data = src.pointer(bb)
        raw = src.read_or_none(data, QUEST_BYTES) if data else None
        if not raw or len(raw) < QUEST_BYTES:
            return None
        log = QuestLog.from_bytes(raw)
        # act intro and act-done words hold only low bits, besides bits 12
        # and 13 that every quest word can carry (2026-12-19 14:15 ET, after
        # the boat to Act 3, word 15 read 0x2001 and this check threw the
        # real log away until 15:45 ET); anything else is not a quest log
        if any(log.words[w] & ~0x3000 > 0xFF
               for w in (0, 7, 8, 15, 16, 23, 24)):
            return None
        return log

    def quest_log(self, difficulty: int) -> Optional[QuestLog]:
        if difficulty not in (0, 1, 2):
            return None
        if self.difficulty() == difficulty:
            live = self.live_quest_log()
            if live is not None and not live.empty():
                return live
        merged: Optional[List[int]] = None
        for pd in self._all_pdata():
            raw = self._quest_bytes(pd, difficulty)
            if not raw:
                continue
            words = list(struct.unpack("<48H", raw[:QUEST_BYTES]))
            merged = words if merged is None else [
                a | b for a, b in zip(merged, words)]
        return QuestLog(merged) if merged is not None else None

    def waypoints(self, difficulty: int) -> Optional[Set[int]]:
        if difficulty not in (0, 1, 2):
            return None
        found: Optional[Set[int]] = None
        for pd in self._all_pdata():
            rec = self.r.src.pointer(pd + PD_WAYPOINTS + 8 * difficulty)
            raw = self.r.src.read_or_none(rec, 7) if rec else None
            levels = waypoint_levels(raw)
            if levels is not None:
                found = levels if found is None else found | levels
        return found
