"""
Loot from memory: ground items come from the unit list (type 4 with a room),
their quality and flags from ItemData, their kind from their stat list. The
bot walks to the item and clicks it; success is confirmed by the item
leaving the ground list.

Why: on 2026-11-15 the label detector read grey ROCKS in Blood Moor as
"socketed grey" item labels and spent 4-13 s per loot step clicking them,
while the real items (seen in memory a few tiles away) stayed on the
ground.

What it knows today (verified on carried items 2026-11-15):
  ItemData +0x00 u32 quality  1 low, 2 normal, 3 superior, 4 magic,
                              5 set, 6 rare, 7 unique, 8 crafted
  ItemData +0x18 u32 flags    0x10 identified, 0x800 socketed,
                              0x400000 ethereal, 0x4000000 runeword
What it does not know yet: the item's base code/name (needs the items
table), so the kind comes from its stats: defense -> armor, damage ->
weapon, gold -> gold, everything else (potions, scrolls, gems, runes,
jewellery, charms, keys) -> misc.

Every decision is appended to logs/loot_decisions.jsonl -- the raw material
for reviewing (and later learning) what is worth picking up.
"""

from __future__ import annotations

import json
import math
import os
import time
from collections import Counter
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Tuple

from ..belt_plan import BeltView, landing_column, pickup_decision
from ..diagnostics import app_dir
from ..logkit import get_logger
from .d2r import D2RReader, U_DATA, UNIT_ITEM

logger = get_logger("memory.d2r_loot")


def _potion_kind(cls: int) -> Optional[str]:
    """'hp' / 'mp' / 'rv' for a potion class, else None."""
    try:
        from .d2r_items import item_info
        return item_info(cls).potion
    except Exception:
        return None

ID_QUALITY, ID_FLAGS = 0x00, 0x18
Q_LOW, Q_NORMAL, Q_SUPERIOR, Q_MAGIC = 1, 2, 3, 4
Q_SET, Q_RARE, Q_UNIQUE, Q_CRAFTED = 5, 6, 7, 8
QUALITY_NAMES = {1: "low", 2: "normal", 3: "superior", 4: "magic", 5: "set",
                 6: "rare", 7: "unique", 8: "crafted"}
F_IDENTIFIED, F_SOCKETED = 0x10, 0x800
F_ETHEREAL, F_RUNEWORD = 0x400000, 0x4000000

STAT_GOLD = 14
STAT_DEFENSE = 31
WEAPON_STATS = {21, 22, 23, 24, 159, 160}

PICK_RANGE = 4.5          # world units: close enough to click the item
ITEM_LIFT_1080 = 8        # px above the ground point (the item sprite)
MAX_TRIES = 2
# Valuables (runes, uniques, sets, charms, jewels) get more: a Ral was left
# on the ground 2026-12-14 and a Tal 2026-12-18 09:26 ET (Tower Cellar
# Level 5, two clicks each, then "could not pick it up -- leaving it" for
# the rest of the game; the potions, an armor, a bow and a weapon rack at
# the same spot failed the same minute). Each try clicks a different spot
# of the item; from the third, a character standing on the item steps off
# it first (its own sprite is drawn over the item); a valuable that still
# stays is screenshotted and tried again later in the game.
VALUABLE_TRIES = 6
PICK_SPOTS_1080 = ((0, 0), (0, -16), (0, 14), (-20, -4), (20, -4), (0, -30))
STEP_OFF_DIST = 2.0       # nearer than this, the character covers the item
STEP_OFF_TO = 3.5         # ... and steps this far from it (in click range)
VALUABLE_RETRY_SEC = 30.0
VALUABLE_ROUNDS = 3       # rounds of VALUABLE_TRIES per game
VALUABLE_TYPES = {75, 58, 83, 84, 85}   # rune, jewel, charms (small..grand)


