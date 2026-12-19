"""Quest log and waypoints from memory (bot/memory/d2r_quests.py), on the
records read live from the offline character NovaSorc on 2026-11-22 -- the
same bytes as its .d2s save."""

import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bot.memory import d2r_quests as dq            # noqa: E402
from bot.planner import CharProgress                # noqa: E402

# Normal, as read live (word index: value)
NOVA_NORMAL = {0: 0x0001, 1: 0x801E, 2: 0x0004, 4: 0x1001, 6: 0x1001,
               7: 0x0001, 8: 0x0001, 10: 0x1001, 11: 0x1001, 12: 0x1001,
               13: 0x1001, 14: 0x1001, 15: 0x0001, 16: 0x0001, 18: 0x1001,
               21: 0x1001, 22: 0x1001, 23: 0x0001, 24: 0x0001, 26: 0x1001,
               28: 0x0001, 32: 0x0001, 39: 0x1001, 40: 0x1401, 41: 0x8001}
STORY = {"cain", "andariel", "horadric_staff", "tainted_sun",
         "arcane_sanctuary", "summoner", "duriel", "khalims_will",
         "blackened_temple", "mephisto", "diablo", "ancients", "baal"}


def log_from(words):
    return dq.QuestLog([words.get(i, 0) for i in range(48)])


def test_rushed_character_reads_story_done_side_quests_open():
    log = log_from(NOVA_NORMAL)
    assert log.done_quests() == STORY
    assert log.act_reached() == 5
    assert not log.done("radament") and not log.given("radament")


def test_bits_given_and_reward_waiting():
    log = log_from(NOVA_NORMAL)
    assert log.given("blood_raven") and not log.done("blood_raven")
    # Den of Evil 0x801E: requirement met (bit 1), not collected
    assert log.reward_waiting("den_of_evil")
    assert not log.reward_waiting("andariel")          # already collected


def test_bytes_round_trip_like_the_save_file():
    raw = struct.pack("<48H", *[NOVA_NORMAL.get(i, 0) for i in range(48)])
    assert dq.QuestLog.from_bytes(raw).done_quests() == STORY


def test_fresh_character_is_empty():
    log = dq.QuestLog([0] * 48)
    assert log.empty() and log.act_reached() == 1 and not log.done_quests()


def test_waypoint_bits_in_menu_order():
    assert dq.waypoint_levels(bytes([2, 1, 1, 0, 0, 0, 0])) == {1}
    every = dq.waypoint_levels(bytes([2, 1, 0xFF, 0xFF, 0xFF, 0xFF, 0x7F]))
    assert len(every) == 39 and {1, 40, 75, 103, 109, 129} <= every
    # bit 1 is Cold Plains (3), bit 9 Lut Gholein (40)
    assert dq.waypoint_levels(bytes([2, 1, 0x02, 0x02, 0, 0, 0])) == {3, 40}
    assert dq.waypoint_levels(bytes([0, 0, 1, 0, 0, 0, 0])) is None


MOD = 0x7FF700000000


class _Src:
    """D2R.exe's two difficulty copies."""

    def __init__(self, diff, other=None):
        a, b = dq.DIFFICULTY_RVAS
        self.mem = {MOD + a: diff, MOD + b: diff if other is None else other}

    def u8(self, a):
        return self.mem.get(a)

    def pointer(self, a):
        return None


class _Reader:
    module_base = MOD

    def __init__(self, src, in_game=True):
        self.src = src
        self.in_game = in_game

    def player(self):
        import types
        return types.SimpleNamespace(addr=0x1000) if self.in_game else None


def test_difficulty_from_the_static_copies():
    for d in (0, 1, 2):
        assert dq.QuestReader(_Reader(_Src(d))).difficulty() == d


def test_difficulty_refused_when_copies_disagree_or_value_is_odd():
    assert dq.QuestReader(_Reader(_Src(1, other=2))).difficulty() is None
    assert dq.QuestReader(_Reader(_Src(7))).difficulty() is None
    assert dq.QuestReader(_Reader(_Src(1), in_game=False)
                          ).difficulty() is None


def test_unknown_difficulty_reads_nothing_instead_of_crashing():
    # live 2026-11-22: difficulty() was None and waypoints(None) raised
    qr = dq.QuestReader(_Reader(_Src(1)))
    qr._pdata = lambda: 0x2000
    assert qr.waypoints(None) is None and qr.quest_log(None) is None


