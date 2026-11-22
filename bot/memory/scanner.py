"""
Memory scanning: find a value, narrow it down, and turn it into something
stable you can read again next session.

The workflow mirrors how you would do it by hand:

1. `ValueScan.first()` collects every address holding a plausible value.
2. You change the value in game (take a hit), then `narrow()` keeps only the
   addresses that moved the right way. A few rounds of this cuts millions of
   candidates to a handful.
3. A raw address is useless next session -- the heap moves. `find_pointer_chain`
   walks backwards from the address to a static base inside D2R.exe, giving
   you `module + offset -> deref -> offset -> ...`, which survives a restart.

Step 3 is what separates this from a one-shot hack. Without it you would
re-scan on every launch.
"""

from __future__ import annotations

import struct
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Sequence, Set, Tuple

from ..logkit import get_logger
from .process import MemorySource, Region

logger = get_logger("memory.scanner")

CHUNK = 1 << 20          # 1 MiB read granularity


# ----------------------------------------------------------------------
# Signature (AOB) scanning
# ----------------------------------------------------------------------


def parse_pattern(pattern: str) -> Tuple[bytes, bytes]:
    """Parse 'AB ?? CD' into (bytes, mask) where mask 0xFF means 'must match'."""
    tokens = pattern.replace("\\x", " ").split()
    values = bytearray()
    mask = bytearray()
    for token in tokens:
        if token in ("??", "?", "*"):
            values.append(0)
            mask.append(0x00)
        else:
            values.append(int(token, 16))
            mask.append(0xFF)
    if not values:
        raise ValueError("empty pattern")
    return bytes(values), bytes(mask)


def match_at(haystack: bytes, index: int, values: bytes, mask: bytes) -> bool:
    if index + len(values) > len(haystack):
        return False
    for offset, (value, m) in enumerate(zip(values, mask)):
        if m and haystack[index + offset] != value:
            return False
    return True


def search_buffer(haystack: bytes, values: bytes, mask: bytes) -> List[int]:
    """All indices where the masked pattern matches.

    Anchors on the first non-wildcard byte and uses bytes.find to skip ahead,
    which keeps a mostly-wildcard pattern from degenerating into a byte-by-byte
    crawl over hundreds of megabytes.
    """
    hits: List[int] = []
    anchor = next((i for i, m in enumerate(mask) if m), None)
    if anchor is None:
        return hits
    anchor_byte = bytes([values[anchor]])
    start = 0
    while True:
        found = haystack.find(anchor_byte, start)
        if found < 0:
            break
        index = found - anchor
        if index >= 0 and match_at(haystack, index, values, mask):
            hits.append(index)
        start = found + 1
    return hits


def pattern_scan(source: MemorySource, pattern: str,
                 regions: Optional[Sequence[Region]] = None,
                 limit: int = 64) -> List[int]:
    """Find a byte signature. Returns absolute addresses."""
    values, mask = parse_pattern(pattern)
    regions = regions if regions is not None else source.regions(
        writable_only=False)
    found: List[int] = []
    overlap = len(values) - 1
    for region in regions:
        offset = 0
        carry = b""
        carry_base = region.base
        while offset < region.size:
            size = min(CHUNK, region.size - offset)
            data = source.read_or_none(region.base + offset, size)
            if data is None:
                offset += size
                carry = b""
                continue
            buffer = carry + data
            base = carry_base if carry else region.base + offset
            for index in search_buffer(buffer, values, mask):
                found.append(base + index)
                if len(found) >= limit:
                    return found
            carry = buffer[-overlap:] if overlap else b""
            carry_base = base + len(buffer) - len(carry)
            offset += size
    return found


# ----------------------------------------------------------------------
# Value scanning with iterative narrowing
# ----------------------------------------------------------------------

FORMATS: Dict[str, Tuple[str, int]] = {
    "u16": ("<H", 2), "i16": ("<h", 2),
    "u32": ("<I", 4), "i32": ("<i", 4),
    "u64": ("<Q", 8), "i64": ("<q", 8),
    "f32": ("<f", 4), "f64": ("<d", 8),
}


