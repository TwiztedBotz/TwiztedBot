"""
The night of 2026-12-18/19 (log times MT):

* 00:22-00:35: the personal stash tab had 1 free cell of 100. A 2x4
  superior Halberd and a 2x2 Helm (runeword bases) failed to stash 14 town
  trips in a row, the bag stayed at 2 free cells, and the Countess was
  skipped every run ("not ready -- no room for the drop"). The shared tabs
  had 37 and 39 free cells, and already held two 4-socket polearms.
* 00:35: after a rejoin countdown the control panel was the active window.
  Save & Exit failed three times, and ensure_game_focus clicked "the
  character" -- on the panel -- so for 25 minutes every key went to the
  panel ("D2R is not the active window ('TWIZTED BOT ...') -- clicking it
  first", 204 times).
"""

import os
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bot import input_controller as IC                             # noqa: E402
from bot.config import BotConfig                                   # noqa: E402
from bot.gear import BuildProfile, plan_gear                       # noqa: E402
from bot.memory import d2r_town as T                               # noqa: E402
from bot.memory.d2r_items import Inventory, OwnedItem, code_to_cls  # noqa: E402

_ids = [9000]


def item(code, stats=None, q=2, flags=0x800810, page=0, x=0, y=0):
    _ids[0] += 1
    return OwnedItem(addr=_ids[0], cls=code_to_cls(code), id=_ids[0], mode=0,
                     quality=q, flags=flags, body=0, page=page, x=x, y=y,
                     stats=dict(stats or {}), layered={})


def sorc():
    return BuildProfile(char_class="sorceress", main_skills={59, 64, 55})


# ---- spare runeword bases: the shared tabs count too -------------------------

def test_bases_in_the_shared_tabs_count():
    hal = item("hal", {194: 4, 23: 12, 24: 48}, q=3)
    inv = Inventory(items=[hal, item("wsc", {194: 4}, page=4)], level=47,
                    strength=53, dexterity=25, gold=150000)
    alone = plan_gear(inv, sorc(), where="town")
    assert [d.item.id for d in alone.stash] == [hal.id]       # 2nd of its kind
    shared = [item("hal", {194: 4}, q=3, page=4),
              item("9pa", {194: 4}, page=4)]
    counted = plan_gear(inv, sorc(), where="town", stash_known=shared)
    assert hal.id not in [d.item.id for d in counted.stash]
    assert hal.id in [d.item.id for d in counted.sell]


def test_a_finished_runeword_is_not_a_spare_base():
    hlm = item("hlm", {194: 2})
    lore = item("xlm", {194: 2, 127: 1}, flags=0x4800811, page=4)
    other = item("xlm", {194: 2}, page=4)
    worn = item("bhm", {31: 50, 7: 8, 39: 7, 45: 17, 99: 10}, q=6,
                flags=0x800010)
    worn.mode, worn.body, worn.page = 1, 1, 0xFF          # on her head
    inv = Inventory(items=[hlm, lore, other, worn], level=47, strength=53,
                    dexterity=25, gold=150000)
    plan = plan_gear(inv, sorc(), where="town")
    # Lore does not count: one spare 2-socket helm stashed, so hlm is the 2nd
    assert hlm.id in [d.item.id for d in plan.stash]
    lore2 = item("xlm", {194: 2, 127: 1}, flags=0x4800811, page=4)
    inv.items.append(lore2)
    plan = plan_gear(inv, sorc(), where="town")
    assert hlm.id in [d.item.id for d in plan.stash]      # still the 2nd


# ---- the stash: a full tab falls back to the shared tab ----------------------

