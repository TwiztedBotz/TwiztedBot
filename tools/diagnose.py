"""
Write a diagnostic bundle on demand.

    python tools/diagnose.py

You usually do not need this: the bot writes the same bundle by itself on
start, pause, route failure and chicken, to <app>/diagnostics/latest/.
This is here for when you want one at a moment of your choosing.
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bot.diagnostics import write_bundle
from bot.logkit import setup


def main() -> int:
    setup()
    try:
        from bot.fsm import BotEngine
        engine = BotEngine()
    except Exception as exc:
        print(f"Could not build the engine: {exc}")
        return 1
    path = write_bundle(engine, "manual")
    summary = os.path.join(path, "SUMMARY.md")
    if os.path.exists(summary):
        print(open(summary, encoding="utf-8").read())
    print(f"Bundle: {os.path.abspath(path)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
