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
    hidden = T(8, 136, 40, 20, life=500)
    for _ in range(40):
        c = tac.choose([hidden], (20, 20))
        if c is None or c.action == "skip":
            break
        if c.action == "cast":
            tac.note_cast(hidden)
    assert tac.ignored(8)
    now[0] += 31.0
    assert tac.ignored(8)          # never hurt at all: a phantom, longer
    now[0] += 90.0
    assert not tac.ignored(8)


def test_a_monster_that_never_takes_damage_is_dropped():
    """2026-11-23 Sewers: ~11 Fire Balls at one 'unique' whose life never
    moved, while the real monsters around it died."""
    from bot.memory.d2r_tactics import PHANTOM_CASTS
    now = [0.0]
    tac, _ = make(Map(), flags={9: 0x08}, clock=lambda: now[0])  # "unique"
    ghost = T(9, 3, 40, 20, life=800)
    real = T(1, 19, 30, 20, life=100)
    casts = 0
    for _ in range(30):
        c = tac.choose([ghost, real], (20, 20))
        if c.target.unit_id != 9:
            break
        if c.action == "cast":
            tac.note_cast(ghost)
            casts += 1
    assert casts == PHANTOM_CASTS
    assert tac.ignored(9) and c.target.unit_id == 1


def test_a_monster_that_was_hurt_once_is_never_a_phantom():
    from bot.memory.d2r_tactics import PHANTOM_CASTS
    tac, _ = make(Map())
    tough = T(4, 19, 30, 20, life=900)
    tac.note_cast(tough)
    tac.choose([T(4, 19, 30, 20, life=850)], (20, 20))   # it was hit
    for _ in range(PHANTOM_CASTS * 2):
        tac.note_cast(tough)                 # then resists for a while
    assert not tac.phantom(tough)


def test_champions_carry_the_unique_bit_and_rank_as_champions():
    from bot.memory.d2r_tactics import describe, sane_flags
    assert sane_flags(0x08 | 0x04) == 0x04   # the game's champion
    assert tier(19, sane_flags(0x0C)) == 2.0
    assert describe(19, sane_flags(0x0C)) == "monster 19 (champion)"
    assert sane_flags(0x02 | 0x08) == 0x0A   # super unique: kept
    assert sane_flags(0x08) == 0x08 and sane_flags(0x18) == 0x18


def test_offscreen_target_is_approached_not_shot_at_the_edge():
    tac, _ = make(Map())
    far = T(3, 58, 50, 20)
    far.confidence = 0.9                        # clamped to the screen edge
    c = tac.choose([far], (20, 20))
    assert c.action == "move" and c.target.unit_id == 3
    near = T(1, 19, 24, 21)                     # on screen, in sight
    c = tac.choose([far, near], (20, 20))
    assert c.action == "cast" and c.target.unit_id == 1


def test_behind_a_wall_anything_in_sight_is_shot_not_only_close_ones():
    """2026-12-13 23:36 live: 28 s walking round a wall (9 moves) for the
    priority target before the first cast."""
    tac, moves = make(Map(wall_x=30))
    c = tac.choose([T(3, 58, 40, 20), T(1, 19, 20, 55)], (20, 20))
    assert c.action == "cast" and c.target.unit_id == 1, c
    assert "in sight (35 away)" in c.reason and not moves


def test_the_missile_bit_is_logged_once_where_the_walking_map_has_a_wall():
    import logging
    seen = []

    class H(logging.Handler):
        def emit(self, rec):
            seen.append(rec.getMessage())
    m = Map(wall_x=30)
    m.shot = np.ones((60, 60), bool)          # water: missiles go over
    tac, _ = make(m)
    from bot.memory import d2r_tactics
    lg = d2r_tactics.logger
    h, old = H(), lg.level
    lg.addHandler(h)
    lg.setLevel(logging.INFO)
    try:
        for _ in range(3):
            tac.choose([T(3, 58, 40, 20)], (20, 20))
    finally:
        lg.removeHandler(h)
        lg.setLevel(old)
    said = [x for x in seen if "missile bit" in x]
    assert len(said) == 1 and said[0].endswith("the shot is clear"), said

# ---- a caster stands back (2026-12-19 12:19 ET) ---------------------------
# "it ran right up into the pack on the platform instead of standing back
# and casting": the spot to shoot from was 5-11 units from the Summoner,
# on his platform among 15 monsters; she chickened at 26% life.

def _caster(m, mons=()):
    tac, moves = make(m)
    tac.ranged = True
    tac.r = types.SimpleNamespace(hostiles=lambda max_dist=60.0: [
        types.SimpleNamespace(x=x, y=y) for x, y in mons])
    return tac, moves


def test_a_caster_shoots_from_12_to_18_away():
    import math
    tac, _ = _caster(Map(wall_x=30))
    c = tac.choose([T(3, 58, 40, 20)], (20, 20))   # behind the wall
    assert c.action == "move" and c.vantage is not None
    d = math.hypot(c.vantage[0] - 40, c.vantage[1] - 20)
    assert 11.5 <= d <= 18.5, d


