"""
The Horadric Cube: put items in, Transmute, take the result out (Phase 4 of
docs/CAMPAIGN_PLAN.md). What to cube comes from bot/cube_recipes.py.

This D2R version has the cube built into the stash (user's screenshots,
2026-11-23): on the Gems, Materials and Runes tabs a 3x4 cube grid with a
Transmute button sits in the middle of the stash panel -- but only while
the cube is in the BAG. With the cube stashed those tabs show no cube
section ("when you stash the cube you cant use the cube section of the
tabs"). The cube may still live in the stash ("The cube can in fact be
stashed"): the bot then takes it into the bag, cubes, and puts it back on
the tab it came from (put_cube_back, at the end of run_recipes).

Each step is checked from memory:

  1. Nothing on the cursor (MemTown._clear_cursor puts a stray item back).
  2. Open the stash. A cube on a stash page goes to the bag (Ctrl + click
     on the Personal tab, then Shared). The Gems tab shows the cube grid.
  3. Anything in the cube that is not an input comes out first: picked up
     from its cube cell and put on a free bag cell.
  4. Each input: picked up in the bag (then on the cursor -- checked) and
     dropped on the cube icon in the bag, or on a free cube cell. Checked:
     the item is on page 3 (inside the cube), the cursor is empty.
  5. Transmute. Checked: every input id is gone and an item with the
     expected code is in the cube.
  6. The result: picked up and put on a free bag cell (Ctrl + click could
     send a gem into the stacking tab, or the staff into the stash).
  7. Close the panels; a stray cursor item goes back to the bag.
  8. After the last recipe: a cube that came from the stash goes back
     there (Ctrl + click on its tab).

Items stored in the cube are page 3 (stash items read page 4 in the
2026-11-21/22 logs, the classic D2 numbering, where the cube is 3). A
screenshot of the cube section is saved the first time (logs/), and on any
failed click, to check the positions against.
"""

from __future__ import annotations

from typing import Callable, List, Optional, Sequence, Tuple

from ..logkit import get_logger
from .d2r_items import OwnedItem

logger = get_logger("memory.d2r_cube")

PAGE_CUBE = 3
CUBE_LOC = f"page{PAGE_CUBE}"
CUBE_CODE = "box"
CUBE_W, CUBE_H = 3, 4

# The stash tabs' cube section at 1920x1080, measured on the user's
# screenshots of the Gems / Materials / Runes tabs (2026-11-23): the grid's
# cells run x 250-420, y 456-683; the Transmute button is under it.
DEFAULT_GRID = (250.0, 456.0, 57.0, 57.0)       # x0, y0, cell w, cell h
DEFAULT_TRANSMUTE = (335.0, 750.0)
CUBE_TAB = "gems"                                # any of gems/materials/runes


class CubeError(Exception):
    pass


