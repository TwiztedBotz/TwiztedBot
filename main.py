"""
Entry point.

    python main.py                 launch the control panel
    python main.py --headless      run without a GUI (hotkeys only)
    python main.py --check         self-test: imports, config, templates
    python main.py --live          start with dry run OFF (not recommended)

Built as an exe, double-clicking it does the same as `python main.py`.
"""

from __future__ import annotations

import argparse
import os
import sys


def _bootstrap_path() -> None:
    """Make `bot` and `gui` importable however the app was launched.

    Needed in three cases: running from a different working directory,
    running under `python -I` (isolated mode drops the script directory), and
    running as a PyInstaller bundle, where the modules live under _MEIPASS.
    """
    here = getattr(sys, "_MEIPASS", None) or os.path.dirname(
        os.path.abspath(__file__))
    if here not in sys.path:
        sys.path.insert(0, here)
    # Keep relative paths (profiles/, templates/, logs/, pickit.nip) anchored
    # next to the executable rather than wherever the shell happened to be.
    if getattr(sys, "frozen", False):
        os.chdir(os.path.dirname(os.path.abspath(sys.executable)))


_bootstrap_path()


def _quiet_console() -> None:
    """The exe is built without a console window (user request,
    2026-11-15). There sys.stdout/sys.stderr are None and any print or log
    to them would fail, so they go to logs/console.log instead -- with
    every uncaught exception, which the console window used to show."""
    if sys.stdout is not None and sys.stderr is not None:
        return
    try:
        os.makedirs("logs", exist_ok=True)
        sink = open(os.path.join("logs", "console.log"), "a",
                    encoding="utf-8", buffering=1)
    except OSError:
        sink = open(os.devnull, "w")
    if sys.stdout is None:
        sys.stdout = sink
    if sys.stderr is None:
        sys.stderr = sink

    def _hook(kind, value, tb):
        import time
        import traceback
        sink.write(f"\n{time.strftime('%Y-%m-%d %H:%M:%S')} UNCAUGHT:\n")
        traceback.print_exception(kind, value, tb, file=sink)
        sink.flush()
    sys.excepthook = _hook
    try:
        import threading

        def _thread_hook(args):
            _hook(args.exc_type, args.exc_value, args.exc_traceback)
        threading.excepthook = _thread_hook
    except Exception:
        pass


_quiet_console()


def _is_admin() -> bool:
    try:
        import ctypes
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def _ensure_admin(no_elevate: bool = False) -> None:
    if no_elevate or not sys.platform.startswith("win") or _is_admin():
        return
    if os.environ.get("D2R_BOT_ELEVATED") == "1":
        return
    try:
        import ctypes
        import subprocess
        os.environ["D2R_BOT_ELEVATED"] = "1"
        exe = os.path.abspath(sys.executable)
        if getattr(sys, "frozen", False):
            args = ["--no-elevate"] + sys.argv[1:]
        else:
            args = [os.path.abspath(__file__), "--no-elevate"] + sys.argv[1:]
        params = subprocess.list2cmdline(args)
        rc = ctypes.windll.shell32.ShellExecuteW(
            None, "runas", exe, params, os.getcwd(), 1)
        if int(rc) > 32:
            sys.exit(0)
    except Exception:
        pass


