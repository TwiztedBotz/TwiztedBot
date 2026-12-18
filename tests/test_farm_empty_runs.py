"""
A farm level the bot can never finish sweeping (River of Flame: 288 rooms in
memory, 31 visited, lava between them) kept it exploring with nothing left
to kill: 2026-12-14 09:38-09:43 MT, five runs in a row with no kill and no
experience. Three such runs now count the level as swept, and the existing
farm restart (a new game) takes over.
"""

import logging
import os
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

NS = types.SimpleNamespace


def _engine(area=107):
    from bot.fsm import BotEngine
    e = BotEngine.__new__(BotEngine)
    e.objective = NS(kind="farm", area=area)
    e.mem_nav = NS(_game=1, area=lambda: area)
    e.runner = NS(level_cleared=None)
    e.d2r = NS(hostiles=lambda max_dist=40.0: [])
    return e


def seg(area=107, xp=0, kills=0, chickened=False, seconds=1.0):
    return NS(area=area, xp=xp, kills=kills, chickened=chickened,
              seconds=seconds)


def _quiet():
    from bot import fsm
    old = fsm.logger.level
    fsm.logger.setLevel(logging.CRITICAL)
    return fsm, old


def test_three_empty_runs_in_the_farm_level_start_a_new_game():
    from bot.fsm import BotEngine
    fsm, old = _quiet()
    try:
        e = _engine()
        BotEngine._note_farm_yield(e, seg())
        BotEngine._note_farm_yield(e, seg())
        assert e.runner.level_cleared is None
        BotEngine._note_farm_yield(e, seg())
        assert e.runner.level_cleared == 107
        assert BotEngine._farm_level_emptied(e) is True
    finally:
        fsm.logger.setLevel(old)


def test_a_run_with_kills_or_experience_starts_the_count_again():
    from bot.fsm import BotEngine
    fsm, old = _quiet()
    try:
        e = _engine()
        for s in (seg(), seg(), seg(kills=4, xp=2000), seg(), seg(),
                  seg(xp=150)):
            BotEngine._note_farm_yield(e, s)
        assert e.runner.level_cleared is None
    finally:
        fsm.logger.setLevel(old)


def test_other_levels_unknown_experience_and_chickens_do_not_count():
    from bot.fsm import BotEngine
    fsm, old = _quiet()
    try:
        e = _engine()
        for s in (seg(area=103), seg(area=103), seg(area=103),
                  seg(xp=None), seg(xp=None), seg(xp=None),
                  seg(chickened=True), seg(chickened=True),
                  seg(chickened=True)):
            BotEngine._note_farm_yield(e, s)
        assert e.runner.level_cleared is None
        e.objective = NS(kind="quest", area=107)
        for _ in range(3):
            BotEngine._note_farm_yield(e, seg())
        assert e.runner.level_cleared is None
    finally:
        fsm.logger.setLevel(old)


def _windowed(kills_per_run, secs=45.0, hostiles=()):
    from bot.fsm import BotEngine
    e = _engine()
    e.d2r = NS(hostiles=lambda max_dist=40.0: list(hostiles))
    fired = []
    for k in kills_per_run:
        e.runner.level_cleared = None
        BotEngine._note_farm_yield(e, NS(area=107, xp=k * 100, kills=k,
                                          chickened=False, seconds=secs))
        fired.append(e.runner.level_cleared == 107)
    return e, fired


def test_too_few_kills_in_three_minutes_starts_a_new_game():
    from bot.fsm import BotEngine
    fsm, old = _quiet()
    try:
        # 45 s runs: the window is 4 runs. 2 kills now and then never let
        # the empty-run count reach three (09:45-09:49 MT).
        e, fired = _windowed([20, 15, 3, 2, 0, 2], hostiles=[NS(id=1)])
        assert fired == [False, False, False, False, False, True], fired
        # a monster near that is not dying does not hold the restart up
        assert BotEngine._farm_level_emptied(e) is True
    finally:
        fsm.logger.setLevel(old)


def test_a_good_kill_rate_never_restarts():
    fsm, old = _quiet()
    try:
        _e, fired = _windowed([20, 15, 9, 14, 30, 11, 12, 10])
        assert not any(fired), fired
    finally:
        fsm.logger.setLevel(old)


def test_the_rate_check_can_be_turned_off_in_tuning():
    from bot import tuning
    fsm, old = _quiet()
    real = tuning.get
    tuning.get = lambda k, d=None: 0 if k == "farm.min_kills" else real(k, d)
    try:
        _e, fired = _windowed([3, 2, 4, 2, 3, 2])
        assert not any(fired), fired
    finally:
        tuning.get = real
        fsm.logger.setLevel(old)


def _transit(segs, farm=25):
    from bot.fsm import BotEngine
    e = _engine(area=farm)
    here = [None]
    e.mem_nav = NS(_game=1, area=lambda: here[0])
    fired = []
    for s in segs:
        here[0] = s.area
        e.runner.level_cleared = None
        e._farm_force_restart = False
        BotEngine._note_farm_yield(e, s)
        fired.append(e.runner.level_cleared == s.area)
    return e, fired


def test_stuck_on_the_way_to_the_farm_level_starts_a_new_game():
    """2026-12-17 23:11 ET to 12-18 04:30 ET: runs of 2-20 s in Tower Cellar
    Level 1 on the way to Level 5, no kill for five hours, no restart."""
    from bot.fsm import BotEngine
    fsm, old = _quiet()
    try:
        e, fired = _transit([seg(area=21, seconds=25.0)] * 8)
        assert fired == [False] * 7 + [True], fired
        assert BotEngine._farm_level_emptied(e) is True
        # short runs: three minutes of them, not eight runs
        _e, fired = _transit([seg(area=21, seconds=5.0)] * 40)
        assert fired.index(True) == 35, fired
    finally:
        fsm.logger.setLevel(old)


def test_transit_with_kills_or_moving_on_does_not_restart():
    fsm, old = _quiet()
    try:
        runs = [seg(area=21, seconds=30.0)] * 5 + \
            [seg(area=21, seconds=30.0, kills=2, xp=900)] + \
            [seg(area=21, seconds=30.0)] * 5
        _e, fired = _transit(runs)
        assert not any(fired), fired
        runs = [seg(area=20, seconds=30.0)] * 5 + \
            [seg(area=21, seconds=30.0)] * 5 + [seg(area=22, seconds=30.0)] * 5
        _e, fired = _transit(runs)
        assert not any(fired), fired
        _e, fired = _transit([seg(area=21, seconds=30.0, xp=None)] * 12)
        assert not any(fired), fired
    finally:
        fsm.logger.setLevel(old)


if __name__ == "__main__":
    from tests._selfrun import run
    raise SystemExit(run(globals()))
