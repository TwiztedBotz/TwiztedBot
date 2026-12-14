"""
A level whose links are not in memory (River of Flame, 2026-12-14 09:00 MT)
was re-read on every area() call: the 3 s between link reads was only kept
after a read that found links. 65% of the bot thread for a minute.
"""

import os
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bot.memory import d2r_nav                                   # noqa: E402
from bot.memory.d2r_nav import MemNavigator                      # noqa: E402


def _nav(links):
    nav = MemNavigator.__new__(MemNavigator)
    calls = []

    def level_links(addr):
        calls.append(addr)
        return dict(links)
    nav.maps = types.SimpleNamespace(level_links=level_links,
                                     level_addr=lambda: 0x1000)
    nav._game = 1
    return nav, calls


def test_an_empty_link_read_waits_like_any_other():
    nav, calls = _nav({})
    clock = [100.0]
    real = d2r_nav.time.monotonic
    d2r_nav.time.monotonic = lambda: clock[0]
    try:
        for _ in range(200):
            nav._learn_links(107)
        assert len(calls) == 1, len(calls)
        clock[0] += nav.LINK_READ_EVERY + 0.1
        nav._learn_links(107)
        assert len(calls) == 2
    finally:
        d2r_nav.time.monotonic = real


def test_found_links_are_read_a_few_times_then_no_more():
    nav, calls = _nav({106: "warp"})
    clock = [100.0]
    real = d2r_nav.time.monotonic
    real_rec = d2r_nav.record_level_links
    d2r_nav.time.monotonic = lambda: clock[0]
    d2r_nav.record_level_links = lambda a, links: None
    try:
        for _ in range(10):
            for _ in range(50):
                nav._learn_links(106)
            clock[0] += nav.LINK_READ_EVERY + 0.1
        assert len(calls) == d2r_nav.LINK_READS_COMPLETE, len(calls)
    finally:
        d2r_nav.time.monotonic = real
        d2r_nav.record_level_links = real_rec


if __name__ == "__main__":
    test_an_empty_link_read_waits_like_any_other()
    test_found_links_are_read_a_few_times_then_no_more()
    print("ok")