@dataclass
class ValueScan:
    source: MemorySource
    value_type: str = "u32"
    alignment: int = 4
    candidates: List[int] = field(default_factory=list)
    passes: int = 0

    @property
    def fmt(self) -> str:
        return FORMATS[self.value_type][0]

    @property
    def width(self) -> int:
        return FORMATS[self.value_type][1]

    def _iter_values(self, data: bytes, base: int):
        fmt, width = self.fmt, self.width
        step = self.alignment or 1
        unpack = struct.unpack_from
        for index in range(0, len(data) - width + 1, step):
            try:
                yield base + index, unpack(fmt, data, index)[0]
            except struct.error:
                continue

    def first(self, predicate: Callable[[float], bool],
              regions: Optional[Sequence[Region]] = None,
              max_candidates: int = 2_000_000) -> int:
        """Initial sweep over writable memory."""
        regions = regions if regions is not None else self.source.regions(
            writable_only=True)
        started = time.perf_counter()
        found: List[int] = []
        scanned = 0
        for region in regions:
            offset = 0
            while offset < region.size:
                size = min(CHUNK, region.size - offset)
                data = self.source.read_or_none(region.base + offset, size)
                offset += size
                if data is None:
                    continue
                scanned += len(data)
                for address, value in self._iter_values(
                        data, region.base + offset - size):
                    try:
                        if predicate(value):
                            found.append(address)
                            if len(found) >= max_candidates:
                                logger.warning(
                                    "Hit the candidate cap (%d). Narrow the "
                                    "predicate.", max_candidates)
                                self.candidates = found
                                self.passes = 1
                                return len(found)
                    except Exception:
                        continue
        self.candidates = found
        self.passes = 1
        logger.info("Scan 1: %d candidates from %.1f MiB in %.1fs",
                    len(found), scanned / 1048576.0,
                    time.perf_counter() - started)
        return len(found)

    def narrow(self, predicate: Callable[[float], bool]) -> int:
        """Re-test only the surviving candidates. Cheap, unlike `first`."""
        fmt, width = self.fmt, self.width
        survivors: List[int] = []
        for address in self.candidates:
            data = self.source.read_or_none(address, width)
            if data is None or len(data) < width:
                continue
            try:
                value = struct.unpack(fmt, data)[0]
            except struct.error:
                continue
            try:
                if predicate(value):
                    survivors.append(address)
            except Exception:
                continue
        self.candidates = survivors
        self.passes += 1
        logger.info("Scan %d: %d candidates remain", self.passes,
                    len(survivors))
        return len(survivors)

    def read_all(self) -> Dict[int, float]:
        out: Dict[int, float] = {}
        for address in self.candidates:
            data = self.source.read_or_none(address, self.width)
            if data and len(data) >= self.width:
                try:
                    out[address] = struct.unpack(self.fmt, data)[0]
                except struct.error:
                    pass
        return out


# ----------------------------------------------------------------------
# Turning an address into a stable pointer chain
# ----------------------------------------------------------------------


@dataclass
class PointerChain:
    module: str
    base_offset: int                 # offset from the module base
    offsets: List[int]               # deref steps; last one is not dereffed
    depth: int = 0

    def resolve(self, source: MemorySource, module_base: int) -> Optional[int]:
        return source.chain(module_base + self.base_offset, self.offsets)

    def describe(self) -> str:
        steps = " -> ".join(f"+0x{o:X}" for o in self.offsets)
        return f"[{self.module}+0x{self.base_offset:X}] {steps}"

    def to_dict(self) -> dict:
        return {"module": self.module, "base_offset": self.base_offset,
                "offsets": list(self.offsets), "depth": self.depth}

    @classmethod
    def from_dict(cls, raw: dict) -> "PointerChain":
        return cls(raw["module"], int(raw["base_offset"]),
                   [int(o) for o in raw["offsets"]], int(raw.get("depth", 0)))