def test_blank_player_copy_first_still_reads_the_real_records():
    # live 2026-11-22: the copy player() returned had blank records, the
    # other copy had 13 quests / 39 waypoints
    import types
    from bot.memory.d2r import SLOTS, UNIT_SIZE, U_DATA
    POOL, PD_BLANK, PD_REAL = 0x100000, 0x200000, 0x300000
    raw = bytearray(SLOTS * UNIT_SIZE)
    for slot in (0, 5):
        struct.pack_into("<I", raw, slot * UNIT_SIZE, 0)          # player
        struct.pack_into("<Q", raw, slot * UNIT_SIZE + 0x20, 1)   # side
    for slot in range(1, SLOTS):
        if slot != 5:
            struct.pack_into("<I", raw, slot * UNIT_SIZE, 2)      # objects
    real = struct.pack("<48H", *[NOVA_NORMAL.get(i, 0) for i in range(48)])
    mem = {}

    def q(at, v):
        mem[at] = struct.pack("<Q", v)
    q(POOL + U_DATA, PD_BLANK)
    q(POOL + 5 * UNIT_SIZE + U_DATA, PD_REAL)
    for pd, quests, wp in ((PD_BLANK, bytes(96), bytes([2, 1, 1, 0, 0, 0, 0])),
                           (PD_REAL, real, bytes([2, 1, 0xFF, 0xFF, 0xFF,
                                                  0xFF, 0x7F]))):
        q(pd + dq.PD_QUESTS, pd + 0x1000)            # BitBuffer
        q(pd + 0x1000, pd + 0x2000)                  # -> data
        mem[pd + 0x1000 + 8] = struct.pack("<I", 0x300)
        mem[pd + 0x2000] = quests
        q(pd + dq.PD_WAYPOINTS, pd + 0x3000)
        mem[pd + 0x3000] = wp
        mem[pd] = b"NovaSorc".ljust(16, b"\0")

    class Src:
        def pointer(self, a):
            v = mem.get(a)
            return struct.unpack("<Q", v)[0] if v and len(v) == 8 else None

        def u32(self, a):
            v = mem.get(a)
            return struct.unpack("<I", v)[0] if v and len(v) == 4 else None

        def read_or_none(self, a, n):
            v = mem.get(a)
            return v[:n] if v is not None else None

    reader = types.SimpleNamespace(
        src=Src(), player=lambda: types.SimpleNamespace(addr=POOL),
        _pool_raw=lambda: (POOL, bytes(raw)))
    qr = dq.QuestReader(reader)
    assert qr.quest_log(0).done_quests() == STORY
    assert len(qr.waypoints(0)) == 39


def test_progress_follows_the_game():
    cp = CharProgress()
    cp.mark_claimed("radament")        # a heuristic guessed this one
    log = log_from(NOVA_NORMAL)
    waiting = {q for q in dq.QUEST_WORD if log.reward_waiting(q)}
    assert cp.apply_quest_log(log.done_quests(), waiting, set(dq.QUEST_WORD))
    assert not cp.is_done("radament")              # the game says no
    assert cp.is_claimed("baal") and cp.is_claimed("cain")
    assert cp.is_done("den_of_evil") and not cp.is_claimed("den_of_evil")
    # second pass: nothing to change
    assert not cp.apply_quest_log(log.done_quests(), waiting,
                                  set(dq.QUEST_WORD))


