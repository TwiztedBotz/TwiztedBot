"""Act 2: the Staff of Kings before the Viper Amulet, and a Lost City sweep
that cannot get stuck on one room (user, 2026-11-23: "we are skipping
maggot lair for the staff. Also we got stuck while looking for the viper
lair")."""

import os as _os  # noqa: E402
import sys as _sys  # noqa: E402
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))

import types
from collections import Counter

import numpy as np

from bot.memory.d2r_map import RoomRect
from bot.memory.d2r_nav import ROOM_FAIL_LIMIT, MemNavigator, NavResult
from bot.planner import CharProgress, Progression, next_objective
from bot.quests import (CLAW_VIPER_2, MAGGOT_LAIR_3, QuestFacts, stage_for,
                        talk_result)

CAN = {"horadric_cube", "radament", "claim:radament", "horadric_staff",
       "tainted_sun", "arcane_sanctuary", "summoner", "duriel"}


def act2_progress(*done):
    cp = CharProgress()
    for q in ("den_of_evil", "blood_raven", "cain", "countess",
              "tools_of_the_trade", "andariel") + done:
        cp.mark_claimed(q)
    return cp


def test_after_radament_the_staff_comes_first():
    prog = Progression()
    cp = act2_progress("horadric_cube", "radament")
    obj = next_objective(19, prog, cp, can_do=CAN)
    assert obj.quest == "horadric_staff", obj.describe()
    s = stage_for("horadric_staff", QuestFacts(40, {"box"}, set()))
    assert s.name == "staff" and s.area == MAGGOT_LAIR_3


def test_the_staff_script_fetches_the_amulet_after_the_staff():
    s = stage_for("horadric_staff", QuestFacts(43, {"box", "msf"}, set()))
    assert s.name == "amulet" and s.area == CLAW_VIPER_2


def test_tainted_sun_on_its_own_still_goes_staff_first():
    s = stage_for("tainted_sun", QuestFacts(40, {"box"}, set()))
    assert s.name == "staff" and s.area == MAGGOT_LAIR_3
    s = stage_for("tainted_sun", QuestFacts(40, {"box", "msf"}, set()))
    assert s.name == "amulet" and s.area == CLAW_VIPER_2


def test_tainted_sun_ends_with_drognan():
    for codes in ({"box", "msf", "vip"}, {"box", "hst"}):
        s = stage_for("tainted_sun", QuestFacts(40, codes, set()))
        assert s.kind == "talk" and s.npc == "drognan"
    step, _ = talk_result("tainted_sun", s, QuestFacts(40), QuestFacts(40))
    assert step == "reward"
    assert stage_for("tainted_sun", QuestFacts(40, set(), {"reward"})) is None


# ---- the sweep for a level next door ----------------------------------------

class Map:
    """A 200x200 open field at world (0,0); one level."""

    def __init__(self):
        self.x0 = self.y0 = 0
        self.w = self.h = 200
        self.walk = np.ones((200, 200), bool)
        self.level = np.full((200, 200), 44)

    def cell(self, wx, wy):
        x, y = int(wx - self.x0), int(wy - self.y0)
        if 0 <= x < self.w and 0 <= y < self.h:
            return x, y
        return None


class SweepNav(MemNavigator):
    def __init__(self, rooms, player):
        self.cfg = None
        self.xy = list(player)
        self.r = types.SimpleNamespace(
            player=lambda: types.SimpleNamespace(x=self.xy[0], y=self.xy[1]))
        self.visited = {}
        self.room_fail = Counter()
        self._border_prog = {}
        self.stuck = 0
        self.goals = []
        self.rooms = rooms

    def _toward(self, m, p, walk, dist, goal, why):
        self.goals.append(goal)          # the character never gets closer
        return NavResult("blocked", moved=False, detail=why)


def test_a_room_that_cannot_be_reached_is_given_up():
    """15:44-16:12 live: an hour of 'blocked: looking for Valley of Snakes'
    near 4160,5040, always toward the same unvisited room."""
    stuck_room = RoomRect(addr=1, level=44, x=150, y=10, w=20, h=20)
    other = RoomRect(addr=2, level=44, x=10, y=170, w=20, h=20)
    nav = SweepNav([stuck_room, other], (100, 100))
    m = Map()
    for _ in range(12):
        nav._walk_to_rooms(m, nav.r.player(), m.walk, np.zeros((200, 200)),
                           (100, 100), 44, nav.rooms, why="looking")
    assert nav.room_fail[1] >= ROOM_FAIL_LIMIT
    assert nav.goals[-1] == other.center, "never moved on to the next room"


def test_an_empty_border_answer_is_asked_again():
    import time
    calls = []

    class Maps:
        def level_addr(self):
            return 7

        def level_rooms(self, lvl):
            calls.append(lvl)
            return [RoomRect(addr=5, level=44, x=0, y=0, w=10, h=10)]

        def _near_room2(self, addr):
            return [99] if len(calls) > 1 else []

        def _room2_level(self, r2):
            return 45

        def level_no(self, lv):
            return 45

    nav = MemNavigator.__new__(MemNavigator)
    nav.maps = Maps()
    nav._warp_rooms = {}
    nav.area = lambda: 44
    assert nav.warp_rooms(45) == []
    assert nav.warp_rooms(45) == [] and len(calls) == 1   # not hammered
    nav._warp_miss[(44, 45)] = time.monotonic() - 10      # a while later
    assert [r.addr for r in nav.warp_rooms(45)] == [5]


if __name__ == "__main__":
    from tests._selfrun import run
    raise SystemExit(run(globals()))