def build_pointer_index(source: MemorySource,
                        regions: Optional[Sequence[Region]] = None,
                        ) -> Dict[int, List[int]]:
    """Map every pointer VALUE found in memory to the addresses holding it.

    One sweep, then pointer-chain search is a graph walk over this index
    instead of repeated scans. Memory-hungry but far faster than rescanning
    per level.
    """
    regions = regions if regions is not None else source.regions(
        writable_only=True)
    index: Dict[int, List[int]] = {}
    for region in regions:
        offset = 0
        while offset < region.size:
            size = min(CHUNK, region.size - offset)
            data = source.read_or_none(region.base + offset, size)
            base = region.base + offset
            offset += size
            if data is None:
                continue
            for i in range(0, len(data) - 7, 8):
                value = int.from_bytes(data[i:i + 8], "little")
                if 0x10000 < value < 0x7FFFFFFFFFFF:
                    index.setdefault(value, []).append(base + i)
    return index


def find_pointer_chain(source: MemorySource, target: int,
                       module_name: str, module_base: int, module_size: int,
                       max_depth: int = 5, max_offset: int = 0x1000,
                       pointer_index: Optional[Dict[int, List[int]]] = None,
                       time_budget_sec: float = 60.0
                       ) -> Optional[PointerChain]:
    """Walk backwards from `target` to a static address inside the module.

    Breadth-first so the shallowest chain wins; shallow chains are both
    faster to resolve at runtime and less likely to break on a patch.
    """
    if pointer_index is not None:
        index = pointer_index
    else:
        # The module's own range must be indexed, not just writable heap:
        # the chain has to terminate at a STATIC address, and that static
        # pointer may sit in a section this source does not report as
        # writable.  Without it the search can never terminate.
        regions = list(source.regions(writable_only=True))
        if not any(r.base <= module_base < r.end for r in regions):
            regions.append(Region(module_base, module_size, 0, 0))
        index = build_pointer_index(source, regions)
    deadline = time.perf_counter() + time_budget_sec
    module_end = module_base + module_size

    # queue entries: (address_being_pointed_at, offsets_from_here_to_target)
    queue: deque = deque([(target, [])])
    seen: Set[int] = {target}

    while queue:
        if time.perf_counter() > deadline:
            logger.warning("Pointer search hit its %.0fs budget",
                           time_budget_sec)
            return None
        address, trail = queue.popleft()
        if len(trail) >= max_depth:
            continue

        # Any pointer whose value lands within max_offset *below* this address
        # can reach it with a positive struct offset.  Step by 4, not 8: the
        # value we want is often a u32 field at a 4-aligned offset inside an
        # 8-aligned struct, and stepping by 8 silently skips exactly those.
        for delta in range(0, max_offset + 1, 4):
            pointed_to = address - delta
            holders = index.get(pointed_to)
            if not holders:
                continue
            for holder in holders:
                offsets = [delta] + trail
                if module_base <= holder < module_end:
                    chain = PointerChain(module_name, holder - module_base,
                                         offsets, len(offsets))
                    logger.info("Found static chain: %s", chain.describe())
                    return chain
                if holder not in seen:
                    seen.add(holder)
                    queue.append((holder, offsets))
    return None


def verify_chain(source: MemorySource, chain: PointerChain,
                 module_base: int, expected: Optional[int] = None,
                 value_type: str = "u32") -> Optional[float]:
    """Resolve a chain and read it. Returns the value, or None if it broke."""
    address = chain.resolve(source, module_base)
    if address is None:
        return None
    fmt, width = FORMATS[value_type]
    data = source.read_or_none(address, width)
    if data is None or len(data) < width:
        return None
    try:
        value = struct.unpack(fmt, data)[0]
    except struct.error:
        return None
    if expected is not None and value != expected:
        logger.info("Chain resolved but value is %s, expected %s",
                    value, expected)
    return value
