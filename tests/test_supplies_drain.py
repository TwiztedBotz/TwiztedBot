"""Gold and potions drained by a stuck character, and ghost targets whose
life cannot be read (user, 2026-11-24: "still seeing some ghost enemies
being fired at, also ... we have stopped collecting HP, MP, and scrolls as
needed" -- 6000 gold went on mana potions in 20 minutes while the bot was
stuck in the Lost City: Teleport side-steps, then a potion at every 40%)."""

import os as _os  # noqa: E402
import sys as _sys  # noqa: E402
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))

import types

from bot.config import BotConfig


def monitor(threats):
    from bot.survival import SurvivalMonitor
    sm = SurvivalMonitor.__new__(SurvivalMonitor)
    sm.cfg = BotConfig()
    sm._suspended_until = 0.0
    sm.input = types.SimpleNamespace(user_control=False)
    sm.state = types.SimpleNamespace(hp_pct=100.0, mana_pct=20.0,
                                     merc_hp_pct=0.0, chickened=False)
    sm._safe_in_town = lambda fresh=False: False
    sm.is_player_dead = lambda: False
    sm.out_of_game = lambda: False
    sm.mem_in_game = lambda: True
    sm._dead_reads = sm._zero_reads = 0
    sm._last_pot = {"heal": 0.0, "rejuv": 0.0, "mana": 0.0, "merc": 0.0}
    sm._prev_mana = 20.0
    sm._age = lambda: ""
    drunk = []
    sm._drink = lambda kind, with_shift=False: drunk.append(kind) or True
    sm._drink_blocking_rejuv = lambda kind: False
    sm.threats_near = threats
    return sm, drunk


def test_no_mana_potion_out_of_a_fight():
    sm, drunk = monitor(lambda: False)
    sm._evaluate()
    assert drunk == []


def test_mana_potion_in_a_fight():
    sm, drunk = monitor(lambda: True)
    sm._evaluate()
    assert drunk == ["mana"]


def test_mana_potion_when_the_monsters_cannot_be_read():
    def broken():
        raise RuntimeError("no reader")
    sm, drunk = monitor(broken)
    sm._evaluate()
    assert drunk == ["mana"]
    sm, drunk = monitor(None)
    sm._evaluate()
    assert drunk == ["mana"]


def test_stuck_teleport_keeps_half_the_mana():
    from bot.memory.d2r import LEVEL, MANA, MAXMANA
    from bot.memory.d2r_nav import MemNavigator
    stats = {LEVEL: 19, MANA: 40, MAXMANA: 100}
    nav = MemNavigator.__new__(MemNavigator)
    nav.cfg = BotConfig()
    nav.r = types.SimpleNamespace(
        has_skill=lambda s: s == "teleport",
        player=lambda: types.SimpleNamespace(x=0.0, y=0.0,
                                             stats=dict(stats)))
    nav._area = 44
    nav.stuck = 2
    assert not nav._can_teleport(why="looking", dist=20.0)
    stats[MANA] = 60
    assert nav._can_teleport(why="looking", dist=20.0)
    stats[MANA] = 40
    assert not nav._can_teleport(why="looking", dist=20.0, force_wall=True)


def test_a_target_whose_life_cannot_be_read_is_dropped():
    from bot.memory.d2r_tactics import PHANTOM_BLIND_CASTS
    from tests.test_tactics import Map, T, make
    tac, _ = make(Map(), flags={9: 0x08})
    ghost = T(9, 68, 40, 20, life=-1)          # 08:02 a "unique" Sand Maggot
    real = T(1, 19, 30, 20, life=100)
    casts = 0
    for _ in range(30):
        c = tac.choose([ghost, real], (20, 20))
        if c.target.unit_id != 9:
            break
        if c.action == "cast":
            tac.note_cast(ghost)
            casts += 1
    assert casts == PHANTOM_BLIND_CASTS
    assert tac.ignored(9) and c.target.unit_id == 1



def test_loot_close_by_is_picked_up_on_the_way_to_an_objective():
    """2026-11-24 17:2x: out of mana in the Arcane Sanctuary with mana
    potions on the ground -- the loot step was skipped for the quest. User:
    "also loot is important": the pickit's wants within a radius."""
    import types
    from bot.quest_runner import QuestRunner
    r = QuestRunner.__new__(QuestRunner)
    r._skip_clearing_here = lambda *a: True
    r.stats = types.SimpleNamespace(items_picked=0)
    r.pickit = types.SimpleNamespace(items_picked=0)
    seen = {}

    def sweep(max_items=10, budget_sec=25.0, only=None, radius=None):
        seen.update(only=only, radius=radius)
        return 2
    r.mem_loot = types.SimpleNamespace(sweep=sweep)
    res = r._do_loot(types.SimpleNamespace(kind="loot"))
    assert seen == {"only": None, "radius": 30.0}
    assert "2 item(s) picked up" in res.detail and r.stats.items_picked == 2


