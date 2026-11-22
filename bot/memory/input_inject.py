"""
Memory-based input injection for D2R.

Instead of sending OS-level input (pydirectinput) which conflicts with the
user's real mouse and keyboard, this writes input directly into D2R's own
input state structures in process memory. The game reads these as if the
user provided the input, but at the memory level -- so the user retains
full physical control of mouse and keyboard while the bot moves and acts.

All addresses are per-build and must be discovered first (see
memory/discovery.py for the scanning pattern). Until an offset profile
provides them, InputInjector is a safe no-op.
"""

from __future__ import annotations

import logging
import struct
import time
from typing import Callable, Dict, Optional

from .offsets import OffsetProfile
from .process import MemoryReadError, ProcessHandle

logger = logging.getLogger("d2r.input_inject")

# VK codes matching Windows virtual-key constants (same as user_watch.VK_NAMES)
VK = {
    "lbutton": 0x01, "rbutton": 0x02, "mbutton": 0x04,
    "back": 0x08, "tab": 0x09, "clear": 0x0C,
    "return": 0x0D, "shift": 0x10, "ctrl": 0x11, "alt": 0x12,
    "pause": 0x13, "capital": 0x14,
    "escape": 0x1B, "space": 0x20,
    "page_up": 0x21, "page_down": 0x22, "end": 0x23, "home": 0x24,
    "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28,
    "print": 0x2A, "snapshot": 0x2C, "insert": 0x2D, "delete": 0x2E,
    "0": 0x30, "1": 0x31, "2": 0x32, "3": 0x33, "4": 0x34,
    "5": 0x35, "6": 0x36, "7": 0x37, "8": 0x38, "9": 0x39,
    "a": 0x41, "b": 0x42, "c": 0x43, "d": 0x44, "e": 0x45,
    "f": 0x46, "g": 0x47, "h": 0x48, "i": 0x49, "j": 0x4A,
    "k": 0x4B, "l": 0x4C, "m": 0x4D, "n": 0x4E, "o": 0x4F,
    "p": 0x50, "q": 0x51, "r": 0x52, "s": 0x53, "t": 0x54,
    "u": 0x55, "v": 0x56, "w": 0x57, "x": 0x58, "y": 0x59, "z": 0x5A,
    "f1": 0x70, "f2": 0x71, "f3": 0x72, "f4": 0x73, "f5": 0x74,
    "f6": 0x75, "f7": 0x76, "f8": 0x77, "f9": 0x78, "f10": 0x79,
    "f11": 0x7A, "f12": 0x7B,
    "numpad0": 0x60, "numpad1": 0x61, "numpad2": 0x62, "numpad3": 0x63,
    "numpad4": 0x64, "numpad5": 0x65, "numpad6": 0x66, "numpad7": 0x67,
    "numpad8": 0x68, "numpad9": 0x69,
}

# Mouse button bits for the mouse-button state byte
MOUSE_LEFT = 0x01
MOUSE_RIGHT = 0x02
MOUSE_MIDDLE = 0x04

# Key-state byte: high bit set means "down"
KEY_DOWN = 0x80


