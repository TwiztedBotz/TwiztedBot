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


if __name__ == "__main__":
    from tests._selfrun import run
    raise SystemExit(run(globals()))
