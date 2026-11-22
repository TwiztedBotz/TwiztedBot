"""
Finding the life and mana addresses automatically, using the screen as truth.

The usual way to find a value in memory is to know it: type 847 into a
scanner, take a hit, type the new number. You cannot do that here, because
D2R's orbs show a fill level, not a number -- you never learn your exact
life total.

So this works differently. The vision layer already reads life as a
PERCENTAGE off the orb, reliably. That is enough:

1. Sweep writable memory for every u32 in a plausible life range. Life is
   stored as fixed point with 8 fractional bits, so a 1200-life character
   holds 307200, not 1200 -- the sweep allows for both.
2. Each time the orb percentage changes, keep only addresses that moved in
   the SAME DIRECTION. Three or four hits cuts millions to dozens.
3. Then the self-validating step: for each surviving candidate C, look in a
   small window around it for a second value M where C/M matches the orb
   percentage, repeatedly, across samples. Life and max-life live in the same
   stat array, so they sit near each other. A pair that tracks the orb across
   several different percentages is life and max-life, and almost nothing
   else in memory behaves that way.
4. Convert the winning addresses into static pointer chains so they survive
   a restart.

Step 3 is what makes this trustworthy rather than a guess: the candidate has
to predict the orb, not merely correlate with it once.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Tuple

import numpy as np

from ..logkit import get_logger
from .offsets import OffsetProfile, game_build_id
from .process import MemorySource, ProcessHandle, Region
from .scanner import build_pointer_index, find_pointer_chain, verify_chain

logger = get_logger("memory.discovery")

# A character's life runs from about 40 to roughly 3000 before the fixed
# point shift; the shifted range is what is actually stored.
RAW_MIN, RAW_MAX = 20, 6000
FIXED_MIN, FIXED_MAX = RAW_MIN << 8, RAW_MAX << 8


@dataclass
class Sample:
    """One observation: what the screen said, and what memory held."""
    pct: float
    values: Dict[int, int] = field(default_factory=dict)
    taken_at: float = field(default_factory=time.time)


@dataclass
class PairResult:
    value_address: int
    max_address: int
    fixed_point: bool
    error: float
    samples: int

    def describe(self) -> str:
        return (f"value=0x{self.value_address:X} max=0x{self.max_address:X} "
                f"{'fixed-point' if self.fixed_point else 'raw'} "
                f"mean error {self.error:.2f}%% over {self.samples} samples")


class StatDiscovery:
    """Finds a (current, maximum) pair for one orb."""

    def __init__(self, source: MemorySource, label: str,
                 read_pct: Callable[[], float]):
        self.source = source
        self.label = label
        self.read_pct = read_pct
        self.candidates: np.ndarray = np.array([], dtype=np.uint64)
        self.samples: List[Sample] = []
        self._regions: Optional[List[Region]] = None

    # ------------------------------------------------------------------

    def _writable_regions(self) -> List[Region]:
        if self._regions is None:
            self._regions = [r for r in self.source.regions(writable_only=True)
                             if r.size <= 512 << 20]
        return self._regions

    def initial_sweep(self) -> int:
        """Collect every aligned u32 that could be a life/mana value."""
        started = time.perf_counter()
        addresses: List[np.ndarray] = []
        scanned = 0
        for region in self._writable_regions():
            offset = 0
            while offset < region.size:
                size = min(1 << 20, region.size - offset)
                size -= size % 4
                if size <= 0:
                    break
                base = region.base + offset
                data = self.source.read_or_none(base, size)
                offset += size
                if data is None or len(data) < 4:
                    continue
                scanned += len(data)
                usable = len(data) - (len(data) % 4)
                words = np.frombuffer(data[:usable], dtype="<u4")
                hit = np.nonzero(
                    ((words >= FIXED_MIN) & (words <= FIXED_MAX))
                    | ((words >= RAW_MIN) & (words <= RAW_MAX)))[0]
                if hit.size:
                    addresses.append(base + hit.astype(np.uint64) * 4)
        self.candidates = (np.concatenate(addresses) if addresses
                           else np.array([], dtype=np.uint64))
        logger.info("[%s] sweep: %d candidates from %.0f MiB in %.1fs",
                    self.label, self.candidates.size, scanned / 1048576.0,
                    time.perf_counter() - started)
        return int(self.candidates.size)

    def _read_candidates(self) -> Dict[int, int]:
        out: Dict[int, int] = {}
        for address in self.candidates.tolist():
            value = self.source.u32(int(address))
            if value is not None:
                out[int(address)] = value
        return out

    def take_sample(self) -> Sample:
        pct = float(self.read_pct())
        sample = Sample(pct=pct, values=self._read_candidates())
        self.samples.append(sample)
        logger.info("[%s] sample %d: screen says %.1f%%, read %d candidates",
                    self.label, len(self.samples), pct, len(sample.values))
        return sample

    def narrow_by_direction(self, tolerance: float = 1.5) -> int:
        """Keep candidates that moved the same way the orb moved."""
        if len(self.samples) < 2:
            return int(self.candidates.size)
        previous, current = self.samples[-2], self.samples[-1]
        delta_pct = current.pct - previous.pct
        if abs(delta_pct) < tolerance:
            logger.info("[%s] orb barely moved (%.1f%%); not narrowing",
                        self.label, delta_pct)
            return int(self.candidates.size)

        survivors: List[int] = []
        for address, now in current.values.items():
            before = previous.values.get(address)
            if before is None or before == now:
                continue
            if (now > before) == (delta_pct > 0):
                survivors.append(address)
        self.candidates = np.array(survivors, dtype=np.uint64)
        logger.info("[%s] orb moved %+.1f%% -> %d candidates remain",
                    self.label, delta_pct, len(survivors))
        return len(survivors)

    # ------------------------------------------------------------------

    def find_pair(self, window: int = 0x400, tolerance: float = 4.0,
                  min_samples: int = 3) -> Optional[PairResult]:
        """Find (current, max) whose ratio predicts the orb across samples."""
        usable = [s for s in self.samples if s.values]
        if len(usable) < min_samples:
            logger.warning("[%s] need %d samples at different levels, have %d",
                           self.label, min_samples, len(usable))
            return None

        last = usable[-1]
        best: Optional[PairResult] = None
        checked = 0

        for current_address in self.candidates.tolist():
            current_address = int(current_address)
            current_value = last.values.get(current_address)
            if not current_value:
                continue
            # The maximum must be >= the current value, and the pair lives
            # close together in the stat array.
            for delta in range(-window, window + 1, 4):
                max_address = current_address + delta
                if max_address == current_address:
                    continue
                max_value = self.source.u32(max_address)
                if not max_value or max_value < current_value:
                    continue
                checked += 1
                errors: List[float] = []
                ok = True
                for sample in usable:
                    cur = sample.values.get(current_address)
                    if cur is None:
                        ok = False
                        break
                    top = self.source.u32(max_address)
                    if not top:
                        ok = False
                        break
                    predicted = 100.0 * cur / top
                    error = abs(predicted - sample.pct)
                    if error > tolerance:
                        ok = False
                        break
                    errors.append(error)
                if not ok or not errors:
                    continue
                mean_error = sum(errors) / len(errors)
                result = PairResult(
                    value_address=current_address, max_address=max_address,
                    fixed_point=current_value >= FIXED_MIN,
                    error=mean_error, samples=len(errors))
                if best is None or result.error < best.error:
                    best = result

        logger.info("[%s] checked %d pairs; best: %s", self.label, checked,
                    best.describe() if best else "none found")
        return best


# ----------------------------------------------------------------------


class OffsetDiscovery:
    """Drives discovery for every stat and writes an OffsetProfile."""

    def __init__(self, handle: ProcessHandle, telemetry):
        self.handle = handle
        self.telemetry = telemetry
        self.module = handle.main_module
        self.profile = OffsetProfile(
            game_build=game_build_id(self.module.path, self.module.size),
            module_size=self.module.size,
            discovered_at=time.strftime("%Y-%m-%d %H:%M:%S"))
        self.life = StatDiscovery(handle, "life", telemetry.read_hp)
        self.mana = StatDiscovery(handle, "mana", telemetry.read_mana)

    def sweep(self) -> Tuple[int, int]:
        return (self.life.initial_sweep(), self.mana.initial_sweep())

    def sample(self) -> Tuple[Sample, Sample]:
        return (self.life.take_sample(), self.mana.take_sample())

    def narrow(self) -> Tuple[int, int]:
        return (self.life.narrow_by_direction(),
                self.mana.narrow_by_direction())

    def resolve(self, build_chains: bool = True) -> OffsetProfile:
        """Pick the winning pairs and turn them into pointer chains."""
        pairs = {"life": self.life.find_pair(), "mana": self.mana.find_pair()}
        found = {k: v for k, v in pairs.items() if v}
        if not found:
            logger.error("No stat pairs identified. Take more samples at "
                         "clearly different life levels and try again.")
            return self.profile

        if not build_chains:
            for name, pair in found.items():
                logger.info("%s -> %s", name, pair.describe())
            return self.profile

        logger.info("Building the pointer index (one sweep, then every chain "
                    "search is a graph walk over it)...")
        index = build_pointer_index(self.handle)
        logger.info("Pointer index holds %d distinct targets", len(index))

        for name, pair in found.items():
            for label, address in ((name, pair.value_address),
                                   (f"max_{name}", pair.max_address)):
                chain = find_pointer_chain(
                    self.handle, address, self.module.name,
                    self.module.base, self.module.size,
                    pointer_index=index)
                if chain is None:
                    logger.warning("No static chain for %s at 0x%X -- it will "
                                   "need re-finding each session", label,
                                   address)
                    continue
                value = verify_chain(self.handle, chain, self.module.base)
                if value is None:
                    logger.warning("Chain for %s did not resolve on verify",
                                   label)
                    continue
                self.profile.set_chain(label, chain)
                logger.info("%-9s %s = %s", label, chain.describe(), value)
            self.profile.notes = (
                f"life stored as {'fixed point (>>8)' if pair.fixed_point else 'raw'}"
                if name == "life" else self.profile.notes)
        return self.profile

    def validate(self, rounds: int = 5, pause: float = 1.0) -> bool:
        """Compare memory against the orb a few more times before trusting it."""
        if not self.profile.tier_a_ready:
            logger.error("Profile incomplete; nothing to validate")
            return False
        from .telemetry import MemoryTelemetry
        reader = MemoryTelemetry(self.handle, self.profile, self.module.base)
        worst = 0.0
        for i in range(rounds):
            screen = self.telemetry.read_hp()
            memory = reader.read_hp()
            error = abs(screen - memory)
            worst = max(worst, error)
            logger.info("validate %d/%d: screen %.1f%%  memory %.1f%%  "
                        "diff %.1f%%", i + 1, rounds, screen, memory, error)
            time.sleep(pause)
        if worst > 6.0:
            logger.error("Validation FAILED: worst disagreement %.1f%%. Do "
                         "not trust these offsets.", worst)
            return False
        logger.info("Validation passed: worst disagreement %.1f%%", worst)
        return True
