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
_N.WARP_LIFT_FILE = os.path.join(_tf.mkdtemp(), "warp_lifts.json")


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
        self._guessed = set()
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


def test_a_linked_room_without_the_stairs_sends_it_searching():
    """2026-12-17 23:11 ET to 12-18 04:30 ET, Tower Cellar Level 1: the game
    linked one room to Level 2, the character stood in its centre for five
    hours and the only tile loaded was the way back up. Reached and empty,
    the room no longer holds the bot: the rest of the level is searched."""
    import math
    from collections import Counter
    link = RoomRect(addr=1, level=21, x=12540, y=5120, w=40, h=40)
    other = RoomRect(addr=2, level=21, x=12600, y=5200, w=40, h=40)

    class Nav(FakeNav):
        def move_toward(self, goal, why=""):
            self.moves.append((goal, why))
            if math.hypot(goal[0] - self.player_xy[0],
                          goal[1] - self.player_xy[1]) < 2:
                return NavResult("blocked", False,
                                 detail=f"{why}: already there")
            return NavResult("moved", True, detail=why)

        def _sweep_todo(self, here, p):
            return [other]

    nav = Nav(21, [tile(8, 12510, 5131)], [link], (12560.5, 5140.5))
    nav.room_fail = Counter()
    nav.warp_dest[(21, 8, 12510, 5131)] = 20       # the way back up
    nav._warp_rooms[(21, 22)] = [link]             # the cached answer
    res = nav.warp_step(22)
    assert res.moved, res
    assert (21, 22) not in nav._warp_rooms         # asked again next time
    assert nav.moves[-1][0] == other.center, nav.moves
    assert "looking for" in nav.moves[-1][1]
    assert not nav.clicks
    nav.moves.clear()
    nav.warp_step(22)                              # straight to the search
    assert nav.moves and nav.moves[0][0] == other.center, nav.moves
    # still far from the linked room: it walks there first, as before
    nav2 = Nav(21, [], [link], (12300, 5000))
    nav2.room_fail = Counter()
    nav2.warp_step(22)
    assert nav2.moves[0][0] == link.center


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


def test_two_entrances_at_the_arrival_point_are_not_guessed():
    """2026-11-23 Sewers Level 1: the ladder to Lut Gholein and the stairs
    to Level 2 sit together where you arrive. The stairs were taken for the
    way back, saved as class 23 -> Lut Gholein, and the bot never used
    them -- it paced the room instead."""
    import time as _t
    nav = FakeNav(47, [tile(22, 7520, 5008), tile(23, 7524, 5016)], [],
                  (7518, 5010))
    nav._arrival = (47, 40, _t.monotonic(), 0.0)
    nav._learn_arrival(47, nav.r.player())
    assert nav.warp_dest == {} and nav.warp_class == {}
    assert nav._arrival is None


def test_a_wrongly_saved_class_is_tried_when_nothing_else_is_left():
    # the saved table from the user's dist/warp_classes.json: every Sewers
    # Level 1 tile class "leads to Lut Gholein"
    stairs = tile(23, 7524, 5016)
    # the map says the Level 2 entrance room is right here
    room = RoomRect(addr=1, level=47, x=7500, y=5000, w=40, h=40)
    nav = FakeNav(47, [tile(22, 7520, 5008), stairs], [room], (7522, 5014))
    nav.warp_class = {(47, 21): 40, (47, 22): 40, (47, 23): 40}
    nav.warp_step(48)
    assert nav.clicks, "the stairs were never tried"
    assert nav._warp_click[1] == (47, 23, 7524, 5016)   # nearest first


def test_by_waypoint_the_way_back_is_not_taken_for_the_way_on():
    """2026-11-23 14:19: waypoint into Sewers Level 2. Only the stairs up to
    Level 1 were loaded; the bot went for them as a 'last resort' and never
    walked to the room the Level 3 stairs are in."""
    up = tile(22, 7640, 6568)
    far = RoomRect(addr=2, level=48, x=7740, y=6750, w=40, h=40)
    nav = FakeNav(48, [up], [far], (7650, 6600))
    nav.warp_class = {(48, 22): 47, (48, 23): 49}
    nav.warp_step(49)
    assert not nav.clicks, "clicked the way back up"
    assert nav.moves and nav.moves[-1][0] == far.center


