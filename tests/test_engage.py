"""
Fight or skip (bot/engage.py), with the situations from the 2026-12-13
evening runs.

User 21:24: "change up the quest script in general to be more natural ...
attacks when necessary and skips when necessary." 21:26: "That really comes
down to what the next goal is ... a level up or a quest? And how difficult
the enemies will be in the next area we want to reach."
"""

import os
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bot.area_levels import area_level                      # noqa: E402
from bot.engage import (FIGHT, SKIP, Closing, Group,        # noqa: E402
                        Situation, decide, group_units)

NS = types.SimpleNamespace


def grp(dist=40.0, classes=(1,), elites=0, **kw):
    ids = tuple(range(100, 100 + len(classes)))
    return Group(ids, tuple(classes), 0.0, 0.0, dist, elites, **kw)


def sit(**kw):
    base = dict(goal="quest", level=24, here_level=21, dest_level=21,
                teleport=True, element="fire")
    base.update(kw)
    return Situation(**base)


def test_area_levels_from_the_game_tables():
    assert area_level(76, 0) == 21          # Spider Forest
    assert area_level(114, 0) == 29         # Frozen River (Anya)
    assert area_level(121, 0) == 32         # Nihlathak's Temple
    assert area_level(131, 0) == 43         # Throne of Destruction
    assert area_level(109, 0) is None       # Harrogath, a town
    assert area_level(76, 2) == 79


def test_spider_forest_the_figurine_needs_a_unique():
    # 21:14 live: 0 kills in 43 s. A unique off the route is the goal.
    s = sit(need="elites")
    assert decide(grp(dist=35, elites=1), s)[0] == FIGHT
    a, why = decide(grp(dist=25), s)
    assert a == SKIP and "not needed" in why, why  # plain pack, near
    assert decide(grp(dist=35), s)[0] == SKIP      # ... or off the route


def test_in_the_way_or_by_the_goal_is_fought():
    assert decide(grp(on_route=True), sit())[0] == FIGHT
    assert decide(grp(near_goal=True), sit())[0] == FIGHT
    a, why = decide(grp(on_route=True, immune=True), sit())
    assert a == SKIP and "teleporting past" in why
    a, _ = decide(grp(on_route=True, immune=True), sit(teleport=False))
    assert a == FIGHT                               # no way past: fight


def test_pindleskin_at_the_temple_is_avoided_with_teleport():
    # 20:55 live: level 24 in Nihlathak's Temple (monster level 32),
    # Pindleskin's pack coming at him, out of mana
    s = sit(here_level=32, dest_level=36, mana_pct=10, mp_pots=0)
    a, why = decide(grp(dist=15, elites=1, classes=(440, 438, 438),
                        approaching=True), s)
    assert a == SKIP and "teleporting away" in why, why
    # on top of him: no running from that
    assert decide(grp(dist=5, elites=1, approaching=True), s)[0] == FIGHT


def test_chasers_are_fought_unless_immune():
    assert decide(grp(dist=15, approaching=True), sit())[0] == FIGHT
    a, why = decide(grp(dist=15, approaching=True, immune=True), sit())
    assert a == SKIP and "immune" in why


def test_low_mana_skips_optional_fights_only():
    s = sit(mana_pct=12, mp_pots=0, dest_level=27)
    a, why = decide(grp(dist=20), s)
    assert a == SKIP and "mana" in why
    assert decide(grp(dist=20, on_route=True), s)[0] == FIGHT


def test_appetite_follows_the_goal_and_the_next_area():
    # quest, the goal's area above him (City of the Damned 27 at 24):
    # experience on the way, near the route only
    s = sit(here_level=26, dest_level=27)
    a, why = decide(grp(dist=20), s)
    assert a == FIGHT and "on the way" in why
    assert decide(grp(dist=45), s)[0] == SKIP       # a detour
    # quest, the goal's area at or below him: move on
    assert decide(grp(dist=20), sit(here_level=21, dest_level=21))[0] == SKIP
    # levelling: experience is the point
    s = sit(goal="level", here_level=27, dest_level=27)
    assert decide(grp(dist=45), s)[0] == FIGHT
    # ...but not from monsters far below (little experience)
    a, why = decide(grp(dist=20), sit(goal="level", here_level=12))
    assert a == SKIP and "little experience" in why
    # the user's own farm area: always
    assert decide(grp(dist=45), sit(goal="farm", here_level=12))[0] == FIGHT


def test_an_elite_near_the_route_is_worth_its_loot():
    a, why = decide(grp(dist=20, elites=1), sit())
    assert a == FIGHT and "elite" in why
    # but not an elite pack well above him
    s = sit(here_level=28, dest_level=28)
    a, why = decide(grp(dist=20, elites=1), s)
    assert a == SKIP and "elite pack" in why


def test_baals_waves_are_the_goal():
    s = sit(goal="boss", here_level=43, dest_level=43,
            need_classes=frozenset({23, 62, 105, 381, 557, 558, 571}))
    assert decide(grp(dist=40, classes=(571, 571)), s)[0] == FIGHT


