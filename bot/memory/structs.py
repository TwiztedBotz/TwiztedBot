"""
Walking D2R's unit and stat structures.

This is Tier B. It needs struct offsets that only manual reverse engineering
produces, and it refuses to run without them rather than reading offset 0 and
reporting confident nonsense. Tier A (pointer chains straight to life, mana
and position) covers the survival loop and needs none of this.

What Tier B buys you, once the offsets exist: real monster lists with their
type ids and stats, which means real immunity data instead of inferring it
from a stalemate, and real ground-item data instead of reading label colours.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Iterator, List, Optional

from ..logkit import get_logger
from .offsets import OffsetProfile, Stat
from .process import MemorySource

logger = get_logger("memory.structs")

UNIT_PLAYER = 0
UNIT_MONSTER = 1
UNIT_OBJECT = 2
UNIT_MISSILE = 3
UNIT_ITEM = 4
UNIT_TILE = 5

UNIT_TYPE_NAMES = {0: "player", 1: "monster", 2: "object", 3: "missile",
                   4: "item", 5: "tile"}


@dataclass
class Unit:
    address: int
    unit_type: int
    txt_file_no: int = 0
    unit_id: int = 0
    mode: int = 0
    x: int = 0
    y: int = 0
    stats: Dict[int, int] = field(default_factory=dict)

    @property
    def kind(self) -> str:
        return UNIT_TYPE_NAMES.get(self.unit_type, f"type{self.unit_type}")

    def stat(self, stat_id: int, default: int = 0) -> int:
        value = self.stats.get(stat_id, default)
        if stat_id in Stat.FIXED_POINT:
            return value >> 8
        return value

    @property
    def life(self) -> int:
        return self.stat(Stat.LIFE)

    @property
    def max_life(self) -> int:
        return self.stat(Stat.MAX_LIFE)

    @property
    def life_pct(self) -> float:
        top = self.max_life
        return 100.0 * self.life / top if top > 0 else 0.0

    @property
    def alive(self) -> bool:
        return self.life > 0


class StructReader:
    def __init__(self, source: MemorySource, profile: OffsetProfile):
        self.source = source
        self.profile = profile

    # ------------------------------------------------------------------

    def read_stats(self, unit_address: int) -> Dict[int, int]:
        """Read a unit's stat table into {stat_id: raw_value}."""
        unit = self.profile.unit
        layout = self.profile.stats
        if unit.p_stats_list is None or layout.stat_array_ptr is None:
            return {}
        stat_list = self.source.pointer(unit_address + unit.p_stats_list)
        if stat_list is None:
            return {}
        array = self.source.pointer(stat_list + layout.stat_array_ptr)
        if array is None:
            return {}
        count = 0
        if layout.stat_count is not None:
            count = self.source.u16(stat_list + layout.stat_count) or 0
        # A unit with hundreds of stats is a misread, not a real unit.
        count = max(0, min(count, 512))
        if count == 0:
            return {}

        blob = self.source.read_or_none(array, count * layout.entry_size)
        if blob is None:
            return {}
        out: Dict[int, int] = {}
        for i in range(count):
            base = i * layout.entry_size
            entry = blob[base:base + layout.entry_size]
            if len(entry) < layout.entry_size:
                break
            stat_id = int.from_bytes(
                entry[layout.entry_id_offset:layout.entry_id_offset + 2],
                "little")
            value = int.from_bytes(
                entry[layout.entry_value_offset:layout.entry_value_offset + 4],
                "little", signed=True)
            out[stat_id] = value
        return out

    def read_position(self, unit_address: int) -> tuple:
        unit = self.profile.unit
        path = self.profile.path
        if unit.p_path is None or path.x_pos is None or path.y_pos is None:
            return (0, 0)
        p_path = self.source.pointer(unit_address + unit.p_path)
        if p_path is None:
            return (0, 0)
        x = self.source.u16(p_path + path.x_pos) or 0
        y = self.source.u16(p_path + path.y_pos) or 0
        return (x, y)

    def read_unit(self, address: int, with_stats: bool = True) -> Optional[Unit]:
        layout = self.profile.unit
        if layout.unit_type is None:
            return None
        unit_type = self.source.u32(address + layout.unit_type)
        if unit_type is None or unit_type > 5:
            return None
        unit = Unit(address=address, unit_type=unit_type)
        if layout.txt_file_no is not None:
            unit.txt_file_no = self.source.u32(address + layout.txt_file_no) or 0
        if layout.unit_id is not None:
            unit.unit_id = self.source.u32(address + layout.unit_id) or 0
        if layout.mode is not None:
            unit.mode = self.source.u32(address + layout.mode) or 0
        unit.x, unit.y = self.read_position(address)
        if with_stats:
            unit.stats = self.read_stats(address)
        return unit

    # ------------------------------------------------------------------

    def player_unit(self, module_base: int) -> Optional[Unit]:
        chain = self.profile.player_unit()
        if chain is None:
            return None
        address_holder = chain.resolve(self.source, module_base)
        if address_holder is None:
            return None
        unit_address = self.source.pointer(address_holder)
        if unit_address is None:
            return None
        return self.read_unit(unit_address)

    def walk_list(self, head_address: int, max_units: int = 512
                  ) -> Iterator[Unit]:
        """Follow pListNext from a unit, guarding against cycles.

        A corrupt or stale pointer turns this into an infinite walk, so both
        a visited set and a hard cap are mandatory, not defensive padding.
        """
        layout = self.profile.unit
        if layout.p_list_next is None:
            return
        seen = set()
        address: Optional[int] = head_address
        while address and address not in seen and len(seen) < max_units:
            seen.add(address)
            unit = self.read_unit(address)
            if unit is not None:
                yield unit
            address = self.source.pointer(address + layout.p_list_next)

    def nearby_monsters(self, module_base: int, origin: tuple,
                        radius: int = 40) -> List[Unit]:
        """Living monsters within `radius` game units of `origin`.

        Returns [] when Tier B offsets are absent -- callers fall back to the
        vision-based threat scan rather than acting on an empty list as if
        the area were clear.
        """
        if not self.profile.tier_b_ready:
            return []
        player = self.player_unit(module_base)
        if player is None:
            return []
        out: List[Unit] = []
        ox, oy = origin
        for unit in self.walk_list(player.address):
            if unit.unit_type != UNIT_MONSTER or not unit.alive:
                continue
            if abs(unit.x - ox) <= radius and abs(unit.y - oy) <= radius:
                out.append(unit)
        return out
