"""
The skill plan follows the build set on the Setup tab.

User, 2026-12-13 20:49: "the bot is trying to select blizzard" -- Sparky, a
Fire Ball sorceress (build set on the Setup tab), was handed the default
Blizzard plan, whose step at level 24 is Blizzard. The respec to cold
comes later; until then a Fire Ball character puts points into fire.
"""

import os
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bot.progression import (SKILL_PLANS, SORC_SKILLS,          # noqa: E402
                             blizzard_plan, fire_ball_plan, plan_key_for)

FAILS = []
NS = types.SimpleNamespace


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name
          + (f"  [{detail}]" if detail else ""))
    if not cond:
        FAILS.append(name)


def at(plan, level):
    return [s.skill for s in plan if s.at_level == level]


def test_fire_ball_build_gets_the_fire_plan():
    check("Setup tab build fire_ball -> the Fire Ball plan",
          plan_key_for(NS(build="blizzard", build_override="fire_ball"))
          == "fire_ball")
    check("no override -> cfg.build", plan_key_for(
        NS(build="orb", build_override="auto")) == "orb")
    check("an override without a plan of its own -> cfg.build",
          plan_key_for(NS(build="blizzard", build_override="hydra"))
          == "blizzard")


def test_level_24_is_fire_ball_not_blizzard():
    # 2026-12-17: the plans come from the build guides (bot/build_guides.py)
    fire, bliz = SKILL_PLANS["fire_ball"](), SKILL_PLANS["blizzard"]()
    check("Blizzard plan: level 24 is Blizzard", at(bliz, 24) == ["blizzard"],
          at(bliz, 24))
    check("Fire Ball plan: level 24 is Fire Ball",
          at(fire, 24) == ["fire_ball"], at(fire, 24))
    check("no cold damage skill in the fire plan",
          not any(s.skill in ("blizzard", "ice_blast", "glacial_spike",
                              "ice_bolt", "cold_mastery", "frozen_orb")
                  for s in fire))
    check("every skill in the plan has a place on the tree",
          all(s.skill in SORC_SKILLS for s in fire))
    check("registered: the Fire Ball guide's plan",
          [(x.at_level, x.skill) for x in fire] ==
          [(x.at_level, x.skill) for x in fire_ball_guide()])


def fire_ball_guide():
    from bot.progression import guide_plan
    return guide_plan("fire_ball")


def test_use_build_switches_the_plan():
    from bot.progression import ProgressionManager
    pm = ProgressionManager.__new__(ProgressionManager)
    pm.plan_key, pm.plan = "blizzard", blizzard_plan()
    check("switch to fire_ball", pm.use_build("fire_ball")
          and pm.plan_key == "fire_ball" and at(pm.plan, 24) == ["fire_ball"])
    check("same build again: no change", not pm.use_build("fire_ball"))
    check("a build without a plan: no change", not pm.use_build("hydra")
          and pm.plan_key == "fire_ball")


def _engine(plan_key, prof):
    from bot import fsm
    from bot.progression import ProgressionManager
    e = fsm.BotEngine.__new__(fsm.BotEngine)
    pm = ProgressionManager.__new__(ProgressionManager)
    pm.plan_key, pm.plan = plan_key, SKILL_PLANS[plan_key]()
    e.progression = pm
    e._follow_build(prof)
    return pm


def _prof(level, unspent, build, skills, overridden=""):
    from bot.memory.d2r import SORC_SKILL_IDS
    sk = [NS(id=SORC_SKILL_IDS[n], hard=h, cls=1) for n, h in skills.items()]
    return NS(class_id=1, level=level, unspent=unspent, build=build,
              build_name=build, overridden=overridden, skills=sk)


SPARKY = {"fire_bolt": 8, "fire_ball": 9, "warmth": 1, "ice_bolt": 1,
          "frozen_armor": 1, "static_field": 1, "telekinesis": 1,
          "ice_blast": 1, "teleport": 1, "glacial_spike": 1}


def test_sparky_without_blizzard_follows_fire_ball():
    pm = _engine("blizzard", _prof(24, 0, "fire_ball", SPARKY))
    check("level 24, point spent in Fire Ball, none in Blizzard: the Fire "
          "Ball plan (no Blizzard click at 25)", pm.plan_key == "fire_ball")


def test_blizzard_plan_character_at_24_keeps_its_plan():
    # 2026-12-17: the Blizzard guide (Icy Veins) levels on Charged Bolt and
    # Nova, not fire: a fire-levelled character detected as Fire Ball takes
    # the Fire Ball guide, which holds all its points.
    cold = dict(SPARKY, fire_ball=7)
    pm = _engine("blizzard", _prof(24, 1, "fire_ball", cold))
    check("level 24, fire points, detected 'Fire Ball': the Fire Ball "
          "guide", pm.plan_key == "fire_ball")
    pm = _engine("blizzard", _prof(25, 0, "blizzard",
                                   dict(cold, blizzard=2)))
    check("detected Blizzard: stays", pm.plan_key == "blizzard")


def test_setup_tab_build_still_wins():
    pm = _engine("blizzard", _prof(10, 0, "fire_ball", {"fire_bolt": 9},
                                   overridden="build"))
    check("override: its plan at once", pm.plan_key == "fire_ball")


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
    print("\nALL PASS" if not FAILS else f"\n{len(FAILS)} FAILED: {FAILS}")
    sys.exit(1 if FAILS else 0)
