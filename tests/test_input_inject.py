"""Tests for memory-based input injection (InputInjector and
InputController integration)."""

import os
import struct
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bot.config import BotConfig                                  # noqa: E402
from bot.input_controller import InputController                   # noqa: E402
from bot.memory.input_inject import (                             # noqa: E402
    InputInjector, KEY_DOWN, VK,
    MOUSE_LEFT, MOUSE_RIGHT, MOUSE_MIDDLE,
)
from bot.memory.offsets import OffsetProfile, InputLayout          # noqa: E402
from bot.memory.process import MemoryReadError, ProcessHandle, Module  # noqa: E402


# ---------------------------------------------------------------------------
# Fake write-capable process for testing
# ---------------------------------------------------------------------------

MB = 0x7FF702900000
BLOCK = 0x239B210BBF0
HEAP = 0x23800000000


class FakeWritableGame(ProcessHandle):
    """Inherits ProcessHandle but overrides read/write to use a local dict."""

    def __init__(self):
        self.pid, self.name, self._handle = 1, "D2R.exe", 1
        self._modules = {"d2r.exe": Module("D2R.exe", MB, 0x279C000, "")}
        self._write_handle = 1
        self.mem = {}
        self.mem[BLOCK] = bytearray(0x1000)

    def _find(self, a):
        for base, buf in self.mem.items():
            if base <= a < base + len(buf):
                return buf, a - base
        raise MemoryReadError(f"unmapped {a:#x}")

    def read(self, a, n):
        buf, off = self._find(a)
        return bytes(buf[off:off + n])

    def write(self, a, data):
        buf, off = self._find(a)
        buf[off:off + len(data)] = data
        return len(data)

    def open_write(self):
        self._write_handle = 1

    def regions(self, writable_only=True):
        from bot.memory.process import Region
        return [Region(b, len(m), 4, 0x20000) for b, m in self.mem.items()]

    def close(self):
        pass


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_injector(key_state_addr=None, mouse_x_addr=None,
                   mouse_y_addr=None, mouse_btn_addr=None):
    """Build an InputInjector with the given direct addresses."""
    game = FakeWritableGame()
    profile = OffsetProfile()
    profile.input = InputLayout(
        key_state_addr=key_state_addr,
        mouse_x_addr=mouse_x_addr,
        mouse_y_addr=mouse_y_addr,
        mouse_btn_addr=mouse_btn_addr,
    )
    injector = InputInjector(profile, game, MB)
    return injector, game


def _make_injector_with_chain(key_chain=None, mouse_x_chain=None,
                              mouse_y_chain=None, mouse_btn_chain=None):
    """Build an InputInjector with pointer chains."""
    game = FakeWritableGame()
    profile = OffsetProfile()
    profile.input = InputLayout(
        key_state_chain=key_chain,
        mouse_x_chain=mouse_x_chain,
        mouse_y_chain=mouse_y_chain,
        mouse_btn_chain=mouse_btn_chain,
    )
    injector = InputInjector(profile, game, MB)
    return injector, game


# ---------------------------------------------------------------------------
# Tests: availability
# ---------------------------------------------------------------------------

def test_injector_unavailable_without_offsets():
    """available() is False when no key-state address is configured."""
    injector, _ = _make_injector()
    assert injector.available() is False


def test_injector_available_with_key_state():
    """available() is True once a key-state address is set."""
    addr = BLOCK + 0x400
    injector, _ = _make_injector(key_state_addr=addr)
    assert injector.available() is True


def test_injector_available_with_key_chain():
    """available() is True with a pointer chain for keys."""
    chain = {"base": BLOCK, "offsets": [0x10]}
    injector, _ = _make_injector_with_chain(key_chain=chain)
    assert injector.available() is True


# ---------------------------------------------------------------------------
# Tests: keyboard
# ---------------------------------------------------------------------------

def test_press_key_writes_key_down():
    """press_key writes 0x80 at key_state_addr + VK code."""
    key_base = BLOCK + 0x400
    injector, game = _make_injector(key_state_addr=key_base)
    vk = VK["f1"]
    assert injector.press_key("f1") is True
    buf, off = game._find(key_base + vk)
    assert buf[off] == KEY_DOWN