def test_groups_from_targets():
    t = [NS(unit_id=1, type_id=5, world=(10, 0)),
         NS(unit_id=2, type_id=5, world=(14, 0)),
         NS(unit_id=3, type_id=9, world=(60, 0))]
    gs = group_units(t, (0, 0), path=[(55, 2)], goal=None,
                     elite_of=lambda u: u == 3, immune_of=lambda u: u == 3,
                     closing={1: True})
    assert [g.ids for g in gs] == [(1, 2), (3,)]
    near, far = gs
    assert near.dist == 10 and near.approaching and not near.on_route
    assert far.on_route and far.elites == 1 and far.immune


def test_closing_in():
    c = Closing(window=2.0, step=3.0)
    assert c.update(0.0, {7: 30.0}) == {7: False}
    assert c.update(0.5, {7: 25.0}) == {7: True}     # 5 closer
    assert c.update(1.0, {7: 25.5, 8: 9.0}) == {7: True, 8: False}


def test_planner_levels_first_when_the_area_is_well_above():
    from bot.planner import CharProgress, Progression, next_objective
    prog = Progression()
    cp = CharProgress()
    for q in prog.quests:
        if q.act < 5:
            cp.mark_done(q.key)
            cp.mark_claimed(q.key)
    o = next_objective(24, prog, cp, priority="questing", quest_choice="anya",
                       area_gap=4)
    assert o.quest != "anya", o.describe()          # Frozen River is 29
    o = next_objective(26, prog, cp, priority="questing",
                       quest_choice="anya", area_gap=4)
    assert o.quest == "anya", o.describe()
    o = next_objective(24, prog, cp, priority="questing", quest_choice="anya")
    assert o.quest == "anya"                        # Classic: thresholds only


def _runner(targets, situation, path=()):
    from bot.quest_runner import QuestRunner
    r = QuestRunner.__new__(QuestRunner)
    r.cfg = NS(fight_policy="smart")
    r.engage_situation = lambda: situation
    tac = NS(_ignored={}, clock=lambda: 100.0, flags=lambda uid: 0,
             resist_penalty=lambda uid: 0.0)
    r.combat = NS(_targets=targets, tactics=tac)
    r.mem_nav = NS(r=NS(player=lambda: NS(x=0.0, y=0.0)),
                   last_path=list(path), last_goal=None)
    r._clock = lambda: 50.0
    return r, tac


def test_skipped_packs_are_left_alone_and_the_chosen_fought():
    near_route = NS(unit_id=1, type_id=5, world=(30, 0))
    off = NS(unit_id=2, type_id=5, world=(0, 60))
    r, tac = _runner([near_route, off], sit(), path=[(28, 1)])
    assert r._smart_fights()
    assert r._choose_fights() is True               # the one in the way
    assert 2 in tac._ignored and 1 not in tac._ignored
    assert tac._ignored[2] == 100.0 + r.SKIP_SEC


def test_nothing_worth_it_means_walk_on():
    off = NS(unit_id=3, type_id=5, world=(0, 60))
    r, tac = _runner([off], sit())
    assert r._choose_fights() is False
    assert 3 in tac._ignored


def test_classic_setting_keeps_the_old_behaviour():
    r, _t = _runner([], sit())
    r.cfg.fight_policy = "classic"
    assert not r._smart_fights()


if __name__ == "__main__":
    from tests._selfrun import run
    raise SystemExit(run(globals()))


def test_on_the_way_to_the_farm_area_only_what_is_in_the_way():
    """2026-12-18 21:57-22:08 ET: farming the Countess, the bot fought every
    pack in the Black Marsh ("farming here (your farm area)") and never went
    for the tower. On the way, only what is in the way, after us or needed."""
    s = sit(goal="transit", here_level=40, dest_level=42, level=45)
    a, why = decide(grp(dist=25), s)
    assert a == SKIP and "on the way to the farm area" in why
    assert decide(grp(dist=25, elites=1), s)[0] == SKIP
    assert decide(grp(dist=25, on_route=True), s)[0] == FIGHT
    assert decide(grp(dist=5), s)[0] == FIGHT                 # on top of us
    assert decide(grp(dist=40), sit(goal="farm", here_level=42))[0] == FIGHT


def test_the_farm_goal_is_only_the_farm_area_itself():
    from bot.fsm import BotEngine
    e = BotEngine.__new__(BotEngine)
    here = [6]                                                # Black Marsh
    e.mem_nav = NS(area=lambda: here[0], target_area=25)
    e.d2r = NS(player=lambda: NS(stats={12: 45}, x=0, y=0))
    e.objective = NS(kind="farm", area=25, quest=None)        # Countess lvl
    e.cfg = NS(priority="farming")
    e._difficulty_index = lambda: 1
    e.state_data = NS(hp_pct=100.0, mana_pct=100.0)
    e._belt_cache = (__import__("time").monotonic(), (6, 6))
    e.character = None
    e.combat = NS(tactics=NS(active_element="cold"))
    e._engage_need = lambda obj, area: ("", ())
    assert BotEngine._engage_situation(e).goal == "transit"
    here[0] = 25
    assert BotEngine._engage_situation(e).goal == "farm"
    e.cfg = NS(priority="levelling")
    assert BotEngine._engage_situation(e).goal == "level"
