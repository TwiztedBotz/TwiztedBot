"""
Chests, weapon racks, armor stands, rocks, corpses and shrines -- from memory.

User, 2026-11-15: "We still are not opening lootable objects, IE: chests,
racks, rocks, or picking up shrines."

Objects are units of type 2. What each class is comes from the game's
objects.txt (OperateFn column; table below generated from the blizzhackers
d2data dump, 2026-11-15):
  chest      OperateFn 1 (caskets, sarcophagi) and 4 (chests; can be locked)
  container  3 (urns, baskets, jars), 5 (barrel), 14 (crates, corpses,
             hidden stashes = the "rocks", logs, jugs), 26 (bookshelves),
             51 (act 3 stashes)
  rack/stand 20 weapon rack, 19 armor stand
  shrine     2;  well 22;  quest chests 39-41, 57-59
Left out on purpose: exploding barrels (OperateFn 7), exploding chests and
traps (30), evil urns (68, they spawn monsters), and decoration ("Dummy",
braziers, fires).

Object mode: 0 = untouched, 1 = operating, 2 = open/used. A click on an
object walks the character to it and opens it; success is the mode leaving
0. ObjectData (unit+0x10) +0x08 is the "interact type": for a shrine its
type (1 refill .. 22 poison), for a chest flags 0x80 locked / 0x04 trapped
(layout as published by the d2go project; checked live by the remote
`objects` command before relying on it -- an unreadable type is "unknown").
"""

from __future__ import annotations

import json
import math
import os
import time
from collections import Counter
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Tuple

from ..logkit import get_logger
from .d2r import U_DATA, UNIT_OBJECT, UNIT_TILE

logger = get_logger("memory.d2r_objects")

OD_INTERACT = 0x08
LOCKED, TRAPPED = 0x80, 0x04

SHRINE_NAMES = {
    1: "refill", 2: "health", 3: "mana", 4: "hp exchange", 5: "mana exchange",
    6: "armor", 7: "combat", 8: "resist fire", 9: "resist cold",
    10: "resist lightning", 11: "resist poison", 12: "skill",
    13: "mana regen", 14: "stamina", 15: "experience", 16: "unknown",
    17: "portal", 18: "gem", 19: "fire", 20: "monster", 21: "explosive",
    22: "poison"}
# never: they hurt (fire, explosive, poison), spawn a champion pack
# (monster), waste time (portal) or trade life for mana and back
SHRINE_SKIP = {4, 5, 16, 17, 19, 20, 21, 22}
SHRINE_RESTORE = {1, 2, 3}          # worth it only when something is missing
SHRINE_BUFF = {6, 7, 8, 9, 10, 11, 12, 13, 14, 15}
BUFF_SEC = 90.0                     # do not overwrite experience/skill early

OPEN_KINDS = ("chest", "container", "rack", "stand", "quest")
CLICK_RANGE = 14.0                  # world units: close enough to just click
WP_CLICK_RANGE = 8.0                # closer for waypoints before clicking
WP_CLICK_UPS = (22, 40, 10)
OBJ_UP_1080 = 22                    # px above the ground point (the sprite)
OBJECT_CLICK_UPS = (OBJ_UP_1080, 55, 95)   # one per try, taller after a miss
MAX_TRIES = 2