def test_release_key_writes_zero():
    """release_key writes 0x00 at key_state_addr + VK code."""
    key_base = BLOCK + 0x400
    injector, game = _make_injector(key_state_addr=key_base)
    vk = VK["f4"]
    injector.press_key("f4")
    assert injector.release_key("f4") is True
    buf, off = game._find(key_base + vk)
    assert buf[off] == 0x00


def test_tap_key_press_and_release():
    """tap_key writes down then up."""
    key_base = BLOCK + 0x400
    injector, game = _make_injector(key_state_addr=key_base)
    vk = VK["1"]
    assert injector.tap_key("1", hold_sec=0.0) is True
    buf, off = game._find(key_base + vk)
    assert buf[off] == 0x00   # released


def test_press_key_unknown_key():
    """press_key returns False for an unknown key name."""
    injector, _ = _make_injector(key_state_addr=BLOCK + 0x400)
    assert injector.press_key("not_a_key") is False


def test_release_all_keys_clears_every_key():
    """release_all_keys writes zero for every key that was pressed."""
    key_base = BLOCK + 0x400
    injector, game = _make_injector(key_state_addr=key_base)
    for k in ("f1", "f2", "1", "w"):
        injector.press_key(k)
    injector.release_all_keys()
    for vk in (VK["f1"], VK["f2"], VK["1"], VK["w"]):
        buf, off = game._find(key_base + vk)
        assert buf[off] == 0x00


# ---------------------------------------------------------------------------
# Tests: mouse
# ---------------------------------------------------------------------------

def test_move_mouse_writes_x_and_y():
    """move_mouse writes screen coordinates as f32."""
    mx = BLOCK + 0x600
    my = BLOCK + 0x604
    injector, game = _make_injector(
        key_state_addr=BLOCK + 0x400,
        mouse_x_addr=mx, mouse_y_addr=my)
    assert injector.move_mouse(960, 500) is True
    x_val = struct.unpack("<f", game.read(mx, 4))[0]
    y_val = struct.unpack("<f", game.read(my, 4))[0]
    assert abs(x_val - 960.0) < 0.01
    assert abs(y_val - 500.0) < 0.01


def test_press_mouse_sets_bit():
    """press_mouse ORs the button bit into the state byte."""
    btn_addr = BLOCK + 0x608
    injector, game = _make_injector(
        key_state_addr=BLOCK + 0x400,
        mouse_btn_addr=btn_addr)
    assert injector.press_mouse("left") is True
    val = game.read(btn_addr, 1)[0]
    assert val & MOUSE_LEFT != 0


def test_release_mouse_clears_bit():
    """release_mouse ANDs out the button bit."""
    btn_addr = BLOCK + 0x608
    injector, game = _make_injector(
        key_state_addr=BLOCK + 0x400,
        mouse_btn_addr=btn_addr)
    injector.press_mouse("right")
    assert injector.release_mouse("right") is True
    val = game.read(btn_addr, 1)[0]
    assert val & MOUSE_RIGHT == 0


def test_click_mouse_press_and_release():
    """click_mouse moves, presses, settles, releases."""
    mx, my, btn = BLOCK + 0x600, BLOCK + 0x604, BLOCK + 0x608
    injector, game = _make_injector(
        key_state_addr=BLOCK + 0x400,
        mouse_x_addr=mx, mouse_y_addr=my,
        mouse_btn_addr=btn)
    assert injector.click_mouse(100, 200, button="left",
                                settle=0.0) is True
    # Button should be released
    val = game.read(btn, 1)[0]
    assert val & MOUSE_LEFT == 0


# ---------------------------------------------------------------------------
# Tests: pointer chain resolution
# ---------------------------------------------------------------------------

def test_chain_resolution_for_keys():
    """Key-state address resolved through a pointer chain."""
    # Write a pointer at BLOCK+0 that points to BLOCK+0x400 (key buffer)
    game = FakeWritableGame()
    game.mem[BLOCK] = bytearray(0x1000)
    struct.pack_into("<Q", game.mem[BLOCK], 0, BLOCK + 0x400)

    profile = OffsetProfile()
    profile.input = InputLayout(
        key_state_chain={"base": BLOCK, "offsets": [0]})
    injector = InputInjector(profile, game, MB)
    assert injector.available() is True

    vk = VK["f1"]
    assert injector.press_key("f1") is True
    # Read from the resolved address (BLOCK+0x400 + vk)
    buf, off = game._find(BLOCK + 0x400 + vk)
    assert buf[off] == KEY_DOWN


