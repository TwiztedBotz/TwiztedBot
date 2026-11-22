"""
Telemetry backed by process memory, with the screen as a safety net.

`MemoryTelemetry` exposes the same read_hp / read_mana / read_merc interface
as the vision reader, so `SurvivalMonitor` does not change at all -- the
backend swaps underneath it.

`HybridTelemetry` is what actually runs. It prefers memory, but every read is
sanity-checked, and a run of bad reads demotes it to the screen reader. That
matters more here than in most fallback code: offsets go stale the moment the
game patches, and a stale pointer does not return an error, it returns
whatever now lives at that address. A confident 100% from a dead pointer
means the chicken never fires. So "looks implausible" is treated as failure,
not as data.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Optional

from ..logkit import get_logger
from .offsets import OffsetProfile
from .process import MemorySource

logger = get_logger("memory.telemetry")


def _pct(current: Optional[int], maximum: Optional[int],
         fixed_point: bool = True) -> Optional[float]:
    if current is None or maximum is None or maximum <= 0:
        return None
    if fixed_point:
        current >>= 8
        maximum >>= 8
    if maximum <= 0 or current < 0 or current > maximum * 1.2:
        return None
    return round(min(100.0, 100.0 * current / maximum), 1)


class MemoryTelemetry:
    """Reads vitals through the discovered pointer chains."""

    def __init__(self, source: MemorySource, profile: OffsetProfile,
                 module_base: int):
        self.source = source
        self.profile = profile
        self.module_base = module_base
        self.fixed_point = "fixed point" in (profile.notes or "")

    def can_read_merc(self) -> bool:
        return self.profile.get_chain("merc_life") is not None

    def _read_chain(self, name: str) -> Optional[int]:
        chain = self.profile.get_chain(name)
        if chain is None:
            return None
        address = chain.resolve(self.source, self.module_base)
        if address is None:
            return None
        return self.source.u32(address)

    def read_life_raw(self):
        return self._read_chain("life"), self._read_chain("max_life")

    def read_hp(self) -> float:
        value = _pct(*self.read_life_raw(), fixed_point=self.fixed_point)
        return value if value is not None else -1.0

    def read_mana(self) -> float:
        value = _pct(self._read_chain("mana"), self._read_chain("max_mana"),
                     fixed_point=self.fixed_point)
        return value if value is not None else -1.0

    def read_merc(self) -> float:
        value = _pct(self._read_chain("merc_life"),
                     self._read_chain("merc_max_life"),
                     fixed_point=self.fixed_point)
        return value if value is not None else -1.0

    @property
    def available(self) -> bool:
        return self.profile.tier_a_ready


@dataclass
class FallbackState:
    consecutive_failures: int = 0
    # Disagreements with the screen are counted SEPARATELY and are sticky.
    # Folding them into consecutive_failures made the safeguard useless: a
    # stale pointer still returns a plausible number 50 times a second, each
    # of which reset the counter, so the 5-second cross-check could never
    # accumulate past 1 of the 10 needed. Measured: 120 disagreements over
    # ten minutes, never demoted, 100% life reported throughout.
    disagreements: int = 0
    demoted: bool = False
    demoted_at: float = 0.0
    last_complaint: float = 0.0


class HybridTelemetry:
    """Memory first, screen as a safety net -- never a long lockout.

    2026-11-15 (live): two doubtful readings demoted memory for 60 s at a
    time, and in the menus every failed read did the same, so for minutes
    the bot reacted on the slower, rougher orb reading. Now:
      * a failed memory read uses the orb for THAT read only; after a run of
        failures memory is retried after 1 s, not 60;
      * the verified D2R reader (authoritative) is used as is: until
        13:55 the lower of memory and orb won, the orb read 27% at a true
        61% and chickened. The orb is compared every 2 s for the log only.
      * pointer-chain profiles can go stale and still return a plausible
        number, so for those the LOWER of memory and orb is used while
        they disagree, re-checking the orb 4x a second for 10 s.
    """

    FAILURES_BEFORE_DEMOTION = 10
    DISAGREEMENTS_BEFORE_DEMOTION = 2          # kept for status/compat
    RETRY_AFTER_SEC = 1.0
    SUSPECT_SEC = 10.0
    CHECK_EVERY_SEC = 2.0
    CHECK_EVERY_SUSPECT_SEC = 0.25

    def __init__(self, vision_telemetry, memory_telemetry=None,
                 disagreement_tolerance: float = 12.0,
                 memory_only: bool = False):
        self.vision = vision_telemetry
        self.memory = memory_telemetry
        self.tolerance = disagreement_tolerance
        self.memory_only = memory_only
        self.state = FallbackState()
        self.cross_checks = 0
        self._next_cross_check = 0.0
        self._suspect_until = 0.0
        self._last_screen_hp: Optional[float] = None
        self.guarded_reads = 0
        self._demote_logged = False

    # ------------------------------------------------------------------

    @property
    def using_memory(self) -> bool:
        return (self.memory is not None and self.memory.available
                and not self.state.demoted)

    @property
    def suspect(self) -> bool:
        return time.time() < self._suspect_until

    def _fail(self, reason: str) -> None:
        self.state.consecutive_failures += 1
        now = time.time()
        auth = bool(getattr(self.memory, "authoritative", False))
        if not auth and now - self.state.last_complaint > 10.0:
            self.state.last_complaint = now
            logger.warning("Memory read failed (%s) [%d/%d]", reason,
                           self.state.consecutive_failures,
                           self.FAILURES_BEFORE_DEMOTION)
        if self.state.consecutive_failures >= self.FAILURES_BEFORE_DEMOTION:
            self.demote("no character in memory (menu or loading?)")

    def demote(self, reason: str) -> None:
        if self.state.demoted:
            return
        self.state.demoted = True
        self.state.demoted_at = time.time()
        if not self._demote_logged:
            self._demote_logged = True
            if self.memory_only:
                logger.info("Memory paused: %s. Retrying every %.0f s.",
                            reason, self.RETRY_AFTER_SEC)
            else:
                logger.info("Life/mana from the screen for now: %s. Memory is "
                            "retried every %.0f s.", reason, self.RETRY_AFTER_SEC)

    def _maybe_retry(self) -> None:
        if (self.state.demoted
                and time.time() - self.state.demoted_at > self.RETRY_AFTER_SEC):
            self.state.demoted = False
            self.state.consecutive_failures = 0

    # ------------------------------------------------------------------

    def _read(self, name: str) -> float:
        self._maybe_retry()
        if self.using_memory:
            value = getattr(self.memory, name)()
            if value >= 0.0:
                self._demote_logged = False
                if self.state.consecutive_failures:
                    self.state.consecutive_failures = 0
                return value
            self._fail(name)
        if self.memory_only or self.vision is None:
            if self.memory is not None and self.memory.available:
                value = getattr(self.memory, name)()
                if value >= 0.0:
                    self.state.demoted = False
                    self._demote_logged = False
                    self.state.consecutive_failures = 0
                    return value
            return -1.0
        return getattr(self.vision, name)()

    def read_hp(self) -> float:
        demoted_before = self.state.demoted
        value = self._read("read_hp")
        if self.using_memory and not demoted_before and value >= 0.0:
            value = self._guard(value)
        return value

    def read_mana(self) -> float:
        return self._read("read_mana")

    def read_merc(self) -> float:
        # Merc vitals need a second unit's stats, which is Tier B. Until
        # those offsets exist this stays on the screen reader.
        can = getattr(self.memory, "can_read_merc", None)
        if self.using_memory and callable(can) and can():
            value = self.memory.read_merc()
            if value >= 0.0:
                return value
        if self.memory_only or self.vision is None:
            if self.memory is not None and callable(can) and can():
                value = self.memory.read_merc()
                return value if value >= 0.0 else 0.0
            return 0.0
        return self.vision.read_merc()

    BLACK_ORB = 1.0       # orb reading that means "nothing drawn there"
    HEALTHY = 20.0        # memory reading above which a black orb is ignored
    black_orb_reads = 0

    ORB_NOTE_EVERY_SEC = 60.0

    def _guard(self, memory_value: float) -> float:
        if self.memory_only or self.vision is None:
            return memory_value
        if getattr(self.memory, "authoritative", False):
            return self._compare_only(memory_value)
        return self._lower_wins(memory_value)

    def _compare_only(self, memory_value: float) -> float:
        """Memory decides; the orb is only compared, for the log.

        For the verified D2R reader (D2RTelemetry.authoritative): it reads
        the player unit's own stats, and with no player the read fails.

        2026-11-15 13:55: memory read 61% (correct -- the user saw about
        half life), the orb read 27%, and "the lower wins" chickened the bot
        at 61%. In game again: memory 54.8%, orb 19.6%. The orb reading is
        the rough one (globe calibration, potion glow, loading screens);
        a successful memory read is the game's own number. If the character
        is not in memory the read fails and THAT read uses the orb.
        """
        now = time.time()
        if now >= self._next_cross_check:
            self._next_cross_check = now + self.CHECK_EVERY_SEC
            try:
                screen_value = self.vision.read_hp()
            except Exception:
                screen_value = None
            if (screen_value is not None and screen_value <= self.BLACK_ORB
                    and memory_value >= self.HEALTHY):
                self.black_orb_reads += 1        # a loading screen
                screen_value = None
            if screen_value is not None:
                self.cross_checks += 1
                self._last_screen_hp = screen_value
                if abs(memory_value - screen_value) > self.tolerance:
                    self.state.disagreements += 1
                    if now - getattr(self, "_orb_noted", 0.0) \
                            > self.ORB_NOTE_EVERY_SEC:
                        self._orb_noted = now
                        logger.info(
                            "Orb reads %.1f%% but memory says %.1f%% -- using "
                            "memory (the orb calibration is off; it only "
                            "matters when memory is unavailable)",
                            screen_value, memory_value)
                else:
                    self.state.disagreements = 0
        return memory_value

    def _lower_wins(self, memory_value: float) -> float:
        """For pointer-chain profiles (MemoryTelemetry), which can go stale
        and keep returning a plausible number: in doubt, the lower wins."""
        now = time.time()
        if now >= self._next_cross_check:
            try:
                screen_value = self.vision.read_hp()
            except Exception:
                screen_value = None
            if (screen_value is not None and screen_value <= self.BLACK_ORB
                    and memory_value >= self.HEALTHY):
                self.black_orb_reads += 1
                screen_value = None
            if screen_value is not None:
                self.cross_checks += 1
                self._last_screen_hp = screen_value
                if memory_value - screen_value > self.tolerance:
                    self.state.disagreements += 1
                    if not self.suspect:
                        logger.warning(
                            "Memory says %.1f%% but the orb says %.1f%% -- "
                            "using the lower value and re-checking 4x/s",
                            memory_value, screen_value)
                    self._suspect_until = now + self.SUSPECT_SEC
                elif not self.suspect:
                    self.state.disagreements = 0
            self._next_cross_check = now + (
                self.CHECK_EVERY_SUSPECT_SEC if self.suspect
                else self.CHECK_EVERY_SEC)
        if self.suspect and self._last_screen_hp is not None \
                and self._last_screen_hp < memory_value \
                and not (self._last_screen_hp <= self.BLACK_ORB
                         and memory_value >= self.HEALTHY):
            self.guarded_reads += 1
            return self._last_screen_hp
        return memory_value

    # Kept for callers/tests that still use the old name.
    def _cross_check(self, memory_value: float) -> None:
        self._guard(memory_value)

    # ---- pass-throughs the survival thread and GUI still use ----

    def hp_mask(self, image):
        return self.vision.hp_mask(image)

    def mana_mask(self, image):
        return self.vision.mana_mask(image)

    def merc_mask(self, image):
        return self.vision.merc_mask(image)

    def measure_full_globes(self):
        return self.vision.measure_full_globes()

    def probe_pixel(self, x: int, y: int):
        return self.vision.probe_pixel(x, y)

    def status(self) -> str:
        if self.memory is None:
            return ("memory only (waiting for D2R memory)"
                    if self.memory_only else
                    "screen only (memory reader not attached)")
        if not self.memory.available:
            return ("memory waiting (profile incomplete)"
                    if self.memory_only else
                    "screen only (profile incomplete)")
        if self.state.demoted:
            return ("memory waiting (no character in memory -- menu?)"
                    if self.memory_only else
                    "screen for now (no character in memory -- menu?)")
        health = getattr(self.memory, "health_text", None)
        extra = f"; {health()}" if callable(health) else ""
        if self.suspect:
            return (f"memory, guarded by the orb ({self.state.disagreements} "
                    f"recent disagreement(s))")
        return f"memory ({self.cross_checks} cross-checks){extra}"