class MemCube:
    """town: MemTown (input, inv, panels, open_inventory, open_stash,
    _bag_point, _mod_click, _clear_cursor, _held, _place_back, cursor_item,
    wait_until, sleep, close_panels, _save_shot, log, k)."""

    def __init__(self, town, cfg=None):
        self.town = town
        c = getattr(cfg, "cube", None) if cfg is not None else None
        grid = getattr(c, "grid", None) if c is not None else None
        tr = getattr(c, "transmute", None) if c is not None else None
        self.grid = tuple(grid) if grid and len(grid) == 4 else DEFAULT_GRID
        self.transmute_at = tuple(tr) if tr and len(tr) == 2 \
            else DEFAULT_TRANSMUTE
        self._shot_taken = False
        # the stash tab the cube was taken from, to go back there after
        self.borrowed_from: Optional[str] = None

    # ---- reading ---------------------------------------------------------
    def _items(self) -> List[OwnedItem]:
        inv = self.town.inv()
        return list(inv.items) if inv is not None else []

    def cube(self) -> Optional[OwnedItem]:
        """The cube, in the bag (where the stash tabs can use it)."""
        for it in self._items():
            if it.info.code == CUBE_CODE and it.location == "bag":
                return it
        return None

    def stashed_cube(self) -> Optional[OwnedItem]:
        for it in self._items():
            if it.info.code == CUBE_CODE and it.location.startswith("page") \
                    and it.location != CUBE_LOC:
                return it
        return None

    def owned(self) -> bool:
        return self.cube() is not None or self.stashed_cube() is not None

    def contents(self) -> List[OwnedItem]:
        return [i for i in self._items() if i.location == CUBE_LOC]

    def _where(self, item_id: int) -> Optional[str]:
        for it in self._items():
            if it.id == item_id:
                return it.location
        return None

    def free_cell(self, w: int, h: int) -> Optional[Tuple[int, int]]:
        used = set()
        for i in self.contents():
            iw, ih = i.size
            used |= {(i.x + dx, i.y + dy) for dx in range(iw)
                     for dy in range(ih)}
        for y in range(CUBE_H - h + 1):
            for x in range(CUBE_W - w + 1):
                if not any((x + dx, y + dy) in used for dx in range(w)
                           for dy in range(h)):
                    return x, y
        return None

    # ---- screen points ---------------------------------------------------
    def grid_point(self, x: int, y: int, w: int = 1, h: int = 1
                   ) -> Tuple[int, int]:
        x0, y0, cw, ch = self.grid
        k = getattr(self.town, "k", 1.0)
        return (int((x0 + cw * (x + w / 2.0)) * k),
                int((y0 + ch * (y + h / 2.0)) * k))

    def cell_point(self, it: OwnedItem) -> Tuple[int, int]:
        return self.grid_point(it.x, it.y, *it.size)

    def _transmute_point(self) -> Tuple[int, int]:
        k = getattr(self.town, "k", 1.0)
        return (int(self.transmute_at[0] * k), int(self.transmute_at[1] * k))

    # ---- panels ----------------------------------------------------------
    def _panels(self) -> dict:
        try:
            return self.town.panels() or {}
        except Exception:
            return {}

    def stash_open(self) -> bool:
        p = self._panels()
        if "stash" in p:
            return bool(p["stash"])
        return bool(p.get("left") and p.get("inv"))     # screen fallback

    def _tab(self, name: str) -> None:
        from .d2r_town import STASH_TABS
        k = getattr(self.town, "k", 1.0)
        x, y = STASH_TABS[name]
        self.town.input.click(int(x * k), int(y * k))
        self.town.sleep(0.25)

    def fetch_cube(self) -> bool:
        """With the stash open: a stashed cube back into the bag."""
        if self.cube() is not None:
            return True
        it = self.stashed_cube()
        if it is None:
            return False
        from .d2r_town import STASH_GRID, grid_point
        k = getattr(self.town, "k", 1.0)
        pt = grid_point(STASH_GRID, it.x, it.y, *it.size, k=k)
        for tab in ("personal", "shared"):
            self._tab(tab)
            self.town._mod_click("ctrl", pt)
            if self.town.wait_until(lambda: self.cube() is not None, 1.5):
                logger.info("CUBE: took the cube out of the stash (%s tab)",
                            tab)
                self.borrowed_from = tab
                return True
            self.town._clear_cursor(it)
        logger.warning("CUBE: the cube is in the stash and did not come "
                       "out (cell %d,%d)", it.x, it.y)
        return False

    def put_cube_back(self) -> bool:
        """The cube came from the stash: Ctrl + click it back onto the tab
        it came from. The user keeps it there ("the cube can in fact be
        stashed"); it only has to be in the bag while cubing."""
        tab, self.borrowed_from = self.borrowed_from, None
        if tab is None:
            return True
        cube = self.cube()
        if cube is None:
            return True                       # not in the bag: nothing to do
        t = self.town
        if not self.stash_open():
            t.close_panels()
            if not t.open_stash():
                logger.warning("CUBE: could not open the stash to put the "
                               "cube back; it stays in the bag")
                return False
        self._tab(tab)
        t._mod_click("ctrl", t._bag_point(cube))
        if t.wait_until(lambda: self.cube() is None
                        and self.stashed_cube() is not None
                        and t.cursor_item() is None, 1.5):
            logger.info("CUBE: the cube is back in the stash (%s tab)", tab)
            t.close_panels()
            return True
        t._clear_cursor(cube)
        t.close_panels()
        logger.warning("CUBE: the cube did not go back into the stash "
                       "(full?); it stays in the bag")
        return False

    def open(self) -> bool:
        """The stash open on a tab that shows the cube section, with the
        cube in the bag (the section is not there while it is stashed)."""
        if not self.stash_open():
            self.town.close_panels()
            if not self.town.open_stash():
                return False
        if self.cube() is None and not self.fetch_cube():
            return False
        self._tab(CUBE_TAB)
        if not self._shot_taken:
            self._shot_taken = True
            self.town._save_shot("cube_section")
        return True

    # ---- moving items ----------------------------------------------------
    def put_in(self, it: OwnedItem) -> bool:
        """Bag -> cube: dropped on the cube icon in the bag, or on a free
        cell of the cube section."""
        if self._where(it.id) == CUBE_LOC:
            return True
        cube = self.cube()
        if cube is None or self._where(it.id) != "bag":
            return False
        t = self.town
        t.input.click(*t._bag_point(it))
        if not t.wait_until(lambda: t._held(it) is not None, 1.0):
            t._clear_cursor(it)
            return False
        targets = [t._bag_point(cube)]
        cell = self.free_cell(*it.size)
        if cell is not None:
            targets.append(self.grid_point(cell[0], cell[1], *it.size))
        for pt in targets:
            t.input.click(*pt)
            if t.wait_until(lambda: self._where(it.id) == CUBE_LOC
                            and t.cursor_item() is None, 1.5):
                return True
            if t._held(it) is None:
                break                      # it went somewhere else
        logger.warning("CUBE: %s did not go into the cube (full?)",
                       it.describe())
        t._clear_cursor(it)
        return False

    def _bag_has_room(self, it: OwnedItem) -> bool:
        inv = self.town.inv()
        find = getattr(inv, "find_bag_space", None) if inv is not None \
            else None
        return find is None or find(*it.size) is not None

    def take_out(self, it: OwnedItem) -> bool:
        """Cube -> a free bag cell: picked up, then put down (Ctrl + click
        could send it into a stacking tab or the stash). With no room in the
        bag it is not picked up at all, and one the bag would not take goes
        back into the cube cell it came from: 2026-12-19 the Horadric Staff
        came out into a bag full of rejuvenation potions and stuck on the
        cursor."""
        t = self.town
        if self._where(it.id) != CUBE_LOC:
            return self._where(it.id) == "bag"
        if not self._bag_has_room(it):
            logger.warning("CUBE: no %dx%d room in the bag for %s -- it "
                           "stays in the cube", it.size[0], it.size[1],
                           it.describe())
            return False
        cell = (it.x, it.y)
        pt = self.cell_point(it)
        t.input.click(*pt)
        if not t.wait_until(lambda: t._held(it) is not None, 1.0):
            logger.warning("CUBE: could not take %s out of the cube (cell "
                           "%d,%d at %s -- check cube.grid)", it.describe(),
                           it.x, it.y, pt)
            t._save_shot("cube_take_out")
            return False
        t._place_back(t._held(it) or it)
        if t.wait_until(lambda: self._where(it.id) == "bag"
                        and t.cursor_item() is None, 1.5):
            return True
        if t._held(it) is not None:
            t.input.click(*self.grid_point(cell[0], cell[1], *it.size))
            if t.wait_until(lambda: self._where(it.id) == CUBE_LOC
                            and t.cursor_item() is None, 1.5):
                logger.warning("CUBE: the bag did not take %s -- put back "
                               "in the cube", it.describe())
                return False
        t._clear_cursor(it)
        return self._where(it.id) == "bag"

    def quest_items_inside(self) -> List[OwnedItem]:
        """A finished quest item left in the cube (no room in the bag when
        it was made): the quest needs it in the bag."""
        from ..cube_recipes import STAFF, WILL
        return [i for i in self.contents() if i.info.code in (STAFF, WILL)]

    def take_out_quest_items(self, put_back: bool = True) -> int:
        """Quest items left in the cube go to the bag, when it has room.
        put_back: a cube borrowed from the stash for this goes back (the
        caller does it when more cubing follows)."""
        stuck = [i for i in self.quest_items_inside()
                 if self._bag_has_room(i)]
        if not stuck:
            return 0
        t = self.town
        n = 0
        try:
            if not t._clear_cursor() or not self.open():
                return 0
            for it in stuck:
                if self.take_out(it):
                    logger.info("CUBE: %s taken out of the cube into the "
                                "bag", it.describe())
                    n += 1
        finally:
            t._clear_cursor()
            if put_back:
                self.put_cube_back()
            t.close_panels()
        return n

    # ---- the whole recipe ------------------------------------------------
    def transmute(self, inputs: Sequence[OwnedItem], output: str,
                  report=None) -> Optional[OwnedItem]:
        """Cube `inputs` into an item with code `output`; the new item
        (back in the bag, or left in the cube if it would not come out) or
        None. Always leaves the cursor empty and the panels closed."""
        t = self.town
        ids = {i.id for i in inputs}
        what = " + ".join(i.info.code for i in inputs) + f" -> {output}"
        try:
            if not t._clear_cursor():
                raise CubeError("an item is stuck on the cursor")
            if not self.owned():
                raise CubeError("no Horadric Cube")
            if not self.open():
                raise CubeError("could not open the stash's cube section "
                                "(is the cube in the bag?)")
            # first anything else in the cube out: it would take the room
            # the inputs need and spoil the recipe
            for other in [i for i in self.contents() if i.id not in ids]:
                if not self.take_out(other):
                    raise CubeError(f"{other.describe()} is in the cube "
                                    "and would spoil the recipe")
            for it in inputs:
                if not self.put_in(it):
                    raise CubeError(f"could not put {it.describe()} in")
            inside = {i.id for i in self.contents()}
            if inside != ids:
                raise CubeError(f"the cube holds {sorted(inside)}, not just "
                                f"the inputs {sorted(ids)}")
            t.input.click(*self._transmute_point())

            def made():
                now = self.contents()
                return (not any(i.id in ids for i in now)
                        and any(i.info.code == output for i in now))
            if not t.wait_until(made, 2.0, 0.1):
                t._save_shot("cube_transmute")
                raise CubeError("Transmute did nothing (check "
                                "cube.transmute)")
            new = next(i for i in self.contents() if i.info.code == output)
            if not self.take_out(new):
                logger.warning("CUBE: %s made, but it stays in the cube",
                               new.describe())
            logger.info("CUBE: %s", what)
            t.log("cube", recipe=what, made=new.as_dict())
            if report is not None:
                report.ok(f"cube {what}")
            return new
        except CubeError as exc:
            logger.warning("CUBE: %s failed: %s", what, exc)
            t.log("cube_failed", recipe=what, error=str(exc))
            if report is not None:
                report.fail(f"cube {what}: {exc}")
            return None
        finally:
            t.close_panels()
            t._clear_cursor()


