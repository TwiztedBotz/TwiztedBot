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


# ---- charms in the personal stash (user, 2026-12-18: "Add it") ------------

def test_a_stashed_charm_comes_out_once_its_level_has_come():
    p = sorc()
    life = charm("cm2", {7: 35})                          # needs level 66
    assert C.plan_charms([], p, 60, 20, stashed=[life]) == []
    vs = C.plan_charms([], p, 66, 20, stashed=[life])
    assert [(v.item.id, v.action) for v in vs] == [(life.id, "withdraw")]


def test_a_better_stashed_charm_swaps_with_one_in_the_bag():
    p = sorc()
    bag = [charm("cm1", {7: 12}) for _ in range(4)]       # 12 per cell
    best = charm("cm1", {7: 20, 9: 17})                   # 33.6 per cell
    rules = C.CharmRules(cells=4)
    vs = {v.item.id: v for v in C.plan_charms(bag, p, 44, 20, rules,
                                              stashed=[best])}
    assert vs[best.id].action == "withdraw"
    assert sorted(v.action for k, v in vs.items() if k != best.id) == \
        ["bag", "bag", "bag", "stash"]


def test_no_room_leaves_it_in_the_stash_unless_weak_charms_can_go():
    p = sorc()
    best = charm("cm3", {7: 30}, {(188, 10): 1})          # 30 per cell
    # 12 cells free after town, 14 wanted: no room, nothing weak to sell
    assert C.plan_charms([], p, 60, 12, stashed=[best]) == []
    # with a weak charm in the bag that can be sold for the room
    weak = [charm("cm2", {41: 7}) for _ in range(3)]      # 2.1 per cell
    vs = {v.item.id: v for v in C.plan_charms(weak, p, 60, 15,
                                              stashed=[best])}
    assert vs[best.id].action == "withdraw"
    thrown = [v for v in vs.values() if v.action == "throw"]
    assert sum(v.cells for v in thrown) == 2              # 15 - 3 + 2 = 14


def test_weak_or_worthless_charms_stay_in_the_stash():
    p = sorc()
    weak = charm("cm1", {0: 2})
    ar = charm("cm1", {19: 30})
    assert C.plan_charms([], p, 60, 30, stashed=[weak, ar]) == []


def test_plan_gear_withdraws_in_town_only():
    p = sorc()
    best = charm("cm1", {7: 20})
    best.page = 4                                          # personal stash
    inv = Inventory(items=[best], level=44, strength=60, dexterity=30,
                    gold=5000)
    town = plan_gear(inv, p, where="town")
    assert [d.item.id for d in town.withdraw] == [best.id]
    assert town.needs_town
    field = plan_gear(inv, p, where="field")
    assert field.withdraw == []


def test_memtown_withdraw_ctrl_clicks_the_stash_cell():
    import types
    from bot.memory import d2r_town as T
    best = charm("cm1", {7: 20}, x=3, y=2)
    best.page = 4
    bag_free_inv = Inventory(items=[best], level=44, gold=5000)
    t = T.MemTown.__new__(T.MemTown)
    t.k = 1.0
    t.nav = types.SimpleNamespace(_game=7)
    clicks, held = [], []

    def click(x, y, button="left"):
        clicks.append((x, y, tuple(held)))
        cell = T.grid_point(T.STASH_GRID, 3, 2, 1, 1, 1.0)
        if (x, y) == cell and "ctrl" in held:
            best.page = 0                      # the game moves it to the bag
            best.x, best.y = 0, 0
    t.input = types.SimpleNamespace(
        click=click, hold_key=lambda k: held.append(k),
        release_key=lambda k: held.remove(k))
    t.sleep = lambda s: None
    t.interrupted = lambda: False
    t.inv = lambda: bag_free_inv
    t.cursor_item = lambda: None
    t.log = lambda *a, **k: None
    t._save_shot = lambda *a, **k: None
    t._clear_cursor = lambda *a, **k: True
    rep = types.SimpleNamespace(ok=lambda m: oks.append(m),
                                fail=lambda m: fails.append(m))
    oks, fails = [], []
    d = types.SimpleNamespace(item=best, reason="test")
    assert T.MemTown.withdraw(t, d, rep) is True, fails
    tab = T.STASH_TABS["personal"]
    assert clicks[0][:2] == tab                          # the personal tab
    assert clicks[1][2] == ("ctrl",)                     # Ctrl + click
    assert oks and not fails
    # one that will not come out is not tried again this game
    stuck = charm("cm1", {7: 20}, x=5, y=5)
    stuck.page = 4
    bag_free_inv.items.append(stuck)
    d2 = types.SimpleNamespace(item=stuck, reason="test")
    assert T.MemTown.withdraw(t, d2, rep) is False
    assert stuck.id in t._withdraw_failed_now()
