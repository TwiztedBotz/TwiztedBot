"""
Overnight 2026-12-14 (04:18-04:30 MT): after the mercenary died and the
character came back by portal, TOWN_PREP saw a dead player-type unit where
the portal had dropped the character (no death was logged), called
MemNavigator.step_toward (which does not exist) and failed on every tick,
1256 times in a row, until the bot was paused by hand.
"""

import logging
import os
import sys
import threading
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class _Seen(logging.Handler):
    def __init__(self):
        super().__init__()
        self.msgs = []

    def emit(self, rec):
        self.msgs.append(rec.getMessage())


def _engine(corpse_at, player_at, needs_pickup):
    from bot.fsm import BotEngine
    e = BotEngine.__new__(BotEngine)
    e._stop_flag = threading.Event()
    e._pause_flag = threading.Event()
    e._should_stop = lambda: False
    present = [True]
    e.clicks, e.moves = [], []

    def corpse():
        if not present[0]:
            return None
        return types.SimpleNamespace(x=corpse_at[0], y=corpse_at[1], mode=0)

    def click(x, y, button="left"):
        e.clicks.append((x, y))
        present[0] = False

    e.d2r = types.SimpleNamespace(
        corpse=corpse,
        player=lambda: types.SimpleNamespace(x=player_at[0], y=player_at[1]),
        world_to_screen=lambda cx, cy, px, py: (900, 500))
    e.mem_nav = types.SimpleNamespace(
        move_toward=lambda goal, why="": e.moves.append((goal, why)))
    e.input = types.SimpleNamespace(click=click)
    e._needs_corpse_pickup = needs_pickup
    return e


def test_a_dead_player_unit_without_a_death_is_left_alone():
    from bot import fsm
    from bot.fsm import BotEngine
    e = _engine((5047.5, 5042.5), (5093.5, 5031.5), needs_pickup=False)
    seen, old = _Seen(), fsm.logger.level
    fsm.logger.addHandler(seen)
    fsm.logger.setLevel(logging.INFO)
    try:
        assert BotEngine._collect_corpse_if_needed(e) is False
        assert BotEngine._collect_corpse_if_needed(e) is False
    finally:
        fsm.logger.removeHandler(seen)
        fsm.logger.setLevel(old)
    assert e.clicks == [] and e.moves == []
    notes = [m for m in seen.msgs if "has not died this session" in m]
    assert len(notes) == 1, seen.msgs


def test_after_a_death_the_corpse_is_walked_to_with_move_toward():
    from bot.fsm import BotEngine
    e = _engine((5047.5, 5042.5), (5093.5, 5031.5), needs_pickup=True)
    assert BotEngine._collect_corpse_if_needed(e) is True
    assert e.moves == [((5047.5, 5042.5), "corpse")]
    assert e.clicks and e._needs_corpse_pickup is False


def test_the_same_tick_error_twenty_times_pauses_the_bot():
    from bot import fsm
    from bot.fsm import BotEngine
    e = BotEngine.__new__(BotEngine)
    paused = []
    e.pause = lambda: paused.append(True)
    e._pause_flag = threading.Event()
    old = fsm.logger.level
    fsm.logger.setLevel(logging.CRITICAL)
    try:
        for i in range(19):
            BotEngine._note_tick_failure(e, AttributeError("no step_toward"))
        assert paused == []
        BotEngine._note_tick_failure(e, ValueError("other"))
        for i in range(19):
            BotEngine._note_tick_failure(e, AttributeError("no step_toward"))
        assert paused == []          # a different error broke the streak
        BotEngine._note_tick_failure(e, AttributeError("no step_toward"))
        assert paused == [True]
    finally:
        fsm.logger.setLevel(old)


if __name__ == "__main__":
    test_a_dead_player_unit_without_a_death_is_left_alone()
    test_after_a_death_the_corpse_is_walked_to_with_move_toward()
    test_the_same_tick_error_twenty_times_pauses_the_bot()
    print("ok")
