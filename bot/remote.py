"""
Remote troubleshooting channel: lets Claude look at the bot without you
relaying screenshots and logs.

How it works
------------
The app watches   <app folder>/remote/inbox/   for *.json requests:

    {"id": "abc123", "cmd": "status", "args": {}}

It runs the request if -- and only if -- `cmd` is one of the commands in
COMMANDS below, writes the answer to   remote/outbox/<id>.json   (plus any
images next to it), and moves the request to remote/done/.  Every two seconds
it also rewrites   remote/heartbeat.json   so the other side can tell the app
is alive and what it is doing.

What it can NOT do, by design
-----------------------------
* It cannot start the bot or send any input to the game.  Troubleshooting
  only.  'pause' and 'stop' are allowed because stopping is always safe.
* It cannot write game memory.  Memory commands go through the same
  read-only handle as the rest of the bot (no PROCESS_VM_WRITE is ever
  requested) and refuse an online session.
* It cannot run code.  There is no eval, exec, shell or import-by-name; a
  request is a command name plus typed arguments, nothing more.

Anything able to drop a file in this folder could already replace the exe
sitting next to it, so the channel adds no capability an attacker with that
access does not already have -- and it can be switched off with
`remote_channel = false` in the profile.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import threading
import time
import traceback
import uuid
from typing import Callable, Dict, List

from .logkit import get_logger

logger = get_logger("remote")

MAX_READ = 16384
MAX_HITS = 500
SCAN_SECONDS = 90.0


_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")


def _safe_id(value) -> str:
    """A request id safe to use as a file name in outbox/. The id ends up in
    paths like outbox/<id>.json and outbox/<id>.png; "..\\..\\x" would write
    outside the folder (and the app runs elevated). Anything that is not
    1-64 of [A-Za-z0-9_-] is replaced by a generated id."""
    text = str(value) if value is not None else ""
    if _ID_RE.fullmatch(text):
        return text
    return "req-" + uuid.uuid4().hex[:12]


def _int(value, name: str) -> int:
    if isinstance(value, bool):
        raise ValueError(f"{name} must be a number")
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        return int(value, 0)
    raise ValueError(f"{name} must be an int or a '0x..' string")


class RemoteChannel(threading.Thread):
    def __init__(self, engine, root: str, poll_sec: float = 0.5):
        super().__init__(daemon=True, name="remote-channel")
        self.engine = engine
        self.root = root
        self.inbox = os.path.join(root, "inbox")
        self.outbox = os.path.join(root, "outbox")
        self.done = os.path.join(root, "done")
        for d in (self.inbox, self.outbox, self.done):
            os.makedirs(d, exist_ok=True)
        self.poll_sec = poll_sec
        self._halt = threading.Event()
        self._mem = None                     # ProcessHandle, lazily attached
        self.last_command = ""
        self.commands: Dict[str, Callable[[dict, str], dict]] = {
            "ping": self.c_ping,
            "stacks": self.c_stacks,
            "help": self.c_help,
            "status": self.c_status,
            "diagnose": self.c_diagnose,
            "screenshot": self.c_screenshot,
            "probe": self.c_probe,
            "runewords": self.c_runewords,
            "log_tail": self.c_log_tail,
            "config_get": self.c_config_get,
            "pause": self.c_pause,
            "stop": self.c_stop,
            "mem_attach": self.c_mem_attach,
            "mem_modules": self.c_mem_modules,
            "mem_regions": self.c_mem_regions,
            "mem_read": self.c_mem_read,
            "mem_chain": self.c_mem_chain,
            "mem_pattern": self.c_mem_pattern,
            "mem_find_value": self.c_mem_find_value,
            "mem_find_pointer_to": self.c_mem_find_pointer_to,
            "mem_scan_bytes": self.c_mem_scan_bytes,
            "mem_fields": self.c_mem_fields,
            "mem_hash_walk": self.c_mem_hash_walk,
            "mem_snapshot": self.c_mem_snapshot,
            "mem_diff": self.c_mem_diff,
            "units": self.c_units,
            "nav": self.c_nav,
            "items": self.c_items,
            "health": self.c_health,
            "vitals_trace": self.c_vitals_trace,
            "inventory": self.c_inventory,
            "vendor": self.c_vendor,
            "town_plan": self.c_town_plan,
            "panels": self.c_panels,
            "objects": self.c_objects,
            "pool": self.c_pool,
            "skills": self.c_skills,
            "belt": self.c_belt,
            "character": self.c_character,
            "alerts": self.c_alerts,
            "merc": self.c_merc,
            "stash_tabs": self.c_stash_tabs,
            "objective": self.c_objective,
        }
        self._snapshots: Dict[str, tuple] = {}

    # ------------------------------------------------------------------
    # Loop
    # ------------------------------------------------------------------

    def stop(self) -> None:
        self._halt.set()

    def run(self) -> None:
        logger.info("Remote troubleshooting channel listening on %s",
                    self.inbox)
        last_beat = 0.0
        while not self._halt.is_set():
            now = time.time()
            if now - last_beat >= 2.0:
                self._heartbeat()
                last_beat = now
            try:
                names = sorted(n for n in os.listdir(self.inbox)
                               if n.endswith(".json"))
            except OSError:
                names = []
            for name in names:
                self._handle_file(os.path.join(self.inbox, name))
            self._halt.wait(self.poll_sec)

    def _heartbeat(self) -> None:
        e = self.engine
        beat = {
            "time": time.strftime("%Y-%m-%d %H:%M:%S"),
            "epoch": time.time(),
            "state": getattr(getattr(e, "state", None), "name", "?"),
            "dry_run": bool(getattr(e.cfg, "dry_run", True)),
            "memory_attached": self._mem is not None,
            "last_command": self.last_command,
            "calibration_armed": bool(getattr(e, "corner_job", None)),
        }
        self._write_json(os.path.join(self.root, "heartbeat.json"), beat)

    def _handle_file(self, path: str) -> None:
        req_id = os.path.splitext(os.path.basename(path))[0]
        try:
            with open(path, "r", encoding="utf-8") as fh:
                request = json.load(fh)
        except (OSError, ValueError) as exc:
            # A half-written file: try again next poll, unless it is old.
            try:
                if time.time() - os.path.getmtime(path) < 5.0:
                    return
            except OSError:
                return
            request = {"cmd": "?", "_parse_error": str(exc)}
        req_id = _safe_id(request.get("id") or req_id)
        cmd = str(request.get("cmd", ""))
        args = request.get("args") or {}
        started = time.time()
        if "_parse_error" in request:
            result = {"ok": False, "error": "bad json: " +
                      request["_parse_error"]}
        elif cmd not in self.commands:
            result = {"ok": False, "error": f"unknown command '{cmd}'",
                      "commands": sorted(self.commands)}
        elif not isinstance(args, dict):
            result = {"ok": False, "error": "args must be an object"}
        else:
            self.last_command = cmd
            logger.info("[REMOTE] %s %s", cmd,
                        json.dumps(args)[:200] if args else "")
            try:
                result = {"ok": True, **self.commands[cmd](args, req_id)}
            except Exception as exc:
                result = {"ok": False, "error": str(exc),
                          "trace": traceback.format_exc(limit=6)}
        result.update(id=req_id, cmd=cmd,
                      seconds=round(time.time() - started, 3),
                      finished_at=time.strftime("%Y-%m-%d %H:%M:%S"))
        self._write_json(os.path.join(self.outbox, f"{req_id}.json"), result)
        try:
            shutil.move(path, os.path.join(self.done, os.path.basename(path)))
        except OSError:
            try:
                os.remove(path)
            except OSError:
                pass
        self._prune(self.done, 200)
        self._prune(self.outbox, 400)

    @staticmethod
    def _write_json(path: str, data: dict) -> None:
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=1, default=str)
        os.replace(tmp, path)

    @staticmethod
    def _prune(directory: str, keep: int) -> None:
        try:
            entries = sorted(
                (os.path.join(directory, n) for n in os.listdir(directory)),
                key=os.path.getmtime)
        except OSError:
            return
        for old in entries[:-keep]:
            try:
                os.remove(old)
            except OSError:
                pass

    # ------------------------------------------------------------------
    # General commands
    # ------------------------------------------------------------------

    def c_ping(self, args, rid):
        return {"pong": True}

    def c_stacks(self, args, rid):
        """Where every thread of the app is in the code right now (file,
        line, function) -- to find a stall that logs nothing (2026-11-24/26:
        the bot froze in Tal Rasha's tombs without a line). Read only."""
        import sys
        import threading
        names = {t.ident: t.name for t in threading.enumerate()}
        out = {}
        for ident, frame in sys._current_frames().items():
            stack = traceback.extract_stack(frame)[-14:]
            out[names.get(ident, str(ident))] = [
                f"{os.path.basename(f.filename)}:{f.lineno} {f.name}"
                for f in stack]
        return {"threads": out}

    def c_help(self, args, rid):
        return {"commands": {k: (v.__doc__ or "").strip()
                             for k, v in sorted(self.commands.items())}}

    def c_status(self, args, rid):
        """Engine state, vitals, telemetry/targeting sources, calibration."""
        e = self.engine
        d = e.state_data
        out = {
            "state": e.state.name,
            "dry_run": e.cfg.dry_run,
            "screen": [e.cfg.screen_width, e.cfg.screen_height],
            "vitals": {"hp": d.hp_pct, "mana": d.mana_pct,
                       "merc": d.merc_hp_pct},
            "character_level": e.cfg.character_level,
            "calibrated_regions": list(e.cfg.calibrated_regions),
            "globes_full_px": [e.cfg.hp_globe_full_pixels,
                               e.cfg.mana_globe_full_pixels],
        }
        for key, fn in (("telemetry", "memory_status"),
                        ("targeting", "targeting_status")):
            f = getattr(e, fn, None)
            if callable(f):
                try:
                    out[key] = f()
                except Exception as exc:
                    out[key] = f"error: {exc}"
        return out

    def c_diagnose(self, args, rid):
        """Write the full diagnostics bundle now; returns its folder."""
        from .diagnostics import write_bundle
        return {"path": write_bundle(self.engine, "remote")}

    def c_screenshot(self, args, rid):
        """Full screen (or args.region = a region name) to outbox/<id>.png."""
        import cv2
        from .config import ROI
        cfg = self.engine.cfg
        region = args.get("region")
        if region:
            roi = getattr(cfg, str(region), None)
            if not isinstance(roi, ROI):
                raise ValueError(f"no region named {region!r}")
        else:
            roi = ROI(0, 0, cfg.screen_width, cfg.screen_height)
        img = self.engine.capture.grab(roi)
        path = os.path.join(self.outbox, f"{rid}.png")
        cv2.imwrite(path, img)
        return {"image": path, "roi": roi.__dict__}

    def c_probe(self, args, rid):
        """Pixel colour + telemetry at args.x,args.y (no cursor needed)."""
        x, y = _int(args["x"], "x"), _int(args["y"], "y")
        info = dict(self.engine.telemetry_reader.probe_pixel(x, y))
        info["grid"] = self.engine.nav.screen_to_grid(x, y)
        return info

    def c_log_tail(self, args, rid):
        """Last args.lines (default 200, max 3000) lines of the bot log."""
        from .logkit import default_log_dir
        n = max(1, min(3000, int(args.get("lines", 200))))
        path = os.path.join(default_log_dir(), "d2r_bot.log")
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            lines = fh.readlines()[-n:]
        return {"path": path, "lines": [l.rstrip("\n") for l in lines]}

    def c_config_get(self, args, rid):
        """Read a config value by dotted path, e.g. survival.chicken_hp_pct."""
        obj = self.engine.cfg
        for part in str(args["path"]).split("."):
            if part.startswith("_"):
                raise ValueError("private attributes are not readable")
            obj = getattr(obj, part)
        if callable(obj):
            raise ValueError("that is a method, not a value")
        return {"value": getattr(obj, "__dict__", obj)}

    def c_pause(self, args, rid):
        """Pause the bot (safe at any time)."""
        if self.engine.is_running and not self.engine.is_paused:
            self.engine.pause()
        return {"state": self.engine.state.name}

    def c_stop(self, args, rid):
        """Stop the bot and release all input (safe at any time)."""
        self.engine.stop()
        return {"state": self.engine.state.name}

    # ------------------------------------------------------------------
    # Memory commands (read-only)
    # ------------------------------------------------------------------

    def _proc(self):
        if self._mem is not None and self._mem.alive:
            return self._mem
        raise RuntimeError("not attached -- send mem_attach first")

    def c_mem_attach(self, args, rid):
        """Attach read-only to D2R. Reports pid, module, build and network."""
        from .memory.process import (ProcessHandle, find_processes,
                                     remote_connections)
        from .memory.offsets import game_build_id
        procs = find_processes(("D2R.exe",))
        if not procs:
            raise RuntimeError("D2R.exe is not running")
        pid, name = procs[0]
        try:
            conns = remote_connections(pid)
        except Exception as exc:
            conns = [f"unavailable: {exc}"]
        # Online-session guard. The remote ports are reported either way, so
        # the rule can be tuned against what an offline session really does.
        if conns and not args.get("i_confirm_offline", False):
            return {"attached": False, "pid": pid, "connections": conns,
                    "refused": "the game has external connections; if this "
                               "is an OFFLINE character, resend with "
                               "args.i_confirm_offline=true"}
        if self._mem is not None:
            try:
                self._mem.close()
            except Exception:
                pass
        self._mem = ProcessHandle(pid, name)
        mod = self._mem.main_module
        try:
            build = game_build_id(mod.path, mod.size)
        except Exception as exc:
            build = f"unavailable: {exc}"
        return {"attached": True, "pid": pid, "connections": conns,
                "module": {"name": mod.name, "base": hex(mod.base),
                           "size": hex(mod.size)},
                "build": build}

    def c_mem_modules(self, args, rid):
        """Loaded modules (name, base, size)."""
        mods = self._proc().modules(refresh=True)
        return {"modules": [{"name": m.name, "base": hex(m.base),
                             "size": hex(m.size)}
                            for m in sorted(mods.values(),
                                            key=lambda m: m.base)][:200]}

    def c_mem_regions(self, args, rid):
        """Summary of committed regions (args.writable_only, default true)."""
        regs = self._proc().regions(
            writable_only=bool(args.get("writable_only", True)))
        total = sum(r.size for r in regs)
        biggest = sorted(regs, key=lambda r: -r.size)[:20]
        return {"count": len(regs), "total_mb": round(total / 2**20, 1),
                "largest": [{"base": hex(r.base), "size": hex(r.size),
                             "protect": hex(r.protect)} for r in biggest]}

    def c_mem_read(self, args, rid):
        """Read args.size (<=16384) bytes at args.addr; hex + u64/u32 views."""
        addr = _int(args["addr"], "addr")
        size = max(1, min(MAX_READ, _int(args.get("size", 256), "size")))
        data = self._proc().read(addr, size)
        lines = []
        for off in range(0, len(data), 16):
            chunk = data[off:off + 16]
            lines.append(f"{addr + off:012X}  {chunk.hex(' ')}")
        out = {"addr": hex(addr), "size": len(data), "hex": lines}
        view = args.get("view", "")
        if view in ("u64", "u32", "u16", "f32"):
            import struct
            fmt, width = {"u64": ("<Q", 8), "u32": ("<I", 4),
                          "u16": ("<H", 2), "f32": ("<f", 4)}[view]
            vals = [struct.unpack_from(fmt, data, o)[0]
                    for o in range(0, len(data) - width + 1, width)]
            out[view] = [(hex(v) if view != "f32" else round(v, 4))
                         for v in vals]
        return out

    def c_mem_chain(self, args, rid):
        """Follow args.base (+module if args.module_relative) through offsets."""
        h = self._proc()
        base = _int(args["base"], "base")
        if args.get("module_relative"):
            base += h.main_module.base
        offsets = [_int(o, "offset") for o in args.get("offsets", [])]
        steps = []
        addr = base
        for o in offsets:
            ptr = h.pointer(addr)
            steps.append({"at": hex(addr), "ptr": hex(ptr) if ptr else None})
            if not ptr:
                return {"steps": steps, "result": None}
            addr = ptr + o
        return {"steps": steps, "result": hex(addr)}

    def c_mem_pattern(self, args, rid):
        """Byte signature ('48 8B ?? ??') in the main module; max 50 hits."""
        from .memory.process import Region
        from .memory.scanner import pattern_scan
        h = self._proc()
        mod = h.main_module
        hits = pattern_scan(h, str(args["pattern"]),
                            regions=[Region(mod.base, mod.size, 0, 0)],
                            limit=max(1, min(50, int(args.get("max", 10)))))
        return {"module_base": hex(mod.base),
                "hits": [{"addr": hex(a), "rva": hex(a - mod.base)}
                         for a in hits]}

    def _scan(self, matcher, width: int, args) -> dict:
        import numpy as np
        h = self._proc()
        limit = max(1, min(MAX_HITS, int(args.get("max", 100))))
        regions = h.regions(writable_only=bool(args.get("writable_only",
                                                        True)))
        dtype = {1: np.uint8, 2: np.uint16, 4: np.uint32, 8: np.uint64}[width]
        hits: List[int] = []
        deadline = time.time() + SCAN_SECONDS
        scanned = 0
        timed_out = False
        for r in regions:
            if time.time() > deadline:
                timed_out = True
                break
            off = 0
            while off < r.size and len(hits) < limit:
                size = min(1 << 22, r.size - off)
                data = h.read_or_none(r.base + off, size)
                off += size
                if not data:
                    continue
                scanned += len(data)
                usable = len(data) - len(data) % width
                arr = np.frombuffer(data[:usable], dtype=dtype)
                for idx in np.nonzero(matcher(arr))[0][:limit - len(hits)]:
                    hits.append(r.base + off - size + int(idx) * width)
            if len(hits) >= limit:
                break
        return {"hits": [hex(a) for a in hits], "count": len(hits),
                "capped": len(hits) >= limit, "timed_out": timed_out,
                "scanned_mb": round(scanned / 2**20, 1)}

    def c_mem_find_value(self, args, rid):
        """Aligned scan for args.value (args.width 1/2/4/8, default 4)."""
        if self.engine.is_running and not self.engine.is_paused:
            raise RuntimeError("pause the bot first; a full scan is heavy")
        width = int(args.get("width", 4))
        if width not in (1, 2, 4, 8):
            raise ValueError("width must be 1, 2, 4 or 8")
        # Negative numbers are matched as their two's-complement pattern.
        value = _int(args["value"], "value") & ((1 << (8 * width)) - 1)
        return self._scan(lambda a: a == value, width, args)

    def c_mem_find_pointer_to(self, args, rid):
        """Aligned 8-byte scan for pointers into [args.addr, addr+args.span)."""
        if self.engine.is_running and not self.engine.is_paused:
            raise RuntimeError("pause the bot first; a full scan is heavy")
        lo = _int(args["addr"], "addr")
        hi = lo + max(1, _int(args.get("span", 1), "span"))
        return self._scan(lambda a: (a >= lo) & (a < hi), 8, args)

    # ------------------------------------------------------------------
    # Struct exploration (read-only). These exist so the unit/stat layout
    # can be mapped from this side without rebuilding the app per step.
    # ------------------------------------------------------------------

    _FIELD_FMT = {"u8": ("<B", 1), "u16": ("<H", 2), "u32": ("<I", 4),
                  "i32": ("<i", 4), "u64": ("<Q", 8), "ptr": ("<Q", 8),
                  "f32": ("<f", 4)}

    def _read_fields(self, h, addr: int, fields: dict) -> dict:
        import struct
        out = {}
        for name, spec in list(fields.items())[:64]:
            off, kind = _int(spec[0], "offset"), str(spec[1])
            at = addr + off
            if kind.startswith("str"):
                n = max(1, min(64, int(kind[3:] or 16)))
                raw = h.read_or_none(at, n) or b""
                out[name] = raw.split(b"\0", 1)[0].decode("latin-1")
                continue
            if kind not in self._FIELD_FMT:
                raise ValueError(f"unknown field type {kind}")
            fmt, width = self._FIELD_FMT[kind]
            raw = h.read_or_none(at, width)
            if raw is None or len(raw) < width:
                out[name] = None
                continue
            val = struct.unpack(fmt, raw)[0]
            out[name] = hex(val) if kind in ("ptr", "u64") else (
                round(val, 4) if kind == "f32" else val)
        return out

    def c_mem_fields(self, args, rid):
        """Named fields at args.addr: {"fields": {"type": [0, "u32"], ...}}.
        Types u8 u16 u32 i32 u64 ptr f32 strN. args.follow = [offset, ...]
        dereferences first (like mem_chain)."""
        h = self._proc()
        addr = _int(args["addr"], "addr")
        if args.get("module_relative"):
            addr += h.main_module.base
        for off in args.get("follow", []):
            ptr = h.pointer(addr)
            if not ptr:
                return {"addr": None, "error": f"null pointer at {hex(addr)}"}
            addr = ptr + _int(off, "follow")
        return {"addr": hex(addr),
                "fields": self._read_fields(h, addr, args.get("fields", {}))}

    def c_mem_hash_walk(self, args, rid):
        """Walk a pointer table of linked lists (D2R's unit hash table).
        args: table (addr), module_relative, buckets (128), next_offset,
        fields {...} read per node, max (<=500)."""
        h = self._proc()
        table = _int(args["table"], "table")
        if args.get("module_relative"):
            table += h.main_module.base
        buckets = max(1, min(1024, int(args.get("buckets", 128))))
        next_off = _int(args["next_offset"], "next_offset")
        limit = max(1, min(MAX_HITS, int(args.get("max", 200))))
        fields = args.get("fields", {})
        raw = h.read(table, buckets * 8)
        import struct
        heads = struct.unpack(f"<{len(raw) // 8}Q", raw[:len(raw) // 8 * 8])
        nodes = []
        seen = set()
        for b, head in enumerate(heads):
            node = head
            depth = 0
            while node and node not in seen and len(nodes) < limit \
                    and depth < 64:
                seen.add(node)
                nodes.append({"bucket": b, "addr": hex(node),
                              **self._read_fields(h, node, fields)})
                node = h.pointer(node + next_off) or 0
                depth += 1
        return {"table": hex(table), "nodes": nodes, "count": len(nodes),
                "nonempty_buckets": sum(1 for x in heads if x)}

    def c_mem_scan_bytes(self, args, rid):
        """Byte pattern with ?? wildcards over WRITABLE memory (heap).
        A targeted scan (args.near, span <= 256 MB) is allowed while the bot
        runs; a full scan needs the bot paused."""
        targeted = (args.get("near") and
                    _int(args.get("span", "0x4000000"), "span") <= 0x10000000)
        if self.engine.is_running and not self.engine.is_paused \
                and not targeted:
            raise RuntimeError("pause the bot first; a full scan is heavy")
        from .memory.scanner import pattern_scan
        h = self._proc()
        regions = h.regions(writable_only=True)
        if args.get("near"):
            # Only regions within +-span of an address (cheap targeted scan)
            near = _int(args["near"], "near")
            span = _int(args.get("span", "0x4000000"), "span")
            regions = [r for r in regions
                       if r.end > near - span and r.base < near + span]
        hits = pattern_scan(h, str(args["pattern"]), regions=regions,
                            limit=max(1, min(MAX_HITS,
                                             int(args.get("max", 50)))))
        return {"hits": [hex(a) for a in hits], "count": len(hits),
                "regions": len(regions)}

    def c_mem_snapshot(self, args, rid):
        """Remember args.size bytes at args.addr under args.name (for diff)."""
        h = self._proc()
        addr = _int(args["addr"], "addr")
        size = max(1, min(65536, _int(args.get("size", 4096), "size")))
        self._snapshots[str(args.get("name", "default"))] = (
            addr, h.read(addr, size), time.time())
        if len(self._snapshots) > 32:
            self._snapshots.pop(next(iter(self._snapshots)))
        return {"addr": hex(addr), "size": size}

    def c_mem_diff(self, args, rid):
        """Which 4-byte words changed since mem_snapshot args.name."""
        import struct
        addr, before, when = self._snapshots[str(args.get("name",
                                                          "default"))]
        after = self._proc().read(addr, len(before))
        n = min(len(before), len(after)) // 4
        changes = []
        for i in range(n):
            a = struct.unpack_from("<I", before, i * 4)[0]
            b = struct.unpack_from("<I", after, i * 4)[0]
            if a != b:
                changes.append({"off": hex(i * 4), "before": a, "after": b})
                if len(changes) >= 300:
                    break
        return {"addr": hex(addr), "seconds_since": round(time.time() - when,
                                                          1),
                "changes": changes}

    # ---- items / town (read-only) ------------------------------------
    def _d2r_reader(self):
        from .memory.d2r import D2RReader
        reader = getattr(self.engine, "d2r", None)
        if reader is None:
            h = self._proc()
            reader = D2RReader(h, h.main_module.base,
                               self.engine.cfg.screen_width,
                               self.engine.cfg.screen_height)
        return reader

    def c_inventory(self, args, rid):
        """Everything the character owns, walked from its inventory list,
        with location/slot/page and stats. args.raw: also ItemData bytes."""
        from .memory.d2r_items import Inventory, ID_NEXT
        from .memory.d2r import U_DATA
        reader = self._d2r_reader()
        inv = Inventory.read(reader)
        if inv is None:
            raise RuntimeError("no player")
        items = []
        for it in inv.items:
            d = it.as_dict()
            if args.get("raw"):
                data = reader.src.pointer(it.addr + U_DATA)
                raw = reader.src.read_or_none(data, ID_NEXT + 8) if data else b""
                d["data"] = raw.hex() if raw else None
            items.append(d)
        return {"summary": inv.summary(), "items": items}

    def c_vendor(self, args, rid):
        """Stock of the nearest town NPC (or args.cls): its inventory list,
        with page (tab) and grid cell of every item."""
        import math
        from .memory.d2r import UNIT_MONSTER
        from .memory.d2r_items import items_of
        reader = self._d2r_reader()
        p = reader.player()
        npcs = [u for u in reader.units((UNIT_MONSTER,), with_stats=False)
                if u.cls in (147, 148, 150, 154, 155) or
                u.cls == int(args.get("cls", -1))]
        if args.get("cls") is not None:
            npcs = [u for u in npcs if u.cls == int(args["cls"])]
        if not npcs or p is None:
            raise RuntimeError("no town NPC loaded")
        npc = min(npcs, key=lambda u: math.hypot(u.x - p.x, u.y - p.y))
        from .memory.d2r_items import unit_copies, U_INVENTORY, INV_FIRST
        copies = []
        for addr, side in unit_copies(reader, UNIT_MONSTER, npc.cls):
            inv = reader.src.pointer(addr + U_INVENTORY)
            first = reader.src.pointer(inv + INV_FIRST) if inv else None
            n = len(items_of(reader, addr))
            copies.append({"addr": hex(addr), "side": hex(side),
                           "inv": hex(inv or 0), "first": hex(first or 0),
                           "items": n, "ours": addr == npc.addr})
        from .memory.d2r_items import store_items
        stock = max((items_of(reader, int(c["addr"], 16)) for c in copies),
                    key=len, default=[]) or store_items(reader)
        return {"npc": {"cls": npc.cls, "id": npc.id, "x": npc.x, "y": npc.y},
                "copies": copies,
                "count": len(stock),
                "items": [{"code": s.info.code, "cls": s.cls, "page": s.page,
                           "for_sale": bool(s.flags & 0x2000),
                           "grid": [s.x, s.y], "mode": s.mode,
                           "quality": s.quality, "size": list(s.size),
                           "stats": {str(k): v for k, v in s.stats.items()},
                           "layered": {f"{a}:{b}": v for (a, b), v
                                       in s.layered.items()}}
                          for s in stock]}

    def c_town_plan(self, args, rid):
        """Dry run: what the town trip would do now, and the readiness
        verdict. Clicks nothing."""
        from .memory.d2r_items import Inventory
        from .gear import plan_gear
        from .readiness import assess, plan_supplies
        reader = self._d2r_reader()
        inv = Inventory.read(reader)
        if inv is None:
            raise RuntimeError("no player")
        where = args.get("where", "town")
        town = getattr(self.engine, "mem_town", None)
        prof = town.prof if town is not None else None
        if town is not None and hasattr(town, "plan"):
            inv_t, plan_t, _need = town.plan(where)
            if inv_t is not None:
                inv = inv_t
            if plan_t is not None:
                plan = plan_t
            else:
                plan = plan_gear(inv, prof, where=where)
        else:
            plan = plan_gear(inv, prof, where=where)
        st = getattr(self.engine, "state_data", None)
        from .belt_plan import BeltLayout, BeltView
        layout = (town.layout if town is not None
                  else BeltLayout.from_config(self.engine.cfg))
        ready = assess(inv, prof,
                       hp_pct=getattr(st, "hp_pct", 100.0) or 100.0,
                       columns=layout.kinds,
                       hands_off=bool(getattr(town, "hands_off", None)))
        return {"plan": plan.summary(),
                "decisions": [d.as_dict() for d in plan.all()],
                "supplies": plan_supplies(inv, plan, layout.kinds).as_dict(),
                "belt": BeltView.from_inventory(inv).describe(layout),
                "readiness": ready.as_dict(),
                "inventory": inv.summary()}

    def c_runewords(self, args, rid):
        """Dry run: which runewords the town trip would make now, which
        wait for the wearer (level, strength) and which are short of a
        rune (bot/runewords.py). Reads memory only; clicks nothing."""
        town = getattr(self.engine, "mem_town", None)
        if town is None:
            raise RuntimeError("no town handler")
        plan = town.runeword_plan()
        if plan is None:
            return {"plan": None, "why": "not readable (no game, no stash "
                    "tabs, hands-off character or make_runewords off)"}
        return {"plan": plan.summary(limit=int(args.get("limit", 12))),
                "jobs": [j.as_dict() for j in plan.jobs]}

    def c_objective(self, args, rid):
        """The planner's next objective and the quest progress it uses."""
        e = self.engine
        obj = e._plan_objective() if hasattr(e, "_plan_objective") else None
        cp = getattr(e, "_char_progress", None)
        return {"objective": obj.describe() if obj else None,
                "target_area": getattr(getattr(e, "mem_nav", None),
                                       "target_area", None),
                "progress": cp.__dict__ if cp else None}

    def c_objects(self, args, rid):
        """Objects near the character: class, mode, name and the first 16
        bytes of ObjectData (to check the shrine-type / lock byte live), plus
        what the bot would do with each. Read-only."""
        e = self.engine
        objs = getattr(e, "mem_objects", None)
        if objs is None:
            raise RuntimeError("memory objects routine not created")
        from .memory.d2r_objects import worth_it
        radius = float(args.get("radius", 60))
        rows = objs.dump(radius)
        s = objs.situation()
        import time as _t
        for o in objs.objects():
            for r in rows:
                if r["id"] == o.id:
                    r["interact"] = o.interact
                    r["describe"] = o.describe()
                    r["decision"] = list(worth_it(o, s, _t.monotonic()))
        return {"objects": rows, "opened_this_session": objs.opened}

    def c_pool(self, args, rid):
        """What the unit block holds, by (type:class) and side, plus the
        mercenary as the reader finds it. Read-only."""
        r = self._d2r_reader()
        m = r.merc()
        return {"census": r.pool_census(),
                "merc": None if m is None else {
                    "cls": m.cls, "id": m.id, "mode": m.mode,
                    "same_side": m.side == r._side, "dead": m.dead,
                    "life": m.stats.get(6), "maxlife": m.stats.get(7)},
                "merc_pct": (self.engine.telemetry_reader.read_merc()
                             if hasattr(self.engine, "telemetry_reader")
                             else None)}

    def c_skills(self, args, rid):
        """Learned skills, the left/right skill now, and the role plan the
        hotkey binder would apply. Read-only (binding happens in town)."""
        from .skill_keys import NAMES, plan_roles
        r = self._d2r_reader()
        learned = r.skills()
        town = getattr(self.engine, "mem_town", None)
        build = sorted(town.prof.main_skills) if town is not None else ()
        plan = plan_roles(learned or (), build)
        binder = getattr(self.engine, "skill_binder", None)
        return {"learned": sorted(learned) if learned else None,
                "right": r.active_skill(right=True),
                "left": r.active_skill(right=False),
                "plan": {k: [v, NAMES.get(v, v)]
                         for k, v in plan.roles.items()},
                "keys": {k: getattr(self.engine.cfg.keys, k, None)
                         for k in plan.roles},
                "cells": ({NAMES.get(s, s): list(c)
                           for s, c in binder.cells.items()}
                          if binder else None),
                "binder_due": binder.due() if binder else None,
                "nodes": r.skill_nodes() if args.get("raw") else None}

    def c_alerts(self, args, rid):
        """Faults the dashboard shows, newest first, and recent valuable
        finds. Read-only."""
        center = getattr(self.engine, "alerts", None)
        vals = getattr(self.engine, "valuables", None)
        return {"alerts": [a.as_dict() for a in center.snapshot()]
                if center else None,
                "active": len(center.active()) if center else None,
                "valuable_finds": vals.recent(int(args.get("finds", 30)))
                if vals else None}

    def c_stash_tabs(self, args, rid):
        """The Gems / Materials / Runes stash tabs from memory: every slot
        item with its count, the {code: count} the crafting code uses, and
        the stash proxy units they were found in. args.shared: also list the
        items in the shared stash tabs. Read-only."""
        from .memory.d2r_items import (items_of, stash_proxies,
                                       stash_tab_counts, stash_tab_slots)
        r = self._d2r_reader()
        proxies = stash_proxies(r)
        slots = stash_tab_slots(r)
        out = {"counts": stash_tab_counts(r),
               "slots": [{"code": s.code, "count": s.count, "cls": s.item.cls,
                          "id": s.item.id, "addr": hex(s.item.addr)}
                         for s in slots],
               "proxies": [hex(a) for a in proxies]}
        if args.get("shared"):
            slot_addrs = {s.item.addr for s in slots}
            out["shared"] = [it.describe() for a in proxies
                             for it in items_of(r, a)
                             if it.addr not in slot_addrs]
        return out

    def c_merc(self, args, rid):
        """The mercenary from memory: type, level, life, resistances, what it
        wears, and which bag items would be upgrades. Read-only."""
        from .merc import upgrades
        from .memory.d2r_items import Inventory, merc_items
        town = getattr(self.engine, "mem_town", None)
        if town is None:
            raise RuntimeError("memory town not wired (start the bot once)")
        st = town.merc_status()
        r = self._d2r_reader()
        worn = [i for i in merc_items(r) if i.mode == 1]
        inv = Inventory.read(r)
        bag = [i for i in (inv.bag() if inv else [])
               if i.info.category in ("weapon", "armor")]
        u = r.merc()
        return {"status": st.as_dict(), "summary": st.summary(),
                "unit_stats": {str(k): v for k, v in (u.stats if u else {})
                               .items()},
                "items": [i.as_dict() for i in merc_items(r)],
                "upgrades": [up.describe()
                             for up in upgrades(bag, worn, st)],
                "needed": town.merc_needed()}

    def c_character(self, args, rid):
        """Class and build identified from memory (hard points, stats).
        args.fresh=true reads the game again instead of the cached one."""
        from .build_id import identify
        prof = getattr(self.engine, "character", None)
        if prof is None or args.get("fresh"):
            r = self._d2r_reader()
            p = r.player()
            skills = r.skill_info()
            if p is None or skills is None:
                raise RuntimeError("no player / skill list in memory")
            prof = identify(p.cls, int(p.stats.get(12, 0) or 0), skills,
                            dict(p.stats), r.player_name())
        out = prof.as_dict()
        out["summary"] = prof.summary()
        return out

    def c_belt(self, args, rid):
        """The belt from memory, column by column, with the layout. Read-only."""
        from .belt_plan import BeltLayout, BeltView
        from .memory.d2r_items import Inventory
        inv = Inventory.read(self._d2r_reader())
        if inv is None:
            raise RuntimeError("no player")
        layout = BeltLayout.from_config(self.engine.cfg)
        return {"layout": list(layout.kinds),
                "belt": BeltView.from_inventory(inv).describe(layout),
                "bag_potions": inv.potions("bag"), "rows": inv.belt_rows}

    def c_panels(self, args, rid):
        """Which panels the screen check thinks are open (and the NPC menu)."""
        e = self.engine
        town = getattr(e, "mem_town", None)
        if town is None:
            raise RuntimeError("memory town routine not created")
        out = town.panels()
        from .memory.d2r_town import find_menu
        img = town._grab()
        m = find_menu(img) if img is not None else None
        out["menu"] = ({"box": list(m[0]), "lines": list(m[1])}
                       if m else None)
        return out

    def c_health(self, args, rid):
        """Memory health: how fresh/fast the vitals loop is, and what the
        survival thread is acting on right now."""
        e = self.engine
        sampler = getattr(e, "vitals", None)
        out = {"telemetry": e.telemetry_reader.status()}
        if sampler is not None:
            out["vitals_loop"] = sampler.health.summary(sampler.latest)
            out["reads_per_sec_target"] = round(1.0 / sampler.period)
            v = sampler.latest
            if v is not None:
                out["latest"] = {"life": v.life, "max": v.maxlife,
                                 "life_base": v.life_base,
                                 "life_full": v.life_full,
                                 "mana": v.mana, "maxmana": v.maxmana,
                                 "age_ms": round(v.age_ms, 1),
                                 "read_ms": round(v.read_ms, 3)}
        st = e.state_data
        out["survival"] = {"hp_pct": st.hp_pct, "mana_pct": st.mana_pct,
                           "loop_hz": round(st.sample_rate_hz, 1),
                           "reading_age_ms": st.sample_age_ms}
        hy = e.telemetry_reader
        out["guard"] = {"suspect": getattr(hy, "suspect", False),
                        "disagreements": hy.state.disagreements,
                        "guarded_reads": getattr(hy, "guarded_reads", 0),
                        "cross_checks": hy.cross_checks,
                        "demoted": hy.state.demoted}
        return out

    def c_vitals_trace(self, args, rid):
        """Record both in-memory copies of life (and the other unit copy)
        every loop tick for args.seconds (max 15), plus the orb 10x/s.
        Answers: which value moves first when the character is hit?"""
        e = self.engine
        sampler = getattr(e, "vitals", None)
        if sampler is None:
            raise RuntimeError("no vitals loop (memory not attached)")
        secs = max(0.5, min(float(args.get("seconds", 8)), 15.0))
        sampler.start_trace(secs)
        orb = []
        t_end = time.monotonic() + secs + 0.3
        while time.monotonic() < t_end:
            try:
                orb.append([round(time.monotonic(), 4),
                            e.vision_telemetry.read_hp()])
            except Exception:
                pass
            time.sleep(0.1)
        rows = sampler.trace_result() or []
        return {"seconds": secs, "samples": len(rows),
                "other_copy": hex(sampler._trace_other)
                if sampler._trace_other else None,
                "rows": rows, "orb": orb}

    def c_items(self, args, rid):
        """Every item unit on our side: ground position or carried, quality,
        flags, stats, and args.raw bytes of ItemData (for mapping it)."""
        from .memory.d2r import D2RReader, U_DATA, U_PATH, UNIT_ITEM
        from .memory.d2r_loot import MemLoot, default_rule
        import struct
        reader = getattr(self.engine, "d2r", None)
        if reader is None:
            h = self._proc()
            reader = D2RReader(h, h.main_module.base,
                               self.engine.cfg.screen_width,
                               self.engine.cfg.screen_height)
        p = reader.player()
        raw_n = max(0, min(0x200, int(args.get("raw", 0x100))))
        base = reader.block_base()
        block = reader.src.read_or_none(base, 0x1C0 * 1024) if base else None
        out = []
        if block:
            seen = set()
            for i in range(1024):
                off = i * 0x1C0
                t, c, uid, mode = struct.unpack_from("<IIII", block, off)
                side = struct.unpack_from("<Q", block, off + 0x20)[0]
                if t != UNIT_ITEM or side != reader._side or uid in seen:
                    continue
                seen.add(uid)
                addr = base + off
                path = struct.unpack_from("<Q", block, off + U_PATH)[0]
                data = struct.unpack_from("<Q", block, off + U_DATA)[0]
                sp = reader.src.read_or_none(path, 0x18) if path else None
                room = x = y = 0
                if sp and len(sp) >= 0x18:
                    room = struct.unpack_from("<Q", sp, 0)[0]
                    x, y = struct.unpack_from("<II", sp, 0x10)
                rd = reader.src.read_or_none(data, raw_n) if data else b""
                q = struct.unpack_from("<I", rd, 0)[0] if rd and len(rd) >= 4 else None
                fl = struct.unpack_from("<I", rd, 0x18)[0] if rd and len(rd) >= 0x1C else None
                try:
                    stats = reader.stats_of(addr)
                except Exception:
                    stats = {}
                out.append({"slot": i, "addr": hex(addr), "cls": c, "id": uid,
                            "mode": mode, "ground": bool(room), "x": x,
                            "y": y, "quality": q,
                            "flags": hex(fl) if fl is not None else None,
                            "stats": {str(k): v for k, v in stats.items()},
                            "data": rd.hex() if rd else ""})
        return {"player": [p.x, p.y] if p else None, "count": len(out),
                "items": out}

    def c_nav(self, args, rid):
        """Area, level layout and the navigator's last plan; with
        args.image a top-down picture of the loaded collision to outbox."""
        nav = getattr(self.engine, "mem_nav", None)
        if nav is None:
            from .memory.d2r import D2RReader
            from .memory.d2r_nav import MemNavigator
            reader = getattr(self.engine, "d2r", None)
            if reader is None:
                h = self._proc()
                reader = D2RReader(h, h.main_module.base,
                                   self.engine.cfg.screen_width,
                                   self.engine.cfg.screen_height)
            nav = MemNavigator(self.engine.cfg, reader, None)
        out = nav.status()
        out["exits"] = {f"{a}->{b}": [round(x, 1), round(y, 1)]
                        for (a, b), (x, y) in nav.exits.items()}
        # warps: loaded entrance tiles, what they were learned to lead to,
        # and which rooms touch each neighbouring level across a warp
        try:
            out["warp_tiles"] = [{"cls": t.cls, "x": round(t.x, 1),
                                  "y": round(t.y, 1), "mode": t.mode}
                                 for t in nav.r.warps()]
            out["warp_dest"] = {f"{k[0]}:{k[1]}@{k[2]},{k[3]}": v
                                for k, v in nav.warp_dest.items()}
            from .memory.d2r_nav import links_of
            here = nav.area()
            out["warp_rooms"] = {str(t): [[round(c, 1) for c in r.center]
                                          for r in nav.warp_rooms(t)]
                                 for t, k, _src in links_of(here) if k == "warp"}
        except Exception as exc:
            out["warp_error"] = str(exc)
        watch = getattr(self.engine, "boss_watch", None)
        obj = getattr(self.engine, "objective", None)
        out["objective"] = obj.describe() if obj is not None else None
        out["bosses"] = watch.status() if watch is not None else None
        out["cleared"] = sorted(nav.cleared)
        try:
            known = self.engine._wp_known()
            out["waypoints"] = sorted(known) if known is not None else None
        except Exception as exc:
            out["waypoints"] = f"error: {exc}"
        if args.get("image", True):
            import cv2
            img = nav.render(scale=int(args.get("scale", 5)))
            if img is not None:
                path = os.path.join(self.outbox, f"{rid}.png")
                cv2.imwrite(path, img)
                out["image"] = path
        return out

    def c_units(self, args, rid):
        """Player vitals + nearby units from the verified D2R reader."""
        reader = getattr(self.engine, "d2r", None)
        if reader is None:
            from .memory.d2r import D2RReader
            h = self._proc()
            reader = D2RReader(h, h.main_module.base,
                               self.engine.cfg.screen_width,
                               self.engine.cfg.screen_height)
        snap = reader.snapshot(max_units=int(args.get("max", 80)))
        try:
            from .memory.d2r_map import MapReader, level_name
            a = MapReader(reader).area()
            snap["area"] = [a, level_name(a)]
        except Exception as exc:
            snap["area"] = ["error", str(exc)]
        if args.get("screenshot"):
            import cv2
            from .config import ROI
            cfg = self.engine.cfg
            import numpy as np
            # The capture is a strided view (BGRA -> BGR); OpenCV can only
            # draw on a contiguous array. This failed live on 2026-11-15.
            img = np.ascontiguousarray(self.engine.capture.grab(
                ROI(0, 0, cfg.screen_width, cfg.screen_height)))
            for u in snap.get("units", []):
                x, y = u["screen"]
                colour = ((0, 0, 255) if u["hostile"] and not u["dead"]
                          else (0, 255, 255))
                cv2.circle(img, (x, y), 9, colour, 2)
                cv2.putText(img, f"{u['cls']}/{u['align']}", (x + 10, y),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.5, colour, 1)
            path = os.path.join(self.outbox, f"{rid}.png")
            cv2.imwrite(path, img)
            snap["image"] = path
        return snap
