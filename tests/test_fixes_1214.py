"""
Fixes from the 2026-12-13/14 log review.
- The Gidbinn: objects.txt 251 is the altar, 252 the decoy; the bot clicked
  the decoy nine times (01:02-01:04) and it never changed mode.
- Hratli (repair, gear shopping): not reached 13 times (23:35-01:09), 30 s
  each, often twice a trip; an optional vendor missed once is not looked for
  again that game.
"""

import os
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bot.memory.d2r_town import MemTown                              # noqa
from bot.quests import OBJ_GIDBINN, QuestFacts, stage_for            # noqa


def test_the_gidbinn_altar_not_the_decoy():
    assert OBJ_GIDBINN == 251
    st = stage_for("gidbinn", QuestFacts(78, set(), []))
    assert st.objects == (251,)


def town(game=1):
    t = MemTown.__new__(MemTown)
    t.nav = types.SimpleNamespace(_game=game)
    t.walks = []
    t._npc_classes = lambda npc: {253} if npc == "hratli" else {255}
    t.walk_to = lambda utype, cls, near=5.0, timeout=30.0: \
        t.walks.append(sorted(cls)) or False
    t.interrupted = lambda: False
    return t


def test_an_optional_vendor_missed_once_is_skipped_for_the_game():
    t = town()
    assert t.open_trade("hratli", once_per_game=True) is None
    assert t.open_trade("hratli", once_per_game=True) is None
    assert t.walks == [[253]]                    # looked for once
    t.nav._game = 2                              # next game: looked for again
    t.open_trade("hratli", once_per_game=True)
    assert t.walks == [[253], [253]]


def test_a_needed_vendor_is_always_looked_for():
    t = town()
    t.open_trade("ormus")
    t.open_trade("ormus")
    assert t.walks == [[255], [255]]


# ---- quest status from the game's quest log in memory ----------------------
# 2026-12-14 01:48 and 01:54: Lam Esen's Tome "used but nothing to pick up"
# twice in the right temple; the quest was finished (user) and had to be
# marked done by hand on the Setup tab.

def engine(words):
    import tempfile
    from bot.fsm import BotEngine
    from bot.memory.d2r_quests import QuestLog
    from bot.planner import CharProgress
    e = BotEngine.__new__(BotEngine)
    e._char_progress = CharProgress()
    e._progress_path = os.path.join(tempfile.mkdtemp(), "progress.json")
    e.opened = []
    e._open_quest_log = lambda why: e.opened.append(why) or True
    e._mem_quest_log = lambda diff: QuestLog(list(words))
    return e


def test_a_quest_the_game_says_is_done_is_recorded_not_failed():
    words = [0] * 48
    words[17] = 0x1001                       # Lam Esen: bit 0 done
    e = engine(words)
    assert e._quest_done_in_memory("lam_esen")
    assert e._char_progress.is_claimed("lam_esen") and e.opened


def test_reward_waiting_is_done_but_not_collected():
    words = [0] * 48
    words[17] = 0x0002
    e = engine(words)
    assert e._quest_done_in_memory("lam_esen")
    cp = e._char_progress
    assert cp.is_done("lam_esen") and not cp.is_claimed("lam_esen")


def test_not_done_in_the_game_counts_as_before():
    e = engine([0] * 48)
    assert not e._quest_done_in_memory("lam_esen")
    assert not e._char_progress.is_done("lam_esen")


def test_the_quest_log_read_is_logged_when_it_changes():
    import logging
    from bot import fsm
    seen = []

    class H(logging.Handler):
        def emit(self, rec):
            seen.append(rec.getMessage())
    words = [0] * 48
    words[17] = 0x1001
    e = engine(words)
    # the Setup tab's marks are kept with the character's record now
    e._char_progress.manual = {"normal:gidbinn": True}
    h, old = H(), fsm.logger.level
    fsm.logger.addHandler(h)
    fsm.logger.setLevel(logging.INFO)
    try:
        log = e._mem_quest_log(0)
        e._log_quest_log(log, 0, 3)
        e._log_quest_log(log, 0, 3)          # unchanged: not again
        e._log_quest_log(None, 0, 3)
    finally:
        fsm.logger.removeHandler(h)
        fsm.logger.setLevel(old)
    lines = [x for x in seen if x.startswith("QUEST LOG")]
    assert len(lines) == 2, lines
    assert "lam_esen 0x1001" in lines[0] and "normal:gidbinn" in lines[0]
    assert "not readable" in lines[1]



