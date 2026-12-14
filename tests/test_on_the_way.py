"""
Quest stops on the way (planner._on_the_way). User, 2026-12-13: quests
went in the game's order by availability, so on the way to the Gidbinn the
bot passed Spider Cavern (Khalim's Eye) and Flayer Dungeon (his Brain) and
had to come back for them later.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bot.fsm import BotEngine                                        # noqa
from bot.memory.d2r_nav import route_len                             # noqa
from bot.planner import (CharProgress, Progression, _blocked_by,     # noqa
                         next_objective)

DOCKS, SPIDER_FOREST, FLAYER_JUNGLE = 75, 76, 78
SPIDER_CAVERN, FLAYER_DUNGEON_3, RUINED_TEMPLE = 85, 91, 94


def act3_start(done=("golden_bird",)):
    prog = Progression()
    prog.side_quests_enabled = True
    cp = CharProgress()
    for q in prog.quests:
        if q.act >= 3:
            break
        cp.mark_done(q.key)
        cp.mark_claimed(q.key)
    for k in done:
        cp.mark_done(k)
        cp.mark_claimed(k)
    return prog, cp


def plan(level, here, stops, area_gap=4, done=("golden_bird",)):
    prog, cp = act3_start(done)
    return next_objective(level, prog, cp,
                          can_do=set(BotEngine.QUESTS_POSSIBLE),
                          area_gap=area_gap, here=here,
                          stop_of=lambda k, d, pickup=False: (
                              stops.get(k) if pickup else stops.get(k, d)),
                          distance=route_len)


def test_the_graph_knows_act3():
    assert route_len(DOCKS, SPIDER_CAVERN) == 2
    assert route_len(DOCKS, FLAYER_JUNGLE) == 3
    assert route_len(FLAYER_JUNGLE, FLAYER_DUNGEON_3) == 3


def test_khalims_eye_on_the_way_to_the_gidbinn():
    o = plan(23, DOCKS, {"khalims_will": SPIDER_CAVERN})
    assert o.quest == "khalims_will", o.describe()
    assert "on the way to" in o.reason and "+2 level changes" in o.reason


def test_a_stop_past_the_goal_waits():
    # eye taken, in Spider Cavern: the brain and the tome are past Flayer
    # Jungle -- the Gidbinn first
    o = plan(24, SPIDER_CAVERN, {"khalims_will": FLAYER_DUNGEON_3})
    assert o.quest == "gidbinn", o.describe()


def test_khalims_brain_before_going_on_to_lam_esen():
    o = plan(24, FLAYER_JUNGLE, {"khalims_will": FLAYER_DUNGEON_3},
             done=("golden_bird", "gidbinn"))
    assert o.quest == "khalims_will", o.describe()
    assert "Lam Esen" in o.reason or "lam_esen" in o.reason


def test_classic_fights_keep_the_quest_thresholds():
    o = plan(23, DOCKS, {"khalims_will": SPIDER_CAVERN}, area_gap=None)
    assert o.quest == "gidbinn", o.describe()


def test_without_a_position_the_order_is_unchanged():
    prog, cp = act3_start()
    o = next_objective(23, prog, cp, can_do=set(BotEngine.QUESTS_POSSIBLE),
                       area_gap=4)
    assert o.quest == "gidbinn" and "on the way" not in o.reason


def test_khalims_will_does_not_wait_for_the_council():
    prog, cp = act3_start()
    q = next(x for x in prog.quests if x.key == "khalims_will")
    assert _blocked_by(q, cp) == []


def test_the_bots_stops_are_item_pickups_only():
    """The council (a kill) is not taken in on the way; the eye is."""
    from bot.quests import stage_for, QuestFacts
    eng = BotEngine.__new__(BotEngine)
    facts = {"khalims_will": QuestFacts(SPIDER_FOREST, set(), []),
             "blackened_temple": QuestFacts(SPIDER_FOREST, set(), [])}
    eng._quest_stage = lambda k: stage_for(k, facts[k])
    assert eng._quest_stop("khalims_will", 85, pickup=True) == SPIDER_CAVERN
    assert eng._quest_stop("blackened_temple", 83, pickup=True) is None
    assert eng._quest_stop("blackened_temple", 83) == 83


if __name__ == "__main__":
    from tests._selfrun import run
    raise SystemExit(run(globals()))
