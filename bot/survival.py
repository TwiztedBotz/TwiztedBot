"""
50 Hz survival daemon: potions, mercenary feeding, and the emergency chicken.

Fixes over a naive implementation:

* ZERO-READ HANDLING.  Guarding only on "HP and Mana both read 0" leaves a
  hole: if HP misreads 0 while mana reads non-zero (tooltip over the orb, a
  dark overlay, red-on-red boss effects, or an actual death), then a
  `0.5 < hp` chicken test is False while a `hp < 42` potion test is True, so
  the bot drinks a rejuv every 0.6s forever while it dies.  Here consecutive
  zero reads are counted: a short run is a loading screen, a long run is an
  emergency.

* VERIFIED CHICKEN.  We confirm we actually reached the main menu, and retry.

* BELT DEPLETION.  Columns are tracked so an empty belt reports out instead
  of silently pressing a key that does nothing.

* MERC MISCALIBRATION IS LOUD.  A merc bar that reads 0.0 forever (wrong hue
  range, wrong ROI, no merc hired) used to fail silently because the rule was
  guarded by `1.0 < merc`.  Now it warns once.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Callable, Dict, Optional

from .belt import HEALING, MANA, REJUV, BeltReader
from .config import BotConfig
from .input_controller import InputController
from .logkit import get_logger
from .vision import ScreenCapture, Telemetry

logger = get_logger("survival")


@dataclass
class TelemetryState:
    hp_pct: float = 100.0
    mana_pct: float = 100.0
    merc_hp_pct: float = 100.0
    chickened: bool = False
    dead: bool = False
    in_game: bool = True
    potions_drunk: int = 0
    chicken_count: int = 0
    death_count: int = 0
    belt_remaining: Dict[str, int] = field(default_factory=dict)
    last_sample_ts: float = 0.0
    sample_rate_hz: float = 0.0
    sample_age_ms: Optional[float] = None   # age of the memory reading used


class SurvivalMonitor(threading.Thread):
    def __init__(self, cfg: BotConfig, input_ctrl: InputController,
                 state: TelemetryState, capture: ScreenCapture,
                 telemetry: Telemetry):
        super().__init__(name="SurvivalThread", daemon=True)
        self.cfg = cfg
        self.input = input_ctrl
        self.state = state
        self.capture = capture
        self.telemetry = telemetry

        self.running = threading.Event()
        # Start paused.  This is set in __init__ rather than run() so that a
        # control keypress arriving before the thread is scheduled cannot read
        # a stale "not paused" and take the wrong branch.
        self.paused = threading.Event()
        self.paused.set()

        self._last_pot: Dict[str, float] = {
            "heal": 0.0, "rejuv": 0.0, "mana": 0.0, "merc": 0.0}
        self._zero_reads = 0
        self._merc_zero_streak = 0
        self._merc_warned = False
        self._empty_warned: Dict[str, bool] = {}
        self.is_player_dead: Optional[Callable[[], bool]] = None
        # True when a monster is near enough to fight. Mana potions are for
        # fights: out of one, mana comes back on its own (2026-11-23 15:47:
        # stuck in the Lost City, Teleport side-steps and a potion at every
        # 40% drank 6 mana potions every 3 minutes -- 6000 gold in 20 min).
        self.threats_near: Optional[Callable[[], bool]] = None
        self._failed_chickens = 0
        self._dead_reads = 0
        self._prev_mana = 100.0
        self._suspended_until = 0.0
        self.belt = BeltReader(self.cfg, capture)

    # ------------------------------------------------------------------

    _KINDS = {"heal": HEALING, "rejuv": REJUV, "mana": MANA}

    def _keys_for(self, kind: str):
        return {"heal": self.cfg.belt.heal_keys,
                "rejuv": self.cfg.belt.rejuv_keys,
                "mana": self.cfg.belt.mana_keys}.get(kind, [])

    # Set by the FSM when memory is on: () -> BeltView (cached), and the
    # column layout. The belt is then read from the game, not the HUD.
    mem_belt: Optional[Callable[[], object]] = None
    belt_layout = None
    _MEM_KIND = {"heal": "hp", "mana": "mp", "rejuv": "rv"}

    def _mem_key(self, kind: str):
        """(found, key) from the memory belt; found=False when memory is
        not available. A potion in another kind's column is drunk first:
        that frees the column for its own kind."""
        if self.mem_belt is None or self.belt_layout is None:
            return False, None
        try:
            view = self.mem_belt()
        except Exception:
            view = None
        if view is None:
            return False, None
        from .belt_plan import drink_column
        col = drink_column(view, self.belt_layout, self._MEM_KIND[kind])
        return True, (self.belt_layout.key(col) if col is not None else None)

    def _drink_blocking_rejuv(self, kind: str) -> bool:
        """No `kind` potion left, but a rejuvenation potion sits in that
        kind's column: drink it (it restores both) and free the column."""
        if self.mem_belt is None or self.belt_layout is None:
            return False
        try:
            view = self.mem_belt()
        except Exception:
            view = None
        if view is None:
            return False
        from .belt_plan import rejuv_blocking
        col = rejuv_blocking(view, self.belt_layout, kind)
        if col is None:
            return False
        self.input.press_key(self.belt_layout.key(col))
        self.state.potions_drunk += 1
        invalidate = getattr(self.mem_belt, "invalidate", None)
        if callable(invalidate):
            invalidate()
        logger.info("Out of %s potions: drank the rejuvenation potion in "
                    "column %d (frees it for %s)", kind, col + 1, kind)
        return True

    def _drink(self, kind: str, with_shift: bool = False) -> bool:
        """Drink a potion of `kind`, but only if the belt really has one.

        Returns False when the belt is genuinely out -- an observed fact,
        not a counter that reached zero.
        """
        found, key = self._mem_key(kind)
        if not found:
            key = self.belt.available(self._KINDS[kind],
                                      list(self._keys_for(kind)))
        if key is None:
            if not self._empty_warned.get(kind):
                self._empty_warned[kind] = True
                belt_desc = self.belt.state.summary()
                if self.mem_belt is not None:
                    try:
                        mv = self.mem_belt()
                        if mv is not None and hasattr(mv, "summary"):
                            belt_desc = f"memory: {mv.summary()}"
                        elif mv is not None:
                            belt_desc = "memory belt empty"
                    except Exception:
                        pass
                logger.error("Belt is OUT of %s potions (%s)",
                             kind, belt_desc)
            return False
        self._empty_warned[kind] = False
        self.input.press_key(key, with_shift=with_shift)
        self.state.potions_drunk += 1
        invalidate = getattr(self.mem_belt, "invalidate", None)
        if callable(invalidate):
            invalidate()
        # Re-read shortly: confirm the potion actually left the belt rather
        # than assuming the keypress landed.
        self.belt._last_read = 0.0
        return True

    def suspend_for(self, seconds: float, reason: str = "") -> None:
        """Pause survival across a known transition (waypoint, portal, menu).

        Without this the bot has to infer "loading" from a black screen,
        which is exactly the inference that cannot distinguish loading from
        dying.
        """
        self._suspended_until = time.monotonic() + seconds
        self._zero_reads = 0
        self.invalidate_town_cache()
        logger.info("Survival suspended %.1fs%s", seconds,
                    f" ({reason})" if reason else "")

    @property
    def suspended(self) -> bool:
        return time.monotonic() < self._suspended_until

    def refill_belt(self) -> None:
        """Called after a town trip; re-reads from memory rather than assuming full."""
        view = None
        if self.mem_belt is not None and self.belt_layout is not None:
            try:
                inv_ = getattr(self.mem_belt, "invalidate", None)
                if callable(inv_):
                    inv_()
                view = self.mem_belt()
            except Exception:
                view = None
        if view is not None and self.belt_layout is not None:
            counts = {"healing": 0, "mana": 0, "rejuv": 0, "empty": 0}
            name_map = {"hp": "healing", "mp": "mana", "rv": "rejuv"}
            rows = max(1, int(getattr(view, "rows", 4) or 4))
            for col in view.cols:
                for p in col:
                    key = name_map.get(p)
                    if key:
                        counts[key] += 1
                counts["empty"] += max(0, rows - len(col))
            self.state.belt_remaining = counts
            self._empty_warned.clear()
            logger.info("Belt after town (memory): %s",
                        view.describe(self.belt_layout))
            return
        state = self.belt.read(force=True)
        self.state.belt_remaining = {
            "healing": state.count(HEALING), "mana": state.count(MANA),
            "rejuv": state.count(REJUV), "empty": state.count("empty")}
        self._empty_warned.clear()
        logger.info("Belt after town: %s", state.summary())

    def belt_empty(self, kind: str) -> bool:
        found, key = self._mem_key(kind) if kind in self._MEM_KIND \
            else (False, None)
        if found:
            return key is None
        return self.belt.is_empty_of(self._KINDS.get(kind, HEALING))

    # ------------------------------------------------------------------

    mem_in_game: Optional[Callable[[], Optional[bool]]] = None

    def verify_out_of_game(self) -> bool:
        """True when the character has left the game.

        With memory: the player unit is gone. 2026-11-15 12:32 the orb test
        below "confirmed" an exit during a portal's loading screen (dark
        orbs) while the character stood in town -- in a real emergency that
        would have been a death. The orb test is only the fallback.
        """
        if self.mem_in_game is not None:
            try:
                present = self.mem_in_game()
                if present is not None:
                    return not present
            except Exception:
                pass
            return False
        try:
            hp_img = self.capture.grab(self.cfg.hp_globe)
            mana_img = self.capture.grab(self.cfg.mana_globe)
            import numpy as np
            hp_lit = int(np.count_nonzero(self.telemetry.hp_mask(hp_img)))
            mana_lit = int(np.count_nonzero(self.telemetry.mana_mask(mana_img)))
            return hp_lit < 20 and mana_lit < 20
        except Exception as exc:
            logger.error("chicken verify failed: %s", exc)
            return False

    def menu_is_visible(self) -> bool:
        """Is the in-game ESC menu already up?

        ESC is a toggle, so the chicken has to know this or its retries
        close the menu the previous attempt opened.
        """
        try:
            import numpy as np
            img = self.capture.grab(self.cfg.hp_globe)
            # The menu dims the HUD behind it; the orb all but disappears.
            lit = int(np.count_nonzero(self.telemetry.hp_mask(img)))
            return lit < 20
        except Exception:
            return False

    TP_CHICKEN_EVERY = 20.0       # s between town-portal chickens

    MERC_DEAD_READS = 3          # merc reads (0.5 s apart) at 0 = dead

    def _tp_reason(self, hp: float, mana: float, merc: float
                   ) -> Optional[str]:
        """Why to take a town portal out now, in the user's order: mana
        (low with no mana potion left), merc dead (both while fighting),
        then life. None: no reason."""
        cfg = self.cfg.survival
        from . import tuning
        fighting = self._fight_on()
        mana_pct = tuning.get("survival.tp_chicken_mana",
                              float(getattr(cfg, "tp_chicken_mana_pct", 0.0)))
        if fighting and mana_pct > 0 and 0 <= mana < mana_pct \
                and self._empty_warned.get("mana"):
            return (f"mana {mana:.0f}% < {mana_pct:.0f}% and no mana potion "
                    "left")
        # the merc: seen alive this game, now 0 for a few reads
        if merc > 0.5:
            self._merc_alive_seen = True
            self._merc_dead_reads = 0
        elif getattr(self, "_merc_alive_seen", False):
            self._merc_dead_reads = getattr(self, "_merc_dead_reads", 0) + 1
            if fighting and self._merc_dead_reads >= self.MERC_DEAD_READS:
                # once: it must be seen alive again (revived) to re-arm
                self._merc_alive_seen = False
                return "the merc is dead"
        hp_pct = tuning.get("survival.tp_chicken_hp",
                            float(getattr(cfg, "tp_chicken_hp_pct", 0.0)))
        if hp_pct > 0 and cfg.chicken_hp_pct <= hp < hp_pct:
            return f"HP {hp:.1f}% < {hp_pct:.0f}%"
        return None

    def _tp_chicken(self, hp: float, now: float, mana: float = 100.0,
                    merc: float = 100.0) -> bool:
        """Read a town portal and step through it when _tp_reason says so
        (mana, merc dead, life -- in that order). True when the character
        got to town (the tick ends); False leaves the other rules to run --
        the Save & Exit chicken stays armed below chicken_hp_pct."""
        escape = getattr(self, "tp_escape", None)
        if not callable(escape):
            return False
        cfg = self.cfg.survival
        if hp < cfg.chicken_hp_pct:
            return False                 # the exit chicken's job
        reason = self._tp_reason(hp, mana, merc)
        if reason is None:
            return False
        last = getattr(self, "_last_tp_chicken", 0.0)
        if now - last < self.TP_CHICKEN_EVERY:
            return False
        if self._safe_in_town(fresh=True):
            return False
        self._last_tp_chicken = now
        logger.warning("TP CHICKEN: %s -- town portal out%s", reason,
                       self._age())
        logger.warning("TP CHICKEN: %s", self.hp_trace_text())
        abort = self._tp_abort_check(time.monotonic())
        try:
            ok = bool(self._call_escape(escape, abort))
        except Exception as exc:
            logger.error("TP CHICKEN failed: %s", exc)
            ok = False
        if ok:
            logger.warning("TP CHICKEN: in town -- the game, the merc and the "
                           "portal back are kept")
        else:
            logger.warning("TP CHICKEN: no way out by portal -- the exit "
                           "chicken stays armed at %.0f%%", cfg.chicken_hp_pct)
        return ok

    # The escape runs on this thread, so nothing else is watched while it
    # runs. 2026-11-26 18:21 at Duriel: he charged onto the portal, the
    # clicks hit him, then the tome fallback tried to open the inventory --
    # about 7 s with no potion and no Save & Exit, and the character died.
    TP_ESCAPE_BUDGET = 6.0        # s before the escape gives up

    def _tp_abort_check(self, start: float) -> Callable[[], Optional[str]]:
        """A check the escape calls between its steps: a reason to stop
        (life under the exit chicken, dead, out of time) or None. While it
        runs it also drinks a healing potion when life calls for one."""
        cfg = self.cfg.survival

        def abort() -> Optional[str]:
            if time.monotonic() - start > self.TP_ESCAPE_BUDGET:
                return f"no town after {self.TP_ESCAPE_BUDGET:.0f} s"
            dead = getattr(self, "is_player_dead", None)
            try:
                if callable(dead) and dead():
                    return "the character died"
            except Exception:
                pass
            try:
                hp = float(self.telemetry.read_hp())
            except Exception:
                return None
            if hp <= 0.5:
                return None              # unknown or loading: no verdict
            if hp < cfg.chicken_hp_pct:
                return (f"HP {hp:.1f}% < {cfg.chicken_hp_pct:.0f}% -- the "
                        "exit chicken takes over")
            try:
                now = time.monotonic()
                if hp < cfg.heal_hp_pct and \
                        now - self._last_pot["heal"] > cfg.heal_cooldown_sec \
                        and self._drink("heal"):
                    self._last_pot["heal"] = now
                    logger.info("HP %.1f%% -> healing potion (during the TP "
                                "chicken)", hp)
            except Exception:
                pass
            return None
        return abort

    @staticmethod
    def _call_escape(escape: Callable, abort: Callable) -> bool:
        """escape(abort=...) when it takes the check, else escape()."""
        import inspect
        try:
            params = inspect.signature(escape).parameters
        except (TypeError, ValueError):
            params = {}
        if "abort" in params or any(
                p.kind == p.VAR_KEYWORD for p in params.values()):
            return escape(abort=abort)
        return escape()

    def _note_hp(self, now: float, hp: float) -> None:
        """Keep the last HP_TRACE_SEC of life readings. Both deaths on
        2026-12-14 lost a third or more of life within one second, and the
        log only had the threshold lines -- not how fast it fell."""
        trace = self.__dict__.setdefault("_hp_trace", [])
        if hp is None or hp < 0:
            return
        if not trace or abs(trace[-1][1] - hp) >= 0.05:
            trace.append((now, float(hp)))
        while trace and now - trace[0][0] > self.HP_TRACE_SEC:
            trace.pop(0)

    def hp_trace_text(self, now: Optional[float] = None) -> str:
        """'HP over the last 2.0 s: 71.2 (-1.8 s) 52.0 (-0.6 s) ...', each
        change of life with how long ago it was read (newest last)."""
        trace = list(self.__dict__.get("_hp_trace", []))
        if not trace:
            return "no life readings kept"
        now = time.monotonic() if now is None else now
        pts = trace[-12:]
        return "HP over the last %.1f s: %s" % (
            self.HP_TRACE_SEC, " ".join("%.1f (-%.2f s)" % (hp, now - t)
                                         for t, hp in pts))

    def trigger_chicken(self, reason: str) -> None:
        self.state.chicken_count += 1
        logger.critical("CHICKEN (%s)", reason)
        logger.warning("CHICKEN: %s", self.hp_trace_text())
        self.input.begin_emergency()
        succeeded = self.input.emergency_save_and_exit(
            verify=self.verify_out_of_game,
            attempts=self.cfg.survival.chicken_verify_attempts,
            menu_visible=self.menu_is_visible)

        if succeeded:
            self.state.chickened = True
            self.state.in_game = False
            self.paused.set()
            return

        if (callable(self.is_player_dead) and self.is_player_dead()) or (
                self._hp_dark_mana_lit() and not self.menu_is_visible()):
            self.trigger_death("player died during chicken")
            return

        # The exit did NOT happen. Standing down here is the worst possible
        # response: the character is still in the fight, below the chicken
        # threshold, and survival would be switched off. Instead: clear the
        # priority flag, keep drinking, and let the next tick try again.
        self._failed_chickens += 1
        self.input.priority_pending.clear()
        self.input.emergency_abort.clear()
        logger.critical("CHICKEN FAILED (%d in a row) -- staying alive on "
                        "potions and retrying. Check save_exit_x/y.",
                        self._failed_chickens)
        if self._failed_chickens >= 5 and self._screen_orbs_dark() \
                and not self.menu_is_visible():
            logger.warning("CHICKEN: orbs dark and no ESC menu for %d failed "
                           "attempts -- treating as already out of game",
                           self._failed_chickens)
            self.state.chickened = True
            self.state.in_game = False
            self.paused.set()
            return
        if self._failed_chickens >= 3:
            logger.critical("Three failed chickens. The Save & Exit "
                            "coordinates are almost certainly wrong; fix "
                            "them before running unattended.")

    def _hp_dark_mana_lit(self) -> bool:
        """True on the 'YOU HAVE DIED' screen: HP orb is black, Mana orb lit."""
        try:
            if self.capture is None or self.telemetry is None:
                return False
            import numpy as np
            hp_img = self.capture.grab(self.cfg.hp_globe)
            mana_img = self.capture.grab(self.cfg.mana_globe)
            hp_lit = int(np.count_nonzero(self.telemetry.hp_mask(hp_img)))
            mana_lit = int(np.count_nonzero(self.telemetry.mana_mask(mana_img)))
            return hp_lit < 20 and mana_lit >= 20
        except Exception:
            return False

    def _screen_orbs_dark(self) -> bool:
        try:
            if self.capture is None or self.telemetry is None:
                return False
            import numpy as np
            hp_img = self.capture.grab(self.cfg.hp_globe)
            mana_img = self.capture.grab(self.cfg.mana_globe)
            hp_lit = int(np.count_nonzero(self.telemetry.hp_mask(hp_img)))
            mana_lit = int(np.count_nonzero(self.telemetry.mana_mask(mana_img)))
            return hp_lit < 20 and mana_lit < 20
        except Exception:
            return False

    def trigger_death(self, reason: str = "player died") -> None:
        """Recover from the 'YOU HAVE DIED' screen: click Continue to respawn
        in town, then Save & Exit so the rejoin flow starts and collects the
        corpse in town."""
        self.state.death_count += 1
        self.state.dead = True
        logger.critical("DEATH (%s) -- clicking Continue to respawn in town, "
                        "then Save & Exit for rejoin", reason)
        logger.warning("DEATH: %s", self.hp_trace_text())
        self.input.begin_emergency()
        # Allow the Continue click through before locking emergency_abort.
        self.input.clear_emergency()
        k = self.cfg.screen_width / 1920.0
        ensure = getattr(self.input, "ensure_game_focus", None)
        if callable(ensure):
            ensure(int(round(960 * k)), int(round(585 * k)))
        self.input.click(int(round(960 * k)), int(round(585 * k)))
        time.sleep(1.0)
        # Fallback: ESC also dismisses 'PRESS ESC TO CONTINUE' if still dead.
        for _ in range(2):
            if not (callable(self.is_player_dead) and self.is_player_dead()):
                break
            press = getattr(self.input, "press_key",
                            getattr(self.input, "tap", None))
            if callable(press):
                press("esc")
            time.sleep(1.0)
        self.input.begin_emergency()
        succeeded = self.input.emergency_save_and_exit(
            verify=self.verify_out_of_game,
            attempts=max(3, self.cfg.survival.chicken_verify_attempts),
            menu_visible=self.menu_is_visible)
        if succeeded:
            self.state.chickened = True
            self.state.in_game = False
            self.paused.set()
        else:
            self.input.priority_pending.clear()
            self.input.emergency_abort.clear()
            logger.critical("DEATH: Save & Exit after Continue did not confirm")

    # ------------------------------------------------------------------

    MERC_EVERY_SEC = 0.5

    def _age(self) -> str:
        """' (memory reading 4 ms old)' -- how fresh the value acted on was."""
        a = self.state.sample_age_ms
        return f" (memory reading {a:.0f} ms old)" if a is not None else ""

    def _sampler(self):
        mem = getattr(self.telemetry, "memory", None)
        return getattr(mem, "sampler", None)

    HP_TRACE_SEC = 2.0     # life kept for the CHICKEN / DEATH lines

    def _sample(self) -> None:
        self.state.hp_pct = self.telemetry.read_hp()
        self.state.mana_pct = self.telemetry.read_mana()
        self._note_hp(time.monotonic(), self.state.hp_pct)
        # The merc bar is a screen read (no memory offsets yet); grabbing
        # the screen every tick slowed the whole loop, and the merc does not
        # need 50 checks a second.
        now = time.monotonic()
        if now >= getattr(self, "_merc_next", 0.0):
            self._merc_next = now + self.MERC_EVERY_SEC
            self.state.merc_hp_pct = self.telemetry.read_merc()
        v = self._sampler().latest if self._sampler() is not None else None
        self.state.sample_age_ms = v.age_ms if v is not None else None

        mem_only = bool(
            getattr(self.telemetry, "memory_only", False)
            or getattr(getattr(self.telemetry, "memory", None),
                       "authoritative", False))
        if self.state.merc_hp_pct <= 0.5:
            self._merc_zero_streak += 1
            if not mem_only and self._merc_zero_streak == 1500 \
                    and not self._merc_warned:
                # ~30s of continuous zero at 50Hz
                self._merc_warned = True
                logger.warning(
                    "Mercenary life bar has read 0%% for 30s. Either no merc "
                    "is hired, or merc_hp ROI / hsv_merc_* need calibration. "
                    "Merc feeding is INACTIVE until this reads a value.")
        else:
            self._merc_zero_streak = 0

    # Set by the FSM when memory knows the area: towns have no monsters,
    # so nothing in town is a reason to leave the game.
    in_town: Optional[Callable[[], bool]] = None
    _town_cache = (0.0, False)

    def _safe_in_town(self, fresh: bool = False) -> bool:
        if self.in_town is None:
            return False
        now = time.monotonic()
        at, val = self._town_cache
        if fresh or now - at > 0.5:
            try:
                val = bool(self.in_town())
            except Exception:
                val = False
            self._town_cache = (now, val)
        return val

    def invalidate_town_cache(self) -> None:
        self._town_cache = (0.0, False)

    OUT_OF_GAME_SEC = 1.0
    _gone_since: Optional[float] = None
    _gone_checked = 0.0

    def out_of_game(self) -> bool:
        """Memory has seen no character for a full second: menu or lobby.

        2026-11-15 13:55:36 the bot sat at the menu after a chicken, read
        the orb there (0.7%) and "chickened" again -- clicking Save & Exit
        on the menu. Without a character there is nothing to protect. One
        missed read is not enough: a real fight keeps its chicken."""
        if self.mem_in_game is None:
            return False
        now = time.monotonic()
        if now - self._gone_checked < 0.25:
            return (self._gone_since is not None
                    and now - self._gone_since >= self.OUT_OF_GAME_SEC)
        self._gone_checked = now
        try:
            present = self.mem_in_game()
        except Exception:
            present = None
        if present is False:
            if self._gone_since is None:
                self._gone_since = now
        else:
            self._gone_since = None
        return (self._gone_since is not None
                and now - self._gone_since >= self.OUT_OF_GAME_SEC)

    def _evaluate(self) -> None:
        if getattr(self.input, "user_control", False):
            self._zero_reads = 0
            return
        # A known transition (waypoint, portal, new-game spawn) announced
        # with suspend_for(): dark orbs and missing units here are loading,
        # not dying. Before this check existed suspend_for() only logged.
        if self.suspended:
            self._zero_reads = 0
            self._dead_reads = 0
            return
        cfg = self.cfg.survival
        now = time.monotonic()
        hp, mana, merc = (self.state.hp_pct, self.state.mana_pct,
                          self.state.merc_hp_pct)
        if self._safe_in_town():
            self._zero_reads = 0
            self._dead_reads = 0
            return
        if callable(self.is_player_dead) and self.is_player_dead():
            self._dead_reads += 1
            if self._dead_reads >= 3:
                self._dead_reads = 0
                self.trigger_death("player unit dead in memory")
                return
            return
        self._dead_reads = 0
        if self.out_of_game():
            self._zero_reads = 0
            return

        if hp < 0.0 or mana < 0.0:
            self._zero_reads = 0
            return

        # --- Zero-read arbitration (legacy screen-only fallback tests) ---
        if self.mem_in_game is None and self.is_player_dead is None and hp <= 0.5:
            self._zero_reads += 1
            whole_hud_dark = mana <= 0.5
            grace = (cfg.zero_read_grace_loading if whole_hud_dark
                     else cfg.zero_read_grace)
            if self._zero_reads < grace:
                return
            self.trigger_chicken(
                f"HP zero for {self._zero_reads} samples "
                f"({'whole HUD dark' if whole_hud_dark else 'mana still visible'})")
            return
        self._zero_reads = 0

        # --- Rule 0: town-portal chicken --------------------------------
        if self._tp_chicken(hp, now, mana=mana, merc=merc):
            return
        if getattr(self, "_last_tp_chicken", None) == now:
            # The escape ran and failed: seconds went by. The readings from
            # the start of the tick are stale (18:21: a potion was drunk on
            # the 42.5% read after the character had died).
            try:
                self._sample()
            except Exception:
                pass
            hp, mana, merc = (self.state.hp_pct, self.state.mana_pct,
                              self.state.merc_hp_pct)
            if callable(self.is_player_dead) and self.is_player_dead():
                return                   # the dead-read count takes it
            if hp < 0.0:
                return

        # --- Rule 1: emergency chicken ---------------------------------
        if hp < cfg.chicken_hp_pct:
            if self._safe_in_town(fresh=True):
                return
            self.trigger_chicken(f"HP {hp:.1f}% < {cfg.chicken_hp_pct}%{self._age()}")
            return

        # --- Rule 2: rejuvenation --------------------------------------
        if hp < cfg.rejuv_hp_pct and (now - self._last_pot["rejuv"]) > cfg.rejuv_cooldown_sec:
            if self._drink("rejuv"):
                logger.warning("HP %.1f%% -> rejuvenation%s", hp, self._age())
                self._last_pot["rejuv"] = now

        # --- Rule 3: healing potion ------------------------------------
        # Deliberately NOT early-returning after rule 2, so mana and merc are
        # still serviced on the same tick.
        if hp < cfg.heal_hp_pct and (now - self._last_pot["heal"]) > cfg.heal_cooldown_sec:
            if self._drink("heal"):
                logger.info("HP %.1f%% -> healing potion%s", hp, self._age())
                self._last_pot["heal"] = now
            elif hp < cfg.rejuv_hp_pct and self.belt_empty("rejuv"):
                if self._safe_in_town(fresh=True):
                    return
                # No healing, no rejuvenation, and life is already low:
                # leaving is strictly better than fighting on and hoping.
                logger.critical("HP %.1f%% with an EMPTY belt -- chickening "
                                "rather than fighting on", hp)
                self.trigger_chicken("belt empty at low life")
                return

        # --- Rule 4: mana potion ---------------------------------------
        prev_mana = self._prev_mana
        self._prev_mana = mana
        mana_rising = (mana > prev_mana + 0.1
                       and (now - self._last_pot["mana"]) < 4.5
                       and mana >= 15.0)
        if (mana < cfg.mana_pot_pct and not mana_rising
                and (now - self._last_pot["mana"]) > cfg.mana_cooldown_sec
                and self._fight_on()):
            if self._drink("mana") or self._drink_blocking_rejuv("mp"):
                logger.info("Mana %.1f%% -> mana potion%s", mana, self._age())
                self._last_pot["mana"] = now

        # --- Rule 5: feed the mercenary --------------------------------
        if (0.5 < merc < cfg.merc_heal_pct
                and (now - self._last_pot["merc"]) > cfg.merc_cooldown_sec):
            # Feeding the merc eats the same potions the player needs, so it
            # only happens while the player is comfortably healthy.
            if hp > cfg.heal_hp_pct and self._drink("heal", with_shift=True):
                logger.info("Merc %.1f%% -> fed", merc)
                self._last_pot["merc"] = now

    def _fight_on(self) -> bool:
        """A monster near enough to need mana for (True when unknown)."""
        fn = self.threats_near
        if not callable(fn):
            return True
        try:
            return bool(fn())
        except Exception:
            return True

    # ------------------------------------------------------------------

    def run(self) -> None:
        self.running.set()
        period = 1.0 / max(1.0, self.cfg.survival.sample_hz)
        logger.info("Survival thread online at %.0f Hz", self.cfg.survival.sample_hz)
        last_t = 0.0
        while self.running.is_set():
            start = time.perf_counter()
            if self.paused.is_set() or self.state.chickened:
                time.sleep(0.1)
                continue
            try:
                self._sample()
                if not self.paused.is_set() and not self.state.chickened:
                    self._evaluate()
            except Exception as exc:
                logger.error("survival loop: %s", exc)
            elapsed = time.perf_counter() - start
            self.state.last_sample_ts = time.time()
            self.state.sample_rate_hz = 1.0 / max(1e-6, elapsed) if elapsed > period else self.cfg.survival.sample_hz
            sampler = self._sampler()
            if sampler is not None and sampler.health.in_game:
                # Event driven: evaluate as soon as the memory loop has a
                # newer reading (every ~10 ms) instead of on a fixed timer.
                v = sampler.wait_newer(last_t, timeout=period)
                if v is not None:
                    last_t = v.t
            else:
                time.sleep(max(0.002, period - elapsed))

    def stop(self) -> None:
        self.running.clear()
