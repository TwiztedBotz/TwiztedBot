"""
Map reading from the game's own room names (user, 2026-12-19: "in the black
marsh tower if you always go left you will find the next level entrance.
There are many other things like this in the game").

Every room of a level is built from a LvlPrest row whose name says what it
is -- "Crypt Next W" holds the stairs down, "Crypt Prev W" the way back up,
"Arcane Summoner N" the Summoner. The bot reads the row (MapReader.
room_piece) for the whole level, loaded or not: 12-19 the Summoner's room
read 528 while unloaded. Pieces seen in room_pieces.json all match:
528 Arcane Summoner N (250, 357), 461 Tomb Talrasha E (152), 347 Sewer
Waypoint S, 359 Basement SE (the Arcane portal).
"""

import os
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from bot.lvlprest_table import PIECES, QUEST_PIECES, piece_kind      # noqa
from bot.memory import d2r_nav as N                                  # noqa
from bot.memory.d2r_map import RoomRect                              # noqa
from bot.memory.d2r_nav import NavResult                             # noqa
from test_arcane_portal import cellar                                # noqa

TOWER1, TOWER2, BLACK_MARSH = 21, 22, 6


def test_the_table_names_the_rooms_players_read():
    assert PIECES[143] == ("Act 1 - Crypt Next W", "next")
    assert piece_kind(139) == "prev"                   # Crypt Prev W
    assert piece_kind(788) == "next"                   # Mephisto Next W
    assert piece_kind(792) == "waypoint"               # Mephisto Waypoint W
    assert piece_kind(347) == "waypoint"               # Sewer Waypoint S
    assert piece_kind(1026) == "down"                  # Ice Down W
    assert piece_kind(163) == "entrance"               # the tower ruin
    assert piece_kind(528) is None and 250 in QUEST_PIECES[528][1]
    assert QUEST_PIECES[461][1] == (152,)              # the Orifice


def tower(entered_from=BLACK_MARSH):
    nav, p = cellar()
    nav.here = TOWER1
    nav._game = 1
    nav._level_is_here = lambda lvl: True
    nav.r.warps = lambda: []
    nav.warp_rooms = lambda target: []
    rooms = nav.maps.level_rooms(1)
    # room 1 holds the way back up, room 9 the stairs down, room 3 nothing
    pieces = {r.addr: 120 for r in rooms}
    pieces[1], pieces[9] = 139, 145                    # Crypt Prev W / Next S
    nav.maps.room_piece = lambda r: pieces[r.addr]
    nav._entered_from = {(1, TOWER1): entered_from}
    walked = []

    def move_far(goal, why=""):
        walked.append((goal, why))
        return NavResult("moved", True)
    nav.move_far = move_far
    return nav, p, rooms, walked


def test_going_down_the_next_room_is_walked_to_first():
    nav, p, rooms, walked = tower()
    assert [r.addr for r in nav.exit_rooms_by_piece(TOWER2)] == [9, 1]
    res = nav.warp_step(TOWER2)
    assert res.moved and walked[0][0] == rooms[8].center
    assert "Crypt Next S" in walked[0][1]


def test_going_back_the_prev_room_is_first():
    nav, p, rooms, walked = tower()
    assert [r.addr for r in nav.exit_rooms_by_piece(BLACK_MARSH)] == [1, 9]


def test_no_names_no_change():
    nav, p, rooms, walked = tower()
    nav.maps.room_piece = lambda r: 120                # plain rooms only
    assert nav.exit_rooms_by_piece(TOWER2) == []


def test_a_named_room_without_the_stairs_is_left_for_the_next():
    nav, p, rooms, walked = tower()
    nav.move_far = lambda goal, why="": NavResult("blocked", False)
    p.x, p.y = rooms[8].center                         # in the Next room
    nav.warp_step(TOWER2)
    assert (TOWER1, TOWER2, 9) in nav._warp_room_checked


def test_the_summoners_room_is_known_before_it_is_seen():
    assert N.piece_holds(74, 528, {357}) is True       # the Journal
    assert N.piece_holds(74, 528, {152}) is False
    assert N.piece_holds(74, 999999, {357}) is None    # never seen


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
