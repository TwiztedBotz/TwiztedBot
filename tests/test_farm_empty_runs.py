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


def seg(area=107, xp=0, kills=0, chickened=False):
    return NS(area=area, xp=xp, kills=kills, chickened=chickened)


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


if __name__ == "__main__":
    from tests._selfrun import run
    raise SystemExit(run(globals()))