# ---------------------------------------------------------------------------
# Tests: InputController integration
# ---------------------------------------------------------------------------

class _FakeBackground:
    """Stands in for bot.background_input so a test with dry_run=False never
    posts real input -- D2R may well be running on the test machine."""

    def __init__(self):
        self.calls = []

    def install(self, ctrl_module):
        bg = ctrl_module.background_input
        self.saved = {n: getattr(bg, n) for n in (
            "is_available", "move_to", "click", "press_key", "key_down",
            "key_up", "release_all")}
        bg.is_available = lambda: True
        for n in ("move_to", "click", "press_key", "key_down", "key_up",
                  "release_all"):
            setattr(bg, n, (lambda name: lambda *a, **k:
                            self.calls.append((name, a)))(n))
        return self

    def restore(self, ctrl_module):
        for n, fn in self.saved.items():
            setattr(ctrl_module.background_input, n, fn)


def test_memory_inject_stays_disabled():
    """Memory injection is hard-wired off (D2R does not poll these buffers;
    see InputController._use_memory_inject), even with user control and a
    working injector attached."""
    cfg = BotConfig()
    cfg.dry_run = True
    ctrl = InputController(cfg)
    assert ctrl._use_memory_inject() is False
    ctrl.set_user_control(True)
    assert ctrl._use_memory_inject() is False
    injector, _ = _make_injector(key_state_addr=BLOCK + 0x400)
    ctrl.set_injector(injector)
    assert ctrl._use_memory_inject() is False


def test_input_controller_does_not_write_game_memory():
    """With an injector attached and user control on, input goes to the
    background path -- the game's key/mouse buffers are never written."""
    import bot.input_controller as ic
    key_base = BLOCK + 0x400
    mx, my = BLOCK + 0x600, BLOCK + 0x604
    injector, game = _make_injector(
        key_state_addr=key_base,
        mouse_x_addr=mx, mouse_y_addr=my)
    before = (bytes(game.read(key_base, 256)), game.read(mx, 4),
              game.read(my, 4))

    cfg = BotConfig()
    cfg.dry_run = False
    cfg.apply_resolution(1920, 1080)
    fake = _FakeBackground().install(ic)
    try:
        ctrl = InputController(cfg)
        ctrl.set_injector(injector)
        ctrl.set_user_control(True)
        fake.calls.clear()
        ctrl.press_key("f1")
        ctrl.move_to(800, 400)
    finally:
        fake.restore(ic)
    after = (bytes(game.read(key_base, 256)), game.read(mx, 4),
             game.read(my, 4))
    assert after == before
    names = [c[0] for c in fake.calls]
    assert "press_key" in names and "move_to" in names, fake.calls


def test_input_controller_no_injector_falls_back():
    """Without an injector, InputController uses normal input (no crash)."""
    cfg = BotConfig()
    cfg.dry_run = True
    ctrl = InputController(cfg)
    ctrl.set_user_control(True)
    # Should not crash even without an injector
    ctrl.press_key("f1")
    ctrl.move_to(100, 100)
    ctrl.click(100, 100)


def test_input_controller_emergency_skipped_under_user_control():
    """With the user in control the chicken stands down (memory inject is
    disabled, so an attached injector does not change that) and sends
    nothing."""
    import bot.input_controller as ic
    injector, game = _make_injector(key_state_addr=BLOCK + 0x400)

    cfg = BotConfig()
    cfg.dry_run = False
    cfg.apply_resolution(1920, 1080)
    cfg.save_exit_x = 960
    cfg.save_exit_y = 470
    fake = _FakeBackground().install(ic)
    sent = []
    real_pdi = ic.pydirectinput
    ic.pydirectinput = types.SimpleNamespace(
        **{n: (lambda name: lambda *a, **k: sent.append(name))(n)
           for n in ("press", "keyDown", "keyUp", "moveTo", "click",
                     "mouseUp")})
    try:
        ctrl = InputController(cfg)
        ctrl.set_injector(injector)
        ctrl.set_user_control(True)
        sent.clear()
        fake.calls.clear()
        result = ctrl.emergency_save_and_exit(verify=None, attempts=1)
    finally:
        ic.pydirectinput = real_pdi
        fake.restore(ic)
    assert result is False
    assert sent == [] and fake.calls == []


