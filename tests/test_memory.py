"""
Memory-layer tests against a synthetic process image.

None of this needs Windows or a running game: MockMemory implements the same
MemorySource interface ProcessHandle does, over a handful of bytearrays laid
out like D2R's structures. That makes the parts that would otherwise be
untestable -- pointer chain discovery, stat walking, the vision-guided
correlation -- verifiable here.
"""

import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from typing import Dict, List

from bot.memory.offsets import (OffsetProfile, PathLayout, Stat,
                                StatListLayout, UnitLayout)
from bot.memory.process import (MemoryReadError, MemorySource, Module,
                                ProcessHandle, Region)
from bot.memory.scanner import (PointerChain, ValueScan, build_pointer_index,
                                find_pointer_chain, parse_pattern,
                                pattern_scan, search_buffer)
from bot.memory.structs import StructReader, UNIT_MONSTER, UNIT_PLAYER
from bot.memory.telemetry import HybridTelemetry, MemoryTelemetry

FAILURES = []


def check(name, condition, detail=""):
    if condition:
        print(f"  PASS  {name}")
    else:
        print(f"  FAIL  {name}  {detail}")
        FAILURES.append(name)


# ----------------------------------------------------------------------
# A fake process
# ----------------------------------------------------------------------

MODULE_BASE = 0x140000000
MODULE_SIZE = 0x2000
HEAP_BASE = 0x200000000
HEAP_SIZE = 0x8000

# Layout inside the heap
OFF_ROOT = 0x0000           # root struct
OFF_UNIT = 0x1000           # UnitAny
OFF_STATLIST = 0x2000       # StatList
OFF_PATH = 0x3000           # Path
OFF_STATARRAY = 0x4000      # stat entries
OFF_MONSTER = 0x5000        # a second unit

UNIT_LAYOUT = UnitLayout(size=0x200, unit_type=0x00, txt_file_no=0x08,
                         unit_id=0x0C, mode=0x10, p_path=0x18,
                         p_stats_list=0x20, p_list_next=0x28)
STAT_LAYOUT = StatListLayout(stat_array_ptr=0x30, stat_count=0x38)
PATH_LAYOUT = PathLayout(x_pos=0x02, y_pos=0x06)


class MockMemory(MemorySource):
    def __init__(self):
        self.blocks: Dict[int, bytearray] = {
            MODULE_BASE: bytearray(MODULE_SIZE),
            HEAP_BASE: bytearray(HEAP_SIZE),
        }

    # -- MemorySource interface --

    def read(self, address: int, size: int) -> bytes:
        for base, data in self.blocks.items():
            if base <= address < base + len(data):
                start = address - base
                end = min(len(data), start + size)
                if end <= start:
                    raise MemoryReadError("zero-length read")
                return bytes(data[start:end])
        raise MemoryReadError(f"unmapped address 0x{address:X}")

    def regions(self, writable_only: bool = True) -> List[Region]:
        out = [Region(HEAP_BASE, HEAP_SIZE, 0x04, 0x20000)]
        if not writable_only:
            out.insert(0, Region(MODULE_BASE, MODULE_SIZE, 0x20, 0x1000000))
        return out

    # -- authoring helpers --

    def _block(self, address: int):
        for base, data in self.blocks.items():
            if base <= address < base + len(data):
                return data, address - base
        raise MemoryReadError(f"unmapped write 0x{address:X}")

    def write(self, address: int, raw: bytes) -> None:
        data, offset = self._block(address)
        data[offset:offset + len(raw)] = raw

    def put_u32(self, address: int, value: int) -> None:
        self.write(address, struct.pack("<I", value & 0xFFFFFFFF))

    def put_u16(self, address: int, value: int) -> None:
        self.write(address, struct.pack("<H", value & 0xFFFF))

    def put_ptr(self, address: int, value: int) -> None:
        self.write(address, struct.pack("<Q", value))