# ---- potions in town: mana first, never into another kind's empty column ---
# 2026-12-14 02:41 (Act 4): a healing potion bought for the bag went to the
# empty mana column 3, was drunk there as a stray, and was bought again.

def belt_town(cols, rows=2):
    from bot.belt_plan import BeltLayout
    t = MemTown.__new__(MemTown)
    t.layout = BeltLayout(("hp", "hp", "mp", "mp"))
    t.bought = []
    t._gold = lambda: 50000
    t.MIN_VENDOR_GOLD = {"hp1": 25, "mp1": 25}
    state = {"cols": [list(c) for c in cols]}
    t.state = state

    def inv():
        return NS(belt=state)
    t.inv = inv

    def buy(npc, codes, n, rep, shift_ok=True):
        t.bought.append((codes[0][:2], n, shift_ok))
        kind = codes[0][:2]
        for _ in range(n):            # the game's rule: own column, then empty
            own = [c for c in range(4) if t.layout.kinds[c] == kind
                   and len(state["cols"][c]) < rows
                   and (not state["cols"][c] or state["cols"][c][0] == kind)]
            empty = [c for c in range(4) if not state["cols"][c]]
            col = (own or empty or [None])[0]
            if col is not None:
                state["cols"][col].append(kind)
        return n
    t.buy = buy
    return t


NS = types.SimpleNamespace


def _patch_view():
    from bot.belt_plan import BeltView
    orig = BeltView.from_inventory

    def fake(inv):
        return BeltView(rows=2, cols=[list(c) for c in inv.belt["cols"]])
    BeltView.from_inventory = staticmethod(fake)
    return orig


def test_mana_first_and_no_healing_in_the_mana_column():
    from bot.belt_plan import BeltView
    orig = _patch_view()
    try:
        t = belt_town([["hp", "hp"], ["hp", "hp"], [], []])
        t._buy_potions(0x1, NS(hp=3, mp=6), None)
        cols = t.state["cols"]
        assert cols[2] == ["mp", "mp"] and cols[3] == ["mp", "mp"], cols
        assert all(k == "hp" for c in cols[:2] for k in c)
        assert t.bought[0][0] == "mp"              # mana first
    finally:
        BeltView.from_inventory = orig


def test_healing_held_back_while_a_mana_column_is_empty():
    from bot.belt_plan import BeltView
    orig = _patch_view()
    try:
        t = belt_town([["hp", "hp"], ["hp"], [], []])
        t._gold = lambda: 50000
        t.MIN_VENDOR_GOLD = {"hp1": 25, "mp1": 10 ** 9}   # no mana money
        t._buy_potions(0x1, NS(hp=3, mp=4), None)
        assert t.bought == [("hp", 1, False)]       # room for 1, no shift-buy
        assert t.state["cols"][2] == [] and t.state["cols"][3] == []
    finally:
        BeltView.from_inventory = orig



# ---- The Fallen Angel: Izual seen, his spirit talked to, then Tyrael -------
def test_izual_is_recognised_without_the_super_unique_flag():
    from bot.memory.d2r_bosses import QUEST_BOSSES, BossWatch
    spec = QUEST_BOSSES["izual"]
    w = BossWatch.__new__(BossWatch)
    w.flags = lambda uid, addr=None: 0           # no super unique bit
    u = NS(cls=256, id=7, addr=0x1)
    assert w._is_boss(spec, u, 105)
    assert not w._is_boss(spec, NS(cls=706, id=8, addr=0x2), 105)


def test_after_izual_his_spirit_then_tyrael():
    from bot.fsm import BotEngine
    from bot.memory.d2r_town import NPCS
    assert BotEngine.AFTER_BOSS_TALK["izual"] == "izual_ghost"
    assert NPCS["izual_ghost"]["cls"] == 406
    assert BotEngine.QUEST_CLAIMS["izual"] == ("tyrael", "skill_point")


if __name__ == "__main__":
    from tests._selfrun import run
    raise SystemExit(run(globals()))
