"""
Deriving the UnitAny / StatList / Path layout from the known life address.

Tier A gives you one thing: the address holding your current life. That one
address is enough to unpick the rest, because D2's structures chain in a
fixed order and each link can be checked rather than assumed:

    UnitAny -> pStatsList -> StatList -> stat array -> {sub, id, value}

Working backwards:

1. The life value sits at +4 inside an 8-byte stat entry whose id field
   must read 6 (LIFE). If it does not, Tier A found something that merely
   correlates with life, and everything below would be built on sand -- so
   this is checked first and hard-fails.
2. Entries are contiguous, so scan outwards for the array start.
3. Find the pointer holding the array address: that is
   StatList + stat_array_ptr, for some unknown StatList base.
4. Find the pointer holding that StatList: that is UnitAny + p_stats_list.
5. With a unit base in hand, identify dwType by looking for a u32 of 0
   (player) in the header, pPath by finding a pointer to a struct holding
   two plausible world coordinates, and pListNext by finding the pointer
   that leads to another struct with a valid dwType.

Every candidate is validated against a property that random memory will not
satisfy, and the whole thing refuses rather than guessing when a step is
ambiguous. A wrong offset here does not error -- it reports monsters that
are not there, which is worse than reporting none.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from ..logkit import get_logger
from .offsets import OffsetProfile, PathLayout, Stat, StatListLayout, UnitLayout
from .process import MemorySource
from .scanner import PointerChain, build_pointer_index, find_pointer_chain

logger = get_logger("memory.unitdisc")

ENTRY_SIZE = 8
ID_OFFSET = 2
VALUE_OFFSET = 4
MAX_SANE_STAT_ID = 512
SEARCH_WINDOW = 0x400


@dataclass
class UnitDiscoveryResult:
    ok: bool = False
    reason: str = ""
    unit: UnitLayout = field(default_factory=UnitLayout)
    stats: StatListLayout = field(default_factory=StatListLayout)
    path: PathLayout = field(default_factory=PathLayout)
    player_unit_address: int = 0
    stat_array_address: int = 0
    stat_count: int = 0
    player_chain: Optional[PointerChain] = None

    def describe(self) -> str:
        if not self.ok:
            return f"not derived: {self.reason}"
        return (f"unit@0x{self.player_unit_address:X}  "
                f"type+0x{self.unit.unit_type:X}  "
                f"stats+0x{self.unit.p_stats_list:X}  "
                f"path+0x{self.unit.p_path:X}  "
                f"next+0x{self.unit.p_list_next:X}  "
                f"array+0x{self.stats.stat_array_ptr:X}  "
                f"({self.stat_count} stats)")


class UnitDiscovery:
    def __init__(self, source: MemorySource, life_value_address: int,
                 module_name: str, module_base: int, module_size: int):
        self.source = source
        self.life_address = life_value_address
        self.module_name = module_name
        self.module_base = module_base
        self.module_size = module_size
        self.result = UnitDiscoveryResult()

    # ------------------------------------------------------------------

    def verify_stat_entry(self) -> bool:
        """Confirm the life address really is a stat entry's value field."""
        entry_base = self.life_address - VALUE_OFFSET
        stat_id = self.source.u16(entry_base + ID_OFFSET)
        if stat_id is None:
            self.result.reason = "could not read the stat id field"
            return False
        if stat_id != Stat.LIFE:
            self.result.reason = (
                f"the 2 bytes before the life value read {stat_id}, not "
                f"{Stat.LIFE} (LIFE). Tier A probably found something that "
                f"tracks life rather than life itself.")
            return False
        logger.info("Stat entry confirmed: id field reads %d (LIFE)", stat_id)
        return True

    def _entry_id(self, address: int) -> Optional[int]:
        """The stat id of an entry, or None if it cannot be one.

        Rejects all-zero slots. Zeroed padding either side of the array
        reads as a perfectly valid-looking entry (id 0 is Strength), so
        without this the scan walks straight out of the array and the bounds
        come back nonsense.
        """
        stat_id = self.source.u16(address + ID_OFFSET)
        sub = self.source.u16(address)
        value = self.source.u32(address + VALUE_OFFSET)
        if stat_id is None or sub is None or value is None:
            return None
        if stat_id > MAX_SANE_STAT_ID or sub > 64:
            return None
        if stat_id == 0 and sub == 0 and value == 0:
            return None
        return stat_id

    def find_stat_array(self) -> Optional[Tuple[int, int]]:
        """Walk outwards from the life entry to the array bounds.

        D2 keeps the stat array sorted ascending by stat id, so each step
        has to be monotonic as well as structurally valid. That is what
        stops the scan drifting into neighbouring heap data.
        """
        entry_base = self.life_address - VALUE_OFFSET
        base_id = self._entry_id(entry_base)
        if base_id is None:
            self.result.reason = "the life entry does not parse as a stat"
            return None

        start, previous_id = entry_base, base_id
        while start - ENTRY_SIZE >= entry_base - SEARCH_WINDOW:
            candidate = start - ENTRY_SIZE
            candidate_id = self._entry_id(candidate)
            if candidate_id is None or candidate_id >= previous_id:
                break
            start, previous_id = candidate, candidate_id

        end, previous_id = entry_base, base_id
        count = 1
        limit = entry_base + SEARCH_WINDOW
        while end + ENTRY_SIZE <= limit:
            candidate = end + ENTRY_SIZE
            candidate_id = self._entry_id(candidate)
            if candidate_id is None or candidate_id <= previous_id:
                break
            end, previous_id = candidate, candidate_id
            count += 1
        count += (entry_base - start) // ENTRY_SIZE

        if count < 4:
            self.result.reason = (f"stat array too short ({count} entries) -- "
                                  f"expected at least life, max life, mana "
                                  f"and max mana")
            return None
        ids = []
        for i in range(min(count, 16)):
            value = self.source.u16(start + i * ENTRY_SIZE + ID_OFFSET)
            if value is not None:
                ids.append(value)
        logger.info("Stat array at 0x%X, %d entries, first ids %s",
                    start, count, ids[:8])
        return start, count

    # ------------------------------------------------------------------

    def _holders_of(self, index: Dict[int, List[int]], value: int,
                    window: int = 0) -> List[int]:
        """Addresses whose stored pointer equals `value` (optionally ±window)."""
        out: List[int] = []
        for delta in range(0, window + 1, 8):
            out.extend(index.get(value - delta, []))
            if delta:
                out.extend(index.get(value + delta, []))
        return out

    def derive(self, index: Optional[Dict[int, List[int]]] = None,
               player_type_value: int = 0) -> UnitDiscoveryResult:
        if not self.verify_stat_entry():
            return self.result
        found = self.find_stat_array()
        if found is None:
            return self.result
        array_address, stat_count = found
        self.result.stat_array_address = array_address
        self.result.stat_count = stat_count

        if index is None:
            logger.info("Building a pointer index for the unit search...")
            index = build_pointer_index(self.source)

        # --- StatList: whoever points at the array ---
        statlist_holders = index.get(array_address, [])
        if not statlist_holders:
            self.result.reason = ("nothing points at the stat array; it may "
                                  "be reached by a computed offset rather "
                                  "than a stored pointer")
            return self.result
        logger.info("%d pointer(s) reference the stat array",
                    len(statlist_holders))

        known_life = self.source.u32(self.life_address)

        # --- UnitAny: whoever points at the StatList ---
        # Many candidates will pass a shallow check -- a zeroed `mode` field
        # looks exactly like dwType == 0 (player). So every candidate is
        # taken all the way through to a ROUND TRIP: build the layout, read
        # the player's life back through it, and require it to match the
        # value Tier A already knows. Random memory does not survive that.
        tried = 0
        for holder in statlist_holders:
            for back in range(0, SEARCH_WINDOW + 1, 8):
                statlist_base = holder - back
                unit_holders = index.get(statlist_base, [])
                if not unit_holders:
                    continue
                for unit_holder in unit_holders:
                    for unit_back in range(0, SEARCH_WINDOW + 1, 8):
                        unit_base = unit_holder - unit_back
                        if not self._shallow_valid(unit_base,
                                                   player_type_value):
                            continue
                        tried += 1
                        candidate = self._try_candidate(
                            unit_base, statlist_base, array_address,
                            stat_count, unit_back, back, known_life)
                        if candidate:
                            logger.info("Accepted after %d candidate(s)",
                                        tried)
                            # Only now build the static chain to the player
                            # unit -- doing it per candidate would make the
                            # search unusably slow.
                            self._anchor_player(unit_base, index)
                            return self.result
        self.result.reason = (
            f"no unit layout survived the round-trip check "
            f"({tried} candidate(s) tried). The stat list may be reached by "
            f"a computed offset rather than a stored pointer.")
        return self.result

    def _shallow_valid(self, base: int, player_type_value: int) -> bool:
        """Cheap pre-filter: is there a dwType-looking field in the header?"""
        for type_offset in (0x00, 0x04, 0x08):
            value = self.source.u32(base + type_offset)
            if value == player_type_value:
                return True
        return False

    def _try_candidate(self, unit_base: int, statlist_base: int,
                       array_address: int, stat_count: int,
                       p_stats_list: int, stat_array_ptr: int,
                       known_life: Optional[int]) -> bool:
        """Build the full layout for one candidate and round-trip test it."""
        saved = (self.result.unit, self.result.stats, self.result.path)
        self.result.unit = UnitLayout()
        self.result.stats = StatListLayout()
        self.result.path = PathLayout()
        self.result.unit.p_stats_list = p_stats_list
        self.result.stats.stat_array_ptr = stat_array_ptr
        self.result.player_unit_address = unit_base

        for type_offset in (0x00, 0x04, 0x08):
            if self.source.u32(unit_base + type_offset) is not None:
                self.result.unit.unit_type = type_offset
                break

        self._finish(unit_base, statlist_base, array_address, stat_count)
        if self.result.ok and self._round_trip_ok(unit_base, known_life):
            return True
        self.result.unit, self.result.stats, self.result.path = saved
        self.result.ok = False
        return False

    def _round_trip_ok(self, unit_base: int,
                       known_life: Optional[int]) -> bool:
        """Read life back through the derived offsets, then prove it on a
        SECOND unit.

        Checking only the player is not enough, and the failure it misses is
        subtle. A layout shifted by a constant -- base+8 with every offset
        8 smaller -- reads the player perfectly, because both the base and
        the offsets moved together. It falls apart on any unit reached
        through a pointer, because that pointer lands on the unit's TRUE
        base while the offsets are still shifted. The result is a bot that
        reads its own life correctly and every monster as garbage.

        Walking pListNext and requiring the next unit's stats to parse is
        what pins the base down.
        """
        if known_life is None:
            return False
        from .structs import StructReader
        profile = OffsetProfile(unit=self.result.unit, stats=self.result.stats,
                                path=self.result.path)
        reader = StructReader(self.source, profile)

        stats = reader.read_stats(unit_base)
        if stats.get(Stat.LIFE) != known_life:
            return False

        layout = self.result.unit
        if layout.p_list_next is None:
            return False
        next_address = self.source.pointer(unit_base + layout.p_list_next)
        if next_address is None:
            # A lone unit cannot disambiguate the base, so do not accept it.
            logger.debug("no second unit to validate against")
            return False

        next_type = self.source.u32(next_address + (layout.unit_type or 0))
        if next_type is None or next_type > 5:
            logger.debug("second unit has an implausible dwType (%s)",
                         next_type)
            return False
        next_stats = reader.read_stats(next_address)
        if not next_stats:
            logger.debug("second unit's stat list did not parse -- the base "
                         "is probably shifted")
            return False
        if Stat.LIFE not in next_stats and Stat.MAX_LIFE not in next_stats:
            logger.debug("second unit has stats but no life entry")
            return False

        logger.info("Round-trip OK: player life %s, and a second unit "
                    "(type %d) parsed %d stats through the same offsets",
                    known_life, next_type, len(next_stats))
        return True

    def _finish(self, unit_base: int, statlist_base: int,
                array_address: int, stat_count: int) -> None:
        """Fill in the remaining offsets now that the unit base is known."""
        unit = self.result.unit

        # stat_count: a u16 near the array pointer matching the entry count
        for offset in range(0, 0x80, 2):
            value = self.source.u16(statlist_base + offset)
            if value == stat_count:
                self.result.stats.stat_count = offset
                break

        # txtFileNo / unitId / mode: small integers in the header
        for offset in range(0, 0x40, 4):
            if offset == unit.unit_type:
                continue
            value = self.source.u32(unit_base + offset)
            if value is None:
                continue
            if unit.txt_file_no is None and value < 0x1000:
                unit.txt_file_no = offset
            elif unit.unit_id is None and 0 < value < 0x100000:
                unit.unit_id = offset
                break

        # pPath: a pointer to a struct holding two plausible world coords
        for offset in range(0, 0x200, 8):
            pointer = self.source.pointer(unit_base + offset)
            if pointer is None or offset == unit.p_stats_list:
                continue
            coords = self._looks_like_path(pointer)
            if coords is not None:
                unit.p_path = offset
                self.result.path.x_pos, self.result.path.y_pos = coords
                logger.info("pPath at +0x%X (x at +0x%X, y at +0x%X)",
                            offset, coords[0], coords[1])
                break

        # pListNext: a pointer leading to another struct with a valid dwType
        for offset in range(0, 0x200, 8):
            if offset in (unit.p_stats_list, unit.p_path):
                continue
            pointer = self.source.pointer(unit_base + offset)
            if pointer is None:
                continue
            next_type = self.source.u32(pointer + (unit.unit_type or 0))
            if next_type is not None and next_type <= 5:
                next_stats = self.source.pointer(
                    pointer + (unit.p_stats_list or 0))
                if next_stats is not None:
                    unit.p_list_next = offset
                    logger.info("pListNext at +0x%X", offset)
                    break

        required = (unit.unit_type, unit.p_stats_list, unit.p_path,
                    unit.p_list_next)
        if any(v is None for v in required):
            self.result.reason = (
                "found the unit but not every field: "
                f"type={unit.unit_type} stats={unit.p_stats_list} "
                f"path={unit.p_path} next={unit.p_list_next}")
            self.result.ok = False
            return
        self.result.ok = True

    def _anchor_player(self, unit_base: int,
                       index: Dict[int, List[int]]) -> None:
        """Find a static pointer chain to the player unit so it survives a
        restart; without it the unit base must be re-found every session."""
        chain = find_pointer_chain(
            self.source, unit_base, self.module_name, self.module_base,
            self.module_size, max_depth=5, max_offset=0x600,
            pointer_index=index)
        if chain is None:
            logger.warning("No static chain to the player unit; Tier B will "
                           "need re-discovery each session")
            return
        self.result.player_chain = chain
        logger.info("Player unit anchored: %s", chain.describe())

    def _looks_like_path(self, address: int) -> Optional[Tuple[int, int]]:
        """Find two adjacent u16s that could be world coordinates.

        D2 world coordinates run to roughly 50,000 and a unit's x and y sit
        close together, so a pair of plausible values a few bytes apart is a
        strong signal. It is still only a signal -- confirm by movement with
        `confirm_path_by_movement` before trusting it.
        """
        for x_offset in range(0, 0x40, 2):
            x = self.source.u16(address + x_offset)
            if x is None or not (1 <= x <= 60000):
                continue
            for gap in (2, 4, 6, 8):
                y = self.source.u16(address + x_offset + gap)
                if y is not None and 1 <= y <= 60000:
                    return (x_offset, x_offset + gap)
        return None

    # ------------------------------------------------------------------

    def confirm_path_by_movement(self, before: Tuple[int, int],
                                 after: Tuple[int, int],
                                 min_delta: int = 2) -> bool:
        """Did the candidate coordinates actually change when the player moved?

        Plenty of u16 pairs look like coordinates. Only the real ones move.
        """
        moved = (abs(after[0] - before[0]) >= min_delta
                 or abs(after[1] - before[1]) >= min_delta)
        if not moved:
            logger.warning("Candidate position did not change (%s -> %s); "
                           "pPath is probably wrong", before, after)
        else:
            logger.info("Position confirmed by movement: %s -> %s",
                        before, after)
        return moved

    def apply_to(self, profile: OffsetProfile) -> bool:
        if not self.result.ok:
            return False
        profile.unit = self.result.unit
        profile.stats = self.result.stats
        profile.path = self.result.path
        if self.result.player_chain is not None:
            profile.player_unit_chain = self.result.player_chain.to_dict()
        return profile.tier_b_ready
