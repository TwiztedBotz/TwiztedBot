"""
Self-writing diagnostics.

The bot writes a snapshot of itself whenever its state changes in a way
worth looking at -- started, paused, a route failed, it chickened. Always to
the same path, so there is one place to look and nothing to run.

That last part is the whole point. A diagnostic tool you have to remember to
invoke is useless at the moment it matters, because the moment it matters is
the moment you are busy watching something go wrong.

Contents:
  SUMMARY.md          human-readable, read this first
  report.json         machine-readable state
  01_screen.png       what the screen looked like
  02_regions.png      every configured region drawn on that screenshot
  03_masks.png        each colour mask beside its source
  04_belt.png         the belt region, magnified
  05_targets.png      what the bot believes is an enemy, with kite radii
  06_walkability.png  the grid the pathfinder would use
  07_map_source.png   what the grid was built from
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import time
import traceback
from typing import Any, Dict

import cv2
import numpy as np

from .config import ROI
from .logkit import get_logger

logger = get_logger("diagnostics")

REGION_COLOURS = {
    "hp_globe": (60, 60, 230), "mana_globe": (230, 140, 60),
    "merc_hp": (60, 200, 230), "minimap": (230, 230, 60),
    "viewport": (120, 230, 120), "inventory_grid": (200, 120, 230),
    "belt_roi": (60, 230, 180), "char_level_roi": (230, 180, 230),
    "merc_panel": (150, 150, 150), "message_area": (180, 180, 60),
}


def app_dir() -> str:
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def learning_dir() -> str:
    """Where the learning data lives (brain, scoreboard): ONE folder for
    both ways of running the bot.

    The built exe keeps its data next to itself (dist/logs). Running from
    source used to start a second, empty brain in <repo>/logs -- 2026-11-22:
    dist/logs/ai_brain.json held 29,739 updates, logs/ai_brain.json none.
    From source the exe's folder is used when it exists. D2R_DATA_DIR
    overrides both."""
    env = os.environ.get("D2R_DATA_DIR", "").strip()
    if env:
        return os.path.abspath(env)
    base = app_dir()
    if not getattr(sys, "frozen", False):
        dist_logs = os.path.join(base, "dist", "logs")
        if os.path.isdir(dist_logs):
            return dist_logs
    return os.path.join(base, "logs")


def diagnostics_root() -> str:
    return os.path.join(app_dir(), "diagnostics")


def _draw_roi(canvas, roi: ROI, name: str, colour) -> None:
    cv2.rectangle(canvas, (roi.left, roi.top),
                  (roi.left + roi.width, roi.top + roi.height), colour, 2)
    cv2.putText(canvas, name, (roi.left, max(14, roi.top - 6)),
                cv2.FONT_HERSHEY_SIMPLEX, 0.5, colour, 1, cv2.LINE_AA)


def _mask_panel(source, mask, label: str):
    if source is None or source.size == 0:
        return None
    combo = np.hstack([source, cv2.cvtColor(mask, cv2.COLOR_GRAY2BGR)])
    scale = max(1, int(180 / max(1, combo.shape[0])))
    if scale > 1:
        combo = cv2.resize(combo, None, fx=scale, fy=scale,
                           interpolation=cv2.INTER_NEAREST)
    lit = int(np.count_nonzero(mask))
    bar = np.zeros((26, combo.shape[1], 3), np.uint8)
    cv2.putText(bar, f"{label}: {lit}/{mask.size} lit "
                     f"({100.0 * lit / max(1, mask.size):.1f}%)",
                (6, 18), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (235, 235, 235), 1,
                cv2.LINE_AA)
    return np.vstack([bar, combo])


def write_bundle(engine, reason: str = "manual") -> str:
    """Capture everything and write it to diagnostics/latest/."""
    root = diagnostics_root()
    out = os.path.join(root, "latest")
    os.makedirs(out, exist_ok=True)
    for stale in os.listdir(out):
        try:
            os.remove(os.path.join(out, stale))
        except Exception:
            pass

    cfg = engine.cfg
    capture = engine.capture
    report: Dict[str, Any] = {
        "reason": reason,
        "written_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "errors": [],
        "state": getattr(engine.state, "name", "?"),
        "platform": sys.platform,
        "python": sys.version.split()[0],
        "frozen": bool(getattr(sys, "frozen", False)),
        "app_dir": app_dir(),
        "screen": [cfg.screen_width, cfg.screen_height],
        "dry_run": cfg.dry_run,
        "build": cfg.build,
        "difficulty": cfg.difficulty,
        "character_level": cfg.character_level,
        "globes_calibrated": bool(cfg.hp_globe_full_pixels),
        "hp_full_pixels": cfg.hp_globe_full_pixels,
        "mana_full_pixels": cfg.mana_globe_full_pixels,
        "calibrated_regions": list(cfg.calibrated_regions),
        "automap_overlay": cfg.nav.automap_overlay,
        "regions": {n: vars(getattr(cfg, n)) for n in REGION_COLOURS
                    if isinstance(getattr(cfg, n, None), ROI)},
        "timing": {"fcr": cfg.timing.faster_cast_rate,
                   "teleport_sec": round(cfg.timing.teleport_sec(), 3),
                   "spell_sec": round(cfg.timing.spell_sec(), 3)},
    }

    def guard(name, fn):
        try:
            return fn()
        except Exception as exc:
            report["errors"].append(f"{name}: {exc}")
            report.setdefault("tracebacks", {})[name] = traceback.format_exc()
            return None

    report["telemetry_source"] = guard("telemetry", engine.memory_status)
    report["targeting"] = guard("targeting", engine.targeting_status)
    report["detection_quality"] = guard(
        "detection", engine.combat.detection_quality)
    report["templates_missing"] = guard(
        "templates", lambda: len(engine.missing_templates()))
    report["templates_captured"] = guard(
        "templates2", lambda: engine.templates.names())

    full = ROI(0, 0, cfg.screen_width, cfg.screen_height)
    screen = guard("screen", lambda: capture.grab(full))
    if screen is not None:
        cv2.imwrite(os.path.join(out, "01_screen.png"), screen)
        canvas = screen.copy()
        for name, colour in REGION_COLOURS.items():
            roi = getattr(cfg, name, None)
            if isinstance(roi, ROI):
                _draw_roi(canvas, roi, name, colour)
        cv2.drawMarker(canvas, (cfg.player_center_x, cfg.player_center_y),
                       (255, 255, 255), cv2.MARKER_CROSS, 28, 2)
        cv2.imwrite(os.path.join(out, "02_regions.png"), canvas)

        panels = []
        for label, roi, masker in (
                ("life", cfg.hp_globe, engine.vision_telemetry.hp_mask),
                ("mana", cfg.mana_globe, engine.vision_telemetry.mana_mask),
                ("merc", cfg.merc_hp, engine.vision_telemetry.merc_mask)):
            img = guard(f"mask_{label}", lambda r=roi: capture.grab(r))
            if img is not None:
                panel = _mask_panel(img, masker(img), label)
                if panel is not None:
                    panels.append(panel)
        if panels:
            width = max(p.shape[1] for p in panels)
            cv2.imwrite(os.path.join(out, "03_masks.png"), np.vstack([
                cv2.copyMakeBorder(p, 0, 0, 0, width - p.shape[1],
                                   cv2.BORDER_CONSTANT, value=(0, 0, 0))
                for p in panels]))

    report["vitals"] = guard("vitals", lambda: {
        "hp_pct": engine.telemetry_reader.read_hp(),
        "mana_pct": engine.telemetry_reader.read_mana(),
        "merc_pct": engine.telemetry_reader.read_merc()})

    def do_belt():
        state = engine.belt.read(force=True)
        img = capture.grab(cfg.belt_roi)
        scale = max(1, int(140 / max(1, img.shape[0])))
        cv2.imwrite(os.path.join(out, "04_belt.png"),
                    cv2.resize(img, None, fx=scale, fy=scale,
                               interpolation=cv2.INTER_NEAREST))
        return {"rows": state.rows, "columns": state.columns,
                "confident": state.confident, "cells": state.cells,
                "summary": state.summary()}
    report["belt"] = guard("belt", do_belt)

    def do_targets():
        targets = engine.targeting.scan()
        if screen is not None:
            canvas = screen.copy()
            _draw_roi(canvas, cfg.viewport, "viewport", (120, 230, 120))
            for t in targets:
                colour = (60, 60, 230) if t.kind == "monster" else (60, 230, 60)
                cv2.circle(canvas, (t.x, t.y), 26, colour, 2)
                cv2.putText(canvas, f"{t.kind} {t.confidence:.2f}",
                            (t.x - 30, t.y - 32), cv2.FONT_HERSHEY_SIMPLEX,
                            0.45, colour, 1, cv2.LINE_AA)
            for radius, colour in (
                    (cfg.combat.danger_kite_radius_px, (0, 200, 255)),
                    (cfg.combat.safe_cast_distance_px, (255, 200, 0))):
                cv2.circle(canvas, (cfg.player_center_x, cfg.player_center_y),
                           radius, colour, 1)
            backend = (engine.targeting.active.name
                       if engine.targeting.active else "none")
            cv2.putText(canvas, f"backend={backend}  targets={len(targets)}",
                        (20, 32), cv2.FONT_HERSHEY_SIMPLEX, 0.7,
                        (255, 255, 255), 2, cv2.LINE_AA)
            cv2.imwrite(os.path.join(out, "05_targets.png"), canvas)
        return [{"x": t.x, "y": t.y, "kind": t.kind, "source": t.source,
                 "confidence": round(t.confidence, 3),
                 "distance_px": round(t.distance_px, 1)} for t in targets]
    report["targets"] = guard("targets", do_targets)

    def do_grid():
        grid, source = engine.nav.read_grid()
        vis = cv2.cvtColor(cv2.resize((grid * 255).astype(np.uint8),
                                      (cfg.nav.grid_w * 8, cfg.nav.grid_h * 8),
                                      interpolation=cv2.INTER_NEAREST),
                           cv2.COLOR_GRAY2BGR)
        gx, gy = engine.nav.grid_center
        cv2.drawMarker(vis, (gx * 8 + 4, gy * 8 + 4), (0, 0, 255),
                       cv2.MARKER_CROSS, 16, 2)
        cv2.imwrite(os.path.join(out, "06_walkability.png"), vis)
        cv2.imwrite(os.path.join(out, "07_map_source.png"), source)
        return {"wall_fraction": round(float(np.count_nonzero(grid))
                                       / max(1, grid.size), 4),
                "player_cell": list(engine.nav.grid_center),
                "mode": "overlay" if cfg.nav.automap_overlay
                        else "corner_minimap"}
    report["walkability"] = guard("walkability", do_grid)
    report["preflight"] = guard("preflight", engine.preflight)

    try:
        from .logkit import default_log_dir
        log_path = os.path.join(default_log_dir(), "d2r_bot.log")
        if os.path.exists(log_path):
            with open(log_path, "r", encoding="utf-8", errors="replace") as fh:
                tail = fh.readlines()[-400:]
            with open(os.path.join(out, "08_log_tail.txt"), "w",
                      encoding="utf-8") as fh:
                fh.writelines(tail)
            report["log_path"] = log_path
    except Exception as exc:
        report["errors"].append(f"log tail: {exc}")

    with open(os.path.join(out, "report.json"), "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=2, default=str)

    lines = [f"# Diagnostics ({reason}) {report['written_at']}", ""]
    for key in ("state", "screen", "dry_run", "telemetry_source", "targeting",
                "detection_quality", "globes_calibrated", "vitals",
                "walkability", "templates_missing"):
        lines.append(f"- {key}: {report.get(key)}")
    belt = report.get("belt") or {}
    lines.append(f"- belt: {belt.get('summary')} "
                 f"(confident={belt.get('confident')})")
    lines.append(f"- targets seen: {len(report.get('targets') or [])}")
    problems = report.get("preflight") or []
    lines += ["", f"## Preflight ({len(problems)})"] + [f"- {p}" for p in problems]
    if report["errors"]:
        lines += ["", "## Errors"] + [f"- {e}" for e in report["errors"]]
    with open(os.path.join(out, "SUMMARY.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")

    # Keep a timestamped copy so a later bundle does not erase this one.
    stamped = os.path.join(root, time.strftime("%Y%m%d-%H%M%S") + f"-{reason}")
    try:
        shutil.copytree(out, stamped, dirs_exist_ok=True)
        _prune(root, keep=12)
    except Exception:
        pass
    return out


def _prune(root: str, keep: int = 12) -> None:
    try:
        entries = sorted(d for d in os.listdir(root)
                         if d != "latest"
                         and os.path.isdir(os.path.join(root, d)))
        for stale in entries[:-keep]:
            shutil.rmtree(os.path.join(root, stale), ignore_errors=True)
    except Exception:
        pass
