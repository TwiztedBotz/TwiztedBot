"""
The town trip, driven by memory and verified in memory.

Learned from the user's walkthrough on 2026-11-15 (docs/TOWN_UI.md):
  buy = right-click the vendor item     sell = Ctrl + left-click
  equip / potion to belt = Shift + left-click
  stash -> bag (and bag -> stash) = Ctrl + left-click
  Charsi: Repair All is the bottom-right hammer of the vendor panel
  NPC menu: title, Talk, Trade (or Trade/Repair), ... Cancel
  Space closes every panel (never Esc: that is the user's emergency stop
  for screen capture, and opens the game menu)

Every action is checked against memory before the next one: a sale must
remove the item from the inventory list, a purchase must add one and cost
gold, an equip must move the item to its slot, a repair must restore
durability. Nothing is reported done because nothing crashed.
"""

from __future__ import annotations

import json
import math
import os
import time
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np

from ..logkit import get_logger
from .. import tuning
from ..gear import BuildProfile, Decision, GearPlan, plan_gear
from ..belt_plan import BeltLayout, BeltView, bag_to_belt_ok, landing_column
from ..readiness import SupplyNeeds, plan_supplies
from .d2r import D2RReader, OBJ_STASH, UNIT_MONSTER, UNIT_OBJECT
from .d2r_items import (CHARM_TYPES, Inventory, MODE_BELT,
                        MODE_EQUIP, OwnedItem, cursor_item, items_of,
                        merc_items, stash_proxies, stash_tab_counts,
                        stash_tab_slots, store_item_groups,
                        unit_copies, vendor_items)

logger = get_logger("town.mem")

# ---- screen geometry at 1920x1080 (measured on the user's captures) --------
BAG_GRID = (1299.6, 522.2, 56.7, 56.4)       # x0, y0, cell w, cell h
STASH_GRID = (51.4, 127.9, 56.7, 56.8)
VENDOR_GRID = (51.4, 135.8, 56.7, 57.2)
VENDOR_TABS = [(119, 113), (264, 113), (409, 113), (554, 113)]
STASH_TABS = {"personal": (105, 105), "shared": (218, 105), "gems": (331, 105),
              "materials": (444, 105), "runes": (556, 105)}
REPAIR_ALL = (538, 770)                       # bottom-right hammer
GROUND_SPOT = (480, 600)                      # visible ground left of the bag
NPC_BODY_UP = 55                              # click the body, not the feet
# Spots on an NPC to click (right, up from the feet, 1080p pixels), and the
# screen box of a character standing in front of it (sprites lower on the
# screen are drawn over it). 2026-11-24: Fara's menu did not open on the
# first click 29 times in 19 visits -- the bot and its mercenary stood in
# front of her and took the click.
NPC_CLICK_SPOTS = ((0, NPC_BODY_UP), (0, 35), (0, 75), (-18, 45), (18, 45),
                   (0, 95))
SPRITE_HALF_W, SPRITE_H, SPRITE_FOOT = 30, 135, 8
NPC_COVER_RANGE = 8.0                           # world units round the NPC
TOWN_ACT = {1: 1, 40: 2, 75: 3, 103: 4, 109: 5}   # town level -> act

# Town NPCs (monster class) and what they do (Act 1 + Act 2)
NPCS = {
    "akara": {"cls": 148, "sells": {"hp", "mp", "tsc", "isc", "tbk", "ibk"}},
    "cain": {"cls": 146, "sells": set()},
    "charsi": {"cls": 154, "repair": True, "sells": {"belt"}},
    "gheed": {"cls": 147, "sells": set()},
    "kashya": {"cls": 150, "sells": set()},
    "warriv": {"cls": 155, "sells": set()},
    # Act 2 (Lut Gholein)
    "atma": {"cls": 176, "sells": set()},
    "drognan": {"cls": 177, "sells": {"hp", "mp", "tsc", "isc", "tbk", "ibk"}},
    "fara": {"cls": 178, "repair": True, "sells": {"belt"}},
    "lysander": {"cls": 202, "sells": {"hp", "mp"}},
    "greiz": {"cls": 198, "sells": set()},
    "jerhyn": {"cls": 201, "sells": set()},
    # Meshif is meshif1 (210) on his boat in Lut Gholein and meshif2 (264)
    # at the Kurast Docks (monstats.txt). 2026-12-13 21:19-21:24: "could
    # not talk" to him in Act 3 three times -- only 210 was looked for.
    "meshif": {"cls": 210, "also": (264,), "sells": set()},
    # Tyrael in Duriel's Lair (monstats tyrael1: between the Summoner, 250,
    # and Asheara, 252 -- TODO verify live). Not a town NPC.
    "tyrael_lair": {"cls": 251, "sells": set()},
    # Izual's spirit (monstats 406 "izualghost", npc): talked to where
    # Izual died, before Tyrael gives the reward
    "izual_ghost": {"cls": 406, "sells": set()},
    # Act 3 (Kurast Docks)
    "ormus": {"cls": 255, "sells": {"hp", "mp", "tsc", "isc", "tbk", "ibk"}},
    "hratli": {"cls": 253, "repair": True, "sells": {"belt"}},
    "alkor": {"cls": 254, "sells": set()},
    "asheara": {"cls": 252, "sells": set()},
    # Act 4 (Pandemonium Fortress)
    "jamella": {"cls": 405, "sells": {"hp", "mp", "tsc", "isc", "tbk", "ibk"}},
    "halbu": {"cls": 257, "repair": True, "sells": {"belt"}},
    "tyrael": {"cls": 367, "sells": set()},
    # Act 5 (Harrogath)
    "malah": {"cls": 513, "sells": {"hp", "mp", "tsc", "isc", "tbk", "ibk"}},
    "larzuk": {"cls": 511, "repair": True, "sells": {"belt"}},
    "qual_kehk": {"cls": 515, "sells": set()},
    "anya": {"cls": 512, "sells": set()},
}
# Per-act town roles: Act 2 splits potions (Lysander) and scrolls (Drognan).
ACT_NPCS = {
    1: {"potions": "akara",    "scrolls": "akara",   "repair": "charsi", "merc": "kashya"},
    2: {"potions": "drognan",  "scrolls": "drognan", "repair": "fara",   "merc": "greiz"},
    3: {"potions": "ormus",    "scrolls": "ormus",   "repair": "hratli", "merc": "asheara"},
    4: {"potions": "jamella",  "scrolls": "jamella", "repair": "halbu",  "merc": "tyrael"},
    5: {"potions": "malah",    "scrolls": "malah",   "repair": "larzuk", "merc": "qual_kehk"},
}
HEALER_NPCS = {1: "akara", 2: "fara", 3: "ormus", 4: "jamella", 5: "malah"}
# Deckard Cain per act (monstats.txt cain1-cain6): 146 Act 1, 244 Act 2,
# 245 Act 3, 246 Act 4, 520 Act 5, 265 in Tristram. 244 and 245 were
# missing: no Cain in Lut Gholein or the Kurast Docks (2026-12-13).
CAIN_CLASSES = {146, 244, 245, 246, 265, 520}
PORTAL_OBJECTS = {59, 60}
TOWN_PORTAL = 59                   # objects.txt: "Town portal"
POTION_CODES = {"hp": ["hp5", "hp4", "hp3", "hp2", "hp1"],
                "mp": ["mp5", "mp4", "mp3", "mp2", "mp1"]}


def grid_point(grid, x: int, y: int, w: int = 1, h: int = 1,
               k: float = 1.0) -> Tuple[int, int]:
    x0, y0, cw, ch = grid
    return (int((x0 + cw * (x + w / 2.0)) * k),
            int((y0 + ch * (y + h / 2.0)) * k))


