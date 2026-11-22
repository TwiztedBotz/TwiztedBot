"""D2R main-menu navigation.

Drives the pre-game screens (main menu -> character select -> difficulty ->
create game) using template matching.  Each step is a template name; the
navigation engine clicks the centre of the first match.

The flow depends on:
  * offline / online  (cfg.memory_offline_confirmed)
  * character name    (logs/character.json, or cfg.auto_new_game_character)
  * difficulty        (CharProgress.difficulty: 0=normal, 1=nightmare, 2=hell)
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import List, Optional, Tuple

logger = logging.getLogger("d2r.menu_nav")


# Template names (PNG files in templates/ui/)
T_TITLE_SCREEN     = "ui/title_screen"
T_MAIN_MENU        = "ui/main_menu"
T_OFFLINE          = "ui/offline"
T_ONLINE           = "ui/online"
T_CHARACTER_SELECT = "ui/character_select"
T_CHARACTER_SLOT   = "ui/character_slot"
T_PLAY             = "ui/play"
T_DIFFICULTY_NORMAL     = "ui/difficulty_normal"
T_DIFFICULTY_NIGHTMARE  = "ui/difficulty_nightmare"
T_DIFFICULTY_HELL       = "ui/difficulty_hell"
T_CREATE_GAME      = "ui/create_game"

# Difficulty name -> template
DIFFICULTY_TEMPLATES = {
    "normal":    T_DIFFICULTY_NORMAL,
    "nightmare": T_DIFFICULTY_NIGHTMARE,
    "hell":      T_DIFFICULTY_HELL,
}

# Difficulty index -> template
DIFFICULTY_INDEX_TEMPLATES = {
    0: T_DIFFICULTY_NORMAL,
    1: T_DIFFICULTY_NIGHTMARE,
    2: T_DIFFICULTY_HELL,
}

# Measured from live 1920x1080 D2R clicks (Nightmare y=524, Hell y=589..596; 68px pitch)
DIFFICULTY_FALLBACK_Y = {
    "normal":    456,
    "nightmare": 524,
    "hell":      592,
}

# Native D2R offline difficulty selection modal shortcuts
DIFFICULTY_HOTKEYS = {
    "normal":    "r",   # noRmal
    "nightmare": "n",   # Nightmare
    "hell":      "h",   # Hell
}


@dataclass
class NavStep:
    """One step in the menu navigation sequence."""
    template: str               # template name to find
    description: str            # human-readable label for logging
    wait_after: float = 0.5    # seconds to sleep after clicking
    optional: bool = False      # skip if template not found
    # Alternative templates: try each in order, click the first match
    alternatives: List[str] = field(default_factory=list)
    # Fixed screen coordinates: if set, click these instead of template matching
    fixed_x: Optional[int] = None
    fixed_y: Optional[int] = None
    # Fallback coordinates at 1920x1080 when template is not captured
    fallback_x: Optional[int] = None
    fallback_y: Optional[int] = None
    # Optional vertical offset (in 1080p pixels) applied to template matches
    offset_y: int = 0
    # Optional keyboard shortcut tried when template is uncaptured
    hotkey: Optional[str] = None


def is_loading_screen(frame) -> bool:
    """True when `frame` looks like D2R's black/door loading screen."""
    if frame is None or not hasattr(frame, "shape"):
        return False
    shape = getattr(frame, "shape", ())
    if len(shape) < 2 or shape[0] < 100 or shape[1] < 200:
        return False
    import cv2

    h, w = int(shape[0]), int(shape[1])
    if len(shape) >= 3 and shape[2] >= 3:
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    else:
        gray = frame
    top75 = float(gray[:int(h * 0.75), :].mean())
    if top75 < 8.0:
        return True
    left = float(gray[int(h * 0.10):int(h * 0.75), :int(w * 0.18)].mean())
    right = float(gray[int(h * 0.05):int(h * 0.75), int(w * 0.80):].mean())
    return left < 6.0 and right < 6.0


