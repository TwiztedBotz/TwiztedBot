"""Phase 2 (docs/CAMPAIGN_PLAN.md): the level graph and quest prerequisites.

Every quest area must be reachable from its act's town, every link must have
a way back unless it is known to be one way, the quest `requires` graph must
have no cycle, and Duriel's Lair is only routed to through this game's true
tomb.
"""

import os
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bot.memory import d2r_nav as N                                   # noqa
from bot.memory.d2r_map import TOWNS, act_of                          # noqa
from bot.planner import (DEFAULT_QUESTS, CharProgress, Progression,   # noqa
                         next_objective)

TOWN_OF_ACT = {act_of(t): t for t in TOWNS}


def _reachable(start, links):
    seen, todo = {start}, [start]
    while todo:
        cur = todo.pop()
        for nb, _kind in links.get(cur, []):
            if nb not in seen:
                seen.add(nb)
                todo.append(nb)
    return seen


# ---- the level graph -----------------------------------------------------

def test_every_quest_area_is_reachable_from_its_town():
    try:
        for tomb in N.TAL_RASHA_TOMBS:            # whichever tomb is true
            N.reset_tombs()
            N.set_true_tomb(tomb)
            links = N.all_links(include_portals=True)
            for q in DEFAULT_QUESTS:
                town = TOWN_OF_ACT[q.act]
                assert q.area in _reachable(town, links), \
                    f"{q.key}: area {q.area} not reachable from {town}"
    finally:
        N.reset_tombs()


def test_links_stay_inside_one_act():
    for src in (N.WALK_LINKS, N.WALK_EXTRA, N.WARP_LINKS, N.PORTAL_LINKS):
        for a, bs in src.items():
            for b in bs:
                assert act_of(a) == act_of(b), (a, b)


def test_every_link_has_a_way_back_unless_known_one_way():
    walk = {}
    for src in (N.WALK_LINKS, N.WALK_EXTRA):
        for a, bs in src.items():
            walk.setdefault(a, set()).update(bs)
    for a, bs in walk.items():
        for b in bs:
            assert a in walk.get(b, ()), f"walk {a}->{b} has no way back"
    for a, bs in N.WARP_LINKS.items():
        for b in bs:
            if (a, b) in N.ONE_WAY:
                continue
            assert a in N.WARP_LINKS.get(b, ()), \
                f"warp {a}->{b} has no way back"


def test_act3_dungeons_use_the_right_level_numbers():
    # Flayer Dungeon is 88-89-91 and the Kurast Sewers 92-93 (Levels.txt);
    # the old table jumped straight from Flayer Jungle to level 91 and from
    # the Bazaar to Sewers Level 2.
    assert N.route_hop(78, 91) == (88, "warp")
    assert N.route_len(78, 91) == 3
    assert N.route_hop(80, 93) == (92, "warp")
    assert N.route_hop(81, 93) == (92, "warp")     # Upper Kurast entrance


def test_act5_frozen_tundra_reaches_the_ancients():
    assert N.route_hop(117, 120) == (118, "walk")
    assert N.route_hop(112, 113) == (113, "warp")  # a cave entrance
    assert N.route_len(109, 120) is not None


# ---- the true tomb -------------------------------------------------------

def test_no_route_into_a_random_tomb_once_the_true_one_is_known():
    try:
        N.reset_tombs()
        N.set_true_tomb(70)
        assert N.route_hop(46, 73) == (70, "warp")
        assert N.route_hop(70, 73) == (73, "warp")
        assert N.route_hop(66, 73) == (46, "warp")   # wrong tomb: back out
        assert N.warp_linked(70, 73) and not N.warp_linked(66, 73)
    finally:
        N.reset_tombs()


def test_unknown_true_tomb_enters_tombs_one_at_a_time():
    try:
        N.reset_tombs()
        assert N.route_hop(46, 73) == (66, "warp")
        assert N.route_hop(66, 73) is None           # stay: memory is read
        N.rule_out_tomb(66)
        assert N.route_hop(66, 73) == (46, "warp")
        assert N.route_hop(46, 73) == (67, "warp")
        assert N.route_len(46, 73) == 2
        assert N.route_hop(40, 73) is not None       # from town: to the Canyon
    finally:
        N.reset_tombs()


def test_waypoint_to_the_canyon_for_duriel():
    from bot.memory import d2r_waypoints as W
    try:
        N.reset_tombs()
        assert W.choose(40, 73, [40, 46], N.route_len) == 46
    finally:
        N.reset_tombs()


class FakeMaps:
    """Levels with rooms; each room lists neighbour rooms by level."""

    def __init__(self, neighbours, present):
        # neighbours: level -> set of levels its rooms touch
        self.neighbours = neighbours
        self.present = present

    def levels(self):
        return {lv: 1000 + lv for lv in self.present}

    def level_rooms(self, addr):
        lv = addr - 1000
        return [types.SimpleNamespace(addr=2000 + lv)]

    def _near_room2(self, room_addr):
        lv = room_addr - 2000
        return [3000 + n for n in self.neighbours.get(lv, ())]

    def _room2_level(self, n2):
        return 1000 + (n2 - 3000)

    def level_no(self, addr):
        return addr - 1000

    def level_addr(self):
        return 1000 + self.here

    here = 46


