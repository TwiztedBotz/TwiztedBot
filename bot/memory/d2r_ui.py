"""
Which panels and menus are open, read from the game instead of the screen.

Found 2026-11-22 on build 7f2b08c15c71555c (patch 3.4) by toggling each
panel in game and diffing D2R.exe's writable data (tools/discover_state.py).
The full set was mapped on a client that turned out to be playing an ONLINE
character (a mistake, since stopped); the same client code serves offline
play, and inventory, ESC menu and "nothing open" were then re-confirmed on
the offline character NovaSorc. Offline only:

* D2R.exe+0x1ECE2D8: one byte per UI element, 1 = open. The indices follow
  classic D2's UI variables. Verified live:
      0x01 inventory      0x02 character   0x04 skill tree
      0x08 NPC menu       0x09 ESC menu    0x0A automap (on while shown)
      0x0B vendor trade (with 0x01 and 0x08)
      0x0E quest log      0x13 waypoint    0x18 stash (with 0x01)
  Index 0 is 1 while in a game. 0x14 and 0x1D are set with nothing open
  (HUD state); not used. Bytes from 0x20 on are not flags.
* D2R.exe+0x1E14BD8: which half of the screen a panel covers -- bit 0 the
  right (inventory, skill tree), bit 1 the left (character, quest log,
  waypoint, stash). 0 when the view is clear.

Not yet verified (kept out until seen live): Horadric Cube, mercenary
panel, gamble window. The screen checks stay the fallback
for those and for any build where `sane()` fails.
"""

from __future__ import annotations

from typing import Dict, Optional

UI_FLAGS_RVA = 0x1ECE2D8
UI_SIDE_RVA = 0x1E14BD8
# Only the first 0x20 entries are booleans: from 0x20 on the bytes hold
# other values (213, 228 ... seen), which would fail the sanity check.
UI_FLAG_COUNT = 0x20
VERIFIED_BUILD = "7f2b08c15c71555c"

IN_GAME = 0x00
INVENTORY = 0x01
CHARACTER = 0x02
SKILL_TREE = 0x04
NPC_MENU = 0x08
ESC_MENU = 0x09
AUTOMAP = 0x0A
TRADE = 0x0B
QUEST_LOG = 0x0E
WAYPOINT = 0x13
STASH = 0x18

NAMES = {INVENTORY: "inventory", CHARACTER: "character",
         SKILL_TREE: "skill_tree", NPC_MENU: "npc_menu", ESC_MENU: "esc_menu",
         AUTOMAP: "automap", TRADE: "trade", QUEST_LOG: "quest_log",
         WAYPOINT: "waypoint", STASH: "stash"}

# Panels that block clicks on the game world when open.
BLOCKING = (INVENTORY, CHARACTER, SKILL_TREE, NPC_MENU, ESC_MENU, TRADE,
            QUEST_LOG, WAYPOINT, STASH)

SIDE_RIGHT, SIDE_LEFT = 0x1, 0x2


class UIState:
    """Reads the UI flag array. `source` is a MemorySource (ProcessHandle or
    a test double), `module_base` the base of D2R.exe."""

    def __init__(self, source, module_base: int):
        self.src = source
        self.base = module_base

    def flags(self) -> Optional[bytes]:
        return self.src.read_or_none(self.base + UI_FLAGS_RVA, UI_FLAG_COUNT)

    def side(self) -> Optional[int]:
        return self.src.u8(self.base + UI_SIDE_RVA)

    @staticmethod
    def _sane(raw: Optional[bytes]) -> bool:
        # Every entry is a bool and the in-game flag is set; anything else
        # means the address is wrong for this build (or we are not in a
        # game, where these panels do not exist).
        return (raw is not None and len(raw) > IN_GAME and raw[IN_GAME] == 1
                and all(b in (0, 1) for b in raw))

    def sane(self) -> bool:
        return self._sane(self.flags())

    def is_open(self, index: int) -> Optional[bool]:
        raw = self.flags()
        if not self._sane(raw):
            return None
        return bool(raw[index])

    def open_panels(self) -> Optional[Dict[str, bool]]:
        """{name: open} for every verified panel, None if unreadable."""
        raw = self.flags()
        if not self._sane(raw):
            return None
        return {name: bool(raw[i]) for i, name in NAMES.items()}

    def any_blocking(self) -> Optional[bool]:
        raw = self.flags()
        if not self._sane(raw):
            return None
        return any(raw[i] for i in BLOCKING)

    def panels(self) -> Optional[Dict[str, bool]]:
        """Same keys as MemTown.panels() (inv / left / known), from memory.
        None when the flags cannot be trusted, so the caller falls back to
        the screen."""
        raw = self.flags()
        side = self.side()
        if not self._sane(raw) or side is None or side > 3:
            return None
        return {"known": True, "source": "memory",
                "inv": bool(raw[INVENTORY]),
                "left": bool(side & SIDE_LEFT),
                "right": bool(side & SIDE_RIGHT),
                "npc_menu": bool(raw[NPC_MENU]),
                "esc_menu": bool(raw[ESC_MENU]),
                "trade": bool(raw[TRADE]),
                "waypoint": bool(raw[WAYPOINT]),
                "stash": bool(raw[STASH])}
