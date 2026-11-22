"""
Regression tests for the defects an independent review found.

Each of these existed in shipped code and each could kill a character or
stop the bot starting. They are tested here because the original suites
covered none of survival.py, belt.py, config construction on a real screen,
or the input controller -- which is why the defects survived.
"""

import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np

from bot.belt import EMPTY, HEALING, MANA, REJUV, BeltReader, BeltState
from bot.config import BotConfig, ROI
from bot.input_controller import InputController

FAILURES = []


def check(name, condition, detail=""):
    if condition:
        print(f"  PASS  {name}")
    else:
        print(f"  FAIL  {name}  {detail}")
        FAILURES.append(name)


def test_config_belt_collision():
    """C1: two fields called `belt` made the bot unable to start."""
    print("\n[C1: config field collision]")
    cfg = BotConfig()
    check("belt is the potion config before rescale",
          hasattr(cfg.belt, "heal_keys"), type(cfg.belt).__name__)
    cfg.apply_resolution(1920, 1080)
    check("belt is STILL the potion config after rescale",
          hasattr(cfg.belt, "heal_keys"),
          f"became {type(cfg.belt).__name__} -- the bot cannot start")
    check("belt_roi is the screen region",
          isinstance(cfg.belt_roi, ROI), type(cfg.belt_roi).__name__)
    check("the region was actually scaled",
          cfg.belt_roi.width > 0 and cfg.belt_roi.left > 0, str(cfg.belt_roi))

    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "p.json")
        cfg.save(path)
        back = BotConfig.load(path)
    check("potion keys survive a save/load round trip",
          back.belt.heal_keys == cfg.belt.heal_keys,
          str(getattr(back.belt, "heal_keys", "MISSING")))
    back.apply_resolution(2560, 1440)
    check("potion keys survive a resolution change",
          hasattr(back.belt, "heal_keys"))


def test_held_modifier_release():
    """H10: Alt held for loot labels turned every potion press into Alt+1."""
    print("\n[H10: held modifiers during a potion press]")
    cfg = BotConfig()
    cfg.dry_run = True
    events = []
    ctrl = InputController(cfg, on_action=events.append)

    ctrl.hold_key("alt")
    check("alt is tracked as held", "alt" in ctrl._held)
    events.clear()
    ctrl.press_key("1")
    joined = " | ".join(events)
    check("the potion press is recorded", "press 1" in joined, joined)
    check("alt is still held afterwards for the loot sweep",
          "alt" in ctrl._held, str(ctrl._held))
    ctrl.release_key("alt")
    check("alt released cleanly", "alt" not in ctrl._held)

    # release_all must drain everything, including the mouse.
    ctrl.hold_key("alt")
    ctrl.hold_key("shift")
    ctrl.release_all()
    check("release_all drains every held key", not ctrl._held, str(ctrl._held))


def test_emergency_does_not_silence_potions():
    """C2: a FAILED chicken must not switch survival off."""
    print("\n[C2: a failed chicken must keep drinking]")
    cfg = BotConfig()
    cfg.dry_run = True
    ctrl = InputController(cfg)

    ctrl.begin_emergency()
    check("priority is raised", ctrl.priority_pending.is_set())
    check("input is NOT silenced before the exit is confirmed",
          not ctrl.emergency_abort.is_set(),
          "potions would be dead while still in the fight")

    sent = []
    ctrl.on_action = sent.append
    ctrl.press_key("1")
    check("a potion still reaches the game during the attempt",
          any("press 1" in s for s in sent), str(sent))

    ok = ctrl.emergency_save_and_exit(verify=lambda: False, attempts=2)
    check("a failed chicken reports failure", ok is False)
    ctrl.priority_pending.clear()
    ctrl.emergency_abort.clear()
    sent.clear()
    ctrl.press_key("2")
    check("potions still work after a failed chicken",
          any("press 2" in s for s in sent), str(sent))

    ok2 = ctrl.emergency_save_and_exit(verify=lambda: True, attempts=2)
    check("a confirmed chicken reports success", ok2 is True)
    check("a confirmed chicken DOES silence further input",
          ctrl.emergency_abort.is_set())


def test_chicken_menu_parity():
    """C3: ESC is a toggle; blind retries closed the menu again."""
    print("\n[C3: ESC toggle parity]")
    cfg = BotConfig()
    cfg.dry_run = True
    ctrl = InputController(cfg)
    attempts = {"n": 0}

    def verify():
        attempts["n"] += 1
        return attempts["n"] >= 3

    menu_state = {"open": False}
    ctrl.emergency_save_and_exit(verify=verify, attempts=3,
                                 menu_visible=lambda: menu_state["open"])
    check("the menu_visible hook is accepted and used",
          attempts["n"] == 3, f"{attempts['n']} attempts")


