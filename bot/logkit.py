"""Logging that fans out to the console, a rotating file, and the GUI."""

from __future__ import annotations

import logging
import os
import queue
from typing import Optional
from logging.handlers import RotatingFileHandler

GUI_QUEUE: "queue.Queue[str]" = queue.Queue(maxsize=4000)
_CONFIGURED = False


class QueueHandler(logging.Handler):
    """Pushes formatted records onto a queue the GUI polls.

    The GUI must never be written to from a worker thread; tkinter is not
    thread-safe.  A queue plus an `after()` poll in the main loop is the
    standard safe pattern.
    """

    def emit(self, record: logging.LogRecord) -> None:
        try:
            GUI_QUEUE.put_nowait(self.format(record))
        except queue.Full:
            try:
                GUI_QUEUE.get_nowait()
                GUI_QUEUE.put_nowait(self.format(record))
            except Exception:
                pass


def default_log_dir() -> str:
    """Always log beside the app, never relative to the working directory.

    Launched from source the cwd is the project; launched as the built exe
    it is dist/. Same app, two different log locations, and the one you go
    looking in is usually the empty one.
    """
    import sys
    env = os.environ.get("D2R_DATA_DIR", "").strip()
    if env:
        return os.path.abspath(env)
    if getattr(sys, "frozen", False):
        base = os.path.dirname(os.path.abspath(sys.executable))
    else:
        base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        # run_dev.bat starts the source from inside dist\ (next to the
        # exe): then the exe's logs are used. Anything else from source --
        # the tests above all -- keeps to <repo>/logs (2026-11-24 17:02: the
        # test suite wrote into the live bot's log).
        cwd = os.getcwd()
        if os.path.exists(os.path.join(cwd, "D2R_Twizted_Bot.exe")):
            return os.path.join(cwd, "logs")
    return os.path.join(base, "logs")


def setup(log_dir: Optional[str] = None, level: int = logging.INFO) -> None:
    global _CONFIGURED
    if _CONFIGURED:
        return
    fmt = logging.Formatter(
        "%(asctime)s [%(levelname).1s] %(name)s: %(message)s",
        datefmt="%H:%M:%S")
    root = logging.getLogger("d2r")
    root.setLevel(level)
    root.propagate = False

    console = logging.StreamHandler()
    console.setFormatter(fmt)
    root.addHandler(console)

    gui = QueueHandler()
    gui.setFormatter(fmt)
    root.addHandler(gui)

    log_dir = log_dir or default_log_dir()
    try:
        os.makedirs(log_dir, exist_ok=True)
        fileh = RotatingFileHandler(
            os.path.join(log_dir, "d2r_bot.log"),
            maxBytes=2_000_000, backupCount=3, encoding="utf-8")
        fileh.setFormatter(fmt)
        root.addHandler(fileh)
        root.info("Logging to %s", os.path.join(log_dir, "d2r_bot.log"))
    except Exception:
        pass

    _CONFIGURED = True


def get_logger(name: str) -> logging.Logger:
    setup()
    return logging.getLogger(f"d2r.{name}")


def drain_gui_logs(limit: int = 200) -> list:
    out = []
    for _ in range(limit):
        try:
            out.append(GUI_QUEUE.get_nowait())
        except queue.Empty:
            break
    return out
