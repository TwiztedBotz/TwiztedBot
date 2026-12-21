"""Back to the field through the open town portal when it leads closer to
the objective than a waypoint or walking (user, 2026-11-24: "help the bot
understand and use tp back to an area if its closer to its destination than
a wp or walking is").

Live 2026-11-23: after a restart the portal's level was unknown and it was
skipped ("Open portal (to somewhere unknown)"), and after shopping the
portal was too far away to be loaded ("could not take the portal back").
"""

import os as _os  # noqa: E402
import sys as _sys  # noqa: E402
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))

import types

from bot.quest_runner import QuestRunner

LUT, FAR_OASIS, LOST_CITY, ML1, ML3 = 40, 43, 44, 62, 64
WPS = {40, 42, 43, 44, 48}            # Sparky's Act 2 waypoints


def runner(portal_from=None):
    r = QuestRunner.__new__(QuestRunner)
    r.wp_known = lambda: set(WPS)
    r.portal_from = portal_from
    r._interrupted = lambda: False
    return r


def nav(target):
    n = types.SimpleNamespace(target_area=target, area=lambda: LUT,
                              in_town=lambda: True,
                              status=lambda: {"area_name": "x"}, moves=[])
    n.move_toward = lambda goal, why="": n.moves.append(goal)
    return n


def test_a_portal_into_maggot_lair_beats_the_far_oasis_waypoint():
    r = runner(ML1)
    assert r._portal_worth_it(nav(ML3)) is True


def test_a_portal_that_would_move_it_back_loses_to_the_waypoint():
    r = runner(42)                      # portal to the Dry Hills
    # objective the Valley of Snakes: Dry Hills is three levels away, the
    # Lost City waypoint one (+1 for the waypoint itself)
    assert r._portal_worth_it(nav(LOST_CITY + 1)) is False


def test_after_a_restart_memory_says_where_the_portal_leads():
    r = runner(None)
    assert r._portal_worth_it(nav(ML3)) is False        # unknown: skipped
    assert r._portal_origin(ML1) == ML1
    assert r._portal_worth_it(nav(ML3), r._portal_origin(ML1)) is True


def test_the_level_it_was_cast_in_wins_over_a_memory_read():
    r = runner(ML1)
    assert r._portal_origin(FAR_OASIS) == ML1


class Town:
    """The portal at (100, 100); the player starts 150 away, out of sight."""

    def __init__(self, n, dest=ML1, open_=True):
        self.n = n
        self.pos = [250.0, 100.0]
        self.dest = dest
        self.open = open_
        self.taken = False
        self.forgot = False
        self.r = types.SimpleNamespace(
            player=lambda: types.SimpleNamespace(x=self.pos[0], y=self.pos[1]))
        n.move_toward = self._step

    def _step(self, goal, why=""):
        self.pos[0] = max(goal[0], self.pos[0] - 20.0)

    def town_portal(self):
        near = abs(self.pos[0] - 100.0) < 40 and self.open
        unit = types.SimpleNamespace(x=100.0, y=100.0) if near else None
        return unit, (100.0, 100.0), self.dest

    def _nearest(self, utype, cls):
        return self.town_portal()[0], self.r.player()

    def walk_to(self, *a, **k):
        return True

    def take_portal(self, to_town):
        self.taken = True
        return True

    def forget_portal(self):
        self.forgot = True


def test_a_portal_out_of_sight_is_walked_back_to_and_taken():
    n = nav(ML3)
    town = Town(n)
    r = runner(None)
    r.mem_town, r.mem_nav = town, n
    assert r.use_open_portal() is True
    assert town.taken and town.pos[0] < 140


def test_a_closed_portal_is_forgotten():
    n = nav(ML3)
    town = Town(n, open_=False)
    r = runner(None)
    r.mem_town, r.mem_nav = town, n
    assert r.use_open_portal() is False
    assert town.forgot and not town.taken


def test_portal_destination_is_read_from_object_data():
    from bot.memory.d2r_town import MemTown
    t = MemTown.__new__(MemTown)
    mem = {0x1010: 0x5000}
    raw = bytearray(0x10)
    raw[0x08] = ML1
    t.r = types.SimpleNamespace(src=types.SimpleNamespace(
        pointer=lambda a: mem.get(a),
        read_or_none=lambda a, n: bytes(raw) if a == 0x5000 else None))
    u = types.SimpleNamespace(addr=0x1000)
    assert t.portal_dest(u) == ML1
    raw[0x08] = LUT                      # a town: not a destination
    assert t.portal_dest(u) is None
    raw[0x08] = 200                      # not a level
    assert t.portal_dest(u) is None


