"""
Valuable finds: which picked-up items are worth showing on the dashboard.

"Valuable" depends on the character: a rare helm is a possible upgrade at
level 8 and vendor trash at 90; any rune helps a level 10 make Stealth,
while a level 90 only cares from Lem up. Every find is recorded with the
character level and the area it came from (logs/valuable_finds.jsonl).

Item fields come from memory (bot/memory/d2r_loot.GroundItem): base class
(items table row -> code), quality, flags (socketed, ethereal) and stats
(stat 194 = number of sockets).
"""

from __future__ import annotations

import json
import os
import threading
import time
from collections import deque
from typing import Deque, Dict, List, Optional, Tuple

Q_LOW, Q_NORMAL, Q_SUPERIOR, Q_MAGIC, Q_SET, Q_RARE, Q_UNIQUE, Q_CRAFT = \
    1, 2, 3, 4, 5, 6, 7, 8
QUALITY = {1: "Low quality", 2: "Normal", 3: "Superior", 4: "Magic",
           5: "Set", 6: "Rare", 7: "Unique", 8: "Crafted"}
STAT_SOCKETS = 194

RUNES = ["El", "Eld", "Tir", "Nef", "Eth", "Ith", "Tal", "Ral", "Ort",
         "Thul", "Amn", "Sol", "Shael", "Dol", "Hel", "Io", "Lum", "Ko",
         "Fal", "Lem", "Pul", "Um", "Mal", "Ist", "Gul", "Vex", "Ohm", "Lo",
         "Sur", "Ber", "Jah", "Cham", "Zod"]
GEM_KIND = {"v": "Amethyst", "y": "Topaz", "b": "Sapphire", "g": "Emerald",
            "r": "Ruby", "w": "Diamond"}
GEM_GRADE = {"c": "Chipped", "f": "Flawed", "s": "", "l": "Flawless",
             "z": "Flawless", "p": "Perfect"}
NAMES = {
    "cm1": "Small Charm", "cm2": "Large Charm", "cm3": "Grand Charm",
    "jew": "Jewel", "rin": "Ring", "amu": "Amulet", "key": "Key",
    "pk1": "Key of Terror", "pk2": "Key of Hate", "pk3": "Key of Destruction",
    "tes": "Twisted Essence of Suffering", "ceh": "Charged Essence of Hatred",
    "bet": "Burning Essence of Terror", "fed": "Festering Essence of Destruction",
    "toa": "Token of Absolution", "skc": "Chipped Skull", "skf": "Flawed Skull",
    "sku": "Skull", "skl": "Flawless Skull", "skz": "Perfect Skull",
    "ci0": "Circlet", "ci1": "Coronet", "ci2": "Tiara", "ci3": "Diadem",
}
CATEGORY = {"armor": "Armor", "weapon": "Weapon", "misc": "Item",
            "gold": "Gold"}