class InputInjector:
    """Writes key and mouse state directly into D2R's process memory.

    Configuration comes from an OffsetProfile (the `input` layout). Each
    address can be either a direct absolute address or a pointer chain
    (resolved against the main module base on every write).

    Methods return False when the injector is not configured (no offsets),
    which lets callers fall back to pydirectinput or no-op safely.
    """

    def __init__(self, profile: OffsetProfile, process: ProcessHandle,
                 module_base: int):
        self.profile = profile
        self.proc = process
        self.module_base = module_base
        self._write_handle_open = False
        self._last_mouse: Optional[tuple] = None
        self._key_state: Dict[int, int] = {}   # vk -> last byte written

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def available(self) -> bool:
        """True when we have at least a key-state address and can write."""
        lay = self.profile.input
        return bool((lay.key_state_addr is not None
                     or lay.key_state_chain is not None)
                    and self.proc is not None)

    def ensure_write(self) -> bool:
        """Open the write handle if not already open. Returns False on failure."""
        if self._write_handle_open:
            return True
        try:
            self.proc.open_write()
            self._write_handle_open = True
            return True
        except Exception as exc:
            logger.error("Input injection: cannot open write handle: %s", exc)
            return False

    # ------------------------------------------------------------------
    # Address resolution
    # ------------------------------------------------------------------

    def _resolve(self, addr: Optional[int],
                 chain: Optional[dict]) -> Optional[int]:
        """Resolve an absolute address or pointer chain to a final address."""
        if addr is not None:
            return addr
        if chain is not None:
            base = chain.get("base", 0)
            if chain.get("module_relative"):
                base += self.module_base
            offsets = chain.get("offsets", [])
            cur = base
            for off in offsets:
                ptr = self.proc.pointer(cur)
                if ptr is None:
                    return None
                cur = ptr + off
            return cur
        return None

    def _key_addr(self) -> Optional[int]:
        lay = self.profile.input
        return self._resolve(lay.key_state_addr, lay.key_state_chain)

    def _mouse_addr(self, kind: str) -> Optional[int]:
        lay = self.profile.input
        if kind == "x":
            return self._resolve(lay.mouse_x_addr, lay.mouse_x_chain)
        if kind == "y":
            return self._resolve(lay.mouse_y_addr, lay.mouse_y_chain)
        if kind == "btn":
            return self._resolve(lay.mouse_btn_addr, lay.mouse_btn_chain)
        return None

    # ------------------------------------------------------------------
    # Keyboard
    # ------------------------------------------------------------------

    def press_key(self, key: str) -> bool:
        """Hold a virtual key down in D2R's memory."""
        vk = VK.get(key.lower())
        if vk is None:
            logger.error("Unknown key: %r", key)
            return False
        if not self.ensure_write():
            return False
        addr = self._key_addr()
        if addr is None:
            logger.error("Input injection: no key-state address configured")
            return False
        try:
            self.proc.write_u8(addr + vk, KEY_DOWN)
            self._key_state[vk] = KEY_DOWN
            return True
        except Exception as exc:
            logger.error("Input injection: press_key(%s) failed: %s", key, exc)
            return False

    def release_key(self, key: str) -> bool:
        """Release a virtual key in D2R's memory."""
        vk = VK.get(key.lower())
        if vk is None:
            logger.error("Unknown key: %r", key)
            return False
        if not self.ensure_write():
            return False
        addr = self._key_addr()
        if addr is None:
            return False
        try:
            self.proc.write_u8(addr + vk, 0x00)
            self._key_state[vk] = 0x00
            return True
        except Exception as exc:
            logger.error("Input injection: release_key(%s) failed: %s", key, exc)
            return False

    def tap_key(self, key: str, hold_sec: float = 0.05) -> bool:
        """Press then release a key."""
        if not self.press_key(key):
            return False
        time.sleep(hold_sec)
        return self.release_key(key)

    def release_all_keys(self) -> bool:
        """Release every key we have pressed."""
        ok = True
        for vk in list(self._key_state.keys()):
            if not self.release_key_by_vk(vk):
                ok = False
        self._key_state.clear()
        return ok

    def release_key_by_vk(self, vk: int) -> bool:
        if not self.ensure_write():
            return False
        addr = self._key_addr()
        if addr is None:
            return False
        try:
            self.proc.write_u8(addr + vk, 0x00)
            self._key_state[vk] = 0x00
            return True
        except Exception as exc:
            logger.error("Input injection: release vk=%d failed: %s", vk, exc)
            return False

    # ------------------------------------------------------------------
    # Mouse
    # ------------------------------------------------------------------

    def move_mouse(self, x: int, y: int) -> bool:
        """Set the mouse position D2R sees (screen coordinates)."""
        if not self.ensure_write():
            return False
        mx = self._mouse_addr("x")
        my = self._mouse_addr("y")
        if mx is None or my is None:
            logger.error("Input injection: no mouse X/Y address configured")
            return False
        try:
            self.proc.write_f32(mx, float(x))
            self.proc.write_f32(my, float(y))
            self._last_mouse = (x, y)
            return True
        except Exception as exc:
            logger.error("Input injection: move_mouse(%d,%d) failed: %s",
                         x, y, exc)
            return False

    def press_mouse(self, button: str = "left") -> bool:
        """Hold a mouse button down in D2R's memory."""
        bit = {"left": MOUSE_LEFT, "right": MOUSE_RIGHT,
               "middle": MOUSE_MIDDLE}.get(button.lower())
        if bit is None:
            logger.error("Unknown mouse button: %r", button)
            return False
        if not self.ensure_write():
            return False
        addr = self._mouse_addr("btn")
        if addr is None:
            return False
        try:
            cur = self.proc.u8(addr) or 0
            self.proc.write_u8(addr, cur | bit)
            return True
        except Exception as exc:
            logger.error("Input injection: press_mouse(%s) failed: %s",
                         button, exc)
            return False

    def release_mouse(self, button: str = "left") -> bool:
        """Release a mouse button in D2R's memory."""
        bit = {"left": MOUSE_LEFT, "right": MOUSE_RIGHT,
               "middle": MOUSE_MIDDLE}.get(button.lower())
        if bit is None:
            logger.error("Unknown mouse button: %r", button)
            return False
        if not self.ensure_write():
            return False
        addr = self._mouse_addr("btn")
        if addr is None:
            return False
        try:
            cur = self.proc.u8(addr) or 0
            self.proc.write_u8(addr, cur & ~bit)
            return True
        except Exception as exc:
            logger.error("Input injection: release_mouse(%s) failed: %s",
                         button, exc)
            return False

    def click_mouse(self, x: int, y: int, button: str = "left",
                    settle: float = 0.015) -> bool:
        """Move to (x,y), press, settle, release."""
        if not self.move_mouse(x, y):
            return False
        if not self.press_mouse(button):
            return False
        time.sleep(settle)
        return self.release_mouse(button)

    # ------------------------------------------------------------------
    # Composite (drop-in replacements for InputController calls)
    # ------------------------------------------------------------------

    def cast_at(self, skill_key: str, x: int, y: int,
                settle: float = 0.07) -> bool:
        """Tap a skill key, move, right-click. Mirrors InputController.cast_at."""
        if not self.tap_key(skill_key):
            return False
        time.sleep(0.012)
        if not self.move_mouse(x, y):
            return False
        time.sleep(0.012)
        return self.click_mouse(x, y, button="right", settle=settle)

    def cast_self(self, skill_key: str,
                  center_x: int = 960, center_y: int = 470) -> bool:
        return self.cast_at(skill_key, center_x, center_y)

    def press_key_ctrl(self, key: str) -> bool:
        """Press a key with ctrl held."""
        self.press_key("ctrl")
        ok = self.tap_key(key)
        self.release_key("ctrl")
        return ok

    # ------------------------------------------------------------------
    # Shutdown
    # ------------------------------------------------------------------

    def shutdown(self) -> None:
        """Release all keys and mouse buttons we may have pressed."""
        self.release_all_keys()
        for btn in ("left", "right", "middle"):
            try:
                self.release_mouse(btn)
            except Exception:
                pass
        self._write_handle_open = False


