"""
Which monster to shoot, and when to move instead of shooting.

User, 2026-11-15:
  * "target summoning enemies first over minions ... the fallen boss guy
    keeps resurrecting the dead fallen causing an endless loop"
  * "getting stuck trying to target and kill a dark hunter inside a house
    while the bot is outside"
  * "target the most powerful enemies first / summoning enemies first but
    it needs to reposition if it isn't landing hits"

So, per combat tick (memory targets only):
  1. rank: summoners/resurrectors (Fallen Shaman, Greater Mummy, Fetish
     Shaman, Vile Mother, nests, ...) > unique/super-unique > champion >
     the rest; within a tier, ones in line of sight, then nearest;
  2. line of sight = a straight line over the loaded collision map with no
     wall cell on it (walls stop Fire Bolt);
  3. no line of sight to the best target: shoot a close one that IS in
     sight if there is one, else walk toward it (the navigator paths round
     the house);
  4. in sight but its life has not dropped after a few casts: reposition
     (walk toward it); after several repositions without progress, leave
     it alone for a while so the bot does not stand there forever.

Monster class ids from monstats.txt (blizzhackers d2data dump). Monster
type flags: MonsterData (unit+0x10) +0x1A -- 0x02 super unique, 0x04
champion, 0x08 unique, 0x10 minion (layout published by MapAssist/d2go;
logged with every pick so it can be checked live).
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Tuple

from ..logkit import get_logger
from .. import tuning

logger = get_logger("memory.tactics")

SUMMONERS = frozenset(
    list(range(58, 63)) + [645, 646, 647]            # Fallen Shaman
    + list(range(101, 106)) + [667, 668, 669, 670]   # Greater Mummy
    + list(range(278, 283)) + [662, 663, 664]        # Fetish Shaman
    + list(range(238, 242)) + [673, 674]             # Zakarum priests (heal)
    + list(range(284, 289))                          # Sand Maggot Queen
    + [298, 299, 300, 675, 676]                      # Vile Mother
    + [206, 207, 208, 209]                           # Foul Crow nest
    + [334, 335, 336, 337]                           # mosquito nest
    + list(range(484, 492)) + [710, 528]             # minion spawners
    + [250, 345, 346, 347, 557])                     # Summoner, council
NAMES = {58: "Fallen Shaman", 59: "Carver Shaman", 60: "Devilkin Shaman",
         61: "Dark Shaman", 62: "Warpath Shaman", 101: "Greater Mummy",
         278: "Fetish Shaman", 250: "The Summoner"}

MD_FLAGS = 0x1A
F_SUPERUNIQUE, F_CHAMPION, F_UNIQUE, F_MINION = 0x02, 0x04, 0x08, 0x10
RESIST_STATS = (36, 37, 39, 41, 43, 45)  # phys, magic, fire, light, cold, poison
ELEMENT_RESIST_STAT = {
    "physical": 36,
    "magic": 37,
    "fire": 39,
    "lightning": 41,
    "cold": 43,
    "poison": 45,
}

LOS_SKIP_START = 1.0       # world units around the player not checked
LOS_SKIP_END = 1.2         # ...and around the monster (its own footprint)
CLOSE_TILES = 10.0         # "close" for shooting something else meanwhile
NO_PROGRESS_CASTS = 2      # casts at one target without its life dropping
MAX_REPOSITIONS = 6        # then leave it alone for IGNORE_SEC
IGNORE_SEC = 30.0
# A spot with a clear shot at a target behind a wall: this far from it. 5-11
# suits melee; a caster went to 5-11 units from the Summoner, onto his
# platform among 15 monsters, and chickened at 26% life (2026-12-19 12:19 ET;
# user: "it ran right up into the pack on the platform instead of standing
# back and casting"). Casters keep 12-18 off (340-510 px on screen).
VANTAGE_RADII = (5.0, 8.0, 11.0)
CASTER_VANTAGE_RADII = (12.0, 15.0, 18.0)
CROWD_RADIUS = 6.0         # a spot with this many monsters within this
CROWD_MAX = 3              # radius is not a spot to cast from
NO_SPOT_SEC = 4.0          # no safe spot: other targets first for this long
MAP_TTL = 0.6
# 2026-11-23 Sewers: the bot fired ~11 Fire Balls in 20 s at one "unique"
# monster whose life never moved, all over the screen, while real monsters
# died fine -- a unit that is not really there (or cannot be hurt). After
# this many casts with its life never once lower than when first shot,
# leave it alone for PHANTOM_IGNORE_SEC, whatever the repositioning says.
PHANTOM_CASTS = 6
# A target whose life cannot be read at all (life -1, no percentage) was
# never counted, so it was shot at for ever (2026-11-24 08:02, a "unique"
# in the Far Oasis). Counted too, with a little more patience.
PHANTOM_BLIND_CASTS = 8
PHANTOM_IGNORE_SEC = 120.0


def sane_flags(val: int) -> int:
    """MonsterData type flags with the game's extra bits folded in. The
    game sets the unique bit on champions too (69 "unique, champion" picks
    over many classes in the 2026-11-22/23 logs; d2go checks champion
    before unique for the same reason), and on super uniques. A champion
    is a champion: drop its unique bit so it ranks and logs as one."""
    if val & F_CHAMPION:
        return val & ~F_UNIQUE
    return val


def tier(cls: int, flags: int) -> float:
    if cls in SUMMONERS:
        return 3.0
    if flags & (F_UNIQUE | F_SUPERUNIQUE):
        return 2.5
    if flags & F_CHAMPION:
        return 2.0
    return 1.0


def describe(cls: int, flags: int) -> str:
    name = NAMES.get(cls, f"monster {cls}")
    tags = [n for f, n in ((F_SUPERUNIQUE, "super unique"),
                           (F_UNIQUE, "unique"), (F_CHAMPION, "champion"),
                           (F_MINION, "minion")) if flags & f]
    if cls in SUMMONERS:
        tags.insert(0, "summoner")
    return name + (f" ({', '.join(tags)})" if tags else "")


def line_clear(walk, x0: int, y0: int, a: Tuple[float, float],
               b: Tuple[float, float]) -> Optional[bool]:
    """True when no blocked cell lies on the segment a->b (world units),
    including perpendicular projectile width (±0.4 units); None when the
    segment leaves the loaded map (unknown)."""
    ax, ay = a
    bx, by = b
    dx, dy = bx - ax, by - ay
    d = math.hypot(dx, dy)
    if d < 1e-6:
        return True
    h, w = walk.shape
    steps = int(d * 2) + 1
    nx, ny = (-dy / d) * 0.4, (dx / d) * 0.4
    for i in range(steps + 1):
        t = i / steps
        along = t * d
        if along < LOS_SKIP_START or along > d - LOS_SKIP_END:
            continue
        px, py = ax + dx * t, ay + dy * t
        cx = int(px) - x0
        cy = int(py) - y0
        if not (0 <= cx < w and 0 <= cy < h):
            return None
        if not walk[cy, cx]:
            return False
        for sign in (-1.0, 1.0):
            ox = int(px + nx * sign) - x0
            oy = int(py + ny * sign) - y0
            if 0 <= ox < w and 0 <= oy < h and not walk[oy, ox]:
                return False
    return True


@dataclass
class Choice:
    target: object                      # bot.targeting.Target
    action: str                         # "cast" | "move"
    reason: str
    tier: float = 1.0
    los: Optional[bool] = True
    vantage: Optional[Tuple[float, float]] = None


class Tactics:
    def __init__(self, reader, maps=None,
                 move: Optional[Callable[[Tuple[float, float]], bool]] = None,
                 clock: Callable[[], float] = time.monotonic,
                 addresses: Optional[Callable[[], Dict[int, int]]] = None,
                 no_progress_casts: int = NO_PROGRESS_CASTS):
        self.r = reader
        self._addresses = addresses or (lambda: {})
        self.maps = maps
        self.move = move
        self.clock = clock
        self.no_progress_casts = max(1, int(no_progress_casts))
        self._map = None
        self._map_at: Optional[float] = None
        self._flags: Dict[int, Tuple[int, float]] = {}
        self._resists: Dict[Tuple[int, Optional[str]], Tuple[float, float]] = {}
        self.active_element: Optional[str] = None
        self._hist: Dict[int, List[float]] = {}     # id -> [casts, life]
        self._dry: Dict[int, List[float]] = {}      # id -> [casts, first life]
        self._hurt: set = set()                     # ids seen losing life
        self._blind: Dict[int, int] = {}            # id -> casts, life unread
        self._moves: Dict[int, int] = {}
        self._ignored: Dict[int, float] = {}
        self._last_pick: Optional[int] = None
        # set by the combat loop each tick: a caster keeps its distance
        # (find_vantage); False here keeps the melee distances
        self.ranged = False
        # ... and the attack lands where it is cast (Blizzard, Meteor): a
        # target on screen is cast at whatever the walking map says
        self.cast_over_walls = False

    # ---- reading ---------------------------------------------------------
    def addr_of(self, unit_id: int) -> Optional[int]:
        try:
            return self._addresses().get(unit_id)
        except Exception:
            return None

    def flags(self, unit_id: int, addr: Optional[int] = None) -> int:
        hit = self._flags.get(unit_id)
        if hit is not None and self.clock() - hit[1] < 120.0:
            return hit[0]                # ids restart each game: expire
        val = 0
        try:
            if addr is None:
                addr = next((u.addr for u in self.r.units()
                             if u.id == unit_id), None)
            data = self.r.src.pointer(addr + 0x10) if addr else None
            raw = self.r.src.read_or_none(data + MD_FLAGS, 1) if data else None
            if raw:
                val = sane_flags(raw[0])
        except Exception:
            val = 0
        self._flags[unit_id] = (val, self.clock())
        return val

    def resist_penalty(self, unit_id: int, addr: Optional[int] = None) -> float:
        """Read elemental/magic/physical resist stats from memory; return a
        tier penalty when a monster is immune (>= 100) or heavily resistant
        (>= 75) so vulnerable monsters are targeted first to conserve mana."""
        elem_key = getattr(self, "active_element", None)
        cache_key = (unit_id, elem_key)
        hit = self._resists.get(cache_key)
        if hit is not None and self.clock() - hit[1] < 120.0:
            return hit[0]
        pen = 0.0
        try:
            if addr is None:
                addr = self.addr_of(unit_id)
            if addr is None:
                addr = next((u.addr for u in self.r.units()
                             if u.id == unit_id), None)
            stats_fn = getattr(self.r, "stats_of", None)
            stats = stats_fn(addr) if (addr and callable(stats_fn)) else {}
            if isinstance(stats, dict) and stats:
                act_stat = (ELEMENT_RESIST_STAT.get(str(elem_key).lower())
                            if elem_key else None)
                if act_stat is not None and act_stat in stats:
                    v = int(stats.get(act_stat, 0))
                    if v >= 100:
                        pen = 3.0
                    elif v >= 75:
                        pen = 1.0
                if pen == 0.0:
                    elem = [int(stats.get(s, 0)) for s in RESIST_STATS
                            if s in stats]
                    if any(v >= 100 for v in elem):
                        imm_count = sum(1 for v in elem if v >= 100)
                        pen = 2.0 + 0.5 * max(0, imm_count - 1)
                    elif any(v >= 75 for v in elem):
                        pen = 0.5
        except Exception:
            pen = 0.0
        self._resists[cache_key] = (pen, self.clock())
        return pen

    def local_map(self):
        now = self.clock()
        if self._map_at is None or now - self._map_at > MAP_TTL:
            try:
                self._map = self.maps.local_map() if self.maps else None
            except Exception:
                self._map = None
            self._map_at = now
        return self._map

    def los(self, player_xy, target_xy) -> Optional[bool]:
        m = self.local_map()
        if m is None or target_xy is None:
            return None
        return line_clear(m.walk, m.x0, m.y0, player_xy, target_xy)

    def _note_missile_los(self, t, player_xy) -> None:
        """Once per target: what the missile collision bit (BLOCK_MISSILE)
        says where the walking map has a wall in the way -- data on whether
        Fire Ball could go over it. Not acted on (unverified)."""
        said = self.__dict__.setdefault("_missile_said", set())
        if t.unit_id in said:
            return
        said.add(t.unit_id)
        m = self.local_map()
        shot = getattr(m, "shot", None) if m is not None else None
        if shot is None or getattr(t, "world", None) is None:
            return
        clear = line_clear(shot, m.x0, m.y0, player_xy, t.world)
        logger.info("TACTICS: %s -- the walking map has a wall in the way; "
                    "the missile bit (0x4) says the shot is %s",
                    describe(t.type_id, self.flags(t.unit_id)),
                    {True: "clear", False: "blocked", None: "unknown"}[clear])

    # ---- bookkeeping -----------------------------------------------------
    def ignored(self, unit_id: int) -> bool:
        until = self._ignored.get(unit_id)
        if until is None:
            return False
        if self.clock() > until:
            del self._ignored[unit_id]
            self._moves.pop(unit_id, None)
            self._dry.pop(unit_id, None)
            self._blind.pop(unit_id, None)
            return False
        return True

    def _note_life(self, t) -> None:
        """Remember whether this unit has ever been seen losing life."""
        if t.unit_id in self._hurt:
            return
        hp = self._hp(t)
        rec = self._dry.get(t.unit_id)
        if hp >= 0 and rec is not None and hp < rec[1]:
            self._hurt.add(t.unit_id)
            self._dry.pop(t.unit_id, None)

    def phantom(self, t) -> bool:
        """Shot PHANTOM_CASTS times and never once hurt (PHANTOM_BLIND_CASTS
        when its life could never be read)."""
        if t.unit_id in self._hurt:
            return False
        rec = self._dry.get(t.unit_id)
        if rec is not None:
            return rec[0] >= tuning.get("tactics.phantom_casts",
                                        PHANTOM_CASTS)
        return self._blind.get(t.unit_id, 0) >= tuning.get(
            "tactics.phantom_blind_casts", PHANTOM_BLIND_CASTS)

    @staticmethod
    def _hp(t) -> float:
        life = getattr(t, "life", -1)
        return float(life) if life is not None and life >= 0 else t.life_pct

    def note_cast(self, t) -> None:
        hp = self._hp(t)
        rec = self._hist.get(t.unit_id)
        if rec is None or (hp >= 0 and hp < rec[1]):
            self._hist[t.unit_id] = [1.0, hp]           # progress: restart
        else:
            rec[0] += 1
        self._note_life(t)
        if hp < 0 and t.unit_id not in self._hurt:
            self._blind[t.unit_id] = self._blind.get(t.unit_id, 0) + 1
        if hp >= 0 and t.unit_id not in self._hurt:
            dry = self._dry.get(t.unit_id)
            if dry is None:
                self._dry[t.unit_id] = [1.0, hp]
            else:
                dry[0] += 1

    def no_progress(self, t) -> bool:
        rec = self._hist.get(t.unit_id)
        hp = self._hp(t)
        limit = tuning.get("tactics.no_progress_casts",
                           getattr(self, "no_progress_casts",
                                   NO_PROGRESS_CASTS))
        return (rec is not None and rec[0] >= limit
                and hp >= 0 and hp >= rec[1])

    def find_vantage(
        self,
        player_xy: Optional[Tuple[float, float]],
        target_xy: Optional[Tuple[float, float]],
    ) -> Optional[Tuple[float, float]]:
        """Pick a nearby walkable point with unobstructed line-of-sight to
        target_xy so the character flanks around pillars/doorways instead of
        walking straight into an obstacle. A caster's point is 12-18 units
        from the target and never one with CROWD_MAX monsters around it;
        with no such point, None (a melee character then walks at it)."""
        ranged = bool(getattr(self, "ranged", False))
        fallback = None if ranged else target_xy
        if player_xy is None or target_xy is None:
            return fallback
        m = self.local_map()
        if m is None:
            return fallback
        ax, ay = player_xy
        tx, ty = target_xy
        base_ang = math.atan2(ay - ty, ax - tx)
        h, w = m.walk.shape
        best_pt: Optional[Tuple[float, float]] = None
        best_dist = 1e9
        mons: List[Tuple[float, float]] = []
        if ranged:
            try:
                mons = [(u.x, u.y) for u in self.r.hostiles(max_dist=60.0)]
            except Exception:
                mons = []
        radii = tuning.get("tactics.caster_vantage_radii",
                           CASTER_VANTAGE_RADII) if ranged else \
            tuning.get("tactics.vantage_radii", VANTAGE_RADII)
        for r in radii:
            for deg in (35.0, -35.0, 65.0, -65.0, 95.0, -95.0, 130.0, -130.0, 0.0):
                ang = base_ang + math.radians(deg)
                cx_w = tx + r * math.cos(ang)
                cy_w = ty + r * math.sin(ang)
                gx = int(cx_w) - m.x0
                gy = int(cy_w) - m.y0
                if not (0 <= gx < w and 0 <= gy < h) or not m.walk[gy, gx]:
                    continue
                if math.hypot(cx_w - ax, cy_w - ay) < 2.5:
                    continue
                if mons and sum(1 for mx, my in mons
                                if math.hypot(cx_w - mx, cy_w - my)
                                <= CROWD_RADIUS) >= CROWD_MAX:
                    continue
                if line_clear(m.walk, m.x0, m.y0, (cx_w, cy_w), target_xy) is True:
                    d_me = math.hypot(cx_w - ax, cy_w - ay)
                    if d_me < best_dist:
                        best_dist = d_me
                        best_pt = (cx_w, cy_w)
        return best_pt if best_pt is not None else fallback

    def defer(self, t, sec: float) -> None:
        """Leave target `t` alone for `sec` seconds: the move to a casting
        spot failed (blocked, already there, no route)."""
        self._ignored[t.unit_id] = self.clock() + sec

    def _reposition(self, t, why: str,
                    player_xy: Optional[Tuple[float, float]] = None) -> Choice:
        n = self._moves.get(t.unit_id, 0) + 1
        self._moves[t.unit_id] = n
        self._hist.pop(t.unit_id, None)
        if n > tuning.get("tactics.max_repositions", MAX_REPOSITIONS):
            self._ignored[t.unit_id] = self.clock() + IGNORE_SEC
            logger.info("TACTICS: %s still not hit after %d moves -- leaving "
                        "it for %.0fs", describe(t.type_id,
                                                 self.flags(t.unit_id)),
                        MAX_REPOSITIONS, IGNORE_SEC)
            return Choice(t, "skip", "unreachable for now")
        vantage = self.find_vantage(player_xy, getattr(t, "world", None))
        if vantage is None and getattr(self, "ranged", False):
            # no spot at a caster's distance with a clear shot and no crowd:
            # never walk into the pack for it -- other targets meanwhile
            self._ignored[t.unit_id] = self.clock() + NO_SPOT_SEC
            logger.info("TACTICS: %s -- no spot %s with a clear shot and no "
                        "crowd: not walking in, other targets first",
                        describe(t.type_id, self.flags(t.unit_id)),
                        "12-18 away")
            return Choice(t, "skip", "no safe spot to cast from")
        return Choice(t, "move", why, vantage=vantage)

    # ---- the decision ----------------------------------------------------
    def choose(self, targets: List, player_xy: Tuple[float, float]
               ) -> Optional[Choice]:
        live = []
        for t in targets:
            if t.world is None or self.ignored(t.unit_id):
                continue
            self._note_life(t)
            if self.phantom(t):
                self._ignored[t.unit_id] = self.clock() + PHANTOM_IGNORE_SEC
                self._hist.pop(t.unit_id, None)
                blind = t.unit_id not in self._dry
                logger.info("TACTICS: %s took no damage from %d casts%s -- "
                            "not really there? leaving it for %.0fs",
                            describe(t.type_id, self.flags(t.unit_id)),
                            PHANTOM_BLIND_CASTS if blind else PHANTOM_CASTS,
                            " (its life could not be read)" if blind else "",
                            PHANTOM_IGNORE_SEC)
                continue
            live.append(t)
        if not live:
            return None
        info = []
        for t in live:
            addr = self.addr_of(t.unit_id)
            fl = self.flags(t.unit_id, addr)
            ls = self.los(player_xy, t.world)
            dist = math.hypot(t.world[0] - player_xy[0],
                              t.world[1] - player_xy[1])
            pen = self.resist_penalty(t.unit_id, addr)
            info.append((t, tier(t.type_id, fl), ls, dist, pen))
        info.sort(key=lambda r: (-(r[1] - r[4]), r[2] is False, r[3]))
        best, best_tier, best_los, _, _ = info[0]
        if best.unit_id != self._last_pick:
            self._last_pick = best.unit_id
            if best_tier > 1.0:
                logger.info("TACTICS: first %s (%.0f away%s)",
                            describe(best.type_id, self.flags(best.unit_id)),
                            info[0][3], "" if best_los is not False
                            else ", behind a wall")
        # Off screen (aimed at the screen edge): 16:03 in the Den, casts
        # at a shaman 28 tiles away flew at the edge and missed 4 times in
        # a row. Get it on screen first, like a target behind a wall.
        offscreen = getattr(best, "confidence", 1.0) < 1.0
        if best_los is False and not offscreen and \
                getattr(self, "cast_over_walls", False):
            # Blizzard falls where it is cast. The user, 2026-12-19: "the
            # Summoner was on his platform which has pillars that go along
            # the edges and a stairway leading up to it. casters can cast
            # anywhere on the platform so long as it is on screen" -- the
            # walking map called it "behind a wall" and the bot walked into
            # his pack. Casts that do no damage still move it (no_progress).
            if self.no_progress(best):
                limit = tuning.get("tactics.no_progress_casts",
                                   getattr(self, "no_progress_casts",
                                           NO_PROGRESS_CASTS))
                return self._reposition(best, f"{limit} casts, no damage: "
                                        "changing position",
                                        player_xy=player_xy)
            return Choice(best, "cast", "on screen: it falls there, walls "
                          "or not", best_tier, best_los)
        if best_los is False or offscreen:
            if best_los is False:
                self._note_missile_los(best, player_xy)
            seen = [r for r in info if r[2] is not False
                    and getattr(r[0], "confidence", 1.0) >= 1.0
                    and r[0] is not best]
            # closest first; before 2026-12-14 only within CLOSE_TILES, and
            # the bot walked round a wall for the priority target with
            # monsters in sight (23:36 live: 28 s, 9 moves, no cast)
            seen.sort(key=lambda r: r[3])
            if seen:
                t = seen[0][0]
                return Choice(t, "cast", ("in sight and close" if
                                          seen[0][3] <= CLOSE_TILES else
                                          f"in sight ({seen[0][3]:.0f} away)")
                              + " while the priority target is "
                              + ("off screen" if offscreen
                                 else "behind a wall"),
                              seen[0][1], seen[0][2])
            if offscreen and best_los is not False:
                return Choice(best, "move", "off screen: closing in",
                              best_tier, best_los)
            return self._reposition(best, "behind a wall: walking round",
                                    player_xy=player_xy)
        if self.no_progress(best):
            limit = tuning.get("tactics.no_progress_casts",
                               getattr(self, "no_progress_casts",
                                       NO_PROGRESS_CASTS))
            return self._reposition(best, f"{limit} casts, no "
                                    "damage: changing position",
                                    player_xy=player_xy)
        return Choice(best, "cast", "best target", best_tier, best_los)