def detect_ingame_difficulty(frame) -> Optional[str]:
    """Read D2R's top-right in-game HUD text to infer normal/nightmare/hell.

    When clock (L1) and area name (L2) appear in parchment-gold text at the
    top-right edge, D2R omits line 3 in Normal and prints DIFFICULTY: NIGHTMARE
    or DIFFICULTY: HELL on line 3. Returns None on menus or loading screens.
    """
    if frame is None or not hasattr(frame, "shape"):
        return None
    shape = getattr(frame, "shape", ())
    if len(shape) != 3 or shape[2] < 3 or shape[0] < 100 or shape[1] < 300:
        return None
    import cv2
    import numpy as np

    h, w = int(shape[0]), int(shape[1])
    k = w / 1920.0
    y0, y1 = int(30 * k), int(120 * k)
    x0, x1 = int(1580 * k), int(1905 * k)
    if y1 <= y0 or x1 <= x0 or y1 > h or x1 > w:
        return None
    roi = frame[y0:y1, x0:x1]
    hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)
    mask = (
        (hsv[:, :, 0] >= 18) & (hsv[:, :, 0] <= 28)
        & (hsv[:, :, 1] >= 80) & (hsv[:, :, 1] <= 135)
        & (hsv[:, :, 2] >= 115)
    )

    def _band(by0: float, by1: float) -> Tuple[int, float, float]:
        sub = mask[int(by0 * k):int(by1 * k), :]
        cnt = int(sub.sum())
        if cnt == 0:
            return 0, 0.0, 0.0
        cols = np.where(sub.any(axis=0))[0]
        width = float(cols.max() - cols.min() + 1)
        rx = float(x0 + cols.max())
        return cnt, width, rx

    area_scale = k * k
    l1_cnt, l1_w, l1_rx = _band(5, 28)
    l2_cnt, _, l2_rx = _band(30, 53)
    if (
        l1_cnt < 160 * area_scale
        or not (60 * k <= l1_w <= 125 * k)
        or l1_rx < 1875 * k
        or l2_cnt < 100 * area_scale
        or l2_rx < 1875 * k
    ):
        return None

    l3_cnt, l3_w, l3_rx = _band(55, 78)
    if l3_cnt < 60 * area_scale:
        return "normal"
    if l3_rx < 1875 * k:
        return None
    if 125 * k <= l3_w <= 192 * k:
        return "hell"
    if 192 * k < l3_w <= 285 * k:
        return "nightmare"
    return None


def build_navigation_steps(
    offline: bool,
    char_name: str = "",
    difficulty: str = "normal",
    normal_completed: bool = False,
) -> List[NavStep]:
    """Build the ordered list of navigation steps for a character rejoin.

    Args:
        offline: True for offline characters, False for online
        char_name: character name (for logging; clicking uses template match)
        difficulty: "normal" | "nightmare" | "hell"
        normal_completed: if True, show difficulty select screen

    Returns:
        Ordered list of NavStep objects.
    """
    steps = []

    # 0. Title screen: click through "PRESS ANY KEY TO BEGIN" if present
    #    (skip if Play button is already visible). Uses T_TITLE_SCREEN rather
    #    than T_MAIN_MENU so we never accidentally click Credits on the sidebar.
    steps.append(NavStep(
        template=T_TITLE_SCREEN,
        description="Main menu",
        wait_after=0.5,
        optional=True,
        fallback_x=960,
        fallback_y=540,
    ))

    # 1. Main menu: select Offline or Online
    if offline:
        steps.append(NavStep(
            template=T_OFFLINE,
            description="Select Offline",
            wait_after=0.8,
            optional=True,
            fallback_x=1790,
            fallback_y=50,
        ))
    else:
        steps.append(NavStep(
            template=T_ONLINE,
            description="Select Online",
            wait_after=0.8,
            optional=True,
            fallback_x=1625,
            fallback_y=50,
        ))

    # 2. Character select: click the top character slot directly
    #    (do NOT click ui/character_select, which sits on the Create New area).
    steps.append(NavStep(
        template=T_CHARACTER_SLOT,
        description="Select character (top slot)",
        wait_after=0.5,
        optional=True,
        fixed_x=1725,   # center of the top slot at 1920x1080
        fixed_y=124,
    ))

    # 3. Play button (fixed coordinates at 1920x1080: center x=960 Offline,
    #    x=875 Online, y=970 dead-center on the PLAY button).
    steps.append(NavStep(
        template=T_PLAY,
        description="Play",
        wait_after=1.2,
        fixed_x=960 if offline else 875,
        fixed_y=970,
    ))

    # 4. Difficulty select (shown when normal is completed or diff != normal)
    if normal_completed or difficulty != "normal":
        diff_template = DIFFICULTY_TEMPLATES.get(difficulty)
        diff_y = DIFFICULTY_FALLBACK_Y.get(difficulty, 456)
        if diff_template:
            steps.append(NavStep(
                template=diff_template,
                description=f"Select {difficulty.title()} difficulty",
                wait_after=0.6,
                optional=True,
                fallback_x=960,
                fallback_y=diff_y,
                hotkey=DIFFICULTY_HOTKEYS.get(difficulty) if offline else None,
            ))

    # 5. Create game (online lobby only; offline enters directly after Play)
    steps.append(NavStep(
        template=T_CREATE_GAME,
        description="Create Game",
        wait_after=0.0,   # caller waits for player in memory
        optional=True,
    ))

    return steps


