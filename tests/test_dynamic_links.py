"""The level graph from memory, the old tables only as suggestions (user,
2026-11-24: "Nothing should be hard coded routes. everything needs to be
dynamic ... we can soft code or suggest things").

Checked live 2026-11-24 in Lut Gholein: memory read Rocky Waste (walk),
Sewers Level 1 and Harem Level 1 (warp) -- the same as the old table.
"""

import os as _os  # noqa: E402
import sys as _sys  # noqa: E402
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))

import types

from bot.memory import d2r_nav as N
from bot.memory.d2r_map import MapReader, RoomRect


def fresh():
    N._crossed.clear()
    N._mem_links.clear()
    N._mem_reads.clear()
    N._suggest_logged.clear()
    N._links_loaded = True            # no file in tests


def read_twice(a, links):
    N.record_level_links(a, links, path=None)
    N.record_level_links(a, links, path=None)


def test_unvisited_levels_use_the_suggestions():
    fresh()
    assert ("walk" in {k for b, k, s in N.links_of(40) if b == 41})
    assert all(s == "suggested" for _b, _k, s in N.links_of(40))


def test_memory_adds_links_and_keeps_the_suggested_ones():
    fresh()
    read_twice(40, {41: "walk", 47: "warp"})          # no Harem in memory
    got = {b: (k, s) for b, k, s in N.links_of(40)}
    assert got == {41: ("walk", "memory"), 47: ("warp", "memory"),
                   50: ("warp", "suggested")}


def test_an_entrance_not_set_up_yet_keeps_its_suggested_link():
    """2026-11-26 16:47: Harem Level 1 read only its town link."""
    fresh()
    read_twice(50, {40: "warp"})
    assert N.route_hop(50, 51) == (51, "warp")


def test_one_read_keeps_the_suggestions_it_did_not_see_yet():
    fresh()
    N.record_level_links(50, {40: "warp"}, path=None)  # Harem 2 not set up
    got = {b: s for b, _k, s in N.links_of(50)}
    assert got[40] == "memory" and got[51] == "suggested"


def test_object_portals_are_kept_where_memory_cannot_see_them():
    fresh()
    read_twice(54, {53: "warp"})                      # no room link to 74
    got = {b: s for b, _k, s in N.links_of(54)}
    assert got[53] == "memory" and got[74] == "suggested"


def test_a_route_through_links_only_memory_knows():
    fresh()
    N.note_crossing(901, 902)                        # went through it once
    read_twice(900, {901: "walk"})
    read_twice(901, {900: "walk", 902: "warp"})
    assert N.route_hop(900, 902) == (901, "walk")
    assert N.walk_linked(900, 901) and N.warp_linked(901, 902)


def test_a_route_on_a_suggested_link_is_logged_once():
    fresh()
    N.route_hop(40, 42)                                # Lut -> Rocky -> Dry
    assert (40, 41) in N._suggest_logged
    n = len(N._suggest_logged)
    N.route_hop(40, 42)
    assert len(N._suggest_logged) == n


# ---- the next level once one is cleared -----------------------------------

def nav():
    n = N.MemNavigator.__new__(N.MemNavigator)
    n._game = 1
    n.cleared = set()
    return n


def test_suggested_next_level_is_taken_when_memory_links_it():
    fresh()
    read_twice(41, {40: "walk", 42: "walk", 55: "warp"})
    assert nav()._next_level_after(41, None) == 42      # NEXT_LEVEL 41 -> 42


def test_a_suggested_next_level_memory_has_not_shown_is_still_taken():
    fresh()
    read_twice(41, {40: "walk", 55: "warp"})            # Dry Hills not read
    assert nav()._next_level_after(41, None) == 42      # still suggested


