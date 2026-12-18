"""
Memory-verified point spending (enabled by the user 2026-11-15 03:21).
A simulated game only spends a point when the click lands on the button
measured from the user's own screen, and only while the right panel is open.
"""

import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from bot.config import BotConfig                                   # noqa: E402
from bot.progression import (ProgressionManager, SORC_SKILLS,       # noqa: E402
                             UICoords, choose_skills, choose_stats,
                             StatPlan, SKILL_PLANS)

FAILS = []


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if detail else ""))
    if not cond:
        FAILS.append(name)


class Game:
    """Level 3 Testsorc: Str 15 Dex 25 Vit 10 Ene 35, 5 stat + 1 skill pts."""
    def __init__(self, ui):
        self.ui = ui
        self.s = {0: 15, 1: 35, 2: 25, 3: 10, 4: 5, 5: 1, 12: 3}
        self.tree_open = self.char_open = False
        self.tab = 2
        self.clicks = []

    # input controller surface
    def press_key(self, k, with_shift=False):
        if k == "t":
            self.tree_open = not self.tree_open
        if k == "c":
            self.char_open = not self.char_open

    def click(self, x, y, button="left"):
        self.clicks.append((x, y))
        if self.tree_open:
            for i, (tx, ty) in enumerate(self.ui.tree_tabs):
                if abs(x - tx) < 20 and abs(y - ty) < 15:
                    self.tab = i
                    return
            for name, slot in SORC_SKILLS.items():
                sx, sy = self.ui.skill_plus_xy(slot)
                if slot.tree == self.tab and abs(x - sx) < 25 \
                        and abs(y - sy) < 25 and self.s[5] > 0:
                    self.s[5] -= 1
                    self.learned = name
                    return
        if self.char_open:
            for stat, sid in (("strength", 0), ("dexterity", 2),
                              ("vitality", 3), ("energy", 1)):
                bx, by = (277, {0: 244, 2: 393, 3: 542, 1: 634}[sid])
                if abs(x - bx) < 15 and abs(y - by) < 15 and self.s[4] > 0:
                    self.s[4] -= 1
                    self.s[sid] += 1
                    return

    def stats(self):
        return dict(self.s)


cfg = BotConfig()
_real_sleep = time.sleep
time.sleep = lambda s: None
try:
    # 1. Off by default: nothing is clicked
    g = Game(UICoords())
    pm = ProgressionManager(cfg, g)
    pm.mem_stats = g.stats
    pm.spend_all(3)
    check("auto-spend OFF: no clicks, points untouched",
          not g.clicks and g.s[4] == 5 and g.s[5] == 1)

    # 2. On: level 3 spends exactly what the game reports
    cfg.auto_spend_points = True
    g = Game(UICoords())
    pm = ProgressionManager(cfg, g)
    pm.mem_stats = g.stats
    n = pm.spend_all(3)
    check("level 3: 1 skill + 5 stat points spent, all confirmed",
          n == 6 and g.s[4] == 0 and g.s[5] == 0, f"n={n} s={g.s}")
    check("the skill point went to Charged Bolt (Blizzard guide, level 3)",
          getattr(g, "learned", None) == "charged_bolt")
    check("stats: 2 to Strength (15->17), 3 to Vitality (10->13)",
          g.s[0] == 17 and g.s[3] == 13 and g.s[2] == 25, str(g.s))
    check("panels closed afterwards", not g.tree_open and not g.char_open)

    # 3. Wrong button positions: stops instead of clicking blind
    bad = UICoords()
    bad.stat_plus = {k: (424, v) for k, v in
                     {"strength": 272, "dexterity": 342, "vitality": 452,
                      "energy": 522}.items()}      # the OLD wrong numbers
    g = Game(UICoords())
    pm = ProgressionManager(cfg, g, ui=bad)
    pm.mem_stats = g.stats
    pm.spend_all(3)
    stat_clicks = [c for c in g.clicks if c[0] == 424]
    check("wrong stat buttons: gives up after a retry, no click storm",
          len(stat_clicks) == 2 and g.s[4] == 5, f"{len(stat_clicks)} clicks")
    check("...and the panel is still closed", not g.char_open)
finally:
    time.sleep = _real_sleep

# 4. Choosers
plan = SKILL_PLANS["blizzard"]()      # the Icy Veins leveling table
check("choose_skills: level 6 with 2 points -> Frost Nova + Static Field",
      choose_skills(plan, 6, 2) == ["frost_nova", "static_field"],
      str(choose_skills(plan, 6, 2)))
check("choose_skills: a quest point extra takes the previous plan step",
      choose_skills(plan, 3, 2) == ["charged_bolt", "charged_bolt"])
sp = StatPlan()
check("choose_stats: Strength reaches 60 eventually, never more than 2/batch",
      choose_stats({0: 59, 2: 25}, sp, 5) == ["strength", "dexterity",
                                              "vitality", "vitality",
                                              "vitality"],
      str(choose_stats({0: 59, 2: 25}, sp, 5)))
check("choose_stats: targets met -> all Vitality",
      choose_stats({0: 60, 2: 35}, sp, 5) == ["vitality"] * 5)

print()
print("ALL PASS" if not FAILS else f"{len(FAILS)} FAILED")
sys.exit(1 if FAILS else 0)
