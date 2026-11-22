"""
The NPC menu that is open right now -- its NPC and its options, by name --
read from the game, so the bot picks "trade", "go east" or "gamble" by what
the option IS instead of by its line on screen.

Found 2026-11-22 on build 7f2b08c15c71555c (patch 3.4), offline character
NovaSorc, by diffing D2R.exe's data with Warriv's menu closed and open:

  D2R.exe+0x1EDAFB0  ptr -> menu object while a menu is up, else 0
  D2R.exe+0x1EDB0C0  the same pointer (used as a cross-check)

  menu +0x18  u32 option count (Cancel included)
       +0x30  char[] NPC name, as shown ("Warriv", "Deckard Cain")
       +0xA0  first option; options are 0x90 apart, text at option +0x20,
              a lower-case key independent of the game language:
              "talk", "go east", "hire", "cancel" ...

Verified on Warriv (talk / go east / cancel), Deckard Cain (talk / cancel)
and Kashya (talk / hire / cancel). Slots past the count keep text from
earlier menus, so only the first `count` are read.

While an NPC is TALKING (greeting speech, quest dialogue) there is no menu
object, although UI flag 0x08 (d2r_ui.NPC_MENU) is set: use this reader,
not that flag, to know whether options can be clicked.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional

MENU_PTR_RVA = 0x1EDAFB0
MENU_PTR_CHECK_RVA = 0x1EDB0C0
M_COUNT = 0x18
M_NAME = 0x30
M_FIRST = 0xA0
M_STRIDE = 0x90
M_TEXT = 0x20
TEXT_MAX = 0x40
MAX_OPTIONS = 8


@dataclass
class NpcMenu:
    npc: str
    options: List[str]

    def index(self, *wanted: str) -> Optional[int]:
        """Position of the first option whose key equals, or contains, one
        of `wanted` (in the order given). None when the NPC does not offer
        it -- e.g. no "go east" before Andariel."""
        for w in wanted:
            w = w.lower()
            for i, opt in enumerate(self.options):
                if opt == w:
                    return i
        for w in wanted:
            w = w.lower()
            for i, opt in enumerate(self.options):
                if w in opt:
                    return i
        return None

    def has(self, *wanted: str) -> bool:
        return self.index(*wanted) is not None


def _text(raw: bytes) -> Optional[str]:
    s = raw.split(b"\0", 1)[0]
    if not s or any(c < 32 or c > 126 for c in s):
        return None
    return s.decode("ascii")


def parse(raw: bytes) -> Optional[NpcMenu]:
    """NpcMenu from the bytes of a menu object, or None if they do not look
    like one (wrong build, half-built menu)."""
    need = M_FIRST + M_STRIDE * MAX_OPTIONS
    if raw is None or len(raw) < M_FIRST:
        return None
    count = int.from_bytes(raw[M_COUNT:M_COUNT + 4], "little")
    if not 1 <= count <= MAX_OPTIONS or len(raw) < min(
            need, M_FIRST + M_STRIDE * count):
        return None
    name = _text(raw[M_NAME:M_NAME + TEXT_MAX])
    if name is None:
        return None
    options = []
    for i in range(count):
        at = M_FIRST + M_STRIDE * i + M_TEXT
        t = _text(raw[at:at + TEXT_MAX])
        if t is None:
            return None
        options.append(t.lower())
    if options[-1] != "cancel":
        return None
    return NpcMenu(name, options)


class NpcMenuReader:
    def __init__(self, source, module_base: int):
        self.src = source
        self.base = module_base

    def current(self) -> Optional[NpcMenu]:
        """The open menu, or None (no menu up, NPC still talking, or the
        layout does not match this build)."""
        ptr = self.src.pointer(self.base + MENU_PTR_RVA)
        if not ptr:
            return None
        if self.src.pointer(self.base + MENU_PTR_CHECK_RVA) != ptr:
            return None
        raw = self.src.read_or_none(ptr, M_FIRST + M_STRIDE * MAX_OPTIONS)
        return parse(raw)
