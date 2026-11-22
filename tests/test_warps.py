"""Cave / dungeon entrances (warps): routing and entering (Den of Evil)."""

import os as _os  # noqa: E402
import sys as _sys  # noqa: E402
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))

import os
import types

from bot.memory.d2r_map import RoomRect
from bot.memory.d2r_nav import MemNavigator, NavResult, route_hop
import bot.memory.d2r_nav as _N
import tempfile as _tf
_N.WARP_CLASS_FILE = os.path.join(_tf.mkdtemp(), "warp_classes.json")


def test_routes_mix_borders_and_warps():
    assert route_hop(1, 8) == (2, "walk")        # town -> Blood Moor
    assert route_hop(2, 8) == (8, "warp")        # Blood Moor -> Den
    assert route_hop(8, 2) == (2, "warp")        # back up the stairs
    assert route_hop(1, 13) == (2, "walk")       # ... Cold Plains, Cave 1, 2
    assert route_hop(9, 13) == (13, "warp")
    assert route_hop(4, 5) == (10, "warp")       # via Underground Passage


class FakeNav(MemNavigator):
    """Just enough of the navigator around warp_step."""

    def __init__(self, area, tiles, rooms, player):
        self.cfg = None
        self._area_now = area
        self._tiles = tiles
        self._rooms = rooms
        self.player_xy = player
        self.clicks, self.moves = [], []
        self.r = types.SimpleNamespace(
            player=lambda: types.SimpleNamespace(x=self.player_xy[0],
                                                 y=self.player_xy[1]),
            warps=lambda: self._tiles,
            world_to_screen=lambda wx, wy, px, py: (960 + (wx - px) * 10,
                                                    530 + (wy - py) * 10),
            screen_h=1080)
        self.input = types.SimpleNamespace(
            move_to=lambda x, y: None,
            click=lambda x, y, button="left": self.clicks.append((x, y)))
        self.sleep = lambda s: None
        self.visited = {}
        from collections import Counter
        self.warp_dest = {}
        self.warp_class = {}
        self._warp_click = None
        self._warp_tries = Counter()
        self._warp_rooms = {}

    def area(self):
        return self._area_now

    def warp_rooms(self, target):
        return self._rooms

    def move_toward(self, goal, why=""):
        self.moves.append((goal, why))
        return NavResult("moved", True, detail=why)


def tile(cls, x, y):
    return types.SimpleNamespace(cls=cls, x=x, y=y)


def test_walks_to_the_entrance_room_then_clicks_the_tile():
    room = RoomRect(addr=1, level=2, x=600, y=600, w=40, h=40)
    nav = FakeNav(2, [], [room], (100, 100))
    res = nav.warp_step(8)
    assert res.moved and nav.moves and "Den of Evil entrance" in nav.moves[0][1]
    # the entrance tile is loaded now and we stand next to it
    nav._tiles = [tile(13, 620, 618)]
    nav.player_xy = (617, 616)
    nav.warp_step(8)
    assert nav.clicks, "the tile was not clicked"
    # arrival is learned by area(): the tile leads to the Den
    assert nav._warp_click[1] == (2, 13, 620, 618)


def test_a_tile_known_to_lead_elsewhere_is_skipped():
    nav = FakeNav(3, [tile(5, 50, 50), tile(9, 400, 400)], [], (45, 45))
    nav.warp_dest[(3, 5, 50, 50)] = 17           # that one is not the cave
    nav.warp_step(9)
    assert not nav.clicks                        # walks to the other tile
    assert nav.moves and nav.moves[0][0] == (400, 400)


def test_arriving_next_to_a_tile_learns_the_way_back():
    """18:04 live: Black Marsh -> Forgotten Tower (one room, two tiles);
    the bot clicked the nearest tile -- the way back -- for Cellar 1."""
    import time as _t
    nav = FakeNav(20, [tile(11, 10004, 8003), tile(12, 10030, 8040)], [],
                  (10005, 8006))
    nav._arrival = (20, 6, _t.monotonic(), 0.0)
    nav._learn_arrival(20, nav.r.player())
    assert nav.warp_dest[(20, 11, 10004, 8003)] == 6
    nav.warp_step(21)                            # stairs down, not back
    assert nav.moves and nav.moves[-1][0] == (10030, 8040)


def test_tile_classes_say_where_stairs_lead_in_a_new_game():
    """User 20:45: in the Forgotten Tower the bot clicked the exit, not the
    stairs, when it had not come in through its own click. The class of a
    tile is the same every game: 11 = door out, 12 = stairs down."""
    from bot.memory.d2r_nav import WARP_CLASS_SEED
    nav = FakeNav(20, [tile(11, 5004, 3003), tile(12, 5002, 3013)], [],
                  (5005, 3004))
    nav.warp_class = dict(WARP_CLASS_SEED)
    nav.warp_step(21)
    assert not nav.clicks or nav.clicks[-1] != (960 + (5004 - 5005) * 10,
                                                530 + (3003 - 3004) * 10)
    assert nav.moves and nav.moves[-1][0] == (5002, 3013)
    # in a cellar: 9 goes down, 8 goes up (the way back)
    nav = FakeNav(22, [tile(8, 100, 100), tile(9, 300, 300)], [], (101, 101))
    nav.warp_class = dict(WARP_CLASS_SEED)
    nav.warp_step(23)
    assert nav.moves and nav.moves[-1][0] == (300, 300)


def test_learned_classes_are_kept_and_conflicts_dropped(tmp_path=None):
    import tempfile
    from bot.memory import d2r_nav as N
    path = os.path.join(tempfile.mkdtemp(), "warp_classes.json")
    old_file = N.WARP_CLASS_FILE
    N.WARP_CLASS_FILE = path
    try:
        nav = FakeNav(3, [], [], (0, 0))
        nav.warp_class = {}
        nav._learn_class((3, 5, 10, 10), 9)          # Cold Plains cave
        assert N.load_warp_classes(path)[(3, 5)] == 9
        nav._learn_class((3, 5, 70, 70), 17)         # same class elsewhere
        assert nav.warp_class[(3, 5)] == N.CONFLICT
        assert nav.tile_dest(3, tile(5, 1, 1)) is None
    finally:
        N.WARP_CLASS_FILE = old_file


def test_warp_links():
    from bot.memory.d2r_nav import warp_linked
    assert warp_linked(6, 20) and warp_linked(20, 21)
    assert not warp_linked(1, 2) and not warp_linked(None, 20)

if __name__ == "__main__":
    from tests._selfrun import run
    raise SystemExit(run(globals()))
