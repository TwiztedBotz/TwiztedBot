"""
A border remembered from another game that is not there in this one.

2026-12-19 16:30-16:44 ET: the bot looked for Flayer Jungle from Spider
Forest (a border crossed on the top edge in an earlier game, saved in
level_links.json). Flayer Jungle was never set up, every top-edge room was
given up, and the search started over again and again; Great Marsh -- set
up, next door, its waypoint known -- was never tried.
"""

import os
import sys
import tempfile
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bot.memory import d2r_nav as N                                  # noqa

SPIDER, MARSH, FLAYER = 76, 77, 78


def setup():
    N.LEVEL_LINKS_FILE = os.path.join(tempfile.mkdtemp(), "links.json")
    N._links_loaded = True
    N._mem_links.clear()
    N._mem_links[SPIDER] = {75: "walk", MARSH: "walk", FLAYER: "walk"}
    N.clear_ruled_out_links()


def test_all_edges_given_up_goes_the_other_way():
    setup()
    assert N.route_hop(SPIDER, FLAYER) == (FLAYER, "walk")   # remembered
    nav = types.SimpleNamespace()
    res = N.MemNavigator._other_way(nav, SPIDER, FLAYER, 44)
    assert res is not None and not res.moved
    assert "Great Marsh" in res.detail
    assert N.route_hop(SPIDER, FLAYER) == (MARSH, "walk")
    assert N.route_hop(SPIDER, 86) == (MARSH, "walk")         # Flayer Dungeon
    N.clear_ruled_out_links()                                  # a new game
    assert N.route_hop(SPIDER, FLAYER) == (FLAYER, "walk")


def test_no_other_way_keeps_searching():
    setup()
    N._mem_links[SPIDER] = {75: "walk", FLAYER: "walk"}
    saved = N.WALK_LINKS.get(SPIDER)
    N.WALK_LINKS[SPIDER] = [75]
    try:
        nav = types.SimpleNamespace()
        assert N.MemNavigator._other_way(nav, SPIDER, FLAYER, 44) is None
        assert N.route_hop(SPIDER, FLAYER) == (FLAYER, "walk")  # not ruled out
    finally:
        N.WALK_LINKS[SPIDER] = saved



def test_a_level_set_up_and_next_door_goes_first():
    """User, 2026-12-19: "the great marsh comes after the spider forest".
    Flayer Jungle not set up; this game's links of Spider Forest reach the
    Docks, Great Marsh and Spider Cavern: Great Marsh first, before any
    edge search for a border only remembered from another game."""
    setup()
    lvl = 0x10
    nav = types.SimpleNamespace(maps=types.SimpleNamespace(
        level_links=lambda a: {75: "walk", MARSH: "walk", 85: "warp"}))
    res = N.MemNavigator._set_up_way_first(nav, SPIDER, FLAYER, lvl)
    assert res is not None and "Great Marsh" in res.detail
    assert N.route_hop(SPIDER, FLAYER) == (MARSH, "walk")
    # read this game: no switch
    setup()
    nav.maps.level_links = lambda a: {75: "walk", MARSH: "walk",
                                      FLAYER: "walk"}
    assert N.MemNavigator._set_up_way_first(nav, SPIDER, FLAYER, lvl) is None
    assert N.route_hop(SPIDER, FLAYER) == (FLAYER, "walk")
    # the other way does not start next door this game: no switch either
    setup()
    nav.maps.level_links = lambda a: {75: "walk"}
    assert N.MemNavigator._set_up_way_first(nav, SPIDER, FLAYER, lvl) is None
    assert N.route_hop(SPIDER, FLAYER) == (FLAYER, "walk")



def test_the_usual_link_is_not_ruled_out_before_the_level_is_set_up():
    """2026-12-19 18:03-18:06 ET: in Great Marsh, Flayer Jungle not set up
    yet, its links read only Spider Forest; the rule sent her back to
    Spider Forest, Spider Forest sent her back -- 62 crossings each way.
    Great Marsh -> Flayer Jungle is the usual layout: kept."""
    setup()
    N._mem_links[MARSH] = {SPIDER: "walk"}
    nav = types.SimpleNamespace(maps=types.SimpleNamespace(
        level_links=lambda a: {SPIDER: "walk"}))
    assert N.MemNavigator._set_up_way_first(nav, MARSH, FLAYER, 0x10) is None
    assert N.route_hop(MARSH, FLAYER) == (FLAYER, "walk")
    # and from Spider Forest the remembered-only link still gives way
    nav.maps.level_links = lambda a: {75: "walk", MARSH: "walk"}
    assert N.MemNavigator._set_up_way_first(nav, SPIDER, FLAYER, 0x10)
    assert N.route_hop(SPIDER, FLAYER) == (MARSH, "walk")
    assert N.route_hop(MARSH, FLAYER) == (FLAYER, "walk")   # no way back


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
