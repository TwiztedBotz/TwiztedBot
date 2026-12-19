"""
Waypoint travel: from town straight to the waypoint nearest the goal.

The menu (user screenshots 2026-11-15 16:23, 1920x1080, Act I tab):

    title "WAYPOINT" at (256..412, 44..74)        -> menu open
    Act tabs along y 135, 100 px apart from x 137 (only "I" seen so far)
    rows: y = 192 + 71.25 * i, text from x 210, icon at x 140

A row's state is read from its pixels:

    gold text (R - B > 40)            -> active, can travel there
    blue icon  (B - R > 60)           -> the waypoint we are standing on
    grey text, empty circle            -> not activated yet

So no waypoint list has to be kept by hand: every time the menu is open
its rows say which ones this character has. They are also remembered
(progress.json) so the bot only walks to the town waypoint when it will
use it.

Travel is checked in memory: the level changes to the chosen one. Any
failure (menu not seen, no level change) means walking, and no further
waypoint attempts for a few minutes.

Input is clicks only: the waypoint, the act tab, the row, and Space to
close the menu when not travelling.
"""

from __future__ import annotations

import time
from typing import Callable, Dict, List, Optional, Sequence

import numpy as np

from ..logkit import get_logger

logger = get_logger("memory.d2r_waypoints")

# Waypoint lists in menu order, by act (Levels.txt ids).
WAYPOINT_LEVELS: Dict[int, List[int]] = {
    1: [1, 3, 4, 5, 6, 27, 29, 32, 35],
    2: [40, 48, 42, 57, 43, 44, 52, 74, 46],
    3: [75, 76, 77, 78, 79, 80, 81, 83, 101],
    4: [103, 106, 107],
    5: [109, 111, 112, 113, 115, 123, 117, 118, 129],
}
LEVEL_ACT = {lvl: act for act, lvls in WAYPOINT_LEVELS.items()
             for lvl in lvls}

# menu geometry at 1920x1080
TITLE_BOX = (200, 20, 470, 100)          # x0, y0, x1, y1 searched for title
TITLE_MIN = 0.80
TAB_X0, TAB_PITCH, TAB_Y = 137, 100, 135
ROW_Y0, ROW_PITCH = 192.0, 71.25
ROW_TEXT = (205, 440)                    # x range of the name
ROW_CLICK_X = 330
ICON_BOX = (122, 158)                    # x range of the icon
GOLD_MIN = 80                            # gold text pixels
BLUE_MIN = 300                           # blue icon pixels

WP_COST = 1          # hops a waypoint trip "costs" (walk to it, load)
RETRY_SEC = 300.0    # after a failure, walk for this long


def row_y(i: int, k: float = 1.0) -> int:
    return int(round((ROW_Y0 + ROW_PITCH * i) * k))


def menu_open(img: Optional[np.ndarray], template: Optional[np.ndarray],
              k: float = 1.0) -> bool:
    if img is None or template is None:
        return False
    import cv2
    x0, y0, x1, y1 = (int(v * k) for v in TITLE_BOX)
    roi = img[y0:y1, x0:x1]
    t = template
    if k != 1.0:
        t = cv2.resize(template, None, fx=k, fy=k)
    if roi.shape[0] < t.shape[0] or roi.shape[1] < t.shape[1]:
        return False
    res = cv2.matchTemplate(roi, t, cv2.TM_CCOEFF_NORMED)
    return float(res.max()) >= TITLE_MIN


def row_states(img: np.ndarray, act: int, k: float = 1.0) -> Dict[int, str]:
    """level -> "here" | "active" | "locked" for the act's rows."""
    out: Dict[int, str] = {}
    for i, lvl in enumerate(WAYPOINT_LEVELS.get(act, [])):
        y = row_y(i, k)
        h = int(10 * k)
        txt = img[y - h:y + h, int(ROW_TEXT[0] * k):int(ROW_TEXT[1] * k)]
        txt = txt.astype(np.int32)
        b, r = txt[..., 0], txt[..., 2]
        bright = txt.mean(axis=2) > 90
        gold = int((((r - b) > 40) & bright).sum()) if txt.size else 0
        ih = int(18 * k)
        icon = img[y - ih:y + ih, int(ICON_BOX[0] * k):int(ICON_BOX[1] * k)]
        icon = icon.astype(np.int32)
        blue = int(((icon[..., 0] - icon[..., 2]) > 60).sum()) \
            if icon.size else 0
        if blue >= BLUE_MIN * k * k:
            out[lvl] = "here"
        elif gold >= GOLD_MIN * k * k:
            out[lvl] = "active"
        else:
            out[lvl] = "locked"
    return out


