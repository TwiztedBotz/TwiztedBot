"""TIMING lines (bot/looptime.py): where the explore loop's time goes
(user, 2026-12-14: "clunky steps every 2 secs")."""

import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bot import looptime                                             # noqa
from bot.looptime import Lap                                         # noqa


def test_phases_and_inner_totals_add_up():
    lap = Lap("explore")
    lap.EVERY = 0.05
    lap.resume()
    time.sleep(0.02)
    lap.mark("checks")
    looptime.add("path", 0.01)
    looptime.add("walk", 0.03)
    time.sleep(0.04)
    lap.mark("move")
    lap.moved()
    line = lap.report()
    assert line.startswith("TIMING explore: ") and "1 moves" in line
    assert "move 0.0" in line and "checks 0.0" in line
    assert "walking 0.0 s in 1 call" in line and "path maps" in line
    assert lap.report() is None                 # started over


def test_time_outside_the_loop_is_not_counted():
    lap = Lap("explore")
    lap.resume()
    lap.mark("move")
    time.sleep(0.05)                            # a fight, a town trip
    lap.resume()
    lap.mark("move")
    assert lap.total < 0.02


if __name__ == "__main__":
    from tests._selfrun import run
    raise SystemExit(run(globals()))