def build_process(life=500, max_life=1000, mana=200, max_mana=400,
                  fixed_point=True) -> MockMemory:
    """A miniature D2R: static pointer -> root -> unit -> statlist -> stats."""
    m = MockMemory()
    shift = 8 if fixed_point else 0

    # Static pointer in the module pointing at the root struct.
    m.put_ptr(MODULE_BASE + 0x100, HEAP_BASE + OFF_ROOT)
    # root + 0x20 -> unit
    m.put_ptr(HEAP_BASE + OFF_ROOT + 0x20, HEAP_BASE + OFF_UNIT)

    # Player unit
    unit = HEAP_BASE + OFF_UNIT
    m.put_u32(unit + UNIT_LAYOUT.unit_type, UNIT_PLAYER)
    m.put_u32(unit + UNIT_LAYOUT.txt_file_no, 0)
    m.put_u32(unit + UNIT_LAYOUT.unit_id, 1)
    m.put_ptr(unit + UNIT_LAYOUT.p_path, HEAP_BASE + OFF_PATH)
    m.put_ptr(unit + UNIT_LAYOUT.p_stats_list, HEAP_BASE + OFF_STATLIST)
    m.put_ptr(unit + UNIT_LAYOUT.p_list_next, HEAP_BASE + OFF_MONSTER)

    # A monster in the same list
    mon = HEAP_BASE + OFF_MONSTER
    m.put_u32(mon + UNIT_LAYOUT.unit_type, UNIT_MONSTER)
    m.put_u32(mon + UNIT_LAYOUT.txt_file_no, 58)
    m.put_u32(mon + UNIT_LAYOUT.unit_id, 2)
    m.put_ptr(mon + UNIT_LAYOUT.p_path, HEAP_BASE + OFF_PATH + 0x100)
    m.put_ptr(mon + UNIT_LAYOUT.p_stats_list, HEAP_BASE + OFF_STATLIST + 0x100)
    m.put_ptr(mon + UNIT_LAYOUT.p_list_next, 0)

    # Stat lists
    m.put_ptr(HEAP_BASE + OFF_STATLIST + STAT_LAYOUT.stat_array_ptr,
              HEAP_BASE + OFF_STATARRAY)
    m.put_u16(HEAP_BASE + OFF_STATLIST + STAT_LAYOUT.stat_count, 4)
    m.put_ptr(HEAP_BASE + OFF_STATLIST + 0x100 + STAT_LAYOUT.stat_array_ptr,
              HEAP_BASE + OFF_STATARRAY + 0x100)
    m.put_u16(HEAP_BASE + OFF_STATLIST + 0x100 + STAT_LAYOUT.stat_count, 2)

    # Player stat entries: {u16 subindex, u16 id, u32 value}
    entries = [(Stat.LIFE, life << shift), (Stat.MAX_LIFE, max_life << shift),
               (Stat.MANA, mana << shift), (Stat.MAX_MANA, max_mana << shift)]
    for i, (stat_id, value) in enumerate(entries):
        base = HEAP_BASE + OFF_STATARRAY + i * 8
        m.put_u16(base, 0)
        m.put_u16(base + 2, stat_id)
        m.put_u32(base + 4, value)

    # Monster stats
    for i, (stat_id, value) in enumerate(
            [(Stat.LIFE, 300 << shift), (Stat.MAX_LIFE, 300 << shift)]):
        base = HEAP_BASE + OFF_STATARRAY + 0x100 + i * 8
        m.put_u16(base + 2, stat_id)
        m.put_u32(base + 4, value)

    # Positions
    m.put_u16(HEAP_BASE + OFF_PATH + PATH_LAYOUT.x_pos, 5000)
    m.put_u16(HEAP_BASE + OFF_PATH + PATH_LAYOUT.y_pos, 5100)
    m.put_u16(HEAP_BASE + OFF_PATH + 0x100 + PATH_LAYOUT.x_pos, 5010)
    m.put_u16(HEAP_BASE + OFF_PATH + 0x100 + PATH_LAYOUT.y_pos, 5105)

    # Some decoy values in the same numeric range, to make scanning honest.
    for i in range(64):
        m.put_u32(HEAP_BASE + 0x6000 + i * 4, (400 + i) << shift)
    return m