def _check() -> int:
    print("D2R Bot -- self check")
    print("-" * 56)
    ok = True

    print(f"python           : {sys.version.split()[0]}")
    # cv2/numpy/mss/pydirectinput are required to actually operate.
    # `keyboard` only provides the global hotkeys; the GUI buttons work
    # without it, so it is reported but does not fail the check.
    required = ("cv2", "numpy", "mss", "pydirectinput")
    for module in required + ("keyboard",):
        try:
            __import__(module)
            print(f"{module:17}: present")
        except Exception as exc:
            optional = "" if module in required else "  (optional)"
            print(f"{module:17}: MISSING ({exc}){optional}")
            if module in required:
                ok = False

    try:
        import tkinter  # noqa: F401  (presence check only)
        print("tkinter          : present")
    except Exception:
        print("tkinter          : MISSING (GUI unavailable)")

    if sys.platform.startswith("win"):
        admin = "yes" if _is_admin() else "NO -- input will not reach D2R"
        print(f"administrator    : {admin}")

    from bot.config import load_or_default
    from bot.routes import all_routes, required_templates
    from bot.progression import SKILL_PLANS, guide_plan
    from bot.vision import TemplateStore

    cfg = load_or_default()
    print(f"resolution       : {cfg.screen_width}x{cfg.screen_height}")
    print(f"dry run          : {cfg.dry_run}")
    print(f"globes calibrated: "
          f"{'yes' if cfg.hp_globe_full_pixels else 'NO -- do this first'}")
    print(f"teleport delay   : {cfg.timing.teleport_sec():.3f}s "
          f"at {cfg.timing.faster_cast_rate}% FCR")
    print(f"spell delay      : {cfg.timing.spell_sec():.3f}s")
    print(f"routes           : {len(all_routes())}")
    print(f"skill plan steps : {len(guide_plan('blizzard'))} "
          f"(builds: {len(SKILL_PLANS)})")

    store = TemplateStore(cfg.template_dir)
    required = required_templates()
    missing = store.missing(required)
    print(f"templates        : {len(required) - len(missing)}/{len(required)} "
          f"captured")
    if missing:
        print(f"                   {len(missing)} missing; steps that need "
              f"them will be skipped")
    print("-" * 56)
    if ok:
        print("RESULT: ready")
    else:
        print("RESULT: missing required packages -- run:  "
              "pip install -r requirements.txt")
    return 0 if ok else 1


def main() -> int:
    from bot.paths import working_root
    os.chdir(working_root())

    parser = argparse.ArgumentParser(description="D2R automation")
    parser.add_argument("--headless", action="store_true",
                        help="no GUI; control with INSERT/HOME/END")
    parser.add_argument("--check", action="store_true",
                        help="self-test and exit")
    parser.add_argument("--live", action="store_true",
                        help="start with dry run disabled")
    parser.add_argument("--profile", default=os.path.join("profiles",
                                                          "default.json"))
    parser.add_argument("--no-elevate", action="store_true",
                        help=argparse.SUPPRESS)
    args = parser.parse_args()

    if args.check:
        return _check()

    _ensure_admin(no_elevate=args.no_elevate)

    from bot.logkit import setup, get_logger
    setup()
    logger = get_logger("main")

    from bot.fsm import BotEngine
    engine = BotEngine(profile_path=args.profile)
    if args.live:
        engine.set_dry_run(False)

    if sys.platform.startswith("win") and not _is_admin():
        logger.warning("Not running as Administrator. D2R will ignore "
                       "synthetic input and global hotkeys may not register. "
                       "Right-click the exe and choose Run as administrator.")

    if args.headless:
        import time
        engine.bind_hotkeys()
        engine.start_remote()
        logger.info("Headless mode. [HOME] start/pause  [INSERT] probe  "
                    "[END/PAUSE] kill")
        try:
            while True:
                time.sleep(0.5)
        except KeyboardInterrupt:
            engine.stop()
        return 0

    try:
        from gui import theme as _gui_theme
        _gui_theme.set_app_user_model_id()
        from gui.app import launch
    except Exception as exc:
        logger.error("GUI unavailable (%s). Falling back to --headless.", exc)
        return main_headless_fallback(engine)
    launch(engine)
    return 0


def main_headless_fallback(engine) -> int:
    import time
    engine.bind_hotkeys()
    engine.start_remote()
    try:
        while True:
            time.sleep(0.5)
    except KeyboardInterrupt:
        engine.stop()
    return 0


if __name__ == "__main__":
    # the reader process (bot/memory/world_proc.py) is started with
    # multiprocessing's spawn: a frozen exe must hand the child its job
    import multiprocessing
    multiprocessing.freeze_support()
    sys.exit(main())