OBJECTS: Dict[int, Tuple[str, str]] = {
    1: ('chest', 'Casket'),
    2: ('shrine', 'Shrine'),
    3: ('chest', 'Casket'),
    4: ('container', 'LargeUrn'),
    5: ('chest', 'chest'),
    6: ('chest', 'chest'),
    7: ('container', 'Barrel'),
    9: ('container', 'Urn'),
    46: ('container', 'Crate'),
    50: ('chest', 'Casket'),
    51: ('chest', 'Casket'),
    52: ('container', 'Urn'),
    53: ('chest', 'Casket'),
    54: ('container', 'RogueCorpse'),
    55: ('container', 'RogueCorpse'),
    56: ('container', 'RogueCorpse'),
    57: ('container', 'CorpseOnStick'),
    58: ('container', 'CorpseOnStick'),
    77: ('shrine', 'Shrine'),
    79: ('chest', 'Casket'),
    81: ('shrine', 'Shrine'),
    83: ('shrine', 'Shrine'),
    84: ('shrine', 'Shrine'),
    85: ('shrine', 'Shrine'),
    86: ('shrine', 'stele,magic shrine, stone, d'),
    87: ('chest', 'Chest3'),
    88: ('chest', 'Chest3'),
    89: ('chest', 'Sarcophagus'),
    93: ('shrine', 'Shrine'),
    94: ('container', 'LargeUrn'),
    95: ('container', 'LargeUrn'),
    96: ('shrine', 'Shrine'),
    97: ('shrine', 'Shrine'),
    104: ('stand', 'ArmorStand'),
    105: ('stand', 'ArmorStand'),
    106: ('rack', 'WeaponRack'),
    107: ('rack', 'WeaponRack'),
    109: ('shrine', 'Shrine'),
    111: ('well', 'well'),
    113: ('well', 'well'),
    115: ('well', 'well'),
    116: ('shrine', 'Shrine'),
    118: ('well', 'Well'),
    120: ('shrine', 'healthshrine, act 3, dungeun'),
    123: ('shrine', 'Shrine'),
    124: ('shrine', 'Shrine'),
    125: ('container', 'hidden stash'),
    126: ('container', 'skull pile'),
    127: ('container', 'hidden stash'),
    128: ('container', 'hidden stash'),
    130: ('well', 'Well'),
    132: ('well', 'Well'),
    133: ('shrine', 'shrine'),
    134: ('shrine', 'shrine'),
    135: ('shrine', 'shrine'),
    136: ('shrine', 'shrine'),
    137: ('well', 'Well'),
    138: ('well', 'Well'),
    139: ('chest', 'chest'),
    140: ('chest', 'chest'),
    141: ('chest', 'chest'),
    142: ('container', 'jug'),
    143: ('container', 'jug'),
    144: ('chest', 'chest'),
    146: ('chest', 'chest'),
    147: ('chest', 'chest'),
    148: ('chest', 'chest'),
    150: ('shrine', 'shrine'),
    151: ('shrine', 'shrine'),
    154: ('container', 'corpse'),
    155: ('container', 'hidden stash'),
    158: ('container', 'skeleton'),
    159: ('container', 'hidden stash'),
    163: ('container', 'hiding spot'),
    164: ('shrine', 'Shrine'),
    165: ('shrine', 'Shrine'),
    166: ('shrine', 'Shrine'),
    167: ('shrine', 'Shrine'),
    168: ('shrine', 'Shrine'),
    169: ('container', 'hollow log'),
    170: ('shrine', 'Shrine'),
    171: ('container', 'skeleton'),
    172: ('shrine', 'Shrine'),
    173: ('shrine', 'Shrine'),
    174: ('container', 'loose rock'),
    175: ('container', 'loose boulder'),
    176: ('chest', 'chest'),
    177: ('chest', 'chest'),
    178: ('container', 'GuardCorpse'),
    179: ('container', 'bookshelf'),
    180: ('container', 'bookshelf'),
    181: ('chest', 'chest'),
    182: ('container', 'coffin'),
    183: ('chest', 'chest'),
    184: ('shrine', 'Shrine'),
    185: ('container', 'stash'),
    186: ('container', 'stash'),
    187: ('container', 'stash'),
    188: ('container', 'stash'),
    190: ('shrine', 'Shrine'),
    191: ('shrine', 'Shrine'),
    197: ('shrine', 'Shrine'),
    198: ('chest', 'chest'),
    199: ('shrine', 'Shrine'),
    200: ('shrine', 'Shrine'),
    201: ('shrine', 'Shrine'),
    202: ('shrine', 'Shrine'),
    203: ('container', 'stash'),
    204: ('container', 'stash'),
    205: ('container', 'stash'),
    206: ('shrine', 'Shrine'),
    208: ('container', 'Basket'),
    209: ('container', 'Basket'),
    223: ('container', 'cocoon'),
    224: ('container', 'cocoon'),
    225: ('container', 'skullpile'),
    226: ('shrine', 'Shrine'),
    231: ('shrine', 'Shrine'),
    232: ('shrine', 'Shrine'),
    236: ('shrine', 'Shrine'),
    239: ('container', 'body'),
    240: ('chest', 'chest'),
    241: ('chest', 'chest'),
    242: ('chest', 'chest'),
    243: ('chest', 'chest'),
    244: ('container', 'ratnest'),
    246: ('chest', 'ratnest'),
    249: ('shrine', 'manashrine'),
    260: ('shrine', 'Shrine'),
    262: ('shrine', 'Shrine'),
    263: ('shrine', 'Shrine'),
    264: ('shrine', 'Shrine'),
    265: ('shrine', 'Shrine'),
    266: ('container', 'goo pile'),
    270: ('container', 'corpse'),
    271: ('container', 'corpse'),
    272: ('container', 'corpse'),
    274: ('container', 'hidden stash'),
    275: ('shrine', 'Shrine'),
    276: ('shrine', 'Shrine'),
    277: ('shrine', 'Shrine'),
    278: ('shrine', 'Shrine'),
    279: ('shrine', 'Shrine'),
    280: ('shrine', 'Shrine'),
    281: ('shrine', 'Shrine'),
    282: ('shrine', 'Shrine'),
    284: ('chest', 'sarcophagus'),
    299: ('shrine', 'magic shrine'),
    300: ('shrine', 'magic shrine'),
    301: ('shrine', 'maggot well health'),
    302: ('shrine', 'manashrine'),
    303: ('shrine', 'magic shrine'),
    314: ('container', 'dead guard'),
    315: ('container', 'dead guard'),
    316: ('container', 'dead guard'),
    317: ('container', 'dead guard'),
    319: ('shrine', 'healthwell, act 2, arcane'),
    320: ('shrine', 'manashrine'),
    322: ('well', 'Well'),
    325: ('shrine', 'magic shrine'),
    326: ('container', 'dead body'),
    329: ('chest', 'chest'),
    330: ('chest', 'chest'),
    331: ('chest', 'chest'),
    332: ('chest', 'chest'),
    333: ('chest', 'chest'),
    334: ('chest', 'chest'),
    335: ('chest', 'chest'),
    336: ('chest', 'chest'),
    343: ('shrine', 'Shrine'),
    344: ('shrine', 'Shrine'),
    354: ('quest', 'chest'),
    355: ('quest', 'chest'),
    356: ('quest', 'chest'),
    360: ('container', 'RockPIle'),
    361: ('shrine', 'magic shrine'),
    362: ('container', 'basket'),
    363: ('container', 'HungSkeleton'),
    365: ('chest', 'casket'),
    372: ('container', 'BoneChest'),
    387: ('chest', 'chest'),
    388: ('chest', 'casket'),
    389: ('chest', 'chest'),
    390: ('chest', 'chest'),
    391: ('chest', 'chest'),
    397: ('chest', 'chest'),
    405: ('quest', 'chest'),
    406: ('quest', 'chest'),
    407: ('quest', 'chest'),
    414: ('chest', 'chestR'),
    415: ('shrine', 'Shrine3wilderness'),
    416: ('shrine', 'Shrine2wilderness'),
    417: ('chest', 'hiddenstash'),
    419: ('chest', 'barrel wilderness'),
    420: ('container', 'barrel wilderness'),
    421: ('chest', 'woodchestL'),
    422: ('shrine', 'Shrine3wilderness'),
    423: ('shrine', 'manashrine'),
    424: ('shrine', 'healthshrine'),
    425: ('chest', 'burialchestL'),
    426: ('chest', 'burialchestR'),
    427: ('well', 'well'),
    428: ('shrine', 'Shrine2wilderness'),
    429: ('shrine', 'Shrine2wilderness'),
    431: ('chest', 'ChestL'),
    432: ('chest', 'woodchestR'),
    433: ('chest', 'ChestSL'),
    434: ('chest', 'ChestSR'),
    444: ('container', 'jar1'),
    445: ('container', 'jar2'),
    446: ('container', 'jar3'),
    449: ('chest', 'animated skulland rockpile'),
    451: ('container', 'pileofskullsandrocks'),
    456: ('chest', 'chest'),
    464: ('chest', 'hidden stash'),
    465: ('shrine', 'healthshrine'),
    466: ('shrine', 'manashrine'),
    468: ('container', 'icecavejar1'),
    469: ('container', 'icecavejar2'),
    470: ('container', 'icecavejar3'),
    471: ('container', 'icecavejar4'),
    472: ('container', 'icecavejar4'),
    473: ('shrine', 'icecaveshrine2'),
    478: ('chest', 'deadbarbarian'),
    480: ('shrine', 'icecaveshrine2'),
    484: ('shrine', 'manashrine'),
    485: ('shrine', 'healthshrine'),
    486: ('chest', 'tomb1'),
    487: ('chest', 'tomb2'),
    488: ('chest', 'tomb3'),
    489: ('shrine', 'magic shrine'),
    492: ('shrine', 'manashrine'),
    493: ('shrine', 'healthshrine'),
    494: ('well', 'well'),
    496: ('shrine', 'magic shrine'),
    498: ('shrine', 'magic shrine'),
    499: ('well', 'well'),
    500: ('shrine', 'magic shrine2'),
    501: ('chest', 'object1'),
    502: ('chest', 'woodchestL'),
    503: ('chest', 'woodchestR'),
    504: ('shrine', 'magic shrine'),
    505: ('chest', 'woodchest2L'),
    506: ('chest', 'woodchest2R'),
    510: ('shrine', 'magic shrine'),
    513: ('shrine', 'magic shrine'),
    514: ('well', 'well'),
    517: ('chest', 'object1'),
    518: ('chest', 'object2'),
    520: ('well', 'well'),
    521: ('shrine', 'magic shrine'),
    522: ('shrine', 'healthshrine'),
    523: ('shrine', 'manashrine'),
    525: ('chest', 'tomb1L'),
    526: ('chest', 'tomb2L'),
    527: ('chest', 'tomb3L'),
    530: ('chest', 'tomb1'),
    531: ('chest', 'tomb1L'),
    532: ('chest', 'tomb2'),
    533: ('chest', 'tomb2L'),
    534: ('chest', 'tomb3'),
    535: ('chest', 'tomb3L'),
    541: ('chest', 'deadperson'),
    542: ('chest', 'groundtomb'),
    545: ('chest', 'groundtombL'),
    546: ('chest', 'deadperson2'),
    549: ('rack', 'eweaponrackR'),
    550: ('rack', 'eweaponrackL'),
    551: ('stand', 'earmorstandR'),
    552: ('stand', 'earmorstandL'),
    557: ('chest', 'deadperson2'),
}


