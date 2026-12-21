"""Resolve application paths independently of the caller's working directory."""

from __future__ import annotations

import os
import sys
from typing import Optional


def app_root() -> str:
    """Return the executable folder, or the project root when running source."""
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def working_root(current_dir: Optional[str] = None) -> str:
    """Anchor relative paths at the app root, preserving run_dev's dist data."""
    root = app_root()
    current = os.path.abspath(current_dir or os.getcwd())
    allowed = [root]
    if not getattr(sys, "frozen", False):
        allowed.append(os.path.join(root, "dist"))
    normalized = os.path.normcase(current)
    if any(normalized == os.path.normcase(path) for path in allowed):
        return current
    return root