def test_a_clicked_way_back_is_a_fact_not_retried():
    room = RoomRect(addr=1, level=48, x=7600, y=5100, w=40, h=40)
    nav = FakeNav(47, [tile(22, 7520, 5008)], [room], (7521, 5009))
    nav.warp_dest[(47, 22, 7520, 5008)] = 40        # clicked: went to town
    nav.warp_step(48)
    assert not nav.clicks and nav.moves             # looks elsewhere


def test_an_arrival_guess_is_the_very_last_resort():
    import time as _t
    nav = FakeNav(47, [tile(22, 7520, 5008)], [], (7521, 5009))
    nav._arrival = (47, 40, _t.monotonic(), 0.0)
    nav._learn_arrival(47, nav.r.player())          # one tile: learned
    assert nav.warp_dest[(47, 22, 7520, 5008)] == 40
    assert (47, 22, 7520, 5008) in nav._guessed
    nav.warp_class = {}
    nav.warp_step(48)
    assert nav.clicks                              # nothing else: try it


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


def test_warp_lift_learning_and_early_poll():
    from bot.config import BotConfig
    assert MemNavigator.WARP_LIFTS[0] == 45

    area_box = [2]
    hostiles_box = [[]]
    clicks = []
    sleeps = []

    class _Maps:
        def game_key(self):
            return 1

        def area(self):
            return area_box[0]

        def levels(self):
            return {}

        def level_addr(self):
            return 0x10

        def level_rooms(self, addr):
            return []

    inp = types.SimpleNamespace(
        move_to=lambda x, y: None,
        click=lambda x, y, button="left": (
            clicks.append((x, y)),
            area_box.__setitem__(0, 8),
        ),
        invalidate_active_skill=lambda: None,
    )
    r = types.SimpleNamespace(
        player=lambda: types.SimpleNamespace(x=617.0, y=616.0),
        # class 250: no row in the game's LvlWarp table, so the learned
        # lift is what places the click (rows there: tests below)
        warps=lambda: [tile(250, 620.0, 618.0)] if area_box[0] == 2 else [],
        hostiles=lambda max_dist=5.5: hostiles_box[0],
        world_to_screen=lambda wx, wy, px, py: (
            960 + (wx - px) * 10, 530 + (wy - py) * 10),
        screen_h=1080,
    )
    nav = MemNavigator(BotConfig(), r, inp, maps=_Maps(),
                       sleep=lambda s: sleeps.append(s))
    res = nav.warp_step(8)
    assert res.status == "arrived" and res.moved
    # 1 hover sleep (0.08) + 1 reactive poll (0.05), not the full 20 polls
    assert len(sleeps) == 2, sleeps
    assert nav.warp_lift.get((2, 250)) == 45
    assert _N.load_warp_lifts(_N.WARP_LIFT_FILE).get((2, 250)) == 45

    # Learned lift takes priority on the next entrance click
    clicks.clear()
    sleeps.clear()
    area_box[0] = 2
    nav2 = MemNavigator(BotConfig(), r, inp, maps=_Maps(),
                        sleep=lambda s: sleeps.append(s))
    nav2.warp_lift[(2, 250)] = 70
    nav2.warp_step(8)
    expected_y = int(530 + (618.0 - 616.0) * 10) - 70
    assert clicks and clicks[0][1] == expected_y, (clicks, expected_y)

    # Melee hostile closes during enter wait -> bails on first poll instead of 1s
    clicks.clear()
    sleeps.clear()
    area_box[0] = 2
    hostiles_box[0] = [types.SimpleNamespace(cls=19, x=618.0, y=616.0)]
    inp2 = types.SimpleNamespace(
        move_to=lambda x, y: None,
        click=lambda x, y, button="left": clicks.append((x, y)),
        invalidate_active_skill=lambda: None,
    )
    nav3 = MemNavigator(BotConfig(), r, inp2, maps=_Maps(),
                        sleep=lambda s: sleeps.append(s))
    res3 = nav3.warp_step(8)
    assert res3.status == "moved"
    assert len(sleeps) == 2, sleeps


