"""Mercenary management: what it can wear, upgrades from the bag, equipping
through the merc panel, resurrecting at Kashya."""
import os
import sys
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bot import merc as M                                    # noqa: E402
from bot.memory import d2r_town                               # noqa: E402
from bot.memory.d2r_items import OwnedItem, code_to_cls      # noqa: E402
from bot.memory.d2r_town import TownReport                   # noqa: E402
from tests.test_town import SimGame, make_town               # noqa: E402

_ORIG = (d2r_town.merc_items, d2r_town.find_menu)


def teardown_function(_fn=None):
    """Undo the module patches below (pytest calls this after each test)."""
    d2r_town.merc_items, d2r_town.find_menu = _ORIG

ROGUE = M.MercStatus(present=True, cls=271, level=6, life=72, maxlife=72,
                     strength=38, dexterity=51)


def item(code, iid=1, quality=2, stats=None, mode=0, body=0, ident=True):
    return OwnedItem(addr=0, cls=code_to_cls(code), id=iid, mode=mode,
                     quality=quality, flags=0x10 if ident else 0, body=body,
                     page=0 if mode == 0 else 0xFF, x=0, y=0,
                     stats=dict(stats or {}))


def test_what_a_rogue_can_wear():
    assert M.slot_for(item("sbw"), 271) == "right_hand"     # short bow
    assert M.slot_for(item("hxb"), 271) is None             # crossbow
    assert M.slot_for(item("cap"), 271) == "head"
    assert M.slot_for(item("qui"), 271) == "torso"
    assert M.slot_for(item("buc"), 271) is None             # no shield
    assert M.slot_for(item("am1"), 271) is None             # amazon only
    assert M.slot_for(item("ssd"), 359) == "right_hand"     # Iron Wolf
    assert M.slot_for(item("buc"), 359) == "left_hand"
    assert M.slot_for(item("spr"), 338) == "right_hand"     # Desert Guard
    assert M.can_wear(item("lbw"), ROGUE)                   # 22 str 19 dex
    weak = M.MercStatus(present=True, cls=271, level=6, strength=10,
                        dexterity=10)
    assert not M.can_wear(item("lbw"), weak)


def test_upgrades_pick_the_best_per_slot():
    bag = [item("sbw", 1), item("lbw", 2), item("cap", 3, stats={31: 4}),
           item("qui", 4, stats={31: 9}), item("buc", 5),
           item("hlm", 6, stats={31: 20})]               # 26 str: too weak?
    ups = {u.slot: u.item.info.code for u in M.upgrades(bag, [], ROGUE)}
    assert ups["right_hand"] == "lbw"                      # long bow
    assert ups["torso"] == "qui"
    assert ups["head"] == "hlm"                            # 38 str >= 26
    worn = [item("qui", 9, stats={31: 30}, mode=1, body=3)]
    ups = {u.slot for u in M.upgrades(bag, worn, ROGUE)}
    assert "torso" not in ups                              # already better
    assert M.upgrades(bag, [], M.MercStatus()) == []       # no merc
    dead = M.MercStatus(present=True, dead=True, cls=271)
    assert M.upgrades(bag, [], dead) == []


def test_status_from_unit():
    # life is out of 128 in memory (bot/merc.py LIFE_SCALE): a full level 6
    # Rogue with 72 life reads 128 / 72, shown as 72/72
    unit = SimpleNamespace(cls=271, dead=False, stats={
        6: 128, 7: 72, 12: 6, 0: 38, 2: 51, 31: 51, 39: 6, 41: 6, 43: 6,
        45: 6})
    st = M.status_from(unit, [item("lbw", 7, mode=1, body=4)])
    assert st.kind == "Rogue" and st.level == 6 and st.life_pct == 100
    assert (st.life, st.maxlife) == (72, 72)
    assert st.resists == (6, 6, 6, 6)
    assert "right_hand" in st.gear
    assert "Rogue level 6" in st.summary()


# ---- equipping through the merc panel (SimGame) --------------------------

def merc_town(game):
    game.merc_open = False
    game.merc_gear = {}
    t = make_town(game)
    orig_click = game.click

    def click(x, y, button, mods):
        for slot, (sx, sy) in M.SLOT_XY.items():
            if abs(x - sx) < 40 and abs(y - sy) < 60 and game.merc_open \
                    and game.held is not None and button == "left":
                new, old = game.held, game.merc_gear.get(slot)
                new.mode, new.body = 1, {"head": 1, "torso": 3,
                                         "right_hand": 4,
                                         "left_hand": 5}[slot]
                game.merc_gear[slot] = new
                game.held = old
                if old is not None:
                    old.mode = 4
                return
        orig_click(x, y, button, mods)
    game.click = click
    t.input.g = game
    t.merc_panel_open = lambda: game.merc_open
    orig_press = t.input.press_key

    def press(k, with_shift=False):
        if k == "o":
            game.merc_open = not game.merc_open
        elif k == "space":
            game.merc_open = False
        orig_press(k, with_shift)
    t.input.press_key = press
    d2r_town.merc_items = lambda r: list(game.merc_gear.values())
    t.merc_status = lambda: M.MercStatus(
        present=True, cls=271, level=6, strength=38, dexterity=51,
        gear={k: v.describe() for k, v in game.merc_gear.items()})
    return t


def test_equip_a_bow_on_the_rogue_and_keep_the_old_one():
    g = SimGame()
    old_bow = g.add("sbw", x=0, y=0)
    t = merc_town(g)
    rep = TownReport()
    up = M.upgrades([old_bow], [], t.merc_status())[0]
    assert t.equip_merc(up, rep), rep.failed
    assert g.merc_gear["right_hand"] is old_bow and old_bow not in g.items
    better = g.add("lbw", x=2, y=0)
    worn = list(g.merc_gear.values())
    up = M.upgrades([better], worn, t.merc_status())[0]
    assert t.equip_merc(up, rep), rep.failed
    assert g.merc_gear["right_hand"] is better
    assert old_bow in g.items and old_bow.location == "bag"   # put back
    assert g.held is None and not g.dropped
    assert not g.merc_open                                     # closed


