"""Waypoint menu reading (user screenshots 16:23) and travel decisions."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import cv2                                               # noqa: E402

from bot.memory import d2r_waypoints as W                # noqa: E402
from bot.memory.d2r_nav import route_len                 # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
TOWN = cv2.imread(os.path.join(HERE, "data", "waypoint_menu_town.png"))
COLD = cv2.imread(os.path.join(HERE, "data", "waypoint_menu_cold_plains.png"))
TPL = cv2.imread(os.path.join(ROOT, "templates", "ui", "waypoint_title.png"))


def test_menu_seen():
    assert W.menu_open(TOWN, TPL) and W.menu_open(COLD, TPL)
    blank = TOWN.copy()
    blank[:120, :700] = 0
    assert not W.menu_open(blank, TPL)


def test_rows_in_town():
    s = W.row_states(TOWN, 1)
    assert s[1] == "here" and s[3] == "active"
    assert all(s[x] == "locked" for x in (4, 5, 6, 27, 29, 32, 35))


def test_rows_in_cold_plains():
    s = W.row_states(COLD, 1)
    assert s[1] == "active" and s[3] == "here"
    assert s[4] == "locked"


def test_route_len():
    assert route_len(1, 1) == 0
    assert route_len(1, 2) == 1
    assert route_len(1, 25) == 12      # town ... Black Marsh, tower, cellar
    assert route_len(6, 25) == 6


def test_choose():
    assert W.choose(1, 25, [1, 3], route_len) == 3
    assert W.choose(1, 25, [1, 3, 6], route_len) == 6
    assert W.choose(1, 4, [1, 3], route_len) == 3       # 2 hops vs 3
    assert W.choose(1, 3, [1, 3], route_len) == 3
    assert W.choose(1, 2, [1, 3], route_len) is None    # Blood Moor: walk
    assert W.choose(1, 8, [1, 3], route_len) is None    # Den: walk
    assert W.choose(1, 25, [1], route_len) is None


class FakeUnit:
    def __init__(self, x, y):
        self.x, self.y = x, y


class FakeInput:
    def __init__(self):
        self.clicks = []

    def click(self, x, y, button="left"):
        self.clicks.append((x, y))


class FakeTown:
    """The town waypoint opens the menu (screenshot); clicking a row moves
    the character there."""

    def __init__(self, nav, img):
        self.k = 1.0
        self.nav = nav
        self.img = img
        self.input = FakeInput()
        self.menu = False
        self.closed = 0

    def walk_to(self, utype, cls, near=5.0, timeout=30.0):
        return True

    def _nearest(self, utype, cls):
        return FakeUnit(100, 100), FakeUnit(100, 104)

    def _click_world(self, x, y, up=0, button="left"):
        self.menu = True

    def _grab(self):
        return self.img if self.menu else self.img[:1, :1]

    def wait_until(self, pred, timeout=2.0, step=0.05):
        for _ in range(5):
            if pred():
                return True
            if self.menu and self.input.clicks:
                x, y = self.input.clicks[-1]
                row = round((y - W.ROW_Y0) / W.ROW_PITCH)
                self.nav.level = W.WAYPOINT_LEVELS[1][row]
        return bool(pred())

    def close_panels(self):
        self.closed += 1
        self.menu = False


class FakeNav:
    def __init__(self):
        self.level = 1

    def area(self):
        return self.level


def make(known=None, img=TOWN):
    nav = FakeNav()
    town = FakeTown(nav, img)
    store = {"wp": known}
    t = W.WaypointTravel(None, nav, town, known=lambda: store["wp"],
                         remember=lambda s: store.__setitem__("wp", set(s)),
                         template=TPL, clock=lambda: 1000.0)
    return t, nav, town, store


def test_first_trip_reads_the_menu_and_travels():
    t, nav, town, store = make(known=None)
    res = t.step(1, 4)                       # farm Stony Field
    assert res is not None and res.moved
    assert nav.level == 3                    # Cold Plains: the only active
    assert store["wp"] == {1, 3}
    assert town.input.clicks[-1] == (W.ROW_CLICK_X, W.row_y(1))


def test_known_and_nothing_closer_walks_without_going_to_the_waypoint():
    t, nav, town, store = make(known={1, 3})
    assert t.step(1, 2) is None
    assert not town.menu and not town.input.clicks


def test_den_is_walked_without_trying():
    t, nav, town, store = make(known=None)
    assert t.step(1, 8) is None              # Den: walking is as short
    assert not town.menu


def test_guess_was_wrong_closes_menu_and_walks():
    # never read: Cold Plains guessed active, but the menu shows only town
    img = TOWN.copy()
    y = W.row_y(1)
    img[y - 20:y + 20, 200:450] = 30         # grey out "Cold Plains"
    t, nav, town, store = make(known=None, img=img)
    assert t.step(1, 4) is None
    assert store["wp"] == {1} and town.closed == 1 and nav.level == 1


def test_menu_never_opens_means_walking_for_a_while():
    t, nav, town, store = make(known={1, 3, 6})
    town._click_world = lambda *a, **k: None
    assert t.step(1, 25) is None
    assert t.step(1, 25) is None             # retry suppressed
    assert nav.level == 1


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)


def test_field_waypoint_next_to_the_character():
    # user, 19:15: after Akara the bot walked from Dark Wood back to Stony
    # Field past the Dark Wood waypoint
    import types
    from bot.memory import d2r_nav as N
    nav = N.MemNavigator.__new__(N.MemNavigator)
    calls = []
    nav.waypoint_hook = lambda here, tgt: calls.append((here, tgt)) or "wp"
    wp = types.SimpleNamespace(cls=119, x=10.0, y=10.0)
    nav.r = types.SimpleNamespace(units=lambda types_, with_stats=False: [wp])
    p = types.SimpleNamespace(x=0.0, y=0.0)
    assert nav._field_waypoint(5, 4, p) == "wp" and calls == [(5, 4)]
    assert nav._field_waypoint(5, 6, p) is None      # next door: walk
    wp.x = 500.0                                     # not loaded nearby
    assert nav._field_waypoint(5, 4, p) is None
