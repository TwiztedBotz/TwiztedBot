"""Questing vs leveling: what the planner picks, and why."""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from bot.planner import CharProgress, Progression, next_objective  # noqa: E402

FAILS = []


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if detail else ""))
    if not cond:
        FAILS.append(name)


prog = Progression()
cp = CharProgress()
cp.mark_done("blood_raven")             # killed 2026-11-15, merc not hired

o = next_objective(5, prog, cp)
check("first: collect Blood Raven's reward (free merc) from Kashya",
      o.kind == "claim" and o.quest == "blood_raven", o.describe())

cp.claimed.append(cp.key("blood_raven"))
o = next_objective(5, prog, cp)
check("level 5: Den of Evil is due (skill point)",
      o.kind == "quest" and o.quest == "den_of_evil", o.describe())

o = next_objective(5, prog, cp, can_do=set())
check("...but if the bot cannot enter caves yet: level in Cold Plains",
      o.kind == "farm" and o.area == 3 and "den_of_evil" in o.reason,
      o.describe())

o = next_objective(7, prog, cp, can_do=set())
check("level 7: Stony Field", o.area == 4, o.describe())

o = next_objective(5, prog, cp, ready=False, ready_why="no healing potions")
check("not ready beats everything: town", o.kind == "town", o.describe())

for q in ("den_of_evil", "cain", "countess", "tools_of_the_trade"):
    cp.mark_done(q)
    cp.claimed.append(cp.key(q))
o = next_objective(15, prog, cp)
check("level 15, side quests done: Andariel", o.kind == "boss"
      and o.quest == "andariel", o.describe())
o = next_objective(13, prog, cp)
check("level 13: not yet Andariel, level in Catacombs 3", o.kind == "farm"
      and o.area == 36, o.describe())

cp.mark_done("andariel")
o = next_objective(18, prog, cp)
check("Act 2 unlocked: the Horadric Cube first", o.quest == "horadric_cube",
      o.describe())
cp.mark_claimed("horadric_cube")
o = next_objective(18, prog, cp)
check("Act 2 unlocked, level 18: Radament", o.quest == "radament",
      o.describe())

cp.failed[cp.key("radament")] = 3
o = next_objective(18, prog, cp)
check("a quest that failed 3 times is skipped", o.quest != "radament",
      o.describe())

print("\n%d failures" % len(FAILS))
sys.exit(1 if FAILS else 0)
