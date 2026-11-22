"""
What the USER does in the game, told apart from what the bot does.

User, 2026-11-15 20:45: "we should also probably code in a way for you to
identify user input vs bot input and log my actions both during bot running
state and bot paused state."

How it tells them apart
-----------------------
Every key and click the bot sends goes through InputController, which
stamps `last_input_at`. This thread polls the mouse buttons and the game's
keys (GetAsyncKeyState, 50 times a second -- no system hook, so it cannot
slow the user's mouse down). A press is the user's when the bot is paused or
stopped, or when the bot sent nothing in the 0.35 s around it.

Only while D2R is the active window: nothing typed anywhere else is seen.

What is written (logs/user_actions.jsonl and "[USER]" lines in the log)
------------------------------------------------------------------------
- the key or button, the bot's state (running / paused / stopped);
- for a click: the cursor, the area, the character's position, and the
  game object / monster / item / entrance under the cursor (from memory),
  with how many pixels above its ground point the click was;
- 1.5 s later: whether that object changed (a chest opened, a stone lit,
  Cain's cage opened), and whether the area changed (a door, a portal).
That is how the bot can learn from the user: which click height opens a
quest object, which tile is the way down.

Read-only, like everything else: it never sends input.
"""

from __future__ import annotations

import json
import math
import os
import threading
import time
from typing import Dict, List, Optional

from .logkit import get_logger

logger = get_logger("user")

VK_NAMES: Dict[int, str] = {0x01: "mouse left", 0x02: "mouse right",
                            0x04: "mouse middle", 0x20: "space",
                            0x1B: "esc", 0x09: "tab", 0x0D: "enter",
                            0x10: "shift", 0x11: "ctrl", 0x12: "alt"}
VK_NAMES.update({0x30 + i: str(i) for i in range(10)})
VK_NAMES.update({0x41 + i: chr(ord("a") + i) for i in range(26)})
VK_NAMES.update({0x70 + i: f"f{i + 1}" for i in range(12)})
MOUSE = {0x01, 0x02, 0x04}
MODIFIER_VK = {0x10, 0x11, 0x12}

BOT_WINDOW = 0.35            # s: a press this close to a bot input is the bot's
FOLLOW_UP = 1.5              # s: then look again at what was clicked
POLL = 0.02


