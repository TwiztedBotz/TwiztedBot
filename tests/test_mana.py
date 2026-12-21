"""
Mana: the cheap one-target spell.

2026-12-13, Sparky (Fire Ball 9, 83 mana, Warmth 1): 699 Fire Ball casts
(9 mana each) and 214 mana potions since the morning, a median of one cast
per monster; regeneration is about 0.9 mana a second; the belt holds four
mana potions. Fire Bolt costs 2.5 at any level. Now Fire Bolt goes on its
own key and is cast at lone or nearly dead monsters while mana is not
full, and at everything but elites when mana is low.
"""

import os
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bot.combat import SorceressCombat                      # noqa: E402
from bot.skill_keys import plan_roles                       # noqa: E402

NS = types.SimpleNamespace


def combat(mana_pct, ready=True, targets=(), secondary=False):
    c = SorceressCombat.__new__(SorceressCombat)
    c.cfg = NS(keys=NS(single_target="f7"))
    c.engage = NS(using_secondary=secondary)
    c.cheap_ready = lambda: ready
    c.mana_pct_now = lambda: mana_pct
    c._targets = list(targets)
    return c


def tgt(uid, x, y, life_pct=100.0):
    return NS(unit_id=uid, world=(x, y), life_pct=life_pct)


NORMAL, ELITE = NS(tier=1), NS(tier=2)


def test_fire_bolt_gets_its_own_key_for_a_fire_ball_build():
    prof = NS(attack=47, secondary=None, curses=(), buffs=(40,))
    roles = plan_roles([36, 37, 39, 40, 42, 43, 45, 47, 54, 55],
                       profile=prof).roles
    assert roles["primary_aoe"] == 47 and roles["single_target"] == 36
    # not learned: no role
    roles = plan_roles([47, 54], profile=prof).roles
    assert "single_target" not in roles


def test_a_lone_monster_gets_fire_bolt_once_mana_is_not_full():
    lone = tgt(1, 0, 0)
    far = tgt(2, 40, 0)
    c = combat(60, targets=[lone, far])
    key, why = c._cheap_cast(lone, NORMAL)
    assert key == "f7" and "alone" in why
    # full mana: Fire Ball for speed
    assert combat(90, targets=[lone, far])._cheap_cast(lone, NORMAL) is None


def test_a_pack_keeps_fire_ball():
    a, b = tgt(1, 0, 0), tgt(2, 3, 2)
    assert combat(60, targets=[a, b])._cheap_cast(a, NORMAL) is None


def test_nearly_dead_or_low_mana_gets_the_cheap_spell():
    a, b = tgt(1, 0, 0, life_pct=20), tgt(2, 3, 2)
    assert combat(90, targets=[a, b])._cheap_cast(a, NORMAL)[0] == "f7"
    a.life_pct = 100
    key, why = combat(25, targets=[a, b])._cheap_cast(a, NORMAL)
    assert key == "f7" and "save mana" in why


def test_elites_keep_the_main_spell_until_mana_is_very_low():
    e = tgt(1, 0, 0, life_pct=10)
    assert combat(25, targets=[e])._cheap_cast(e, ELITE) is None
    assert combat(15, targets=[e])._cheap_cast(e, ELITE)[0] == "f7"


def test_not_bound_or_on_the_off_element_no_cheap_spell():
    a = tgt(1, 0, 0)
    assert combat(10, ready=False, targets=[a])._cheap_cast(a, NORMAL) is None
    assert combat(10, secondary=True, targets=[a])._cheap_cast(
        a, NORMAL) is None


def test_blizzard_orb_casts_frozen_orb_as_the_single_target_spell():
    """2026-12-20: "single target skill should be orb" -- the Orb is on
    the secondary key (F2), not a separate F7 Ice Bolt."""
    c = combat(60, targets=[tgt(1, 0, 0), tgt(2, 40, 0)])
    c.cfg.keys = NS(secondary_aoe="f2", single_target="f7")
    c.character = NS(attack=59, secondary=64)
    key, why = c._cheap_cast(c._targets[0], NORMAL)
    assert key == "f2" and "single-target spell" in why, (key, why)
    assert c.single_target_ready({"secondary_aoe": 64}) is True
    assert c.single_target_ready({"single_target": 39}) is False
    # a Fire Ball build without a second attack keeps Fire Bolt on F7
    c.character = NS(attack=47, secondary=None)
    assert c._single_target_key() == "f7"
    assert c.single_target_ready({"single_target": 36}) is True


if __name__ == "__main__":
    from tests._selfrun import run
    raise SystemExit(run(globals()))