# base item names (normal / exceptional / elite) for the common bases
BASES = dict(
    # bows
    sbw="Short Bow", hbw="Hunter's Bow", lbw="Long Bow", cbw="Composite Bow",
    sbb="Short Battle Bow", lbb="Long Battle Bow", swb="Short War Bow",
    lwb="Long War Bow", **{
        "8sb": "Edge Bow", "8hb": "Razor Bow", "8lb": "Cedar Bow",
        "8cb": "Double Bow", "8s8": "Short Siege Bow",
        "8l8": "Large Siege Bow", "8sw": "Rune Bow", "8lw": "Gothic Bow",
        "6sb": "Spider Bow", "6hb": "Blade Bow", "6lb": "Shadow Bow",
        "6cb": "Great Bow", "6s7": "Diamond Bow", "6l7": "Crusader Bow",
        "6sw": "Ward Bow", "6lw": "Hydra Bow"},
    # helms
    cap="Cap", skp="Skull Cap", hlm="Helm", fhl="Full Helm", ghm="Great Helm",
    crn="Crown", msk="Mask", bhm="Bone Helm", xap="War Hat", xkp="Sallet",
    xlm="Casque", xhl="Basinet", xhm="Winged Helm", xrn="Grand Crown",
    xsk="Death Mask", xh9="Grim Helm", uap="Shako", ukp="Hydraskull",
    ulm="Armet", uhl="Giant Conch", uhm="Spired Helm", urn="Corona",
    usk="Demonhead", uh9="Bone Visage",
    # body armor
    qui="Quilted Armor", lea="Leather Armor", hla="Hard Leather Armor",
    stu="Studded Leather", rng="Ring Mail", scl="Scale Mail",
    chn="Chain Mail", brs="Breast Plate", spl="Splint Mail", plt="Plate Mail",
    fld="Field Plate", gth="Gothic Plate", ful="Full Plate Mail",
    aar="Ancient Armor", ltp="Light Plate", xui="Ghost Armor",
    xea="Serpentskin Armor", xla="Demonhide Armor", xtu="Trellised Armor",
    xng="Linked Mail", xcl="Tigulated Mail", xhn="Mesh Armor",
    xrs="Cuirass", xpl="Russet Armor", xlt="Templar Coat",
    xld="Sharktooth Armor", xth="Embossed Plate", xul="Chaos Armor",
    xar="Ornate Plate", xtp="Mage Plate", uui="Dusk Shroud",
    uea="Wyrmhide", ula="Scarab Husk", utu="Wire Fleece",
    ung="Diamond Mail", ucl="Loricated Mail", uhn="Boneweave",
    urs="Great Hauberk", upl="Balrog Skin", ult="Hellforge Plate",
    uld="Kraken Shell", uth="Lacquered Plate", uul="Shadow Plate",
    uar="Sacred Armor", utp="Archon Plate",
    # shields
    buc="Buckler", sml="Small Shield", lrg="Large Shield", kit="Kite Shield",
    tow="Tower Shield", gts="Gothic Shield", bsh="Bone Shield",
    spk="Spiked Shield",
    # gloves, boots, belts
    lgl="Leather Gloves", vgl="Heavy Gloves", mgl="Chain Gloves",
    tgl="Light Gauntlets", hgl="Gauntlets", lbt="Boots", vbt="Heavy Boots",
    mbt="Chain Boots", tbt="Light Plated Boots", hbt="Greaves", lbl="Sash",
    vbl="Light Belt", mbl="Belt", tbl="Heavy Belt", hbl="Plated Belt",
    # common weapons
    sst="Short Staff", lst="Long Staff", cst="Gnarled Staff",
    bst="Battle Staff", wst="War Staff", wnd="Wand", ywn="Yew Wand",
    bwn="Bone Wand", gwn="Grim Wand", ssd="Short Sword", scm="Scimitar",
    sbr="Sabre", flc="Falchion", crs="Crystal Sword", bsd="Broad Sword",
    lsd="Long Sword", wsd="War Sword", hax="Hand Axe", axe="Axe",
    clb="Club", mac="Mace", spc="Spiked Club", mst="Morning Star",
    spr="Spear", tri="Trident", brn="Brandistock", pik="Pike",
    jav="Javelin", dgr="Dagger", dir="Dirk", kri="Kris", bld="Blade",
    bar="Bardiche", vou="Voulge", scy="Scythe", pax="Poleaxe",
    hal="Halberd", wsc="War Scythe", hxb="Heavy Crossbow",
    lxb="Light Crossbow", mxb="Crossbow", rxb="Repeating Crossbow")


def rune_index(code: str) -> Optional[int]:
    """r01..r33 -> 1..33."""
    if len(code) == 3 and code[0] == "r" and code[1:].isdigit():
        n = int(code[1:])
        return n if 1 <= n <= 33 else None
    return None


def item_name(code: str, kind: str = "misc") -> str:
    n = rune_index(code)
    if n:
        return f"{RUNES[n - 1]} Rune (#{n})"
    if len(code) == 3 and code[0] == "g" and code[1] in GEM_GRADE \
            and code[2] in GEM_KIND:
        grade = GEM_GRADE[code[1]]
        return (grade + " " if grade else "") + GEM_KIND[code[2]]
    if code in NAMES:
        return NAMES[code]
    if code in BASES:
        return BASES[code]
    return f"{CATEGORY.get(kind, 'Item')} [{code}]"


