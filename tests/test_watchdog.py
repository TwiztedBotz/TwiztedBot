"""
The progress watchdog (bot/watchdog.py). 2026-12-19 21:27-21:53 ET, River of
Flame: the quest log stood open, teleports mostly failed, then she walked
back and forth over 7 units while 36 farming runs ended "OK" with 0 XP, 0
kills and 0 items -- 25 minutes before anyone looked. User, 20:18 MT: "lets
build the watchdog".
"""

import os
import sys
import threading
import time
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bot.watchdog import ProgressWatch, Snap, WatchdogThread      # noqa: E402

NS = types.SimpleNamespace


def stuck(t, x=8070.0, area=107):
    """Tonight: walking back and forth, nothing else changing."""
    return Snap(t, True, area, x, 6116.5, xp=94208966, gold=106294,
                items=51, rooms=118, foe_life=0)


def test_tonight_a_diagnosis_at_90_s_and_a_new_game_at_240_s():
    w = ProgressWatch()
    acts = {}
    for t in range(0, 300):
        a = w.observe(stuck(float(t), x=8068.0 + (t % 7)))
        if a:
            acts[a] = t
    assert acts == {"diagnose": 90, "restart": 240}
    assert w.moved_within() == 6.0 and w.last_kind == "start"


def test_any_progress_resets_the_clock():
    for change in (dict(xp=94208967), dict(items=52), dict(gold=106000),
                   dict(rooms=119), dict(foe_life=0)):
        w = ProgressWatch()
        for t in range(0, 80):
            assert w.observe(stuck(float(t))) is None
        s = stuck(80.0)
        if "foe_life" in change:            # a monster near loses life
            w.observe(Snap(79.5, True, 107, 8070.0, 6116.5, 94208966,
                           106294, 51, 118, foe_life=500))
            s.foe_life = 300
        else:
            for k, v in change.items():
                setattr(s, k, v)
        w.observe(s)
        assert w.quiet_for(80.0) == 0.0, change

        def later(t):
            x = stuck(t)
            for k, v in change.items():
                setattr(x, k, 300 if k == "foe_life" else v)
            return x
        assert w.observe(later(150.0)) is None      # 70 s since
        assert w.observe(later(171.0)) == "diagnose", change


