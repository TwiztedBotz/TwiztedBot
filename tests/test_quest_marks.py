"""
"Mark not done" on the Setup tab must stick (user, 2026-12-19 11:29 ET: "the
quest tab mark done or not done isnt allowing me to mark quests not done").

What happened, from the log: at 11:21 ET the bot gave up the Arcane
Sanctuary and was sent to farm the Spider Forest (Act 3) although Act 2 was
not finished. At the Lut Gholein waypoint it clicked the Act 3 tab, which
does not open before Act 3 is reached, and read the Act 2 rows as Act 3
("WAYPOINTS (act 3): Kurast Docks ... Travincal"). With an Act 3 waypoint
on record, the act guess (CharProgress.sync_for_character -- the game's
quest log is not readable) marked every Act 2 main quest done, and did it
again a moment after each "Mark not done".
"""

import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import cv2                                                       # noqa: E402

from bot.memory import d2r_waypoints as W                        # noqa: E402
from bot.planner import (CharProgress, Progression, current_act,  # noqa: E402
                         pick_farm_area, DEFAULT_FARM)

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_waypoints import TOWN, make                            # noqa: E402

ACT3_FAKE = [75, 76, 77, 79, 80, 81, 83]
ACT12 = [1, 3, 4, 5, 6, 27, 29, 32, 35, 40, 42, 43, 44, 48, 52, 74]


def sparky():
    cp = CharProgress(difficulty=1)
    for q in ("den_of_evil", "andariel", "radament", "tainted_sun"):
        cp.mark_claimed(q)
    cp.set_waypoints(ACT12 + ACT3_FAKE)
    return cp


def test_mark_not_done_survives_the_act_guess():
    prog = Progression()
    cp = sparky()
    for q in ("summoner", "arcane_sanctuary", "duriel"):
        cp.set_done(q, False)
    cp.sync_for_character(prog, 51, act=2, keep_quest="auto")
    assert not cp.is_done("summoner")
    assert not cp.is_done("arcane_sanctuary")
    assert not cp.is_done("duriel")
    # a quest the user did not mark is still guessed as before
    assert cp.is_done("horadric_staff")


def test_the_mark_is_kept_in_the_file():
    cp = sparky()
    cp.set_done("summoner", False)
    path = os.path.join(tempfile.mkdtemp(), "progress_x.json")
    cp.save(path)
    back = CharProgress.load(path)
    assert back.manual == {"nightmare:summoner": False}
    back.sync_for_character(Progression(), 51, act=2)
    assert not back.is_done("summoner")
    # marking it done again is also the user's word
    back.set_done("summoner", True)
    assert back.is_claimed("summoner") and back.manual["nightmare:summoner"]


def test_an_unknown_field_does_not_empty_the_record():
    path = os.path.join(tempfile.mkdtemp(), "progress_y.json")
    with open(path, "w") as f:
        json.dump({"difficulty": 1, "done": ["nightmare:andariel"],
                   "something_new": 1}, f)
    cp = CharProgress.load(path)
    assert cp.is_done("andariel")


def test_farming_stays_in_the_acts_reached():
    cp = CharProgress(difficulty=1)
    cp.mark_claimed("andariel")
    prog = Progression()
    assert current_act(prog, cp) == 2
    # Nightmare level 51: the table says Spider Forest (76, Act 3)
    assert pick_farm_area(DEFAULT_FARM, 1, 51) == 76
    area = pick_farm_area(DEFAULT_FARM, 1, 51, max_act=2)
    assert area == 65                      # Ancient Tunnels, Act 2
    assert pick_farm_area(DEFAULT_FARM, 1, 51, max_act=3) == 76


def test_an_act_tab_that_does_not_open_is_not_read():
    t, nav, town, store = make(known={1, 3, 40, 42, 48})
    res = t.step(1, 43)                    # Far Oasis, Act 2, from Act 1
    assert res is None                     # walk
    assert store["wp"] == {1, 3}           # the Act 2 "waypoints" are gone
    assert town.closed >= 1 and nav.level == 1


def test_tab_change_seen_in_the_rows():
    assert not W.tab_changed(TOWN, TOWN.copy())
    other = TOWN.copy()
    r = W.rows_image(other)
    r[:] = 255 - r
    assert W.tab_changed(TOWN, other)


def test_through_the_journals_portal_the_summoner_is_done():
    # 2026-12-19 13:02 ET: through the portal, then the waypoint back to the
    # Arcane Sanctuary to look for a Summoner already dead
    import types
    from bot.fsm import BotEngine
    from bot.quests import arcane_sanctuary_stage, QuestFacts
    e = BotEngine.__new__(BotEngine)
    cp = CharProgress(difficulty=1)
    cp.set_done("summoner", False)                     # the user's old mark
    e._char_progress = cp
    e._progress_path = os.path.join(tempfile.mkdtemp(), "p.json")
    where = {"area": 74}
    e.mem_nav = types.SimpleNamespace(area=lambda: where["area"],
                                      move_toward=lambda *a, **k: None)
    e.d2r = types.SimpleNamespace(player=lambda: types.SimpleNamespace(
        x=100.0, y=100.0))

    def enter(portal, arrived, wait=6.0):
        where["area"] = 46                             # Canyon of the Magi
        return arrived()
    e.mem_objects = types.SimpleNamespace(enter=enter)
    e._plan_objective = lambda: None
    stage = arcane_sanctuary_stage(QuestFacts(area=74, codes=set(),
                                              steps={"drognan", "jerhyn"}))
    portal = types.SimpleNamespace(x=101.0, y=100.0, cls=60)
    assert e._quest_portal("arcane_sanctuary", stage, portal)
    assert cp.is_done("summoner") and "nightmare:summoner" not in cp.manual


def test_once_the_game_log_is_read_it_replaces_the_marks():
    from bot.memory.d2r_quests import QUEST_WORD
    cp = sparky()
    for q in ("summoner", "arcane_sanctuary", "duriel"):
        cp.set_done(q, False)
    cp.manual["normal:gidbinn"] = True                  # another difficulty
    assert cp.drop_marks(QUEST_WORD) == ["nightmare:arcane_sanctuary",
                                         "nightmare:duriel",
                                         "nightmare:summoner"]
    assert cp.manual == {"normal:gidbinn": True}
    # the game's log then decides: Summoner done, Seven Tombs not
    cp.apply_quest_log({"summoner", "arcane_sanctuary"}, set(),
                       set(QUEST_WORD))
    assert cp.is_done("summoner") and not cp.is_done("duriel")


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
