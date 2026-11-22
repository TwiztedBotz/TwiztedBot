"""Target priority, line of sight and repositioning (user, 15:31/15:42)."""

import os as _os  # noqa: E402
import sys as _sys  # noqa: E402
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))

import types

import numpy as np

from bot.memory.d2r_tactics import NO_PROGRESS_CASTS, Tactics, line_clear, tier
from bot.targeting import Target


def T(uid, cls, wx, wy, life=100, px=0.0):
    return Target(x=0, y=0, kind="monster", confidence=1.0, source="memory",
                  distance_px=px, unit_id=uid, type_id=cls, life_pct=-1.0,
                  world=(wx, wy), life=life)


class Map:
    """60x60 open field at (0,0) with an optional wall."""

    def __init__(self, wall_x=None):
        self.x0 = self.y0 = 0
        self.walk = np.ones((60, 60), bool)
        if wall_x is not None:
            self.walk[0:40, wall_x] = False          # a house wall


def make(m, flags=None, clock=None):
    moves = []
    t = Tactics(reader=None, maps=types.SimpleNamespace(local_map=lambda: m),
                move=lambda goal: moves.append(goal) or True,
                clock=clock or (lambda: 0.0))
    t.flags = lambda uid, addr=None: (flags or {}).get(uid, 0)
    return t, moves


def test_tiers():
    assert tier(58, 0) == 3.0            # Fallen Shaman
    assert tier(19, 0x08) == 2.5         # unique Fallen
    assert tier(19, 0x04) == 2.0         # champion
    assert tier(19, 0) == 1.0


def test_line_of_sight_through_a_wall():
    m = Map(wall_x=30)
    assert line_clear(m.walk, 0, 0, (20, 20), (40, 20)) is False
    assert line_clear(m.walk, 0, 0, (20, 45), (40, 45)) is True
    assert line_clear(m.walk, 0, 0, (20, 45), (90, 45)) is None   # off map


def test_shaman_before_the_fallen_it_raises():
    tac, _ = make(Map())
    c = tac.choose([T(1, 19, 25, 20), T(2, 19, 26, 21), T(3, 58, 40, 20)],
                   (20, 20))
    assert c.action == "cast" and c.target.unit_id == 3


def test_behind_a_wall_shoot_close_ones_else_walk_round():
    tac, moves = make(Map(wall_x=30))
    # shaman behind the house wall, a fallen next to us in the open
    c = tac.choose([T(3, 58, 40, 20), T(1, 19, 24, 21)], (20, 20))
    assert c.action == "cast" and c.target.unit_id == 1
    # nothing else in sight: walk round to the shaman
    c = tac.choose([T(3, 58, 40, 20)], (20, 20))
    assert c.action == "move" and c.target.unit_id == 3


def test_reposition_when_casts_do_not_land_then_give_up():
    now = [0.0]
    tac, _ = make(Map(), clock=lambda: now[0])
    hunter = T(7, 136, 40, 20, life=500)
    for _ in range(NO_PROGRESS_CASTS):
        c = tac.choose([hunter], (20, 20))
        assert c.action == "cast"
        tac.note_cast(hunter)              # life never drops
    c = tac.choose([hunter], (20, 20))
    assert c.action == "move"
    # damage lands after moving: keep casting
    hit = T(7, 136, 40, 20, life=400)
    assert tac.choose([hit], (20, 20)).action == "cast"
    # never landing: after MAX_REPOSITIONS it is left alone for a while
    for _ in range(40):
        c = tac.choose([hunter], (20, 20))
        if c is None or c.action == "skip":
            break
        if c.action == "cast":
            tac.note_cast(hunter)
    assert tac.ignored(7)
    now[0] += 31.0
    assert not tac.ignored(7)


def test_offscreen_target_is_approached_not_shot_at_the_edge():
    tac, _ = make(Map())
    far = T(3, 58, 50, 20)
    far.confidence = 0.9                        # clamped to the screen edge
    c = tac.choose([far], (20, 20))
    assert c.action == "move" and c.target.unit_id == 3
    near = T(1, 19, 24, 21)                     # on screen, in sight
    c = tac.choose([far, near], (20, 20))
    assert c.action == "cast" and c.target.unit_id == 1

if __name__ == "__main__":
    from tests._selfrun import run
    raise SystemExit(run(globals()))