# ---------------------------------------------------------------------------
# Input offset discovery (best-effort scanner)
# ---------------------------------------------------------------------------

def discover_input_offsets(proc: ProcessHandle,
                           module_base: int,
                           min_key_score: float = 0.6,
                           max_candidates: int = 20) -> dict:
    """Scan writable memory for likely input structures.

    Returns a dict with candidate addresses and confidence scores::

        {
            "key_state": [{"addr": int, "score": float}, ...],
            "mouse_xy":  [{"x_addr": int, "y_addr": int, "score": float}, ...],
        }

    The caller should test each candidate by writing a value and observing
    the game.  This is a starting point, not a guaranteed answer -- D2R's
    input layout must be confirmed manually.

    Args:
        proc: an attached ProcessHandle (read access is enough)
        module_base: base address of D2R.exe
        min_key_score: minimum fraction of bytes that must be 0x00 or 0x80
        max_candidates: cap on returned candidates per category
    """
    import struct as _struct

    candidates_key = []
    candidates_mouse = []

    try:
        regions = proc.regions(writable_only=True)
    except Exception as exc:
        logger.error("Input discovery: cannot enumerate regions: %s", exc)
        return {"key_state": [], "mouse_xy": []}

    for region in regions:
        if region.size < 256:
            continue
        try:
            data = proc.read(region.base, min(region.size, 0x10000))
        except Exception:
            continue

        # --- Keyboard state: 256-byte buffer, bytes are 0x00 or 0x80 ---
        for offset in range(0, len(data) - 256, 256):
            buf = data[offset:offset + 256]
            valid = sum(1 for b in buf if b in (0x00, 0x80))
            score = valid / 256.0
            if score >= min_key_score:
                candidates_key.append({
                    "addr": region.base + offset,
                    "score": round(score, 3),
                })
                if len(candidates_key) >= max_candidates:
                    break
        if len(candidates_key) >= max_candidates:
            break

    # --- Mouse X/Y: pairs of float32 in screen coordinate range ---
    # We look for two adjacent float32 values (8 bytes apart) that are
    # both in [0, 7680] (above 8K would be unusual for a game window).
    for region in regions:
        if region.size < 8:
            continue
        try:
            data = proc.read(region.base, min(region.size, 0x10000))
        except Exception:
            continue
        for offset in range(0, len(data) - 8, 4):
            try:
                fx = _struct.unpack_from("<f", data, offset)[0]
                fy = _struct.unpack_from("<f", data, offset + 4)[0]
            except Exception:
                continue
            if (0.0 <= fx <= 7680.0 and 0.0 <= fy <= 7680.0
                    and fx != 0.0 and fy != 0.0
                    and abs(fx - round(fx)) < 0.01
                    and abs(fy - round(fy)) < 0.01):
                # Likely integer-valued screen coordinates
                candidates_mouse.append({
                    "x_addr": region.base + offset,
                    "y_addr": region.base + offset + 4,
                    "score": 1.0 - abs(fx - round(fx)) - abs(fy - round(fy)),
                })
                if len(candidates_mouse) >= max_candidates:
                    break
        if len(candidates_mouse) >= max_candidates:
            break

    # Sort by score descending
    candidates_key.sort(key=lambda c: -c["score"])
    candidates_mouse.sort(key=lambda c: -c["score"])

    logger.info("Input discovery: %d key candidates, %d mouse candidates "
                "(from %d regions)",
                len(candidates_key), len(candidates_mouse), len(regions))
    return {
        "key_state": candidates_key[:max_candidates],
        "mouse_xy": candidates_mouse[:max_candidates],
    }
