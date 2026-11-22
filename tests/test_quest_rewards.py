"""Quest rewards detected from memory."""

import os as _os  # noqa: E402
import sys as _sys  # noqa: E402
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))


def test_bonus_skill_point_marks_den_rewarded():
    """16:07 live: the Den reward arrived when the bot clicked Akara to
    trade; a skill point without a level-up means the quest is done."""
    import types
    from bot.progression import ProgressionManager
    pm = ProgressionManager.__new__(ProgressionManager)
    stats = {5: 0, 12: 7}
    pm.mem_stats = lambda: dict(stats)
    got = []
    pm.on_bonus_skill = got.append
    import bot.progression as prog
    real = prog.spend_with_memory
    prog.spend_with_memory = lambda self: (stats.__setitem__(5, 0) or
                                           {"skills": 0, "stats": 0})
    try:
        pm.spend_all(7)                  # nothing to spend: remembers level 7
        stats[5] = 1                     # a point appears, still level 7
        pm.spend_all(7)
        assert got == [1]
        stats[12], stats[5] = 8, 1       # a level-up point is not a bonus
        pm.spend_all(8)
        assert got == [1]
    finally:
        prog.spend_with_memory = real

if __name__ == "__main__":
    from tests._selfrun import run
    raise SystemExit(run(globals()))