@dataclass
class GroundItem:
    addr: int
    cls: int
    id: int
    x: float
    y: float
    quality: int = 0
    flags: int = 0
    stats: Dict[int, int] = field(default_factory=dict)
    layered: Dict[Tuple[int, int], int] = field(default_factory=dict)

    @property
    def kind(self) -> str:
        if STAT_GOLD in self.stats:
            return "gold"
        if STAT_DEFENSE in self.stats:
            return "armor"
        if WEAPON_STATS & set(self.stats):
            return "weapon"
        return "misc"

    @property
    def socketed(self) -> bool:
        return bool(self.flags & F_SOCKETED)

    @property
    def ethereal(self) -> bool:
        return bool(self.flags & F_ETHEREAL)

    @property
    def sockets(self) -> int:
        return int(self.stats.get(194, 0) or 0)

    def describe(self) -> str:
        q = QUALITY_NAMES.get(self.quality, f"q{self.quality}")
        extra = []
        if self.socketed:
            s = self.sockets
            extra.append(f"{s}os" if s else "socketed")
        if self.ethereal:
            extra.append("eth")
        if STAT_DEFENSE in self.stats:
            extra.append(f"def {self.stats[STAT_DEFENSE]}")
        if STAT_GOLD in self.stats:
            extra.append(f"{self.stats[STAT_GOLD]} gold")
        return f"{q} {self.kind} #{self.cls}" + (
            f" ({', '.join(extra)})" if extra else "")


# Never worth a trip to the ground for this character: arrows and bolts
# (no bow; a Rogue merc needs no ammunition) and throwing potions (they
# sold for 0 gold, 15:05). Item types from the items table.
SKIP_TYPES = {5, 6, 38}


QUEST_ITEM_TYPE = 39          # items.txt type "ques"


def _is_quest_item(cls: int) -> bool:
    try:
        from .d2r_items import item_info
        return item_info(cls).type == QUEST_ITEM_TYPE
    except Exception:
        return False


def default_rule(item: GroundItem, char_level: int = 1) -> Optional[str]:
    """Return a reason to pick the item up, or None to leave it."""
    try:
        from .d2r_items import item_info
        if item_info(item.cls).type in SKIP_TYPES:
            return None
    except Exception:
        pass
    try:
        from .d2r_items import item_info
        from ..gear import QUEST_ITEM_CODES
        if item_info(item.cls).code in QUEST_ITEM_CODES:
            return "quest item"
    except Exception:
        pass
    k = item.kind
    if k == "gold":
        return "gold"
    if k == "misc":
        return "misc (potion/scroll/gem/rune/jewellery/charm)"
    if item.quality >= Q_MAGIC:
        return QUALITY_NAMES.get(item.quality, "magic+")
    if item.socketed:
        if 194 in item.stats and int(item.stats[194]) < 2:
            return None
        return "socketed base"
    if item.quality == Q_SUPERIOR:
        return "superior"
    return None


