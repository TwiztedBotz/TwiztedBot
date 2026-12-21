"""
Belt management from memory: which column a potion belongs in, which key
to press, whether a potion on the ground is worth picking up, and what to
fix in town.

The game's rule (seen live 2026-11-15, and the user's own words: "if the
bot picks up potions while looting they fill empty belt slots first before
going into inventory"): a picked-up potion goes into a belt column that
already holds that kind and has room; failing that into an EMPTY column;
only then into the bag. So with both healing columns full, the next healing
potion takes the empty mana column -- and every mana potion after that goes
to the bag, out of reach in a fight. That run ended with 7 healing potions,
0 mana in the belt, "Out of mana -- staff melee", and a town trip that
bought no mana because the mana column was "full".

Three rules fix it:
  1. pickup: don't pick up a potion that would land in a column meant for
     another kind (unless the character has none of that kind at all);
  2. drinking: drink a potion that sits in the wrong column FIRST -- that
     frees the column for its own kind;
  3. town: drink stray potions out of the wrong columns (in town it costs
     nothing but a cheap potion), then buy and fill each column with its
     own kind.

Columns come from the profile (belt.column_types, keys 1-4). A rejuv column
with no rejuvenation potions owned may hold healing/mana overflow: a slot
that would otherwise stay empty.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple

KIND = {"healing": "hp", "mana": "mp", "rejuv": "rv"}
NAMES = {"hp": "healing", "mp": "mana", "rv": "rejuvenation"}
DEFAULT = ("hp", "hp", "mp", "rv")


@dataclass(frozen=True)
class BeltLayout:
    kinds: Tuple[str, ...] = DEFAULT

    @classmethod
    def from_config(cls, cfg) -> "BeltLayout":
        types = list(getattr(getattr(cfg, "belt", None), "column_types",
                             None) or [])
        kinds = tuple(KIND.get(str(t).strip().lower(), "") for t in types)
        if len(kinds) != 4 or "" in kinds:
            return cls()
        return cls(kinds)

    @staticmethod
    def key(col: int) -> str:
        return str(col + 1)

    def columns_for(self, kind: str) -> List[int]:
        return [c for c, k in enumerate(self.kinds) if k == kind]

@dataclass
class BeltView:
    """What is in the belt: per column, bottom potion first."""
    rows: int
    cols: List[List[str]]           # "hp" / "mp" / "rv" / "x" (not a potion)

    @classmethod
    def from_inventory(cls, inv) -> "BeltView":
        cols: List[List[Tuple[int, str]]] = [[] for _ in range(4)]
        for slot, it in inv.belt().items():
            kind = getattr(it.info, "potion", None) or "x"
            cols[slot % 4].append((slot // 4, kind))
        return cls(rows=inv.belt_rows,
                   cols=[[k for _, k in sorted(c)] for c in cols])

    @classmethod
    def of(cls, rows: int, *cols: str) -> "BeltView":
        """Test helper: BeltView.of(2, "hp hp", "hp", "", "mp")."""
        return cls(rows=rows, cols=[c.split() for c in cols])

    @property
    def columns(self) -> List[List[str]]:
        return self.cols

    def bottom(self, col: int) -> Optional[str]:
        return self.cols[col][0] if self.cols[col] else None

    def count(self, kind: str) -> int:
        return sum(c.count(kind) for c in self.cols)

    def free(self, col: int) -> int:
        return max(0, self.rows - len(self.cols[col]))

    def describe(self, layout: BeltLayout) -> str:
        parts = []
        for c, items in enumerate(self.cols):
            parts.append(f"{c + 1}:{layout.kinds[c]}[{' '.join(items) or '-'}]")
        return " ".join(parts)


def stray(view: BeltView, layout: BeltLayout, col: int) -> bool:
    """Is the potion at the bottom of this column in the wrong column?"""
    b = view.bottom(col)
    return b is not None and b != "x" and b != layout.kinds[col]


# ---- drinking ---------------------------------------------------------------

def drink_column(view: BeltView, layout: BeltLayout, kind: str
                 ) -> Optional[int]:
    """Column whose key drinks a `kind` potion now; None if there is none.

    A stray (in another kind's column) goes first: drinking it frees that
    column for its own kind. Then the column meant for this kind holding
    the most, so the columns empty evenly."""
    have = [c for c in range(4) if view.bottom(c) == kind]
    if not have:
        return None
    strays = [c for c in have if layout.kinds[c] != kind]
    if strays:
        return strays[0]
    return max(have, key=lambda c: (len(view.cols[c]), -c))


# ---- picking up -------------------------------------------------------------

def landing_column(view: BeltView, kind: str) -> Optional[int]:
    """Where the game puts a picked-up potion: a column of the same kind
    with room, else the first empty column, else None (the bag)."""
    for c in range(4):
        if view.cols[c] and view.cols[c][-1] == kind and view.free(c):
            return c
    for c in range(4):
        if not view.cols[c]:
            return c
    return None


@dataclass
class PickupCall:
    pick: bool
    reason: str
    lands: Optional[int] = None        # belt column, or None for the bag


# potions kept in the bag once the belt is full (18:31: same as
# readiness.BAG_RESERVE -- more is clutter). Rejuvenation was 99 until
# 2026-12-19: the bag filled with 14 of them, and the Horadric Staff made in
# the cube had no cell to go to and stuck on the cursor (user: "almost the
# entire inventory was full of rejuv potions"). Town now keeps this many and
# sells the rest (gear.potion_surplus).
BAG_RESERVE = {"hp": 2, "mp": 2, "rv": 4}
# picked up in the field: rejuvenation a little past the reserve, because
# town turns 3 rejuvenation into 1 full rejuvenation in the cube (the
# game's recipe "3 Rejuvenation Potions -> Full Rejuvenation Potion",
# cubemain) -- so the kept ones become full rejuvenation over time.
BAG_CARRY_MAX = {"hp": 2, "mp": 2, "rv": 6}
# From this level on no extra potion goes into the bag: the belt columns are
# refilled, and a potion with no column to land in is left on the ground
# (not picked, not bought, sold by town). User, 2026-12-20: "turn off extra
# potions being added to our bag/inventory after level 65 or so".
POTION_BAG_MAX_LEVEL = 65
SMALL_REJUV, FULL_REJUV = "rvs", "rvl"


def rejuv_cubes(small: int, full: int,
                reserve: int = BAG_RESERVE["rv"]) -> int:
    """How many times to cube 3 rejuvenation into 1 full rejuvenation: while
    the bag holds more rejuvenation potions than it keeps and three small
    ones are there. One plan for gear.potion_surplus (what town sells) and
    cube_recipes (what the cube makes), so they agree."""
    n = 0
    while small >= 3 and small + full > reserve:
        small, full, n = small - 3, full + 1, n + 1
    return n


def pickup_decision(view: BeltView, layout: BeltLayout, kind: str,
                    bag: Dict[str, int], bag_free: int,
                    level: int = 0) -> PickupCall:
    """Should the bot pick up a `kind` potion lying on the ground?"""
    lands = landing_column(view, kind)
    name = NAMES.get(kind, kind)
    if lands is None:
        if int(level or 0) >= POTION_BAG_MAX_LEVEL:
            return PickupCall(False, f"belt full and level {int(level)}: "
                                     f"potions go to the belt only")
        if bag_free < 1:
            return PickupCall(False, "belt and bag are full")
        if bag.get(kind, 0) >= BAG_CARRY_MAX.get(kind, 4):
            return PickupCall(False, f"belt full and the bag already holds "
                                     f"{bag.get(kind, 0)} {name}")
        return PickupCall(True, "belt full: to the bag as a refill")
    meant = layout.kinds[lands]
    if meant == kind:
        return PickupCall(True, f"to its own column {lands + 1}", lands)
    if kind == "rv":
        return PickupCall(True, "rejuvenation is always worth a slot", lands)
    if meant == "rv" and view.count("rv") == 0 and bag.get("rv", 0) == 0:
        return PickupCall(True, f"into the empty rejuv column {lands + 1} "
                                "(no rejuvenation potions owned)", lands)
    if view.count(kind) + bag.get(kind, 0) == 0:
        return PickupCall(True, f"no {name} at all: better in the "
                                f"{NAMES[meant]} column than nowhere", lands)
    return PickupCall(False, f"would take the {NAMES[meant]} column "
                             f"{lands + 1} (its own columns are full)", lands)


# ---- town -------------------------------------------------------------------

def town_drinks(view: BeltView, layout: BeltLayout, bag: Dict[str, int],
                gold: int) -> List[int]:
    """Keys (column indexes, one entry per press) to drink in town so each
    column can be filled with its own kind.

    Only bottom strays can be drunk: a stray above a right potion waits
    until the fight uses the one under it. A rejuv column's strays are
    drunk only when a rejuvenation potion in the bag can take the slot.
    Healing and mana strays are drunk when the column already holds its own
    kind above them, a replacement sits in the bag, or gold covers buying
    a replacement."""
    out: List[int] = []
    bag_rem: Dict[str, int] = dict(bag or {})
    gold_rem = max(0, int(gold or 0))
    prices = {"hp": 30, "mp": 60}
    for c in range(4):
        meant = layout.kinds[c]
        if meant in ("hp", "mp") and not view.cols[c]:
            used = min(view.rows, bag_rem.get(meant, 0))
            bag_rem[meant] = bag_rem.get(meant, 0) - used
    for c in range(4):
        meant = layout.kinds[c]
        if meant == "rv":
            if bag_rem.get("rv", 0) <= 0:
                continue
            for k in view.cols[c]:
                if k == meant or k in ("x", "rv"):
                    break
                out.append(c)
            continue
        strays: List[str] = []
        for k in view.cols[c]:
            if k == meant or k in ("x", "rv"):
                break
            strays.append(k)
        if not strays:
            continue
        rest = view.cols[c][len(strays):]
        if any(k == meant for k in rest):
            out.extend([c] * len(strays))
        elif bag_rem.get(meant, 0) > 0:
            bag_rem[meant] -= 1
            out.extend([c] * len(strays))
        elif gold_rem >= prices.get(meant, 60):
            gold_rem -= prices.get(meant, 60)
            out.extend([c] * len(strays))
    return out


def column_needs(view: BeltView, layout: BeltLayout,
                 after_drinks: Sequence[int] = ()) -> Dict[str, int]:
    """Potions of each kind needed to fill the columns meant for it, after
    the given town drinks. A column whose bottom is a stray that will not be
    drunk counts as full."""
    drunk: Dict[int, int] = {}
    for c in after_drinks:
        drunk[c] = drunk.get(c, 0) + 1
    want = {"hp": 0, "mp": 0, "rv": 0}
    for c in range(4):
        items = view.cols[c][drunk.get(c, 0):]
        meant = layout.kinds[c]
        if items and items[0] != meant:
            continue                  # a stray we keep: column stays as is
        want[meant] += max(0, view.rows - len(items))
    return want


def bag_to_belt_ok(view: BeltView, layout: BeltLayout, kind: str) -> bool:
    """Shift-clicking a bag potion uses the same landing rule as a pickup:
    only move it if it lands in a column meant for it (or the empty rejuv
    column when no rejuvenation is owned)."""
    lands = landing_column(view, kind)
    if lands is None:
        return False
    meant = layout.kinds[lands]
    return meant == kind or kind == "rv" or (
        meant == "rv" and view.count("rv") == 0)


class CachedBelt:
    """() -> BeltView from memory, re-read at most every `ttl` seconds (and
    right after a drink: invalidate()). For the survival thread."""

    def __init__(self, read_inventory, ttl: float = 0.5):
        import threading
        self._read = read_inventory
        self.ttl = ttl
        self._at: Optional[float] = None       # None: read on the next call
        self._view: Optional[BeltView] = None
        self._lock = threading.Lock()

    def invalidate(self) -> None:
        self._at = None

    def __call__(self) -> Optional[BeltView]:
        import time
        with self._lock:
            now = time.monotonic()
            if self._at is None or now - self._at > self.ttl:
                inv = self._read()
                self._view = BeltView.from_inventory(inv) if inv else None
                self._at = now
            return self._view


def rejuv_blocking(view: BeltView, layout: BeltLayout, kind: str
                   ) -> Optional[int]:
    """A rejuvenation potion at the bottom of a column meant for `kind`.
    Out of `kind` potions, drinking it gives life AND mana and frees the
    column for its own kind (14:57: one sat in the mana column, the trip
    bought no mana)."""
    for c in layout.columns_for(kind):
        if view.bottom(c) == "rv":
            return c
    return None
