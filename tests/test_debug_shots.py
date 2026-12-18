"""
Debug screenshots stay small (user, 2026-12-17: trim clutter -- 50 full-
screen PNGs of ~4 MB had piled up in logs/): JPEG, the newest 10 kept;
other files in logs/ are never touched.
"""

import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bot.memory.d2r_town import MemTown, prune_shots              # noqa: E402


def test_prune_keeps_the_newest_shots_only():
    with tempfile.TemporaryDirectory() as d:
        names = [f"0{i:05d}_buy_fail_mbl.png" for i in range(8)] + \
                [f"1{i:05d}_buy_fail_tbl.jpg" for i in range(8)]
        for k, n in enumerate(names):
            p = os.path.join(d, n)
            open(p, "w").close()
            os.utime(p, (1000 + k, 1000 + k))
        for keep in ("d2r_bot.log", "portal.png", "scoreboard.jsonl"):
            open(os.path.join(d, keep), "w").close()
        prune_shots(d, 10)
        left = sorted(os.listdir(d))
        assert "d2r_bot.log" in left and "portal.png" in left
        shots = [f for f in left if f[:6].isdigit()]
        assert shots == sorted(names[-10:]), shots


def test_shots_are_jpeg_and_ten():
    assert MemTown.SHOT_KEEP == 10
    import inspect
    src = inspect.getsource(MemTown._save_shot)
    assert '".jpg"' in src and "IMWRITE_JPEG_QUALITY" in src


if __name__ == "__main__":
    from tests._selfrun import run
    raise SystemExit(run(globals()))