def tp_monitor(fighting=True):
    from bot.config import BotConfig
    from bot.survival import SurvivalMonitor
    m = SurvivalMonitor.__new__(SurvivalMonitor)
    m.cfg = BotConfig()
    m._age = lambda: ""
    m._safe_in_town = lambda fresh=False: False
    m._fight_on = lambda: fighting
    m._empty_warned = {}
    m.calls = []
    m.tp_escape = lambda: m.calls.append(1) or True
    return m


def test_tp_chicken_between_the_two_thresholds():
    """User, 2026-11-26: a chicken that uses the town portal instead of
    exiting the game; Save & Exit stays the last resort."""
    m = tp_monitor()
    assert m._tp_chicken(60.0, 100.0) is False and not m.calls  # healthy
    assert m._tp_chicken(20.0, 100.0) is False and not m.calls  # exit's job
    assert m._tp_chicken(40.0, 100.0) is True and m.calls == [1]
    assert m._tp_chicken(40.0, 105.0) is False                  # cooldown
    m._safe_in_town = lambda fresh=False: True
    assert m._tp_chicken(40.0, 200.0) is False                  # in town


def test_tp_chicken_mana_first_then_merc_then_life():
    """User: 'primarily a mana chicken secondly a merc dead chicken and
    lastly a health chicken'."""
    m = tp_monitor()
    assert m._tp_reason(90.0, 10.0, 80.0) is None    # potions still in belt
    m._empty_warned["mana"] = True
    assert "mana" in m._tp_reason(90.0, 10.0, 80.0)
    m2 = tp_monitor()
    m2._tp_reason(90.0, 80.0, 70.0)                   # merc seen alive
    for _ in range(2):
        assert m2._tp_reason(90.0, 80.0, 0.0) is None  # not yet sure
    assert "merc" in m2._tp_reason(90.0, 80.0, 0.0)
    assert m2._tp_reason(90.0, 80.0, 0.0) is None     # once, until revived
    m3 = tp_monitor(fighting=False)
    m3._empty_warned["mana"] = True
    assert m3._tp_reason(90.0, 10.0, 80.0) is None    # no fight: town trip
    assert "HP" in m3._tp_reason(40.0, 80.0, 80.0)    # life: always

def test_fast_portal_out_clicks_the_new_portal_at_once():
    """User, 2026-11-26: 'cast to and click to right away to prevent death'."""
    import types
    import bot.fsm as F
    from bot.fsm import BotEngine
    e = BotEngine.__new__(BotEngine)
    e.cfg = types.SimpleNamespace(
        keys=types.SimpleNamespace(town_portal="f8"), player_center_x=960,
        player_center_y=500, screen_height=1080)
    state = {"cast": False, "town": False}
    events = []
    player = types.SimpleNamespace(x=100.0, y=100.0)
    old_portal = types.SimpleNamespace(cls=59, id=1, x=300.0, y=300.0)
    new_portal = types.SimpleNamespace(cls=59, id=2, x=102.0, y=100.0)
    e.d2r = types.SimpleNamespace(
        player=lambda: player,
        units=lambda t, with_stats=False: [old_portal] + (
            [new_portal] if state["cast"] else []),
        world_to_screen=lambda wx, wy, px, py: (960 + (wx - px) * 28.5,
                                                530 + (wy - py) * 14.25))
    e.mem_nav = types.SimpleNamespace(in_town=lambda: state["town"])

    def press(k):
        events.append(("key", k))

    def click(x, y, button="left"):
        events.append(("click", button))
        if button == "right":
            state["cast"] = True
        elif state["cast"]:
            state["town"] = True
    e.input = types.SimpleNamespace(press_key=press, click=click)
    real = F.time.sleep
    F.time.sleep = lambda s: None
    try:
        assert e._fast_portal_out() is True
    finally:
        F.time.sleep = real
    assert events == [("key", "f8"), ("click", "right"), ("click", "left")]


