"""
Thread-safe hardware input.

The central problem this module solves: the 50Hz survival thread and the 20Hz
FSM thread both want the mouse and keyboard, and a naive single lock creates
two failure modes that get characters killed.

1. HELD MODIFIERS LEAK.  If any subsystem holds Alt down outside the lock
   (e.g. to reveal item labels during a loot sweep) then the survival thread's
   potion keypress lands as Alt+1, which does not drink a potion.  You lose
   healing AND the chicken for the entire sweep.  Every modifier hold here
   goes through `hold_key`/`release_key`, which take the same lock, and
   `_held` is drained on abort and on shutdown.

2. THE CHICKEN WAITS IN LINE.  A plain `with self.lock:` in the emergency
   path blocks until whatever cast is in flight finishes.  Here the chicken
   raises `priority_pending` first; normal callers check it between steps and
   bail out, and the chicken itself only waits a short timeout before going
   ahead regardless -- interleaved input is strictly better than dying.
"""

from __future__ import annotations

import threading
import time
from typing import Callable, Optional, Set

try:
    import pydirectinput
    _HAS_INPUT = True
except Exception:                                      # pragma: no cover
    pydirectinput = None
    _HAS_INPUT = False

from .config import BotConfig
from .logkit import get_logger
from . import background_input

logger = get_logger("input")

if _HAS_INPUT:
    pydirectinput.PAUSE = 0.01
    pydirectinput.FAILSAFE = False


# Keys that become WINDOW-MANAGER commands when Alt is down. Alt+F4 closes
# the foreground window (this is what closed D2R on 2026-11-15: the loot sweep
# held Alt to show labels and then pressed the teleport hotkey F4). Alt+Esc
# and Alt+Tab switch windows; Alt+Space opens the system menu.
ALT_DANGEROUS = frozenset({"f4", "esc", "escape", "tab", "space"})
MODIFIERS = ("alt", "ctrl", "shift")
_VK = {"alt": 0x12, "ctrl": 0x11, "shift": 0x10}


def physically_down(modifier: str) -> bool:
    """True if the modifier is down at the OS level (user or stuck key)."""
    try:
        import ctypes
        return bool(ctypes.windll.user32.GetAsyncKeyState(_VK[modifier])
                    & 0x8000)
    except Exception:
        return False


GAME_TITLES = ("Diablo II: Resurrected", "Diablo II")


def activate_game_window() -> bool:
    """Bring D2R's window to the front without a click. A window of the
    bot's own process in front (the control panel) is minimised first.

    2026-12-19 00:35 MT: after a rejoin countdown the control panel was the
    active window and covered the middle of the screen. ensure_game_focus
    clicked "the character" -- on the panel -- so the panel stayed in front,
    and for 25 minutes every key (inventory, Esc for Save & Exit) went to
    the panel. Our own process owns the active window then, so Windows lets
    it hand the foreground to D2R."""
    try:
        import ctypes
        import os
        u = ctypes.windll.user32
    except Exception:
        return False
    try:
        hwnd = background_input.find_d2r_hwnd()
        if not hwnd:
            return False
        fg = u.GetForegroundWindow()
        if fg and int(fg) != int(hwnd):
            pid = ctypes.c_ulong(0)
            u.GetWindowThreadProcessId(fg, ctypes.byref(pid))
            if pid.value == os.getpid():
                u.ShowWindow(fg, 6)              # SW_MINIMIZE
        if u.IsIconic(hwnd):
            u.ShowWindow(hwnd, 9)                # SW_RESTORE
        u.SetForegroundWindow(hwnd)
        time.sleep(0.15)
        return int(u.GetForegroundWindow() or 0) == int(hwnd)
    except Exception:
        return False


def foreground_title() -> Optional[str]:
    """Title of the active window (None off Windows)."""
    try:
        import ctypes
        u = ctypes.windll.user32
        h = u.GetForegroundWindow()
        n = u.GetWindowTextLengthW(h)
        buf = ctypes.create_unicode_buffer(n + 1)
        u.GetWindowTextW(h, buf, n + 1)
        return buf.value
    except Exception:
        return None


