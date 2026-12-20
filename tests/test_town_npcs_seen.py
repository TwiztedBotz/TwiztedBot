"""
Kurast Docks, 2026-12-19: Hratli "never seen" in every game all day (57
failed trades); his spot came only from earlier games' offsets, and he is
not in the town's layout (no preset 253 among the Docks' placements, read
live). Every town NPC loaded during any town walk is now remembered for the
game, so once he is spotted -- walking to Ormus or Asheara -- he is walked
to directly.
"""

import os
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bot.memory.d2r_town import MemTown                              # noqa

NS = types.SimpleNamespace


def test_an_npc_seen_on_the_way_is_remembered():
    t = MemTown.__new__(MemTown)
    t._npc_seen_pos = {}
    t.learner = None
    hratli = NS(cls=253, x=5226.0, y=5041.0)
    ormus = NS(cls=255, x=5118.0, y=5085.0)
    t._units_of = lambda utype, classes: [u for u in (hratli, ormus)
                                          if u.cls in classes]
    t._note_town_npcs(75)
    assert t._npc_seen_pos[(75, 253)] == (5226.0, 5041.0)
    assert t._npc_seen_pos[(75, 255)] == (5118.0, 5085.0)


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