def portal_engine(monster_at=None, abort_after=None):
    """An engine for _fast_portal_out: a portal appears 2 world units east
    of the character after the cast; `monster_at` puts a hostile there."""
    import types
    from bot.fsm import BotEngine
    e = BotEngine.__new__(BotEngine)
    e.cfg = types.SimpleNamespace(
        keys=types.SimpleNamespace(town_portal="f8"), player_center_x=960,
        player_center_y=500, screen_height=1080)
    state = {"cast": False, "town": False}
    events = []
    player = types.SimpleNamespace(x=100.0, y=100.0)
    new_portal = types.SimpleNamespace(cls=59, id=2, x=102.0, y=100.0)
    mons = ([types.SimpleNamespace(x=monster_at[0], y=monster_at[1])]
            if monster_at else [])
    e.d2r = types.SimpleNamespace(
        player=lambda: player,
        units=lambda t, with_stats=False: [new_portal] if state["cast"] else [],
        hostiles=lambda max_dist=60.0: list(mons),
        world_to_screen=lambda wx, wy, px, py: (960 + (wx - px) * 28.5,
                                                530 + (wy - py) * 14.25))
    e.mem_nav = types.SimpleNamespace(in_town=lambda: state["town"],
                                      area=lambda: 74)
    e.mons = mons

    def click(x, y, button="left"):
        events.append(("click", button))
        if button == "right":
            state["cast"] = True
        elif state["cast"]:
            state["town"] = True
    e.input = types.SimpleNamespace(press_key=lambda k: events.append(
        ("key", k)), click=click)
    calls = {"n": 0}

    def abort():
        calls["n"] += 1
        if abort_after is not None and calls["n"] > abort_after:
            return "HP 20.0% < 28% -- the exit chicken takes over"
        return None
    return e, events, abort, calls


def no_sleep(fn):
    import bot.fsm as F
    real = F.time.sleep
    F.time.sleep = lambda s: None
    try:
        return fn()
    finally:
        F.time.sleep = real


def test_fast_portal_out_clicks_the_portal_even_with_a_monster_on_it():
    """User, 2026-12-14: "jump into the portal the moment it is opened. Not
    worth the risk of clearing the portal or anything". (Until then a
    covered portal was not clicked -- 2026-11-26, Duriel on the portal.)"""
    e, events, abort, calls = portal_engine(monster_at=(102.0, 100.0),
                                            abort_after=20)
    assert no_sleep(lambda: e._fast_portal_out(abort=abort)) is True
    assert events.count(("click", "left")) == 1


def test_the_portal_cast_waits_for_the_skill_swap():
    """Key then right-click with no gap casts the previous skill
    (InputController.cast_at): 'no portal appeared after the cast' 21 times
    in the logs to 2026-12-14."""
    import bot.fsm as F
    e, events, abort, _ = portal_engine()
    real = F.time.sleep

    def sleep(sec):
        events.append(("sleep", sec))
    F.time.sleep = sleep
    try:
        assert e._fast_portal_out(abort=abort) is True
    finally:
        F.time.sleep = real
    i = events.index(("key", "f8"))
    assert events[i + 1][0] == "sleep" and events[i + 1][1] >= 0.045
    assert events[i + 2] == ("click", "right")


def test_a_portal_that_does_not_take_the_character_is_clicked_again_fast():
    import types
    e, events, abort, _ = portal_engine()
    takes = {"n": 0}

    def click(x, y, button="left"):
        events.append(("click", button))
        if button == "right":
            e._cast = True
        else:
            takes["n"] += 1
    state = {"cast": False}
    e.input = types.SimpleNamespace(
        press_key=lambda k: events.append(("key", k)), click=click)
    new_portal = types.SimpleNamespace(cls=59, id=2, x=102.0, y=100.0)
    e.d2r.units = lambda t, with_stats=False: (
        [new_portal] if getattr(e, "_cast", False) else [])
    e.mem_nav.in_town = lambda: takes["n"] >= 3
    import bot.fsm as F
    real = F.time.sleep
    F.time.sleep = lambda s: None
    t0 = F.time.monotonic()
    try:
        assert e._fast_portal_out(abort=abort) is True
    finally:
        F.time.sleep = real
    assert events.count(("click", "left")) == 3
    assert F.time.monotonic() - t0 < 1.5        # 0.25 s apart, not 0.9


def test_fast_portal_out_clicks_once_the_monster_steps_off():
    e, events, abort, _ = portal_engine(monster_at=(102.0, 100.0))
    n = {"i": 0}
    real = e.d2r.hostiles

    def hostiles(max_dist=60.0):
        n["i"] += 1
        return real(max_dist) if n["i"] < 5 else []
    e.d2r.hostiles = hostiles
    assert no_sleep(lambda: e._fast_portal_out(abort=abort)) is True
    assert events.count(("click", "left")) == 1


def test_fast_portal_out_clicks_a_clear_part_of_the_portal():
    """A monster beside the portal's foot: the click goes higher up."""
    e, events, abort, _ = portal_engine(monster_at=(103.5, 101.5))
    assert no_sleep(lambda: e._fast_portal_out(abort=abort)) is True
    assert events.count(("click", "left")) == 1