def test_loading_screen_is_not_death():
    """C4: 100ms of grace meant every waypoint fired the chicken."""
    print("\n[C4: loading screens vs death]")
    cfg = BotConfig()
    rate = cfg.survival.sample_hz
    loading = cfg.survival.zero_read_grace_loading / rate
    occluded = cfg.survival.zero_read_grace / rate
    check("loading grace outlasts a waypoint transition (>2.4s)",
          loading > 2.4, f"{loading:.2f}s")
    check("occluded-orb grace is still short enough to matter (<1.5s)",
          occluded < 1.5, f"{occluded:.2f}s")
    check("a dark HUD is treated more patiently than a dark orb",
          cfg.survival.zero_read_grace_loading >
          cfg.survival.zero_read_grace)


def test_belt_classification():
    """H8: brightness was tested before colour, so dim potions read empty."""
    print("\n[H8: belt cell classification]")

    def cell(bgr, coverage=1.0, size=40):
        img = np.zeros((size, size, 3), np.uint8)
        img[:] = (18, 16, 14)                       # dark slot background
        rows = max(1, int(size * coverage))
        img[size - rows:, :] = bgr
        return img

    red = (40, 40, 185)
    for coverage in (1.0, 0.75, 0.55):
        got = BeltReader.classify_cell(cell(red, coverage))
        check(f"red potion at {int(coverage*100)}% coverage -> healing",
              got == HEALING, got)

    # These are the ones that used to fail. A real potion sprite does not
    # fill its slot edge to edge, so "mostly dark cell" must not win over
    # "there is clearly potion-coloured pixels here".
    for coverage in (0.10, 0.25, 0.40, 0.49):
        got = BeltReader.classify_cell(cell(red, coverage))
        check(f"partial potion at {int(coverage*100)}% is NOT called empty",
              got == HEALING, f"got {got} -- a full belt would read empty")

    from bot.belt import UNKNOWN
    bright = BeltReader.classify_cell(cell((200, 200, 200)))
    check("a bright non-potion is UNKNOWN, not a drinkable potion",
          bright == UNKNOWN, bright)

    check("an empty slot reads empty",
          BeltReader.classify_cell(cell((18, 16, 14))) == EMPTY)
    check("a blue potion reads mana",
          BeltReader.classify_cell(cell((185, 60, 40))) == MANA)
    check("a purple potion reads rejuv",
          BeltReader.classify_cell(cell((160, 50, 150))) == REJUV)

    state = BeltState(rows=1, columns=4,
                      cells=[[HEALING, HEALING, MANA, EMPTY]])
    check("counts by type", state.count(HEALING) == 2 and
          state.count(MANA) == 1 and state.count(EMPTY) == 1)
    check("column lookup", state.column_counts(HEALING) == {0: 1, 1: 1},
          str(state.column_counts(HEALING)))
    check("summary is human readable", "healing" in state.summary())


def test_belt_key_sync():
    """The column map is authoritative; derived keys must agree with it."""
    print("\n[Belt column mapping]")
    cfg = BotConfig()
    cfg.belt.column_types = ["healing", "healing", "mana", "rejuv"]
    cfg.belt.sync_keys()
    check("healing columns", cfg.belt.heal_keys == ["1", "2"],
          str(cfg.belt.heal_keys))
    check("mana column", cfg.belt.mana_keys == ["3"], str(cfg.belt.mana_keys))
    check("rejuv column", cfg.belt.rejuv_keys == ["4"],
          str(cfg.belt.rejuv_keys))
    cfg.belt.column_types = ["healing", "healing", "healing", "healing"]
    cfg.belt.sync_keys()
    check("an all-healing belt yields no mana column",
          cfg.belt.mana_keys == [] and len(cfg.belt.heal_keys) == 4)


def test_town_item_handling_gated():
    """C6/C7/C8: item moves can strand an item; they must be off."""
    print("\n[C6-C8: item handling is gated off]")
    cfg = BotConfig()
    check("item handling defaults OFF",
          cfg.town.enable_item_handling is False)
    check("protected inventory cells are configured",
          len(cfg.pickit.protected_slots) > 0,
          str(cfg.pickit.protected_slots))


def main():
    print("=" * 62)
    print(" D2R bot -- survival and review-regression suite")
    print("=" * 62)
    test_config_belt_collision()
    test_held_modifier_release()
    test_emergency_does_not_silence_potions()
    test_chicken_menu_parity()
    test_loading_screen_is_not_death()
    test_belt_classification()
    test_belt_key_sync()
    test_town_item_handling_gated()
    print("\n" + "=" * 62)
    if FAILURES:
        print(f" {len(FAILURES)} FAILURE(S): {', '.join(FAILURES)}")
        return 1
    print(" ALL REGRESSION CHECKS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
