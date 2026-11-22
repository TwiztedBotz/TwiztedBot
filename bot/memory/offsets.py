"""
The offset profile: everything discovered about one specific D2R build.

Nothing here ships with values filled in. D2R's layout changes with every
patch, so a hardcoded offset is either stale or a guess, and a guess means
reading an arbitrary address and feeding whatever is there to the chicken
logic. The profile records which game build it was discovered against and is
treated as invalid when that changes.
"""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass, field, asdict
from typing import Dict, Optional

from ..logkit import get_logger
from .scanner import PointerChain

logger = get_logger("memory.offsets")


# Stat identifiers from D2's ItemStatCost table. These are game design, not
# memory layout, and have been stable since Lord of Destruction -- unlike
# every address in this file.
class Stat:
    STRENGTH = 0
    ENERGY = 1
    DEXTERITY = 2
    VITALITY = 3
    STAT_POINTS_LEFT = 4
    SKILL_POINTS_LEFT = 5
    LIFE = 6
    MAX_LIFE = 7
    MANA = 8
    MAX_MANA = 9
    STAMINA = 10
    MAX_STAMINA = 11
    LEVEL = 12
    EXPERIENCE = 13
    GOLD = 14
    GOLD_BANK = 15

    # Life, mana and stamina are stored as fixed point with 8 fractional
    # bits; the number the UI shows is value >> 8.
    FIXED_POINT = {LIFE, MAX_LIFE, MANA, MAX_MANA, STAMINA, MAX_STAMINA}

    NAMES = {
        0: "strength", 1: "energy", 2: "dexterity", 3: "vitality",
        4: "stat_points_left", 5: "skill_points_left",
        6: "life", 7: "max_life", 8: "mana", 9: "max_mana",
        10: "stamina", 11: "max_stamina", 12: "level",
        13: "experience", 14: "gold", 15: "gold_bank",
    }


@dataclass
class UnitLayout:
    """Field offsets inside D2R's UnitAny struct.

    All None until discovered. The unit-walking code refuses to run rather
    than reading from offset 0 and reporting nonsense.
    """
    size: Optional[int] = None
    unit_type: Optional[int] = None        # dwType: 0=player 1=monster 4=item
    txt_file_no: Optional[int] = None      # dwTxtFileNo: the monster/item id
    unit_id: Optional[int] = None
    mode: Optional[int] = None
    p_unit_data: Optional[int] = None
    p_path: Optional[int] = None
    p_stats_list: Optional[int] = None
    p_inventory: Optional[int] = None
    p_list_next: Optional[int] = None
    p_room_next: Optional[int] = None

    def complete(self, *fields_needed: str) -> bool:
        return all(getattr(self, f, None) is not None for f in fields_needed)


@dataclass
class StatListLayout:
    """Where the stat array lives inside a StatList struct."""
    stat_array_ptr: Optional[int] = None
    stat_count: Optional[int] = None
    entry_size: int = 8                    # {u16 subindex, u16 id, u32 value}
    entry_id_offset: int = 2
    entry_value_offset: int = 4


@dataclass
class PathLayout:
    """Player/monster world position."""
    x_pos: Optional[int] = None
    y_pos: Optional[int] = None
    x_offset: Optional[int] = None
    y_offset: Optional[int] = None
    p_room: Optional[int] = None


@dataclass
class InputLayout:
    """Where D2R keeps live input state in its own memory.

    Writing here injects input at the game's internal level, so it does not
    conflict with the user's real mouse and keyboard (which arrive through
    the OS input pipeline). All fields are None until discovered per build.
    """
    # Pointer chain to a 256-byte keyboard state buffer (one byte per VK,
    # non-zero = key down). Writing 0x80 presses a key; 0x00 releases it.
    key_state_chain: Optional[dict] = None
    # Direct address of the key-state buffer (alternative to a chain).
    key_state_addr: Optional[int] = None
    # Pointer chain / direct address for mouse X (screen coordinates).
    mouse_x_chain: Optional[dict] = None
    mouse_x_addr: Optional[int] = None
    # Pointer chain / direct address for mouse Y (screen coordinates).
    mouse_y_chain: Optional[dict] = None
    mouse_y_addr: Optional[int] = None
    # Pointer chain / direct address for mouse button state (bitmask).
    mouse_btn_chain: Optional[dict] = None
    mouse_btn_addr: Optional[int] = None

    def complete(self) -> bool:
        return (self.key_state_addr is not None or self.key_state_chain is not None) \
            and (self.mouse_x_addr is not None or self.mouse_x_chain is not None) \
            and (self.mouse_y_addr is not None or self.mouse_y_chain is not None)