def display_name(item) -> str:
    """'Rare Leather Gloves', 'Long Bow', 'Magic Cap (unidentified)'."""
    code = item.info.code
    q = QUALITY.get(item.quality, "")
    name = item_name(code, item.info.category)
    label = name if q in ("", "Normal") else f"{q} {name}"
    if hasattr(item, "identified") and not item.identified \
            and item.quality >= Q_MAGIC:
        label += " (unidentified)"
    return label


def why_valuable(code: str, quality: int, kind: str, char_level: int,
                 sockets: int = 0, ethereal: bool = False) -> Optional[str]:
    """Reason this find matters for a character of `char_level`, or None."""
    lvl = int(char_level or 1)
    n = rune_index(code)
    if n:
        floor = 1 if lvl < 30 else (8 if lvl < 60 else 20)
        if n >= 23:
            return "high rune"
        return "rune for runewords" if n >= floor else None
    if code in ("pk1", "pk2", "pk3", "tes", "ceh", "bet", "fed", "toa"):
        return "uber / endgame material"
    if quality == Q_UNIQUE:
        return "unique"
    if quality == Q_SET:
        return "set item"
    if code in ("cm1", "cm2", "cm3"):
        if quality >= Q_MAGIC and (lvl < 60 or code == "cm3"):
            return "charm (check its stats)"
        return None
    if code == "jew" and quality >= Q_MAGIC:
        return "jewel" if (quality == Q_RARE or lvl < 60) else None
    if code in ("rin", "amu"):
        if quality == Q_RARE or quality == Q_CRAFT:
            return f"{QUALITY[quality].lower()} jewellery"
        return "magic jewellery" if quality == Q_MAGIC and lvl < 30 else None
    if code.startswith("ci") and quality >= Q_MAGIC:
        return "circlet (can roll +skills)" if quality >= Q_RARE else None
    if quality in (Q_RARE, Q_CRAFT) and lvl < 60:
        return "rare: possible upgrade"
    if sockets >= 2 and quality in (Q_NORMAL, Q_SUPERIOR):
        if lvl < 40 and sockets <= 4:
            return f"{sockets}-socket base for a runeword"
        if ethereal or (quality == Q_SUPERIOR and sockets >= 3):
            return (f"{'ethereal ' if ethereal else 'superior '}"
                    f"{sockets}-socket base")
    if code.startswith("g") and code[1:2] == "p" and lvl >= 30:
        return "perfect gem"
    if code == "skz" and lvl >= 30:
        return "perfect skull"
    return None


class ValuableLog:
    """Recent valuable finds, persisted as JSON lines."""

    def __init__(self, path: str = os.path.join("logs",
                                                 "valuable_finds.jsonl"),
                 keep: int = 200,
                 load_existing: bool = True):
        self.path = path
        self.items: Deque[Dict] = deque(maxlen=keep)
        self.version = 0
        self._lock = threading.Lock()
        self._hist_cache: Optional[Tuple[float, int, int]] = None
        if load_existing:
            self._load()

    def _load(self) -> None:
        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                with self._lock:
                    for line in fh.readlines()[-self.items.maxlen:]:
                        try:
                            self.items.append(json.loads(line))
                        except ValueError:
                            pass
        except OSError:
            pass

    def add(self, code: str, quality: int, kind: str, char_level: int,
            area: str, reason: str, character: str = "",
            sockets: int = 0, ethereal: bool = False) -> Dict:
        name = item_name(code, kind)
        q = QUALITY.get(quality, "")
        label = name if (rune_index(code) or q in ("", "Normal")) \
            else f"{q} {name}"
        if sockets and not rune_index(code):
            label += f" ({sockets} os{', eth' if ethereal else ''})"
        rec = {"t": time.strftime("%Y-%m-%d %H:%M:%S"), "item": label,
               "code": code, "quality": q, "char_level": int(char_level),
               "area": area, "why": reason, "character": character}
        with self._lock:
            self.items.append(rec)
            self.version += 1
            self._hist_cache = None
        try:
            os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
            with open(self.path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec) + "\n")
        except OSError:
            pass
        return rec

    def recent(self, n: int = 100) -> List[Dict]:
        with self._lock:
            items = list(self.items)
        return items[-n:][::-1]

    def clear_session(self) -> None:
        """Reset in-memory session finds without removing saved disk history."""
        with self._lock:
            self.items.clear()
            self.version += 1

    def read_history(self, limit: int = 500) -> List[Dict]:
        """Read saved historical finds from disk, newest first."""
        out: List[Dict] = []
        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                for line in fh:
                    raw = line.strip()
                    if not raw:
                        continue
                    try:
                        rec = json.loads(raw)
                        if isinstance(rec, dict):
                            out.append(rec)
                    except (ValueError, TypeError):
                        pass
        except OSError:
            return []
        if limit > 0:
            out = out[-limit:]
        out.reverse()
        return out

    def history_count(self) -> int:
        """Total number of saved valuable finds recorded in `self.path`."""
        try:
            st = os.stat(self.path)
        except OSError:
            self._hist_cache = None
            return 0
        key = (st.st_mtime, st.st_size)
        cached = self._hist_cache
        if cached is not None and (cached[0], cached[1]) == key:
            return cached[2]
        count = 0
        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                for line in fh:
                    if line.strip():
                        count += 1
        except OSError:
            return 0
        self._hist_cache = (key[0], key[1], count)
        return count