# waypoints (OperateFn 23): mode 0 = not activated yet. A click activates it
# and opens the waypoint menu, which the bot closes again.
WAYPOINTS = (119, 145, 156, 157, 237, 238, 288, 323, 324, 398, 402, 430,
             495, 497, 512, 540)
for _wp in WAYPOINTS:
    OBJECTS[_wp] = ("waypoint", "Waypoint")


@dataclass
class WorldObject:
    addr: int
    cls: int
    id: int
    mode: int
    x: float
    y: float
    interact: int = -1              # -1: not read

    @property
    def kind(self) -> Optional[str]:
        k = OBJECTS.get(self.cls)
        return k[0] if k else None

    @property
    def name(self) -> str:
        k = OBJECTS.get(self.cls)
        return k[1] if k else f"object {self.cls}"

    @property
    def shrine_type(self) -> Optional[int]:
        if self.kind != "shrine" or not 1 <= self.interact <= 22:
            return None
        return self.interact

    def describe(self) -> str:
        if self.kind == "shrine":
            st = self.shrine_type
            return (f"{SHRINE_NAMES[st]} shrine" if st
                    else f"shrine (type {self.interact})")
        extra = []
        if self.kind in ("chest", "quest") and self.interact > 0:
            if self.interact & LOCKED:
                extra.append("locked")
            if self.interact & TRAPPED:
                extra.append("trapped")
        return self.name + (f" ({', '.join(extra)})" if extra else "")