@dataclass
class OffsetProfile:
    """One discovered profile, tied to one game build."""
    game_build: str = ""
    module_size: int = 0
    discovered_at: str = ""
    notes: str = ""

    # Tier A: direct pointer chains to single values. These are what the
    # discovery tool finds automatically, and they are enough to replace the
    # whole vision-based survival layer.
    chains: Dict[str, dict] = field(default_factory=dict)

    # Tier B: struct layouts, needed for monster and item enumeration.
    # Discovering these is manual reverse engineering; see README_MEMORY.md.
    unit: UnitLayout = field(default_factory=UnitLayout)
    stats: StatListLayout = field(default_factory=StatListLayout)
    path: PathLayout = field(default_factory=PathLayout)
    input: InputLayout = field(default_factory=InputLayout)

    # Tier B entry point: pointer chain to the local player's UnitAny.
    player_unit_chain: Optional[dict] = None

    # ------------------------------------------------------------------

    def get_chain(self, name: str) -> Optional[PointerChain]:
        raw = self.chains.get(name)
        return PointerChain.from_dict(raw) if raw else None

    def set_chain(self, name: str, chain: PointerChain) -> None:
        self.chains[name] = chain.to_dict()

    def player_unit(self) -> Optional[PointerChain]:
        return (PointerChain.from_dict(self.player_unit_chain)
                if self.player_unit_chain else None)

    @property
    def tier_a_ready(self) -> bool:
        """Enough to run survival and positioning from memory."""
        return all(k in self.chains for k in ("life", "max_life",
                                              "mana", "max_mana"))

    @property
    def tier_b_ready(self) -> bool:
        """Enough to enumerate monsters and ground items."""
        return (self.player_unit_chain is not None
                and self.unit.complete("unit_type", "p_list_next",
                                       "p_stats_list", "p_path")
                and self.stats.stat_array_ptr is not None)

    def status(self) -> str:
        bits = [f"build={self.game_build or 'unknown'}",
                f"chains={len(self.chains)}",
                f"tierA={'yes' if self.tier_a_ready else 'no'}",
                f"tierB={'yes' if self.tier_b_ready else 'no'}"]
        return "  ".join(bits)

    # ------------------------------------------------------------------

    def save(self, path: str) -> None:
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(asdict(self), fh, indent=2)
        logger.info("Saved offsets to %s (%s)", path, self.status())

    @classmethod
    def load(cls, path: str) -> Optional["OffsetProfile"]:
        if not os.path.exists(path):
            return None
        try:
            with open(path, "r", encoding="utf-8") as fh:
                raw = json.load(fh)
        except Exception as exc:
            logger.error("Could not read %s: %s", path, exc)
            return None
        profile = cls()
        for key, value in raw.items():
            if key == "unit":
                profile.unit = UnitLayout(**value)
            elif key == "stats":
                profile.stats = StatListLayout(**value)
            elif key == "path":
                profile.path = PathLayout(**value)
            elif key == "input":
                profile.input = InputLayout(**value)
            elif hasattr(profile, key):
                setattr(profile, key, value)
        return profile


def game_build_id(exe_path: str, module_size: int) -> str:
    """Identify the build so a stale profile is detected after a patch.

    Hashes the first megabyte of D2R.exe together with the module size. Fast,
    and it changes whenever the binary does -- which is exactly when every
    offset in the profile stops being trustworthy.
    """
    digest = hashlib.sha256()
    digest.update(str(module_size).encode())
    try:
        with open(exe_path, "rb") as fh:
            digest.update(fh.read(1 << 20))
    except Exception:
        return f"size:{module_size}"
    return digest.hexdigest()[:16]