def _town(full_tabs, items):
    t = T.MemTown.__new__(T.MemTown)
    t.k = 1.0
    t.r = None
    t.nav = types.SimpleNamespace(_game=11)
    state = {"tab": "personal", "held": [], "clicks": []}

    def click(x, y, button="left"):
        state["clicks"].append((x, y, tuple(state["held"])))
        for name, pt in T.STASH_TABS.items():
            if (x, y) == pt:
                state["tab"] = name
                return
        if "ctrl" in state["held"] and state["tab"] not in full_tabs:
            for it in items:
                w, h = it.size
                if (x, y) == T.grid_point(T.BAG_GRID, it.x, it.y, w, h, 1.0):
                    it.page = 4
    t.input = types.SimpleNamespace(
        click=click, hold_key=state["held"].append,
        release_key=state["held"].remove)
    t.sleep = lambda s: None
    t.interrupted = lambda: False
    t.inv = lambda: Inventory(items=list(items), level=47)
    t.cursor_item = lambda: None
    t.log = lambda *a, **k: None
    t._save_shot = lambda *a, **k: None
    t._clear_cursor = lambda *a, **k: True
    return t, state


def _rep():
    oks, fails = [], []
    return types.SimpleNamespace(ok=oks.append, fail=fails.append), oks, fails


def test_a_full_personal_tab_falls_back_to_the_shared_tab():
    hal = item("hal", {194: 4}, q=3, x=4, y=0)
    t, state = _town({"personal"}, [hal])
    rep, oks, fails = _rep()
    d = types.SimpleNamespace(item=hal, reason="4-socket base for a runeword")
    assert T.MemTown.stash(t, d, rep) is True, fails
    assert state["tab"] == "shared" and hal.page == 4
    assert oks and not fails


def test_no_room_anywhere_sells_a_spare_base_and_keeps_the_rest():
    hal = item("hal", {194: 4}, q=3, x=4, y=0)
    t, state = _town({"personal", "shared"}, [hal])
    rep, oks, fails = _rep()
    d = types.SimpleNamespace(item=hal, reason="4-socket base for a runeword")
    assert T.MemTown.stash(t, d, rep) is False
    assert hal.id in t._stash_failed_now()
    # plan(): the failed base is sold next, not stashed again
    t.prof = sorc()
    t.hands_off = False
    t.failed_equips = set()
    t.failed_merc = set()
    t.columns = ["hp", "hp", "mp", "mp"]
    t._merc_view = lambda: (types.SimpleNamespace(present=False, dead=False),
                            [])
    t.inv = lambda: Inventory(items=[hal], level=47, strength=53,
                              dexterity=25, gold=150000)
    _inv, plan, _need = T.MemTown.plan(t, "town")
    assert hal.id not in [x.item.id for x in plan.stash]
    assert hal.id in [x.item.id for x in plan.sell]
    # a unique that will not fit stays in the bag, never sold
    uni = item("9cl", {}, q=7, flags=0x800010, x=0, y=0)
    t._stash_failed_now().add(uni.id)
    t.inv = lambda: Inventory(items=[uni], level=1, strength=0,
                              dexterity=0, gold=150000)   # cannot wear it
    _inv, plan, _need = T.MemTown.plan(t, "town")
    assert uni.id in [x.item.id for x in plan.keep]
    assert uni.id not in [x.item.id for x in plan.sell + plan.stash]


def test_stash_failures_are_forgotten_in_a_new_game():
    t, _state = _town(set(), [])
    t._stash_failed_now().add(1)
    t.nav._game = 12
    assert t._stash_failed_now() == set()


# ---- focus: bring D2R to the front, never click the panel --------------------

def test_focus_is_taken_back_without_a_click():
    cfg = BotConfig()
    cfg.dry_run = False
    inp = IC.InputController(cfg)
    clicks = []
    inp.click = lambda x, y, button="left": clicks.append((x, y))
    focused = [False]
    inp.game_focused = lambda: focused[0]
    real_act, real_title = IC.activate_game_window, IC.foreground_title

    def activate():
        focused[0] = True
        return True
    IC.activate_game_window = activate
    IC.foreground_title = lambda: "TWIZTED BOT  —  D2R Autonomous Agent"
    try:
        assert inp.ensure_game_focus(960, 540) is True
        assert clicks == []                      # the panel is not clicked
        # when Windows refuses, the old click is still the fallback
        focused[0] = False
        IC.activate_game_window = lambda: False
        inp.ensure_game_focus(960, 540)
        assert clicks == [(960, 540)]
    finally:
        IC.activate_game_window = real_act
        IC.foreground_title = real_title


def test_activate_game_window_is_safe_off_windows():
    assert IC.activate_game_window() in (False, True)


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
