"""Input for D2R while the user has the mouse and keyboard ("hand back").

Two backends:

* PostMessage to D2R's own window. Targeted: it can only ever reach D2R,
  whatever window the user is working in.
* The Interception V2 kernel driver (interception.dll via ctypes). Its
  strokes enter the system input stream like real hardware, so they go to
  the FOREGROUND window and move the real cursor. It is therefore used only
  while D2R itself is the foreground window; otherwise a bot keypress would
  land in whatever the user has open. Key-ups and button-ups are the
  exception: releasing is harmless anywhere and must reach the device that
  pressed.

No Interception filter is ever set. A filter makes the driver hand that
device's physical input to this process, which would have to read and
re-send every stroke; without such a loop the user's keyboard and mouse go
dead. Sending strokes needs no filter.

Requires (Interception only):
  1. Interception V2 driver installed (install-interception.exe /install)
  2. interception.dll in tools/interception/ (bundled in PyInstaller)
  3. Process running as admin (uac_admin=True in spec)
"""

from __future__ import annotations

import ctypes
import os
import sys
import threading
import time
from typing import Optional

from .logkit import get_logger

logger = get_logger("bg_input")

# ---------------------------------------------------------------------------
# Load the V2 interception.dll
# ---------------------------------------------------------------------------

_dll: Optional[ctypes.CDLL] = None
_ctx: Optional[ctypes.c_void_p] = None
_ctx_lock = threading.RLock()
_failed = False
_ctx_failed = False          # driver not installed: do not retry every call


def _find_dll() -> Optional[str]:
    """Locate interception.dll (bundled or in tools/interception/)."""
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        p = os.path.join(meipass, "interception.dll")
        if os.path.exists(p):
            return p
    base = os.path.dirname(os.path.abspath(sys.executable))
    p = os.path.join(base, "tools", "interception", "interception.dll")
    if os.path.exists(p):
        return p
    p = os.path.join("tools", "interception", "interception.dll")
    if os.path.exists(p):
        return p
    return None


def _load_dll() -> bool:
    global _dll, _failed
    if _dll is not None:
        return True
    if _failed:
        return False
    with _ctx_lock:
        if _dll is not None:
            return True
        if _failed:
            return False
        path = _find_dll()
        if path is None:
            logger.warning("interception.dll not found -- background input unavailable")
            _failed = True
            return False
        try:
            _dll = ctypes.CDLL(path)
            # Set proper 64-bit signatures
            _dll.interception_create_context.restype = ctypes.c_void_p
            _dll.interception_create_context.argtypes = []
            _dll.interception_destroy_context.restype = None
            _dll.interception_destroy_context.argtypes = [ctypes.c_void_p]
            _dll.interception_send.restype = ctypes.c_int
            _dll.interception_send.argtypes = [
                ctypes.c_void_p,   # context
                ctypes.c_int,      # device
                ctypes.c_void_p,   # stroke
                ctypes.c_uint,     # nstroke
            ]
            logger.info("Loaded interception.dll from %s", path)
            return True
        except Exception as exc:
            logger.warning("Failed to load interception.dll: %s", exc)
            _failed = True
            return False


def _ensure_context() -> bool:
    """Create the Interception context (send-only). Returns True if ready.

    Deliberately sets NO filter -- see the module docstring: a filter
    without a receive-and-forward loop freezes the user's keyboard and
    mouse."""
    global _ctx, _ctx_failed
    if _ctx is not None:
        return True
    if _ctx_failed or not _load_dll():
        return False
    with _ctx_lock:
        if _ctx is not None:
            return True
        if _ctx_failed:
            return False
        try:
            ctx = _dll.interception_create_context()
            if not ctx:
                logger.warning("interception_create_context() returned NULL "
                               "-- driver not installed? Using PostMessage.")
                _ctx_failed = True
                return False
            _ctx = ctx
            logger.info("Interception V2 context created (send-only)")
            return True
        except Exception as exc:
            logger.warning("Interception V2 init failed: %s", exc)
            _ctx = None
            _ctx_failed = True
            return False