# ---------------------------------------------------------------------------
# Tests: shutdown
# ---------------------------------------------------------------------------

def test_shutdown_releases_all():
    """shutdown releases every held key and mouse button."""
    key_base = BLOCK + 0x400
    btn_addr = BLOCK + 0x608
    injector, game = _make_injector(
        key_state_addr=key_base,
        mouse_btn_addr=btn_addr)

    injector.press_key("f1")
    injector.press_mouse("left")
    injector.shutdown()

    # Keys should be released
    vk = VK["f1"]
    buf, off = game._find(key_base + vk)
    assert buf[off] == 0x00

    # Mouse buttons should be released
    val = game.read(btn_addr, 1)[0]
    assert val & MOUSE_LEFT == 0


# ---------------------------------------------------------------------------
# Tests: cast_at composite
# ---------------------------------------------------------------------------

def test_cast_at_taps_key_and_clicks():
    """cast_at presses skill key, moves mouse, right-clicks."""
    key_base = BLOCK + 0x400
    mx, my, btn = BLOCK + 0x600, BLOCK + 0x604, BLOCK + 0x608
    injector, game = _make_injector(
        key_state_addr=key_base,
        mouse_x_addr=mx, mouse_y_addr=my,
        mouse_btn_addr=btn)

    assert injector.cast_at("f4", 500, 300, settle=0.0) is True

    # Key should have been tapped (released)
    vk = VK["f4"]
    buf, off = game._find(key_base + vk)
    assert buf[off] == 0x00

    # Mouse should have moved
    x_val = struct.unpack("<f", game.read(mx, 4))[0]
    y_val = struct.unpack("<f", game.read(my, 4))[0]
    assert abs(x_val - 500.0) < 0.01
    assert abs(y_val - 300.0) < 0.01

    # Button should be released
    val = game.read(btn, 1)[0]
    assert val & MOUSE_RIGHT == 0


# ---------------------------------------------------------------------------
# Tests: input offset discovery
# ---------------------------------------------------------------------------

def test_discover_finds_key_state_pattern():
    """discover_input_offsets detects a 256-byte key-state buffer."""
    from bot.memory.input_inject import discover_input_offsets

    game = FakeWritableGame()
    # Place a key-state-like buffer at BLOCK+0x800:
    # 256 bytes, mostly 0x00 with a few 0x80 (keys pressed)
    game.mem[BLOCK] = bytearray(0x2000)
    for i in range(256):
        game.mem[BLOCK][0x800 + i] = 0x00
    # Simulate a few keys held down
    for vk in (VK["f1"], VK["w"], VK["alt"]):
        game.mem[BLOCK][0x800 + vk] = KEY_DOWN

    # Place a mouse XY pair at BLOCK+0x900
    struct.pack_into("<ff", game.mem[BLOCK], 0x900, 960.0, 500.0)

    result = discover_input_offsets(game, MB, min_key_score=0.9)

    # Should find the key-state buffer
    key_addrs = [c["addr"] for c in result["key_state"]]
    assert BLOCK + 0x800 in key_addrs, f"expected {BLOCK+0x800:#x} in {key_addrs}"

    # Should find the mouse XY pair
    mouse_addrs = [(c["x_addr"], c["y_addr"]) for c in result["mouse_xy"]]
    assert (BLOCK + 0x900, BLOCK + 0x904) in mouse_addrs, \
        f"expected (BLOCK+0x900, BLOCK+0x904) in {mouse_addrs}"


def test_discover_respects_min_score():
    """High min_key_score filters out noisy regions."""
    from bot.memory.input_inject import discover_input_offsets

    game = FakeWritableGame()
    game.mem[BLOCK] = bytearray(0x1000)
    # Fill with random-ish bytes (not 0x00 or 0x80)
    for i in range(256):
        game.mem[BLOCK][0x400 + i] = 0x55

    result = discover_input_offsets(game, MB, min_key_score=0.9)
    # The noisy buffer should not appear
    key_addrs = [c["addr"] for c in result["key_state"]]
    assert BLOCK + 0x400 not in key_addrs


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)