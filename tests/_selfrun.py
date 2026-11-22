"""Run a pytest-style test module as a plain script.

    python tests/test_belt_plan.py

Calls every module-level `test_*` function that takes no arguments, prints
PASS/FAIL per test and exits non-zero on any failure. Lets the suite run
without pytest installed (pytest still works on the same files).
"""

from __future__ import annotations

import os
import sys
import traceback

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


def run(namespace: dict) -> int:
    tests = [(name, fn) for name, fn in namespace.items()
             if name.startswith("test_") and callable(fn)
             and getattr(getattr(fn, "__code__", None), "co_argcount", 1) == 0]
    failed = []
    for name, fn in tests:
        try:
            fn()
            print(f"PASS {name}")
        except Exception as exc:                # noqa: BLE001 -- report all
            failed.append(name)
            where = traceback.extract_tb(exc.__traceback__)[-1]
            print(f"FAIL {name}: {type(exc).__name__}: {exc} "
                  f"({os.path.basename(where.filename)}:{where.lineno})")
    print(f"\n{len(tests) - len(failed)} passed, {len(failed)} failed")
    return 1 if failed else 0
