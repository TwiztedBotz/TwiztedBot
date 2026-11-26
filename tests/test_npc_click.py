"""Clicking an NPC that someone stands in front of (2026-11-24: Fara's menu
did not open on the first click 29 times in 19 visits; the screenshot at
13:15 shows the bot and its mercenary in front of her)."""

import os as _os  # noqa: E402
import sys as _sys  # noqa: E402
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))

import types

from bot.memory.d2r_town import NPC_BODY_UP, MemTown


def w2s(wx, wy, px, py):
    # the game's projection at 1080p (d2r.py world_to_screen)
    dx, dy = wx - px, wy - py
    return int(960 + (dx - dy) * 28.5), int(530 + (dx + dy) * 14.25)


def town(player, units=()):
    t = MemTown.__new__(MemTown)
    t.k = 1.0
    t.sleep = lambda s: None
    t.r = types.SimpleNamespace(world_to_screen=w2s,
                                player=lambda: player,
                                units=lambda types_, with_stats=False:
                                list(units))
    return t


FARA = types.SimpleNamespace(x=100.0, y=100.0, addr=0x10, id=1, cls=178)


def test_nothing_in_front_clicks_the_body():
    p = types.SimpleNamespace(x=97.0, y=97.0)          # behind her
    (x, y), covered = town(p)._npc_click_point(FARA, p)
    sx, sy = w2s(FARA.x, FARA.y, p.x, p.y)
    assert (x, y) == (sx, sy - NPC_BODY_UP) and not covered


def test_the_player_in_front_moves_the_click_off_its_sprite():
    p = types.SimpleNamespace(x=100.5, y=101.5)        # just in front
    t = town(p)
    (x, y), covered = t._npc_click_point(FARA, p)
    for x0, y0, x1, y1 in t._npc_covers(FARA, p):
        assert not (x0 <= x <= x1 and y0 <= y <= y1)
    assert not covered


def test_mercenary_and_player_covering_every_spot_is_reported():
    p = types.SimpleNamespace(x=100.6, y=100.6)
    merc = types.SimpleNamespace(x=100.3, y=100.4, addr=0x20, id=2)
    (_xy, covered) = town(p, [FARA, merc])._npc_click_point(FARA, p)
    assert covered


def test_covered_steps_behind_the_npc():
    p = types.SimpleNamespace(x=100.6, y=100.6)
    goals = []

    def move_toward(goal, why=""):
        goals.append(goal)
        p.x, p.y = goal
        return types.SimpleNamespace(moved=True)
    t = town(p)
    t.nav = types.SimpleNamespace(move_toward=move_toward)
    t.interrupted = lambda: False
    t.sleep = lambda s: None
    assert t._step_behind_npc(FARA) is True
    assert goals[0][0] < FARA.x and goals[0][1] < FARA.y     # behind = up
    (_xy, covered) = t._npc_click_point(FARA, p)
    assert not covered


if __name__ == "__main__":
    from tests._selfrun import run
    raise SystemExit(run(globals()))