def find_menu(bgr: np.ndarray, near: Optional[Tuple[int, int]] = None,
              max_dist: int = 420, expect_lines: Optional[int] = None):
    """The NPC dialogue menu: a near-black box inside a thin gold frame
    with 3+ lines of text (name, Talk, Trade or Trade/Repair, ..., Cancel).
    Returns ((x, y, w, h), [line centre y]) or None.

    2026-11-15 12:49: the first version closed small gaps in the dark mask,
    which on a night-time town bridged the 3-px frame and merged the box
    with the dark ground around it -- the menu was on screen and never
    found. The frame is now respected: the box is a dark region whose
    outline is a near-perfect rectangle.

    expect_lines: memory says a menu is up with this many lines (the name
    and each option). Then a box whose outline is cut into is accepted when
    exactly that many text lines are in it: Tyrael's menu has wings drawn
    across its frame (2026-12-14 02:07 and 06:17 ET, rectangularity
    0.42-0.57), and was missed every time."""
    import cv2
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    best = None
    loose_best = None
    for thr in (20, 14, 28, 40, 52):
        dark = (gray < thr).astype(np.uint8)
        cnts, _ = cv2.findContours(dark, cv2.RETR_CCOMP,
                                   cv2.CHAIN_APPROX_SIMPLE)
        min_rect = 0.85 if thr <= 28 else 0.78
        for c in cnts:
            x, y, w, h = cv2.boundingRect(c)
            # up to 520 wide: Asheara's menu with "Resurrect Emilio: 22680"
            # was 362 px (2026-12-19 19:09 ET) and the old 360 limit threw
            # it away -- the merc was not resurrected
            if not (90 <= w <= 520 and 80 <= h <= 420):
                continue
            rect = cv2.contourArea(c) / float(w * h)
            loose = False
            if rect < min_rect:
                if expect_lines is None:
                    continue
                hull = cv2.contourArea(cv2.convexHull(c)) / float(w * h)
                if hull < 0.8:
                    continue
                loose = True
            if thr > 28 and float(gray[y:y + h, x:x + w].mean()) > 65.0:
                continue
            if near is not None:
                cx, cy = x + w / 2, y + h / 2
                if abs(cx - near[0]) > max_dist or not (
                        near[1] - 700 < cy < near[1] + 50):
                    continue
            pad = 4 if (w > 20 and h > 20) else 0
            box = bgr[y + pad:y + h - pad, x + pad:x + w - pad].max(axis=2)
            rows = list((box > 110).sum(axis=1) > 2) + [False]
            lines, start = [], None
            for r, on in enumerate(rows):
                if on and start is None:
                    start = r
                elif not on and start is not None:
                    if r - start >= 4:
                        lines.append(y + pad + (start + r) // 2)
                    start = None
            if len(lines) < 3:
                continue
            if loose:
                # and still a menu: evenly spaced lines, a frame the screen
                # edge does not cut (14 screenshots: only Tyrael's menus pass)
                gaps = [b - a for a, b in zip(lines, lines[1:])]
                med = sorted(gaps)[len(gaps) // 2]
                even = med > 0 and max(gaps) - min(gaps) <= 0.25 * med
                inside = (x > 0 and y > 0 and x + w < bgr.shape[1]
                          and y + h < bgr.shape[0])
                if len(lines) == expect_lines and even and inside and (
                        loose_best is None or w * h > loose_best[0]):
                    loose_best = (w * h, (x, y, w, h), lines)
                continue
            score = len(lines) * 10 + rect * 10
            if best is None or score > best[0]:
                best = (score, (x, y, w, h), lines)
        if best is not None:
            break
    if best is None and loose_best is not None:
        return loose_best[1], loose_best[2]
    return None if best is None else (best[1], best[2])


# Menu options that are never the resurrect line. Tyrael's menu (Act 4, after
# Act 4 is done): Talk / Travel to Harrogath / Resurrect / Cancel -- trying
# the lines top-down clicked Travel first.
NOT_REVIVE = ("talk", "cancel", "travel", "go ", "hire", "trade", "gamble",
              "repair", "identify", "imbue", "personal", "sail", "socket")


def revive_lines(lines: List[int],
                 options: Optional[Sequence[str]] = None) -> List[int]:
    """Screen y of the menu lines to try for Resurrect, best first. With the
    game's option list (memory) and one line per option: only the options
    that are none of NOT_REVIVE. Without it: from the line above Cancel
    upward, never the name, Talk or Cancel."""
    if options and len(lines) == len(options) + 1:
        ys = [lines[i + 1] for i, opt in enumerate(options)
              if not any(opt.lower().startswith(k) or k.strip() in opt.lower()
                         for k in NOT_REVIVE)]
        if ys:
            return ys
    return list(reversed(lines[2:-1])) or lines[1:2]


@dataclass
class TownReport:
    done: List[str] = field(default_factory=list)
    failed: List[str] = field(default_factory=list)
    gold_before: int = 0
    gold_after: int = 0

    def ok(self, what: str) -> None:
        logger.info("TOWN: %s", what)
        self.done.append(what)

    def fail(self, what: str) -> None:
        logger.warning("TOWN: FAILED %s", what)
        self.failed.append(what)



def prune_shots(folder: str, keep: int) -> None:
    """Delete all but the newest `keep` debug shots (HHMMSS_name.jpg/.png)
    in `folder`."""
    import re
    try:
        shots = [os.path.join(folder, f) for f in os.listdir(folder)
                 if re.match(r"^\d{6}_.+\.(jpg|png)$", f, re.I)]
        shots.sort(key=os.path.getmtime)
        for old in shots[:-keep] if keep > 0 else shots:
            try:
                os.remove(old)
            except OSError:
                pass
    except OSError:
        pass

class TownClock:
    """Where a town trip's time goes, for one TOWN TIME line per trip
    (quest_runner.town_trip): walking to each NPC or the stash, time at
    each NPC (menus, trading, talking), and the rest. Item 3 of the order of
    2026-12-19 (faster town trips): the trips at 18:51-19:02 MT took 35-44 s
    and the log could not say where the time went."""

    def __init__(self):
        self.reset()

    def reset(self) -> None:
        self.walk: Dict[str, float] = {}
        self.at_npc: Dict[str, float] = {}
        self.npc: Optional[str] = None
        self.run_at: Optional[float] = None
        self.run_end: Optional[float] = None

    def add(self, kind: str, name: str, secs: float) -> None:
        d = self.walk if kind == "walk" else self.at_npc
        d[name] = d.get(name, 0.0) + secs

    class _At:
        def __init__(self, clock, npc):
            self.c, self.npc = clock, npc

        def __enter__(self):
            self.outer = self.c.npc
            self.c.npc = self.npc
            self.t0 = time.perf_counter()
            self.w0 = sum(self.c.walk.values())
            return self

        def __exit__(self, *exc):
            spent = time.perf_counter() - self.t0
            walked = sum(self.c.walk.values()) - self.w0
            self.c.add("at", self.npc, max(0.0, spent - walked))
            self.c.npc = self.outer
            return False

    def at(self, npc: str) -> "TownClock._At":
        """Time inside open_trade/talk for `npc`, less its walking."""
        return TownClock._At(self, npc)

    def line(self, total: float, start: float, end: float) -> str:
        def part(d):
            items = sorted(d.items(), key=lambda kv: -kv[1])
            return ", ".join(f"{k} {v:.1f}" for k, v in items) or "none"
        if self.run_at is None or self.run_end is None:
            return f"TOWN TIME: {total:.1f} s (the town routine did not run)"
        run = self.run_end - self.run_at
        walked = sum(self.walk.values())
        at = sum(self.at_npc.values())
        return (f"TOWN TIME: {total:.1f} s -- getting to town "
                f"{self.run_at - start:.1f} s, in town {run:.1f} s (walking "
                f"{walked:.1f} s: {part(self.walk)}; at NPCs {at:.1f} s: "
                f"{part(self.at_npc)}; the rest {max(0.0, run - walked - at):.1f}"
                f" s), getting back {end - self.run_end:.1f} s")


class MemTown:
    def __init__(self, cfg, reader: D2RReader, input_ctl, capture,
                 templates=None, nav=None,
                 profile: Optional[BuildProfile] = None,
                 interrupted: Optional[Callable[[], bool]] = None,
                 sleep: Callable[[float], None] = time.sleep,
                 columns: Optional[Sequence[str]] = None,
                 log_path: Optional[str] = None):
        self.cfg = cfg
        self.r = reader
        self.input = input_ctl
        self.capture = capture
        self.templates = templates
        self.nav = nav
        self.prof = profile or BuildProfile()
        self.interrupted = interrupted or (lambda: False)
        self.sleep = sleep
        # belt columns from the profile (belt.column_types), keys 1-4
        self.layout = (BeltLayout(tuple(columns)) if columns
                       else BeltLayout.from_config(cfg))
        self.columns = self.layout.kinds
        self.k = getattr(cfg, "screen_width", 1920) / 1920.0
        self.failed_equips: set = set()
        self.failed_merc: set = set()
        self._tab_map: Dict[int, int] = {}    # vendor page -> tab index
        # () -> True when we had a merc and it is dead/gone (set by the
        # engine from progress.json + memory)
        self.merc_needed: Callable[[], bool] = lambda: False
        # why the gear is left alone (set from build identification), or
        # None when the bot manages it (its own leveling character)
        self.hands_off: Optional[str] = None
        # (game, item id) of everything dropped on purpose: MemLoot leaves
        # it on the ground (19:01-19:02 live: a magic spear was dropped,
        # picked up again as "magic" and dropped again, three times)
        self.dropped_ids: set = set()
        self.learner = None
        self._npc_seen_pos: Dict[Tuple[int, int], Tuple[float, float]] = {}
        self._npc_seen_game = None
        self.log_path = log_path or os.path.join("logs", "town_decisions.jsonl")

    # ------------------------------------------------------------ reading
    def inv(self, max_age: float = 0.0) -> Optional[Inventory]:
        """The inventory read now; max_age > 0 lets a look-only check use
        the reader process's reading up to that old."""
        return Inventory.read(self.r, self.prof.char_class, max_age=max_age)

    def _gold(self) -> int:
        inv = self.inv()
        return (inv.gold + int(getattr(inv, "gold_stash", 0) or 0)) if inv else 0

    def _item(self, item_id: int) -> Optional[OwnedItem]:
        inv = self.inv()
        if inv is None:
            return None
        for i in inv.items:
            if i.id == item_id:
                return i
        return None

    def wait_until(self, pred: Callable[[], bool], timeout: float = 2.0,
                   step: float = 0.05) -> bool:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            try:
                if pred():
                    return True
            except Exception:
                pass
            if self.interrupted():
                return False
            self.sleep(step)
        try:
            return bool(pred())
        except Exception:
            return False

    def log(self, event: str, **kw) -> None:
        try:
            os.makedirs(os.path.dirname(self.log_path) or ".", exist_ok=True)
            with open(self.log_path, "a", encoding="utf-8") as f:
                f.write(json.dumps({"t": time.strftime("%Y-%m-%d %H:%M:%S"),
                                    "event": event, **kw}) + "\n")
        except Exception:
            pass

    # ------------------------------------------------------------ screen
    def _grab(self) -> Optional[np.ndarray]:
        from ..config import ROI
        try:
            return self.capture.grab(ROI(0, 0, self.cfg.screen_width,
                                         self.cfg.screen_height))
        except Exception as exc:
            logger.debug("capture failed: %s", exc)
            return None

    def panels(self) -> Dict[str, bool]:
        """Which big panels are open: from the game's UI flags
        (d2r_ui.py) when they read sane, else from two pieces of static
        art on the screen."""
        try:
            ui = getattr(self, "_ui", None)
            if ui is None and self.r is not None \
                    and hasattr(self.r, "module_base"):
                from .d2r_ui import UIState
                ui = self._ui = UIState(self.r.src, self.r.module_base)
            got = ui.panels() if ui is not None else None
            if got is not None:
                return got
        except Exception as exc:
            logger.debug("UI flags unreadable, using the screen: %s", exc)
        img = self._grab()
        if img is None or self.templates is None:
            return {"left": False, "inv": False, "known": False}
        import cv2
        out = {"known": True}
        for key, name, region in (
                ("inv", "ui/inv_title", (1380, 0, 1800, 120)),
                ("left", "ui/panel_corner", (0, 0, 260, 140))):
            t = self.templates._cache.get(name) if hasattr(
                self.templates, "_cache") else None
            if t is None:
                out[key] = False
                out["known"] = False
                continue
            x0, y0, x1, y1 = (int(v * self.k) for v in region)
            if self.k != 1.0:
                t = cv2.resize(t, None, fx=self.k, fy=self.k)
            roi = img[y0:y1, x0:x1]
            if roi.shape[0] < t.shape[0] or roi.shape[1] < t.shape[1]:
                out[key] = False
                continue
            res = cv2.matchTemplate(roi, t, cv2.TM_CCOEFF_NORMED)
            score = float(res.max())
            out[key] = score >= 0.65
            out[key + "_score"] = round(score, 2)
        return out

    # Debug screenshots of failed actions: JPEG, the newest 10 kept. User,
    # 2026-12-17: trim clutter -- 50 full-screen PNGs of ~4 MB each had
    # piled up to ~190 MB in logs/.
    SHOT_KEEP = 10
    SHOT_QUALITY = 85

    def _save_shot(self, name: str, max_files: int = SHOT_KEEP) -> None:
        """Keep a screenshot of a failed action for diagnosis (logs/), and
        prune older ones (any HHMMSS_*.jpg/.png the bot wrote) to the
        newest `max_files`."""
        try:
            import cv2
            img = self._grab()
            if img is None:
                return
            os.makedirs("logs", exist_ok=True)
            path = os.path.join("logs", time.strftime("%H%M%S_") + name
                                + ".jpg")
            cv2.imwrite(path, img, [int(cv2.IMWRITE_JPEG_QUALITY),
                                    self.SHOT_QUALITY])
            logger.info("TOWN: screenshot saved: %s", path)
            prune_shots("logs", max_files)
        except Exception:
            pass

    def close_panels(self) -> None:
        self.input.press_key("space")
        self.sleep(0.10)

    @staticmethod
    def _is_loading_screen(img: Optional[np.ndarray]) -> bool:
        """True when the black D2R loading screen is still covering the HUD."""
        if img is None or not hasattr(img, "shape") or not hasattr(img, "size") \
                or img.size == 0:
            return False
        h, w = img.shape[:2]
        if h < 100 or w < 100:
            return False
        # Bottom HUD strip (orbs + action bar) is pitch-black on the loading screen.
        hud = img[int(h * 0.88):int(h * 0.98), int(w * 0.25):int(w * 0.75)]
        return float(hud.mean()) < 8.0

    def _wait_loaded(self, timeout: float = 5.0) -> None:
        """Wait for the D2R loading screen to clear after a portal or waypoint."""
        end = time.monotonic() + timeout
        while time.monotonic() < end and not self.interrupted():
            img = self._grab()
            if img is None or not self._is_loading_screen(img):
                return
            self.sleep(0.15)

    def open_inventory(self) -> bool:
        self._wait_loaded(4.0)
        p = self.panels()
        if p.get("inv"):
            return True
        key = getattr(self.cfg.keys, "inventory", "i")
        self._focus()
        if p.get("npc_menu") or p.get("esc_menu"):
            self._dismiss_blockers(p)    # the key does nothing behind them
        for attempt in range(3):
            self.input.press_key(key)
            if self.wait_until(lambda: self.panels().get("inv"), 2.5, 0.06):
                return True
            p = self.panels()
            logger.warning("TOWN: inventory not seen after pressing %s "
                           "(try %d, screen check %s)", key.upper(),
                           attempt + 1, p)
            if attempt == 0:
                self._save_shot("inventory_not_seen")
            # Dismiss any blocking panel or NPC menu (e.g. Cain TALK/CANCEL)
            # before retrying the inventory hotkey.
            self._dismiss_blockers(p)
            self.sleep(0.8)                  # e.g. still loading after a portal
        return False

    def _dismiss_blockers(self, p: Optional[Dict[str, bool]] = None) -> None:
        """Close what keeps the inventory from opening. Space closes the
        big panels but not an NPC's TALK/CANCEL menu (2026-11-26 run: the
        inventory failed three times with Cain's menu up, npc_menu True);
        Esc does. Esc on a bare screen opens the game menu instead, so Esc
        is pressed only for a menu seen up, and a game menu is closed."""
        p = p if p is not None else self.panels()
        if "npc_menu" in p:
            npc_up = bool(p.get("npc_menu"))
        else:                            # screen fallback: ask the reader
            npc_up = self.npc_menu() is not None
        if npc_up:
            logger.info("TOWN: an NPC menu is up -- Esc")
            self.input.press_key("esc")
            self.sleep(0.25)
            p = self.panels()
        if p.get("esc_menu"):
            self.input.press_key("esc")
            self.sleep(0.25)
        self.close_panels()

    # ------------------------------------------------------------ clicks
    def _bag_point(self, it: OwnedItem) -> Tuple[int, int]:
        w, h = it.size
        return grid_point(BAG_GRID, it.x, it.y, w, h, self.k)

    def _mod_click(self, mod: str, pt: Tuple[int, int],
                   button: str = "left") -> None:
        self.input.hold_key(mod)
        try:
            self.sleep(0.05)
            self.input.click(pt[0], pt[1], button)
            self.sleep(0.05)
        finally:
            self.input.release_key(mod)

    # ------------------------------------------------------------ walking
    def _units_of(self, utype: int, cls_set) -> list:
        try:
            return [u for u in self.r.units((utype,), with_stats=False)
                    if u.cls in cls_set]
        except Exception:
            return []

    # ---- our town portal: where it stands and where it leads ------------
    # ObjectData (unit+0x10) +0x08 holds a portal's destination level (the
    # byte that is a shrine's type or a chest's lock flags; d2go reads a
    # portal's DestArea from it). Not checked live yet: the quest runner
    # trusts the level it cast the portal in over this byte, and logs any
    # disagreement.
    PORTAL_DEST_OFF = 0x08

    def portal_dest(self, u) -> Optional[int]:
        """Level the portal `u` leads to, or None when it cannot be read
        (or reads as a town, which a portal in town never leads to)."""
        try:
            from .d2r import U_DATA
            from .d2r_map import TOWNS
            data = self.r.src.pointer(u.addr + U_DATA)
            raw = self.r.src.read_or_none(data, 0x10) if data else None
            if not raw or len(raw) <= self.PORTAL_DEST_OFF:
                return None
            v = int(raw[self.PORTAL_DEST_OFF])
        except Exception:
            return None
        if not 1 <= v <= 136 or v in TOWNS:
            return None
        return v

    def town_portal(self):
        """(unit or None, (x, y) or None, destination or None) of our
        portal in this town. Its spot and destination are remembered for
        the game: after shopping it is often too far away to be loaded
        (2026-11-23 18:08, 18:30, 18:47, 18:53: "could not take the portal
        back" and the waypoint instead)."""
        game = getattr(self.nav, "_game", None)
        try:
            area = self.nav.area() if self.nav is not None else None
        except Exception:
            area = None
        u, _p = self._nearest(UNIT_OBJECT, {TOWN_PORTAL})
        if u is not None:
            dest = self.portal_dest(u)
            self._portal_seen = (game, area, (u.x, u.y), dest)
            return u, (u.x, u.y), dest
        seen = getattr(self, "_portal_seen", None)
        if seen is not None and seen[0] == game and seen[1] == area:
            return None, seen[2], seen[3]
        return None, None, None

    def forget_portal(self) -> None:
        self._portal_seen = None

    def _nearest(self, utype: int, cls_set):
        p = self.r.player()
        us = self._units_of(utype, cls_set)
        if p is None or not us:
            return None, p
        return min(us, key=lambda u: math.hypot(u.x - p.x, u.y - p.y)), p

    def _town_center(self) -> Optional[Tuple[float, float]]:
        pts = self._town_search_points()
        return pts[0] if pts else None

    def _town_search_points(self) -> List[Tuple[float, float]]:
        maps = getattr(self.nav, "maps", None)
        try:
            rect = maps.level_rect(maps.level_addr()) if maps else None
        except Exception:
            rect = None
        if rect is None:
            return []
        x, y, w, h = rect
        return [
            (x + w / 2.0, y + h / 2.0),
            (x + 0.72 * w, y + 0.35 * h),
            (x + 0.72 * w, y + 0.65 * h),
            (x + 0.30 * w, y + 0.35 * h),
            (x + 0.30 * w, y + 0.65 * h),
        ]

    def _in_town(self) -> Optional[bool]:
        try:
            return self.nav.in_town() if self.nav is not None else None
        except Exception:
            return None

    CLICK_FROM = 15.0          # world units: an NPC this near can be
                               # clicked; the game walks the rest

    def walk_to(self, utype: int, cls_set, near: float = 5.0,
                timeout: float = 30.0) -> bool:
        """Timed for the trip's TOWN TIME line (TownClock); _walk_to walks."""
        clock = self.__dict__.get("tclock")
        if clock is None:
            return self._walk_to(utype, cls_set, near, timeout)
        label = clock.npc or self._walk_label(utype, cls_set)
        t0 = time.perf_counter()
        try:
            return self._walk_to(utype, cls_set, near, timeout)
        finally:
            clock.add("walk", label, time.perf_counter() - t0)

    def _walk_label(self, utype: int, cls_set) -> str:
        try:
            cls = {int(c) for c in cls_set}
        except Exception:
            return "?"
        if utype == UNIT_OBJECT and OBJ_STASH in cls:
            return "stash"
        for name, info in NPCS.items():
            if int(info["cls"]) in cls:
                return name
        return f"class {min(cls)}" if cls else "?"

    def _walk_to(self, utype: int, cls_set, near: float = 5.0,
                 timeout: float = 30.0) -> bool:
        """Walk to the nearest unit of the given classes. If it is not
        loaded yet, walk through learned NPC position or town search points
        (centre first, then quadrants) -- never "explore": 14:19 the explorer
        walked the character out of the camp into Blood Moor while looking
        for Akara."""
        end = time.monotonic() + timeout
        started_in_town = self._in_town()
        wp_idx = 0
        cur_area = (self.nav.area()
                    if callable(getattr(self.nav, "area", None)) else 1)
        game = getattr(self.nav, "_game", None)
        if getattr(self, "_npc_seen_game", None) != game:
            self._npc_seen_game = game
            self._npc_seen_pos = {}
        predicted: Optional[Tuple[float, float]] = None
        src = ""
        for c in cls_set:
            if (cur_area or 1, c) in self._npc_seen_pos:
                predicted = self._npc_seen_pos[(cur_area or 1, c)]
                src = "seen there this game"
                break
        if predicted is None and utype == UNIT_OBJECT:
            try:
                from .d2r_objects import WAYPOINTS
                if set(cls_set) & set(WAYPOINTS):
                    wp_pos = (getattr(self.nav, "wp_coords", None) or {}).get(
                        cur_area)
                    if wp_pos is not None:
                        predicted = wp_pos
                        src = "the waypoint's known spot"
            except Exception:
                pass
        if predicted is None and self.learner is not None:
            tc = self._town_center()
            if tc is not None:
                for c in cls_set:
                    off = self.learner.predict_npc_offset(cur_area or 1, c)
                    if off is not None:
                        predicted = (tc[0] + off[0], tc[1] + off[1])
                        src = "where it was seen in earlier games"
                        break
        if predicted is None and utype == UNIT_MONSTER:
            # where the town's layout places the NPC (Room2 monster
            # presets). 2026-12-13 Kurast Docks: Meshif stands at the far
            # end of the docks, never loaded from the middle of town --
            # "could not talk" three times, then again after a restart.
            goal_fn = getattr(self.nav, "preset_goal", None)
            if callable(goal_fn):
                try:
                    pr = goal_fn(set(cls_set), ptype=1,
                                 why=f"NPC {sorted(cls_set)}")
                except Exception:
                    pr = None
                if pr is not None:
                    predicted = (pr.x, pr.y)
                    src = "placed in the town's layout"
        first_goal = (predicted, src)
        last_scan = 0.0
        pred_stuck = 0
        pred_best = float("inf")
        wp_stuck = 0
        wp_best = float("inf")
        unit_best, unit_stuck = float("inf"), 0
        while time.monotonic() < end and not self.interrupted():
            if started_in_town and self._in_town() is False:
                if utype == UNIT_OBJECT and TOWN_PORTAL in set(cls_set):
                    # walking at the town portal itself: a click on it steps
                    # into the vortex and takes the character through -- that
                    # is the way out, not a stray walk (15 warnings a day
                    # 2026-12-20)
                    logger.info("TOWN: stepped into the town portal -- taken")
                    return True
                logger.warning("TOWN: left town while walking -- stopping")
                return False
            u, p = self._nearest(utype, cls_set)
            if time.monotonic() - last_scan >= 1.0:
                last_scan = time.monotonic()
                self._note_town_npcs(cur_area or 1)
            if u is None or p is None:
                if self.nav is None or p is None:
                    return False
                if predicted is not None:
                    d_pred = math.hypot(predicted[0] - p.x, predicted[1] - p.y)
                    if d_pred < 10.0 or pred_stuck >= 3:
                        predicted = None
                    else:
                        goal = predicted
                        far = getattr(self.nav, "move_far", None)
                        if callable(far) and d_pred > 60.0:
                            # across the town: through the room chain (the
                            # Docks' piers go round the water)
                            res = far(goal, why="town npc/wp")
                        else:
                            res = self.nav.move_toward(goal,
                                                       why="town npc/wp")
                        p2 = (self.r.player() if self.r is not None
                              else self._nearest(utype, cls_set)[1])
                        d_after = (math.hypot(goal[0] - p2.x, goal[1] - p2.y)
                                   if p2 is not None else d_pred)
                        if d_after < pred_best - 1.5:
                            pred_best = d_after
                            pred_stuck = 0
                        else:
                            pred_stuck += 1
                        if not getattr(res, "moved", False):
                            self._click_world(*goal)
                            self.sleep(0.25)
                        continue
                pts = self._town_search_points()
                while wp_idx < len(pts) and (
                        math.hypot(pts[wp_idx][0] - p.x,
                                   pts[wp_idx][1] - p.y) < 10
                        or wp_stuck >= 3):
                    wp_idx += 1
                    wp_stuck = 0
                    wp_best = float("inf")
                if not pts or wp_idx >= len(pts):
                    logger.warning("TOWN: %s not found (not even from the "
                                   "middle of town)", sorted(cls_set))
                    return False
                goal = pts[wp_idx]
                d_before = math.hypot(goal[0] - p.x, goal[1] - p.y)
                res = self.nav.move_toward(goal, why="town centre")
                p2 = (self.r.player() if self.r is not None
                      else self._nearest(utype, cls_set)[1])
                d_after = (math.hypot(goal[0] - p2.x, goal[1] - p2.y)
                           if p2 is not None else d_before)
                if d_after < wp_best - 1.5:
                    wp_best = d_after
                    wp_stuck = 0
                else:
                    wp_stuck += 1
                if not getattr(res, "moved", False):
                    self._click_world(*goal)
                    self.sleep(0.25)
                continue
            self._npc_seen_pos[(cur_area or 1, u.cls)] = (u.x, u.y)
            if self.learner is not None:
                tc = self._town_center()
                if tc is not None:
                    self.learner.record_npc_offset(
                        cur_area or 1, u.cls, u.x - tc[0], u.y - tc[1])
            d_unit = math.hypot(u.x - p.x, u.y - p.y)
            if d_unit <= near:
                return True
            # no closer for a few steps but near enough to click: the game
            # walks the rest. 2026-12-13 Kurast Docks: Meshif on his boat
            # cannot be reached within 5 from the pier -- 30 s of walking
            # in place in front of him, then "could not talk".
            if d_unit < unit_best - 1.0:
                unit_best, unit_stuck = d_unit, 0
            else:
                unit_stuck += 1
            if unit_stuck >= 3 and d_unit <= self.CLICK_FROM:
                logger.info("TOWN: %s is %.0f away and no closer -- clicking "
                            "from here", sorted(cls_set), d_unit)
                return True
            if self.nav is not None:
                res = self.nav.move_toward((u.x, u.y), why="town")
                if getattr(res, "status", "") in ("no_map",):
                    self._click_world(u.x, u.y)
                    self.sleep(0.25)
            else:
                self._click_world(u.x, u.y)
                self.sleep(0.25)
        # say why: 2026-12-13 Meshif failed twice with nothing in the log
        logger.warning("TOWN: did not reach %s in %.0f s (%s)",
                       sorted(cls_set), timeout,
                       f"closest {unit_best:.0f} away, wanted {near:.0f}"
                       if unit_best < float("inf") else "never seen")
        # ...and where it looked: 2026-12-19, Kurast Docks, Hratli "never
        # seen" in every game all day (57 failed trades), Asheara twice
        try:
            q = self.r.player() if self.r is not None else None
            g, gsrc = first_goal
            seen = sorted(
                (c, round(x), round(y))
                for (a, c), (x, y) in (self._npc_seen_pos or {}).items()
                if a == (cur_area or 1))
            logger.warning(
                "TOWN: ... it went for %s, ended at %s; NPCs seen in town "
                "this game (class, x, y): %s",
                f"{g[0]:.0f},{g[1]:.0f} ({gsrc})" if g else
                "the town's search points (no spot known)",
                f"{q.x:.0f},{q.y:.0f}" if q is not None else "?",
                seen or "none")
        except Exception:
            pass
        return False

    def _note_town_npcs(self, area: int) -> None:
        """Every town NPC loaded now goes into this game's seen positions
        (and the learned offsets), not only the one being walked to: an NPC
        spotted on the way to another is then walked to directly."""
        try:
            classes = set()
            for info in NPCS.values():
                classes.add(int(info["cls"]))
                classes.update(int(c) for c in info.get("also", ()))
            units = self._units_of(UNIT_MONSTER, classes)
        except Exception:
            return
        learner = getattr(self, "learner", None)
        seen = self.__dict__.setdefault("_npc_seen_pos", {})
        try:
            tc = self._town_center() if learner is not None else None
        except Exception:
            tc = None
        names = {int(i["cls"]): n for n, i in NPCS.items()}
        for u in units or ():
            key = (area, u.cls)
            if key not in seen:
                logger.info("TOWN: %s seen at %.0f,%.0f",
                            names.get(u.cls, u.cls), u.x, u.y)
            seen[key] = (u.x, u.y)
            if tc is not None:
                learner.record_npc_offset(area, u.cls, u.x - tc[0],
                                          u.y - tc[1])

    def _click_world(self, wx: float, wy: float, up: int = 0,
                     button: str = "left", allow_portal: bool = False,
                     dx: int = 0) -> None:
        p = self.r.player()
        if p is None:
            return
        sx, sy = self.r.world_to_screen(wx, wy, p.x, p.y)
        ix, iy = int(sx + dx * self.k), int(sy - up * self.k)
        if not allow_portal and button == "left" and self.nav is not None \
                and hasattr(self.nav, "_avoid_portal_click"):
            ix, iy = self.nav._avoid_portal_click(ix, iy, p, "town")
        self.input.click(ix, iy, button)

    def _step_away_from_portal(self) -> None:
        """Right after arriving in town via Town Portal, walk ~8 units clear
        of the portal (clicking far outside its screen hitbox) before walking
        toward any NPC so we never accidentally click back into the TP."""
        if self.r is None or self._in_town() is not True:
            return
        u, p = self._nearest(UNIT_OBJECT, {TOWN_PORTAL})
        if u is None or p is None:
            return
        self.town_portal()                 # remember where it stands
        if math.hypot(u.x - p.x, u.y - p.y) > 8.0:
            return
        px, py = self.r.world_to_screen(u.x, u.y, p.x, p.y)
        sw = int(getattr(self.r, "screen_w", 1920) or 1920)
        sh = int(getattr(self.r, "screen_h", 1080) or 1080)
        # Click far to the right/bottom-right (or left if near right edge),
        # guaranteed >= 260px away from the portal's screen position.
        dx = int(340 * self.k) if px + int(340 * self.k) < sw - 120 else -int(340 * self.k)
        dy = int(120 * self.k)
        tx = max(120, min(sw - 120, int(px + dx)))
        ty = max(140, min(int(sh * 0.78), int(py + dy)))
        logger.info("TOWN: stepping clear of Town Portal at (%.0f,%.0f) -> "
                    "click (%d,%d)", u.x, u.y, tx, ty)
        self.input.move_to(tx, ty)
        self.sleep(0.08)
        self.input.click(tx, ty, "left")
        end = time.monotonic() + 1.2
        while time.monotonic() < end and not self.interrupted():
            if self._in_town() is False:
                return
            q = self.r.player()
            if q is not None and math.hypot(q.x - u.x, q.y - u.y) >= 6.0:
                return
            self.sleep(0.06)

    NPC_HOVER_SEC = 0.2

    def _click_npc(self, x: int, y: int) -> None:
        """Move onto the NPC, let the game see it under the cursor, then
        click. 2026-11-24 16:53-16:57: the first click on Drognan and Fara
        missed 4 times in 4 with nothing in front of them (the cursor had
        been on the spot for 0.08 s). Tunable: town.npc_hover_sec."""
        self.input.move_to(int(x), int(y))
        self.sleep(tuning.get("town.npc_hover_sec", self.NPC_HOVER_SEC))
        self.input.click(int(x), int(y))

    MISS_SHOTS = 4

    def _miss_evidence(self, npc: str, u, cx: int, cy: int, fx: int,
                       fy: int, img=None) -> None:
        """A few times a session: save the frame right after a missed NPC
        click with the click point (red circle) and the NPC's feet as the
        bot computed them (green cross) drawn on it, and log both world
        positions. 2026-11-25 08:10: the click was ~285 px left of Fara,
        but the screenshot then was taken after walking, so it could not
        tell a wrong projection from a wrong unit."""
        n = getattr(self, "_miss_shots", 0)
        if n >= self.MISS_SHOTS:
            return
        self._miss_shots = n + 1
        p = self.r.player()
        logger.info("TOWN: miss on %s -- player world %.1f,%.1f, %s unit id "
                    "%s world %.1f,%.1f", npc, p.x if p else -1,
                    p.y if p else -1, npc, getattr(u, "id", "?"), u.x, u.y)
        try:
            import cv2
            if img is None:             # the frame right after the click
                img = self._grab()
            if img is None:
                return
            img = img.copy()
            cv2.circle(img, (int(cx), int(cy)), 14, (0, 0, 255), 3)
            cv2.drawMarker(img, (int(fx), int(fy)), (0, 255, 0),
                           cv2.MARKER_CROSS, 30, 3)
            os.makedirs("logs", exist_ok=True)
            path = os.path.join("logs", time.strftime("%H%M%S_")
                                + f"npc_miss_{npc}.png")
            cv2.imwrite(path, img)
            logger.info("TOWN: miss evidence saved: %s", path)
        except Exception as exc:
            logger.debug("miss evidence failed: %s", exc)

    def _npc_covers(self, u, p) -> List[Tuple[int, int, int, int]]:
        """Screen boxes of the characters drawn over NPC `u`: the player
        and any monster unit (mercenary, other NPCs) near it whose feet are
        lower on the screen."""
        k = self.k
        _sx, sy = self.r.world_to_screen(u.x, u.y, p.x, p.y)
        feet = [(p.x, p.y)]
        try:
            for m in self.r.units((UNIT_MONSTER,), with_stats=False):
                if getattr(m, "addr", None) == getattr(u, "addr", None) \
                        and getattr(m, "id", None) == getattr(u, "id", None):
                    continue
                if math.hypot(m.x - u.x, m.y - u.y) <= NPC_COVER_RANGE:
                    feet.append((m.x, m.y))
        except Exception as exc:
            logger.debug("npc cover scan failed: %s", exc)
        boxes = []
        for wx, wy in feet:
            fx, fy = self.r.world_to_screen(wx, wy, p.x, p.y)
            if fy <= sy:
                continue                    # behind the NPC: drawn under it
            boxes.append((int(fx - SPRITE_HALF_W * k), int(fy - SPRITE_H * k),
                          int(fx + SPRITE_HALF_W * k),
                          int(fy + SPRITE_FOOT * k)))
        return boxes

    def _settle(self, timeout: float = 1.2) -> None:
        """Wait until the character stands still: memory runs ahead of the
        picture while running (2026-11-26 16:39-16:43: up to 7 units between
        a memory read and the screen), so a click point worked out from a
        moving character lands where the NPC is drawn a moment later."""
        end = time.monotonic() + timeout
        last = self.r.player()
        while time.monotonic() < end:
            self.sleep(0.08)
            q = self.r.player()
            if q is None or last is None:
                return
            if math.hypot(q.x - last.x, q.y - last.y) < 0.2:
                return
            last = q

    def _npc_click_point(self, u, p, attempt: int = 0):
        """((x, y), covered): where to click NPC `u`, the first spot on it,
        starting from this attempt's, that no character in front of it
        covers. covered is True when every spot is covered. Waits for the
        character to stand still and reads both positions again first."""
        if hasattr(self.r, "units"):
            self._settle()
            p = self.r.player() or p
            fresh = [x for x in self._units_of(UNIT_MONSTER, {u.cls})
                     if getattr(x, "id", None) == getattr(u, "id", None)]
            if fresh:
                u = fresh[0]
        k = self.k
        sx, sy = self.r.world_to_screen(u.x, u.y, p.x, p.y)
        n = len(NPC_CLICK_SPOTS)
        order = [NPC_CLICK_SPOTS[(attempt + i) % n] for i in range(n)]
        boxes = self._npc_covers(u, p)
        pts = [(int(sx + dx * k), int(sy - lift * k)) for dx, lift in order]
        for x, y in pts:
            if not any(x0 <= x <= x1 and y0 <= y <= y1
                       for x0, y0, x1, y1 in boxes):
                return (x, y), False
        return pts[0], True

    def _step_behind_npc(self, u, dist: float = 3.5) -> bool:
        """Walk to just behind NPC `u` (higher on the screen), so neither
        the character nor what follows it stands in front of the NPC. True
        when the character moved."""
        if self.nav is None:
            return False
        goal = (u.x - dist, u.y - dist)
        p0 = self.r.player()
        start = (p0.x, p0.y) if p0 is not None else None
        for _ in range(4):
            if self.interrupted():
                break
            res = self.nav.move_toward(goal, why="clear view of the NPC")
            if not getattr(res, "moved", False):
                break
            self.sleep(0.25)
            q = self.r.player()
            if q is not None and math.hypot(q.x - goal[0],
                                            q.y - goal[1]) < 1.5:
                break
        q = self.r.player()
        moved = (start is not None and q is not None
                 and math.hypot(q.x - start[0], q.y - start[1]) > 0.5)
        if moved:
            logger.info("TOWN: stepped behind the NPC for a clear click")
            self.sleep(0.3)               # the mercenary catches up
        return moved

    @staticmethod
    def _npc_classes(npc: str) -> set:
        if npc == "cain":
            return set(CAIN_CLASSES)
        return {NPCS[npc]["cls"]} | set(NPCS[npc].get("also", ()))

    # ------------------------------------------------------------ NPCs
    def open_trade(self, npc: str, tries: int = 4,
                   once_per_game: bool = False) -> Optional[int]:
        """Timed for the trip's TOWN TIME line; _open_trade does it."""
        clock = self.__dict__.get("tclock")
        if clock is None:
            return self._open_trade(npc, tries, once_per_game)
        with clock.at(npc):
            return self._open_trade(npc, tries, once_per_game)

    def _open_trade(self, npc: str, tries: int = 4,
                    once_per_game: bool = False) -> Optional[int]:
        """Walk to the NPC, click it, pick Trade. Returns the NPC's unit
        address (its inventory holds the stock) or None.

        once_per_game: an optional visit (repair, gear shopping). When the
        NPC was not reached once this game, it is not looked for again until
        the next game. 2026-12-13 23:35-01:09: Hratli was not reached 13
        times (12 of them never seen), 30 s each, often twice a trip."""
        game = getattr(self.nav, "_game", None)
        missed = self.__dict__.setdefault("_vendor_missed", set())
        if once_per_game and (game, npc) in missed:
            told = self.__dict__.setdefault("_vendor_missed_told", set())
            if (game, npc) not in told:
                told.add((game, npc))
                logger.info("TOWN: %s was not reached earlier this game -- "
                            "not looking again until the next game",
                            npc.title())
            return None
        cls_set = self._npc_classes(npc)
        if not self.walk_to(UNIT_MONSTER, cls_set, near=4.5):
            if once_per_game and not self.interrupted():
                missed.add((game, npc))
            return None
        for attempt in range(tries):
            if self.interrupted():
                return None
            u, p = self._nearest(UNIT_MONSTER, cls_set)
            if u is None or p is None:
                return None
            # Wandering NPCs (e.g. Drognan) can walk out of click range between tries.
            if math.hypot(u.x - p.x, u.y - p.y) > 5.5:
                self.walk_to(UNIT_MONSTER, cls_set, near=3.5, timeout=6)
                u, p = self._nearest(UNIT_MONSTER, cls_set)
                if u is None or p is None:
                    return None
            sx, sy = self.r.world_to_screen(u.x, u.y, p.x, p.y)
            spot, covered = self._npc_click_point(u, p, attempt)
            if covered and self._step_behind_npc(u):
                u2, p2 = self._nearest(UNIT_MONSTER, cls_set)
                if u2 is not None and p2 is not None:
                    u, p = u2, p2
                    sx, sy = self.r.world_to_screen(u.x, u.y, p.x, p.y)
                    spot, covered = self._npc_click_point(u, p, attempt)
            cx_click, cy_click = spot
            self._click_npc(cx_click, cy_click)
            menu = None
            t_click = time.monotonic()
            end = t_click + 2.5
            first_img = None
            while time.monotonic() < end and menu is None:
                self.sleep(0.06)
                img = self._grab()
                if img is None:
                    continue
                if first_img is None:
                    first_img = img
                u_now, p_now = self._nearest(UNIT_MONSTER, cls_set)
                if u_now is not None and p_now is not None:
                    nsx, nsy = self.r.world_to_screen(
                        u_now.x, u_now.y, p_now.x, p_now.y)
                    near_pt = (int(nsx), int(nsy))
                else:
                    near_pt = (int(sx), int(sy))
                menu = find_menu(img, near=near_pt)
                if menu is None and time.monotonic() - t_click > 0.8:
                    menu = find_menu(img, near=None)
            mem_menu = self.npc_menu() if menu is None else None
            if menu is None and mem_menu is not None:
                # the game has the menu up: keep looking for it on screen
                # instead of closing it and clicking again (2026-11-24: the
                # first click "missed" most of the time; at 13:15:30 memory
                # showed an NPC menu open right after such a miss)
                end2 = time.monotonic() + 1.5
                while time.monotonic() < end2 and menu is None:
                    self.sleep(0.08)
                    img = self._grab()
                    if img is not None:
                        menu = find_menu(
                            img, near=None,
                            expect_lines=len(mem_menu.options) + 1)
                if menu is None:
                    logger.info("TOWN: %s's menu is open in memory (%s) but "
                                "not found on screen", npc,
                                "/".join(mem_menu.options))
                    if not getattr(self, "_menu_unseen_shot", False):
                        self._menu_unseen_shot = True
                        self._save_shot(f"menu_unseen_{npc}")
            if menu is None:
                self._miss_evidence(npc, u, cx_click, cy_click, sx, sy,
                                    first_img)
                logger.info("TOWN: no menu after clicking %s (try %d) at "
                            "(%d,%d), its feet at (%d,%d)%s -- %s", npc,
                            attempt + 1, cx_click, cy_click, sx, sy,
                            " -- something stood in front of it"
                            if covered else "",
                            "memory: menu open" if mem_menu is not None
                            else "memory: no menu either")
                if attempt == tries - 1:
                    self._save_shot(f"no_menu_{npc}")
                self.close_panels()
                self.walk_to(UNIT_MONSTER, cls_set, near=3.5, timeout=6)
                continue
            (bx, by, bw, bh), lines = menu
            cx = bx + bw // 2
            # Build candidate Y positions for Trade: normally lines[2]
            # (0=Name, 1=Talk, 2=Trade/Repair, ..., -1=Cancel). If clicking
            # lines[2] doesn't open trade and the menu stays up, try other
            # interior lines (e.g. shifted line detection or extra options).
            cand_ys: List[int] = []
            mem_y = self.option_y(lines, "trade")
            if mem_y is not None:
                # The game says which line is Trade: click that one only.
                cand_ys.append(mem_y)
            elif len(lines) >= 4:
                cand_ys.append(lines[2])
                if len(lines) >= 5:
                    cand_ys.append(lines[3])
                cand_ys.append(lines[1])
            else:
                gap = (lines[1] - lines[0]) if len(lines) > 1 else 33
                cand_ys.append(lines[0] + 2 * gap)
                if len(lines) >= 2:
                    cand_ys.append(lines[1])
            before_invs = set()
            try:
                before_invs = set(store_item_groups(self.r).keys())
            except Exception:
                before_invs = set()
            opened = False
            for idx_y, ty in enumerate(cand_ys):
                self.input.move_to(cx, int(ty))
                self.sleep(0.10)
                self.input.click(cx, int(ty))
                wait_t = 2.0 if idx_y == 0 else 1.2
                if self.wait_until(lambda: self.panels().get("inv"),
                                   wait_t, 0.06):
                    opened = True
                    break
                # If the menu disappeared (e.g. clicked Talk / quest greeting),
                # stop trying other lines and let close_panels + next attempt retry.
                img_after = self._grab()
                if img_after is None or find_menu(img_after, near=None) is None:
                    break
            if opened:
                # Track any newly populated store inventory pointer for this vendor
                try:
                    game = getattr(self.nav, "_game", None)
                    if getattr(self, "_stock_game", None) != game:
                        self._stock_game = game
                        self._stock_ids = {}
                        self._stock_invs = {}
                    stock_invs = getattr(self, "_stock_invs", None)
                    if stock_invs is None:
                        self._stock_invs = {}
                        stock_invs = self._stock_invs
                    if u.cls not in stock_invs:
                        end_s = time.monotonic() + 0.45
                        while time.monotonic() < end_s:
                            groups = store_item_groups(self.r)
                            new_invs = [k for k in groups if k not in before_invs]
                            if new_invs:
                                best_inv = max(
                                    new_invs,
                                    key=lambda k: sum(1 for it in groups[k]
                                                      if it.flags & 0x2000))
                                stock_invs[u.cls] = best_inv
                                self._stock_ids.setdefault(u.cls, set()).update(
                                    it.id for it in groups[best_inv]
                                    if it.flags & 0x2000)
                                break
                            self.sleep(0.06)
                except Exception:
                    pass
                return u.addr
            logger.info("TOWN: clicked %s menu %s lines=%s but trade did not "
                        "open (try %d)", npc, (bx, by, bw, bh), lines,
                        attempt + 1)
            if attempt == tries - 1:
                self._save_shot(f"trade_menu_fail_{npc}")
            self.close_panels()
        return None

    # ------------------------------------------------------- NPC menu (memory)
    def npc_menu(self):
        """The open NPC menu from memory (d2r_npc_menu.NpcMenu) or None."""
        try:
            rd = getattr(self, "_menu_reader", None)
            if rd is None and self.r is not None \
                    and hasattr(self.r, "module_base"):
                from .d2r_npc_menu import NpcMenuReader
                rd = self._menu_reader = NpcMenuReader(self.r.src,
                                                       self.r.module_base)
            return rd.current() if rd is not None else None
        except Exception as exc:
            logger.debug("NPC menu unreadable: %s", exc)
            return None

    def option_y(self, lines: List[int], *keys: str) -> Optional[int]:
        """Screen y of the option named by `keys` in the open menu, using
        the game's own option list and the line positions find_menu() saw
        (lines[0] is the NPC's name). None when memory cannot say -- the
        caller then falls back to guessing by position."""
        menu = self.npc_menu()
        if menu is None or not lines:
            return None
        i = menu.index(*keys)
        if i is None:
            return None
        if len(lines) == len(menu.options) + 1:
            return int(lines[i + 1])
        gap = (lines[1] - lines[0]) if len(lines) > 1 else int(33 * self.k)
        return int(lines[0] + (i + 1) * gap)

    def select_option(self, npc: str, *keys: str, tries: int = 3) -> bool:
        """Walk to the NPC, open its menu and click the option named by
        `keys` (e.g. "go east", "gamble"). Returns False without clicking
        when the NPC does not offer it. The caller checks the outcome."""
        cls_set = self._npc_classes(npc)
        if not self.walk_to(UNIT_MONSTER, cls_set, near=5.0):
            return False
        for attempt in range(tries):
            if self.interrupted():
                return False
            u, p = self._nearest(UNIT_MONSTER, cls_set)
            if u is None or p is None:
                return False
            sx, sy = self.r.world_to_screen(u.x, u.y, p.x, p.y)
            self._click_npc(*self._npc_click_point(u, p)[0])
            menu = found = None
            end = time.monotonic() + 2.5
            while time.monotonic() < end and found is None:
                self.sleep(0.06)
                menu = self.npc_menu()
                if menu is None:
                    continue
                img = self._grab()
                found = self._menu_on_screen(img, sx, sy, menu)
            if menu is None:
                # greeting or quest speech instead of a menu: end it, retry
                logger.info("TOWN: %s is talking (no menu yet, try %d)",
                            npc, attempt + 1)
                self.sleep(0.4)
                self.close_panels()
                continue
            if not menu.has(*keys):
                logger.info("TOWN: %s offers %s, not %s", menu.npc,
                            menu.options, "/".join(keys))
                self.close_panels()
                return False
            if found is None:
                self.close_panels()
                continue
            (bx, by, bw, bh), lines = found
            y = self.option_y(lines, *keys)
            if y is None:
                self.close_panels()
                continue
            self.input.click(bx + bw // 2, y)
            self.log("menu_option", npc=npc, option=keys[0])
            return True
        return False

    def talk(self, npc: str, tries: int = 3) -> bool:
        """Timed for the trip's TOWN TIME line; _talk does it."""
        clock = self.__dict__.get("tclock")
        if clock is None:
            return self._talk(npc, tries)
        with clock.at(npc):
            return self._talk(npc, tries)

    def _talk(self, npc: str, tries: int = 3) -> bool:
        """Walk to the NPC, open its menu and pick Talk (the line under the
        name) -- how quest rewards are collected. The speech is closed with
        Space afterwards."""
        cls_set = self._npc_classes(npc)
        if not self.walk_to(UNIT_MONSTER, cls_set, near=5.0):
            return False
        for attempt in range(tries):
            if self.interrupted():
                return False
            u, p = self._nearest(UNIT_MONSTER, cls_set)
            if u is None or p is None:
                return False
            sx, sy = self.r.world_to_screen(u.x, u.y, p.x, p.y)
            self._click_npc(*self._npc_click_point(u, p)[0])
            menu = None
            end = time.monotonic() + 2.5
            while time.monotonic() < end and menu is None:
                self.sleep(0.06)
                img = self._grab()
                if img is not None:
                    menu = self._menu_on_screen(img, sx, sy)
            if menu is None:
                # an NPC with news may start talking at once: no menu
                logger.info("TOWN: no menu after clicking %s (try %d) -- "
                            "maybe the speech started by itself", npc,
                            attempt + 1)
                self.sleep(0.6)
                self.close_panels()
                return True
            (bx, by, bw, bh), lines = menu
            ty = lines[1] if len(lines) >= 2 else lines[0] + 33
            self.input.click(bx + bw // 2, ty)
            self.sleep(0.55)                   # let the speech register
            self.close_panels()                # Space ends it
            self.log("talk", npc=npc)
            return True
        return False

    def open_stash(self, tries: int = 3) -> bool:
        if not self.walk_to(UNIT_OBJECT, {OBJ_STASH}, near=4.0):
            return False
        for _ in range(tries):
            if self.interrupted():
                return False
            u, p = self._nearest(UNIT_OBJECT, {OBJ_STASH})
            if u is None:
                return False
            self._click_world(u.x, u.y, up=20)
            if self.wait_until(lambda: self.panels().get("left"), 2.5, 0.06):
                return True
        return False

    # ------------------------------------------------------------ vendor
    def vendor_stock(self, npc_addr: int) -> List[OwnedItem]:
        """What the vendor sells. Checks the NPC's own unit inventory first
        (both client and server copies), then inspects ALL store inventory
        groups in memory so a larger previously-visited vendor (e.g. Fara)
        never shadows a smaller open vendor (e.g. Drognan or Lysander)."""
        want_codes = getattr(self, "_want_stock_codes", None)
        try:
            cls = self.r.src.u32(npc_addr + 4)
            game = getattr(self.nav, "_game", None)
            if getattr(self, "_stock_game", None) != game:
                self._stock_game = game
                self._stock_ids = {}
                self._stock_invs = {}
            stock_invs = getattr(self, "_stock_invs", None)
            if stock_invs is None:
                self._stock_invs = {}
                stock_invs = self._stock_invs

            stock = items_of(self.r, npc_addr)
            if not stock and cls:
                for addr, _side in unit_copies(self.r, 1, cls):
                    if addr == npc_addr:
                        continue
                    try:
                        items = items_of(self.r, addr)
                    except Exception:
                        items = []
                    if items:
                        stock = items
                        break
            if stock:
                self._stock_ids.setdefault(cls, set()).update(
                    s.id for s in stock)
                return stock

            groups = store_item_groups(self.r)
            if not groups:
                # Fallback to legacy vendor_items if store_item_groups is empty
                stock = [s for s in (vendor_items(self.r, cls) if cls
                                     else []) if s.flags & 0x2000]
                others = set()
                for c, ids in self._stock_ids.items():
                    if c != cls:
                        others |= ids
                return [s for s in stock if s.id not in others]

            # Filter each store group to items actually for sale (0x2000).
            sale_groups: Dict[int, List[OwnedItem]] = {}
            for inv_ptr, items in groups.items():
                for_sale = [s for s in items if s.flags & 0x2000]
                if for_sale:
                    sale_groups[inv_ptr] = for_sale
            if not sale_groups:
                return []

            # 1. Exact cached store inventory pointer for this vendor class.
            known_inv = stock_invs.get(cls)
            if known_inv and known_inv in sale_groups:
                chosen = sale_groups[known_inv]
                if not want_codes or any(
                        s.info.code in want_codes for s in chosen):
                    self._stock_ids.setdefault(cls, set()).update(
                        s.id for s in chosen)
                    return chosen

            # 2. Exclude store inventories known to belong to OTHER vendors.
            other_invs = {inv_p for c, inv_p in stock_invs.items()
                          if c != cls}
            other_ids = set()
            for c, ids in self._stock_ids.items():
                if c != cls:
                    other_ids |= ids

            cands: List[Tuple[int, List[OwnedItem]]] = []
            for inv_ptr, items in sale_groups.items():
                if inv_ptr in other_invs:
                    continue
                if other_ids and any(s.id in other_ids for s in items):
                    continue
                cands.append((inv_ptr, items))

            # 3. If want_codes is specified, prefer a candidate group that
            #    actually carries one of the requested item codes (also check
            #    all groups if cands had none, in case an earlier vendor was
            #    misattributed).
            if want_codes:
                want_set = set(want_codes)
                matching = [(p, g) for p, g in cands
                            if any(s.info.code in want_set for s in g)]
                if not matching:
                    matching = [(p, g) for p, g in sale_groups.items()
                                if p not in other_invs
                                and any(s.info.code in want_set for s in g)]
                if matching:
                    best_inv, best_stock = max(
                        matching, key=lambda pg: len(pg[1]))
                    if cls:
                        stock_invs[cls] = best_inv
                        self._stock_ids.setdefault(cls, set()).update(
                            s.id for s in best_stock)
                    return best_stock

            if cands:
                best_inv, best_stock = max(cands, key=lambda pg: len(pg[1]))
                if cls:
                    stock_invs[cls] = best_inv
                    self._stock_ids.setdefault(cls, set()).update(
                        s.id for s in best_stock)
                return best_stock
            return []
        except Exception:
            return []

    def _vendor_tab(self, it: OwnedItem) -> int:
        page = it.page if it.page < 4 else 3
        return self._tab_map.get(page, page)

    def _screen_occupancy(self, img) -> set:
        """Vendor grid cells with an item on screen: an item cell has a
        blue (usable) or red (not usable) background, an empty one is near
        black (2026-11-15 17:30 capture: empty ~(16,15,15) BGR, items
        ~(37,11,17) or ~(14,14,49))."""
        x0, y0, cw, ch = VENDOR_GRID
        out = set()
        for r in range(10):
            for c in range(10):
                ya, yb = int((y0 + ch * r + 6) * self.k), \
                    int((y0 + ch * (r + 1) - 6) * self.k)
                xa, xb = int((x0 + cw * c + 6) * self.k), \
                    int((x0 + cw * (c + 1) - 6) * self.k)
                cell = img[ya:yb, xa:xb]
                if cell.size == 0:
                    continue
                b, g, red = cell.reshape(-1, 3).mean(axis=0)[:3]
                if max(b, red) >= 30:
                    out.add((c, r))
        return out

    @staticmethod
    def _page_occupancy(stock, page: int) -> set:
        cells = set()
        for s in stock:
            if s.page != page:
                continue
            w, h = s.size
            for dx in range(max(1, w)):
                for dy in range(max(1, h)):
                    cells.add((s.x + dx, s.y + dy))
        return cells

    def _show_tab_for(self, it: OwnedItem, stock) -> bool:
        """Click the vendor tab that really shows `it`: compare the items
        visible on screen with the stock memory has for its page.

        2026-11-15 17:30: Charsi's staff (memory page 1) was bought by
        clicking the second tab at its cell -- the click landed on a
        dagger instead, which was bought by mistake."""
        page = it.page if it.page < 4 else 3
        want = self._page_occupancy(stock, page)
        if not want:
            return False
        order = [self._vendor_tab(it)] + [t for t in range(4)
                                          if t != self._vendor_tab(it)]
        for t in order:
            tab = VENDOR_TABS[t]
            self.input.click(int(tab[0] * self.k), int(tab[1] * self.k))
            self.sleep(0.3)
            img = self._grab()
            if img is None:
                return True               # cannot check: old behaviour
            got = self._screen_occupancy(img)
            union = got | want
            score = len(got & want) / len(union) if union else 0.0
            if score >= 0.85:
                if self._tab_map.get(page) != t:
                    logger.info("TOWN: vendor page %d is tab %d (match "
                                "%.0f%%)", page, t + 1, 100 * score)
                    self._tab_map[page] = t
                return True
        logger.warning("TOWN: no vendor tab matches page %d of the stock -- "
                       "not clicking %s", page, it.describe())
        self._save_shot("vendor_tab_unmatched")
        return False

    MIN_VENDOR_GOLD = {
        "tsc": 100, "isc": 80, "tbk": 450, "ibk": 300,
        "hp1": 30, "hp2": 75, "hp3": 150, "hp4": 300, "hp5": 500,
        "mp1": 60, "mp2": 150, "mp3": 300, "mp4": 600, "mp5": 1000,
    }

    def _shift_fill_belt(self, npc_addr: int, codes: Sequence[str]
                         ) -> int:
        """Shift + right-click on a potion fills every empty belt slot with
        it in one click (user, 2026-11-26). Used only when all the empty
        belt slots are in this potion's own columns -- otherwise it would
        fill the other kind's columns too. Returns how many it bought."""
        kind = str(codes[0])[:2] if codes else ""
        if kind not in ("hp", "mp"):
            return 0
        inv = self.inv()
        if inv is None:
            return 0
        rows = inv.belt_rows
        cols = inv.belt_columns()
        empty = [max(0, rows - len(c)) for c in cols]
        mine = sum(e for c, e in enumerate(empty)
                   if c < len(self.columns) and self.columns[c] == kind)
        other = sum(e for c, e in enumerate(empty)
                    if c >= len(self.columns) or self.columns[c] != kind)
        if mine < 2 or other:
            return 0
        self._want_stock_codes = codes
        try:
            stock = [s for s in self.vendor_stock(npc_addr)
                     if s.info.code in codes]
        finally:
            self._want_stock_codes = None
        if not stock:
            return 0
        stock.sort(key=lambda s: codes.index(s.info.code))
        gold = self._gold()
        it = next((s for s in stock
                   if gold >= self.MIN_VENDOR_GOLD.get(s.info.code, 25)
                   * mine), None)
        if it is None:
            return 0
        tab = VENDOR_TABS[self._vendor_tab(it)]
        self.input.click(int(tab[0] * self.k), int(tab[1] * self.k))
        self.sleep(0.12)
        pt = grid_point(VENDOR_GRID, it.x, it.y, *it.size, k=self.k)
        n0 = inv.potions("belt").get(kind, 0)
        self.input.move_to(pt[0], pt[1])
        self.sleep(0.12)
        self._mod_click("shift", pt, "right")

        def filled() -> bool:
            now = self.inv()
            return now is not None and \
                now.potions("belt").get(kind, 0) >= n0 + mine
        self.wait_until(filled, 2.5, 0.05)
        now = self.inv()
        got = (now.potions("belt").get(kind, 0) - n0) if now else 0
        if got > 0:
            logger.info("TOWN: shift-buy %s: %d belt slot(s) filled in one "
                        "click", it.info.code, got)
            self.log("buy_shift", code=it.info.code, count=got)
        else:
            logger.info("TOWN: shift-buy %s did nothing -- buying one at a "
                        "time", it.info.code)
        return max(0, got)

    def buy(self, npc_addr: int, codes: Sequence[str], count: int,
            report: TownReport, shift_ok: bool = True) -> int:
        """shift_ok False: one at a time -- a shift-buy fills every empty
        belt slot, other kinds' empty columns included."""
        bought = 0
        last = codes[0]
        active_tab: Optional[int] = None
        if count >= 2 and shift_ok:
            try:
                bought = self._shift_fill_belt(npc_addr, codes)
            except Exception as exc:
                logger.debug("shift-buy failed: %s", exc)
                bought = 0
        for idx in range(max(0, count - bought)):
            if self.interrupted():
                break
            self._want_stock_codes = codes
            try:
                stock = [s for s in self.vendor_stock(npc_addr)
                         if s.info.code in codes]
                if not stock and idx == 0:
                    end_w = time.monotonic() + 0.6
                    while not stock and time.monotonic() < end_w \
                            and not self.interrupted():
                        self.sleep(0.1)
                        stock = [s for s in self.vendor_stock(npc_addr)
                                 if s.info.code in codes]
            finally:
                self._want_stock_codes = None
            if not stock:
                report.fail(f"vendor has none of {list(codes)}")
                break
            stock.sort(key=lambda s: codes.index(s.info.code))
            before = self.inv()
            gold0 = self._gold()
            affordable = [
                s for s in stock
                if gold0 >= self.MIN_VENDOR_GOLD.get(s.info.code, 25)
            ]
            if not affordable:
                cheapest = min(
                    stock,
                    key=lambda s: self.MIN_VENDOR_GOLD.get(s.info.code, 25))
                need_gold = self.MIN_VENDOR_GOLD.get(cheapest.info.code, 25)
                logger.info("TOWN: skipping buy %s (gold %d < %d)",
                            cheapest.info.code, gold0, need_gold)
                break
            it = affordable[0]
            last = it.info.code
            n0 = sum(1 for i in before.items if i.info.code == it.info.code
                     and i.location in ("bag", "belt"))
            want_tab = self._vendor_tab(it)
            if want_tab != active_tab:
                tab = VENDOR_TABS[want_tab]
                self.input.click(int(tab[0] * self.k), int(tab[1] * self.k))
                self.sleep(0.12)
                active_tab = want_tab
            pt = grid_point(VENDOR_GRID, it.x, it.y, *it.size, k=self.k)

            tome = {"tsc": "tbk", "isc": "ibk"}.get(it.info.code)
            c0 = before.charges(tome, it.info.code) if tome else 0

            def got():
                inv = self.inv()
                n = sum(1 for i in inv.items if i.info.code == it.info.code
                        and i.location in ("bag", "belt"))
                if n > n0:
                    return True
                # a scroll bought with its tome in the bag goes into the tome
                return bool(tome) and inv.charges(tome, it.info.code) > c0
            # Hover briefly before right-clicking so vendor highlights cleanly
            ok = False
            for attempt in range(2):
                self.input.move_to(pt[0], pt[1])
                self.sleep(0.12)
                self.input.click(pt[0], pt[1], "right")
                if self.wait_until(got, 2.0, 0.05):
                    ok = True
                    break
                logger.info("TOWN: buy %s: no change after right-click "
                            "%d at %s", it.info.code, attempt + 1, pt)
            if not ok:
                self._save_shot(f"buy_fail_{it.info.code}")
            if ok:
                bought += 1
                self.log("buy", code=it.info.code, gold=self._gold(),
                         paid=gold0 - self._gold())
            else:
                # Wrong tab or cell: if something else was bought, sell it
                # straight back and stop buying until the layout is checked.
                ids0 = {i.id for i in before.items}
                after = self.inv()
                extra = [i for i in (after.items if after else [])
                         if i.id not in ids0 and i.location == "bag"]
                for wrong in extra:
                    self._mod_click("ctrl", self._bag_point(wrong))
                    self.log("buy_wrong", wanted=it.info.code,
                             got=wrong.info.code, page=it.page,
                             cell=[it.x, it.y])
                report.fail(f"buy {it.info.code}: nothing arrived "
                            f"(tab {self._vendor_tab(it)}, cell {it.x},{it.y})"
                            + (f"; got {extra[0].info.code} instead, sold it "
                               "back" if extra else ""))
                # Dismiss any 'not enough gold' modal so later NPC clicks work
                self.close_panels()
                break
        if bought:
            report.ok(f"bought {bought} x {last}")
        return bought

    def fill_tome(self, npc_addr: int, scroll: str,
                  report: TownReport) -> bool:
        """Shift + right-click the scroll: buys as many as the tome takes
        (up to 20). Verified by the tome's charges in memory."""
        tome = {"tsc": "tbk", "isc": "ibk"}[scroll]
        inv = self.inv()
        if inv is None or inv.tome(tome) is None:
            return False
        self._want_stock_codes = [scroll]
        try:
            stock = [s for s in self.vendor_stock(npc_addr)
                     if s.info.code == scroll]
            if not stock:
                end_w = time.monotonic() + 0.6
                while not stock and time.monotonic() < end_w \
                        and not self.interrupted():
                    self.sleep(0.1)
                    stock = [s for s in self.vendor_stock(npc_addr)
                             if s.info.code == scroll]
        finally:
            self._want_stock_codes = None
        if not stock:
            report.fail(f"vendor has no {scroll} to fill the tome")
            return False
        it = stock[0]
        c0, gold0 = inv.charges(tome, scroll), inv.gold
        if gold0 < self.MIN_VENDOR_GOLD.get(scroll, 80):
            logger.info("TOWN: skipping fill %s (gold %d too low)",
                        tome, gold0)
            return False
        tab = VENDOR_TABS[self._vendor_tab(it)]
        self.input.click(int(tab[0] * self.k), int(tab[1] * self.k))
        self.sleep(0.2)
        pt = grid_point(VENDOR_GRID, it.x, it.y, *it.size, k=self.k)
        self.input.move_to(pt[0], pt[1])
        self.sleep(0.3)
        self._mod_click("shift", pt, "right")

        def filled():
            cur = self.inv()
            return cur is not None and cur.charges(tome, scroll) > c0
        if not self.wait_until(filled, 2.5):
            report.fail(f"Shift + right-click on {scroll} did not fill the "
                        f"{tome}")
            self._save_shot(f"fill_fail_{scroll}")
            return False
        self.sleep(0.3)
        cur = self.inv()
        c1 = cur.charges(tome, scroll) if cur else c0
        report.ok(f"filled {tome} {c0} -> {c1} for {gold0 - self._gold()} "
                  "gold")
        self.log("fill_tome", tome=tome, before=c0, after=c1,
                 paid=gold0 - self._gold())
        return True

    def _scrolls(self, npc, need, rep: TownReport) -> None:
        """Tomes and scrolls per plan_tomes: buy a missing tome, fill it to
        20 when the gold allows, else single scrolls up to 5."""
        if need.tp_tome:
            self.buy(npc, ["tbk"], 1, rep)
        if need.id_tome:
            self.buy(npc, ["ibk"], 1, rep)
        if need.tp_tome or need.id_tome:
            _, _, need = self.plan("town")      # the new tome changes it
        for scroll, fill, singles in (("tsc", need.fill_tp, need.tp_scrolls),
                                      ("isc", need.fill_id, need.id_scrolls)):
            if self.interrupted():
                return
            if fill and self.fill_tome(npc, scroll, rep):
                continue
            if singles:
                self.buy(npc, [scroll], singles, rep)

    def sell(self, d: Decision, report: TownReport) -> bool:
        it = self._item(d.item.id)
        if it is None or it.location != "bag":
            return False
        inv = self.inv()
        if (it.quality >= 4 and not it.identified and inv is not None
                and inv.charges("ibk", "isc") > 0 and not self.hands_off):
            # hands off (level 60+): the bot may not identify, so an
            # accidental unid pickup is sold as it lies -- otherwise it
            # failed to sell on every trip (2026-12-21 01:15 live: magic
            # wsd unid, "not selling ... identify it first")
            report.fail(f"not selling {it.describe()}: identify it first "
                        "(it sells for more)")
            return False
        gold0 = self._gold()
        self._mod_click("ctrl", self._bag_point(it))
        # gone from the bag and NOT on the cursor: a click without Ctrl
        # picks the item up, which also takes it out of the list
        if self.wait_until(lambda: self._item(it.id) is None
                           and self.cursor_item() is None, 1.5):
            report.ok(f"sold {it.describe()} (+{self._gold() - gold0} gold)"
                      f" -- {d.reason}")
            self.log("sell", item=it.as_dict(), reason=d.reason,
                     gold=self._gold() - gold0)
            return True
        report.fail(f"sell {it.describe()}")
        self._clear_cursor(it)
        return False

    def repair_all(self, report: TownReport) -> bool:
        gold0 = self._gold()
        worn0 = [i for i in self.inv().items if i.mode == MODE_EQUIP
                 and i.durability and i.durability[0] < i.durability[1]]
        if not worn0:
            return True
        self.input.click(int(REPAIR_ALL[0] * self.k),
                         int(REPAIR_ALL[1] * self.k))

        def fixed():
            for w in worn0:
                cur = self._item(w.id)
                if cur and cur.durability and cur.durability[0] < cur.durability[1]:
                    return False
            return True
        if self.wait_until(fixed, 2.0):
            report.ok(f"repaired {len(worn0)} items for "
                      f"{gold0 - self._gold()} gold")
            self.log("repair", items=[w.describe() for w in worn0],
                     gold=gold0 - self._gold())
            return True
        report.fail("Repair All: durability did not change "
                    f"(gold {self._gold()}, needed for {len(worn0)} items)")
        return False

    # ------------------------------------------------------------ shopping
    SHOP_MIN_BUDGET = 150
    SHOP_COOLDOWN_SEC = 60.0
    # A walk to a vendor ONLY to look at its stock: at most this often per
    # vendor, or after a level up. 2026-12-17..19 the bot looked at Akara's
    # and Charsi's stock 234 times (a walk of 10-20 s each, nearly every
    # trip); 13 looks found an upgrade, 8 items were bought. A vendor
    # visited anyway (selling, potions, repair) is still looked at.
    SHOP_VISIT_SEC = 600.0
    SHOP_VENDORS = {
        1: ("akara", "charsi"),
        40: ("drognan", "fara"),
        75: ("ormus", "hratli"),
        103: ("jamella", "halbu"),
        109: ("malah", "larzuk"),
    }

    def read_price(self, it: OwnedItem, stock=None) -> Optional[int]:
        """Hover the vendor item and read 'Cost: N' from its tooltip."""
        from ..price_ocr import read_cost
        if stock is not None:
            if not self._show_tab_for(it, stock):
                return None
        else:
            tab = VENDOR_TABS[self._vendor_tab(it)]
            self.input.click(int(tab[0] * self.k), int(tab[1] * self.k))
            self.sleep(0.15)
        pt = grid_point(VENDOR_GRID, it.x, it.y, *it.size, k=self.k)
        self.input.move_to(pt[0], pt[1])
        self.sleep(0.22)
        img = self._grab()
        if img is None:
            return None
        price = read_cost(img, pt, self.templates)
        if price is None:
            self._save_shot(f"price_unread_{it.info.code}")
        return price

    def buy_item(self, npc_addr: int, item: OwnedItem,
                 report: TownReport) -> bool:
        """Buy one specific stock item (by unit id) and verify it arrived.
        Something else arriving instead is sold straight back."""
        gold0 = self._gold()
        before = {i.id for i in (self.inv().items if self.inv() else [])}
        stock = self.vendor_stock(npc_addr)
        if not self._show_tab_for(item, stock):
            report.fail(f"buy {item.describe()}: its vendor tab was not "
                        f"found")
            return False
        pt = grid_point(VENDOR_GRID, item.x, item.y, *item.size, k=self.k)
        self.input.move_to(pt[0], pt[1])
        self.sleep(0.3)
        self.input.click(pt[0], pt[1], "right")

        def arrived():
            inv = self.inv()
            return inv is not None and any(
                i.id not in before and i.cls == item.cls
                and i.location == "bag" for i in inv.items)
        if self.wait_until(arrived, 2.5):
            report.ok(f"bought {item.describe()} for {gold0 - self._gold()}"
                      " gold")
            self.log("buy_gear", item=item.as_dict(),
                     paid=gold0 - self._gold())
            return True
        report.fail(f"buy {item.describe()}: it did not arrive")
        self._save_shot(f"buy_fail_{item.info.code}")
        inv = self.inv()
        for wrong in [i for i in (inv.items if inv else [])
                      if i.id not in before and i.location == "bag"]:
            logger.warning("TOWN: bought %s by mistake -- selling it back",
                           wrong.describe())
            self.sell(Decision(wrong, "sell", "bought by mistake"), report)
        return False

    def _merc_is_dead(self) -> bool:
        """The hired mercenary is dead or missing (merc_needed, set by the
        engine: hired, and not alive in memory). False when unknown."""
        try:
            return bool(self.merc_needed())
        except Exception:
            return False

    def _wants_shop(self, inv: Optional[Inventory]) -> bool:
        if inv is None or self.hands_off:
            return False
        if self._merc_is_dead():
            return False
        if self.capture is None or self.templates is None:
            return False
        from ..shopping import budget
        if budget(inv) < self.SHOP_MIN_BUDGET:
            return False
        return bool(self._shop_due(inv))

    def _shop_due(self, inv) -> List[str]:
        """This town's vendors worth a walk just to look at their stock:
        not looked at for SHOP_VISIT_SEC, or the character has levelled
        since."""
        nav = getattr(self, "nav", None)
        try:
            cur = nav.area() if nav is not None and hasattr(nav, "area") \
                else 1
        except Exception:
            cur = 1
        vendors = self.SHOP_VENDORS.get(cur, ("akara", "charsi"))
        seen = getattr(self, "_shop_seen", {}) or {}
        now = time.monotonic()
        level = getattr(inv, "level", None)
        due = []
        for v in vendors:
            at, at_level = seen.get(v, (-1e9, None))
            if now - at >= self.SHOP_VISIT_SEC or level != at_level:
                due.append(v)
        return due

    def _shop_open_vendor(self, npc: str, addr: int,
                          rep: TownReport) -> None:
        """Scan an already-open vendor's stock for build gear upgrades."""
        if self.hands_off or self.capture is None or self.templates is None:
            return
        from ..shopping import budget, candidates, pick
        inv = self.inv()
        if inv is None:
            return
        spare = budget(inv)
        if spare < self.SHOP_MIN_BUDGET:
            return
        if self._merc_is_dead():
            # 2026-12-14 06:18 ET: the revive failed, then a 5517-gold
            # scepter left 439 of 5956; the revive cost 5460 on screen
            logger.info("TOWN: not shopping %s for gear -- the mercenary is "
                        "dead and the gold is kept for the resurrect", npc)
            return
        self.__dict__.setdefault("_shopped_this_trip", set()).add(npc)
        self.__dict__.setdefault("_shop_seen", {})[npc] = (
            time.monotonic(), getattr(inv, "level", None))
        stock = self.vendor_stock(addr)
        cands = candidates(inv, stock, self.prof)
        logger.info("TOWN: shopping %s (spare budget %d gold): %d upgrade "
                    "candidate(s)", npc, spare, len(cands))
        for c in cands[:6]:
            if self.interrupted():
                return
            c.price = self.read_price(c.item, stock)
        self.log("shop", vendor=npc, budget=budget(inv),
                 candidates=[c.describe() for c in cands])
        if cands:
            logger.info("SHOP %s (spare gold %d): %s", npc, budget(inv),
                        "; ".join(c.describe() for c in cands[:6]))
        for c in pick(cands, budget(inv)):
            if self.buy_item(addr, c.item, rep):
                _, plan, _ = self.plan("town")
                for d in (plan.equip if plan else []):
                    if d.item.cls == c.item.cls:
                        self.equip(d, rep)
                        break

    def shop(self, rep: TownReport, vendors=None) -> None:
        """Buy gear that makes the build better, with spare gold only."""
        if self.hands_off or self.capture is None or self.templates is None:
            return
        from ..shopping import budget
        inv = self.inv()
        if inv is None or budget(inv) < self.SHOP_MIN_BUDGET:
            return
        cur_town = (self.nav.area()
                    if self.nav is not None and hasattr(self.nav, "area")
                    else 1)
        vendors = vendors or self.SHOP_VENDORS.get(cur_town, ("akara", "charsi"))
        shopped = self.__dict__.setdefault("_shopped_this_trip", set())
        due = set(self._shop_due(inv))
        remaining = [v for v in vendors if v not in shopped and v in due]
        if not remaining:
            return
        for npc in remaining:
            if self.interrupted():
                return
            addr = self.open_trade(npc, once_per_game=True)
            if addr is None:
                continue
            self._shop_open_vendor(npc, addr, rep)
            self.close_panels()
        self._last_shop_at = time.monotonic()
        self._last_shop_level = inv.level

    # ------------------------------------------------------------ bag
    def equip(self, d: Decision, report: TownReport) -> bool:
        it = self._item(d.item.id)
        if it is None or it.location != "bag":
            return False
        inv0 = self.inv()
        worn0 = {i.slot: i for i in (inv0.items if inv0 else []) if i.slot}
        self._mod_click("shift", self._bag_point(it))
        if self.wait_until(lambda: (self._item(it.id) or it).mode == MODE_EQUIP,
                           1.5):
            report.ok(f"equipped {it.describe()} -> {d.slot} ({d.reason})")
            self.log("equip", item=it.as_dict(), slot=d.slot, reason=d.reason,
                     replaced=d.replaces.as_dict() if d.replaces else None)
            self._check_slot(it, d, worn0)
            return True
        self._clear_cursor(it)
        # The game refused it: most likely an affix needs a higher level.
        self.failed_equips.add(it.id)
        report.fail(f"equip {it.describe()}: the game refused it "
                    "(requirement not met?)")
        return False

    def _check_slot(self, it: OwnedItem, d: Decision, worn0) -> None:
        """Shift + click lets the GAME pick the slot. With both rings worn
        it replaced the right ring, not the weaker one the plan chose, and
        the two rings swapped each other nine times in one town trip (19:47
        live: rare rin#3095 / magic rin#127, both "-> left_ring"). Whatever
        it pushed out instead is left alone from now on (failed_equips), so
        the plan settles."""
        cur = self._item(it.id)
        actual = cur.slot if cur is not None else None
        if not d.slot or not actual or actual == d.slot:
            return
        out = worn0.get(actual)
        want_out = d.replaces.id if d.replaces is not None else None
        if out is None or out.id == want_out:
            return
        self.failed_equips.add(out.id)
        logger.warning("TOWN: the game put %s in %s (not %s) and took off %s;"
                       " keeping it that way", it.describe(), actual, d.slot,
                       out.describe())
        self.log("equip_other_slot", item=it.as_dict(), planned=d.slot,
                 actual=actual, displaced=out.as_dict())

    def cursor_item(self) -> Optional[OwnedItem]:
        return cursor_item(self.r)

    def _held(self, expected: Optional[OwnedItem] = None
              ) -> Optional[OwnedItem]:
        """What is on the cursor. `expected`: an item we just clicked in the
        bag -- if it has left the inventory list, it is held, even when the
        unit-pool scan does not find it."""
        c = self.cursor_item()
        if c is not None:
            return c
        if expected is not None and self.inv() is not None \
                and self._item(expected.id) is None:
            return expected
        return None

    # ------------------------------------------------------------ merc
    MERC_NPCS = {act: info["merc"] for act, info in ACT_NPCS.items()}

    def merc_status(self):
        from ..merc import status_from
        try:
            u = self.r.merc()
        except Exception:
            u = None
        return status_from(u, merc_items(self.r) if u is not None else [])

    def merc_panel_open(self) -> bool:
        from ..merc import TITLE_BOX
        img = self._grab()
        t = getattr(self.templates, "_cache", {}).get("ui/merc_title") \
            if self.templates is not None else None
        if img is None or t is None:
            return bool(self.panels().get("left"))
        import cv2
        x0, y0, x1, y1 = (int(v * self.k) for v in TITLE_BOX)
        roi = img[y0:y1, x0:x1]
        if roi.shape[0] < t.shape[0] or roi.shape[1] < t.shape[1]:
            return False
        return float(cv2.matchTemplate(roi, t, cv2.TM_CCOEFF_NORMED).max()
                     ) >= 0.8

    def open_merc_panel(self) -> bool:
        """Inventory (right) and merc panel (left) open together."""
        if not self.open_inventory():
            return False
        key = getattr(self.cfg.keys, "merc_panel", "o")
        for _ in range(3):
            if self.merc_panel_open():
                return True
            self._focus()
            self.input.press_key(key)
            if self.wait_until(self.merc_panel_open, 1.5, 0.2):
                return True
        self._save_shot("merc_panel_not_seen")
        return False

    def equip_merc(self, up, report: "TownReport") -> bool:
        """Put an item from the bag on the merc: pick it up, click the merc's
        slot, put back whatever comes off. Verified in the merc's own
        inventory list."""
        from ..merc import SLOT_XY
        it = self._item(up.item.id)
        if it is None or it.location != "bag":
            return False
        if not self.open_merc_panel():
            report.fail(f"merc: could not open the merc panel for "
                        f"{it.describe()}")
            self.close_panels()
            return False
        self.input.click(*self._bag_point(it))
        if not self.wait_until(lambda: self._held(it) is not None, 1.2):
            report.fail(f"merc: could not pick up {it.describe()}")
            self._clear_cursor(it)
            self.close_panels()
            return False
        sx, sy = SLOT_XY[up.slot]
        self.input.click(int(sx * self.k), int(sy * self.k))
        ok = self.wait_until(lambda: any(
            i.id == it.id and i.mode == MODE_EQUIP
            for i in merc_items(self.r)), 2.0)
        self.sleep(0.3)
        self._clear_cursor()            # the merc's old item, if any
        self.close_panels()
        if ok:
            report.ok(f"merc wears {up.describe()}")
            self.log("merc_equip", item=it.as_dict(), slot=up.slot,
                     gain=round(up.gain, 1),
                     replaced=up.old.as_dict() if up.old else None)
            return True
        self.failed_merc.add(it.id)
        report.fail(f"merc: {it.describe()} not taken (requirements?)")
        return False

    def merc_gear(self, report: "TownReport") -> int:
        """Give the merc any bag item that beats what it wears."""
        from ..merc import upgrades
        if self.hands_off:
            return 0
        merc = self.merc_status()
        if not merc.present or merc.dead:
            return 0
        inv = self.inv()
        if inv is None:
            return 0
        worn = [i for i in merc_items(self.r) if i.mode == MODE_EQUIP]
        bag = [i for i in inv.bag() if i.info.category in ("weapon",
                                                           "armor")]
        done = 0
        for up in upgrades(bag, worn, merc, self.failed_merc,
                           self._party()):
            if self.interrupted():
                break
            logger.info("TOWN: merc upgrade: %s", up.describe())
            if self.equip_merc(up, report):
                done += 1
        self._merc_view_at = None
        return done

    def _menu_on_screen(self, img, sx: float, sy: float, mem=None):
        """The NPC menu on screen: near the NPC first; when memory says a
        menu is up (`mem`, or read now), anywhere on screen with exactly
        that many lines. 2026-12-19 19:09 ET: Asheara's menu was open
        (memory and screenshot: Talk / Resurrect Emilio: 22680 / Hire /
        Trade / Cancel), drawn near the middle of the screen 580 px from
        her -- outside the 420 px "near the NPC" window -- and the merc was
        not resurrected."""
        if img is None:
            return None
        menu = find_menu(img, near=(int(sx), int(sy)))
        if menu is not None:
            return menu
        if mem is None:
            try:
                mem = self.npc_menu()
            except Exception:
                mem = None
        if mem is None or not getattr(mem, "options", None):
            return None
        return find_menu(img, near=None, expect_lines=len(mem.options) + 1)

    def revive_merc(self, report: "TownReport") -> bool:
        """Resurrect a dead merc at the act's mercenary NPC. The menu line
        is found by trying the lines between Talk and Cancel and checking
        memory for the merc (a Hire list that opens instead is closed with
        Space, never clicked)."""
        act = TOWN_ACT.get(self.nav.area() if self.nav else None)
        npc = self.MERC_NPCS.get(act)
        if npc is None:
            report.fail(f"merc: no resurrect NPC known for act {act}")
            return False
        cls = NPCS[npc]["cls"]
        gold0 = self._gold()
        if not self.walk_to(UNIT_MONSTER, {cls}, near=5.0):
            report.fail(f"merc: could not reach {npc}")
            return False
        u, p = self._nearest(UNIT_MONSTER, {cls})
        if u is None or p is None:
            return False
        sx, sy = self.r.world_to_screen(u.x, u.y, p.x, p.y)
        self._click_npc(*self._npc_click_point(u, p)[0])
        menu = None
        end = time.monotonic() + 2.5
        while time.monotonic() < end and menu is None:
            self.sleep(0.2)
            img = self._grab()
            if img is not None:
                menu = find_menu(img, near=(int(sx), int(sy)))
        mem = self.npc_menu()
        if menu is None and mem is not None:
            end = time.monotonic() + 1.5
            while time.monotonic() < end and menu is None:
                img = self._grab()
                if img is not None:
                    menu = self._menu_on_screen(img, sx, sy, mem)
                if menu is None:
                    self.sleep(0.1)
            logger.info("TOWN: %s's menu is open in memory (%s) -- %s on "
                        "screen", npc, "/".join(mem.options),
                        "found" if menu is not None else "not found")
        if menu is None:
            self._save_shot("merc_npc_no_menu")
            self.close_panels()
            report.fail(f"merc: {npc}'s menu did not open")
            return False
        self._save_shot("merc_npc_menu")
        (bx, by, bw, bh), lines = menu
        for ty in revive_lines(lines, mem.options if mem else None):
            self.input.click(bx + bw // 2, ty)
            if self.wait_until(lambda: (self.merc_status().present
                                        and not self.merc_status().dead),
                               2.5, 0.25):
                report.ok(f"merc resurrected at {npc} for "
                          f"{max(0, gold0 - self._gold())} gold")
                self.log("merc_revive", npc=npc, gold=gold0 - self._gold())
                self.close_panels()
                return True
            self.close_panels()           # a Hire list or speech: close
            self.sleep(0.4)
            # the menu is gone after a click: open it again for the next line
            self._click_npc(*self._npc_click_point(u, p)[0])
            self.sleep(0.8)
        self.close_panels()
        report.fail(f"merc: no menu line at {npc} brought the merc back "
                    f"(gold {self._gold()})")
        return False

    def _clear_cursor(self, expected: Optional[OwnedItem] = None) -> bool:
        """Whatever is stuck on the cursor goes back into the bag, so the
        next click cannot drop it on the floor. The item is not in the
        inventory list while it is held (16:39 live), so it is found in the
        unit pool -- or, for an item we just clicked, by its absence from
        the list. Opens the inventory first: a click outside the panel
        would drop the item on the ground."""
        it = self._held(expected)
        if it is None:
            return True
        logger.warning("TOWN: %s is on the cursor -- putting it back in "
                       "the bag", it.describe())
        if not self.panels().get("inv"):
            self.open_inventory()
        for _ in range(3):
            self._place_back(it)
            if self.wait_until(lambda: self._held(expected) is None, 1.0):
                self.log("cursor_cleared", item=it.as_dict())
                return True
        logger.error("TOWN: could not put %s back -- it is still on the "
                     "cursor", it.describe())
        return False

    def _place_back(self, it: OwnedItem) -> None:
        inv = self.inv()
        spot = inv.find_bag_space(*it.size) if inv else None
        if spot:
            pt = grid_point(BAG_GRID, spot[0], spot[1], *it.size, k=self.k)
            self.input.click(*pt)
            self.sleep(0.2)

    def identify(self, d: Decision, report: TownReport) -> bool:
        it = self._item(d.item.id)
        inv = self.inv()
        if it is None or inv is None or it.identified:
            return bool(it and it.identified)
        for attempt in range(2):
            inv = self.inv()
            src = (inv.tome("ibk") if inv else None) or next(
                (i for i in (inv.bag() if inv else [])
                 if i.info.code == "isc"), None)
            if src is None or (src.info.code == "ibk" and src.quantity <= 0):
                report.fail(f"identify {it.describe()}: no identify scroll")
                return False
            # 16:39 / 16:47 live: the SECOND identify of a trip failed every
            # time -- the right-click on the tome came too soon after the
            # first and was ignored, so the left-click picked the item up.
            self.sleep(0.4)
            self.input.click(*self._bag_point(src), "right")
            self.sleep(0.35)
            self.input.click(*self._bag_point(it))
            if self.wait_until(lambda: (self._item(it.id) or it).identified,
                               2.0):
                report.ok(f"identified {it.describe()}")
                self.log("identify", item=(self._item(it.id) or it).as_dict())
                return True
            held = self._held(it)
            logger.warning("TOWN: identify %s did not take (try %d)%s",
                           it.describe(), attempt + 1,
                           " -- it was picked up instead" if held else "")
            if held is not None and not self._clear_cursor(it):
                break
        report.fail(f"identify {it.describe()}")
        self._clear_cursor(it)
        return False

    # identify_with_cain: defined once, further down (an older Act-1-only
    # copy here was silently overridden by it and has been removed).

    def drink_strays(self, cols, report: TownReport) -> int:
        """Drink potions sitting in a column meant for another kind (keys
        1-4), so the column can take its own kind. In town this costs only
        the potion. Verified per press by the belt count in memory."""
        drunk = 0
        for c in cols:
            if self.interrupted():
                break
            inv = self.inv()
            if inv is None:
                break
            before = len(inv.belt())
            view = BeltView.from_inventory(inv)
            if not view.cols[c] or view.cols[c][0] == self.layout.kinds[c]:
                continue
            kind = view.cols[c][0]
            self._focus()
            self.input.press_key(self.layout.key(c))
            if self.wait_until(lambda: (self.inv() is not None and len(
                    self.inv().belt()) < before), 1.5):
                drunk += 1
                self.log("drink_stray", column=c + 1, kind=kind,
                         meant=self.layout.kinds[c])
                self.sleep(0.25)
            else:
                from ..input_controller import foreground_title
                report.fail(f"pressing {self.layout.key(c)} did not drink "
                            f"the {kind} potion in column {c + 1} (active "
                            f"window: {foreground_title()!r})")
                break
        if drunk:
            report.ok(f"drank {drunk} stray potion(s) to free belt columns "
                      f"for their own kind")
        return drunk

    def _buy_potions(self, npc_addr: int, need, rep: TownReport) -> None:
        """Mana first, then healing -- and no more of a kind than its own
        belt columns hold while a column meant for another kind is empty:
        the game puts a bought potion in an empty column once its own are
        full. 2026-12-14 02:41 (Act 4): a healing potion bought for the bag
        went to the empty mana column 3, was drunk there as a stray, and was
        bought again (user, 02:47: "it will use the health potions it just
        bought in hotkey 3 and open the shop again")."""
        left = {k: int(getattr(need, k, 0) or 0) for k in ("mp", "hp")}
        # mana again last: what was held back while a healing column was
        # empty goes to the bag once the healing columns are filled
        for kind in ("mp", "hp", "mp"):
            n = left[kind]
            if n <= 0 or self._gold() < self.MIN_VENDOR_GOLD[kind + "1"]:
                continue
            n, spill = self._belt_safe_count(kind, n)
            if n > 0:
                self.buy(npc_addr, POTION_CODES[kind], n, rep,
                         shift_ok=not spill)
                left[kind] -= n

    def _belt_safe_count(self, kind: str, n: int) -> Tuple[int, bool]:
        """How many potions of `kind` can be bought without one landing in
        another kind's empty column, and whether such a column is empty
        (then no shift-buy)."""
        try:
            view = BeltView.from_inventory(self.inv())
        except Exception:
            return n, False
        cols, rows = view.cols, view.rows
        kinds = self.layout.kinds
        own = [c for c in self.layout.columns_for(kind) if c < len(cols)]
        room = sum(max(0, rows - len(cols[c])) for c in own)
        empty_other = [c + 1 for c in range(min(len(cols), len(kinds)))
                       if kinds[c] != kind and not cols[c]]
        if empty_other and n > room:
            logger.info("TOWN: buying %d %s potion(s), not %d -- belt "
                        "column(s) %s for another kind are empty and the game "
                        "would put the rest there", room,
                        {"hp": "healing", "mp": "mana"}.get(kind, kind), n,
                        ", ".join(map(str, empty_other)))
            return room, True
        return n, bool(empty_other)

    def potions_to_belt(self, report: TownReport) -> int:
        """Shift-click bag potions into the belt -- each only when it lands
        in a column meant for it (same landing rule as a pickup: same kind
        with room, else the first EMPTY column). Potions that would land in
        their own column go first, so a mana potion fills the empty mana
        column before a rejuvenation potion could take it."""
        moved = 0
        for _ in range(16):
            inv = self.inv()
            if inv is None or inv.belt_free() <= 0:
                break
            view = BeltView.from_inventory(inv)
            bag = [i for i in inv.bag() if i.info.potion]
            own = [i for i in bag
                   if (lambda c: c is not None
                       and self.layout.kinds[c] == i.info.potion)(
                           landing_column(view, i.info.potion))]
            ok = own or [i for i in bag
                         if bag_to_belt_ok(view, self.layout, i.info.potion)]
            if not ok:
                break
            it = ok[0]
            self._mod_click("shift", self._bag_point(it))
            if not self.wait_until(
                    lambda: (self._item(it.id) or it).mode == MODE_BELT, 1.0):
                break
            moved += 1
        if moved:
            report.ok(f"moved {moved} potions to the belt")
            inv = self.inv()
            if inv:
                self.log("belt", layout=list(self.layout.kinds),
                         belt=BeltView.from_inventory(inv).describe(
                             self.layout))
        return moved

    def tab_count(self, code: str) -> Optional[int]:
        """How many of `code` the Gems / Materials / Runes stash tabs hold
        (ItemData+0x9c of the class's slot item, verified 2026-12-18), or
        None when the tabs cannot be read."""
        try:
            slots = stash_tab_slots(self.r)
        except Exception:
            return None
        if not slots:
            return None
        return max((s.count for s in slots if s.code == code), default=0)

    def _stash_tab(self, name: str) -> None:
        """Click a stash tab (the stash must be open)."""
        x, y = STASH_TABS[name]
        self.input.click(int(x * self.k), int(y * self.k))
        self.sleep(0.25)

    def withdraw(self, d: Decision, report: TownReport) -> bool:
        """A charm from the personal stash into the bag: Ctrl + click on
        its stash cell, checked from memory (it is in the bag, nothing on
        the cursor). The stash must be open. One that will not come out is
        not tried again this game."""
        it = self._item(d.item.id)
        if it is None:
            return False
        if it.location == "bag":
            return True
        if it.location != "page4":
            return False
        w, h = it.size
        inv = self.inv()
        if inv is None or inv.find_bag_space(w, h) is None:
            self._withdraw_failed_now().add(it.id)
            report.fail(f"take {it.describe()} out of the stash: no {w}x{h} "
                        f"room in the bag")
            return False
        code = it.info.code
        in_bag = sum(1 for i in inv.bag() if i.info.code == code)
        self._stash_tab("personal")
        self._mod_click("ctrl", grid_point(STASH_GRID, it.x, it.y, w, h,
                                           self.k))

        def arrived():
            cur = self._item(it.id)
            if cur is not None:
                return cur.location == "bag" and self.cursor_item() is None
            now = self.inv()         # in case the move gave it a new id
            return (now is not None and self.cursor_item() is None
                    and sum(1 for i in now.bag()
                            if i.info.code == code) > in_bag)
        if self.wait_until(arrived, 1.5):
            report.ok(f"took {it.describe()} out of the stash ({d.reason})")
            self.log("withdraw", item=it.as_dict(), reason=d.reason)
            return True
        self._clear_cursor(it)
        self._withdraw_failed_now().add(it.id)
        self._save_shot("withdraw_fail")
        report.fail(f"take {it.describe()} out of the stash (cell "
                    f"{it.x},{it.y} on the personal tab)")
        return False

    def stash(self, d: Decision, report: TownReport) -> bool:
        it = self._item(d.item.id)
        if it is None or it.location != "bag":
            return False
        code = it.info.code
        if it.info.type in CHARM_TYPES:
            # the personal tab: a charm comes back out of there when it is
            # wanted again (withdraw); the shared tabs belong to every
            # character of the account
            self._stash_tab("personal")
        before = self.tab_count(code) if it.info.category == "misc" else None
        self._mod_click("ctrl", self._bag_point(it))

        def moved():
            cur = self._item(it.id)
            # Gems, runes and other materials go into the stash's stacking
            # tabs (patch 3.x): the item unit itself disappears. 14:42 and
            # 15:06 that read as "FAILED stash" for a chipped gem.
            return (cur is None or cur.location != "bag") \
                and self.cursor_item() is None
        ok = self.wait_until(moved, 1.5)
        if not ok and self.cursor_item() is None and before is None:
            # The tab shown is full (2026-12-19 00:22-00:35 MT: the personal
            # tab had 1 free cell of 100, a 2x4 polearm and a 2x2 helm
            # failed 14 trips in a row and the bag stayed full): the shared
            # tab, which had room, is tried once.
            self._stash_tab("shared")
            self._mod_click("ctrl", self._bag_point(it))
            ok = self.wait_until(moved, 1.5)
            if ok:
                logger.info("TOWN: %s did not fit the tab shown -- went to "
                            "the shared tab", it.describe())
        if ok:
            cur = self._item(it.id)
            where = cur.location if cur else "a stacking tab"
            after = None
            if cur is None and before is not None:
                after = self.tab_count(code)
                if after is not None:
                    where = f"a stacking tab ({code} {before} -> {after})"
            report.ok(f"stashed {it.describe()} -> {where} ({d.reason})")
            self.log("stash", item=it.as_dict(), reason=d.reason,
                     where=cur.location if cur else None,
                     tab_before=before, tab_after=after)
            return True
        report.fail(f"stash {it.describe()}")
        # what the stash showed: 2026-12-19 05:51 and 05:58 MT a scepter
        # and set boots fit neither the personal tab nor the shared tab
        # shown, with 37-39 free cells on two shared pages
        self._save_shot("stash_fail")
        self._clear_cursor(it)
        self._stash_failed_now().add(it.id)
        return False

    def _stash_failed_now(self) -> set:
        """Ids of bag items that would not go into any stash tab this
        game: not tried again (plan() sells a spare runeword base instead,
        keeps anything else in the bag)."""
        game = getattr(self.nav, "_game", None)
        got = getattr(self, "_stash_failed", None)
        if got is None or got[0] != game:
            got = (game, set())
            self._stash_failed = got
        return got[1]

    def drop(self, d: Decision, report: TownReport) -> bool:
        it = self._item(d.item.id)
        if it is None or it.location != "bag":
            return False
        self.input.click(*self._bag_point(it))
        if not self.wait_until(lambda: self._held(it) is not None, 1.0):
            report.fail(f"drop {it.describe()}: could not pick it up")
            self._clear_cursor(it)
            return False
        self.input.click(int(GROUND_SPOT[0] * self.k),
                         int(GROUND_SPOT[1] * self.k))
        if self.wait_until(lambda: self._item(it.id) is None
                           and self.cursor_item() is None, 1.5):
            report.ok(f"dropped {it.describe()} -- {d.reason}")
            self.log("drop", item=it.as_dict(), reason=d.reason)
            self.dropped_ids.add((getattr(self.nav, "_game", None), it.id))
            return True
        self._clear_cursor(it)
        report.fail(f"drop {it.describe()}")
        return False

    # ------------------------------------------------------------ portal
    def portal_to_town(self) -> bool:
        inv = self.inv()
        if inv is None:
            return False
        tome = inv.tome("tbk")
        src = tome if tome and tome.quantity > 0 else next(
            (i for i in inv.bag() if i.info.code == "tsc"), None)
        if src is None:
            logger.warning("TOWN: no town portal to read")
            return False
        self._focus()
        if not self.open_inventory():
            logger.warning("TOWN portal: the inventory did not open")
            self._save_shot("portal_no_inventory")
            return False
        self.input.click(*self._bag_point(src), "right")
        self.sleep(0.10)
        self.close_panels()
        if not self.wait_until(lambda: self._nearest(
                UNIT_OBJECT, PORTAL_OBJECTS)[0] is not None, 3.0, 0.04):
            logger.warning("TOWN portal: right-clicked %s but no portal "
                           "appeared", src.describe())
            self._save_shot("portal_none")
            return False
        if self.take_portal(to_town=True):
            return True
        logger.warning("TOWN portal: a portal is open but clicking it did "
                       "not take the character to town")
        self._save_shot("portal_not_taken")
        return False

    # Where on the portal to click, (x offset, lift above its feet) in px at
    # 1080p. The sides come first: 2026-12-20 the character often stood IN
    # the vortex (screenshots 122247, 132116, 132447, 142103) and the centre
    # click at a 40 px lift landed on her own body and did nothing. A click
    # beside the vortex is ground: it walks her off it, and the next one
    # takes her through. Five of the night's "clicking it did not take the
    # character to town" failures looked like this.
    PORTAL_SPOTS = ((-50, 25), (50, 25), (-75, 50), (75, 50), (0, 40),
                    (0, 12))

    def take_portal(self, to_town: bool) -> bool:
        if self.cursor_item() is not None:
            self._clear_cursor()          # a held item would be dropped here
        def arrived():
            return (self.nav.in_town() if self.nav is not None else True) \
                == to_town
        for _ in range(3):
            # our own portal is class 59; a red portal (60, the Cairn
            # Stones' way to Tristram) may stand closer in Stony Field.
            # From town only our own: Harrogath keeps Anya's red portal to
            # Nihlathak's Temple open for good (2026-12-13 20:55: taken as
            # "our portal back", level 24 Sparky against Pindleskin).
            u, _p = self._nearest(UNIT_OBJECT, {TOWN_PORTAL})
            if u is None and to_town:
                u, _p = self._nearest(UNIT_OBJECT, PORTAL_OBJECTS)
            if u is None:
                return False
            for dx, lift in self.PORTAL_SPOTS:
                self._click_world(u.x, u.y, up=lift, dx=dx,
                                  allow_portal=True)
                if self.wait_until(arrived, 1.0, 0.06):
                    self._wait_loaded(4.0)
                    self.sleep(0.30)
                    return True
        return False

    # ------------------------------------------------------------ runewords
    def _party(self) -> Optional[str]:
        """The character's build (caster / melee / hybrid): what an aura on
        the merc is worth."""
        try:
            return self.prof.resolved_archetype()
        except Exception:
            return None

    def _runeword_failed_now(self) -> set:
        """Base ids whose runeword failed this game ("all" too: the Runes
        tab gave the wrong rune, nothing more is tried this game)."""
        game = getattr(self.nav, "_game", None)
        got = getattr(self, "_rw_failed", None)
        if got is None or got[0] != game:
            got = (game, set())
            self._rw_failed = got
        return got[1]

    def runeword_plan(self):
        """What runewords to make from what the character owns (bag,
        personal stash, shared tabs, Runes tab), for its own build and its
        mercenary -- bot/runewords.py. None when it cannot be read."""
        from collections import Counter
        from ..runewords import Base, RunewordRules, Wearer, plan_runewords
        if self.hands_off or self.r is None or self.prof is None:
            return None
        rules = RunewordRules.of(self.prof.keep)
        if not rules.make:
            return None
        inv = self.inv()
        if inv is None:
            return None
        try:
            counts = stash_tab_counts(self.r)
            slot_addrs = {sl.item.addr for sl in stash_tab_slots(self.r)}
            shared = [it for a in stash_proxies(self.r)
                      for it in items_of(self.r, a)
                      if it.addr not in slot_addrs]
        except Exception as exc:
            logger.debug("TOWN runewords: stash not readable: %s", exc)
            return None
        runes = Counter(counts)
        for it in inv.bag():
            if it.info.type == 75:              # a loose rune
                runes[it.info.code] += 1
        found = [(i, "bag" if i.location == "bag" else "personal")
                 for i in inv.items if i.location in ("bag", "page4")]
        found += [(i, "shared") for i in shared]
        bases = []
        for it, where in found:
            if not it.sockets or it.runeword or it.quality > 3:
                continue
            try:
                inside = tuple(k.info.code for k in items_of(self.r, it.addr))
            except Exception:
                continue
            if len(inside) < it.sockets:
                bases.append(Base(it, where, inside))
        merc = None
        try:
            st, worn = self._merc_view()
            if st.present and not st.dead:
                merc = Wearer("merc", st.level, st.strength, st.dexterity,
                              {i.slot: i for i in worn if i.slot}, st)
        except Exception:
            merc = None
        char = Wearer("char", inv.level, inv.strength, inv.dexterity,
                      inv.equipped())
        failed = self._runeword_failed_now()
        return plan_runewords(bases, dict(runes), self.prof, char, merc,
                              rules, failed)

    def _runeword_jobs(self, max_age: float = 30.0) -> list:
        """The jobs of runeword_plan, cached (has_work asks often)."""
        now = time.monotonic()
        hit = getattr(self, "_rw_jobs_at", None)
        if hit is not None and now - hit[0] < max_age:
            return hit[1]
        jobs = []
        if "all" not in self._runeword_failed_now():
            try:
                plan = self.runeword_plan()
            except Exception as exc:
                logger.error("TOWN runewords: planning failed: %s", exc)
                plan = None
            if plan is not None:
                jobs = plan.jobs
                lines = plan.summary()
                if lines and lines != getattr(self, "_rw_last_lines", None):
                    self._rw_last_lines = lines
                    for line in lines:
                        logger.info("TOWN runewords: %s", line)
                    self.log("runeword_plan", lines=lines)
        self._rw_jobs_at = (now, jobs)
        return jobs

    def runeword_work(self, rep: TownReport, max_jobs: int = 2) -> list:
        """Make the planned runewords (the stash must be open). Returns
        the jobs made."""
        made = []
        for job in self._runeword_jobs(max_age=0.0)[:max_jobs]:
            if self.interrupted() or "all" in self._runeword_failed_now():
                break
            if self.make_runeword(job, rep):
                made.append(job)
        self._rw_jobs_at = None
        return made

    def make_runeword(self, job, rep: TownReport) -> bool:
        """One runeword, every step checked in memory: the base into the
        bag, every rune into the bag (all of them before the first goes
        in), then the runes into the base in order."""
        it = job.base.item
        failed = self._runeword_failed_now()
        logger.info("TOWN runewords: making %s", job.describe())

        def fail(why: str, shot: Optional[str] = None) -> bool:
            failed.add(it.id)
            if shot:
                self._save_shot(shot)
            rep.fail(f"runeword {job.rw.name} in {it.describe()}: {why}")
            self.log("runeword_fail", job=job.as_dict(), why=why)
            return False

        inv = self.inv()
        if inv is None:
            return fail("no inventory")
        # room: the base and every rune not already in the bag
        loose = [i for i in inv.bag() if i.info.type == 75]
        need_cells = sum(1 for r in job.runes
                         if not any(i.info.code == r for i in loose))
        w, h = it.size
        if job.base.where != "bag":
            if inv.find_bag_space(w, h) is None:
                return fail(f"no {w}x{h} room in the bag for the base")
            need_cells += w * h
        if inv.bag_free_cells() < need_cells:
            return fail(f"the bag needs {need_cells} free cells")
        # 1. the base
        if job.base.where == "personal":
            if not self.withdraw(Decision(it, "withdraw",
                                          f"base for {job.rw.name}"), rep):
                return fail("the base did not come out of the stash")
        elif job.base.where == "shared":
            if not self._withdraw_shared(it, rep):
                return fail("the base did not come out of the shared tab")
        base = self._item(it.id)
        if base is None or base.location != "bag":
            return fail("the base is not in the bag")
        # 2. the runes
        got: List[OwnedItem] = []
        for code in job.runes:
            r_it = self._rune_to_bag(code, {g.id for g in got}, rep)
            if r_it is None:
                return fail(f"no {code} rune in the bag")
            got.append(r_it)
        # 3. into the base, in order
        for r_it in got:
            if self.interrupted():
                return fail("interrupted")
            if not self._socket(r_it, base):
                return fail(f"{r_it.info.code} did not go into the base",
                            "runeword_socket_fail")
        cur = self._item(base.id)
        if cur is None or not cur.runeword:
            return fail("all runes are in but the game shows no runeword",
                        "runeword_no_word")
        rep.ok(f"made {job.rw.name} in {cur.describe()} "
               f"({'merc ' if job.who == 'merc' else ''}{job.slot}, "
               f"{job.new:.0f} vs {job.old:.0f})")
        self.log("runeword", job=job.as_dict(), item=cur.as_dict())
        return True

    def _withdraw_shared(self, it: OwnedItem, rep: TownReport) -> bool:
        """An item from the shared stash tab into the bag: Ctrl + click on
        its cell, checked in memory. Anything else that comes out goes
        back."""
        inv = self.inv()
        if inv is None:
            return False
        w, h = it.size
        if inv.find_bag_space(w, h) is None:
            return False
        before = {i.id for i in inv.bag()}
        self._stash_tab("shared")
        self._mod_click("ctrl", grid_point(STASH_GRID, it.x, it.y, w, h,
                                           self.k))

        def arrived():
            cur = self._item(it.id)
            return (cur is not None and cur.location == "bag"
                    and self.cursor_item() is None)
        if self.wait_until(arrived, 1.5):
            self.log("withdraw_shared", item=it.as_dict())
            return True
        now = self.inv()
        stray = [i for i in (now.bag() if now else []) if i.id not in before]
        for i in stray:                   # the wrong item: put it back
            self._mod_click("ctrl", self._bag_point(i))
            self.sleep(0.3)
        held = self.cursor_item()
        if held is not None:
            self._place_back(held)
        self._save_shot("withdraw_shared_fail")
        logger.warning("TOWN: %s did not come out of the shared tab (cell "
                       "%d,%d)%s", it.describe(), it.x, it.y,
                       f"; {len(stray)} other item(s) put back" if stray
                       else "")
        return False

    def _rune_to_bag(self, code: str, taken: set,
                     rep: TownReport) -> Optional[OwnedItem]:
        """A rune into the bag: a loose one already there, else one out of
        the Runes tab. The tab click is checked against the tab counts:
        exactly this rune must go down by one. A wrong rune goes back and
        stops runewords for this game (the slot positions are not measured
        on this game yet -- RUNE_SLOT_LAYOUT)."""
        from ..runewords import rune_slot_point
        inv = self.inv()
        if inv is None:
            return None
        for i in inv.bag():
            if i.info.code == code and i.id not in taken:
                return i
        before = stash_tab_counts(self.r)
        pt = rune_slot_point(code, self.k)
        if pt is None or before.get(code, 0) <= 0:
            return None
        if inv.find_bag_space(1, 1) is None:
            return None
        bag0 = {i.id for i in inv.bag()}
        self._stash_tab("runes")
        how = None
        for how_try in ("click", "ctrl"):
            if how_try == "click":
                self.input.click(*pt)
            else:
                self._mod_click("ctrl", pt)
            if self.wait_until(lambda: stash_tab_counts(self.r) != before,
                               1.5):
                how = how_try
                break
        if how is None:
            self._save_shot("rune_tab_no_change")
            logger.warning("TOWN runewords: nothing came out of the Runes "
                           "tab at %s for %s", pt, code)
            return None
        def landed() -> bool:
            if self.cursor_item() is not None:
                return True
            now = self.inv()
            return any(i.id not in bag0 and i.info.type == 75
                       for i in (now.bag() if now else []))
        # the rune shows up on the cursor (a click hands it over) or in
        # the bag; 23:31 MT one checked only once after 0.15 s was missed
        self.wait_until(landed, 1.5)
        held = self.cursor_item()
        if held is not None:
            for _ in range(3):
                self._place_back(held)
                if self.wait_until(lambda: self.cursor_item() is None, 1.0):
                    break
        after = stash_tab_counts(self.r)
        down = sorted(c for c in set(before) | set(after)
                      if after.get(c, 0) < before.get(c, 0))
        now = self.inv()
        new = [i for i in (now.bag() if now else [])
               if i.id not in bag0 and i.info.type == 75]
        self.log("rune_out", code=code, how=how, point=list(pt),
                 down={c: [before.get(c, 0), after.get(c, 0)] for c in down},
                 new=[i.info.code for i in new])
        if down == [code] and not new:
            # out of the tab but not found: never leave a rune on the
            # cursor (the next click in town would drop it on the ground)
            logger.error("TOWN runewords: %s left the Runes tab but is not "
                         "in the bag or on the cursor", code)
            self._save_shot("rune_not_found")
            self._clear_cursor()
            self._runeword_failed_now().add("all")
            return None
        if down != [code]:
            logger.error("TOWN runewords: the Runes tab gave %s for %s "
                         "(slot point %s) -- putting it back; no more "
                         "runewords this game", down or "nothing", code, pt)
            self._save_shot("rune_wrong_slot")
            for i in new:
                self.stash(Decision(i, "stash", "wrong rune back"), rep)
            self._runeword_failed_now().add("all")
            return None
        return next((i for i in new if i.info.code == code), None)

    def _socket(self, rune: OwnedItem, base: OwnedItem) -> bool:
        """Pick the rune up and click the base with it: the base must hold
        one more item and the cursor be empty."""
        def inside() -> int:
            cur = self._item(base.id)
            try:
                return len(items_of(self.r, cur.addr)) if cur else -1
            except Exception:
                return -1
        n0 = inside()
        self.input.click(*self._bag_point(rune))
        if not self.wait_until(lambda: self._held(rune) is not None, 1.0):
            return False
        self.sleep(0.1)
        cur = self._item(base.id) or base
        self.input.click(*self._bag_point(cur))
        if self.wait_until(lambda: self.cursor_item() is None
                           and inside() > n0, 1.5):
            self.log("socket", rune=rune.info.code, base=cur.describe())
            return True
        held = self.cursor_item()
        if held is not None:
            self._place_back(held)
        return False

    def _wear_runewords(self, made: list, rep: TownReport) -> None:
        """Put on what was just made: the character's through the gear
        plan (it scores the finished item from memory), the merc's
        through merc_gear."""
        if any(j.who == "char" for j in made) and self.open_inventory():
            ids = {j.base.item.id for j in made if j.who == "char"}
            _inv, plan, _ = self.plan("town")
            for d in (plan.equip if plan else []):
                if d.item.id in ids:
                    self.equip(d, rep)
            self._clear_cursor()
            self.close_panels()
        if any(j.who == "merc" for j in made):
            try:
                self.merc_gear(rep)
            except Exception as exc:
                logger.error("TOWN: merc step after a runeword failed: %s",
                             exc)

    # ------------------------------------------------------------ the trip
    def plan(self, where: str = "town") -> Tuple[Optional[Inventory],
                                                  Optional[GearPlan],
                                                  Optional[SupplyNeeds]]:
        inv = self.inv()
        if inv is None:
            return None, None, None
        plan = plan_gear(inv, self.prof, where=where,
                         failed_equips=self.failed_equips,
                         stash_known=self._shared_items())
        if self.hands_off and plan is not None:
            # A character the bot did not build (level 60+, another class):
            # never sell, drop, equip, identify or buy its gear -- but it
            # may put what it keeps into the stash. Without that the bag
            # filled up with gear the bot would not touch, the boss gate
            # kept saying "no room for the drop" and every run was skipped
            # (2026-12-20, 206 times). Potions, scrolls, keys and ammo are
            # supplies, not gear: their sells stay (2026-12-21 01:24: the
            # bag filled with surplus potions and arrows, 2 cells free, the
            # Countess boss gate paused the bot). Junk the pickit would
            # never have picked is sold (see _accidental_junk below).
            from ..gear import AMMO_TYPES, SCROLL_TOME
            supplies, gear_sell = [], []
            for d in plan.sell:
                info = d.item.info
                if (info.potion or info.code in SCROLL_TOME
                        or info.code == "key" or info.type in AMMO_TYPES):
                    supplies.append(d)
                else:
                    gear_sell.append(d)
            plan.keep += gear_sell
            plan.sell = supplies
            for k in ("identify", "equip", "drop"):
                plan.keep += getattr(plan, k)
                setattr(plan, k, [])
            plan.withdraw = []
        elif plan is not None:
            self._keep_for_merc(plan)
            no_room = self._stash_failed_now()
            if no_room:
                for d in [d for d in plan.stash if d.item.id in no_room]:
                    plan.stash.remove(d)
                    if "base for a runeword" in d.reason and where == "town":
                        plan.sell.append(Decision(
                            d.item, "sell", "no stash room for another "
                            "runeword base"))
                    else:
                        plan.keep.append(Decision(
                            d.item, "keep", "no stash room this game"))
            failed = self._withdraw_failed_now()
            if failed:
                plan.withdraw = [d for d in plan.withdraw
                                 if d.item.id not in failed]
        if plan is not None and where == "town" and self.hands_off:
            # Accidental pickups in hands-off mode (level 60+): gear in the
            # bag the pickit would leave on the ground now. The gear plan
            # had turned every sell/drop into "keep" (hands off), so the
            # bot knew the item was there and never moved or sold it
            # (2026-12-20). In bot-managed mode plan_gear already sells
            # what it does not keep.
            cfg = getattr(self, "cfg", None)
            mode = str(getattr(getattr(cfg, "pickit", None), "mode", "")
                       or "auto")
            junk = self._accidental_junk(inv, plan, mode)
            if junk:
                gone = {d.item.id for d in junk}
                plan.keep = [d for d in plan.keep
                             if d.item.id not in gone]
                plan.stash = [d for d in plan.stash
                              if d.item.id not in gone]
                plan.sell += junk
        return inv, plan, plan_supplies(inv, plan, self.columns)

    def _accidental_junk(self, inv: Inventory, plan: GearPlan, mode: str
                         ) -> List[Decision]:
        """Hands-off mode (level 60+): gear in the bag (plan.keep /
        plan.stash) that the pickit would leave on the ground now -- an
        accidental pickup (a misclick, a race with the ground check) or
        something put there by hand. The town trip sells it, so the bag
        does not keep filling with items the bot knows are there and never
        moves. Supplies, charms, keys, quest items and anything the pickit
        (or the mercenary) still wants stay. The item is judged without
        itself in the inventory (bag room, duplicate bases, "better than
        what is worn" compare with the rest)."""
        if plan is None or inv is None:
            return []
        from ..diagnostics import app_dir
        from ..gear import QUEST_ITEM_CODES
        from ..merc import ground_view, upgrades
        from ..pickit_rules import (CIRCLET_CODES, JEWELLERY_CODES,
                                    evaluate_ground_item)
        from .d2r_loot import GroundItem
        try:
            merc_view = self._merc_view()
        except Exception:
            merc_view = None

        def _for_merc(ground_item):
            if merc_view is None:
                return None
            try:
                ups = upgrades([ground_view(ground_item)], merc_view[1],
                               merc_view[0], self.failed_merc, self._party())
            except Exception:
                return None
            return "for the mercenary" if ups else None
        handled = {d.item.id for k in ("identify", "equip", "sell", "drop",
                                       "withdraw")
                   for d in (getattr(plan, k, ()) or ())}
        out: List[Decision] = []
        for d in list(plan.keep) + list(plan.stash):
            it = d.item
            if it.id in handled or getattr(it, "location", "") != "bag":
                continue
            handled.add(it.id)        # one decision per item: the plan can
                                      # list it under keep twice (identify
                                      # moved into keep) -- 2026-12-20
            info = it.info
            jewellery = (info.code in JEWELLERY_CODES
                         or info.code in CIRCLET_CODES)
            if info.category not in ("weapon", "armor") and not jewellery:
                continue              # charms, jewels: other rules
            # rings/amulets/circlets count too: hands off, the bot may not
            # identify an unid ring, and the pickit leaves those on the
            # ground now -- one in the bag was picked by accident
            # (2026-12-20, four unid magic rings piled up in the bag)
            if info.code in QUEST_ITEM_CODES or info.potion \
                    or info.code in ("key", "box"):
                continue
            g = GroundItem(addr=getattr(it, "addr", 0), cls=it.cls, id=it.id,
                           x=0.0, y=0.0, quality=it.quality,
                           flags=it.flags, stats=dict(it.stats or {}),
                           layered=dict(getattr(it, "layered", {}) or {}))
            bare = Inventory(
                items=[i for i in inv.items if i.id != it.id],
                level=inv.level, strength=inv.strength,
                dexterity=inv.dexterity, gold=inv.gold,
                gold_stash=getattr(inv, "gold_stash", 0),
                char_class=inv.char_class)
            try:
                why = evaluate_ground_item(g, bare, self.prof, mode=mode,
                                           base_dir=app_dir(),
                                           merc_check=_for_merc,
                                           hands_off=bool(self.hands_off))
            except Exception as exc:
                logger.debug("accidental-junk check failed for %s: %s",
                             it.describe(), exc)
                continue
            if why is None:
                out.append(Decision(
                    it, "sell", "pickit would leave it: accidental pickup"))
        return out

    def _shared_items(self, max_age: float = 60.0) -> List[OwnedItem]:
        """Items in the shared stash tabs (not the stacking-tab slots),
        cached: the gear plan counts the runeword bases kept there."""
        now = time.monotonic()
        hit = getattr(self, "_shared_at", None)
        if hit is not None and now - hit[0] < max_age:
            return hit[1]
        items: List[OwnedItem] = []
        r = getattr(self, "r", None)
        if r is not None:
            try:
                slots = {sl.item.addr for sl in stash_tab_slots(r)}
                items = [it for a in stash_proxies(r)
                         for it in items_of(r, a)
                         if it.addr not in slots]
            except Exception:
                items = []
        self._shared_at = (now, items)
        return items

    def _withdraw_failed_now(self) -> set:
        """Ids of stash items that would not come out this game."""
        game = getattr(self.nav, "_game", None)
        got = getattr(self, "_withdraw_failed", None)
        if got is None or got[0] != game:
            got = (game, set())
            self._withdraw_failed = got
        return got[1]

    def _merc_view(self, max_age: float = 2.0):
        """(MercStatus, worn items), cached: plan() runs often."""
        now = time.monotonic()
        hit = getattr(self, "_merc_view_at", None)
        if hit is not None and now - hit[0] < max_age:
            return hit[1]
        st = self.merc_status()
        worn = [i for i in merc_items(self.r) if i.mode == MODE_EQUIP] \
            if st.present else []
        self._merc_view_at = (now, (st, worn))
        return st, worn

    def merc_upgrade_for(self, item):
        """Upgrade for the merc, or None (item: owned or ground view)."""
        from ..merc import upgrades
        try:
            st, worn = self._merc_view()
        except Exception:
            return None
        ups = upgrades([item], worn, st, self.failed_merc, self._party())
        return ups[0] if ups else None

    def _keep_for_merc(self, plan) -> None:
        """Never sell or drop what the merc should wear (17:49 live: a
        Hunter's Bow for the bow-less Rogue was on the drop list)."""
        from ..merc import upgrades
        cands = [d.item for d in plan.sell + plan.drop
                 if d.item.info.category in ("weapon", "armor")]
        if not cands:
            return
        try:
            st, worn = self._merc_view()
        except Exception:
            return
        for up in upgrades(cands, worn, st, self.failed_merc,
                           self._party()):
            for k in ("sell", "drop"):
                lst = getattr(plan, k)
                keep = [d for d in lst if d.item.id == up.item.id]
                if keep:
                    setattr(plan, k, [d for d in lst
                                      if d.item.id != up.item.id])
                    plan.keep.append(Decision(
                        up.item, "keep",
                        f"for the mercenary ({up.slot}, +{up.gain:.0f})"))

    def merc_ready(self) -> bool:
        """A bag item the merc should wear right now."""
        from ..merc import upgrades
        if self.hands_off:
            return False
        try:
            st, worn = self._merc_view()
            inv = self.inv()
        except Exception:
            return False
        if inv is None or not st.present or st.dead:
            return False
        bag = [i for i in inv.bag() if i.info.category in ("weapon",
                                                           "armor")]
        return bool(upgrades(bag, worn, st, self.failed_merc,
                             self._party()))

    def _identify_and_equip(self, rep: TownReport) -> None:
        inv, plan, _ = self.plan("town")
        if plan is None:
            return
        # Try Deckard Cain first (Act 1 town only, free, no scrolls).
        todo = [d for d in plan.identify if not d.item.identified]
        if todo:
            try:
                nav = self.nav
                in_act1 = nav is not None and nav.area() == 1
            except Exception:
                in_act1 = False
            if in_act1:
                if self.identify_with_cain(rep):
                    # Re-read: Cain may have identified everything.
                    inv, plan, _ = self.plan("town")
                    todo = [d for d in plan.identify if not d.item.identified]
                    if not todo:
                        self.potions_to_belt(rep)
                        self.close_panels()
                        return
        needs = (plan.identify or plan.equip or inv.potions("bag")["hp"]
                 or inv.potions("bag")["mp"])
        if not needs:
            return
        if not self.open_inventory():
            rep.fail("could not open the inventory (identify/equip skipped)")
            return
        for _ in range(12):
            if self.interrupted():
                return
            inv, plan, _ = self.plan("town")
            if plan is None:
                break
            todo = [d for d in plan.identify if not d.item.identified]
            if todo and inv.charges("ibk", "isc") > 0:
                if not self.identify(todo[0], rep):
                    break
                continue
            eq = [d for d in plan.equip
                  if d.item.identified or d.item.quality < 4]
            if eq:
                self.equip(eq[0], rep)
                continue
            break
        self.potions_to_belt(rep)
        self.close_panels()

    def _ready_to_sell(self, inv: Inventory, plan: GearPlan) -> List[Decision]:
        """Sellable items ready now (either identified, <Magic, or broke)."""
        if inv is None or plan is None or not plan.sell:
            return []
        broke_for_id = (inv.charges("ibk", "isc") == 0
                        and inv.gold < self.MIN_VENDOR_GOLD["isc"])
        return [d for d in plan.sell
                if d.item.identified or d.item.quality < 4 or broke_for_id]

    def identify_with_cain(self, report: TownReport) -> bool:
        """Walk to Deckard Cain in town and use 'Identify Items' (free)."""
        inv = self.inv()
        if inv is None:
            return False
        unid = [i for i in inv.bag() if not i.identified]
        if not unid:
            return False
        if not self._units_of(UNIT_MONSTER, CAIN_CLASSES):
            return False
        if not self.walk_to(UNIT_MONSTER, CAIN_CLASSES, near=5.0):
            return False
        unid_ids = [i.id for i in unid]

        def any_identified() -> bool:
            return any((self._item(iid) is not None
                        and self._item(iid).identified)
                       for iid in unid_ids)

        for attempt in range(2):
            if self.interrupted():
                return False
            u, p = self._nearest(UNIT_MONSTER, CAIN_CLASSES)
            if u is None or p is None:
                return False
            sx, sy = self.r.world_to_screen(u.x, u.y, p.x, p.y)
            self._click_npc(*self._npc_click_point(u, p)[0])
            menu = None
            end = time.monotonic() + 2.5
            while time.monotonic() < end and menu is None:
                self.sleep(0.06)
                img = self._grab()
                if img is not None:
                    menu = self._menu_on_screen(img, sx, sy)
            if menu is None:
                self.close_panels()
                continue
            (bx, by, bw, bh), lines = menu
            candidates = lines[2:-1] if len(lines) >= 4 else lines[1:2]
            for ty in candidates:
                self.input.click(bx + bw // 2, ty)
                if self.wait_until(any_identified, 1.5, 0.06):
                    count = sum(1 for iid in unid_ids
                                if self._item(iid) and self._item(iid).identified)
                    report.ok(f"Deckard Cain identified {count} item(s) for free")
                    self.log("cain_identify", count=count)
                    # Let D2R finish reopening Cain's TALK/CANCEL menu before
                    # pressing Space to dismiss it.
                    self.sleep(0.25)
                    self.close_panels()
                    return True
                self.close_panels()
                self.sleep(0.15)
                self._click_npc(*self._npc_click_point(u, p)[0])
                self.sleep(0.35)
            self.close_panels()
        return False

    def _can_identify_now(self, inv: Inventory, plan: GearPlan) -> bool:
        todo = [d for d in (plan.identify if plan else [])
                if not d.item.identified]
        if not todo or inv is None:
            return False
        return (bool(self._units_of(UNIT_MONSTER, CAIN_CLASSES))
                or inv.charges("ibk", "isc") > 0
                or inv.gold >= self.MIN_VENDOR_GOLD["isc"]
                or bool(plan.sell))

    @staticmethod
    def merc_revive_cost(inv: Optional[Inventory] = None) -> int:
        lvl = inv.level if inv else 1
        return max(150, int(lvl) * 45)

    def _sell_decisions(self, decisions: Sequence[Decision],
                        report: TownReport) -> None:
        for d in decisions:
            if self.interrupted():
                return
            self.sell(d, report)

    def _needs_akara(self, inv: Inventory, plan: GearPlan,
                     need: SupplyNeeds) -> bool:
        """True only when visiting Akara is actually necessary and affordable."""
        if inv is None or plan is None or need is None:
            return False
        if plan.sell:
            return True
        avail_gold = inv.gold + int(getattr(inv, "gold_stash", 0) or 0)
        if need.tp_tome and avail_gold >= self.MIN_VENDOR_GOLD["tbk"]:
            return True
        if (need.tp_scrolls > 0 or (
                need.fill_tp and inv.charges("tbk", "tsc") < 5)) \
                and avail_gold >= self.MIN_VENDOR_GOLD["tsc"]:
            return True
        if not self.hands_off:
            if need.id_tome and avail_gold >= self.MIN_VENDOR_GOLD["ibk"]:
                return True
            if (need.id_scrolls > 0 or (
                    need.fill_id
                    and inv.charges("ibk", "isc") < max(5, len(plan.identify))
            )) and avail_gold >= self.MIN_VENDOR_GOLD["isc"]:
                return True
        can_hp = need.hp > 0 and avail_gold >= self.MIN_VENDOR_GOLD["hp1"]
        can_mp = need.mp > 0 and avail_gold >= self.MIN_VENDOR_GOLD["mp1"]
        belt = inv.potions("belt")
        allp = inv.potions("all")
        if can_hp and belt["hp"] + belt["rv"] < max(2, inv.belt_rows * 2):
            return True
        mp_cols = sum(1 for c in self.columns if c == "mp")
        mp_belt_cap = max(inv.belt_rows, mp_cols * inv.belt_rows)
        if can_mp and "mp" in self.columns and (
                allp["mp"] == 0 or belt["mp"] < mp_belt_cap
                or (not self.hands_off and inv.potions("bag")["mp"] < 2
                    and need.mp >= 2)):
            return True
        if not self.hands_off and (can_hp or can_mp) and (
                belt["hp"] + belt["mp"] + belt["rv"] < inv.belt_rows * 3):
            return True
        return False

    @staticmethod
    def _worn_gear(inv) -> List[OwnedItem]:
        """Worn gear worth a walk to the smith: below 3/4 of its
        durability. Any lost point used to send her there: 2026-12-18/19,
        21 repairs, most of them "1 items for 0 gold"."""
        if inv is None:
            return []
        return [i for i in inv.items if i.mode == MODE_EQUIP and i.durability
                and i.durability[1] > 0
                and i.durability[0] < 0.75 * i.durability[1]]

    def has_work(self) -> bool:
        inv, plan, need = self.plan("town")
        if inv is None or plan is None:
            return False
        has_sell = bool(plan.sell)
        worn = bool(self._worn_gear(inv))
        can_repair = bool((plan.repair and (inv.gold >= 10 or has_sell))
                          or (worn and inv.gold > 200))
        can_id = self._can_identify_now(inv, plan)
        needs_heal = (self._needs_heal()
                      and time.monotonic() >= getattr(self, "_heal_fail_until", 0.0))
        return bool(has_sell or can_repair or plan.stash or plan.equip
                    or plan.withdraw or self._runeword_jobs()
                    or can_id or (need and need.drink)
                    or self._needs_akara(inv, plan, need)
                    or self._belt_fillable(inv)
                    or (inv.in_slot("belt") is None and (inv.gold >= 100
                                                         or has_sell))
                    or self._wants_shop(inv)
                    or self._merc_work()
                    or needs_heal)

    def _needs_heal(self) -> bool:
        """True when player HP is below 85% of max life in memory."""
        if self.r is None:
            return False
        try:
            p = self.r.player()
            if p is None:
                return False
            s = getattr(p, "stats", None) or {}
            hp, mhp = s.get(6), s.get(7)
            if hp is not None and mhp and mhp > 0 and hp < 0.85 * mhp:
                return True
        except Exception:
            pass
        return False

    def _heal_at_npc(self, rep: TownReport) -> bool:
        """Talk to the act's healer NPC for a free full HP/mana restore."""
        cur_town = self.nav.area() if self.nav is not None else 1
        healer = HEALER_NPCS.get(TOWN_ACT.get(cur_town, 1), "akara")
        ok = self.talk(healer)
        if ok or not self._needs_heal():
            rep.ok(f"healed at {healer.title()}")
            return True
        self._heal_fail_until = time.monotonic() + 60.0
        return False

    def _merc_work(self) -> bool:
        if time.monotonic() < getattr(self, "_merc_cooldown_until", 0.0):
            return False
        inv = self.inv()
        if inv is not None and inv.gold < self.merc_revive_cost(inv):
            return False
        try:
            if self.merc_needed():
                return True
        except Exception:
            pass
        return False

    def _belt_fillable(self, inv) -> bool:
        """A bag potion that would land in its own belt column."""
        if inv is None or inv.belt_free() <= 0:
            return False
        view = BeltView.from_inventory(inv)
        return any(bag_to_belt_ok(view, self.layout, i.info.potion)
                   for i in inv.bag() if i.info.potion)

    def _focus(self) -> None:
        ensure = getattr(self.input, "ensure_game_focus", None)
        if callable(ensure):
            ensure(int(960 * self.k), int(470 * self.k))

    def cube_work(self, rep: TownReport) -> int:
        """Transmute what bot/cube_recipes.py finds (Cube settings).
        Returns how many recipes worked."""
        from ..cube_recipes import CubeSettings, plan
        inv = self.inv()
        if inv is None:
            return 0
        s = CubeSettings.of(self.cfg)
        from .d2r_cube import MemCube, run_recipes
        cube = getattr(self, "_cube", None)
        if cube is None:
            cube = self._cube = MemCube(self, self.cfg)
        if not plan(inv.items, s):
            # a quest item left in the cube on an earlier trip (no room in
            # the bag then) comes out now
            if any(cube._bag_has_room(i) for i in cube.quest_items_inside()):
                try:
                    cube.take_out_quest_items()
                except Exception as exc:
                    logger.error("TOWN: cube failed: %s", exc)
                    self._clear_cursor()
            return 0
        try:
            return run_recipes(cube, s, rep)
        except Exception as exc:
            logger.error("TOWN: cube failed: %s", exc)
            self._clear_cursor()
            return 0

    def _merc_revive_step(self, rep) -> None:
        """Resurrect the merc when it is dead and the gold -- bag and stash
        together, as the rest of the town code counts it -- covers it."""
        if not self.merc_needed():
            return
        inv_m = self.inv()
        min_gold = self.merc_revive_cost(inv_m)
        have = inv_m.total_gold if inv_m is not None else 0
        if have >= min_gold and time.monotonic() >= getattr(
                self, "_merc_cooldown_until", 0.0):
            if not self.revive_merc(rep):
                self._merc_cooldown_until = time.monotonic() + 300.0
        else:
            logger.info("TOWN: skipping merc resurrect (gold %d in bag and "
                        "stash < %d needed)", have, min_gold)

    def run(self) -> TownReport:
        """Timed for the trip's TOWN TIME line; _run does the work."""
        clock = self.__dict__.get("tclock")
        if clock is None:
            return self._run()
        clock.run_at = time.perf_counter()
        try:
            return self._run()
        finally:
            clock.run_end = time.perf_counter()

    def _run(self) -> TownReport:
        """In town: sell loot first, identify/equip, restock within gold,
        repair, merc (if affordable), shop, cube, stash, drop."""
        t0 = time.monotonic()
        self._shopped_this_trip = set()
        rep = TownReport()
        self._focus()
        self._wait_loaded(5.0)
        if self._in_town() is False:
            rep.fail("not in town")
            return rep
        self._step_away_from_portal()
        if self._in_town() is False:
            rep.fail("not in town")
            return rep
        inv, plan, need = self.plan("town")
        if inv is None:
            rep.fail("cannot read the inventory")
            return rep
        initial_plan = plan
        rep.gold_before = inv.gold
        self.log("plan", summary=plan.summary(), supplies=need.as_dict(),
                 inventory=inv.summary())
        logger.info("TOWN plan: %s | supplies %s", plan.summary(),
                    need.as_dict())

        # 1. Identify via Deckard Cain first when he is in town (free, 0 scrolls),
        #    then use bag scrolls for anything left and equip ready upgrades.
        if any(not d.item.identified for d in plan.identify) \
                and self._units_of(UNIT_MONSTER, CAIN_CLASSES):
            self.identify_with_cain(rep)
            inv, plan, need = self.plan("town")
            if inv is None:
                return rep
        if (plan.identify and inv.charges("ibk", "isc") > 0) \
                or any(d.item.identified or d.item.quality < 4
                       for d in plan.equip) \
                or inv.potions("bag")["hp"] or inv.potions("bag")["mp"]:
            self._identify_and_equip(rep)
        if self.interrupted():
            return rep

        # 2. Belt: drink strays out of columns meant for another kind
        #    (13:53: 7 healing potions filled the mana and rejuv columns,
        #    the trip bought no mana and the fight ended in staff melee)
        inv, plan, need = self.plan("town")
        if need is not None and need.drink:
            self.drink_strays(need.drink, rep)
            inv, plan, need = self.plan("town")

        # 2b. Mercenary first, before supplies spend the gold (2026-11-26
        #     18:04: tomes and potions left 843 gold in the bag and the
        #     merc was not revived for 1035, with ~9000 in the stash)
        if not self.interrupted() and self._in_town() is not False:
            try:
                self._merc_revive_step(rep)
            except Exception as exc:
                logger.error("TOWN: merc revive failed: %s", exc)

        # 3. Supply/scroll/potion vendors: sell loot FIRST to raise gold,
        #    buy ID scrolls if needed (and identify/equip), then buy scrolls
        #    & potions. In Act 2, Drognan sells scrolls/tomes while Lysander
        #    sells potions.
        todo = [d for d in (plan.identify if plan else [])
                if not d.item.identified]
        need_isc = (max(0, len(todo) - inv.charges("ibk", "isc"))
                    if inv else 0)
        ready_sell = self._ready_to_sell(inv, plan)
        cur_town = self.nav.area() if self.nav is not None else 1
        act_npcs = ACT_NPCS.get(TOWN_ACT.get(cur_town, 1), ACT_NPCS[1])
        scroll_npc = act_npcs["scrolls"]
        potion_npc = act_npcs["potions"]
        repair_npc = act_npcs["repair"]

        def _needs_scrolls_or_tomes(i, n) -> bool:
            if i is None or n is None:
                return False
            ag = i.gold + int(getattr(i, "gold_stash", 0) or 0)
            if n.tp_tome and ag >= self.MIN_VENDOR_GOLD["tbk"]:
                return True
            if (n.tp_scrolls > 0 or (
                    n.fill_tp and i.charges("tbk", "tsc") < 5)) \
                    and ag >= self.MIN_VENDOR_GOLD["tsc"]:
                return True
            if not self.hands_off:
                if n.id_tome and ag >= self.MIN_VENDOR_GOLD["ibk"]:
                    return True
                if (n.id_scrolls > 0 or (
                        n.fill_id and i.charges("ibk", "isc") < max(
                            5, len(plan.identify) if plan else 0))) \
                        and ag >= self.MIN_VENDOR_GOLD["isc"]:
                    return True
            return False

        want_scroll_visit = bool(
            plan and (
                ready_sell
                or (need_isc > 0 and inv.gold >= self.MIN_VENDOR_GOLD["isc"])
                or _needs_scrolls_or_tomes(inv, need)
                or (scroll_npc == potion_npc and self._needs_akara(inv, plan, need))
                or (scroll_npc != potion_npc and self._wants_shop(inv))
            )
        )
        if want_scroll_visit:
            if self._in_town() is False:
                return rep
            npc = self.open_trade(scroll_npc)
            if npc is None:
                rep.fail(f"could not open trade with {scroll_npc.title()}")
                if self._in_town() is False:
                    return rep
                if cur_town == 40 and need and (need.hp or need.mp):
                    npc_fb = self.open_trade("lysander")
                    if npc_fb is not None:
                        self._buy_potions(npc_fb, need, rep)
                        self.close_panels()
            else:
                self._sell_decisions(ready_sell, rep)
                if self.interrupted():
                    return rep
                inv, plan, need = self.plan("town")
                todo = [d for d in (plan.identify if plan else [])
                        if not d.item.identified]
                need_isc = (max(0, len(todo) - inv.charges("ibk", "isc"))
                            if inv else 0)
                if need_isc > 0 \
                        and self._gold() >= self.MIN_VENDOR_GOLD["isc"]:
                    bought_id = 0
                    if need and need.fill_id and self._gold() >= 1000 \
                            and self.fill_tome(npc, "isc", rep):
                        bought_id = 1
                    else:
                        can_buy = min(
                            need_isc,
                            self._gold() // self.MIN_VENDOR_GOLD["isc"])
                        if can_buy > 0:
                            bought_id = self.buy(npc, ["isc"], can_buy, rep)
                    if bought_id > 0:
                        self.close_panels()
                        self._identify_and_equip(rep)
                        if self.interrupted():
                            return rep
                        inv, plan, need = self.plan("town")
                        if plan and (
                                plan.sell
                                or _needs_scrolls_or_tomes(inv, need)
                                or (scroll_npc == potion_npc
                                    and self._needs_akara(inv, plan, need))):
                            npc = self.open_trade(scroll_npc)
                        else:
                            npc = None
                if npc is not None:
                    if plan and plan.sell:
                        self._sell_decisions(plan.sell, rep)
                    if self.interrupted():
                        return rep
                    inv, plan, need = self.plan("town")
                    if need is not None:
                        self._scrolls(npc, need, rep)
                        if scroll_npc == potion_npc:
                            self._buy_potions(npc, need, rep)
                    self._shop_open_vendor(scroll_npc, npc, rep)
                    self.close_panels()

        # Re-check stray belt columns now that loot sales may have raised gold.
        if not self.interrupted() and self._in_town() is not False:
            inv, plan, need = self.plan("town")
            if need is not None and need.drink:
                if self.drink_strays(need.drink, rep):
                    inv, plan, need = self.plan("town")
                    if (scroll_npc == potion_npc and need is not None
                            and ((need.hp and self._gold() >= self.MIN_VENDOR_GOLD["hp1"])
                                 or (need.mp and self._gold() >= self.MIN_VENDOR_GOLD["mp1"]))):
                        npc2 = self.open_trade(potion_npc)
                        if npc2 is not None:
                            self._buy_potions(npc2, need, rep)
                            self.close_panels()

        if potion_npc != scroll_npc and not self.interrupted():
            if self._in_town() is False:
                return rep
            inv, plan, need = self.plan("town")
            want_hp = bool(
                need and need.hp
                and (self._gold() >= self.MIN_VENDOR_GOLD["hp1"]
                     or (plan and plan.sell)))
            want_mp = bool(
                need and need.mp
                and (self._gold() >= self.MIN_VENDOR_GOLD["mp1"]
                     or (plan and plan.sell)))
            if want_hp or want_mp:
                npc_p = self.open_trade(potion_npc)
                if npc_p is None:
                    rep.fail(f"could not open trade with {potion_npc.title()}")
                else:
                    if plan and plan.sell:
                        self._sell_decisions(plan.sell, rep)
                        inv, plan, need = self.plan("town")
                    if need is not None:
                        self._buy_potions(npc_p, need, rep)
                    self.close_panels()
        inv = self.inv()
        if self._belt_fillable(inv) and self.open_inventory():
            self.potions_to_belt(rep)
            self.close_panels()

        # 4. Charsi: sell any swapped gear FIRST, then Repair All & buy belt
        if self.interrupted() or self._in_town() is False:
            return rep
        inv, plan, need = self.plan("town")
        worn = self._worn_gear(inv)
        no_belt = inv is not None and inv.in_slot("belt") is None
        want_repair = bool(
            (plan and plan.repair and (inv.gold >= 10 or plan.sell))
            or (worn and inv.gold > 200))
        want_belt = bool(no_belt and (inv.gold >= 100
                                      or (plan and plan.sell)))
        if plan and (plan.sell or want_repair or want_belt):
            npc = self.open_trade(repair_npc, once_per_game=True)
            if npc is None:
                rep.fail(f"could not open trade with {repair_npc.title()}")
            else:
                if plan.sell:
                    self._sell_decisions(plan.sell, rep)
                if (plan.repair or worn) and self._gold() >= 5:
                    self.repair_all(rep)
                if no_belt and self._gold() >= 100:
                    belts = [s for s in self.vendor_stock(npc)
                             if "belt" in s.info.slots
                             and s.info.level_req <= inv.level
                             and s.info.str_req <= inv.strength]
                    if belts:
                        self.buy(npc, [belts[0].info.code], 1, rep)
                        inv2, plan2, _ = self.plan("town")
                        for d in plan2.equip if plan2 else []:
                            if d.slot == "belt":
                                self.equip(d, rep)
                self._shop_open_vendor(repair_npc, npc, rep)
                self.close_panels()

        # 4b. Free healer visit when still below 85% life (e.g. after low-HP chicken)
        if (not self.interrupted() and self._in_town() is not False
                and self._needs_heal()
                and time.monotonic() >= getattr(self, "_heal_fail_until", 0.0)):
            self._heal_at_npc(rep)

        # 5. Mercenary: resurrect only when gold covers it, then gear it
        if self.interrupted() or self._in_town() is False:
            return rep
        try:
            self._merc_revive_step(rep)
            self.merc_gear(rep)
        except Exception as exc:
            logger.error("TOWN: merc step failed: %s", exc)
        if self.interrupted():
            return rep

        # 6. shop: gear that improves the build, with spare gold only
        if self.interrupted() or self._in_town() is False:
            return rep
        try:
            self.shop(rep)
        except Exception as exc:
            logger.error("TOWN: shopping failed: %s", exc)

        # 6. the Horadric Cube: gem upgrades (and a quest recipe that is
        #    ready) before the stash puts gems into its stacking tab, where
        #    they are no longer items the bot can pick up
        if self.interrupted() or self._in_town() is False:
            return rep
        self.cube_work(rep)

        # 6. stash keepers
        if self.interrupted() or self._in_town() is False:
            return rep
        inv, plan, _ = self.plan("town")
        rw_jobs = self._runeword_jobs(max_age=0.0)
        if plan and (plan.stash or plan.withdraw or rw_jobs):
            if self.open_stash():
                for d in plan.stash:
                    if self.interrupted():
                        return rep
                    self.stash(d, rep)
                # charms in the personal stash that belong in the bag --
                # after stashing, which frees the cells they need
                for d in plan.withdraw:
                    if self.interrupted():
                        return rep
                    self.withdraw(d, rep)
                # runewords last: the bag has the most room now
                made = self.runeword_work(rep) if rw_jobs else []
                self.close_panels()
                if made:
                    self._wear_runewords(made, rep)
            else:
                rep.fail("could not open the stash")
        # 7. anything left to throw that a vendor would not take
        if plan and plan.drop and self.open_inventory():
            for d in plan.drop:
                self.drop(d, rep)
            self.close_panels()
        if not self._clear_cursor():
            rep.fail("an item is stuck on the cursor")
        rep.gold_after = self._gold()
        self.log("done", done=rep.done, failed=rep.failed,
                 gold=[rep.gold_before, rep.gold_after])
        if self.learner is not None:
            try:
                if initial_plan is not None:
                    for outcome_name, decs in (
                        ("equip", getattr(initial_plan, "equip", [])),
                        ("stash", getattr(initial_plan, "stash", [])),
                        ("sell", getattr(initial_plan, "sell", [])),
                        ("drop", getattr(initial_plan, "drop", [])),
                    ):
                        for d in decs:
                            # the code is on item.info (OwnedItem has no
                            # .code): reading item.code left the gear
                            # learner empty after 649 pickups (2026-11-22)
                            it = getattr(d, "item", None)
                            code = (getattr(it, "code", "")
                                    or getattr(getattr(it, "info", None),
                                               "code", ""))
                            if code:
                                self.learner.record_gear_outcome(
                                    code, outcome_name)
                self.learner.record_town_trip(
                    time.monotonic() - t0, len(rep.done), len(rep.failed))
            except Exception as exc:
                logger.debug("TOWN RL hook error: %s", exc)
        return rep

    def field_tidy(self) -> TownReport:
        """Outside town: identify with scrolls we carry, wear upgrades,
        drop junk when gold is comfortable. No vendor needed."""
        rep = TownReport()
        inv, plan, _ = self.plan("field")
        merc = self.merc_ready()
        if plan is None or not (plan.identify or plan.equip or plan.drop
                                or self._belt_fillable(inv) or merc):
            return rep
        if not self.open_inventory():
            return rep
        if inv.charges("ibk", "isc") > 0:
            for d in plan.identify:
                self.identify(d, rep)
        inv, plan, _ = self.plan("field")
        for d in plan.equip:
            if d.item.identified or d.item.quality < 4:
                self.equip(d, rep)
        inv, plan, _ = self.plan("field")
        for d in plan.drop:
            self.drop(d, rep)
        self.potions_to_belt(rep)
        self._clear_cursor()
        self.close_panels()
        if self.merc_ready():
            # the merc panel opens beside the inventory: do it here too, so
            # a bow picked up in the field is on the Rogue at once
            self.merc_gear(rep)
        return rep
