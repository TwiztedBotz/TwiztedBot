"""The merc's life %: the client keeps its current life out of 128, its max
life in points (bot/merc.py, LIFE_SCALE).

User, 2026-11-23: "some reason merc health is displaying low when it is
actually full". dist/logs showed a just-resurrected level 14 Desert Guard
as "life 128/195" and a full merc as merc=56.9% (= 128/225)."""

import os
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bot import merc as M                                     # noqa: E402
from bot.memory import d2r                                    # noqa: E402


def test_full_merc_reads_full_whatever_its_max_life():
    assert M.life_pct(128, 195) == 100.0        # 2026-11-23 09:30 live
    assert M.life_pct(128, 225) == 100.0        # the 56.9% reading
    assert M.life_pct(128, 81) == 100.0         # 2026-11-15 17:36 Rogue
    assert M.life_pct(128 << 8, 195 << 8) == 100.0    # fixed point


def test_partial_and_dead():
    assert M.life_pct(64, 195) == 50.0
    assert M.life_pct(32, 81) == 25.0
    assert M.life_pct(0, 195) == 0.0
    assert M.life_pct(None, 195) is None


def test_real_points_copy_above_the_scale():
    # the other copy of the unit can carry real points (2497 / 2497 live)
    assert M.life_pct(2497, 2497) == 100.0
    assert M.life_pct(1248, 2497) == 50.0
    assert M.life_pct(300, None) == 100.0


def test_status_shows_life_in_real_points():
    unit = types.SimpleNamespace(stats={6: 128, 7: 195, 12: 14}, dead=False,
                                 cls=338)
    st = M.status_from(unit, [])
    assert (st.life, st.maxlife) == (195, 195) and st.life_pct == 100.0
    unit.stats[6] = 64
    st = M.status_from(unit, [])
    assert st.life == 98 and round(st.life_pct) == 50


def test_telemetry_reads_a_full_desert_guard_as_full():
    from tests.fake_d2r import FakeGame, MB, PLAYER_STATS, SIDE, fp
    g = FakeGame()
    g.unit(0, 0, 1, 1, 5, 5000, 5000, SIDE, PLAYER_STATS)
    g.unit(50, 1, 338, 99, 1, 5002, 5002, SIDE,
           {0: 158, 6: fp(128), 7: fp(195), 172: 2})
    r = d2r.D2RReader(g, MB)
    assert d2r.D2RTelemetry(r).read_merc() == 100.0


def test_a_hireling_for_hire_in_town_is_not_the_merc():
    """2026-12-19 20:24 ET, Kurast Docks, the merc dead: an Iron Wolf for
    hire (level 34, str 0, dex 0, resists 0, no gear) was read as the merc,
    alive, and the town trip to resurrect it skipped Asheara. The hired
    merc carries hireling stats (Desert Guard: str 158, dex 114)."""
    from tests.fake_d2r import FakeGame, MB, PLAYER_STATS, SIDE, fp
    g = FakeGame()
    g.unit(0, 0, 1, 1, 5, 5000, 5000, SIDE, PLAYER_STATS)
    g.unit(50, 1, 359, 77, 1, 5030, 5093, SIDE,
           {6: fp(128), 7: fp(128), 12: 34})
    r = d2r.D2RReader(g, MB)
    r.merc_cls_hint = 338                    # a Desert Guard was hired
    assert r.merc() is None
    assert d2r.D2RTelemetry(r).read_merc() == -1.0
    # the Desert Guard's copy holding only its life bar is still ours
    g.unit(51, 1, 338, 99, 1, 5002, 5002, SIDE, {6: fp(128), 172: 2})
    r2 = d2r.D2RReader(g, MB)
    r2.merc_cls_hint = 338
    m = r2.merc()
    assert m is not None and m.cls == 338
