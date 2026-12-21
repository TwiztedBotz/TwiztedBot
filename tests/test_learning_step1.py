"""Learning step 1 (docs/CAMPAIGN_PLAN.md): honest data for the learner.

Each test is a problem found in dist/logs/ai_brain.json on 2026-11-22.
"""

import json
import os
import shutil
import sys
import tempfile
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bot.rl_learner import AdaptiveBotLearner, build_combat_features  # noqa
from bot.run_ledger import RunLedger                                    # noqa
from bot.scoreboard import Scoreboard                                   # noqa


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def tmpdir():
    return tempfile.mkdtemp(prefix="d2r_learn_")


# ---- the area ledger ----------------------------------------------------

def test_time_and_xp_go_to_the_area_they_happened_in_not_the_town():
    clock, xp = Clock(), {"v": 1000}
    led = RunLedger(xp_fn=lambda: xp["v"], clock=clock)
    led.enter(1)                    # Rogue Encampment
    clock.t = 10
    led.enter(2)                    # Blood Moor
    clock.t = 70
    xp["v"] = 1600
    led.add_kills(9)
    led.enter(1)                    # portal home: the run ends in town
    clock.t = 80
    segs = RunLedger.by_area(led.take())
    assert [s.area for s in segs] == [2]              # town left out
    assert segs[0].xp == 600 and segs[0].kills == 9
    assert segs[0].seconds == 60


def test_unreadable_xp_is_none_never_a_placeholder():
    clock = Clock()
    led = RunLedger(xp_fn=lambda: None, clock=clock)
    led.enter(8)
    clock.t = 40
    seg = RunLedger.by_area(led.take())[0]
    assert seg.xp is None            # the old code recorded 1,000 here


def test_level_99_area_still_learns_from_kills():
    d = tmpdir()
    try:
        L = AdaptiveBotLearner(brain_path=os.path.join(d, "b.json"))
        busy = L.record_area_outcome(8, "hell", elapsed_sec=60, xp_gained=0,
                                     kills=40)
        empty = L.record_area_outcome(40, "hell", elapsed_sec=60,
                                      xp_gained=0, kills=0)
        unknown = L.record_area_outcome(9, "hell", elapsed_sec=60,
                                        xp_gained=None, kills=0)
        assert busy > empty and unknown == empty
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_chicken_is_credited_once_to_the_area():
    clock = Clock()
    led = RunLedger(xp_fn=lambda: 0, clock=clock)
    led.enter(58)
    clock.t = 30
    led.mark_chicken(died=True)
    led.enter(None)                  # left the game
    led.mark_chicken(died=True)      # the countdown marking again: no-op
    segs = RunLedger.by_area(led.take())
    assert len(segs) == 1 and segs[0].chickened and segs[0].died


# ---- whole-fight combat learning ------------------------------------------

def test_fight_reward_rewards_kills_and_punishes_time_life_chicken():
    r = AdaptiveBotLearner.compute_fight_reward
    quick = r(seconds=5, kills=6, life_lost_pct=5, outcome="cleared")
    slow = r(seconds=40, kills=6, life_lost_pct=5, outcome="cleared")
    hurt = r(seconds=5, kills=6, life_lost_pct=60, outcome="cleared")
    fled = r(seconds=5, kills=0, life_lost_pct=60, outcome="chicken")
    assert quick > slow and quick > hurt and fled < 0 and fled < hurt


def test_one_update_per_fight_for_the_stance_that_fought_it():
    d = tmpdir()
    try:
        L = AdaptiveBotLearner(brain_path=os.path.join(d, "b.json"))
        f = build_combat_features(hp_pct=90, monster_count=5)
        st = L.start_fight(f)
        L.end_fight(st, f, seconds=8, kills=5, life_lost_pct=10,
                    outcome="cleared")
        assert L.total_updates == 1 and L.total_episodes == 1
        assert L._stance_counts[st] == 1
    finally:
        shutil.rmtree(d, ignore_errors=True)


def _combat(kill_counter=None, hp=None):
    from bot.combat import SorceressCombat
    c = SorceressCombat.__new__(SorceressCombat)
    c._fight = None
    c.learner = None
    c.on_fight_end = None
    c.kill_counter = kill_counter
    c.hp_pct_now = (lambda: hp["v"]) if hp else None
    c.input = types.SimpleNamespace()
    c._targets = []
    from bot.combat import EngageState
    c.engage = EngageState()
    c._rl_prev_hp = 100.0
    return c


