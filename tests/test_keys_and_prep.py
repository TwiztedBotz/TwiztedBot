"""
Bot control keys vs the game's own keys, and the town-prep throttle.

2026-11-15: the user's start key F10 also faded the minimap (D2R binds
F9-F12 to the automap), and TOWN_PREP opened the inventory every ~4 s.
"""

import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from bot.config import (BotConfig, GAME_KEYS, Hotkeys,          # noqa: E402
                        duplicate_skill_keys, fix_control_keys)
from bot.fsm import BotEngine                                   # noqa: E402

FAILS = []


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if detail else ""))
    if not cond:
        FAILS.append(name)


k = Hotkeys()
check("default control keys are not game keys",
      not ({k.probe, k.pause, k.kill, k.kill_alt} & GAME_KEYS),
      f"{k.probe} {k.pause} {k.kill} {k.kill_alt}")
check("F9-F12 and V (minimap) are known game keys",
      {"f9", "f10", "f11", "f12", "v"} <= GAME_KEYS)

raw = BotConfig().to_dict()
raw["keys"].update({"probe": "f9", "pause": "f10", "kill": "f12",
                    "kill_alt": "end"})
cfg = BotConfig.from_dict(raw)
check("an old profile with F9/F10/F12 is moved to INSERT/HOME/END",
      (cfg.keys.probe, cfg.keys.pause, cfg.keys.kill)
      == ("insert", "home", "end"), str(cfg.control_key_changes))
check("the move is reported", len(cfg.control_key_changes) == 3)
check("a key the game does not use is left alone",
      cfg.keys.kill_alt == "end")
k2 = Hotkeys(pause="scroll lock")
check("custom non-game control keys survive", not fix_control_keys(k2)
      and k2.pause == "scroll lock")

check("memory reading is on by default", BotConfig().memory_enabled)

k3 = Hotkeys(town_portal="f8", battle_command="f8")
check("Town Portal and Battle Command on one key is a clash",
      any("town_portal" in c for c in duplicate_skill_keys(k3)))
check("...unless CTA is off (its keys are unused)",
      not duplicate_skill_keys(k3, ignore=("battle_orders",
                                           "battle_command")))


class Pick:
    items_picked = 0


class E:
    INVENTORY_RECHECK_SEC = BotEngine.INVENTORY_RECHECK_SEC
    _inventory_check_due = BotEngine._inventory_check_due

    def __init__(self):
        self.pickit = Pick()


e = E()
check("inventory is looked at once at startup", e._inventory_check_due())
e._inv_checked = (time.monotonic(), 0)
check("...not again on the next 4-second run", not e._inventory_check_due())
e.pickit.items_picked = 1
check("...but again after picking something up", e._inventory_check_due())
e._inv_checked = (time.monotonic() - 601, 1)
check("...and every 10 minutes", e._inventory_check_due())

print()
print("ALL PASS" if not FAILS else f"{len(FAILS)} FAILED: {FAILS}")
sys.exit(1 if FAILS else 0)