def rows_image(img: np.ndarray, k: float = 1.0) -> np.ndarray:
    """The name column of all nine rows: what changes when the act tab
    changes (every act's waypoints have other names)."""
    y0 = int((ROW_Y0 - 20) * k)
    y1 = int((ROW_Y0 + ROW_PITCH * 8 + 20) * k)
    return img[y0:y1, int(ROW_TEXT[0] * k):int(ROW_TEXT[1] * k)]


# the rows count as changed when this share of their pixels changed by more
# than TAB_PIXEL_DIFF in a colour channel (the same tab twice: none do)
TAB_PIXEL_DIFF = 40
TAB_CHANGED_SHARE = 0.003


def tab_changed(before: np.ndarray, after: np.ndarray,
                k: float = 1.0) -> bool:
    """Did the click on another act's tab show that act? An act the
    character has not reached has no tab to open: the menu stays on the
    current act, the same rows under other names. 2026-12-19 11:23 ET the
    Act 2 rows were read as Act 3 (Kurast Docks .. Travincal "active"),
    which made Act 2 look finished."""
    a = rows_image(before, k).astype(np.int16)
    b = rows_image(after, k).astype(np.int16)
    if a.shape != b.shape or a.size == 0:
        return True
    d = np.abs(a - b)
    moved = (d.max(axis=2) if d.ndim == 3 else d) > TAB_PIXEL_DIFF
    return float(moved.mean()) > TAB_CHANGED_SHARE


def _level_act(level: Optional[int]) -> Optional[int]:
    if level in LEVEL_ACT:
        return LEVEL_ACT[level]
    try:
        from .d2r_map import act_of
        return act_of(level)
    except Exception:
        return None


def choose(here: int, target: int, available: Sequence[int],
           route_len: Callable[[int, int], Optional[int]]) -> Optional[int]:
    """The waypoint that saves the most hops on the way to target, or None
    when walking is as good. Supports cross-act waypoint travel."""
    here_act = _level_act(here)
    target_act = _level_act(target)
    if target_act is None:
        return None
    walk = route_len(here, target) if here_act == target_act else None
    best, best_cost = None, (walk if walk is not None else 10 ** 6)
    for w in available:
        if w == here or LEVEL_ACT.get(w) != target_act:
            continue
        d = 0 if w == target else route_len(w, target)
        if d is None:
            continue
        cost = d + WP_COST
        if cost < best_cost:
            best, best_cost = w, cost
    return best