class MemLoot:
    profile_fn: Optional[Callable] = None
    mode_fn: Optional[Callable[[], str]] = None
    bag_full_for_loot: bool = False

    def __init__(self, reader: D2RReader, input_ctl, nav=None,
                 threats: Optional[Callable[[], list]] = None,
                 interrupted: Optional[Callable[[], bool]] = None,
                 rule: Callable[[GroundItem, int], Optional[str]] = default_rule,
                 log_path: Optional[str] = None,
                 sleep: Callable[[float], None] = time.sleep,
                 belt_layout=None):
        self.r = reader
        self.belt_layout = belt_layout
        self.input = input_ctl
        self.nav = nav
        self.threats = threats or (lambda: [])
        self.interrupted = interrupted or (lambda: False)
        self.rule = rule
        self.sleep = sleep
        self.log_path = log_path or os.path.join("logs", "loot_decisions.jsonl")
        self.items_picked = 0
        # (GroundItem, reason) after a confirmed pickup (dashboard finds)
        self.on_picked: Optional[Callable] = None
        # GroundItem -> reason or None: wanted for someone else (the merc)
        self.extra_rule: Optional[Callable] = None
        # Optional profile and pickit mode ("leveling" | "farming" | "auto")
        self.profile_fn = None
        self.mode_fn = None
        # () -> bool: the character's gear is hands off (level 60+, the
        # user's). Set by the engine: the pickit then leaves unidentifiable
        # jewellery on the ground (it may not identify it).
        self.hands_off_fn: Optional[Callable[[], bool]] = None
        # () -> D2AgentPickit or None: the user's D2_Agent pickit, if chosen
        self.external_fn = None
        self.bag_full_for_loot = False
        self._last_reasons: Dict[int, str] = {}
        self._logged: set = set()
        self._given_up: set = set()
        # valuables: id -> (monotonic time given up, rounds so far)
        self._valuable_wait: Dict[int, Tuple[float, int]] = {}
        # name -> screenshot (MemTown._save_shot), set by the engine
        self.shot: Optional[Callable[[str], None]] = None
        # (game, item id) the bot dropped on purpose (MemTown.dropped_ids)
        self.never_ids: set = set()

    # ---- reading -------------------------------------------------------

    def ground_items(self) -> List[GroundItem]:
        from .d2r_items import _stat_entries
        out = []
        for u in self.r.units((UNIT_ITEM,), with_stats=False):
            data = self.r.src.pointer(u.addr + U_DATA)
            raw = self.r.src.read_or_none(data, 0x20) if data else None
            q = f = 0
            if raw and len(raw) >= 0x20:
                q = int.from_bytes(raw[ID_QUALITY:ID_QUALITY + 4], "little")
                f = int.from_bytes(raw[ID_FLAGS:ID_FLAGS + 4], "little")
            if not 0 <= q <= 9:
                q = 0
            stats: Dict[int, int] = {}
            layered: Dict[Tuple[int, int], int] = {}
            if getattr(self.r, "src", None) is not None:
                try:
                    stats, layered = _stat_entries(self.r, u.addr)
                except Exception:
                    stats, layered = {}, {}
            if not stats and not layered:
                try:
                    stats = self.r.stats_of(u.addr)
                except Exception:
                    stats = {}
            out.append(GroundItem(u.addr, u.cls, u.id, u.x, u.y, q, f,
                                  stats, layered))
        return out

    def _record(self, item: GroundItem, decision: str, reason: str) -> None:
        key = (item.id, decision)
        if key in self._logged:
            return
        self._logged.add(key)
        if len(self._logged) > 5000:
            self._logged.clear()
        try:
            os.makedirs(os.path.dirname(self.log_path) or ".", exist_ok=True)
            with open(self.log_path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps({
                    "t": time.strftime("%Y-%m-%d %H:%M:%S"),
                    "cls": item.cls, "id": item.id, "quality": item.quality,
                    "flags": hex(item.flags), "kind": item.kind,
                    "stats": {str(k): v for k, v in item.stats.items()},
                    "decision": decision, "reason": reason}) + "\n")
        except OSError:
            pass

    def _profile(self):
        fn = getattr(self, "profile_fn", None)
        if callable(fn):
            try:
                return fn()
            except Exception:
                return None
        return None

    def _mode(self) -> str:
        fn = getattr(self, "mode_fn", None)
        if callable(fn):
            try:
                return str(fn() or "auto")
            except Exception:
                return "auto"
        return "auto"

    def _hands_off(self) -> bool:
        fn = getattr(self, "hands_off_fn", None)
        if callable(fn):
            try:
                return bool(fn())
            except Exception:
                return False
        return False

    def _read_inv(self, prof=None):
        if getattr(self.r, "src", None) is None:
            return None
        try:
            from .d2r_items import Inventory
            cls_name = prof.char_class if prof is not None else "sorceress"
            # what to pick up: room and supplies, a look only
            return Inventory.read(self.r, char_class=cls_name, max_age=0.3)
        except Exception:
            return None

    def _on_bag_full(self, it: GroundItem, reason: str) -> None:
        self.bag_full_for_loot = True
        self._record(it, "skip", f"bag full for {reason}")

    def wanted(self, radius: float = 40.0) -> List[GroundItem]:
        p = self.r.player()
        if p is None:
            return []
        lvl = int(p.stats.get(12, 1))
        prof = self._profile()
        inv = self._read_inv(prof)
        chosen = None
        if inv is not None:
            if inv.find_bag_space(2, 3) is not None:
                self.bag_full_for_loot = False
            from ..gear import BuildProfile, choose_loadout
            eff_prof = prof or BuildProfile(char_class=inv.char_class)
            chosen = choose_loadout(inv, eff_prof)
        else:
            eff_prof = prof
        belt = ((BeltView.from_inventory(inv), inv.potions("bag"),
                 inv.bag_free_cells()) if inv is not None else None)
        use_pickit = (getattr(self, "rule", default_rule) is default_rule
                      and inv is not None)
        if (getattr(self, "rule", default_rule) is default_rule
                and inv is None and callable(
                    getattr(self, "profile_fn", None))):
            # The memory pickit judges an item against the bag (class keep
            # lists, bag room). No bag read: no loot this sweep. The old
            # default_rule would take any magic+ item (2026-12-20: the
            # legacy fallback must not bring junk back).
            return []
        external = None
        if use_pickit:
            from ..pickit_rules import evaluate_ground_item
            ext_fn = getattr(self, "external_fn", None)
            if callable(ext_fn):
                try:
                    external = ext_fn()
                except Exception as exc:
                    logger.debug("D2_Agent pickit unavailable: %s", exc)
        from .d2r_items import item_info

        reasons: Dict[int, str] = {}
        out = []
        now = time.monotonic()
        for it in self.ground_items():
            if it.id in self._given_up:
                wait = self._valuable_wait.get(it.id)
                if (wait is None or wait[1] >= VALUABLE_ROUNDS
                        or now - wait[0] < VALUABLE_RETRY_SEC):
                    continue
                self._given_up.discard(it.id)     # another round
            if math.hypot(it.x - p.x, it.y - p.y) > radius:
                continue
            if (getattr(self.nav, "_game", None), it.id) in self.never_ids:
                self._record(it, "skip", "dropped by the bot")
                continue

            if use_pickit:
                reason = evaluate_ground_item(
                    it, inv, eff_prof, mode=self._mode(),
                    base_dir=app_dir(), merc_check=self._extra,
                    on_bag_full=self._on_bag_full, chosen=chosen,
                    external=external, hands_off=self._hands_off())
            else:
                reason = self.rule(it, lvl) or self._extra(it)
                if reason:
                    why = self._clutter(it)
                    if why:
                        self._record(it, "skip", "clutter: " + why)
                        continue
                    if inv is not None and it.kind != "gold" and not _potion_kind(it.cls):
                        info = item_info(it.cls)
                        w, h = (info.w, info.h) if info.known_size else (1, 1)
                        if inv.find_bag_space(w, h) is None:
                            self._on_bag_full(it, reason)
                            continue

            if reason and self.belt_layout is not None:
                kind = _potion_kind(it.cls)
                if kind:
                    if belt is None:
                        belt = self._belt_state()
                    if belt is not None:
                        call = pickup_decision(belt[0], self.belt_layout,
                                               kind, belt[1], belt[2],
                                               level=lvl)
                        if not call.pick:
                            self._record(it, "skip", "belt: " + call.reason)
                            continue
                        if landing_column(belt[0], kind) is None:
                            if inv is not None and inv.find_bag_space(1, 1) is None:
                                self._record(it, "skip", "bag full for potion")
                                continue
            if reason:
                reasons[it.id] = reason
                out.append(it)
            else:
                self._record(it, "skip", "rule")
        self._last_reasons = reasons
        # quest items first (19:05 live: the Scroll of Inifuss lay next to
        # the tree while the sweep spent its time on two items it could
        # not pick up)
        out.sort(key=lambda i: (not _is_quest_item(i.cls),
                                math.hypot(i.x - p.x, i.y - p.y)))
        return out

    def pick_one(self, it: GroundItem, reason: str = "quest item") -> bool:
        """Walk-free single pickup of an item the character stands next to
        (quest scripts). True once it is gone from the ground."""
        p = self.r.player()
        if p is None:
            return False
        sx, sy = self.r.world_to_screen(it.x, it.y, p.x, p.y)
        sy -= int(ITEM_LIFT_1080 * self.r.screen_h / 1080)
        logger.info("[LOOT] %s at %.0f,%.0f (%s)", it.describe(), it.x, it.y,
                    reason)
        self.input.click(sx, sy, button="left")
        for _ in range(15):
            self.sleep(0.1)
            if not self._on_ground(it.id):
                self.items_picked += 1
                self._record(it, "picked", reason)
                logger.info("[LOOT]   picked up (gone from the ground)")
                return True
        return False

    # ---- accidental pickups ------------------------------------------------
    # A left-click on the ground (walking, melee) that lands on an item
    # picks it up in D2. Walking to loot or fighting over a pile of junk,
    # that put trash in the bag -- town then sold it as "pickit would leave
    # it: accidental pickup" (2026-12-20). Field clicks are nudged off the
    # screen hitboxes of unwanted items near the player, the way
    # d2r_nav._avoid_portal_click nudges them off portals.
    JUNK_REFRESH = 0.5           # s: the unwanted-item list is re-evaluated
                                 # at most this often (it reads the bag)
    JUNK_RADIUS = 25.0           # world units around the player
    ITEM_HALF_W_1080 = 28        # px: the item sprite and its label
    ITEM_UP_1080, ITEM_DOWN_1080 = 14, 10

    def _junk_near(self, p) -> List[Tuple[int, float, float]]:
        """(id, x, y) of ground items near the player that the pickit does
        not want right now (same rules as wanted(), potion belt rule
        included)."""
        now = time.monotonic()
        hit = getattr(self, "_junk_cache", None)
        game = getattr(self.nav, "_game", None) \
            if self.nav is not None else None
        if hit is not None and now - hit[0] < self.JUNK_REFRESH \
                and hit[1] == game:
            return hit[2]
        out: List[Tuple[int, float, float]] = []
        try:
            prof = self._profile()
            inv = self._read_inv(prof)
            if inv is not None:
                from ..gear import BuildProfile, choose_loadout
                from ..pickit_rules import evaluate_ground_item
                eff_prof = prof or BuildProfile(char_class=inv.char_class)
                chosen = choose_loadout(inv, eff_prof)
                mode = self._mode()
                lvl = int(getattr(inv, "level", 0) or 0)
                belt = None
                for it in self.ground_items():
                    if math.hypot(it.x - p.x, it.y - p.y) > self.JUNK_RADIUS:
                        continue
                    try:
                        why = evaluate_ground_item(
                            it, inv, eff_prof, mode=mode,
                            base_dir=app_dir(), merc_check=self._extra,
                            chosen=chosen, hands_off=self._hands_off())
                    except Exception:
                        why = None
                    if why == "potion" and self.belt_layout is not None:
                        kind = _potion_kind(it.cls)
                        if kind:
                            if belt is None:
                                belt = self._belt_state()
                            if belt is not None:
                                call = pickup_decision(
                                    belt[0], self.belt_layout, kind,
                                    belt[1], belt[2], level=lvl)
                                if not call.pick:
                                    why = None
                    if not why:
                        out.append((it.id, it.x, it.y))
        except Exception as exc:
            logger.debug("junk click scan failed: %s", exc)
        self._junk_cache = (now, game, out)
        return out

    def nudge_click(self, sx: int, sy: int, p=None) -> Tuple[int, int]:
        """Move a field left-click off the screen hitbox of an unwanted
        ground item it would land on (picking it up by accident). A click
        on a monster standing over the junk is left alone."""
        if p is None:
            try:
                p = self.r.player()
            except Exception:
                p = None
        if p is None:
            return sx, sy
        k = float(getattr(self.r, "screen_h", 1080) or 1080) / 1080.0
        sw = int(getattr(self.r, "screen_w", 1920) or 1920)
        half_w = int(self.ITEM_HALF_W_1080 * k)
        up = int(self.ITEM_UP_1080 * k)
        down = int(self.ITEM_DOWN_1080 * k)
        for _uid, wx, wy in self._junk_near(p):
            ix, iy = self.r.world_to_screen(wx, wy, p.x, p.y)
            if not (abs(sx - ix) <= half_w
                    and (iy - up) <= sy <= (iy + down)):
                continue
            try:
                foes = self.r.hostiles(max_dist=15.0)
            except Exception:
                foes = []
            for h in foes:
                hx, hy = self.r.world_to_screen(h.x, h.y, p.x, p.y)
                if math.hypot(sx - hx, sy - (hy - 35 * k)) <= 45 * k:
                    return sx, sy          # aimed at a monster: leave it
            side = 1 if sx >= ix else -1
            nx = int(ix + side * (half_w + int(20 * k)))
            if nx < 60 or nx > sw - 60:
                nx = int(ix - side * (half_w + int(20 * k)))
            nx = max(60, min(sw - 60, nx))
            logger.info("[LOOT] click (%d,%d) nudged to (%d,%d) -- an "
                        "unwanted item lies at (%d,%d)",
                        sx, sy, nx, sy, ix, iy)
            return nx, sy
        return sx, sy

    _inv_cache = (0.0, None)

    def _clutter(self, it: GroundItem) -> Optional[str]:
        """Full tome, a stack of keys already, a potion never used: picking
        it up only clutters the bag (user, 18:31)."""
        from .d2r_items import item_info
        try:
            code = item_info(it.cls).code
        except Exception:
            return None
        from ..gear import NEVER_USED_POTIONS, SCROLL_TOME, pickup_clutter
        if code not in SCROLL_TOME and code != "key" \
                and code not in NEVER_USED_POTIONS:
            return None
        at, inv = self._inv_cache
        if inv is None or time.monotonic() - at > 1.0:
            try:
                from .d2r_items import Inventory
                inv = Inventory.read(self.r)
            except Exception:
                inv = None
            self._inv_cache = (time.monotonic(), inv)
        return pickup_clutter(code, inv)

    def _extra(self, it: GroundItem) -> Optional[str]:
        if not callable(self.extra_rule):
            return None
        try:
            return self.extra_rule(it)
        except Exception:
            return None

    def _predict_landing(self, it: GroundItem):
        kind = _potion_kind(it.cls) if self.belt_layout is not None else None
        if not kind:
            return None
        st = self._belt_state()
        if st is None:
            return None
        from ..belt_plan import landing_column
        col = landing_column(st[0], kind)
        return ("belt", col) if col is not None else ("bag", None)

    def _check_potion_landing(self, it: GroundItem, predicted) -> None:
        """Where did the potion go? Logged against the prediction so the
        landing rule the pickup decisions rely on is checked every time."""
        if predicted is None:
            return
        try:
            from .d2r_items import Inventory
            inv = Inventory.read(self.r)
        except Exception:
            inv = None
        mine = next((i for i in (inv.items if inv else []) if i.id == it.id),
                    None)
        if mine is None:
            return
        got = (("belt", mine.x % 4) if mine.mode == 2
               else ("bag", None) if mine.location == "bag" else None)
        where = (f"belt column {got[1] + 1}" if got and got[0] == "belt"
                 else str(got and got[0]))
        if got == predicted:
            logger.info("[LOOT]   potion -> %s (as predicted)", where)
        else:
            logger.warning("[LOOT]   potion -> %s, predicted %s: the belt "
                           "landing rule needs a look", where, predicted)
        self._record(it, "landed", f"{where}; predicted {predicted}")

    def _belt_state(self):
        try:
            from .d2r_items import Inventory
            inv = Inventory.read(self.r, max_age=0.3)
        except Exception:
            inv = None
        if inv is None:
            return None
        return (BeltView.from_inventory(inv), inv.potions("bag"),
                inv.bag_free_cells())

    # ---- picking ---------------------------------------------------------

    def _on_ground(self, item_id: int) -> bool:
        return any(u.id == item_id
                   for u in self.r.units((UNIT_ITEM,), with_stats=False))

    def sweep(self, max_items: int = 10, budget_sec: float = 25.0,
              only=None, radius: Optional[float] = None) -> int:
        """Pick up what the rules want, nearest first. `only` keeps the
        items it returns True for; `radius` keeps those that close."""
        game = getattr(self.nav, "_game", None)
        if game != getattr(self, "_game", None):
            self._given_up.clear()          # item ids restart every game
            self._valuable_wait.clear()
            self._logged.clear()
            self._game = game
        deadline = time.monotonic() + budget_sec
        tries: Counter = Counter()
        picked = 0
        while picked < max_items and time.monotonic() < deadline:
            if self.interrupted() or self.input.yield_if_priority():
                break
            if self.threats():
                logger.info("loot: monsters back in range -- stopping")
                break
            items = [i for i in self.wanted()
                     if tries[i.id] < self._max_tries(i)]
            if only is not None:
                items = [i for i in items if only(i)]
            p = self.r.player()
            if p is None:
                break
            if radius is not None:
                items = [i for i in items
                         if math.hypot(i.x - p.x, i.y - p.y) <= radius]
            if not items:
                break
            it = items[0]
            d = math.hypot(it.x - p.x, it.y - p.y)
            if d > PICK_RANGE and self.nav is not None:
                res = self.nav.move_toward((it.x, it.y), why="loot")
                if not res.moved:
                    tries[it.id] += 1
                continue
            n = tries[it.id]
            if (n >= 2 and d < STEP_OFF_DIST and self.nav is not None
                    and self._valuable(it)):
                # standing on it: the character's sprite takes the click
                ax, ay = (p.x - it.x, p.y - it.y) if d > 0.3 else (1.0, 1.0)
                k = STEP_OFF_TO / max(0.3, math.hypot(ax, ay))
                try:
                    self.nav.move_toward((it.x + ax * k, it.y + ay * k),
                                         why="loot: step off the item")
                except Exception:
                    pass
                p = self.r.player() or p
            sx, sy = self.r.world_to_screen(it.x, it.y, p.x, p.y)
            kpx = self.r.screen_h / 1080
            sy -= int(ITEM_LIFT_1080 * kpx)
            ox, oy = PICK_SPOTS_1080[n % len(PICK_SPOTS_1080)]
            sx, sy = sx + int(ox * kpx), sy + int(oy * kpx)
            reason = (getattr(self, "_last_reasons", {}).get(it.id)
                      or self.rule(it, int(p.stats.get(12, 1)))
                      or self._extra(it) or "")
            predicted = self._predict_landing(it)
            logger.info("[LOOT] %s at %.0f,%.0f (%s)", it.describe(),
                        it.x, it.y, reason)
            self.input.click(sx, sy, button="left")
            gone = False
            for _ in range(12):
                self.sleep(0.1)
                if not self._on_ground(it.id):
                    gone = True
                    break
            if gone:
                picked += 1
                self.items_picked += 1
                self._record(it, "picked", reason)
                logger.info("[LOOT]   picked up (gone from the ground)")
                if callable(self.on_picked):
                    try:
                        self.on_picked(it, reason)
                    except Exception as exc:
                        logger.debug("on_picked failed: %s", exc)
                self._check_potion_landing(it, predicted)
            else:
                tries[it.id] += 1
                if tries[it.id] >= self._max_tries(it):
                    self._given_up.add(it.id)
                    self._record(it, "failed", reason)
                    if self._valuable(it):
                        self._valuable_failed(it, p)
                    else:
                        logger.info("[LOOT]   could not pick it up -- "
                                    "leaving it")
        return picked

    def _valuable(self, it: "GroundItem") -> bool:
        if it.quality in (Q_SET, Q_UNIQUE):
            return True
        try:
            from .d2r_items import item_info
            return item_info(it.cls).type in VALUABLE_TYPES
        except Exception:
            return False

    def _max_tries(self, it: "GroundItem") -> int:
        return VALUABLE_TRIES if self._valuable(it) else MAX_TRIES

    def _valuable_failed(self, it: "GroundItem", p) -> None:
        """A valuable that would not come up: a screenshot, a warning, and
        another round later in the game (VALUABLE_ROUNDS)."""
        t0, rounds = self._valuable_wait.get(it.id, (0.0, 0))
        rounds += 1
        self._valuable_wait[it.id] = (time.monotonic(), rounds)
        try:
            from .d2r_items import item_info
            code = item_info(it.cls).code
        except Exception:
            code = str(it.cls)
        if callable(self.shot):
            try:
                self.shot(f"loot_fail_{code}")
            except Exception:
                pass
        dist = math.hypot(it.x - p.x, it.y - p.y) if p is not None else -1
        if rounds < VALUABLE_ROUNDS:
            logger.warning("[LOOT]   VALUABLE %s at %.0f,%.0f would not come "
                           "up after %d clicks (standing %.1f away) -- trying "
                           "again in %.0f s (round %d of %d)", it.describe(),
                           it.x, it.y, VALUABLE_TRIES, dist,
                           VALUABLE_RETRY_SEC, rounds, VALUABLE_ROUNDS)
        else:
            logger.warning("[LOOT]   VALUABLE %s at %.0f,%.0f left on the "
                           "ground after %d rounds -- pick it up by hand",
                           it.describe(), it.x, it.y, rounds)
