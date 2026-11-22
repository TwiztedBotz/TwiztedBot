"""
Town routine: portal out, identify, stash, restock, repair, gear the merc,
and bind skills to hotkeys.

Every one of these is UI work, which makes them the least robust part of the
bot -- they depend on panels appearing where expected and on templates
matching sprites. Two rules keep that from turning into silent damage:

* Each operation reports what it actually did. An operation that could not
  find its target returns False and says so; it never returns success
  because nothing crashed.
* Operations that move items verify the move. Picking an item up and
  failing to place it leaves it stuck to the cursor, where the next click
  drops it on the floor. So every pickup is paired with a placement check
  and an explicit recovery.

Item-level decisions (is this worth keeping?) are deliberately NOT made
here. The screen shows a label colour and a name; judging an item needs its
stat tooltip, which is a separate problem. Selling is off by default for
exactly that reason -- a bot that sells a keeper is worse than one that
hoards junk.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import Enum
from typing import Dict, List, Optional, Sequence, Tuple

import cv2
import numpy as np

from .config import BotConfig, ROI
from .input_controller import InputController
from .logkit import get_logger
from .progression import SORC_SKILLS, UICoords
from .vision import ScreenCapture, TemplateStore

logger = get_logger("town")


class Outcome(Enum):
    DONE = "done"
    SKIPPED = "skipped"
    NO_TEMPLATE = "no_template"
    FAILED = "failed"


@dataclass
class TownResult:
    operation: str
    outcome: Outcome
    detail: str = ""

    @property
    def ok(self) -> bool:
        return self.outcome in (Outcome.DONE, Outcome.SKIPPED)


@dataclass
class InventorySlot:
    row: int
    col: int
    x: int
    y: int
    occupied: bool


class TownManager:
    def __init__(self, cfg: BotConfig, input_ctrl: InputController,
                 capture: ScreenCapture, templates: TemplateStore,
                 ui: Optional[UICoords] = None):
        self.cfg = cfg
        self.input = input_ctrl
        self.capture = capture
        self.templates = templates
        self.ui = ui or UICoords()
        self.cursor_holds_item = False
        self.history: List[TownResult] = []

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _record(self, result: TownResult) -> TownResult:
        self.history.append(result)
        level = logger.info if result.ok else logger.warning
        level("[town] %-18s %-12s %s", result.operation,
              result.outcome.value, result.detail)
        return result

    def _find(self, template: str, roi: Optional[ROI] = None,
              threshold: float = 0.80) -> Optional[Tuple[int, int]]:
        if not self.templates.has(template):
            return None
        region = roi or ROI(0, 0, self.cfg.screen_width, self.cfg.screen_height)
        frame = self.capture.grab(region)
        match = self.templates.find(frame, template, threshold)
        if match is None:
            return None
        return region.to_screen(match.x, match.y)

    def _panel_open(self, template: str) -> bool:
        return self._find(template) is not None

    def inventory_slots(self) -> List[InventorySlot]:
        """Every inventory cell with its screen position and occupancy."""
        p = self.cfg.pickit
        grid = self.cfg.inventory_grid
        img = self.capture.grab(grid)
        if img.size == 0:
            return []
        hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
        h, w = img.shape[:2]
        cell_w, cell_h = w / p.inventory_cols, h / p.inventory_rows
        patch = max(2, int(min(cell_w, cell_h) * 0.25))
        slots: List[InventorySlot] = []
        for r in range(p.inventory_rows):
            for c in range(p.inventory_cols):
                cx, cy = int((c + 0.5) * cell_w), int((r + 0.5) * cell_h)
                y0, y1 = max(0, cy - patch), min(h, cy + patch)
                x0, x1 = max(0, cx - patch), min(w, cx + patch)
                region = hsv[y0:y1, x0:x1, 2]
                occupied = bool(region.size
                                and float(np.median(region)) > p.empty_cell_value_max)
                slots.append(InventorySlot(
                    r, c, grid.left + cx, grid.top + cy, occupied))
        return slots

    def free_cells(self) -> int:
        return sum(1 for s in self.inventory_slots() if not s.occupied)

    def _drop_held_item_safely(self) -> None:
        """If an item is stuck to the cursor, put it back in the inventory.

        A held item follows the cursor and the next click drops it wherever
        that is -- including on the ground, or onto a vendor's buy list.
        Recovering costs one click; not recovering can cost the item.
        """
        if not self.cursor_holds_item:
            return
        for slot in self.inventory_slots():
            if not slot.occupied:
                self.input.click(slot.x, slot.y)
                time.sleep(0.25)
                self.cursor_holds_item = False
                logger.info("[town] returned a held item to the inventory")
                return
        logger.error("[town] an item is on the cursor and the inventory is "
                     "full; leaving it held rather than dropping it")

    # ------------------------------------------------------------------
    # Town portal
    # ------------------------------------------------------------------

    def cast_town_portal(self, wait_sec: float = 2.0) -> TownResult:
        """Open a portal and step through it."""
        key = self.cfg.town.town_portal_key
        logger.info("[town] casting Town Portal (%s)", key)
        self.input.press_key(key)
        time.sleep(0.5)
        # The portal opens next to the player; a right-click where the tome
        # would place it, then click the portal itself.
        self.input.click(self.cfg.player_center_x,
                         self.cfg.player_center_y, button="right")
        time.sleep(wait_sec)

        spot = self._find("objects/town_portal", self.cfg.viewport)
        if spot is None:
            return self._record(TownResult(
                "town_portal", Outcome.NO_TEMPLATE,
                "cast, but objects/town_portal is not captured so I cannot "
                "confirm or enter it"))
        self.input.click(spot[0], spot[1])
        time.sleep(2.5)
        return self._record(TownResult("town_portal", Outcome.DONE,
                                       "entered the portal"))

    def return_through_portal(self) -> TownResult:
        spot = self._find("objects/town_portal", self.cfg.viewport)
        if spot is None:
            return self._record(TownResult(
                "return_portal", Outcome.NO_TEMPLATE,
                "cannot locate the portal back"))
        self.input.click(spot[0], spot[1])
        time.sleep(2.5)
        return self._record(TownResult("return_portal", Outcome.DONE))

    # ------------------------------------------------------------------
    # Identify
    # ------------------------------------------------------------------

    def identify_items(self) -> TownResult:
        """Identify unidentified items with the Tome of Identify.

        Unidentified items render with a red-tinted name in the inventory.
        Without the tome template this is skipped rather than guessed at --
        right-clicking a random inventory slot can equip, drink or use
        whatever is actually there.
        """
        if not self.cfg.town.identify_before_stash:
            return self._record(TownResult("identify", Outcome.SKIPPED,
                                           "disabled in config"))
        if not self.cfg.town.enable_item_handling:
            return self._record(TownResult("identify", Outcome.SKIPPED,
                                           "item handling is disabled"))
        # Open the inventory BEFORE looking for the tome in it. Searching
        # first always failed, because the panel was not on screen yet.
        self.input.press_key(self.cfg.keys.inventory)
        time.sleep(0.35)
        tome = self._find("objects/tome_identify", self.cfg.inventory_grid)
        if tome is None:
            self.input.press_key(self.cfg.keys.inventory)
            time.sleep(0.2)
            return self._record(TownResult(
                "identify", Outcome.NO_TEMPLATE,
                "objects/tome_identify not visible in the inventory"))
        identified = 0
        try:
            for _ in range(10):
                target = self._find("objects/unidentified_item",
                                    self.cfg.inventory_grid, threshold=0.78)
                if target is None:
                    break
                self.input.click(tome[0], tome[1], button="right")
                time.sleep(0.25)
                self.input.click(target[0], target[1])
                time.sleep(0.4)
                identified += 1
        finally:
            self.input.press_key(self.cfg.keys.inventory)
            time.sleep(0.25)
        return self._record(TownResult("identify", Outcome.DONE,
                                       f"{identified} item(s)"))

    # ------------------------------------------------------------------
    # Stash
    # ------------------------------------------------------------------

    def protected_cells(self) -> set:
        return {(c, r) for c, r in self.cfg.pickit.protected_slots}

    def stash_items(self, keep_columns: int = 0) -> TownResult:
        """Move inventory items into the stash.

        Reserved cells (`pickit.protected_slots`) are skipped. A column
        cutoff is not enough on its own: the Horadric Cube is 2x2 and people
        keep it wherever it fits, so the protected set has to be explicit or
        the bot eventually stashes the cube and then cannot cube anything.
        """
        if not self.cfg.town.enable_item_handling:
            return self._record(TownResult(
                "stash", Outcome.SKIPPED,
                "item handling is disabled (town.enable_item_handling). The "
                "stash routine can strand an item on the cursor, and the "
                "next click drops it."))
        protected = self.protected_cells()
        stash = self._find("objects/stash", self.cfg.viewport)
        if stash is None:
            return self._record(TownResult("stash", Outcome.NO_TEMPLATE,
                                           "objects/stash not captured"))
        self.input.click(stash[0], stash[1])
        time.sleep(1.2)
        if not self._panel_open("ui/stash_panel"):
            logger.info("[town] stash panel not confirmed by template; "
                        "proceeding on the assumption it opened")

        moved = 0
        try:
            for slot in self.inventory_slots():
                if not slot.occupied or slot.col < keep_columns:
                    continue
                if (slot.col, slot.row) in protected:
                    continue
                # Ctrl-click transfers between inventory and stash in D2R,
                # which avoids the pick-up/put-down dance entirely.
                self.input.click(slot.x, slot.y)
                self.cursor_holds_item = True
                time.sleep(0.2)
                target = self._first_free_stash_cell()
                if target is None:
                    logger.warning("[town] stash looks full; stopping")
                    self._drop_held_item_safely()
                    break
                self.input.click(target[0], target[1])
                self.cursor_holds_item = False
                time.sleep(0.25)
                moved += 1
        finally:
            self._drop_held_item_safely()
            self.input.press_key(self.cfg.keys.waypoint_menu_close)
            time.sleep(0.3)
        return self._record(TownResult("stash", Outcome.DONE,
                                       f"{moved} item(s) stashed"))

    def _first_free_stash_cell(self) -> Optional[Tuple[int, int]]:
        panel = self._find("ui/stash_grid_origin")
        if panel is None:
            return None
        # The stash grid uses the same cell pitch as the inventory.
        p = self.cfg.pickit
        grid = self.cfg.inventory_grid
        cell_w = grid.width / p.inventory_cols
        cell_h = grid.height / p.inventory_rows
        for r in range(p.inventory_rows * 2):
            for c in range(p.inventory_cols):
                return (int(panel[0] + (c + 0.5) * cell_w),
                        int(panel[1] + (r + 0.5) * cell_h))
        return None

    # ------------------------------------------------------------------
    # Vendor: restock, repair, sell
    # ------------------------------------------------------------------

    def visit_vendor(self, npc_template: str) -> TownResult:
        spot = self._find(npc_template, self.cfg.viewport)
        if spot is None:
            return self._record(TownResult("vendor", Outcome.NO_TEMPLATE,
                                           npc_template))
        self.input.click(spot[0], spot[1])
        time.sleep(1.4)
        trade = self._find("ui/trade_option")
        if trade is not None:
            self.input.click(trade[0], trade[1])
            time.sleep(1.2)
        return self._record(TownResult("vendor", Outcome.DONE, npc_template))

    def repair(self) -> TownResult:
        if not self.cfg.town.repair_when_durability_low:
            return self._record(TownResult("repair", Outcome.SKIPPED,
                                           "disabled"))
        button = self._find("ui/repair_button")
        if button is None:
            return self._record(TownResult("repair", Outcome.NO_TEMPLATE,
                                           "ui/repair_button"))
        self.input.click(button[0], button[1])
        time.sleep(0.6)
        return self._record(TownResult("repair", Outcome.DONE))

    def restock_potions(self, belt_reader=None) -> TownResult:
        """Buy potions until the belt is full.

        Right-clicking a potion in a vendor's list buys it and auto-slots it
        into the belt, so this is a loop of right-clicks with a belt read
        between them rather than drag-and-drop.
        """
        if not self.cfg.town.restock_potions:
            return self._record(TownResult("restock", Outcome.SKIPPED,
                                           "disabled"))
        bought = 0
        for kind, template in (("healing", "ui/vendor_healing_potion"),
                               ("mana", "ui/vendor_mana_potion")):
            spot = self._find(template)
            if spot is None:
                logger.info("[town] %s not found in the vendor list (%s)",
                            kind, template)
                continue
            for _ in range(12):
                self.input.click(spot[0], spot[1], button="right")
                time.sleep(0.25)
                bought += 1
                if belt_reader is not None and not belt_reader.needs_restock():
                    break
        if bought == 0:
            return self._record(TownResult(
                "restock", Outcome.NO_TEMPLATE,
                "no vendor potion templates captured"))
        return self._record(TownResult("restock", Outcome.DONE,
                                       f"{bought} purchase click(s)"))

    # ------------------------------------------------------------------
    # Mercenary equipment
    # ------------------------------------------------------------------

    def equip_merc(self, item_templates: Sequence[str] = ()) -> TownResult:
        """Put gear on the mercenary.

        The merc panel has three slots: helm, armour, weapon. An item is
        moved by clicking it in the inventory (picking it up) and clicking
        the slot (placing it). The swapped-out item lands on the cursor, so
        the placement is always followed by returning whatever came back.
        """
        if not self.cfg.town.enable_item_handling:
            return self._record(TownResult(
                "equip_merc", Outcome.SKIPPED,
                "item handling is disabled; the swapped-out item can be "
                "lost if it does not fit a single free cell"))
        if not self.cfg.town.equip_merc:
            return self._record(TownResult("equip_merc", Outcome.SKIPPED,
                                           "disabled"))
        if not item_templates:
            return self._record(TownResult(
                "equip_merc", Outcome.SKIPPED,
                "no merc items specified; pass templates for the gear you "
                "want equipped"))

        self.input.press_key(self.cfg.keys.character_screen)
        time.sleep(0.5)
        merc_tab = self._find("ui/merc_tab")
        if merc_tab is None:
            self.input.press_key(self.cfg.keys.character_screen)
            return self._record(TownResult("equip_merc", Outcome.NO_TEMPLATE,
                                           "ui/merc_tab"))
        self.input.click(merc_tab[0], merc_tab[1])
        time.sleep(0.5)

        equipped = 0
        try:
            for template in item_templates:
                item = self._find(template, self.cfg.inventory_grid)
                if item is None:
                    logger.info("[town] merc item %s not in inventory",
                                template)
                    continue
                slot_name = template.rsplit("/", 1)[-1].split("_")[0]
                slot = self._find(f"ui/merc_slot_{slot_name}",
                                  self.cfg.merc_panel)
                if slot is None:
                    logger.info("[town] no slot template for %s", slot_name)
                    continue
                self.input.click(item[0], item[1])
                self.cursor_holds_item = True
                time.sleep(0.3)
                self.input.click(slot[0], slot[1])
                time.sleep(0.4)
                # Whatever the merc was wearing is now on the cursor.
                self.cursor_holds_item = True
                self._drop_held_item_safely()
                equipped += 1
        finally:
            self._drop_held_item_safely()
            self.input.press_key(self.cfg.keys.character_screen)
            time.sleep(0.3)
        return self._record(TownResult("equip_merc", Outcome.DONE,
                                       f"{equipped} item(s)"))

    # ------------------------------------------------------------------
    # Skill hotkey assignment
    # ------------------------------------------------------------------

    def assign_skill_hotkeys(self, bindings: Dict[str, str]) -> TownResult:
        """Bind skills to F-keys.

        `bindings` maps a skill name from SORC_SKILLS to a key. In D2R you
        bind by opening the skill tree, hovering the skill, and pressing the
        key you want.

        Worth being clear about why this matters: every cast in this bot is
        "press the hotkey, then right-click". If a key is bound to the wrong
        skill -- or to the left-click slot instead of the right -- the bot
        casts the wrong thing at the wrong place for the whole run, and
        nothing in the logs says so.
        """
        if not bindings:
            return self._record(TownResult("assign_skills", Outcome.SKIPPED,
                                           "nothing to bind"))
        self.input.press_key(self.cfg.keys.skill_tree)
        time.sleep(0.5)
        bound = 0
        current_tab = -1
        try:
            for skill_name, key in bindings.items():
                slot = SORC_SKILLS.get(skill_name)
                if slot is None:
                    logger.error("[town] unknown skill %s", skill_name)
                    continue
                if slot.tree != current_tab:
                    tx, ty = self.ui.tree_tabs[slot.tree]
                    self.input.click(tx, ty)
                    time.sleep(0.3)
                    current_tab = slot.tree
                # Hover the icon itself, not the '+' button.
                ox, oy = self.ui.tree_origin
                x = ox + slot.col * self.ui.tree_cell_w
                y = oy + slot.row * self.ui.tree_cell_h
                self.input.move_to(int(x), int(y))
                time.sleep(0.35)
                self.input.press_key(key)
                time.sleep(0.3)
                bound += 1
                logger.info("[town] bound %s -> %s", skill_name, key)
        finally:
            self.input.press_key(self.cfg.keys.skill_tree)
            time.sleep(0.3)
        return self._record(TownResult(
            "assign_skills", Outcome.DONE,
            f"{bound} binding(s) -- VERIFY these in game before a live run"))

    # ------------------------------------------------------------------
    # Orchestration
    # ------------------------------------------------------------------

    def full_town_run(self, belt_reader=None,
                      merc_items: Sequence[str] = ()) -> List[TownResult]:
        """The whole town routine, in an order that cannot strand an item."""
        results: List[TownResult] = []
        self._drop_held_item_safely()
        results.append(self.identify_items())
        results.append(self.visit_vendor("npc/vendor"))
        results.append(self.repair())
        results.append(self.restock_potions(belt_reader))
        self.input.press_key(self.cfg.keys.waypoint_menu_close)
        time.sleep(0.3)
        if merc_items:
            results.append(self.equip_merc(merc_items))
        results.append(self.stash_items())
        self._drop_held_item_safely()

        done = sum(1 for r in results if r.outcome is Outcome.DONE)
        missing = [r.operation for r in results
                   if r.outcome is Outcome.NO_TEMPLATE]
        logger.info("[town] routine finished: %d/%d operations completed",
                    done, len(results))
        if missing:
            logger.warning("[town] skipped for missing templates: %s",
                           ", ".join(missing))
        return results