def test_a_caster_never_picks_a_spot_in_the_pack():
    import math
    pack = [(40 + dx, 20 + dy) for dx in (-14, -12, -10, 10, 12, 14)
            for dy in (-14, -10, -6, -2, 2, 6, 10, 14)]
    tac, _ = _caster(Map(wall_x=30), mons=pack)
    c = tac.choose([T(3, 58, 40, 20)], (20, 20))
    if c.action == "move":
        near = sum(1 for x, y in pack
                   if math.hypot(c.vantage[0] - x, c.vantage[1] - y) <= 6.0)
        assert near < 3
    else:                                           # no safe spot: wait
        assert c.action == "skip"


def test_no_safe_spot_means_not_walking_in():
    m = Map()
    m.walk[:, 30:] = False                          # the void ...
    m.walk[18:23, 38:43] = True                     # ... and his platform
    tac, moves = _caster(m)
    c = tac.choose([T(3, 58, 40, 20)], (20, 20))
    assert c.action == "skip" and not moves
    assert tac.ignored(3)                           # other targets first


def test_melee_still_walks_up_close():
    import math
    tac, _ = make(Map(wall_x=30))                   # ranged False
    c = tac.choose([T(3, 58, 40, 20)], (20, 20))
    assert c.action == "move"
    assert math.hypot(c.vantage[0] - 40, c.vantage[1] - 20) <= 11.5


# ---- Blizzard falls where it is cast (user, 2026-12-19) --------------------
# "the Summoner was on his platform which has pillars that go along the
# edges and a stairway leading up to it. casters can cast anywhere on the
# platform so long as it is on screen"

def test_blizzard_is_cast_at_a_target_the_walking_map_walls_off():
    tac, moves = _caster(Map(wall_x=30))
    tac.cast_over_walls = True
    c = tac.choose([T(3, 58, 40, 20)], (20, 20))
    assert c.action == "cast" and c.target.unit_id == 3 and not moves


def test_off_screen_it_still_closes_in():
    tac, _ = _caster(Map(wall_x=30))
    tac.cast_over_walls = True
    far = T(3, 58, 40, 20)
    far.confidence = 0.5                               # off screen
    c = tac.choose([far], (20, 20))
    assert c.action != "cast" or c.target.unit_id != 3


def test_casts_that_do_nothing_still_move_it():
    tac, _ = _caster(Map(wall_x=30))
    tac.cast_over_walls = True
    t = T(3, 58, 40, 20, life=500)
    for _ in range(NO_PROGRESS_CASTS):
        assert tac.choose([t], (20, 20)).action == "cast"
        tac.note_cast(t)                                # life never drops
    assert tac.choose([t], (20, 20)).action in ("move", "skip")


def test_a_caster_never_walk_clicks_the_pack_when_the_move_fails():
    """2026-12-20: 190x 'TACTICS: 2 casts, no damage: changing position ->
    could not move' then a walk-click at the target -- straight into the
    pack. A caster now leaves the target for a moment instead."""
    from bot.combat import SorceressCombat
    clicks, deferred = [], []
    t = T(7, 19, 30.0, 30.0)
    t.x, t.y = 500, 400
    choice = types.SimpleNamespace(
        action="move", target=t, reason="2 casts, no damage: changing position",
        vantage=(25.0, 25.0))
    tac = types.SimpleNamespace(
        ranged=None, cast_over_walls=None,
        choose=lambda targets, here: choice,
        move=lambda goal: False,
        defer=lambda target, sec: deferred.append((target.unit_id, sec)))
    c = SorceressCombat.__new__(SorceressCombat)
    c._combat_kind = lambda: "ranged"
    c._has_attack_skill = lambda: True
    c.player_world = lambda: (0.0, 0.0)
    c.character = None
    c._targets = [t]
    c.input = types.SimpleNamespace(
        click=lambda *a, **k: clicks.append(("click", a, k)),
        cast_at=lambda *a, **k: clicks.append(("cast", a, k)))
    c.cfg = types.SimpleNamespace(keys=types.SimpleNamespace(),
                                  timing=types.SimpleNamespace())
    assert c._tactical_tick(tac) is True
    assert clicks == []                         # not into the pack
    assert deferred == [(7, SorceressCombat.MOVE_FAIL_DEFER)], deferred
    # melee still walks at the target: the walk-click is its move
    c._combat_kind = lambda: "melee"
    clicks.clear()
    assert c._tactical_tick(tac) is True
    assert clicks and clicks[0][0] == "click", clicks


def test_the_combat_loop_knows_blizzard_and_meteor():
    from bot.combat import LANDS_AT_TARGET
    assert 59 in LANDS_AT_TARGET and 56 in LANDS_AT_TARGET   # skills.txt
    assert 64 not in LANDS_AT_TARGET                         # Frozen Orb


if __name__ == "__main__":
    from tests._selfrun import run
    raise SystemExit(run(globals()))
