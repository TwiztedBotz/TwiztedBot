"""
Valuables on the ground (bot/memory/d2r_loot.py): a Ral was left on the
ground 2026-12-14 and a Tal 2026-12-18 09:26 ET -- two clicks each, then
"could not pick it up -- leaving it" for the rest of the game. The user,
19:56: "all we need now is a tal rune to make another insight".
"""

import math
import os
import sys
import tempfile
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bot.memory import d2r_loot as L                              # noqa: E402
from bot.memory.d2r import D2RReader                              # noqa: E402
from bot.memory.d2r_items import code_to_cls                      # noqa: E402

TAL = code_to_cls("r07")


class World:
    def __init__(self, items, px=100.0, py=100.0, comes_up_on=None):
        self.items = list(items)
        self.px, self.py = px, py
        self.clicks = []
        self.comes_up_on = comes_up_on      # click number that works
        self.moves = []
        self.t = 1000.0


def make(world):
    class P:
        def __init__(self):
            self.x, self.y, self.addr = world.px, world.py, 1
            self.stats = {12: 44}

    class R(D2RReader):
        def __init__(self):
            super().__init__(None, 0)

        def player(self):
            return P()

    class Loot(L.MemLoot):
        def ground_items(self):
            return list(world.items)

        def _on_ground(self, item_id):
            return any(i.id == item_id for i in world.items)

    class Nav:
        _game = 1

        def move_toward(self, goal, why=""):
            world.moves.append((goal, why))
            world.px, world.py = goal

            class Res:
                moved = True
            return Res()

    class In:
        def yield_if_priority(self):
            return False

        def click(self, sx, sy, button="left"):
            world.clicks.append((sx, sy))
            if world.comes_up_on and len(world.clicks) == world.comes_up_on:
                world.items.clear()

    loot = Loot(R(), In(), nav=Nav(),
                log_path=os.path.join(tempfile.mkdtemp(), "loot.jsonl"),
                sleep=lambda s: None)
    shots = []
    loot.shot = shots.append
    return loot, shots


def ground(i, x, y, cls=TAL, q=2, stats=None):
    return L.GroundItem(addr=i, cls=cls, id=i, x=x, y=y, quality=q,
                        stats=stats or {})


def clock(world):
    import time as _time
    return types.SimpleNamespace(monotonic=lambda: world.t,
                                 strftime=_time.strftime, sleep=lambda s: None)


def test_a_stuck_rune_gets_six_clicks_at_six_spots_and_a_screenshot():
    w = World([ground(1, 102, 101)])
    loot, shots = make(w)
    real = L.time
    L.time = clock(w)
    try:
        assert loot.sweep() == 0
    finally:
        L.time = real
    assert len(w.clicks) == L.VALUABLE_TRIES == 6
    assert len(set(w.clicks)) == 6, w.clicks           # a different spot each
    assert shots == ["loot_fail_r07"]
    assert 1 in loot._given_up


def test_an_ordinary_item_still_gets_two():
    w = World([ground(2, 102, 101, cls=code_to_cls("lea"), q=4,
                      stats={31: 9})])                  # magic armor
    loot, shots = make(w)
    loot.sweep()
    assert len(w.clicks) == 2 and not shots


def test_the_third_spot_picks_it_up():
    w = World([ground(3, 102, 101)], comes_up_on=3)
    loot, _ = make(w)
    assert loot.sweep() == 1 and len(w.clicks) == 3


def test_standing_on_the_rune_steps_off_it_first():
    w = World([ground(4, 100.5, 100.5)], comes_up_on=3)
    loot, _ = make(w)
    assert loot.sweep() == 1
    steps = [g for g, why in w.moves if "step off" in why]
    assert len(steps) == 1, w.moves
    d = math.hypot(steps[0][0] - 100.5, steps[0][1] - 100.5)
    assert abs(d - L.STEP_OFF_TO) < 0.01 and d < L.PICK_RANGE


def test_a_left_rune_is_tried_again_later_in_the_game():
    w = World([ground(5, 102, 101)])
    loot, shots = make(w)
    real = L.time
    L.time = clock(w)
    try:
        loot.sweep()
        assert len(w.clicks) == 6
        w.t += 10                                       # too soon
        loot.sweep()
        assert len(w.clicks) == 6
        w.t += L.VALUABLE_RETRY_SEC                     # round 2
        loot.sweep()
        assert len(w.clicks) == 12
        w.t += L.VALUABLE_RETRY_SEC                     # round 3, the last
        loot.sweep()
        w.t += L.VALUABLE_RETRY_SEC
        loot.sweep()
        assert len(w.clicks) == 18 and len(shots) == 3
    finally:
        L.time = real