def life_address() -> int:
    return HEAP_BASE + OFF_STATARRAY + 0 * 8 + 4


def max_life_address() -> int:
    return HEAP_BASE + OFF_STATARRAY + 1 * 8 + 4


# ----------------------------------------------------------------------


def test_reads():
    print("\n[Typed reads]")
    m = build_process()
    check("u32 round-trip", m.u32(life_address()) == 500 << 8)
    check("u16 read", m.u16(HEAP_BASE + OFF_PATH + 2) == 5000)
    check("pointer read", m.pointer(MODULE_BASE + 0x100) == HEAP_BASE)
    check("null pointer -> None",
          m.pointer(HEAP_BASE + 0x7F00) is None)
    check("unmapped read raises", m.read_or_none(0xDEADBEEF, 4) is None)
    m.put_ptr(HEAP_BASE + 0x7000, 0xFFFFFFFFFFFFFFFF)
    check("absurd pointer rejected", m.pointer(HEAP_BASE + 0x7000) is None)


def test_pattern_scan():
    print("\n[Signature scanning]")
    values, mask = parse_pattern("48 8B ?? 05 ??")
    check("pattern parses length", len(values) == 5)
    check("wildcards masked", mask == b"\xff\xff\x00\xff\x00")

    buf = b"\x00\x11\x48\x8B\x0D\x05\x99\x22"
    hits = search_buffer(buf, values, mask)
    check("finds a masked match", hits == [2], str(hits))

    buf2 = b"\x48\x8B\x0D\x05\x01" + b"\x00" * 20 + b"\x48\x8B\xFF\x05\x02"
    hits2 = search_buffer(buf2, values, mask)
    check("finds multiple matches", hits2 == [0, 25], str(hits2))

    check("no false positive", search_buffer(b"\x48\x8C\x0D\x05\x01",
                                             values, mask) == [])

    m = build_process()
    m.write(HEAP_BASE + 0x200, b"\xDE\xAD\xBE\xEF")
    found = pattern_scan(m, "DE AD BE EF", regions=m.regions(True))
    check("pattern_scan locates an absolute address",
          found and found[0] == HEAP_BASE + 0x200,
          f"{[hex(f) for f in found]}")

    found2 = pattern_scan(m, "DE ?? BE ??", regions=m.regions(True))
    check("pattern_scan honours wildcards", HEAP_BASE + 0x200 in found2)


def test_value_scan():
    print("\n[Value scanning and narrowing]")
    m = build_process(life=500, max_life=1000)
    scan = ValueScan(m, "u32", alignment=4)

    n1 = scan.first(lambda v: v == 500 << 8)
    check("initial scan finds the life value", n1 >= 1, f"{n1} hits")
    check("life address is among the candidates",
          life_address() in scan.candidates)

    # Take damage, then keep only what went down.
    m.put_u32(life_address(), 300 << 8)
    n2 = scan.narrow(lambda v: v == 300 << 8)
    check("narrowing keeps the real address", life_address() in scan.candidates)
    check("narrowing discards decoys", n2 < n1 or n1 == 1, f"{n1} -> {n2}")

    scan2 = ValueScan(m, "u32", alignment=4)
    scan2.first(lambda v: 0 < v < 10)
    check("empty result set is handled", isinstance(scan2.candidates, list))