class InputController:
    _SKILL_CACHE_TTL_SEC = 8.0
    _POTION_KEYS = frozenset({"1", "2", "3", "4"})

    def __init__(self, cfg: BotConfig,
                 on_action: Optional[Callable[[str], None]] = None):
        self.cfg = cfg
        self._lock = threading.RLock()
        self.priority_pending = threading.Event()
        self.emergency_abort = threading.Event()
        self._user_control = threading.Event()
        self._user_control_lock = threading.Lock()
        self._user_control_since: Optional[float] = None
        self._user_control_total_sec: float = 0.0
        self.stop_check: Optional[Callable[[], bool]] = None
        self._held: Set[str] = set()
        # Keys held down at the OS level through pydirectinput. Tracked apart
        # from _held because releasing them must also go through the OS even
        # after hand-back switched every other call to background input --
        # otherwise an Alt held by the loot sweep stays down for the user.
        self._os_held: Set[str] = set()
        self._held_lock = threading.Lock()
        self.on_action = on_action
        self.dry_run = cfg.dry_run
        self._active_skill_key: Optional[str] = None
        self._active_skill_at: float = 0.0
        # Memory input injector: when set and user_control is on, writes
        # keys/mouse into D2R's own memory instead of OS-level pydirectinput,
        # so the bot and the user can both control the game at once.
        self.injector: Optional[object] = None
        # Set by the engine from the game's skill list. None = unknown
        # (assume yes, the old behaviour). False = no Teleport: every
        # "teleport to X" becomes a walk-click to X, instead of pressing an
        # unbound key and right-clicking -- which on 2026-11-15 cast Fire
        # Bolt into empty ground and drained the mana orb.
        self.can_teleport: Callable[[], Optional[bool]] = lambda: None

    def set_injector(self, injector: Optional[object]) -> None:
        """Attach the memory InputInjector (created by BotEngine)."""
        self.injector = injector
        if injector is not None:
            logger.info("InputController: memory injector ATTACHED")
        else:
            logger.info("InputController: memory injector DETACHED")

    def _use_memory_inject(self) -> bool:
        """True when input should be written into D2R memory instead of the
        OS input stream: user has handed back control AND an injector is
        available.

        NOTE: Memory injection writes to heap addresses that D2R does not
        actually poll for input. D2R uses DirectInput/Raw Input APIs, so
        writing to discovered key-state buffers has no effect. This path is
        kept for reference but should not be used on Win11.
        """
        return False

    def _use_background_input(self) -> bool:
        """True when input should go through PostMessage to D2R's window.

        Background input sends messages directly to D2R's window handle
        without requiring it to be the foreground window. This lets the
        user use other applications while the bot operates in D2R.
        """
        return (self._user_control.is_set()
                and background_input.is_available())

    # when the bot last sent input (bot/user_watch.py tells the user's
    # own presses and clicks apart from the bot's with it)
    last_input_at = 0.0
    # how many inputs the bot has sent (bot/trials.py counts them per visit,
    # as it counts the user's from UserWatch)
    presses = 0

    def _emit(self, description: str) -> None:
        self.presses = int(getattr(self, "presses", 0) or 0) + 1
        self.last_input_at = time.monotonic()
        if self.dry_run:
            logger.info("[DRY-RUN] %s", description)
        if self.on_action:
            try:
                self.on_action(description)
            except Exception:
                pass

    def _blocked(self) -> bool:
        if self._user_control.is_set() and self._wait_while_user_control():
            return True
        return self.emergency_abort.is_set()

    def game_focused(self) -> Optional[bool]:
        """Is D2R the active window? None when it cannot be told."""
        title = foreground_title()
        if title is None:
            return None
        return any(t in title for t in GAME_TITLES)

    @property
    def user_control(self) -> bool:
        return self._user_control.is_set()

    def invalidate_active_skill(self) -> None:
        """Forget which right-click skill is cached as active."""
        self._active_skill_key = None
        self._active_skill_at = 0.0

    def set_user_control(self, enabled: bool) -> bool:
        """Hand mouse and keyboard back to the user while keeping the bot alive."""
        self.invalidate_active_skill()
        want = bool(enabled)
        release = False
        log_msg = None
        with self._user_control_lock:
            if want and not self._user_control.is_set():
                self._user_control_since = time.monotonic()
                self._user_control.set()
                release = True
                log_msg = ("MOUSE/KB HANDED BACK to user -- bot input held "
                           "until toggled off")
            elif not want and self._user_control.is_set():
                if self._user_control_since is not None:
                    self._user_control_total_sec += max(
                        0.0, time.monotonic() - self._user_control_since)
                    self._user_control_since = None
                self._user_control.clear()
                log_msg = "MOUSE/KB RETURNED to bot -- resuming input"
        if release:
            try:
                self.release_all()
            except Exception:
                pass
        if log_msg:
            logger.info(log_msg)
        return self._user_control.is_set()

    def toggle_user_control(self) -> bool:
        return self.set_user_control(not self.user_control)

    def user_control_elapsed(self) -> float:
        with self._user_control_lock:
            extra = (max(0.0, time.monotonic() - self._user_control_since)
                     if self._user_control_since is not None else 0.0)
            return self._user_control_total_sec + extra

    def active_clock(self) -> float:
        """Monotonic clock excluding time spent while user holds Mouse/KB."""
        return time.monotonic() - self.user_control_elapsed()

    def _is_priority_caller(self) -> bool:
        return (threading.current_thread().name == "SurvivalThread"
                or self.priority_pending.is_set())

    def _wait_while_user_control(self) -> bool:
        """Hold worker threads while user controls mouse/KB; never block GUI/survival.

        When background input (PostMessage to D2R's window) is available,
        worker threads can send input directly to D2R without requiring
        foreground focus, so they don't need to wait. The user can use
        other applications freely while the bot operates in D2R.
        """
        if not self._user_control.is_set():
            return False
        if self._use_memory_inject():
            return False
        if self._use_background_input():
            return False
        if (threading.current_thread() is threading.main_thread()
                or self._is_priority_caller()):
            return True
        while self._user_control.is_set():
            if self.emergency_abort.is_set() or self.priority_pending.is_set():
                return True
            if callable(self.stop_check) and self.stop_check():
                return True
            time.sleep(0.1)
        return False

    def ensure_game_focus(self, x: int, y: int) -> bool:
        """Key presses go to the ACTIVE window. 2026-11-15 14:18: the bot
        was started from the control panel, its first key (belt 3) went to
        the panel and the town trip read it as "the potion did not drink".
        A click on the game (at the character) makes it active."""
        if self._user_control.is_set() or self.emergency_abort.is_set():
            return False
        if self.dry_run:
            return True
        if self.game_focused() is not False:
            return True
        title = foreground_title()
        if activate_game_window() or self.game_focused() is not False:
            logger.info("D2R was not the active window (%r) -- brought it "
                        "to the front", title)
            return True
        logger.info("D2R is not the active window (%r) -- clicking it first",
                    title)
        self.click(x, y)
        time.sleep(0.3)
        return self.game_focused() is not False

    def yield_if_priority(self) -> bool:
        """Non-critical callers poll this between steps of a long action."""
        return self.priority_pending.is_set() or self.emergency_abort.is_set()

    def _clamp(self, x: int, y: int):
        return (max(2, min(self.cfg.screen_width - 2, int(x))),
                max(2, min(self.cfg.screen_height - 2, int(y))))

    # ------------------------------------------------------------------
    # Primitives
    # ------------------------------------------------------------------

    def move_to(self, x: int, y: int) -> None:
        if self._blocked():
            return
        if self._use_memory_inject():
            self.injector.move_mouse(x, y)
            return
        if self._use_background_input():
            x, y = self._clamp(x, y)
            self._emit(f"move_to({x},{y})")
            if self.dry_run:
                return
            background_input.move_to(x, y)
            return
        x, y = self._clamp(x, y)
        self._emit(f"move_to({x},{y})")
        if self.dry_run or not _HAS_INPUT:
            return
        with self._lock:
            pydirectinput.moveTo(x, y)

    def click(self, x: int, y: int, button: str = "left") -> None:
        if self._blocked():
            return
        if self._use_memory_inject():
            self.injector.click_mouse(x, y, button=button)
            return
        if self._use_background_input():
            x, y = self._clamp(x, y)
            self._emit(f"click {button} ({x},{y})")
            if self.dry_run:
                return
            background_input.click(x, y, button=button)
            return
        x, y = self._clamp(x, y)
        self._emit(f"click {button} ({x},{y})")
        if self.dry_run or not _HAS_INPUT:
            return
        with self._lock:
            pydirectinput.moveTo(x, y)
            time.sleep(0.015)
            # No coords here: moveTo already placed the cursor, and passing
            # them again makes pydirectinput move a second time.
            pydirectinput.click(button=button)

    def _tap(self, key: str) -> bool:  # noqa: C901
        """The ONLY place a non-modifier key is pressed. Caller holds _lock.

        Every held modifier is lifted for the duration of the tap and put
        back afterwards. Before this existed, `cast_at` and the chicken's ESC
        called pydirectinput.press directly, so a skill hotkey pressed during
        the loot sweep went out as Alt+<key>. With teleport on F4 that is
        Alt+F4, and Windows closes the game.

        For keys in ALT_DANGEROUS we go further: Alt is forced up even if we
        do not think we hold it, and if it is STILL down at the OS level (the
        user's finger, or a key stuck by another program) the tap is refused.
        Losing one teleport is cheap; closing the game is not.
        """
        self.last_input_at = time.monotonic()
        k = key.lower()
        with self._held_lock:
            suspended = [m for m in self._held if m.lower() in MODIFIERS]
        for modifier in suspended:
            try:
                pydirectinput.keyUp(modifier)
            except Exception:
                pass
        if k in ALT_DANGEROUS:
            try:
                pydirectinput.keyUp("alt")
            except Exception:
                pass
            suspended_alt_settle = True
        else:
            suspended_alt_settle = False
        if suspended or suspended_alt_settle:
            time.sleep(0.02)
        if k in ALT_DANGEROUS and physically_down("alt"):
            logger.error("REFUSED to press %s: Alt is down at the OS level "
                         "and %s+Alt is a window command (Alt+F4 closes the "
                         "game). Release Alt.", key.upper(), key.upper())
            refused = True
        else:
            refused = False
            pydirectinput.press(key)
        for modifier in suspended:
            try:
                pydirectinput.keyDown(modifier)
            except Exception:
                pass
        return not refused

    def _bg_tap(self, key: str, with_shift: bool = False) -> bool:
        """`_tap` for background input (hand-back mode). Same rules: held
        modifiers are lifted for the tap and restored, Alt is forced up for
        ALT_DANGEROUS keys, and the tap is refused while Alt is physically
        down -- Interception strokes are real input, so Alt+F4 would close
        the game here too. Caller holds _lock."""
        self.last_input_at = time.monotonic()
        k = key.lower()
        with self._held_lock:
            suspended = [m for m in self._held if m.lower() in MODIFIERS]
        for modifier in suspended:
            background_input.key_up(modifier)
        if k in ALT_DANGEROUS:
            background_input.key_up("alt")
        if suspended or k in ALT_DANGEROUS:
            time.sleep(0.02)
        refused = k in ALT_DANGEROUS and physically_down("alt")
        if refused:
            logger.error("REFUSED to press %s: Alt is down at the OS level "
                         "and %s+Alt is a window command (Alt+F4 closes the "
                         "game). Release Alt.", key.upper(), key.upper())
        else:
            if with_shift:
                background_input.key_down("shift")
                time.sleep(0.012)
            try:
                background_input.press_key(key)
            finally:
                if with_shift:
                    time.sleep(0.012)
                    background_input.key_up("shift")
        for modifier in suspended:
            background_input.key_down(modifier)
        return not refused

    def press_key(self, key: str, with_shift: bool = False) -> None:
        """Press a key, temporarily lifting any modifier being held.

        The loot sweep holds Alt down to reveal item labels. Without the lift,
        a potion key from the survival thread lands as Alt+1 (drinks nothing)
        and a skill key lands as Alt+F-key (Alt+F4 closes the game).
        """
        if self._blocked():
            return
        if key.lower() not in self._POTION_KEYS:
            self.invalidate_active_skill()
        if self._use_memory_inject():
            if with_shift:
                self.injector.press_key("shift")
                self.injector.tap_key(key)
                self.injector.release_key("shift")
            else:
                self.injector.tap_key(key)
            return
        if self._use_background_input():
            self._emit(f"press {'shift+' if with_shift else ''}{key}")
            if self.dry_run:
                return
            with self._lock:
                self._bg_tap(key, with_shift=with_shift)
            return
        self._emit(f"press {'shift+' if with_shift else ''}{key}")
        if self.dry_run or not _HAS_INPUT:
            return
        with self._lock:
            if not with_shift:
                self._tap(key)
                return
            with self._held_lock:
                suspended = [m for m in self._held if m.lower() in MODIFIERS]
            for modifier in suspended:
                try:
                    pydirectinput.keyUp(modifier)
                except Exception:
                    pass
            try:
                pydirectinput.keyDown("shift")
                time.sleep(0.012)
                pydirectinput.press(key)
            finally:
                # Shift comes off even if the press raised, or it sticks
                # down and every later click becomes a shift-click.
                time.sleep(0.012)
                try:
                    pydirectinput.keyUp("shift")
                except Exception:
                    pass
                for modifier in suspended:
                    try:
                        pydirectinput.keyDown(modifier)
                    except Exception:
                        pass

    def hold_key(self, key: str) -> None:
        """Hold a modifier.  Always paired with release_key in a finally."""
        if self._blocked():
            return
        if self._use_memory_inject():
            self.injector.press_key(key)
            return
        if self._use_background_input():
            self._emit(f"hold {key}")
            with self._held_lock:
                self._held.add(key)
            if self.dry_run:
                return
            background_input.key_down(key)
            return
        self._emit(f"hold {key}")
        with self._held_lock:
            self._held.add(key)
        if self.dry_run or not _HAS_INPUT:
            return
        with self._lock:
            pydirectinput.keyDown(key)
            with self._held_lock:
                self._os_held.add(key)

    def _release_os_held(self, keys=None) -> None:
        """keyUp at the OS level for keys pydirectinput holds down (all of
        them, or just `keys`). Runs whatever mode input is in now."""
        with self._held_lock:
            targets = [k for k in self._os_held
                       if keys is None or k in keys]
            self._os_held.difference_update(targets)
        if not targets or not _HAS_INPUT:
            return
        for k in targets:
            try:
                pydirectinput.keyUp(k)
            except Exception:
                pass

    def release_key(self, key: str) -> None:
        self._emit(f"release {key}")
        # Held through the OS before a hand-back: let go there too.
        self._release_os_held([key])
        if self._use_memory_inject():
            self.injector.release_key(key)
            return
        if self._use_background_input():
            with self._held_lock:
                self._held.discard(key)
            if self.dry_run:
                return
            background_input.key_up(key)
            return
        with self._held_lock:
            self._held.discard(key)
        if self.dry_run or not _HAS_INPUT:
            return
        with self._lock:
            pydirectinput.keyUp(key)

    def release_all(self) -> None:
        """Drain every held key plus the mouse buttons."""
        self.invalidate_active_skill()
        # First whatever pydirectinput is holding at the OS level, in every
        # mode: on hand-back this call takes the background branch below,
        # which cannot lift an OS-level key (it stayed down for the user).
        self._release_os_held()
        if self._use_memory_inject():
            self.injector.shutdown()
            with self._held_lock:
                self._held.clear()
            return
        if self._use_background_input():
            with self._held_lock:
                self._held.clear()
            self._emit("release_all(background)")
            if self.dry_run:
                return
            background_input.release_all()
            return
        with self._held_lock:
            held = list(self._held)
            self._held.clear()
        self._emit(f"release_all({held})")
        if self.dry_run or not _HAS_INPUT:
            return
        for key in held + ["shift", "alt", "ctrl"]:
            try:
                pydirectinput.keyUp(key)
            except Exception:
                pass
        for button in ("left", "right", "middle"):
            try:
                pydirectinput.mouseUp(button=button)
            except Exception:
                pass

    # ------------------------------------------------------------------
    # Composite actions
    # ------------------------------------------------------------------

    def cast_at(self, skill_key: str, x: int, y: int,
                settle: Optional[float] = None) -> None:
        """Select a right-click skill, then cast it at a screen point.

        The hotkey->right-click gap must exceed one game frame (40ms) or the
        swap has not registered and you cast the PREVIOUS skill: a Blizzard
        where you wanted a Teleport.
        """
        if self._blocked():
            return
        if skill_key == self.cfg.keys.teleport:
            try:
                tele = self.can_teleport()
            except Exception:
                tele = None
            if tele is False:
                self._emit(f"walk -> ({x},{y}) (no Teleport)")
                self.click(x, y, button="left")
                return
        if self._use_memory_inject():
            self.injector.cast_at(skill_key, x, y,
                                  settle=self.cfg.timing.skill_swap_sec
                                  if settle is None else settle)
            return
        settle = self.cfg.timing.skill_swap_sec if settle is None else settle
        x, y = self._clamp(x, y)
        k_norm = skill_key.lower()
        now = time.monotonic()
        active_key = getattr(self, "_active_skill_key", None)
        active_at = float(getattr(self, "_active_skill_at", 0.0) or 0.0)
        already_active = (
            active_key == k_norm
            and (now - active_at) < self._SKILL_CACHE_TTL_SEC
        )
        if self._use_background_input():
            # Hand-back mode: the cast must go to D2R, not through
            # pydirectinput into whatever window the user is working in.
            self._emit(f"cast {skill_key} -> ({x},{y}) (background)")
            if self.dry_run:
                self._active_skill_key = k_norm
                self._active_skill_at = now
                return
            with self._lock:
                if not already_active:
                    if not self._bg_tap(skill_key):
                        return
                    time.sleep(settle)
                self._active_skill_key = k_norm
                self._active_skill_at = time.monotonic()
                background_input.click(x, y, button="right")
            return
        self._emit(f"cast {skill_key} -> ({x},{y})")
        if self.dry_run or not _HAS_INPUT:
            self._active_skill_key = k_norm
            self._active_skill_at = now
            return
        with self._lock:
            if not already_active:
                if not self._tap(skill_key):
                    return
                time.sleep(settle)
            self._active_skill_key = k_norm
            self._active_skill_at = time.monotonic()
            pydirectinput.moveTo(x, y)
            time.sleep(0.012)
            pydirectinput.click(button="right")

    def cast_self(self, skill_key: str) -> None:
        if self._use_memory_inject():
            self.injector.cast_self(skill_key,
                                    self.cfg.player_center_x,
                                    self.cfg.player_center_y)
            return
        self.cast_at(skill_key, self.cfg.player_center_x,
                     self.cfg.player_center_y)

    # ------------------------------------------------------------------
    # Emergency path
    # ------------------------------------------------------------------

    def begin_emergency(self) -> None:
        """Raise the priority flag so normal callers stand down.

        Deliberately does NOT set emergency_abort. That flag silences every
        keypress including potions, and setting it here means a chicken that
        FAILS leaves the character in a fight, at low life, unable to drink.
        It is set only once the exit is confirmed.
        """
        self.invalidate_active_skill()
        self.priority_pending.set()

    def clear_emergency(self) -> None:
        self.emergency_abort.clear()
        self.priority_pending.clear()

    def emergency_save_and_exit(self, verify: Optional[Callable[[], bool]] = None,
                                attempts: int = 3,
                                menu_visible: Optional[Callable[[], bool]] = None
                                ) -> bool:
        """Chicken: ESC -> Save & Exit, verified, with retries.

        A fire-and-forget version of this is a single-point-of-failure: if the
        click lands on nothing because the menu was still fading in, the
        character dies and the bot never notices.  Here we wait for the
        animation, then confirm we actually left the game.
        """
        if self._user_control.is_set() and not self._use_memory_inject():
            logger.info("CHICKEN skipped -- mouse/KB is handed back to user")
            return False
        self.priority_pending.set()
        got_lock = self._lock.acquire(timeout=0.15)
        try:
            logger.critical("CHICKEN: executing Save & Exit "
                            "(lock=%s)", "held" if got_lock else "forced")
            self.release_all()
            # ESC is a TOGGLE. Pressing it blindly on every retry closes the
            # menu the previous attempt opened, so attempt 2 clicks the game
            # world and only attempt 3 is a real second try. Worse, if a
            # panel was open, attempt 1 only closes the panel. So: press ESC
            # once, then let `menu_visible` decide whether later attempts
            # need it again.
            for attempt in range(1, attempts + 1):
                self._emit(f"chicken attempt {attempt}: save&exit")
                if not (self.dry_run or not _HAS_INPUT):
                    # Esc and the click go to the ACTIVE window: with the
                    # control panel in front all three attempts failed
                    # (2026-12-18 22:31 and 2026-12-19 00:35 MT)
                    if self.game_focused() is False:
                        ok = activate_game_window()
                        logger.warning("CHICKEN: D2R was not the active "
                                       "window -- %s", "brought it to the "
                                       "front" if ok else "could not bring "
                                       "it to the front")
                    needs_esc = True
                    if menu_visible is not None:
                        try:
                            needs_esc = not menu_visible()
                        except Exception:
                            needs_esc = True
                    if needs_esc:
                        self._tap("esc")
                        time.sleep(self.cfg.timing.menu_animation_sec)
                    pydirectinput.moveTo(self.cfg.save_exit_x,
                                         self.cfg.save_exit_y)
                    time.sleep(0.03)
                    pydirectinput.click(button="left")
                    time.sleep(0.6)
                if verify is None:
                    return True
                # Saving takes a moment. On 2026-11-15 attempt 1 was judged
                # failed after 0.6 s, so attempt 2 pressed ESC and clicked
                # again -- on the menus, where that click is not Save & Exit.
                # Poll for up to 3 s before calling an attempt failed.
                left = False
                deadline = time.monotonic() + 3.0
                while True:
                    try:
                        left = bool(verify())
                    except Exception:
                        left = False
                    if left or time.monotonic() >= deadline:
                        break
                    time.sleep(0.25)
                if left:
                    logger.critical("CHICKEN: confirmed out of game "
                                    "(attempt %d)", attempt)
                    # Only now suppress further input: if the exit did NOT
                    # happen, the character is still in a fight and needs
                    # its potions far more than it needs input silence.
                    self.emergency_abort.set()
                    return True
                logger.error("CHICKEN: attempt %d not confirmed, retrying",
                             attempt)
            logger.critical("CHICKEN FAILED after %d attempts -- "
                            "verify your Save & Exit coordinates!", attempts)
            return False
        finally:
            if got_lock:
                self._lock.release()

    def hard_release_and_exit(self) -> None:
        """Kill switch: release everything, then terminate the process."""
        logger.critical("KILL SWITCH -- releasing input and exiting")
        self.emergency_abort.set()
        try:
            self.release_all()
        except Exception:
            pass