def test_tp_escape_skips_the_tome_next_to_monsters():
    """The tome needs the inventory: seconds with no potion and no exit
    chicken. With monsters close it is not read."""
    import threading
    import types
    tome = []
    e, events, abort, _ = portal_engine(monster_at=(102.0, 100.0),
                                        abort_after=None)
    e.mem_town = types.SimpleNamespace(
        portal_to_town=lambda: tome.append(1) or True)
    e.input.begin_emergency = lambda: None
    e.input.priority_pending = threading.Event()
    e._fast_portal_out = lambda abort=None: False
    assert e._tp_escape(abort=abort) is False and not tome
    e.mons.clear()
    e.runner = None
    assert e._tp_escape(abort=abort) is True and tome == [1]
    # stopped by the abort check: no tome either
    tome.clear()
    assert e._tp_escape(abort=lambda: "the character died") is False
    assert not tome


def test_tp_chicken_hands_the_escape_a_life_check():
    import types
    m = tp_monitor()
    life = {"hp": 40.0}
    m.telemetry = types.SimpleNamespace(read_hp=lambda: life["hp"])
    m._drink = lambda kind, with_shift=False: False
    m._last_pot = {"heal": 0.0}
    seen = []

    def escape(abort=None):
        seen.append(abort())
        life["hp"] = 20.0
        seen.append(abort())
        life["hp"] = -1.0                    # loading: no verdict
        seen.append(abort())
        return False
    m.tp_escape = escape
    assert m._tp_chicken(40.0, 100.0) is False
    assert seen[0] is None and "exit chicken" in seen[1] and seen[2] is None
    m2 = tp_monitor()
    m2.is_player_dead = lambda: True
    m2.tp_escape = lambda abort: abort() == "the character died"
    assert m2._tp_chicken(40.0, 100.0) is True


def test_failed_tp_chicken_reads_life_again_before_the_exit_chicken():
    """A failed escape took seconds: rule 1 must see the life now, not the
    42.5% from the start of the tick."""
    import threading
    import types
    from bot.config import BotConfig
    from bot.survival import SurvivalMonitor, TelemetryState
    cfg = BotConfig()
    state = TelemetryState()
    state.hp_pct, state.mana_pct, state.merc_hp_pct = 42.5, 80.0, 80.0
    life = {"hp": 42.5}
    tel = types.SimpleNamespace(read_hp=lambda: life["hp"],
                                read_mana=lambda: 80.0,
                                read_merc=lambda: 80.0)
    inp = types.SimpleNamespace(begin_emergency=lambda: None,
                                priority_pending=threading.Event(),
                                emergency_abort=threading.Event())
    mon = SurvivalMonitor(cfg, inp, state, capture=None, telemetry=tel)
    chickens, drinks = [], []
    mon.trigger_chicken = chickens.append
    mon._drink = lambda kind, with_shift=False: drinks.append(kind) or True

    def escape(abort=None):
        life["hp"] = 20.0                    # Duriel hits during the escape
        return False
    mon.tp_escape = escape
    mon._evaluate()
    assert chickens and "20.0%" in chickens[0], chickens
    assert not drinks


def inventory_town(npc_menu=True, esc_menu_after_esc=False):
    from bot.memory.d2r_town import MemTown

    class Cfg:
        screen_width, screen_height = 1920, 1080

        class keys:
            inventory = "i"
    ui = {"inv": False, "npc_menu": npc_menu, "esc_menu": False}
    keys = []

    class Inp:
        def press_key(self, k, with_shift=False):
            keys.append(k)
            if k == "esc":
                if ui["npc_menu"]:
                    ui["npc_menu"] = False
                    ui["esc_menu"] = esc_menu_after_esc
                else:
                    ui["esc_menu"] = not ui["esc_menu"]
            elif k == "i" and not ui["npc_menu"] and not ui["esc_menu"]:
                ui["inv"] = True
    t = MemTown(Cfg(), reader=None, input_ctl=Inp(), capture=None,
                sleep=lambda s: None, log_path="/tmp/town_test.jsonl")
    t.panels = lambda: dict(ui, known=True)
    t.wait_until = lambda cond, timeout, step=0.05: bool(cond())
    t._wait_loaded = lambda timeout=5.0: None
    t._save_shot = lambda name: None
    t._focus = lambda: None
    return t, keys


def test_inventory_opens_with_an_npc_menu_up():
    """2026-11-26 run: three inventory failures with Cain's TALK/CANCEL
    menu up (npc_menu True) -- Space does not close it, Esc does."""
    t, keys = inventory_town()
    assert t.open_inventory() is True
    assert keys.index("esc") < len(keys) - 1 and keys[-1] == "i"
    # an Esc that lands on the game menu closes that too
    t, keys = inventory_town(esc_menu_after_esc=True)
    assert t.open_inventory() is True
    assert keys.count("esc") == 2
    # no menu up: no Esc (it would open the game menu)
    t, keys = inventory_town(npc_menu=False)
    assert t.open_inventory() is True and "esc" not in keys


if __name__ == "__main__":
    from tests._selfrun import run
    raise SystemExit(run(globals()))