def test_pointer_chain():
    print("\n[Pointer chain discovery]")
    m = build_process()
    target = life_address()

    index = build_pointer_index(m, m.regions(writable_only=False))
    check("pointer index built", len(index) > 0, f"{len(index)} targets")
    check("index sees the statlist pointer",
          HEAP_BASE + OFF_STATLIST in index)

    chain = find_pointer_chain(m, target, "d2r.exe", MODULE_BASE, MODULE_SIZE,
                               max_depth=6, max_offset=0x200,
                               pointer_index=index)
    check("a static chain was found", chain is not None)
    if chain is None:
        return

    resolved = chain.resolve(m, MODULE_BASE)
    check("chain resolves to the life address", resolved == target,
          f"got {hex(resolved) if resolved else None}, want {hex(target)}")
    check("chain reads the right value", m.u32(resolved) == 500 << 8)

    # The whole point: it must survive the heap moving.
    m.put_u32(target, 450 << 8)
    check("chain still correct after the value changes",
          m.u32(chain.resolve(m, MODULE_BASE)) == 450 << 8)

    raw = chain.to_dict()
    again = PointerChain.from_dict(raw)
    check("chain survives JSON round-trip",
          again.resolve(m, MODULE_BASE) == target)
    check("chain describes itself", "d2r.exe" in again.describe())


def test_struct_walking():
    print("\n[Unit and stat walking]")
    m = build_process(life=500, max_life=1000, mana=200, max_mana=400)
    profile = OffsetProfile(unit=UNIT_LAYOUT, stats=STAT_LAYOUT,
                            path=PATH_LAYOUT)
    profile.player_unit_chain = PointerChain(
        "d2r.exe", 0x100, [0x20]).to_dict()
    reader = StructReader(m, profile)

    player = reader.player_unit(MODULE_BASE)
    check("player unit located", player is not None)
    if player is None:
        return
    check("unit type is player", player.unit_type == UNIT_PLAYER)
    check("life decoded through fixed point", player.life == 500,
          str(player.life))
    check("max life decoded", player.max_life == 1000)
    check("life percentage", abs(player.life_pct - 50.0) < 0.01)
    check("mana decoded", player.stat(Stat.MANA) == 200)
    check("position read", (player.x, player.y) == (5000, 5100),
          f"{(player.x, player.y)}")

    units = list(reader.walk_list(player.address))
    check("list walk finds both units", len(units) == 2, f"{len(units)}")
    monsters = [u for u in units if u.unit_type == UNIT_MONSTER]
    check("monster identified", len(monsters) == 1)
    check("monster type id read", monsters and monsters[0].txt_file_no == 58)
    check("monster life read", monsters and monsters[0].life == 300)

    # Cycle safety: point the monster back at the player.
    m.put_ptr(HEAP_BASE + OFF_MONSTER + UNIT_LAYOUT.p_list_next,
              HEAP_BASE + OFF_UNIT)
    cyclic = list(reader.walk_list(player.address, max_units=50))
    check("cyclic list terminates", len(cyclic) == 2, f"{len(cyclic)}")

    # Missing offsets must refuse rather than read garbage.
    empty = StructReader(m, OffsetProfile())
    check("no offsets -> no stats", empty.read_stats(HEAP_BASE + OFF_UNIT) == {})
    check("no offsets -> no unit",
          empty.read_unit(HEAP_BASE + OFF_UNIT) is None)
    check("no offsets -> tier B not ready",
          OffsetProfile().tier_b_ready is False)