def select_difficulty_now(
    difficulty: str,
    find_template,
    click_func,
    press_key_func,
    grab_func,
    screen_size: Tuple[int, int] = (1920, 1080),
    in_game_check=None,
    try_num: int = 1,
) -> bool:
    """Attempt one selection on D2R's difficulty modal (template -> hotkey -> click)."""
    if in_game_check is not None and in_game_check():
        return False
    frame = grab_func()
    if is_loading_screen(frame):
        return False

    diff = difficulty if difficulty in DIFFICULTY_TEMPLATES else "normal"
    tpl = DIFFICULTY_TEMPLATES[diff]
    k = screen_size[0] / 1920.0 if screen_size and screen_size[0] else 1.0

    match = find_template(tpl)
    if match is not None:
        logger.info("MENU NAV retry %d: Select %s difficulty (score %.0f%% at %d,%d)",
                    try_num, diff.title(), match.score * 100, match.x, match.y)
        click_func(match.x, match.y)
        return True

    hotkey = DIFFICULTY_HOTKEYS.get(diff)
    if hotkey and press_key_func is not None:
        logger.info("MENU NAV retry %d: Select %s difficulty (hotkey '%s')",
                    try_num, diff.title(), hotkey)
        press_key_func(hotkey)
        time.sleep(0.45)
        if (in_game_check is not None and in_game_check()) \
                or is_loading_screen(grab_func()):
            return True

    fx = int(round(960 * k))
    fy = int(round(DIFFICULTY_FALLBACK_Y.get(diff, 456) * k))
    logger.info("MENU NAV retry %d: Select %s difficulty (fallback click at %d,%d)",
                try_num, diff.title(), fx, fy)
    click_func(fx, fy)
    return True


