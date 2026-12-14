"""
Border crossings learned from play (bot/memory/border_stats.py): which edge
of a level the character crossed into the next one, and the edge tried
first when that level is not built yet. User, 2026-12-13: collect our own
data instead of map seeds, which almost never repeat.
"""

import os
import sys
import tempfile
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bot.memory.border_stats import BorderStats, edge_of, on_edge   # noqa
from bot.memory.d2r_map import RoomRect                             # noqa
from bot.memory.d2r_nav import MemNavigator                         # noqa

NS = types.SimpleNamespace
RECT = (1000, 2000, 320, 960)        # Spider Forest-like: 64 x 192 tiles


def test_edge_of_a_level():
    assert edge_of(RECT, 1160, 2001) == ("top", 0.5)
    assert edge_of(RECT, 1319, 2480)[0] == "right"
    assert edge_of(RECT, 1001, 2240) == ("left", 0.25)
    e, f = edge_of(RECT, 1080, 2959)
    assert e == "bottom" and abs(f - 0.25) < 1e-9


def test_stats_are_kept_and_ranked():
    path = os.path.join(tempfile.mkdtemp(), "border_stats.json")
    bs = BorderStats(path)
    for _ in range(3):
        bs.record(76, 77, "top", 0.4)
    bs.record(76, 77, "left", 0.9, predicted="top")
    assert bs.ranked(76, 77) == [("top", 3), ("left", 1)]
    again = BorderStats(path)                 # from the file
    row = again.data["76>77"]
    assert row["first_tried"] == 1 and row["first_right"] == 0
    assert again.ranked(77, 78) == []


def _nav(path):
    n = MemNavigator.__new__(MemNavigator)
    n._bstats = BorderStats(path)
    n._game = 1
    n.maps = NS(level_rect=lambda lvl: RECT)
    return n


def test_the_edge_crossed_most_is_tried_first_and_scored():
    path = os.path.join(tempfile.mkdtemp(), "border_stats.json")
    n = _nav(path)
    for _ in range(2):
        n._bstats.record(76, 77, "top", 0.5)
    top = RoomRect(1, 76, 1000, 2000, 40, 40)
    left = RoomRect(2, 76, 1000, 2400, 40, 40)
    got = n._likely_edge_first(9, [left, top], 76, 77)
    assert [r.addr for r in got] == [1]
    assert n._edge_pred[(76, 77)] == "top"
    # crossing on the top edge: the first try was right
    n._level_rects = {(1, 76): RECT}
    n._record_crossing(76, 77, (1100, 2002))
    row = n._bstats.data["76>77"]
    assert row["edges"]["top"] == 3 and row["first_right"] == 1


def test_nothing_learned_keeps_all_edge_rooms():
    n = _nav(os.path.join(tempfile.mkdtemp(), "b.json"))
    rooms = [RoomRect(1, 76, 1000, 2000, 40, 40)]
    assert n._likely_edge_first(9, rooms, 76, 77) == rooms


if __name__ == "__main__":
    from tests._selfrun import run
    raise SystemExit(run(globals()))