def run_recipes(cube: MemCube, settings=None, report=None,
                quest_only: bool = False, names=None,
                limit: int = 12) -> int:
    """Transmute everything cube_recipes.plan() finds (or only recipes
    named in `names`), re-planning after each. Returns how many worked;
    stops at the first failure."""
    from ..cube_recipes import CubeSettings, plan
    s = settings or CubeSettings()
    done = 0
    tried = set()
    try:
        if cube.owned():
            cube.take_out_quest_items(put_back=False)
        for _ in range(limit):
            if not cube.owned():
                break
            todo = [r for r in plan(cube._items(), s)
                    if (not quest_only or r.quest)
                    and (names is None or r.name in names)]
            todo = [r for r in todo
                    if tuple(sorted(i.id for i in r.inputs)) not in tried]
            if not todo:
                break
            r = todo[0]
            tried.add(tuple(sorted(i.id for i in r.inputs)))
            logger.info("CUBE: %s (%s)", r.describe(), r.why)
            if cube.transmute(r.inputs, r.output, report) is None:
                break
            done += 1
    finally:
        cube.put_cube_back()                  # stashed before: stashed after
    return done


# ---- equip, use, restore ---------------------------------------------------

def wield(town, code: str) -> Tuple[bool, Optional[int]]:
    """Hold the item with `code` (Khalim's Will for the Compelling Orb):
    Shift + click it in the bag, which swaps it with the weapon in hand.
    (ok, id of the weapon it replaced or None)."""
    from .d2r_items import MODE_EQUIP
    inv = town.inv()
    if inv is None:
        return False, None
    for it in inv.items:
        if it.info.code == code and it.mode == MODE_EQUIP:
            return True, None                       # already in hand
    it = next((i for i in inv.items if i.info.code == code
               and i.location == "bag"), None)
    if it is None:
        return False, None
    before = inv.in_slot("right_hand") or inv.in_slot("left_hand")
    if not town.panels().get("inv") and not town.open_inventory():
        return False, None
    town._mod_click("shift", town._bag_point(it))
    ok = town.wait_until(lambda: (town._item(it.id) or it).mode == MODE_EQUIP,
                         1.5)
    town.close_panels()
    if not ok:
        town._clear_cursor(it)
        logger.warning("WIELD: could not take %s in hand", it.describe())
        return False, None
    logger.info("WIELD: %s in hand%s", it.describe(),
                f" (instead of {before.describe()})" if before else "")
    return True, before.id if before is not None else None


