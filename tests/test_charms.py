"""
Charms (bot/charms.py): which ones earn their bag space (user, 2026-12-18:
"the bot needs to manage its own charms and inventory space also. it should
be able to know which charms are benificial or not").

The live bag of 2026-12-18 19:17 MT (Sparky, level 44, Blizzard Orb): a small
charm +1 strength, a small charm +2 strength, a large charm +7 lightning
resistance, 21 cells free.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bot import charms as C                                        # noqa: E402
from bot.gear import BuildProfile, plan_gear                       # noqa: E402
from bot.memory.d2r_items import Inventory, OwnedItem, code_to_cls  # noqa: E402

_ids = [1000]


def charm(code, stats=None, layered=None, q=4, x=0, y=0, identified=True):
    _ids[0] += 1
    return OwnedItem(addr=0, cls=code_to_cls(code), id=_ids[0], mode=0,
                     quality=q, flags=0x10 if identified else 0, body=0,
                     page=0, x=x, y=y, stats=dict(stats or {}),
                     layered=dict(layered or {}))


def sorc():
    # Blizzard, Frozen Orb, Glacial Spike, Ice Bolt, Ice Blast
    return BuildProfile(char_class="sorceress",
                        main_skills={59, 64, 55, 39, 45})


ALL_RES5 = {39: 5, 41: 5, 43: 5, 45: 5}


def test_level_requirements_from_the_affix_tables():
    assert C.level_req(charm("cm1", {7: 20})) == 39          # +20 life
    assert C.level_req(charm("cm1", {7: 12})) == 17
    assert C.level_req(charm("cm2", {41: 7})) == 1           # Sparky's
    assert C.level_req(charm("cm1", ALL_RES5)) == 25
    assert C.level_req(charm("cm3", layered={(188, 10): 1})) == 42
    assert C.level_req(charm("cm3", {7: 40}, {(188, 10): 1})) == 69
    assert C.level_req(charm("cm1", {127: 1}, q=7)) == 70     # Annihilus
    assert C.level_req(charm("cm3", {187: 300, 43: -80}, q=7)) == 75
    assert C.level_req(charm("cm3", {80: 30, 79: 100}, q=7)) == 62


def test_the_builds_own_tab_and_element_count_most():
    p = sorc()
    assert C.build_elements(p) == {"cold"}
    assert C.main_tabs(p) == {10}                             # Cold Skills
    cold = C.value(charm("cm3", layered={(188, 10): 1}), p)
    fire = C.value(charm("cm3", layered={(188, 8): 1}), p)
    nec = C.value(charm("cm3", layered={(188, 17): 1}), p)
    assert cold == C.W_MAIN_TAB and fire == C.W_OTHER_TAB and nec == 0
    assert C.value(charm("cm1", {19: 36}), p) < 1.0           # +36 AR
    assert C.describe(charm("cm3", {7: 40}, {(188, 10): 1})) == \
        "+40 life, +1 Cold Skills"
    assert C.describe(charm("cm1", ALL_RES5)) == "+5 all res"


def test_sparkys_bag_keeps_its_weak_charms_while_there_is_room():
    p = sorc()
    bag = [charm("cm1", {0: 1}), charm("cm1", {0: 2}), charm("cm2", {41: 7})]
    vs = C.plan_charms(bag, p, 44, free_after=21)
    assert [v.action for v in vs] == ["bag"] * 3, [v.reason for v in vs]
    assert all(v.kind == "weak" for v in vs)
    # a full bag: the worst per cell goes first, only as many as needed
    vs = {v.item.id: v for v in C.plan_charms(bag, p, 44, free_after=12)}
    assert vs[bag[0].id].action == "throw"                    # +1 str, 1.0
    assert vs[bag[1].id].action == "throw"                    # +2 str, 2.0
    assert vs[bag[2].id].action == "bag"                      # 2.1 per cell


def test_strong_charms_fill_the_charm_cells_best_first():
    p = sorc()
    life = [charm("cm1", {7: 20}) for _ in range(5)]
    mf = charm("cm1", {80: 7})
    skiller = charm("cm3", {7: 30}, {(188, 10): 1})
    ar = charm("cm1", {19: 30})
    rules = C.CharmRules(cells=8)
    vs = {v.item.id: v for v in C.plan_charms(life + [mf, skiller, ar], p,
                                              60, free_after=5, rules=rules)}
    assert vs[skiller.id].action == "bag"                     # 30 per cell
    assert all(vs[c.id].action == "bag" for c in life)        # 20 per cell
    assert vs[mf.id].action == "stash", vs[mf.id].reason      # no cells left
    assert vs[ar.id].action == "throw" and vs[ar.id].kind == "worthless"


def test_too_high_a_level_stashes_or_sells():
    p = sorc()
    life = charm("cm2", {7: 35})                              # needs 66
    ar = charm("cm1", {19: 30})                               # needs 49
    vs = {v.item.id: v for v in C.plan_charms([life, ar], p, 44, 20)}
    assert vs[life.id].action == "stash" and vs[life.id].kind == "later"
    assert vs[ar.id].action == "throw"
    assert "needs level 66" in vs[life.id].reason


def test_uniques_are_never_sold():
    p = sorc()
    gheed = charm("cm3", {80: 35, 79: 120, 87: 12}, q=7)
    cold = charm("cm3", {187: 300, 43: -80}, q=7)
    fire = charm("cm3", {189: 300, 39: -80}, q=7)
    at44 = {v.item.id: v for v in C.plan_charms([gheed, cold, fire], p, 44,
                                                20)}
    assert {v.action for v in at44.values()} == {"stash"}
    at80 = {v.item.id: v for v in C.plan_charms([gheed, cold, fire], p, 80,
                                                20)}
    assert at80[gheed.id].action == "bag"
    assert at80[cold.id].action == "bag"      # breaks cold immunity: worth it
    assert at80[fire.id].action == "stash"    # not this build's element


def test_plan_gear_sells_a_worthless_charm_and_identifies_a_keeper():
    p = sorc()
    keeper = charm("cm1", {7: 20}, identified=False, x=0, y=0)
    junk = charm("cm1", {19: 20}, x=1, y=0)
    inv = Inventory(items=[keeper, junk], level=44, strength=60,
                    dexterity=30, gold=5000)
    plan = plan_gear(inv, p, where="town")
    assert any(d.item.id == keeper.id for d in plan.keep)
    assert any(d.item.id == keeper.id for d in plan.identify)
    assert any(d.item.id == junk.id for d in plan.sell)
    assert all("charm (" in d.reason for d in plan.keep + plan.sell)