class PickupTracker:
    """New item ids in the bag between two looks: whoever picked them up,
    the bot or the user by hand. The dashboard used to record only the
    bot's own pickups (2026-12-20: "Items the user picks up by hand are not
    tracked at all")."""

    def __init__(self, keep: int = 500):
        self.keep = keep
        self.seen: Optional[set] = None     # None: first look (baseline)

    def reset(self) -> None:
        self.seen = None

    def new_items(self, bag_items) -> List:
        """The items in the bag now that were not in it at the last look.
        The first look only records what is already carried."""
        ids = {it.id for it in bag_items}
        if self.seen is None:
            self.seen = set(ids)
            return []
        new = [it for it in bag_items if it.id not in self.seen]
        self.seen |= ids
        if len(self.seen) > self.keep:
            # forget ids long gone from the bag (the ones carried stay)
            self.seen = set(ids)
        return new


class PickupWatch(threading.Thread):
    """Reads the bag from memory once a second and reports items that
    newly appeared in it in the field (not in town: buys, withdrawals).
    Read-only: it sends no input and runs whoever is playing."""

    EVERY = 1.0

    def __init__(self, engine, on_item, towns=(1, 40, 75, 103, 109)):
        super().__init__(daemon=True, name="pickup-watch")
        self.engine = engine
        self.on_item = on_item
        self.towns = set(towns)
        self.stop_flag = threading.Event()
        self.tracker = PickupTracker()
        self._game = None

    def sample(self):
        """The items in the bag now, or None (not in a game, in town)."""
        e = self.engine
        r = getattr(e, "d2r", None)
        if r is None:
            return None
        nav = getattr(e, "mem_nav", None)
        game = getattr(nav, "_game", None) if nav is not None else None
        if game != self._game:
            self._game = game
            self.tracker.reset()
        try:
            if nav is not None:
                if nav.in_town():
                    return None
                if getattr(nav, "area", lambda: None)() in self.towns:
                    return None
        except Exception:
            pass
        try:
            from .memory.d2r_items import Inventory
            inv = Inventory.read(r)
        except Exception as exc:
            logger.debug("pickup watch: %s", exc)
            return None
        if inv is None:
            self.tracker.reset()       # the menu / no player: start over
            return None
        return inv.bag()

    def run(self) -> None:
        while not self.stop_flag.is_set():
            try:
                bag = self.sample()
                if bag is not None:
                    for it in self.tracker.new_items(bag):
                        try:
                            self.on_item(it)
                        except Exception as exc:
                            logger.debug("pickup report failed: %s", exc)
            except Exception as exc:            # never fatal
                logger.debug("pickup watch tick failed: %s", exc)
            self.stop_flag.wait(self.EVERY)