def test_town_run_gives_the_merc_bag_items_before_selling():
    g = SimGame()
    g.gold = 900
    g.add("ibk", x=8, y=0, stats={70: 10})
    g.add("tbk", x=9, y=0, stats={70: 10})
    g.add("cap", mode=1, body=1, x=1, stats={31: 3, 72: 10, 73: 10})
    g.add("lea", mode=1, body=3, x=3, stats={31: 14, 72: 24, 73: 24})
    qui = g.add("qui", x=0, y=0, stats={31: 9, 72: 20, 73: 20})
    t = merc_town(g)
    rep = t.run()
    print("done:", rep.done, "failed:", rep.failed)
    assert g.merc_gear.get("torso") is qui, rep.done
    assert any("merc wears" in d for d in rep.done)


def test_resurrect_tries_menu_lines_until_the_merc_is_back():
    g = SimGame()
    t = make_town(g)
    alive = {"v": False}
    clicked = []
    t.nav = SimpleNamespace(area=lambda: 1)
    t.walk_to = lambda *a, **k: True
    t._nearest = lambda *a: (SimpleNamespace(x=10, y=10),
                             SimpleNamespace(x=10, y=12))
    t.r = SimpleNamespace(world_to_screen=lambda *a: (900, 500))
    t._grab = lambda: "img"
    t._save_shot = lambda name: None
    t._gold = lambda: 5000 if not alive["v"] else 4600
    lines = [300, 330, 360, 390, 420]      # name, Talk, Hire, Resurrect, Cancel
    d2r_town.find_menu = lambda img, near=None: ((800, 280, 200, 160), lines)

    def click(x, y, button="left"):
        clicked.append(y)
        if y == 390:
            alive["v"] = True
    t.input.click = click
    t.merc_status = lambda: M.MercStatus(present=alive["v"], cls=271)
    rep = TownReport()
    assert t.revive_merc(rep), rep.failed
    # bottom-up (2026-12-14): the line above Cancel first -- top-down
    # clicked Tyrael's "Travel to Harrogath" before Resurrect
    assert 390 in clicked and 360 not in clicked and 420 not in clicked, \
        clicked
    assert any("resurrected" in d for d in rep.done)


def test_engine_knows_when_the_merc_is_missing():
    from bot.fsm import BotEngine
    from bot.planner import CharProgress
    cp = CharProgress()
    eng = SimpleNamespace(_progress=lambda: cp, _merc_cache=None,
                          _merc_alive_at=None, _progress_path="/tmp/p.json")
    state = {"st": M.MercStatus(present=True, cls=271, level=6)}
    eng.mem_town = SimpleNamespace(merc_status=lambda: state["st"])
    eng.merc_status = lambda max_age=3.0: BotEngine.merc_status(eng, max_age)
    # Revives are now also gated on gold (BotEngine._can_afford_merc_revive);
    # this test is about presence, so the character can afford it.
    eng._can_afford_merc_revive = lambda: True
    cp.save = lambda path: None
    assert BotEngine._merc_needed(eng) is False
    assert cp.merc == {"cls": 271}                     # remembered
    state["st"] = M.MercStatus(present=False)
    assert BotEngine._merc_needed(eng) is True         # in town: revive
    import time as _t
    eng._merc_alive_at = _t.monotonic() - 6
    assert BotEngine._merc_dead(eng) is True           # field: 5 s gone


def test_bow_is_kept_for_the_merc_not_dropped_or_sold():
    """17:49 live: a Hunter's Bow for the bow-less Rogue was on the drop
    list. It is kept, and the field tidy-up puts it on the merc."""
    g = SimGame()
    g.gold = 9000                                   # rich: junk is dropped
    g.add("cap", mode=1, body=1, x=1, stats={31: 3, 72: 10, 73: 10})
    g.add("sst", mode=1, body=4, x=4, stats={23: 1, 24: 5, 72: 20, 73: 20})
    bow = g.add("hbw", x=0, y=0, stats={23: 2, 24: 6, 72: 30, 73: 30})
    t = merc_town(g)
    t._merc_view = lambda max_age=2.0: (t.merc_status(),
                                        list(g.merc_gear.values()))
    _, plan, _ = t.plan("field")
    assert bow.id not in [d.item.id for d in plan.drop + plan.sell]
    assert any(d.item.id == bow.id and "mercenary" in d.reason
               for d in plan.keep)
    assert t.merc_ready()
    rep = t.field_tidy()
    print("done:", rep.done, "failed:", rep.failed)
    assert g.merc_gear.get("right_hand") is bow
    assert not g.dropped


def test_loot_picks_up_what_the_merc_can_use():
    from bot.memory.d2r_loot import GroundItem, MemLoot
    loot = MemLoot.__new__(MemLoot)
    loot.extra_rule = None
    item = GroundItem(addr=0, cls=code_to_cls("sbw"), id=5, x=0, y=0,
                      quality=2, flags=0x10, stats={23: 1, 24: 4})
    assert loot._extra(item) is None
    g = SimGame()
    t = merc_town(g)
    t._merc_view = lambda max_age=2.0: (t.merc_status(), [])
    loot.extra_rule = lambda gi: ("for the mercenary" if
                                  t.merc_upgrade_for(M.ground_view(gi))
                                  else None)
    assert loot._extra(item) == "for the mercenary"


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            teardown_function()
            print("ok", name)