def use_item(town, code: str) -> bool:
    """Right-click the bag item with `code` (the Scroll of Resistance from
    Malah): True once it is gone from the bag. Nothing is done if it is
    not in the bag."""
    inv = town.inv()
    if inv is None:
        return False
    it = next((i for i in inv.items if i.info.code == code
               and i.location == "bag"), None)
    if it is None:
        return False
    if not town.panels().get("inv") and not town.open_inventory():
        return False
    pt = town._bag_point(it)
    town.input.click(pt[0], pt[1], button="right")
    ok = town.wait_until(lambda: town._item(it.id) is None, 2.0)
    town.close_panels()
    if ok:
        logger.info("USE: %s read", it.describe())
    else:
        logger.warning("USE: %s still in the bag after a right-click",
                       it.describe())
    return ok


def rewield(town, item_id: Optional[int]) -> bool:
    """Put the weapon `wield` replaced back in hand."""
    from .d2r_items import MODE_EQUIP
    if item_id is None:
        return True
    it = town._item(item_id)
    if it is None:
        return False
    if it.mode == MODE_EQUIP:
        return True
    if it.location != "bag":
        return False
    if not town.panels().get("inv") and not town.open_inventory():
        return False
    town._mod_click("shift", town._bag_point(it))
    ok = town.wait_until(lambda: (town._item(item_id) or it).mode
                         == MODE_EQUIP, 1.5)
    town.close_panels()
    if ok:
        logger.info("WIELD: %s back in hand", it.describe())
    else:
        town._clear_cursor(it)
        logger.warning("WIELD: %s did not go back in hand", it.describe())
    return ok