def test_level_links_are_read_from_room_neighbours():
    m = MapReader.__new__(MapReader)
    here = [RoomRect(1, 40, 0, 0, 60, 60)]
    rocky = [RoomRect(2, 41, 60, 0, 60, 60)]          # touches: walk
    sewer = [RoomRect(3, 47, 900, 900, 60, 60)]       # far: an entrance
    lv = {0x40: here, 0x41: rocky, 0x47: sewer}
    m.level_no = lambda a: {0x40: 40, 0x41: 41, 0x47: 47}.get(a)
    m.level_rooms = lambda a: lv.get(a, [])
    m._near_room2 = lambda addr: [2, 3]
    m._room2_level = lambda r2: {2: 0x41, 3: 0x47}[r2]
    assert m.level_links(0x40) == {41: "walk", 47: "warp"}


def test_a_town_portal_does_not_make_a_link_to_town():
    fresh()
    read_twice(74, {54: "warp", 40: "warp"})          # our portal stood there
    assert {b for b, _k, _s in N.links_of(74)} >= {54}
    assert 40 not in {b for b, _k, s in N.links_of(74) if s == "memory"}
    read_twice(47, {40: "warp", 48: "warp"})          # the sewers: real
    assert 40 in {b for b, _k, s in N.links_of(47) if s == "memory"}



def test_a_link_into_another_act_is_dropped():
    fresh()
    read_twice(74, {54: "warp", 24: "warp"})          # Tower Cellar 4: Act 1
    assert 24 not in {b for b, _k, _s in N.links_of(74)}



def test_an_entrance_link_needs_the_graph_or_a_crossing():
    fresh()
    read_twice(72, {46: "warp", 71: "warp"})       # tomb 7 "next to" tomb 6
    got = {b: s for b, _k, s in N.links_of(72)}
    assert got.get(46) == "memory" and 71 not in got
    N.note_crossing(900, 901)                        # went through it
    read_twice(900, {901: "warp"})
    assert {b for b, _k, s in N.links_of(900) if s == "memory"} == {901}


if __name__ == "__main__":
    from tests._selfrun import run
    raise SystemExit(run(globals()))


# ---- 2026-12-19: Far Oasis -> Lost City saved as "warp" ---------------------

def test_a_walk_border_is_not_turned_into_an_entrance():
    """Read "walk" at 06:29 MT, overwritten with "warp" by a later read
    while Lost City's rooms were not set up; from 09:03 to 09:55 ET she
    looked for a Lost City entrance in the Far Oasis."""
    fresh()
    read_twice(43, {44: "walk", 42: "walk", 62: "warp"})
    read_twice(43, {44: "warp", 42: "walk", 62: "warp"})
    assert N.route_hop(43, 44) == (44, "walk")
    # an entrance read as a border once rooms are seen touching: walk wins
    fresh()
    read_twice(43, {44: "warp"})
    read_twice(43, {44: "walk"})
    assert N.route_hop(43, 44) == (44, "walk")


def _reader(other_rooms, n2_rect):
    m = MapReader.__new__(MapReader)
    here = [RoomRect(1, 43, 0, 0, 60, 60)]
    lv = {0x43: here, 0x44: other_rooms}
    m.level_no = lambda a: {0x43: 43, 0x44: 44}.get(a)
    m.level_rooms = lambda a: lv.get(a, [])
    m._near_room2 = lambda addr: [2]
    m._room2_level = lambda r2: 0x44
    m._room2_rect = lambda r2: n2_rect
    return m


def test_the_neighbour_room_itself_shows_a_border():
    # Lost City's room list not set up yet, the neighbour room touches
    m = _reader([], RoomRect(2, 0, 60, 0, 60, 60))
    assert m.level_links(0x43) == {44: "walk"}


def test_nothing_to_tell_from_is_no_link():
    m = _reader([], None)
    assert m.level_links(0x43) == {}
    # a real entrance: the room across it lies elsewhere in the act's map
    m = _reader([], RoomRect(2, 0, 900, 900, 60, 60))
    assert m.level_links(0x43) == {44: "warp"}