def test_back_and_forth_between_two_levels_is_not_progress():
    w = ProgressWatch()
    acts = []
    for t in range(0, 250):
        area = 76 if (t // 10) % 2 else 77          # Spider Forest / Marsh
        a = w.observe(stuck(float(t), area=area))
        if a:
            acts.append((a, t))
    # the first time in Spider Forest counts (t=10, a new level then);
    # every crossing after that does not
    assert acts == [("diagnose", 100)]


def test_a_level_not_seen_for_five_minutes_is_new_ground():
    w = ProgressWatch()
    w.observe(stuck(0.0, area=106))
    for t in range(1, 80):
        w.observe(stuck(float(t), area=107))
    w.observe(stuck(80.0, area=108))                 # Chaos Sanctuary
    assert w.last_kind == "new area" and w.quiet_for(80.0) == 0.0


def test_paused_or_at_the_menu_starts_over():
    w = ProgressWatch()
    for t in range(0, 89):
        w.observe(stuck(float(t)))
    assert w.observe(Snap(89.0, False)) is None
    for t in range(90, 179):
        assert w.observe(stuck(float(t))) is None
    assert w.observe(stuck(180.0)) == "diagnose"


def test_restarts_that_bring_nothing_end_in_a_pause():
    w = ProgressWatch()
    got = []
    t = 0.0
    for _ in range(3):
        while True:
            a = w.observe(stuck(t))
            t += 1.0
            if a in ("restart", "pause"):
                got.append(a)
                break
        w.observe(Snap(t, False))                   # the rejoin
        t += 20.0
    assert got == ["restart", "restart", "pause"]
    # experience in between: the count starts over
    w = ProgressWatch()
    t = 0.0
    for i in range(3):
        while w.observe(stuck(t)) not in ("restart", "pause"):
            t += 1.0
        w.observe(Snap(t, False))
        t += 20.0
        s = stuck(t)
        w.observe(s)
        s2 = stuck(t + 1.0)
        s2.xp += 10
        w.observe(s2)
        assert w.restarts == 0
        t += 2.0


def test_the_limits_come_from_tuning():
    vals = {"watchdog.diagnose_after_sec": 10, "watchdog.restart_after_sec": 20}
    w = ProgressWatch(lambda k, d: vals.get(k, d))
    acts = [w.observe(stuck(float(t))) for t in range(0, 25)]
    assert acts[10] == "diagnose" and acts[20] == "restart"


def test_the_thread_hands_back_its_decisions():
    t = [0.0]

    def snap():
        t[0] += 30.0
        return stuck(t[0])
    got = []
    done = threading.Event()

    def diag(w):
        got.append("diagnose")

    def restart(w, pause_instead):
        got.append("pause" if pause_instead else "restart")
        done.set()
    th = WatchdogThread(snap, diag, restart, lambda: not done.is_set())
    th.EVERY = 0.001
    th.start()
    th.join(5.0)
    assert got == ["diagnose", "restart"]


# ---- the engine side ------------------------------------------------------

def engine():
    from bot.fsm import BotEngine, State
    e = BotEngine.__new__(BotEngine)
    e._stop_flag = threading.Event()
    e._pause_flag = threading.Event()
    e.state = State.RUN_ROUTE
    e.survival = NS(paused=threading.Event(), out_of_game=lambda: False)
    e.cfg = NS(auto_new_game=True, keys=NS(pause="home"))
    e.input = NS(user_control=False)
    e.trans = []
    e._transition = lambda s: e.trans.append(s) or setattr(e, "state", s)
    return e


def test_the_engine_snapshot():
    from bot.memory.d2r import EXPERIENCE, GOLD, GOLDBANK, LIFE
    e = engine()
    foe = NS(stats={LIFE: 300})
    e.d2r = NS(player=lambda: NS(x=8070.5, y=6116.5, stats={
        EXPERIENCE: 94208966, GOLD: 106294, GOLDBANK: 1000}),
        hostiles=lambda max_dist=40.0: [foe, foe])
    e.mem_nav = NS(_area=107, visited={107: {1, 2, 3}, 106: {4}})
    e.runner = NS(stats=NS(items_picked=51))
    s = e._watch_snap()
    assert s.active and (s.area, s.x, s.xp, s.gold, s.items, s.rooms,
                         s.foe_life) == (107, 8070.5, 94208966, 107294, 51,
                                         4, 600)
    e._pause_flag.set()
    assert not e._watch_snap().active
    e._pause_flag.clear()
    e.survival.out_of_game = lambda: True
    assert not e._watch_snap().active


def test_the_box_is_kept_per_level():
    """2026-12-20: "stayed within 2371 units" -- coordinates of the Arcane
    Sanctuary mixed with Harrogath's."""
    w = ProgressWatch()
    w.observe(stuck(0.0, x=9200.0, area=74))
    for t in range(1, 30):
        area = 109 if (t // 5) % 2 else 111
        w.observe(stuck(float(t), x=9000.0 + t, area=area))
    assert w.moved_within() is not None and w.moved_within() <= 5.0, \
        w.moved_within()


def test_the_repeated_objective_is_named():
    w = ProgressWatch()
    claim = "collect from malah: +10 all resistances (scroll) (talk)"
    farm = "level 65 (farming priority)"
    a = None
    for t in range(0, 91):
        s = stuck(float(t))
        s.objective = farm if t % 5 == 0 else claim
        a = w.observe(s)
    assert a == "diagnose"
    text, n = w.repeated_objective()
    assert text == claim and n >= 70, (text, n)


def test_a_restart_goes_through_the_bot_s_own_rejoin():
    from bot.fsm import State
    e = engine()
    w = ProgressWatch()
    for t in range(0, 241):
        w.observe(stuck(float(t)))
    e._watch_restart(w, False)
    assert e._pause_flag.is_set() and e._watch_request[0] == "new_game"
    assert e._take_watch_request()
    assert e.trans == [State.CHICKEN_COUNTDOWN]
    assert e._chicken_auto_game and e._rejoin_reason
    assert "_watch_request" not in e.__dict__
    assert not e._take_watch_request()


def test_without_auto_new_game_it_pauses():
    from bot.fsm import State
    e = engine()
    e.cfg.auto_new_game = False
    paused = []
    e.pause = lambda: paused.append(1) or e._pause_flag.set()
    w = ProgressWatch()
    w.observe(stuck(0.0))
    w.observe(stuck(250.0))
    e._watch_restart(w, False)
    assert e._watch_request[0] == "pause"
    e._take_watch_request()
    assert paused == [1] and e.trans == [] and e.state is State.RUN_ROUTE


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
