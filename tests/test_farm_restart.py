"""Farming a level to the end (2026-11-24 14:48-14:56, Ancient Tunnels).

Rooms the bot could not reach were given up for the whole game, so a
corner stayed unexplored; and once every other room was seen the visited
rooms were forgotten and the cleared level swept again, every 30-40 s.
Now a given-up room gets one more try, and a swept, empty farm level
starts a new game (user: "if there are no remaining enemies we should run a
restart cycle").
"""

import os as _os  # noqa: E402
import sys as _sys  # noqa: E402
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))

import types

from bot.config import BotConfig
from bot.memory.d2r_map import RoomRect
from bot.memory.d2r_nav import ROOM_FAIL_LIMIT, MemNavigator, NavResult

TUNNELS = 65


def tunnels_nav(reachable):
    """Two rooms: the one we stand in and a far corner, which can be
    reached only when `reachable[0]` is True."""
    player = types.SimpleNamespace(x=1005.0, y=1005.0, addr=1, stats={})
    rooms = [RoomRect(1, TUNNELS, 1000, 1000, 20, 20),
             RoomRect(2, TUNNELS, 1300, 1000, 20, 20)]
    maps = types.SimpleNamespace(game_key=lambda: 1, area=lambda: TUNNELS,
                                 level_addr=lambda: TUNNELS,
                                 level_rooms=lambda a: rooms,
                                 reset=lambda: None)
    reader = types.SimpleNamespace(
        screen_h=1080, player=lambda: player,
        hostiles=lambda max_dist=90.0: [],
        units=lambda t, with_stats=False: [],
        src=types.SimpleNamespace(pointer=lambda a: 0,
                                  read_or_none=lambda a, n: None))

    class Nav(MemNavigator):
        def move_toward(self, goal, why=""):
            if goal[0] < 1100:
                return NavResult("moved", True, detail=why, target=goal)
            if reachable[0]:
                player.x, player.y = goal
                return NavResult("moved", True, detail=why, target=goal)
            return NavResult("blocked", detail=f"{why}: already there")

    cfg = BotConfig()
    cfg.apply_resolution(1920, 1080)
    nav = Nav(cfg, reader, types.SimpleNamespace(), maps=maps,
              sleep=lambda s: None)
    nav.target_area = TUNNELS
    nav.wp_known = lambda: {TUNNELS}
    return nav


def run_until_cleared(nav, limit=40):
    for i in range(limit):
        res = nav.explore_step()
        if res.status == "cleared":
            return i
    return None


def test_a_room_given_up_is_tried_once_more():
    reachable = [False]
    nav = tunnels_nav(reachable)
    for _ in range(ROOM_FAIL_LIMIT):
        nav.explore_step()
    assert nav.room_fail[2] == ROOM_FAIL_LIMIT
    reachable[0] = True                  # from elsewhere it can be reached
    res = nav.explore_step()
    assert res.moved and 2 in nav._room_retried
    res = nav.explore_step()             # standing in it: all seen
    assert res.status == "cleared" and TUNNELS in nav.cleared


def test_a_room_that_stays_out_of_reach_does_not_loop_forever():
    nav = tunnels_nav([False])
    n = run_until_cleared(nav)
    assert n is not None and n <= 2 * ROOM_FAIL_LIMIT + 2
    assert TUNNELS in nav.cleared


def test_a_new_game_clears_the_retries():
    nav = tunnels_nav([False])
    run_until_cleared(nav)
    nav.reset()
    assert not nav._room_retried


# ---- the FSM: restart when the farm level is swept and empty ------------

def engine(hostiles=(), kind="farm", area=TUNNELS, cleared=TUNNELS):
    from bot.fsm import BotEngine
    e = BotEngine.__new__(BotEngine)
    e.runner = types.SimpleNamespace(level_cleared=cleared)
    e.objective = types.SimpleNamespace(kind=kind)
    e.mem_nav = types.SimpleNamespace(area=lambda: area)
    e.d2r = types.SimpleNamespace(hostiles=lambda max_dist=60.0: list(hostiles))
    return e


def test_swept_and_empty_starts_a_new_game():
    e = engine()
    assert e._farm_level_emptied() is True
    assert e.runner.level_cleared is None          # used once


def test_not_while_monsters_are_left_near():
    assert engine(hostiles=[object()])._farm_level_emptied() is False


def test_not_for_a_quest_or_an_unswept_level():
    assert engine(kind="quest")._farm_level_emptied() is False
    assert engine(cleared=None)._farm_level_emptied() is False
    assert engine(area=TUNNELS - 1)._farm_level_emptied() is False


if __name__ == "__main__":
    from tests._selfrun import run
    raise SystemExit(run(globals()))
