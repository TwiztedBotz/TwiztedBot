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

from bot.memory.border_stats import BorderStats, edge_of         # noqa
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


def test_a_portal_trip_is_not_a_crossing():
    """22:41 live: the town portal out of Spider Forest was logged as a
    crossing on its left edge, and taken as the way to Kurast Docks."""
    n = _nav(os.path.join(tempfile.mkdtemp(), "b.json"))
    n._last_pos = (1100.0, 2002.0)
    n.r = NS(player=lambda: NS(x=5158.0, y=5068.0))      # in town now
    assert not n._walked_across()
    n.r = NS(player=lambda: NS(x=1101.0, y=1996.0))      # just over the edge
    assert n._walked_across()


def test_objects_of_the_next_level_are_not_this_levels():
    """22:33 live: at the Docks border the fresh read was already Kurast
    Docks, and its town waypoint was taken for Spider Forest's."""
    n = _nav(os.path.join(tempfile.mkdtemp(), "b.json"))
    docks_wp = NS(cls=237, type=2, x=5159.0, y=5049.0, room=7)
    n._area = 76
    n.r = NS(player=lambda: NS(x=5150.0, y=5000.0))
    n.maps = NS(level_addr=lambda: 0x75, level_no=lambda a: {0x75: 75,
                                                             0x76: 76}[a],
                find_presets=lambda c, t=2, level_addr=None: [docks_wp])
    assert n.preset_goal({237}) is None
    n._area = 75
    assert n.preset_goal({237}) is docks_wp


def test_a_file_from_the_first_build_is_dropped():
    path = os.path.join(tempfile.mkdtemp(), "border_stats.json")
    with open(path, "w") as f:
        f.write('{"76>75": {"edges": {"left": 1}, "fracs": [0.62]}}')
    assert BorderStats(path).data == {}


def test_a_border_counts_once_per_game():
    """23:04 live: 20 round trips across the Docks border in one game."""
    n = _nav(os.path.join(tempfile.mkdtemp(), "b.json"))
    n._level_rects = {(1, 76): RECT}
    for _ in range(5):
        n._record_crossing(76, 75, (1100, 2958))
    assert n._bstats.data["76>75"]["edges"] == {"bottom": 1}
    n._game = 2
    n._level_rects[(2, 76)] = RECT
    n._record_crossing(76, 75, (1100, 2958))
    assert n._bstats.data["76>75"]["edges"] == {"bottom": 2}


def test_the_way_to_the_next_level_keeps_off_a_third_one():
    """Spider Forest (76) -> Great Marsh (77): Kurast Docks (75) cells are
    not walked through, unless the character stands on them."""
    import numpy as np
    n = _nav(os.path.join(tempfile.mkdtemp(), "b.json"))
    n._area = 76
    lv = np.array([[77, 76, 76, 76],
                   [-1, 75, 75, 76]], dtype=np.int16)
    walk = lv >= 0
    m = NS(level=lv)
    out = n._only_levels(m, walk, (3, 0), 77)
    assert out.tolist() == [[True, True, True, True],
                            [False, False, False, True]]
    # standing on Docks ground (the area read lags): left as it is
    assert n._only_levels(m, walk, (1, 1), 77) is walk
    # going to the Docks itself: its cells are the way
    assert n._only_levels(m, walk, (3, 0), 75)[1, 1]


if __name__ == "__main__":
    from tests._selfrun import run
    raise SystemExit(run(globals()))
