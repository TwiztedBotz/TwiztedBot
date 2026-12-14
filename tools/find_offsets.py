"""
Interactive offset discovery.

    python tools/find_offsets.py

What it needs from you: a character standing in game, and a willingness to
lose and regain some life a few times. The tool reads your life percentage
off the orb and watches which memory addresses move with it.

Run it as Administrator. D2R runs at a higher integrity level than a normal
user process, so OpenProcess fails without elevation.
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bot.config import load_or_default
from bot.logkit import setup, get_logger
from bot.memory.discovery import OffsetDiscovery
from bot.memory.process import MemoryReadError, attach_to_game
from bot.memory import winapi
from bot.vision import ScreenCapture, Telemetry

logger = get_logger("find_offsets")

BANNER = """
================================================================
 D2R offset discovery
================================================================
 Finds the life and mana addresses by correlating memory against
 what your orbs show on screen.

 Before you start:
   * Be IN GAME with a character, not at the menu.
   * Use an OFFLINE single player character.
   * Have the life orb clearly visible and not covered by any
     overlay or notification.
   * The screen reader must already be calibrated, or the
     ground truth it provides is wrong and so is everything
     derived from it.
================================================================
"""


def ask(prompt: str) -> str:
    try:
        return input(prompt)
    except (EOFError, KeyboardInterrupt):
        print()
        sys.exit(1)


def main() -> int:
    setup()
    print(BANNER)

    if not winapi.IS_WINDOWS:
        print("This tool only runs on Windows.")
        return 1
    if not winapi.is_admin():
        print("WARNING: not running as Administrator. OpenProcess will very "
              "likely fail.\n")

    cfg = load_or_default()
    capture = ScreenCapture()
    size = capture.monitor_size()
    if size:
        cfg.apply_resolution(*size)
    vision = Telemetry(cfg, capture)

    if cfg.hp_globe_full_pixels == 0:
        print("WARNING: the globes are not calibrated, so the percentages "
              "this tool trusts as ground truth are estimates.")
        print("         Calibrate in the GUI first for a reliable result.\n")

    hp = vision.read_hp()
    mana = vision.read_mana()
    print(f"Screen reader currently sees: life {hp:.1f}%  mana {mana:.1f}%")
    if hp <= 0.0:
        print("\nLife reads 0% -- the orb region is wrong, or you are not in "
              "game. Fix that first; everything here depends on it.")
        return 1
    if ask("Does that match your orbs? [y/N] ").strip().lower() != "y":
        print("Recalibrate the regions in the GUI, then come back.")
        return 1

    try:
        handle = attach_to_game(require_offline=False)
    except MemoryReadError as exc:
        print(f"\nCould not attach: {exc}")
        return 1

    module = handle.main_module
    print(f"\nAttached to {module.name} at 0x{module.base:X} "
          f"({module.size / 1048576:.1f} MiB)\n")

    discovery = OffsetDiscovery(handle, vision)

    print("Sweeping memory for plausible life and mana values.")
    print("This reads a few hundred MiB and takes a little while...")
    life_count, mana_count = discovery.sweep()
    print(f"  life: {life_count} candidates")
    print(f"  mana: {mana_count} candidates\n")
    if life_count == 0:
        print("Nothing found. Are you actually in game?")
        return 1

    discovery.sample()
    print("Baseline taken.\n")
    print("Now change your life and mana a few times. Take a hit, drink a "
          "potion, cast some spells.")
    print("Bigger swings narrow it down faster -- aim for at least 15% "
          "between samples.\n")

    round_number = 0
    while True:
        round_number += 1
        ask(f"[round {round_number}] Change your life/mana, then press "
            f"Enter (or type 'done'): ")
        discovery.sample()
        life_left, mana_left = discovery.narrow()
        print(f"  life: {life_left} candidates    mana: {mana_left} "
              f"candidates\n")
        if round_number >= 3 and life_left <= 400:
            if ask("Enough samples to try resolving. Continue sampling? "
                   "[y/N] ").strip().lower() != "y":
                break
        if round_number >= 8:
            break

    print("\nLooking for (current, maximum) pairs that predict the orb...")
    profile = discovery.resolve(build_chains=True)

    if not profile.tier_a_ready:
        print("\nCould not pin down a reliable pair.")
        print("Most common causes: too few samples, swings too small, or the "
              "orb calibration is off.")
        print("Try again with bigger life swings and more rounds.")
        return 1

    # Tier A is in hand; Tier B falls out of it without more sampling.
    print("\nDeriving the unit layout (monsters, positions) from the life "
          "address...")
    try:
        from bot.memory.unit_discovery import UnitDiscovery
        life_chain = profile.get_chain("life")
        life_addr = life_chain.resolve(handle, module.base) if life_chain else None
        if life_addr:
            disc = UnitDiscovery(handle, life_addr, module.name, module.base,
                                 module.size)
            unit_result = disc.derive()
            if unit_result.ok and disc.apply_to(profile):
                print(f"  Unit layout derived: {unit_result.describe()}")
                print("  Monsters will now be read from the game's unit list "
                      "instead of detected from pixels.")
            else:
                print(f"  Could not derive the unit layout: "
                      f"{unit_result.reason}")
                print("  Tier A still works; enemy detection stays on the "
                      "vision path.")
    except Exception as exc:
        print(f"  Unit discovery failed ({exc}); continuing with Tier A.")

    print("\nValidating against the screen...")
    if not discovery.validate(rounds=5, pause=1.0):
        print("\nValidation failed -- NOT saving. These offsets disagree with "
              "your orbs, which means they are not what we think they are.")
        return 1

    # Discover input offsets for memory-based input injection
    print("\nDiscovering input offsets (key state, mouse position)...")
    try:
        from bot.memory.input_inject import discover_input_offsets
        input_result = discover_input_offsets(handle, module.base, min_key_score=0.7)
        key_candidates = input_result.get("key_state", [])
        mouse_candidates = input_result.get("mouse_xy", [])
        
        if key_candidates:
            best_key = key_candidates[0]
            profile.input.key_state_addr = best_key["addr"]
            print(f"  Key state: 0x{best_key['addr']:X} (score {best_key['score']:.2f})")
        else:
            print("  No key state buffer found (input injection will be unavailable)")
            
        if mouse_candidates:
            best_mouse = mouse_candidates[0]
            profile.input.mouse_x_addr = best_mouse["x_addr"]
            profile.input.mouse_y_addr = best_mouse["y_addr"]
            print(f"  Mouse X: 0x{best_mouse['x_addr']:X}, Y: 0x{best_mouse['y_addr']:X}")
        else:
            print("  No mouse position found (input injection will be unavailable)")
            
        if profile.input.complete():
            print("  Input offsets complete -- memory input injection available")
        else:
            print("  Input offsets incomplete -- memory input injection unavailable")
    except Exception as exc:
        print(f"  Input offset discovery failed: {exc}")
        print("  Memory input injection will be unavailable")

    path = os.path.join("profiles", "offsets.json")
    profile.save(path)
    print(f"\nSaved to {path}")
    print(f"Status: {profile.status()}")
    print("\nThe bot will pick this up automatically on next start and show "
          "'memory' as its telemetry source.")
    print("If D2R updates, this profile is rejected automatically and the "
          "bot falls back to screen reading. Re-run this tool after a patch.")
    handle.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