class Harrogath(Town):
    """No town portal of ours: only Anya's red portal (class 60) to
    Nihlathak's Temple, 77 away. Live 2026-12-13 20:55 the bot took it as
    "an open town portal" and level 24 Sparky met Pindleskin."""

    def town_portal(self):
        return None, None, None

    def _nearest(self, utype, cls):
        red = types.SimpleNamespace(x=100.0, y=100.0, cls=60)
        return (red if 60 in set(cls) else None), self.r.player()


def test_anyas_red_portal_is_not_our_portal_back():
    n = nav(ML3)
    town = Harrogath(n)
    town.pos = [177.0, 100.0]
    r = runner(ML1)               # a portal of ours was cast earlier
    r.mem_town, r.mem_nav = town, n
    assert r.use_open_portal() is False
    assert not town.taken


def test_take_portal_from_town_never_picks_a_red_portal():
    from bot.memory.d2r_town import MemTown
    t = MemTown.__new__(MemTown)
    asked, clicked = [], []
    t.cursor_item = lambda: None
    t._nearest = lambda utype, cls: (asked.append(set(cls)) or (
        (types.SimpleNamespace(x=1.0, y=1.0) if 59 in set(cls) and False
         else types.SimpleNamespace(x=5.0, y=5.0) if 60 in set(cls)
         else None), None))
    t._click_world = lambda *a, **k: clicked.append(a)
    t.nav = types.SimpleNamespace(in_town=lambda: True)
    t.wait_until = lambda *a, **k: False
    assert t.take_portal(to_town=False) is False
    assert not clicked and all(c == {59} for c in asked)


def _portal_town(arrives):
    """A MemTown with a portal at (100, 100) and the player on it."""
    from bot.memory.d2r_town import MemTown
    t = MemTown.__new__(MemTown)
    t.cursor_item = lambda: None
    t.k = 1.0
    t._wait_loaded = lambda *a, **k: None
    t.sleep = lambda *a, **k: None
    t.interrupted = lambda: False
    u = types.SimpleNamespace(x=100.0, y=100.0)
    t._nearest = lambda utype, cls: (u, u)
    t.nav = types.SimpleNamespace(in_town=arrives)
    return t


def test_a_character_standing_in_the_portal_is_clicked_off_it():
    """2026-12-20: she stood in the vortex (screenshots 122247, 132116,
    142103) and the centre click landed on her own body."""
    t = _portal_town(lambda: False)
    clicks, off = [], [False]

    def click_world(wx, wy, up=0, button="left", allow_portal=False, dx=0):
        clicks.append((dx, up))
        if dx:
            off[0] = True             # beside the vortex: ground, walks off
        elif off[0]:
            t.nav = types.SimpleNamespace(in_town=lambda: True)
    t._click_world = click_world
    assert t.take_portal(to_town=True) is True
    assert clicks[0][0] != 0, clicks      # not the old centre click first
    assert (0, 40) in clicks              # the centre is still tried


def test_portal_clicks_give_up_after_three_rounds():
    t = _portal_town(lambda: False)
    clicks = []
    t._click_world = lambda *a, **k: clicks.append((k.get("dx"), k.get("up")))
    assert t.take_portal(to_town=True) is False
    assert len(clicks) == 3 * len(t.PORTAL_SPOTS)


def test_click_world_offsets_in_screen_pixels():
    from bot.memory.d2r_town import MemTown
    t = MemTown.__new__(MemTown)
    t.k = 1.0
    t.r = types.SimpleNamespace(
        player=lambda: types.SimpleNamespace(x=0.0, y=0.0),
        world_to_screen=lambda wx, wy, px, py: (960.0, 540.0))
    got = []
    t.input = types.SimpleNamespace(click=lambda x, y, b="left":
                                    got.append((x, y)))
    t._click_world(0.0, 0.0, up=40, dx=-50, allow_portal=True)
    assert got == [(910, 500)], got


if __name__ == "__main__":
    from tests._selfrun import run
    raise SystemExit(run(globals()))
