"""Act travel (bot/memory/d2r_acts.py): the first trip into a new act."""

import os
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bot.memory import d2r_acts as A          # noqa: E402


class Clock:
    t = 1000.0

    def __call__(self):
        return self.t


class Nav:
    def __init__(self, area, player=(0.0, 0.0)):
        self._area = area
        self.moves = []
        self.r = types.SimpleNamespace(
            player=lambda: types.SimpleNamespace(x=player[0], y=player[1]))

    def area(self):
        return self._area

    def move_toward(self, goal, why=""):
        self.moves.append(goal)
        return types.SimpleNamespace(status="moved", moved=True)


class Town:
    def __init__(self, nav, offers=True, arrive=None, known=None):
        self.nav, self.offers, self.arrive = nav, offers, arrive
        self.known = known if known is not None else {1}
        self.asked, self.clicks = [], 0

    def select_option(self, npc, *keys):
        self.asked.append((npc, keys))
        if self.offers and self.arrive:
            self.nav._area = self.arrive
        return self.offers

    def wait_until(self, pred, timeout=2.0, step=0.05):
        return bool(pred())

    def walk_to(self, *a, **k):
        return True

    def _nearest(self, *a):
        return types.SimpleNamespace(x=1, y=1), None

    def _click_world(self, *a, **k):
        self.clicks += 1
        self.known.add(self.nav.area())      # the click activates it

    def close_panels(self):
        pass


def travel(nav, town, objects=None, clock=None):
    return A.ActTravel(nav, town, objects=objects,
                       wp_known=lambda: town.known,
                       on_waypoint_active=lambda lvl: None,
                       clock=clock or Clock())


def test_no_act_change_inside_an_act_or_with_a_waypoint():
    nav = Nav(1)
    t = travel(nav, Town(nav))
    assert t.needed(1, 8) is None                     # Den of Evil, act 1
    assert t.redirect(1, 8) == 8
    t2 = travel(nav, Town(nav, known={1, 40}))
    assert t2.needed(1, 49) is None                   # Lut Gholein known


def test_act1_to_act2_through_warriv_and_waypoint_activated():
    nav = Nav(1)
    town = Town(nav, arrive=40)
    t = travel(nav, town)
    assert t.needed(1, 49) == 1 and t.redirect(1, 49) == 1
    res = t.step(1, 49)
    assert res.status == "moved" and nav.area() == 40
    assert town.asked == [("warriv", ("go east",))]
    assert 40 in town.known and town.clicks == 1


def test_walks_to_the_exit_level_first():
    nav = Nav(76)                    # act 3 wilderness, target act 4
    t = travel(nav, Town(nav))
    assert t.step(76, 105) is None
    assert t.redirect(76, 105) == 102          # Durance of Hate 3


def test_refusal_backs_off_instead_of_retrying_every_tick():
    nav = Nav(1)
    clock = Clock()
    town = Town(nav, offers=False)
    t = travel(nav, town, clock=clock)
    res = t.step(1, 49)
    assert res.status == "blocked"
    assert t.needed(1, 49) is None and t.redirect(1, 49) == 49
    clock.t += A.RETRY_SEC + 1
    assert t.needed(1, 49) == 1


class Objects:
    def __init__(self, portal_at=None, nav=None):
        self.portal_at, self.nav, self.entered = portal_at, nav, False

    def find(self, classes):
        classes = set(classes)
        if self.portal_at is None or 342 not in classes:
            return []
        x, y = self.portal_at
        return [types.SimpleNamespace(cls=342, x=x, y=y)]

    def enter(self, o, arrived, wait=6.0):
        self.entered = True
        self.nav._area = 103
        return arrived()


def test_durance_portal_not_loaded_keeps_exploring():
    nav = Nav(102)
    t = travel(nav, Town(nav), objects=Objects(None, nav))
    assert t.step(102, 105) is None and nav.area() == 102


def test_durance_portal_far_then_near():
    nav = Nav(102)
    objs = Objects((50.0, 0.0), nav)
    town = Town(nav)
    t = travel(nav, town, objects=objs)
    res = t.step(102, 105)
    assert res.moved and nav.moves == [(50.0, 0.0)] and not objs.entered
    objs.portal_at = (3.0, 0.0)
    res = t.step(102, 105)
    assert objs.entered and nav.area() == 103 and res.status == "moved"
    assert 103 in town.known


# ---- the act cinematic: skipped by holding a key --------------------------

class Keys:
    def __init__(self, town, arrive_after, dest):
        self.town, self.left, self.dest = town, arrive_after, dest
        self.held, self.down, self.taps = [], set(), []

    def hold_key(self, key):
        self.held.append(key)
        self.down.add(key)

    def release_key(self, key):
        assert key in self.down               # every hold is released
        self.down.discard(key)
        self.left -= 1
        if self.left <= 0:                    # the cinematic is skipped
            self.town.nav._area = self.dest
            if key == "esc":
                self.town.esc_open = True     # held past the movie

    def press_key(self, key):
        self.taps.append(key)
        if key == "esc":
            self.town.esc_open = False


class SkipTown(Town):
    esc_open = False

    def sleep(self, s):
        pass

    def panels(self):
        return {"esc_menu": self.esc_open}


def test_act_cinematic_is_skipped_by_holding_space():
    nav = Nav(1)
    town = SkipTown(nav)                      # Warriv answers, no arrival yet
    town.input = Keys(town, arrive_after=1, dest=40)
    res = travel(nav, town).step(1, 49)
    assert res.status == "moved" and nav.area() == 40
    assert town.input.held == ["space"] and not town.input.down
    assert town.input.taps == []


def test_esc_only_after_space_failed_and_its_menu_is_closed():
    nav = Nav(1)
    town = SkipTown(nav)
    town.input = Keys(town, arrive_after=3, dest=40)
    res = travel(nav, town).step(1, 49)
    assert res.status == "moved"
    assert town.input.held == ["space", "space", "esc"]
    assert town.input.taps == ["esc"] and not town.esc_open


def test_cinematic_that_never_ends_reports_blocked():
    nav = Nav(1)
    town = SkipTown(nav)
    town.input = Keys(town, arrive_after=10 ** 6, dest=40)
    res = travel(nav, town).step(1, 49)
    assert res.status == "blocked" and not town.input.down
    assert set(town.input.held) == {"space", "esc"}


def test_durance_portal_then_cinematic_hides_the_area():
    nav = Nav(102)

    class Blank(Objects):
        def enter(self, o, arrived, wait=6.0):
            self.entered = True
            self.nav._area = None             # cinematic: no level readable
            return arrived()

    objs = Blank((3.0, 0.0), nav)
    town = SkipTown(nav)
    town.input = Keys(town, arrive_after=2, dest=103)
    res = travel(nav, town, objects=objs).step(102, 105)
    assert objs.entered and res.status == "moved" and nav.area() == 103