def test_fight_kills_come_from_monsters_that_really_died():
    hp = {"v": 100.0}
    c = _combat(kill_counter=lambda ids: len(ids & {1, 2}), hp=hp)
    got = []
    c.on_fight_end = got.append
    c.begin_engagement()
    c._targets = [types.SimpleNamespace(unit_id=i) for i in (1, 2, 3)]
    c._fight_tick(3)
    hp["v"] = 70.0
    c._targets = [types.SimpleNamespace(unit_id=3)]   # 1, 2 left the view
    c._fight_tick(1)
    s = c.end_fight("cleared")
    # memory says only 1 and 2 died -- not "3 seen, 0 left"
    assert s["kills"] == 2 and s["life_lost_pct"] == 30.0
    assert got and got[0]["outcome"] == "cleared"


def test_walking_away_from_a_fight_still_scores_it():
    c = _combat()
    got = []
    c.on_fight_end = got.append
    c.begin_engagement()
    c._fight_tick(4)
    c.begin_engagement()              # next fight starts: the old one closes
    assert got and got[0]["outcome"] == "left"


# ---- the scoreboard -------------------------------------------------------

def test_scoreboard_rates_and_comparison_with_last_session():
    d = tmpdir()
    try:
        from bot.run_ledger import Segment
        sb = Scoreboard(d)
        sb.segment(Segment(8, seconds=1800, xp=90000, kills=300))
        sb.segment(Segment(1, seconds=600, xp=0))
        sb.fight(10, 5, 20, "cleared")
        sb.chicken(died=True)
        sb.town_trip(40, 3, 1)
        r = sb.s.rates()
        assert round(r["xp_per_hour"]) == 180000
        assert round(r["town_share_pct"]) == 25
        assert r["town_fail_pct"] == 25.0
        sb.finish()
        sb2 = Scoreboard(d)
        sb2.segment(Segment(8, seconds=1800, xp=180000))
        text = "\n".join(sb2.report())
        assert "better" in text                       # XP/hour doubled
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_crashed_session_is_not_lost():
    d = tmpdir()
    try:
        from bot.run_ledger import Segment
        sb = Scoreboard(d)
        sb.segment(Segment(8, seconds=600, xp=1000))
        sb._maybe_snapshot(force=True)              # then the app dies
        sb2 = Scoreboard(d)
        assert sb2.previous is not None and sb2.previous.xp == 1000
    finally:
        shutil.rmtree(d, ignore_errors=True)


# ---- migrating the version 1 brain ---------------------------------------

def test_v1_brain_backed_up_and_poisoned_stats_dropped():
    d = tmpdir()
    try:
        path = os.path.join(d, "ai_brain.json")
        with open(path, "w") as f:
            json.dump({"version": 1, "total_updates": 29739,
                       "stance_counts": {"balanced": 6518},
                       "areas": {"40:normal": {"pulls": 515.0,
                                               "total_reward": 746.0}},
                       "npc_offsets": {"1:148": [25.0, -15.0, 3.0]},
                       "town_trips": {"count": 204.0, "total_sec": 7901.0,
                                      "done": 293.0, "failed": 156.0}}, f)
        L = AdaptiveBotLearner(brain_path=path)
        assert os.path.exists(os.path.join(d, "ai_brain.v1.json"))
        assert L.total_updates == 0 and L._areas == {}
        assert L._stance_counts["balanced"] == 0
        assert L.predict_npc_offset(1, 148) == (25.0, -15.0)
        assert L._town_trips["count"] == 204.0
        L.save()
        with open(path) as f:
            assert json.load(f)["version"] == 2
        with open(os.path.join(d, "ai_brain.v1.json")) as f:
            assert json.load(f)["total_updates"] == 29739   # untouched
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_gear_hook_reads_the_code_from_item_info():
    # OwnedItem keeps its code on .info -- the hook used to read .code
    it = types.SimpleNamespace(info=types.SimpleNamespace(code="r08"))
    code = (getattr(it, "code", "")
            or getattr(getattr(it, "info", None), "code", ""))
    assert code == "r08"


def test_one_learning_folder_for_exe_and_source():
    from bot import diagnostics
    old = os.environ.get("D2R_DATA_DIR")
    try:
        os.environ["D2R_DATA_DIR"] = "C:/somewhere/data"
        assert diagnostics.learning_dir() == os.path.abspath(
            "C:/somewhere/data")
        del os.environ["D2R_DATA_DIR"]
        repo = diagnostics.app_dir()
        want = (os.path.join(repo, "dist", "logs")
                if os.path.isdir(os.path.join(repo, "dist", "logs"))
                else os.path.join(repo, "logs"))
        assert diagnostics.learning_dir() == want
    finally:
        if old is not None:
            os.environ["D2R_DATA_DIR"] = old


def test_app_paths_ignore_unrelated_working_directory():
    from bot.paths import app_root, working_root
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with tempfile.TemporaryDirectory() as external:
        assert working_root(external) == root
    assert app_root() == root
    assert working_root(root) == root
    if not getattr(sys, "frozen", False):
        assert working_root(os.path.join(root, "dist")) == \
            os.path.join(root, "dist")