def test_true_tomb_found_from_the_lair_or_the_tomb_rooms():
    m = FakeMaps({73: {69}, 69: {46, 73}}, present=[46, 66, 69, 73])
    assert N.find_true_tomb(m) == 69
    m = FakeMaps({69: {46, 73}, 66: {46}}, present=[46, 66, 69])
    assert N.find_true_tomb(m) == 69
    m = FakeMaps({66: {46}, 67: {46}}, present=[46, 66, 67])
    assert N.find_true_tomb(m) is None          # not visible yet


def test_navigator_rules_out_a_tomb_only_by_its_ends_without_the_orifice():
    """2026-11-26 17:08: 'no lair as a neighbour twice' ruled out all seven
    tombs -- the lair is not in memory before the staff goes in."""
    try:
        N.reset_tombs()
        m = FakeMaps({66: {46}}, present=[46, 66])
        m.here = 66
        end = types.SimpleNamespace(addr=2066)
        m.dead_end_rooms = lambda lvl: [end]
        m.level_presets = lambda lvl: []                # end not seen yet
        m.find_presets = lambda classes, ptype=2: []
        nav = types.SimpleNamespace(
            TOMB_AREAS=N.MemNavigator.TOMB_AREAS, maps=m, objects=None,
            _known_levels=m.levels, _tomb_checked_at=-10.0)
        N.MemNavigator._resolve_true_tomb(nav, 66)
        nav._tomb_checked_at = -10.0
        N.MemNavigator._resolve_true_tomb(nav, 66)
        assert N.route_hop(66, 73) is None           # reads alone: not out
        m.level_presets = lambda lvl: [types.SimpleNamespace(room=2066,
                                                             cls=5)]
        nav._tomb_checked_at = -10.0
        N.MemNavigator._resolve_true_tomb(nav, 66)
        assert N.route_hop(66, 73) == (46, "warp")   # end seen, no Orifice
        m2 = FakeMaps({69: {46, 73}}, present=[46, 69])
        m2.here = 69
        nav.maps, nav._known_levels = m2, m2.levels
        nav._tomb_checked_at = -10.0
        N.MemNavigator._resolve_true_tomb(nav, 69)
        assert N.true_tomb() == 69
    finally:
        N.reset_tombs()


def test_check_links_tool_tells_walk_from_warp_and_needs_a_save():
    import tempfile
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), "tools"))
    import check_links as C
    R = types.SimpleNamespace
    assert C.touching(R(x=0, y=0, w=40, h=40), R(x=40, y=0, w=40, h=40))
    assert not C.touching(R(x=0, y=0, w=40, h=40),
                          R(x=5000, y=0, w=40, h=40))
    d = tempfile.mkdtemp()
    old = C.SAVE_DIR
    try:
        C.SAVE_DIR = d
        open(os.path.join(d, "NovaSorc.d2s"), "wb").close()
        assert C.offline_save("NovaSorc")
        assert not C.offline_save("Hadouken") and not C.offline_save("")
    finally:
        C.SAVE_DIR = old


# ---- quest prerequisites -------------------------------------------------

def test_requires_graph_has_no_cycle_and_points_backwards():
    keys = [q.key for q in DEFAULT_QUESTS]
    pos = {k: i for i, k in enumerate(keys)}
    by_key = {q.key: q for q in DEFAULT_QUESTS}
    for q in DEFAULT_QUESTS:
        for r in q.requires:
            assert r in by_key, f"{q.key} requires unknown {r}"
            # the planner walks the list in order: a requirement listed
            # after the quest needing it would stall it
            assert pos[r] < pos[q.key], f"{q.key} listed before {r}"
            assert by_key[r].act <= q.act


def test_blackened_temple_does_not_wait_for_khalims_will():
    by_key = {q.key: q for q in DEFAULT_QUESTS}

    def needs(k, seen=()):
        out = set()
        for r in by_key[k].requires:
            if r not in seen:
                out |= {r} | needs(r, seen + (r,))
        return out
    assert "khalims_will" not in needs("blackened_temple")
    # user, 2026-12-13: the eye, brain and heart are picked up on the way to
    # other quests -- the Will's own flail step is the council fight
    assert "blackened_temple" not in needs("khalims_will")
    assert "tainted_sun" in needs("arcane_sanctuary")


def test_planner_does_the_council_then_the_will():
    prog = Progression()
    cp = CharProgress()
    for q in prog.quests:
        if q.key == "blackened_temple":
            break
        cp.mark_claimed(q.key)
    o = next_objective(30, prog, cp)
    assert o.quest == "blackened_temple" and o.area == 83, o.describe()
    cp.mark_done("blackened_temple")
    o = next_objective(30, prog, cp)
    assert o.quest == "khalims_will", o.describe()