def execute_navigation(
    steps: List[NavStep],
    find_template,
    click_func,
    grab_func,
    should_stop,
    screen_size: Tuple[int, int] = (1920, 1080),
    timeout_per_step: float = 15.0,
    press_key_func=None,
    in_game_check=None,
) -> bool:
    """Execute a sequence of navigation steps.

    Args:
        steps: ordered list of NavStep
        find_template: callable(name) -> Optional[Match]  (uses cached templates)
        click_func: callable(x, y) -> None
        grab_func: callable() -> Optional[np.ndarray]  (screen capture)
        should_stop: callable() -> bool
        screen_size: (width, height)
        timeout_per_step: seconds to wait for each template to appear
        press_key_func: optional callable(key) -> None for difficulty hotkeys
        in_game_check: optional callable() -> bool checked for difficulty step

    Returns:
        True if all steps completed, False otherwise.
    """
    k = screen_size[0] / 1920.0 if screen_size and screen_size[0] else 1.0
    diff_templates = set(DIFFICULTY_TEMPLATES.values())

    for i, step in enumerate(steps, 1):
        if should_stop():
            return False

        is_diff_step = step.template in diff_templates
        if is_diff_step and in_game_check is not None and in_game_check():
            logger.info("MENU NAV %d/%d: %s (skipped -- already in game)",
                        i, len(steps), step.description)
            continue

        # Fixed-coordinate step: click directly without template matching
        if step.fixed_x is not None and step.fixed_y is not None:
            fx, fy = int(round(step.fixed_x * k)), int(round(step.fixed_y * k))
            logger.info("MENU NAV %d/%d: %s (fixed click at %d,%d)",
                        i, len(steps), step.description, fx, fy)
            click_func(fx, fy)
            if step.wait_after > 0:
                time.sleep(step.wait_after)
            continue

        deadline = time.monotonic() + timeout_per_step
        matched = False
        while time.monotonic() < deadline and not should_stop():
            frame = grab_func()
            if frame is None:
                time.sleep(0.25)
                continue

            # If we are already on Character Select (Play is visible), skip the
            # title-screen click so we don't click the center character model.
            if step.template in (T_TITLE_SCREEN, T_MAIN_MENU) \
                    and find_template(T_PLAY) is not None:
                logger.info("MENU NAV %d/%d: %s (skipped -- Play already visible)",
                            i, len(steps), step.description)
                matched = True
                break

            match = find_template(step.template)
            if match is None and step.alternatives:
                for alt in step.alternatives:
                    match = find_template(alt)
                    if match is not None:
                        break

            if match is not None:
                cx = match.x
                cy = match.y + int(round(step.offset_y * k))
                logger.info("MENU NAV %d/%d: %s (score %.0f%% at %d,%d)",
                            i, len(steps), step.description,
                            match.score * 100, cx, cy)
                click_func(cx, cy)
                if step.wait_after > 0:
                    time.sleep(step.wait_after)
                matched = True
                break

            if step.hotkey and press_key_func is not None:
                if is_diff_step and (
                    (in_game_check is not None and in_game_check())
                    or is_loading_screen(frame)
                ):
                    logger.info("MENU NAV %d/%d: %s (skipped -- loading/in game)",
                                i, len(steps), step.description)
                    matched = True
                    break
                logger.info("MENU NAV %d/%d: %s (hotkey '%s')",
                            i, len(steps), step.description, step.hotkey)
                press_key_func(step.hotkey)
                wait_s = max(step.wait_after, 0.5) if step.wait_after > 0 else 0.5
                time.sleep(wait_s)
                if (in_game_check is not None and in_game_check()) \
                        or is_loading_screen(grab_func()):
                    matched = True
                    break
                if step.fallback_x is not None and step.fallback_y is not None:
                    fx = int(round(step.fallback_x * k))
                    fy = int(round(step.fallback_y * k))
                    logger.info("MENU NAV %d/%d: %s (fallback click after hotkey at %d,%d)",
                                i, len(steps), step.description, fx, fy)
                    click_func(fx, fy)
                    if step.wait_after > 0:
                        time.sleep(step.wait_after)
                matched = True
                break

            if step.fallback_x is not None and step.fallback_y is not None:
                fx = int(round(step.fallback_x * k))
                fy = int(round(step.fallback_y * k))
                logger.info("MENU NAV %d/%d: %s (fallback click at %d,%d)",
                            i, len(steps), step.description, fx, fy)
                click_func(fx, fy)
                if step.wait_after > 0:
                    time.sleep(step.wait_after)
                matched = True
                break

            if step.optional:
                # Don't wait full timeout for optional steps
                time.sleep(0.5)
                break

            time.sleep(0.25)

        if not matched and not step.optional:
            logger.warning("MENU NAV %d/%d: '%s' not found within %.0fs",
                           i, len(steps), step.description, timeout_per_step)
            return False

    return True