class UserWatch:
    def __init__(self, engine, log_path: Optional[str] = None):
        self.engine = engine
        self.log_path = log_path or os.path.join("logs", "user_actions.jsonl")
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._prev: Dict[int, bool] = {}
        self._pending: List[dict] = []
        self.count = 0

    # ---- life ------------------------------------------------------------
    def start(self) -> bool:
        try:
            import ctypes
            self._user32 = ctypes.windll.user32
        except Exception:
            return False                  # not Windows: nothing to watch
        self._thread = threading.Thread(target=self._run, name="user-watch",
                                        daemon=True)
        self._thread.start()
        logger.info("Watching your own clicks and keys in D2R (logged as "
                    "[USER], file %s)", self.log_path)
        return True

    def stop(self) -> None:
        self._stop.set()

    # ---- polling ---------------------------------------------------------
    def _game_active(self) -> bool:
        try:
            from .input_controller import GAME_TITLES, foreground_title
            t = foreground_title() or ""
            return any(g in t for g in GAME_TITLES)
        except Exception:
            return False

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                if not self._game_active():
                    self._prev.clear()
                    time.sleep(0.2)
                    continue
                for vk in VK_NAMES:
                    down = bool(self._user32.GetAsyncKeyState(vk) & 0x8000)
                    if down and not self._prev.get(vk):
                        self._pressed(vk)
                    self._prev[vk] = down
                self._follow_ups()
            except Exception as exc:
                logger.debug("user watch: %s", exc)
                time.sleep(0.5)
            time.sleep(POLL)

    def bot_state(self) -> str:
        e = self.engine
        try:
            if e._stop_flag.is_set():
                return "stopped"
            if e._pause_flag.is_set():
                return "paused"
            name = getattr(getattr(e, "state", None), "name", "")
            return "stopped" if name in ("IDLE", "STOPPED") else "running"
        except Exception:
            return "?"

    def is_users(self, now: float, state: str) -> bool:
        """A press while the bot runs is the bot's when it sent input in
        the last BOT_WINDOW seconds."""
        if state != "running":
            return True
        last = getattr(getattr(self.engine, "input", None),
                       "last_input_at", 0.0) or 0.0
        return now - last > BOT_WINDOW

    def _pressed(self, vk: int) -> None:
        now = time.monotonic()
        state = self.bot_state()
        if not self.is_users(now, state):
            return
        if vk in MODIFIER_VK and state == "running":
            return                        # the bot's own shift/ctrl/alt taps
        rec = {"t": time.strftime("%Y-%m-%d %H:%M:%S"), "who": "user",
               "bot": state, "input": VK_NAMES.get(vk, hex(vk))}
        rec.update(self._context(vk in MOUSE))
        self._write(rec)
        if vk in MOUSE and rec.get("under"):
            self._pending.append({"due": now + FOLLOW_UP, "rec": rec})

    # ---- what was under the cursor ---------------------------------------
    def _cursor(self):
        import ctypes
        from ctypes import wintypes
        pt = wintypes.POINT()
        self._user32.GetCursorPos(ctypes.byref(pt))
        return pt.x, pt.y

    def _context(self, mouse: bool) -> dict:
        out: dict = {}
        r = getattr(self.engine, "d2r", None)
        nav = getattr(self.engine, "mem_nav", None)
        try:
            if nav is not None:
                a = nav.maps.area()
                from .memory.d2r_map import level_name
                out["area"] = [a, level_name(a)]
        except Exception:
            pass
        if r is None:
            if mouse:
                try:
                    out["screen"] = list(self._cursor())
                except Exception:
                    pass
            return out
        try:
            p = r.player()
        except Exception:
            p = None
        if p is not None:
            out["player"] = [round(p.x, 1), round(p.y, 1)]
        if not mouse:
            return out
        try:
            cx, cy = self._cursor()
        except Exception:
            return out
        out["screen"] = [cx, cy]
        if p is None:
            return out
        best = None
        try:
            from .memory.d2r import (UNIT_ITEM, UNIT_MONSTER, UNIT_OBJECT,
                                     UNIT_TILE)
            units = r.units((UNIT_OBJECT, UNIT_MONSTER, UNIT_ITEM, UNIT_TILE),
                            with_stats=False)
        except Exception:
            units = []
        for u in units:
            sx, sy = r.world_to_screen(u.x, u.y, p.x, p.y)
            dx, up = cx - sx, sy - cy          # up: px above the ground point
            if abs(dx) > 70 or not -40 <= up <= 170:
                continue
            score = math.hypot(dx, max(0.0, up - 40) * 0.5 + max(0, -up))
            if best is None or score < best[0]:
                best = (score, u, dx, up)
        if best is not None:
            _, u, dx, up = best
            out["under"] = {"type": u.type, "cls": u.cls, "id": u.id,
                            "mode": u.mode, "name": _unit_name(u),
                            "x": round(u.x, 1), "y": round(u.y, 1),
                            "px_right": int(dx), "px_above_ground": int(up)}
        return out

    def _follow_ups(self) -> None:
        if not self._pending:
            return
        now = time.monotonic()
        due = [x for x in self._pending if x["due"] <= now]
        if not due:
            return
        self._pending = [x for x in self._pending if x["due"] > now]
        r = getattr(self.engine, "d2r", None)
        nav = getattr(self.engine, "mem_nav", None)
        for x in due:
            rec = x["rec"]
            under = rec["under"]
            follow = {"t": time.strftime("%Y-%m-%d %H:%M:%S"),
                      "who": "user", "follow_up_of": rec["t"],
                      "clicked": under}
            try:
                a = nav.maps.area() if nav is not None else None
                if rec.get("area") and a != rec["area"][0]:
                    from .memory.d2r_map import level_name
                    follow["area_now"] = [a, level_name(a)]
            except Exception:
                pass
            try:
                now_mode = None
                for u in r.units((under["type"],), with_stats=False):
                    if u.id == under["id"]:
                        now_mode = u.mode
                        break
                follow["mode_now"] = now_mode
                follow["changed"] = now_mode != under["mode"]
            except Exception:
                pass
            if follow.get("changed") or follow.get("area_now"):
                self._write(follow)
                if follow.get("area_now"):
                    mark = getattr(self.engine, "mark_user_contradiction",
                                   None)
                    if callable(mark):
                        mark(f"area changed to {follow['area_now'][1]}")

    # ---- output ----------------------------------------------------------
    def _write(self, rec: dict) -> None:
        self.count += 1
        try:
            os.makedirs(os.path.dirname(self.log_path) or ".", exist_ok=True)
            with open(self.log_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec) + "\n")
        except OSError:
            pass
        logger.info("[USER] %s", describe(rec))


def _unit_name(u) -> str:
    try:
        if u.type == 2:
            from .memory.d2r_objects import OBJECTS
            k = OBJECTS.get(u.cls)
            return k[1] if k else f"object {u.cls}"
        if u.type == 4:
            from .memory.d2r_items import item_info
            return f"item {item_info(u.cls).code}"
        if u.type == 5:
            return f"entrance tile {u.cls}"
        return f"monster {u.cls}"
    except Exception:
        return "?"


def describe(rec: dict) -> str:
    if "follow_up_of" in rec:
        c = rec.get("clicked", {})
        bits = []
        if rec.get("changed"):
            bits.append(f"{c.get('name')} changed mode {c.get('mode')} -> "
                        f"{rec.get('mode_now')}")
        if rec.get("area_now"):
            bits.append(f"now in {rec['area_now'][1]}")
        return f"after your click on {c.get('name')} " \
            f"(+{c.get('px_above_ground')}px): " + "; ".join(bits)
    s = f"{rec.get('input')} (bot {rec.get('bot')})"
    if rec.get("area"):
        s += f" in {rec['area'][1]}"
    u = rec.get("under")
    if u:
        s += (f" on {u['name']} (class {u['cls']}, mode {u['mode']}) "
              f"+{u['px_above_ground']}px above its ground point")
    elif rec.get("screen"):
        s += f" at {rec['screen'][0]},{rec['screen'][1]}"
    return s