# ---- put an item into an object (the staff into the Orifice) --------------

# Clicking the Orifice opens a panel on the left with one slot for the
# staff (kolbot opens it, then submits the cursor item). Where that slot
# is at 1920x1080 is not measured yet (TODO verify live: a screenshot is
# saved when the panel opens), so a few points around the middle of the
# left panel are tried. Every one is well inside the panel frame (x 0-670,
# like the stash), where a click with an item held cannot drop it.
SLOT_POINTS = ((335, 420), (335, 330), (335, 510), (250, 420), (420, 420))
# The panel's button under the slot (user's screenshot 2026-11-24 18:13:
# slot box x 228-446, y 320-602; button at ~336,660). The staff only takes
# effect once it is pressed ("it didnt click transmute", 18:16).
SLOT_BUTTON = (336, 660)
# what shows the Orifice took the staff: the hole into Duriel's Lair
LAIR_ENTRANCE = 100


def place_in_object(town, objs, o, code: str, slot_points=SLOT_POINTS,
                    on_ground: Optional[Callable[[int], bool]] = None
                    ) -> bool:
    """Open object `o` (next to the character) and put the bag item with
    `code` into its slot. True once the item has left the character for
    good: not in the bag, not on the cursor, not on the ground.
    `on_ground(item_id)`: True when that item lies on the ground (it is
    then picked up again by the caller's loot code before returning)."""
    inv = town.inv()
    it = next((i for i in (inv.items if inv else [])
               if i.info.code == code and i.location == "bag"), None)
    k = getattr(town, "k", 1.0)

    def took() -> bool:
        """The object reacted: its mode changed or the lair opened."""
        try:
            now = [x for x in objs.find({o.cls})
                   if getattr(x, "id", None) == getattr(o, "id", None)]
            if now and now[0].mode != o.mode:
                return True
            return bool(objs.find({LAIR_ENTRANCE}))
        except Exception:
            return False

    def press() -> bool:
        town.input.click(int(SLOT_BUTTON[0] * k), int(SLOT_BUTTON[1] * k))
        ok = town.wait_until(took, 3.0, 0.1)
        logger.info("INSERT: pressed the panel button -- %s", "the object "
                    "took it" if ok else "no change seen")
        return ok

    def left_open() -> bool:
        return bool((town.panels() or {}).get("left"))

    if it is None:
        # not in the bag: maybe already in the slot from a try whose button
        # was never pressed -- open the panel and press it
        if town.cursor_item() is not None:
            return False
        for up in (22, 55, 95):
            objs.operate_once(o, up, wait=0.3)
            if town.wait_until(left_open, 1.5, 0.06):
                try:
                    return press()
                finally:
                    town.close_panels()
        return False
    if not town._clear_cursor():
        return False

    opened = False
    for up in (22, 55, 95):
        objs.operate_once(o, up, wait=0.3)
        if town.wait_until(left_open, 1.5, 0.06):
            opened = True
            break
    if not opened:
        logger.warning("INSERT: the %s panel did not open (object %d)",
                       code, o.cls)
        return False
    town._save_shot("object_slot_panel")
    if not (town.panels() or {}).get("inv"):
        town.open_inventory()

    def gone() -> bool:
        return town._item(it.id) is None and town.cursor_item() is None
    placed = False
    try:
        for x, y in slot_points:
            if town._held(it) is None:
                town.input.click(*town._bag_point(it))
                if not town.wait_until(lambda: town._held(it) is not None,
                                       1.0):
                    break
            town.input.click(int(x * k), int(y * k))
            if town.wait_until(gone, 1.0):
                if on_ground is not None and on_ground(it.id):
                    logger.warning("INSERT: %s fell to the ground (click at "
                                   "%d,%d) -- picked up again", code, x, y)
                    return False
                logger.info("INSERT: %s placed (slot at %d,%d)", code, x, y)
                town.log("insert", item=it.as_dict(), object=o.cls,
                         slot=[x, y])
                placed = True
                return press()
        town._save_shot("object_slot_failed")
        logger.warning("INSERT: %s did not go into the slot", code)
        return False
    finally:
        if not placed:              # a placed staff stays in the slot
            town._clear_cursor(it)
        town.close_panels()