def test_a_click_lands_inside_the_entrances_clickable_area():
    """2026-12-19 15:15-15:26 ET, Spider Cavern: 528 clicks at the way
    out's ground point, none took it. The game's LvlWarp row for that tile
    (52, "Act 3 Spider to Jungle") puts the clickable area 10-90 px right
    of the ground point and 100 px up to 10 px down (original pixels)."""
    from bot.lvlwarp_table import warp_select_box
    assert warp_select_box(52) == (10, -100, 80, 110)
    assert warp_select_box(51) == (-60, -70, 70, 90)
    nav = FakeNav(85, [tile(52, 7599, 6546)], [], (7598.5, 6547.5))
    nav.r.screen_w = 1920
    nav.warp_step(76)
    assert len(nav.clicks) == 1
    gx, gy = 960 + (7599 - 7598.5) * 10, 530 + (6546 - 6547.5) * 10
    k = 28.5 / 16
    x, y = nav.clicks[0]
    assert gx + 10 * k <= x <= gx + 90 * k, (x, gx)
    assert gy - 100 * k <= y <= gy + 10 * k, (y, gy)
    assert abs(x - (gx + 50 * k)) <= 1 and abs(y - (gy - 45 * k)) <= 1
    assert nav._warp_click_lift is None        # nothing to learn as a lift
    # the next tries stay inside the area too
    for _ in range(7):
        nav.warp_step(76)
    for x, y in nav.clicks:
        assert gx + 10 * k <= x <= gx + 90 * k
        assert gy - 100 * k <= y <= gy + 10 * k


def test_walking_stuck_short_of_an_entrance_clicks_it_from_there():
    """2026-12-19 15:07-15:13 ET, Spider Forest: the walk to the Spider
    Cavern entrance got no closer than 13 units (171 side-steps); the bot
    only clicks from 14 or nearer. On screen, the entrance is now clicked
    from where the character stands."""
    class Stuck(FakeNav):
        def move_toward(self, goal, why=""):
            self.moves.append((goal, why))
            return NavResult("blocked", False, detail=why)
    # 20 units away along the screen's x axis: on screen
    nav = Stuck(76, [tile(51, 5080, 4451)], [], (5090, 4461))
    nav.r.screen_w = 1920
    nav.r.world_to_screen = lambda wx, wy, px, py: (
        960 + (wx - px - (wy - py)) * 28.5, 530 + (wx - px + wy - py) * 14.25)
    nav.warp_step(85)
    assert nav.clicks, "stuck 14 away: the entrance was not clicked"
    # off screen: no click, as before
    nav2 = Stuck(76, [tile(51, 5080, 4451)], [], (5180, 4551))
    nav2.r.screen_w = 1920
    nav2.r.world_to_screen = nav.r.world_to_screen
    nav2.warp_step(85)
    assert not nav2.clicks



def test_a_tile_of_another_level_is_not_taken():
    """2026-12-19 17:29-17:35 ET, Flayer Dungeon Level 2 (10000-11000,
    9500-10500): the only tile loaded besides the way back up was Level 1's
    stairs down at 10186,8089, inside Level 1 (loaded with the rooms across
    the entrance). The bot went for it 300 times; the room the game links to
    Level 3 was never walked to."""
    room = RoomRect(addr=1, level=89, x=10000, y=9680, w=40, h=40)
    nav = FakeNav(89, [tile(56, 10186, 8089), tile(55, 10023, 9651)],
                  [room], (10015.5, 9652.5))
    nav.warp_dest[(89, 55, 10023, 9651)] = 88       # the way back up
    nav.maps = types.SimpleNamespace(level_addr=lambda: 0x89,
                                     level_rect=lambda a: (10000, 9500,
                                                           1000, 1000))
    nav.warp_step(91)
    assert nav.moves and nav.moves[0][0] == room.center, nav.moves
    assert not nav.clicks


if __name__ == "__main__":
    from tests._selfrun import run
    raise SystemExit(run(globals()))