@dataclass
class Situation:
    hp_pct: float = 100.0
    mana_pct: float = 100.0
    stamina_pct: float = 100.0
    keys: int = 0
    buff_until: float = 0.0          # monotonic time the last buff ends


def worth_it(o: WorldObject, s: Situation, now: float) -> Tuple[bool, str]:
    """Should the bot use/open this object? (decision, reason)"""
    if o.mode != 0:
        return False, "already open"
    kind = o.kind
    if kind is None:
        return False, "not lootable"
    if kind in OPEN_KINDS:
        if o.interact > 0 and o.interact & LOCKED and s.keys <= 0:
            return False, "locked and no keys"
        if o.interact > 0 and o.interact & TRAPPED and s.hp_pct < 70:
            return False, "trapped and life under 70%"
        return True, kind
    if kind == "waypoint":
        return True, "waypoint not activated yet"
    if kind == "well":
        # 14:2x: out of stamina, the bot ran past a well
        if s.hp_pct < 80 or s.mana_pct < 60 or s.stamina_pct < 40:
            return True, "well: refills life, mana and stamina"
        return False, "well: nothing to refill"
    if kind == "shrine":
        st = o.shrine_type
        if st is None:
            # type unreadable: most shrines help, four hurt -- only at
            # good life
            if s.hp_pct >= 80:
                return True, "shrine of unknown type (life is good)"
            return False, "shrine of unknown type, life under 80%"
        if st in SHRINE_SKIP:
            return False, f"{SHRINE_NAMES[st]} shrine: never"
        if st in SHRINE_RESTORE:
            low = (s.hp_pct < 85 if st == 2 else s.mana_pct < 70 if st == 3
                   else s.hp_pct < 85 or s.mana_pct < 70)
            return (low, f"{SHRINE_NAMES[st]} shrine"
                    + ("" if low else ": nothing to restore"))
        if st in SHRINE_BUFF:
            if now < s.buff_until and st != 15:
                return False, (f"{SHRINE_NAMES[st]} shrine: a better buff "
                               "is still running")
            return True, f"{SHRINE_NAMES[st]} shrine"
        return True, f"{SHRINE_NAMES.get(st, st)} shrine"
    return False, kind