class WaypointTravel:
    """town: MemTown (walk_to, _click_world, _grab, close_panels,
    wait_until). known/remember: the character's active waypoints for the
    current difficulty (None = never read)."""

    def __init__(self, reader, nav, town,
                 known: Callable[[], Optional[set]],
                 remember: Callable[[set], None],
                 template: Optional[np.ndarray] = None,
                 interrupted: Optional[Callable[[], bool]] = None,
                 clock: Callable[[], float] = time.monotonic):
        self.r = reader
        self.nav = nav
        self.town = town
        self.known = known
        self.remember = remember
        self.template = template
        self.interrupted = interrupted or (lambda: False)
        self.clock = clock
        self.k = getattr(town, "k", 1.0)
        self._walk_until = -1e9
        self._skip: Dict[tuple, float] = {}

    # ---- the menu --------------------------------------------------------
    def read_menu(self, img, act: int) -> Optional[Dict[int, str]]:
        if not menu_open(img, self.template, self.k):
            return None
        states = row_states(img, act, self.k)
        active = {lvl for lvl, s in states.items() if s != "locked"}
        old = self.known() or set()
        others = {w for w in old if LEVEL_ACT.get(w) != act}
        if active | others != old:
            logger.info("WAYPOINTS (act %d): %s", act,
                        ", ".join(_name(w) for w in sorted(active)) or "none")
        self.remember(active | others)
        return states

    def forget_act(self, act: int) -> None:
        """The act's waypoints are not there after all: off the record."""
        old = set(self.known() or ())
        keep = {w for w in old if LEVEL_ACT.get(w) != act}
        if keep != old:
            logger.info("WAYPOINTS (act %d): taken off the record (%s)", act,
                        ", ".join(_name(w) for w in sorted(old - keep)))
            self.remember(keep)

    def seen_menu(self, img, level: Optional[int]) -> None:
        """The object sweep opened a menu (new waypoint): learn from it."""
        act = LEVEL_ACT.get(level) if level is not None else None
        if act is not None:
            try:
                self.read_menu(img, act)
            except Exception as exc:
                logger.debug("waypoint menu read failed: %s", exc)
            if level in LEVEL_ACT:
                try:
                    cur = set(self.known() or ())
                    if level not in cur:
                        cur.add(level)
                        self.remember(cur)
                except Exception as exc:
                    logger.debug("waypoint remember failed: %s", exc)

    # ---- one navigation step --------------------------------------------
    def step(self, here: int, target: int):
        """Called by the navigator in town (or at a field waypoint). Returns a
        NavResult after a waypoint trip, or None to walk."""
        from .d2r_nav import NavResult, route_len
        now = self.clock()
        if now < self._walk_until or self._skip.get((here, target), -1e9) > now:
            return None
        here_act = _level_act(here)
        target_act = _level_act(target) or here_act
        if here_act is None or target_act is None:
            return None
        known = self.known()
        if known is None:
            guess = set(WAYPOINT_LEVELS[target_act])
        elif target_act != here_act and not any(
                LEVEL_ACT.get(w) == target_act for w in known) and \
                self._skip.get((target_act, "checked"), -1e9) <= now:
            guess = set(known) | set(WAYPOINT_LEVELS[target_act])
        else:
            guess = known
        dest = choose(here, target, sorted(guess), route_len)
        if dest is None:
            self._skip[(here, target)] = now + 600.0
            return None
        from .d2r import UNIT_OBJECT
        from .d2r_objects import WAYPOINTS
        logger.info("WAYPOINT: going to the %s waypoint for %s (%s)",
                    _name(here), _name(dest),
                    "known active" if known is not None else
                    "checking which are active")
        if not self.town.walk_to(UNIT_OBJECT, set(WAYPOINTS), near=7.0,
                                 timeout=25.0):
            return self._fail("could not reach the town waypoint")
        states = None
        for attempt in range(3):
            if self.interrupted():
                return None
            u, p = self.town._nearest(UNIT_OBJECT, set(WAYPOINTS))
            if u is None:
                return self._fail("town waypoint not in memory")
            self.town._click_world(u.x, u.y, up=22)
            if self.town.wait_until(lambda: menu_open(
                    self.town._grab(), self.template, self.k), 3.0, 0.2):
                time.sleep(0.25)
                states = self.read_menu(self.town._grab(), here_act)
                if states is not None:
                    break
        if states is None:
            return self._fail("the waypoint menu did not open")
        if target_act != here_act:
            before = self.town._grab()
            self.town.input.click(int((TAB_X0 + TAB_PITCH * (target_act - 1))
                                      * self.k), int(TAB_Y * self.k))
            time.sleep(0.3)
            after = self.town._grab()
            self._skip[(target_act, "checked")] = now + 600.0
            if before is not None and after is not None and \
                    menu_open(after, self.template, self.k) and \
                    not tab_changed(before, after, self.k):
                logger.info("WAYPOINT: the Act %d tab did not open -- Act %d "
                            "is not reached yet in this difficulty; walking",
                            target_act, target_act)
                self.forget_act(target_act)
                self.town.close_panels()
                self._skip[(here, target)] = now + 600.0
                return None
            if after is not None and menu_open(after, self.template, self.k) \
                    and any(v == "here" for v in row_states(
                        after, target_act, self.k).values()):
                # standing at a waypoint of another act: still this act's tab
                logger.info("WAYPOINT: the Act %d tab shows where the "
                            "character stands -- not that act; walking",
                            target_act)
                self.forget_act(target_act)
                self.town.close_panels()
                self._skip[(here, target)] = now + 600.0
                return None
            states = self.read_menu(after, target_act)
            if states is None:
                self.town.close_panels()
                return self._fail("could not read the target act waypoint tab")
        known = self.known() or set()
        dest = choose(here, target, sorted(known), route_len)
        if dest is None or states.get(dest) != "active":
            logger.info("WAYPOINT: nothing closer than walking -- walking")
            self.town.close_panels()
            self._skip[(here, target)] = now + 600.0
            return None
        if target_act == here_act and target_act != 1:
            self.town.input.click(int((TAB_X0 + TAB_PITCH * (target_act - 1))
                                      * self.k), int(TAB_Y * self.k))
            time.sleep(0.3)
        row = WAYPOINT_LEVELS[target_act].index(dest)
        self.town.input.click(int(ROW_CLICK_X * self.k), row_y(row, self.k))
        if not self.town.wait_until(lambda: self.nav.area() == dest, 8.0, 0.2):
            self.town.close_panels()
            return self._fail(f"clicked {_name(dest)} but the level did not "
                              f"change")
        logger.info("WAYPOINT: %s -> %s", _name(here), _name(dest))
        return NavResult("moved", True, detail=f"waypoint to {_name(dest)}")

    def _fail(self, why: str):
        logger.warning("WAYPOINT: %s -- walking for %.0f min", why,
                       RETRY_SEC / 60)
        self._walk_until = self.clock() + RETRY_SEC
        return None


def _name(level: int) -> str:
    try:
        from .d2r_map import level_name
        return level_name(level)
    except Exception:
        return str(level)
