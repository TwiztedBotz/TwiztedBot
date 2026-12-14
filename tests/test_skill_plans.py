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
          plan_key_for(NS(build="blizzard", build_override="hammerdin"))
          == "blizzard")


def test_level_24_is_fire_ball_not_blizzard():
    fire, bliz = fire_ball_plan(), blizzard_plan()
    check("Blizzard plan: level 24 is Blizzard", at(bliz, 24) == ["blizzard"])
    check("Fire Ball plan: level 24 is Fire Ball",
          at(fire, 24) == ["fire_ball"], at(fire, 24))
    check("same first 23 levels (a character that followed either fits)",
          [(s.at_level, s.skill) for s in fire if s.at_level < 24]
          == [(s.at_level, s.skill) for s in bliz if s.at_level < 24])
    check("no cold skill past 23 in the fire plan",
          not any(s.skill in ("blizzard", "ice_blast", "glacial_spike",
                              "ice_bolt", "cold_mastery", "frozen_orb")
                  for s in fire if s.at_level >= 24))
    check("every skill in the plan has a place on the tree",
          all(s.skill in SORC_SKILLS for s in fire))
    check("registered", SKILL_PLANS["fire_ball"] is fire_ball_plan)


def test_use_build_switches_the_plan():
    from bot.progression import ProgressionManager
    pm = ProgressionManager.__new__(ProgressionManager)
    pm.plan_key, pm.plan = "blizzard", blizzard_plan()
    check("switch to fire_ball", pm.use_build("fire_ball")
          and pm.plan_key == "fire_ball" and at(pm.plan, 24) == ["fire_ball"])
    check("same build again: no change", not pm.use_build("fire_ball"))
    check("a build without a plan: no change", not pm.use_build("hammerdin")
          and pm.plan_key == "fire_ball")


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
    print("\nALL PASS" if not FAILS else f"\n{len(FAILS)} FAILED: {FAILS}")
    sys.exit(1 if FAILS else 0)
