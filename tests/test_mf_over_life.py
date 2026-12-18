"""
User, 2026-12-17: "I think we make mf higher than life". On 2026-12-14
(16:54 ET) the bot swapped Goldwrap for a magic Belt with +39 life: 58 to
49 in its gear score, with magic find at 0.5 a point and life at 1.0.
"""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))

from bot.gear import (CASTER_WEIGHTS, HYBRID_WEIGHTS,             # noqa: E402
                      MELEE_WEIGHTS, S, BuildProfile, potential_score)
from bot.memory.d2r_items import OwnedItem, code_to_cls           # noqa: E402

_id = [1000]


def item(code, quality, stats):
    _id[0] += 1
    return OwnedItem(addr=0, cls=code_to_cls(code), id=_id[0], mode=0,
                     quality=quality, flags=0x10, body=0, page=0, x=0, y=0,
                     stats=dict(stats), layered={})


def test_a_point_of_magic_find_beats_a_point_of_life_in_every_build():
    for w in (CASTER_WEIGHTS, MELEE_WEIGHTS, HYBRID_WEIGHTS):
        assert w[S["MAGIC_FIND"]] > w[S["MAXHP"]]


def test_goldwrap_now_beats_the_plus_39_life_belt():
    # Goldwrap (uniqueitems.txt): 30% MF, +2 light radius, +10% IAS,
    # 50-80% gold (the low roll here), defense with its 40-60% ED
    goldwrap = item("tbl", 7, {S["MAGIC_FIND"]: 30, S["LIGHT_RADIUS"]: 2,
                               S["IAS"]: 10, S["GOLD_FIND"]: 50, 31: 40})
    life_belt = item("mbl", 4, {S["MAXHP"]: 39, 31: 10})
    prof = BuildProfile()
    assert potential_score(goldwrap, prof) > potential_score(life_belt, prof)


if __name__ == "__main__":
    from tests._selfrun import run
    raise SystemExit(run(globals()))