def test_all_pdata_scans_extra_pool_blocks_and_side_zero():
    import types
    from bot.memory.d2r import SLOTS, UNIT_SIZE, U_DATA

    BLK0, BLK1, PD_BLANK, PD_REAL = 0x100000, 0x400000, 0x200000, 0x500000
    raw0 = bytearray(SLOTS * UNIT_SIZE)
    raw1 = bytearray(SLOTS * UNIT_SIZE)
    struct.pack_into("<I", raw0, 0, 0)                      # blank copy in blk0
    struct.pack_into("<Q", raw0, 0x20, 1)
    for slot in range(1, SLOTS):
        struct.pack_into("<I", raw0, slot * UNIT_SIZE, 2)
    struct.pack_into("<I", raw1, 3 * UNIT_SIZE, 0)          # real copy in blk1, side=0
    struct.pack_into("<Q", raw1, 3 * UNIT_SIZE + 0x20, 0)
    for slot in range(SLOTS):
        if slot != 3:
            struct.pack_into("<I", raw1, slot * UNIT_SIZE, 2)

    real = struct.pack("<48H", *[NOVA_NORMAL.get(i, 0) for i in range(48)])
    mem = {
        BLK0 + U_DATA: struct.pack("<Q", PD_BLANK),
        BLK1 + 3 * UNIT_SIZE + U_DATA: struct.pack("<Q", PD_REAL),
    }
    for pd, quests, wp in ((PD_BLANK, bytes(96), bytes([2, 1, 1, 0, 0, 0, 0])),
                           (PD_REAL, real, bytes([2, 1, 0x0F, 0, 0, 0, 0]))):
        mem[pd + dq.PD_QUESTS] = struct.pack("<Q", pd + 0x1000)
        mem[pd + 0x1000] = struct.pack("<Q", pd + 0x2000)
        mem[pd + 0x1000 + 8] = struct.pack("<I", 0x300)
        mem[pd + 0x2000] = quests
        mem[pd + dq.PD_WAYPOINTS] = struct.pack("<Q", pd + 0x3000)
        mem[pd + 0x3000] = wp
        mem[pd] = b"Sparky".ljust(16, b"\0")

    class Src:
        def pointer(self, a):
            v = mem.get(a)
            return struct.unpack("<Q", v)[0] if v and len(v) == 8 else None

        def u32(self, a):
            v = mem.get(a)
            return struct.unpack("<I", v)[0] if v and len(v) == 4 else None

        def read_or_none(self, a, n):
            v = mem.get(a)
            return v[:n] if v is not None else None

    reader = types.SimpleNamespace(
        src=Src(),
        player=lambda: types.SimpleNamespace(addr=BLK0),
        _pool_blocks=lambda: [(BLK0, bytes(raw0)), (BLK1, bytes(raw1))],
    )
    qr = dq.QuestReader(reader)
    assert qr.quest_log(0).done_quests() == STORY
    assert qr.waypoints(0) == {1, 3, 4, 5}


# ---- the live quest flags (2026-12-19, Sparky, Nightmare) ------------------
# Every PlayerData copy's records read all zero; one heap BitBuffer held the
# day's state, and its only pointer is static in D2R.exe (QUEST_LIVE_RVA).
SPARKY_NM = [0x1, 0x1001, 0x101d, 0x804e, 0x1019, 0x1015, 0x1019, 0x1,
             0x1, 0x101d, 0xc78, 0x100d, 0x3181, 0x9005, 0x4, 0x0] + [0] * 32


class _LiveSrc(_Src):
    BB, DATA = 0x5000, 0x6000

    def __init__(self, diff, words=SPARKY_NM, bits=0x300):
        super().__init__(diff)
        self.words, self.bits = words, bits

    def pointer(self, a):
        return {MOD + dq.QUEST_LIVE_RVA: self.BB, self.BB: self.DATA}.get(a)

    def u32(self, a):
        return self.bits if a == self.BB + 8 else None

    def read_or_none(self, a, n):
        return struct.pack("<48H", *self.words)[:n] if a == self.DATA else None


def test_the_live_quest_flags_are_read_for_the_game_being_played():
    qr = dq.QuestReader(_Reader(_LiveSrc(1)))
    qr._all_pdata = lambda: []
    log = qr.quest_log(1)
    assert log.done("arcane_sanctuary") and log.done("summoner")
    assert log.done("tainted_sun") and log.done("andariel")
    assert not log.done("horadric_staff") and not log.done("duriel")
    assert log.given("duriel")
    assert log.reward_waiting("tools_of_the_trade")      # 0x804e: imbue left
    assert qr.quest_log(0) is None                       # not this game's


def test_the_live_pointer_is_checked_before_it_is_believed():
    qr = dq.QuestReader(_Reader(_LiveSrc(1, bits=0x100)))
    assert qr.live_quest_log() is None                   # not a quest buffer
    junk = list(SPARKY_NM)
    junk[7] = 0x4b53                                     # text, not flags
    assert dq.QuestReader(_Reader(_LiveSrc(1, words=junk))
                          ).live_quest_log() is None


def test_an_act_word_with_bit_13_is_still_a_quest_log():
    """2026-12-19 14:15 ET: after the boat to Act 3, word 15 (Act 2 done)
    read 0x2001; the check took that for junk and the bot went back to
    guessing quests until 15:45 ET. Read live at 15:45 ET:"""
    act3 = [0x1, 0x1001, 0x101d, 0x804e, 0x1019, 0x1015, 0x1019, 0x1,
            0x1, 0x101d, 0x3c79, 0x100d, 0x1181, 0x9005, 0x3025, 0x2001,
            0x1, 0x0, 0xc, 0x0, 0x3001] + [0] * 27
    log = dq.QuestReader(_Reader(_LiveSrc(1, words=act3))).live_quest_log()
    assert log is not None and log.done("duriel")


if __name__ == "__main__":
    from tests._selfrun import run
    raise SystemExit(run(globals()))