def test_discovery_correlation():
    """The vision-guided algorithm, end to end against the mock."""
    print("\n[Vision-guided discovery]")
    from bot.memory.discovery import StatDiscovery

    m = build_process(life=1000, max_life=1000)
    state = {"life": 1000}

    def orb() -> float:
        # Stands in for reading the life orb off screen.
        return 100.0 * state["life"] / 1000.0

    disc = StatDiscovery(m, "life", orb)
    found = disc.initial_sweep()
    check("sweep finds candidates", found > 0, f"{found}")
    check("the real life address is in the sweep",
          life_address() in disc.candidates.tolist())

    # Four samples at clearly different levels, like the real workflow.
    disc.take_sample()
    for new_life in (700, 400, 850, 200):
        state["life"] = new_life
        m.put_u32(life_address(), new_life << 8)
        for i in range(64):     # decoys drift randomly
            m.put_u32(HEAP_BASE + 0x6000 + i * 4,
                      ((400 + i + new_life // 7) % 2000) << 8)
        disc.take_sample()
        disc.narrow_by_direction()

    check("narrowing kept the real address",
          life_address() in disc.candidates.tolist(),
          f"{len(disc.candidates)} candidates left")

    pair = disc.find_pair(window=0x40, tolerance=3.0, min_samples=3)
    check("a (current, max) pair was identified", pair is not None)
    if pair:
        check("identified the correct life address",
              pair.value_address == life_address(),
              f"got 0x{pair.value_address:X}, want 0x{life_address():X}")
        check("identified the correct max-life address",
              pair.max_address == max_life_address(),
              f"got 0x{pair.max_address:X}")
        check("detected fixed-point storage", pair.fixed_point is True)
        check("prediction error is small", pair.error < 1.0,
              f"{pair.error:.3f}%")


def test_telemetry_and_fallback():
    print("\n[Telemetry and fallback]")
    m = build_process(life=500, max_life=1000, mana=100, max_mana=400)
    profile = OffsetProfile(notes="life stored as fixed point (>>8)")
    profile.set_chain("life", PointerChain("d2r.exe", 0x100,
                                           [0x20, 0x20, 0x30, 0x04]))
    # Build the chains the honest way -- via discovery -- so the test proves
    # the real path rather than a hand-written one.
    index = build_pointer_index(m, m.regions(writable_only=False))
    for name, address in (("life", life_address()),
                          ("max_life", max_life_address()),
                          ("mana", HEAP_BASE + OFF_STATARRAY + 2 * 8 + 4),
                          ("max_mana", HEAP_BASE + OFF_STATARRAY + 3 * 8 + 4)):
        chain = find_pointer_chain(m, address, "d2r.exe", MODULE_BASE,
                                   MODULE_SIZE, max_depth=6, max_offset=0x200,
                                   pointer_index=index)
        assert chain is not None, f"no chain for {name}"
        profile.set_chain(name, chain)

    check("profile reports tier A ready", profile.tier_a_ready is True)

    mem = MemoryTelemetry(m, profile, MODULE_BASE)
    check("memory reads life as a percentage", abs(mem.read_hp() - 50.0) < 0.1,
          f"{mem.read_hp()}")
    check("memory reads mana as a percentage",
          abs(mem.read_mana() - 25.0) < 0.1, f"{mem.read_mana()}")

    m.put_u32(life_address(), 250 << 8)
    check("memory tracks a change", abs(mem.read_hp() - 25.0) < 0.1)

    class FakeVision:
        def __init__(self):
            self.hp = 25.0
            self.calls = 0

        def read_hp(self):
            self.calls += 1
            return self.hp

        def read_mana(self):
            return 25.0

        def read_merc(self):
            return 80.0

    vision = FakeVision()
    hybrid = HybridTelemetry(vision, mem)
    check("hybrid prefers memory", hybrid.using_memory is True)
    check("hybrid reads through memory", abs(hybrid.read_hp() - 25.0) < 0.1)
    check("merc falls through to vision without tier B offsets",
          hybrid.read_merc() == 80.0)

    # Simulate the game patching: the chain now points at nothing.
    broken = OffsetProfile(notes=profile.notes)
    broken.set_chain("life", PointerChain("d2r.exe", 0x100, [0x20, 0x7FF0]))
    broken.set_chain("max_life", PointerChain("d2r.exe", 0x100, [0x20, 0x7FF4]))
    broken.set_chain("mana", PointerChain("d2r.exe", 0x100, [0x20, 0x7FF8]))
    broken.set_chain("max_mana", PointerChain("d2r.exe", 0x100, [0x20, 0x7FFC]))
    bad_mem = MemoryTelemetry(m, broken, MODULE_BASE)
    hybrid2 = HybridTelemetry(FakeVision(), bad_mem)
    for _ in range(HybridTelemetry.FAILURES_BEFORE_DEMOTION + 2):
        hybrid2.read_hp()
    check("repeated bad reads demote to screen reading",
          hybrid2.state.demoted is True)
    check("demoted hybrid still returns a usable value",
          abs(hybrid2.read_hp() - 25.0) < 0.1)
    check("status reports the screen fallback", "screen" in hybrid2.status(),
          hybrid2.status())

    # A stale pointer that reads a plausible constant is the dangerous case:
    # no error, just a wrong number, 50 times a second.
    #
    # The earlier version of this test asserted only that a counter moved
    # after one read, and passed while the safeguard did nothing: every
    # plausible read reset that same counter, so it could never reach the
    # demotion threshold. Simulated, memory stayed stuck at 100% for ten
    # minutes across 120 disagreements and never demoted. So this now tests
    # the behaviour that matters -- that the bot STOPS believing memory.
    liar = FakeVision()
    liar.hp = 12.0                      # the orb says nearly dead
    hybrid3 = HybridTelemetry(liar, mem, disagreement_tolerance=8.0)
    m.put_u32(life_address(), 1000 << 8)   # memory insists on full life

    reported = []
    for i in range(2000):
        hybrid3._next_cross_check = 0.0     # let every cross-check run
        reported.append(hybrid3.read_hp())

    check("stale pointer is eventually detected",
          hybrid3.state.disagreements > 0,
          f"disagreements={hybrid3.state.disagreements}")
    # 2026-11-15: instead of switching memory off for 60 s, the lower of
    # memory and orb is used while they disagree -- same safety, no lockout.
    check("while memory and orb disagree, the orb's (lower) value is what "
          "survival receives", reported[-1] == 12.0,
          f"got {reported[-1]}, orb says 12.0")
    check("the lower value is used at once, not after minutes",
          12.0 in reported[:5], "took more than 5 reads")

    # Agreement must clear the count, or a single blip demotes forever.
    honest = FakeVision()
    honest.hp = 100.0
    m.put_u32(life_address(), 1000 << 8)
    hybrid4 = HybridTelemetry(honest, mem, disagreement_tolerance=8.0)
    for _ in range(500):
        hybrid4._next_cross_check = 0.0
        hybrid4.read_hp()
    check("agreement does not demote", hybrid4.state.demoted is False
          and not hybrid4.suspect)
    check("agreement keeps the disagreement count at zero",
          hybrid4.state.disagreements == 0)


def test_unit_discovery():
    """Deriving the whole unit layout from just the life address."""
    print("\n[Automated Tier B discovery]")
    from bot.memory.unit_discovery import UnitDiscovery

    m = build_process(life=500, max_life=1000)
    index = build_pointer_index(m, m.regions(writable_only=False))
    disc = UnitDiscovery(m, life_address(), "d2r.exe", MODULE_BASE,
                         MODULE_SIZE)
    r = disc.derive(index=index)

    check("layout derived from the life address alone", r.ok, r.reason)
    if not r.ok:
        return
    check("found the true unit base (not a shifted alias)",
          r.player_unit_address == HEAP_BASE + OFF_UNIT,
          f"0x{r.player_unit_address:X}")
    for name, got, want in (
            ("unit_type", r.unit.unit_type, UNIT_LAYOUT.unit_type),
            ("p_stats_list", r.unit.p_stats_list, UNIT_LAYOUT.p_stats_list),
            ("p_path", r.unit.p_path, UNIT_LAYOUT.p_path),
            ("p_list_next", r.unit.p_list_next, UNIT_LAYOUT.p_list_next),
            ("stat_array_ptr", r.stats.stat_array_ptr,
             STAT_LAYOUT.stat_array_ptr),
            ("stat_count", r.stats.stat_count, STAT_LAYOUT.stat_count),
            ("path x_pos", r.path.x_pos, PATH_LAYOUT.x_pos),
            ("path y_pos", r.path.y_pos, PATH_LAYOUT.y_pos)):
        check(f"derived {name}", got == want,
              f"got {got if got is None else hex(got)}, want {hex(want)}")
    check("found 4 stats", r.stat_count == 4, str(r.stat_count))

    # The derived layout must actually drive the reader.
    profile = OffsetProfile()
    disc.apply_to(profile)
    check("applying the result makes the profile Tier B ready",
          profile.tier_b_ready is True)
    reader = StructReader(m, profile)
    units = list(reader.walk_list(r.player_unit_address))
    check("walks both units with the derived offsets", len(units) == 2,
          str(len(units)))
    monsters = [u for u in units if u.unit_type == UNIT_MONSTER]
    check("monster identified by unit type, not appearance",
          len(monsters) == 1)
    check("monster life read through derived offsets",
          monsters and monsters[0].life == 300,
          str(monsters[0].life) if monsters else "none")

    # Guard rails
    bad = UnitDiscovery(m, life_address() + 0x1000, "d2r.exe", MODULE_BASE,
                        MODULE_SIZE)
    bad_result = bad.derive(index=index)
    check("a wrong life address is rejected, not worked around",
          bad_result.ok is False, bad_result.reason)
    check("rejection explains why", len(bad_result.reason) > 10)

    # Zero padding either side of the array must not extend the bounds.
    disc2 = UnitDiscovery(m, life_address(), "d2r.exe", MODULE_BASE,
                          MODULE_SIZE)
    bounds = disc2.find_stat_array()
    check("stat array bounds stop at the real array",
          bounds is not None and bounds[1] == 4,
          str(bounds[1]) if bounds else "none")


def test_profile_io():
    print("\n[Offset profile persistence]")
    import tempfile
    profile = OffsetProfile(game_build="abc123", module_size=12345,
                            notes="life stored as fixed point (>>8)")
    profile.set_chain("life", PointerChain("d2r.exe", 0x100, [0x20, 0x30]))
    profile.set_chain("max_life", PointerChain("d2r.exe", 0x100, [0x20, 0x34]))
    profile.set_chain("mana", PointerChain("d2r.exe", 0x100, [0x20, 0x38]))
    profile.set_chain("max_mana", PointerChain("d2r.exe", 0x100, [0x20, 0x3C]))
    profile.unit = UNIT_LAYOUT

    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "offsets.json")
        profile.save(path)
        back = OffsetProfile.load(path)
    check("profile round-trips", back is not None)
    check("build id preserved", back.game_build == "abc123")
    check("chains preserved", len(back.chains) == 4)
    check("tier A flag preserved", back.tier_a_ready is True)
    check("unit layout preserved", back.unit.p_stats_list ==
          UNIT_LAYOUT.p_stats_list)
    chain = back.get_chain("life")
    check("chain deserialises", chain and chain.offsets == [0x20, 0x30])
    check("missing file returns None",
          OffsetProfile.load("/nonexistent/offsets.json") is None)
    check("empty profile is not tier A ready",
          OffsetProfile().tier_a_ready is False)


def test_game_install_dir_comes_from_loaded_module():
    path = r"C:\Games\Diablo II Resurrected\D2R.exe"
    handle = ProcessHandle.__new__(ProcessHandle)
    handle._modules = {
        "d2r.exe": Module("D2R.exe", MODULE_BASE, MODULE_SIZE, path)
    }
    check("game install directory comes from the process module",
          handle.game_install_dir == os.path.dirname(path))


def main():
    print("=" * 62)
    print(" D2R bot -- memory layer test suite")
    print("=" * 62)
    test_reads()
    test_pattern_scan()
    test_value_scan()
    test_pointer_chain()
    test_struct_walking()
    test_discovery_correlation()
    test_telemetry_and_fallback()
    test_unit_discovery()
    test_profile_io()
    test_game_install_dir_comes_from_loaded_module()
    print("\n" + "=" * 62)
    if FAILURES:
        print(f" {len(FAILURES)} FAILURE(S): {', '.join(FAILURES)}")
        return 1
    print(" ALL MEMORY CHECKS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