class MemObjects:
    """Open chests/racks/rocks and use shrines near the character."""

    def __init__(self, reader, input_ctl, nav=None,
                 threats: Optional[Callable[[], list]] = None,
                 interrupted: Optional[Callable[[], bool]] = None,
                 situation: Optional[Callable[[], Situation]] = None,
                 in_town: Optional[Callable[[], bool]] = None,
                 log_path: Optional[str] = None,
                 sleep: Callable[[float], None] = time.sleep,
                 grab: Optional[Callable[[], object]] = None):
        self.r = reader
        # screenshot of the waypoint menu the first times it opens: its
        # layout is what waypoint travel will click (not built yet)
        self.grab = grab
        self._wp_shots = 0
        # (screenshot, level) -> learn which waypoints are active
        self.on_waypoint_menu: Optional[Callable] = None
        self.on_waypoint_activated: Optional[Callable[[Optional[int]], None]] = None
        self.input = input_ctl
        self.nav = nav
        self.threats = threats or (lambda: [])
        self.interrupted = interrupted or (lambda: False)
        self.situation = situation or (lambda: Situation())
        self.in_town = in_town or (lambda: False)
        self.sleep = sleep
        self.log_path = log_path or os.path.join("logs",
                                                 "object_decisions.jsonl")
        self.opened = 0
        self.buff_until = 0.0
        self._given_up: set = set()
        self._logged: set = set()
        self._wp_tries: Counter = Counter()
        self._game = None

    # ---- reading -------------------------------------------------------

    def objects(self) -> List[WorldObject]:
        out = []
        for u in self.r.units((UNIT_OBJECT,), with_stats=False):
            if u.cls not in OBJECTS:
                continue
            interact = -1
            data = self.r.src.pointer(u.addr + U_DATA)
            raw = self.r.src.read_or_none(data, 0x10) if data else None
            if raw and len(raw) > OD_INTERACT:
                interact = raw[OD_INTERACT]
            out.append(WorldObject(u.addr, u.cls, u.id, u.mode, u.x, u.y,
                                   interact))
        return out

    def _record(self, o: WorldObject, decision: str, reason: str) -> None:
        key = (o.id, decision)
        if key in self._logged:
            return
        self._logged.add(key)
        try:
            os.makedirs(os.path.dirname(self.log_path) or ".", exist_ok=True)
            with open(self.log_path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps({
                    "t": time.strftime("%Y-%m-%d %H:%M:%S"), "cls": o.cls,
                    "id": o.id, "name": o.name, "kind": o.kind,
                    "mode": o.mode, "interact": o.interact,
                    "decision": decision, "reason": reason}) + "\n")
        except OSError:
            pass

    def candidates(self, radius: float = 30.0) -> List[WorldObject]:
        p = self.r.player()
        if p is None:
            return []
        s = self.situation()
        s.buff_until = max(s.buff_until, self.buff_until)
        now = time.monotonic()
        wp_radius = max(radius, 45.0)
        container_radius = min(radius, CLICK_RANGE)
        out = []
        for o in self.objects():
            if o.id in self._given_up:
                continue
            lim = (wp_radius if o.kind == "waypoint"
                   else container_radius if o.kind == "container"
                   else radius)
            if math.hypot(o.x - p.x, o.y - p.y) > lim:
                continue
            ok, why = worth_it(o, s, now)
            if ok:
                out.append(o)
            elif o.mode == 0:
                self._record(o, "skip", why)
        out.sort(key=lambda o: (0 if o.kind == "waypoint" else 1,
                                math.hypot(o.x - p.x, o.y - p.y)))
        return out

    def _notify_waypoint_activated(self) -> None:
        if callable(self.on_waypoint_activated):
            level = None
            try:
                level = self.nav.area() if self.nav is not None else None
            except Exception:
                level = None
            try:
                self.on_waypoint_activated(level)
            except Exception as exc:
                logger.debug("waypoint activated callback failed: %s", exc)

    def _sync_game(self) -> None:
        game = getattr(self.nav, "_game", None)
        if game != self._game:
            self._given_up.clear()          # unit ids restart every game
            self._logged.clear()
            self._wp_tries.clear()
            self._game = game

    def _mode(self, oid: int) -> Optional[int]:
        for u in self.r.units((UNIT_OBJECT,), with_stats=False):
            if u.id == oid:
                return u.mode
        return None

    # ---- using ---------------------------------------------------------

    def activate_waypoint(self, max_dist: float = 160.0) -> bool:
        """Walk to and activate any loaded unactivated waypoint (mode == 0).
        Also notifies if an already-active waypoint (mode != 0) is loaded."""
        self._sync_game()
        try:
            if self.in_town():
                return False
        except Exception:
            pass
        p = self.r.player()
        if p is None:
            return False
        try:
            units = list(self.r.units((UNIT_OBJECT,), with_stats=False))
        except Exception:
            units = []
        wps = [u for u in units if u.cls in WAYPOINTS]
        if any(u.mode != 0 for u in wps):
            self._notify_waypoint_activated()
            return False
        unlit = [u for u in wps
                 if u.mode == 0 and u.id not in self._given_up
                 and math.hypot(u.x - p.x, u.y - p.y) <= max_dist]
        if not unlit:
            return False
        u = min(unlit, key=lambda item: math.hypot(item.x - p.x, item.y - p.y))
        d = math.hypot(u.x - p.x, u.y - p.y)
        if d > WP_CLICK_RANGE:
            if self.nav is None:
                return False
            res = self.nav.move_toward((u.x, u.y), why="to the waypoint")
            return bool(getattr(res, "moved", False))
        o = WorldObject(u.addr, u.cls, u.id, u.mode, u.x, u.y)
        changed = False
        for up in WP_CLICK_UPS:
            if self.interrupted():
                return False
            p_cur = self.r.player()
            if p_cur is None:
                return False
            sx, sy = self.r.world_to_screen(u.x, u.y, p_cur.x, p_cur.y)
            sy -= int(up * self.r.screen_h / 1080)
            self.input.click(int(sx), int(sy), button="left")
            for _ in range(int(1.8 / 0.1)):
                self.sleep(0.1)
                m = self._mode(u.id)
                if m is None or m != 0:
                    changed = True
                    break
            if changed:
                break
        if changed:
            self.sleep(0.4)
            self._waypoint_shot(o)
            self.input.press_key("space")
            self.sleep(0.3)
            self._notify_waypoint_activated()
            self.opened += 1
            self._record(o, "used", "waypoint activated")
            logger.info("[OBJECT] Waypoint activated at %.0f,%.0f", o.x, o.y)
            return True
        self._wp_tries[u.id] += 1
        if self._wp_tries[u.id] >= 3:
            self._give_up(o, "did not activate after 3 attempts")
        return False

    def sweep(self, max_objects: int = 8, budget_sec: float = 25.0,
              radius: float = 30.0) -> int:
        """Open/use everything worth it within `radius`. Returns how many."""
        self._sync_game()
        try:
            if self.in_town():
                return 0
        except Exception:
            pass
        deadline = time.monotonic() + budget_sec
        tries: Counter = Counter()
        done = 0
        containers_opened = 0
        while done < max_objects and time.monotonic() < deadline:
            if self.interrupted() or self.input.yield_if_priority():
                break
            if self.threats():
                logger.info("objects: monsters in range -- stopping")
                break
            todo = [o for o in self.candidates(radius)
                    if tries[o.id] < MAX_TRIES
                    and not (o.kind == "container" and containers_opened >= 3)]
            if not todo:
                break
            o = todo[0]
            p = self.r.player()
            if p is None:
                break
            d = math.hypot(o.x - p.x, o.y - p.y)
            click_range = WP_CLICK_RANGE if o.kind == "waypoint" else CLICK_RANGE
            if d > click_range and self.nav is not None:
                res = self.nav.move_toward((o.x, o.y), why="object")
                if not getattr(res, "moved", False):
                    if o.kind == "waypoint":
                        break
                    tries[o.id] += 1
                    if tries[o.id] >= MAX_TRIES:
                        self._give_up(o, "cannot walk there")
                continue
            ok, why = worth_it(o, self.situation(), time.monotonic())
            # a tall sprite (barrel, jar, shrine) is not at +22 px: the
            # second click aims higher (2026-12-20: 18x 'did not open after
            # 2 clicks', both at the same point)
            ups = OBJECT_CLICK_UPS
            up = ups[min(tries[o.id], len(ups) - 1)]
            sx, sy = self.r.world_to_screen(o.x, o.y, p.x, p.y)
            sy -= int(up * self.r.screen_h / 1080)
            logger.info("[OBJECT] %s at %.0f,%.0f, %.0f away (%s) +%dpx",
                        o.describe(), o.x, o.y, d, why, up)
            self.input.click(int(sx), int(sy), button="left")
            changed = False
            for _ in range(int(3.5 / 0.1)):
                self.sleep(0.1)
                m = self._mode(o.id)
                if m is None or m != 0:
                    changed = True
                    break
            if o.kind == "waypoint":
                self.sleep(0.4)
                self._waypoint_shot(o)
                self.input.press_key("space")       # close the waypoint menu
                self.sleep(0.3)
            if changed:
                done += 1
                self.opened += 1
                if o.kind == "container":
                    containers_opened += 1
                if o.shrine_type in (12, 15):
                    self.buff_until = time.monotonic() + BUFF_SEC
                if o.kind == "waypoint":
                    self._notify_waypoint_activated()
                self._record(o, "used", why)
                logger.info("[OBJECT]   %s", {"shrine": "used", "well": "used",
                                               "waypoint": "activated"}.get(
                                                   o.kind, "opened"))
                self.sleep(0.4)              # let the drop land
            else:
                tries[o.id] += 1
                if tries[o.id] >= MAX_TRIES:
                    self._give_up(o, "did not open after 2 clicks")
        return done

    # ---- quest objects (bot/quests.py) ---------------------------------

    def find(self, classes) -> List[WorldObject]:
        """Objects of the given classes (any mode, not only the lootable
        ones in OBJECTS), nearest first."""
        classes = set(classes)
        p = self.r.player()
        out = [WorldObject(u.addr, u.cls, u.id, u.mode, u.x, u.y)
               for u in self.r.units((UNIT_OBJECT,), with_stats=False)
               if u.cls in classes]
        if p is not None:
            out.sort(key=lambda o: math.hypot(o.x - p.x, o.y - p.y))
        return out

    # px above the object's ground point to click: a quest object's sprite
    # (a tree, a standing stone, a cage on a pole) is taller than a chest,
    # so each try aims higher until its mode changes
    QUEST_CLICK_UPS = (22, 55, 95)

    def operate(self, o: WorldObject, wait: float = 3.0) -> bool:
        """Click a quest object the character stands next to; True once its
        mode leaves the one it had (used / lit / opened)."""
        k = self.r.screen_h / 1080.0
        for up in self.QUEST_CLICK_UPS:
            if self.interrupted():
                return False
            p = self.r.player()
            if p is None:
                return False
            sx, sy = self.r.world_to_screen(o.x, o.y, p.x, p.y)
            logger.info("[QUEST] click %s (class %d, mode %d) at %.0f,%.0f "
                        "+%dpx", o.name, o.cls, o.mode, o.x, o.y, up)
            self.input.click(int(sx), int(sy - up * k), button="left")
            end = time.monotonic() + wait
            while time.monotonic() < end:
                self.sleep(0.1)
                m = self._mode(o.id)
                if m is None or m != o.mode:
                    return True
        return False

    def operate_once(self, o: WorldObject, up: int,
                     wait: float = 1.2) -> bool:
        """One click on a quest object at `up` px above its ground point;
        True if its mode changed (the Cairn Stones: lit)."""
        k = self.r.screen_h / 1080.0
        p = self.r.player()
        if p is None:
            return False
        sx, sy = self.r.world_to_screen(o.x, o.y, p.x, p.y)
        logger.info("[QUEST] click %s (class %d, mode %d) at %.0f,%.0f "
                    "+%dpx", o.name, o.cls, o.mode, o.x, o.y, up)
        self.input.click(int(sx), int(sy - up * k), button="left")
        end = time.monotonic() + wait
        while time.monotonic() < end:
            self.sleep(0.1)
            m = self._mode(o.id)
            if m is None or m != o.mode:
                return True
        return False

    def enter(self, o: WorldObject, arrived: Callable[[], bool],
              wait: float = 6.0) -> bool:
        """Click a portal object until `arrived()` (the area changed)."""
        k = self.r.screen_h / 1080.0
        for up in (40, 70, 15):
            if self.interrupted():
                return False
            p = self.r.player()
            if p is None:
                return False
            sx, sy = self.r.world_to_screen(o.x, o.y, p.x, p.y)
            logger.info("[QUEST] take the portal (class %d) at %.0f,%.0f "
                        "+%dpx", o.cls, o.x, o.y, up)
            self.input.click(int(sx), int(sy - up * k), button="left")
            end = time.monotonic() + wait
            while time.monotonic() < end:
                self.sleep(0.2)
                if arrived():
                    return True
        return False

    def _waypoint_shot(self, o: WorldObject) -> None:
        if self.grab is None:
            return
        try:
            img = self.grab()
            if img is None:
                return
            if callable(self.on_waypoint_menu):
                level = None
                try:
                    level = self.nav.area() if self.nav is not None else None
                except Exception:
                    level = None
                self.on_waypoint_menu(img, level)
            if self._wp_shots >= 3:
                return
            import cv2
            os.makedirs("logs", exist_ok=True)
            path = os.path.join("logs", time.strftime("%H%M%S") +
                                f"_waypoint_menu_{o.cls}.png")
            cv2.imwrite(path, img)
            self._wp_shots += 1
            logger.info("[OBJECT]   waypoint menu saved: %s", path)
        except Exception as exc:
            logger.debug("waypoint screenshot failed: %s", exc)

    def _give_up(self, o: WorldObject, why: str) -> None:
        self._given_up.add(o.id)
        self._record(o, "failed", why)
        logger.info("[OBJECT]   %s: %s -- leaving it", o.describe(), why)

    def dump(self, radius: float = 60.0) -> List[dict]:
        """Every object (and warp tile: cave entrances) near the player, for
        the remote `objects` command (and for checking the interact byte
        live)."""
        p = self.r.player()
        out = []
        for u in self.r.units((UNIT_OBJECT, UNIT_TILE), with_stats=False):
            if p is not None and math.hypot(u.x - p.x, u.y - p.y) > radius:
                continue
            data = self.r.src.pointer(u.addr + U_DATA)
            raw = self.r.src.read_or_none(data, 0x10) if data else None
            k = OBJECTS.get(u.cls)
            out.append({"type": u.type if hasattr(u, "type") else None,
                        "cls": u.cls, "id": u.id, "mode": u.mode,
                        "name": k[1] if k else None,
                        "kind": k[0] if k else None,
                        "x": round(u.x, 1), "y": round(u.y, 1),
                        "data16": raw.hex() if raw else None})
        return out
