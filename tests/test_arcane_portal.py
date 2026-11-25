"""Palace Cellar 3 -> Arcane Sanctuary is a portal object, not stairs
(2026-11-24 15:25: the bot clicked the stairs back to Palace Cellar 2 "for
the Arcane Sanctuary", then wandered the level for 12 minutes)."""

import os as _os  # noqa: E402
import sys as _sys  # noqa: E402
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))

import types

from bot.config import BotConfig
from bot.memory.d2r_map import RoomRect
from bot.memory.d2r_nav import MemNavigator, NavResult

CELLAR3, ARCANE = 54, 74


class Objs:
    def __init__(self, nav, portal=None, cls=298):
        self.nav, self.portal, self.cls, self.entered = nav, portal, cls, False
        self.dest = ARCANE

    def find(self, classes):
        if self.portal is None or self.cls not in set(classes):
            return []
        return [types.SimpleNamespace(cls=self.cls, x=self.portal[0],
                                      y=self.portal[1])]

    def enter(self, o, arrived, wait=6.0):
        self.entered = True
        self.nav.here = self.dest
        return arrived()


def cellar(portal=None, cls=298, raw_dest=None):
    player = types.SimpleNamespace(x=1005.0, y=1005.0, addr=1, stats={})
    # a 3x3 block of rooms; the middle one is room 5
    rooms = [RoomRect(1 + i + 3 * j, CELLAR3, 1000 + 40 * i, 1000 + 40 * j,
                      40, 40) for j in range(3) for i in range(3)]
    stairs = types.SimpleNamespace(cls=31, x=1010.0, y=1010.0)
    objects = []
    if raw_dest is not None:
        objects.append(types.SimpleNamespace(cls=999, addr=0x100, x=1060.0,
                                             y=1060.0))
    reader = types.SimpleNamespace(
        screen_h=1080, player=lambda: player,
        hostiles=lambda max_dist=90.0: [],
        warps=lambda: [stairs],
        units=lambda t, with_stats=False: list(objects),
        world_to_screen=lambda wx, wy, px, py: (960, 540),
        src=types.SimpleNamespace(
            pointer=lambda a: 0x5000 if a == 0x110 else 0,
            read_or_none=lambda a, n: (bytes([0] * 8 + [raw_dest] + [0] * 7)
                                       if raw_dest is not None else None)))
    maps = types.SimpleNamespace(game_key=lambda: 1, area=lambda: CELLAR3,
                                 level_addr=lambda: CELLAR3,
                                 level_rooms=lambda a: rooms,
                                 reset=lambda: None)
    clicks = []

    class Nav(MemNavigator):
        def area(self):
            return self.here

        def move_toward(self, goal, why=""):
            self.moves.append((goal, why))
            return NavResult("moved", True, detail=why, target=goal)

    cfg = BotConfig()
    cfg.apply_resolution(1920, 1080)
    nav = Nav(cfg, reader, types.SimpleNamespace(
        click=lambda *a, **k: clicks.append(a), move_to=lambda *a: None),
        maps=maps, sleep=lambda s: None)
    nav.here = CELLAR3
    nav.moves = []
    nav.clicks = clicks
    nav.objects = Objs(nav, portal, cls)
    return nav, player


def test_portal_not_loaded_searches_the_middle_never_the_stairs():
    nav, _p = cellar()
    res = nav.warp_step(ARCANE)
    assert res.moved and not nav.clicks
    goal, why = nav.moves[-1]
    assert goal == (1060.0, 1060.0) and "Arcane Sanctuary portal" in why


def test_portal_loaded_is_walked_to_then_entered():
    nav, _p = cellar(portal=(1060.0, 1060.0))
    res = nav.warp_step(ARCANE)
    assert res.moved and nav.moves[-1][0] == (1060.0, 1060.0)
    assert not nav.objects.entered
    nav, _p = cellar(portal=(1008.0, 1006.0))
    res = nav.warp_step(ARCANE)
    assert res.status == "arrived" and nav.objects.entered


def test_an_object_of_another_class_leading_there_is_taken():
    nav, _p = cellar(raw_dest=ARCANE)
    nav.objects = Objs(nav, None)
    found = nav._objects_leading_to(ARCANE)
    assert [u.cls for u in found] == [999]
    nav2, _p = cellar(raw_dest=40)                 # leads elsewhere
    assert nav2._objects_leading_to(ARCANE) == []


def test_level_searched_without_finding_it_starts_over():
    nav, p = cellar()
    for _ in range(30):
        res = nav.warp_step(ARCANE)
        if res.status == "blocked":
            break
        p.x, p.y = nav.moves[-1][0]
    assert res.status == "blocked" and "searching again" in res.detail
    assert not nav.clicks


class TombObjs:
    """The true tomb: the Orifice (152) is loaded; the hole into the lair
    (100) only once the staff is in."""

    def __init__(self, orifice, hole=None):
        self.orifice, self.hole = orifice, hole

    def find(self, classes):
        classes = set(classes)
        if 152 in classes and self.orifice is not None:
            return [types.SimpleNamespace(cls=152, x=self.orifice[0],
                                          y=self.orifice[1])]
        if 100 in classes and self.hole is not None:
            return [types.SimpleNamespace(cls=100, x=self.hole[0],
                                          y=self.hole[1])]
        return []


def test_lair_hole_not_open_goes_to_the_orifice_not_the_stairs():
    nav, _p = cellar()
    nav.here = 66                                  # a Tal Rasha's tomb
    nav.objects = TombObjs(orifice=(1100.0, 1090.0))
    res = nav.warp_step(73)
    assert res.moved and nav.moves[-1][0] == (1100.0, 1090.0)
    assert "where the Duriel's Lair entrance opens" in nav.moves[-1][1]
    nav.objects = TombObjs(orifice=(1007.0, 1005.0))   # standing at it
    res = nav.warp_step(73)
    assert not res.moved and "no Duriel's Lair entrance" in res.detail
    assert not nav.clicks


def test_a_hole_in_the_wall_out_of_walking_reach_is_clicked_anyway():
    nav, _p = cellar(portal=(1018.0, 1013.0))     # ~15 away, in the wall
    nav.objects.cls, nav.objects.dest = 100, 73
    nav.move_toward = lambda goal, why="": NavResult("blocked",
                                                     detail="already there")
    res = nav.warp_step(73)
    assert res.status == "arrived" and nav.objects.entered


if __name__ == "__main__":
    from tests._selfrun import run
    raise SystemExit(run(globals()))