def find_d2r_hwnd() -> Optional[int]:
    """Return the HWND of the Diablo II: Resurrected window, or None."""
    try:
        user32 = ctypes.windll.user32
    except Exception:
        return None
    found: list = []

    EnumProc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def _cb(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        n = user32.GetWindowTextLengthW(hwnd)
        if n <= 0:
            return True
        buf = ctypes.create_unicode_buffer(n + 1)
        user32.GetWindowTextW(hwnd, buf, n + 1)
        title = buf.value
        if "Diablo II: Resurrected" in title or title == "Diablo II":
            found.append(int(hwnd))
            return False
        return True

    try:
        user32.EnumWindows(EnumProc(_cb), 0)
    except Exception:
        return None
    return found[0] if found else None


def _post_available() -> bool:
    return find_d2r_hwnd() is not None


def d2r_is_foreground() -> bool:
    """True when D2R is the active window (Interception input lands there)."""
    try:
        fg = ctypes.windll.user32.GetForegroundWindow()
    except Exception:
        return False
    hwnd = find_d2r_hwnd()
    return bool(fg) and hwnd is not None and int(fg) == int(hwnd)


def _use_interception() -> bool:
    """Interception for presses/moves only while D2R is in front: its input
    goes to the foreground window, which otherwise is the user's."""
    return _ensure_context() and d2r_is_foreground()


def is_available() -> bool:
    """True if D2R's window exists. PostMessage needs only that, and
    Interception is used only when that window is in front."""
    return _post_available()


# ---------------------------------------------------------------------------
# Structures (must match interception.h exactly)
# ---------------------------------------------------------------------------

class InterceptionMouseStroke(ctypes.Structure):
    _fields_ = [
        ("state", ctypes.c_ushort),
        ("flags", ctypes.c_ushort),
        ("rolling", ctypes.c_short),
        ("x", ctypes.c_int),
        ("y", ctypes.c_int),
        ("information", ctypes.c_uint),
    ]


class InterceptionKeyStroke(ctypes.Structure):
    _fields_ = [
        ("code", ctypes.c_ushort),
        ("state", ctypes.c_ushort),
        ("information", ctypes.c_uint),
    ]


# Key states (from interception.h enum InterceptionKeyState)
KEY_DOWN = 0x00
KEY_UP = 0x01
KEY_E0 = 0x02
KEY_E1 = 0x04

# Mouse flags (from interception.h enum InterceptionMouseFlag)
MOUSE_MOVE_RELATIVE = 0x000
MOUSE_MOVE_ABSOLUTE = 0x001
MOUSE_VIRTUAL_DESKTOP = 0x002

# Mouse button states (from interception.h enum InterceptionMouseState)
MOUSE_LEFT_DOWN = 0x001
MOUSE_LEFT_UP = 0x002
MOUSE_RIGHT_DOWN = 0x004
MOUSE_RIGHT_UP = 0x008
MOUSE_MIDDLE_DOWN = 0x010
MOUSE_MIDDLE_UP = 0x020

# Device numbers (from interception.h)
# INTERCEPTION_KEYBOARD(index) = index + 1  → devices 1-10
# INTERCEPTION_MOUSE(index) = 10 + index + 1 → devices 11-20
DEVICE_KEYBOARD = 1   # INTERCEPTION_KEYBOARD(0)
DEVICE_MOUSE = 11     # INTERCEPTION_MOUSE(0)

# Virtual key codes
VK = {
    "lbutton": 0x01, "rbutton": 0x02, "mbutton": 0x04,
    "back": 0x08, "tab": 0x09, "enter": 0x0D,
    "shift": 0x10, "ctrl": 0x11, "alt": 0x12,
    "capslock": 0x14, "esc": 0x1B, "space": 0x20,
    "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28,
    "insert": 0x2D, "delete": 0x2E,
    "0": 0x30, "1": 0x31, "2": 0x32, "3": 0x33, "4": 0x34,
    "5": 0x35, "6": 0x36, "7": 0x37, "8": 0x38, "9": 0x39,
    "a": 0x41, "b": 0x42, "c": 0x43, "d": 0x44, "e": 0x45,
    "f": 0x46, "g": 0x47, "h": 0x48, "i": 0x49, "j": 0x4A,
    "k": 0x4B, "l": 0x4C, "m": 0x4D, "n": 0x4E, "o": 0x4F,
    "p": 0x50, "q": 0x51, "r": 0x52, "s": 0x53, "t": 0x54,
    "u": 0x55, "v": 0x56, "w": 0x57, "x": 0x58, "y": 0x59,
    "z": 0x5A,
    "f1": 0x70, "f2": 0x71, "f3": 0x72, "f4": 0x73,
    "f5": 0x74, "f6": 0x75, "f7": 0x76, "f8": 0x77,
    "f9": 0x78, "f10": 0x79, "f11": 0x7A, "f12": 0x7B,
}


def _normalize_abs(x: int, y: int) -> tuple:
    """Screen pixels -> the 0..65535 range absolute mouse strokes use
    (primary monitor, as MOUSE_MOVE_ABSOLUTE without VIRTUAL_DESKTOP is)."""
    try:
        u = ctypes.windll.user32
        w = max(2, int(u.GetSystemMetrics(0)))     # SM_CXSCREEN
        h = max(2, int(u.GetSystemMetrics(1)))     # SM_CYSCREEN
    except Exception:
        w, h = 1920, 1080
    nx = int(round(max(0, min(w - 1, int(x))) * 65535 / (w - 1)))
    ny = int(round(max(0, min(h - 1, int(y))) * 65535 / (h - 1)))
    return nx, ny


def _send_mouse(x: int, y: int, button_flags: int = 0, absolute: bool = False) -> None:
    """Send a mouse stroke via Interception. With `absolute`, x/y are screen
    pixels and are normalised here; otherwise they are a relative delta."""
    if absolute:
        x, y = _normalize_abs(x, y)
    stroke = InterceptionMouseStroke()
    stroke.state = button_flags
    stroke.flags = MOUSE_MOVE_ABSOLUTE if absolute else MOUSE_MOVE_RELATIVE
    stroke.rolling = 0
    stroke.x = x
    stroke.y = y
    stroke.information = 0
    _dll.interception_send(_ctx, DEVICE_MOUSE, ctypes.byref(stroke), 1)


# MapVirtualKey(MAPVK_VK_TO_VSC_EX) returns 0xE0nn for extended keys.
_MAPVK_VK_TO_VSC_EX = 4
# Extended keys among those in VK, in case the mapping is unavailable.
_EXTENDED_VK = {0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E}


def vk_to_scan(vk: int) -> tuple:
    """Virtual-key code -> (hardware scan code, extended?). Interception's
    key strokes carry SCAN codes; a VK sent as a scan code is another key
    (VK '1' = 0x31 is the scan code of N)."""
    try:
        sc = int(ctypes.windll.user32.MapVirtualKeyW(vk, _MAPVK_VK_TO_VSC_EX))
    except Exception:
        sc = 0
    if not sc:
        try:
            sc = int(ctypes.windll.user32.MapVirtualKeyW(vk, 0))
        except Exception:
            sc = 0
        return sc & 0xFF, vk in _EXTENDED_VK
    return sc & 0xFF, (sc & 0xFF00) in (0xE000, 0xE100) or vk in _EXTENDED_VK


def _send_key(vk: int, down: bool) -> None:
    """Send a key stroke via Interception (VK translated to a scan code)."""
    scan, extended = vk_to_scan(vk)
    if not scan:
        raise ValueError(f"no scan code for VK 0x{vk:02X}")
    stroke = InterceptionKeyStroke()
    stroke.code = scan
    stroke.state = (KEY_DOWN if down else KEY_UP) | (KEY_E0 if extended else 0)
    stroke.information = 0
    _dll.interception_send(_ctx, DEVICE_KEYBOARD, ctypes.byref(stroke), 1)


# ---------------------------------------------------------------------------
# Input primitives
# ---------------------------------------------------------------------------

def _screen_to_lparam(hwnd: int, x: int, y: int) -> int:
    from ctypes import wintypes
    pt = wintypes.POINT(int(x), int(y))
    ctypes.windll.user32.ScreenToClient(hwnd, ctypes.byref(pt))
    return ((pt.y & 0xFFFF) << 16) | (pt.x & 0xFFFF)


def _post_mouse(x: int, y: int, button: Optional[str] = None,
                down: Optional[bool] = None) -> bool:
    hwnd = find_d2r_hwnd()
    if not hwnd:
        return False
    u = ctypes.windll.user32
    lp = _screen_to_lparam(hwnd, x, y)
    u.PostMessageW(hwnd, 0x0200, 0, lp)   # WM_MOUSEMOVE
    if button is not None:
        msgs = {
            "left": (0x0201, 0x0202, 0x0001),
            "right": (0x0204, 0x0205, 0x0002),
            "middle": (0x0207, 0x0208, 0x0010),
        }.get(button)
        if msgs:
            dn_msg, up_msg, wparam = msgs
            if down is True or down is None:
                u.PostMessageW(hwnd, dn_msg, wparam, lp)
            if down is None:
                time.sleep(0.02)
            if down is False or down is None:
                u.PostMessageW(hwnd, up_msg, 0, lp)
    return True


def _post_key(vk: int, down: Optional[bool] = None) -> bool:
    hwnd = find_d2r_hwnd()
    if not hwnd:
        return False
    u = ctypes.windll.user32
    scan = u.MapVirtualKeyW(vk, 0) & 0xFF
    lp_dn = 1 | (scan << 16)
    lp_up = 1 | (scan << 16) | (1 << 30) | (1 << 31)
    if down is True or down is None:
        u.PostMessageW(hwnd, 0x0100, vk, lp_dn)   # WM_KEYDOWN
    if down is None:
        time.sleep(0.02)
    if down is False or down is None:
        u.PostMessageW(hwnd, 0x0101, vk, lp_up)   # WM_KEYUP
    return True


def move_to(x: int, y: int) -> None:
    """Move to screen (x, y): Interception while D2R is in front, else a
    WM_MOUSEMOVE posted to D2R's window."""
    if _use_interception():
        try:
            _send_mouse(x, y, 0, absolute=True)
            return
        except Exception as exc:
            logger.debug("move_to(%d,%d) failed: %s", x, y, exc)
    _post_mouse(x, y)


def click(x: int, y: int, button: str = "left") -> None:
    """Move to (x,y) and click via Interception (D2R in front) or PostMessage."""
    if _use_interception():
        try:
            _send_mouse(x, y, 0, absolute=True)
            time.sleep(0.015)
            if button == "left":
                _send_mouse(0, 0, MOUSE_LEFT_DOWN)
                time.sleep(0.02)
                _send_mouse(0, 0, MOUSE_LEFT_UP)
            elif button == "right":
                _send_mouse(0, 0, MOUSE_RIGHT_DOWN)
                time.sleep(0.02)
                _send_mouse(0, 0, MOUSE_RIGHT_UP)
            elif button == "middle":
                _send_mouse(0, 0, MOUSE_MIDDLE_DOWN)
                time.sleep(0.02)
                _send_mouse(0, 0, MOUSE_MIDDLE_UP)
            return
        except Exception as exc:
            logger.debug("click(%d,%d,%s) failed: %s", x, y, button, exc)
    _post_mouse(x, y, button=button, down=None)


def press_key(key: str) -> None:
    """Press and release a key (tap) via Interception or PostMessage."""
    vk = VK.get(key.lower())
    if vk is None:
        logger.warning("Unknown key: %s", key)
        return
    if _use_interception():
        try:
            _send_key(vk, True)
            time.sleep(0.02)
            _send_key(vk, False)
            return
        except Exception as exc:
            logger.debug("press_key(%s) failed: %s", key, exc)
    _post_key(vk, down=None)


def key_down(key: str) -> None:
    """Press and hold a key via Interception (D2R in front) or PostMessage."""
    vk = VK.get(key.lower())
    if vk is None:
        return
    if _use_interception():
        try:
            _send_key(vk, True)
            return
        except Exception as exc:
            logger.debug("key_down(%s) failed: %s", key, exc)
    _post_key(vk, down=True)


def key_up(key: str) -> None:
    """Release a held key on BOTH backends. A key-up is harmless anywhere,
    and the key may have gone down through either one (D2R may have lost
    the foreground in between)."""
    vk = VK.get(key.lower())
    if vk is None:
        return
    if _ensure_context():
        try:
            _send_key(vk, False)
        except Exception as exc:
            logger.debug("key_up(%s) failed: %s", key, exc)
    _post_key(vk, down=False)


_RELEASE_KEYS = ("shift", "alt", "ctrl", "w", "a", "s", "d",
                 "f1", "f2", "f3", "f4", "f5", "f8")


def release_all() -> None:
    """Release keys and mouse buttons on both backends (ups only)."""
    if _ensure_context():
        try:
            for key in _RELEASE_KEYS:
                vk = VK.get(key)
                if vk:
                    _send_key(vk, False)
            _send_mouse(0, 0, MOUSE_LEFT_UP)
            _send_mouse(0, 0, MOUSE_RIGHT_UP)
            _send_mouse(0, 0, MOUSE_MIDDLE_UP)
        except Exception as exc:
            logger.debug("interception release_all failed: %s", exc)
    hwnd = find_d2r_hwnd()
    if not hwnd:
        return
    for key in _RELEASE_KEYS:
        vk = VK.get(key)
        if vk:
            _post_key(vk, down=False)
    try:
        u = ctypes.windll.user32
        for up_msg in (0x0202, 0x0205, 0x0208):     # L/R/M button up
            u.PostMessageW(hwnd, up_msg, 0, 0)
    except Exception:
        pass