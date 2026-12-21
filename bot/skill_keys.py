"""
Hotkeys for new skills: bind F-keys in game, checked from memory.

User, 2026-11-15: "how are we utilizing new skills when we unlock them? can
we hot key ... open it by left clicking on the skill at the bottom of the
screen and you can assign F1-F8 to them there."

Combat casts by role -- press the role's key (profile Hotkeys: primary_aoe
F1, secondary_aoe F2, static F3, teleport F4, armor F5, energy shield F6,
town portal F8), then right-click. A skill learned by the auto-spender is
useless until its key selects it. So, in town:

  1. decide which learned skill each role should have (build priority);
  2. press the role key and read the RIGHT skill from memory
     (Skills +0x10 -> node -> SkillTxt id); if it is already right, done;
  3. otherwise open the right-skill popup (click the right skill box),
     find the skill's cell -- cells are found by what changed on screen
     when the popup opened, and each cell's skill by clicking it and
     reading the right skill from memory -- then hover the cell and press
     the role key, which is how the game binds it;
  4. press the key again and read memory: bound or reported as failed.

Popup geometry (user's screenshots, 1920x1080): right skill box (1030,1040);
right popup cells 62 px, 67 px apart, first column x 1030 growing right,
bottom row y 885 growing up.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np

from .logkit import get_logger

logger = get_logger("skill_keys")

RIGHT_BOX = (1030, 1040)
CELL_X0, CELL_Y0, CELL_PITCH = 1030, 885, 67
COLS, ROWS = 9, 6
CHANGED = 22.0              # mean |diff| of a cell when an icon appeared

NAMES = {
    0: "Attack", 36: "Fire Bolt", 37: "Warmth", 38: "Charged Bolt",
    39: "Ice Bolt", 40: "Frozen Armor", 41: "Inferno", 42: "Static Field",
    43: "Telekinesis", 44: "Frost Nova", 45: "Ice Blast", 46: "Blaze",
    47: "Fire Ball", 48: "Nova", 49: "Lightning", 50: "Shiver Armor",
    51: "Fire Wall", 52: "Enchant", 53: "Chain Lightning", 54: "Teleport",
    55: "Glacial Spike", 56: "Meteor", 57: "Thunder Storm",
    58: "Energy Shield", 59: "Blizzard", 60: "Chilling Armor",
    62: "Hydra", 64: "Frozen Orb",
    # Amazon
    7: "Fire Arrow", 10: "Jab", 11: "Cold Arrow", 12: "Multiple Shot",
    15: "Poison Javelin", 16: "Exploding Arrow", 20: "Lightning Bolt",
    22: "Guided Arrow", 24: "Charged Strike", 25: "Plague Javelin",
    26: "Strafe", 27: "Immolation Arrow", 28: "Decoy", 30: "Fend",
    31: "Freezing Arrow", 32: "Valkyrie", 34: "Lightning Strike",
    35: "Lightning Fury",
    # Necromancer
    66: "Amplify Damage", 67: "Teeth", 68: "Bone Armor",
    70: "Raise Skeleton", 74: "Corpse Explosion", 80: "Raise Skeletal Mage",
    83: "Poison Explosion", 84: "Bone Spear", 87: "Decrepify",
    91: "Lower Resist", 92: "Poison Nova", 93: "Bone Spirit", 95: "Revive",
    # Paladin
    97: "Smite", 101: "Holy Bolt", 106: "Zeal", 107: "Charge",
    111: "Vengeance", 112: "Blessed Hammer", 113: "Concentration",
    117: "Holy Shield", 121: "Fist of the Heavens", 122: "Fanaticism",
    123: "Conviction",
    # Barbarian
    132: "Leap", 138: "Shout", 140: "Double Throw", 143: "Leap Attack",
    144: "Concentrate", 147: "Frenzy", 149: "Battle Orders",
    151: "Whirlwind", 152: "Berserk", 154: "War Cry", 155: "Battle Command",
    # Druid
    223: "Werewolf", 225: "Firestorm", 226: "Oak Sage", 228: "Werebear",
    229: "Molten Boulder", 233: "Maul", 234: "Fissure", 235: "Cyclone Armor",
    236: "Heart of Wolverine", 237: "Summon Dire Wolf", 238: "Rabies",
    239: "Fire Claws", 240: "Twister", 243: "Shock Wave", 244: "Volcano",
    245: "Tornado", 247: "Summon Grizzly", 248: "Fury", 249: "Armageddon",
    250: "Hurricane",
    # Assassin
    251: "Fire Blast", 255: "Dragon Talon", 256: "Shock Web",
    257: "Blade Sentinel", 258: "Burst of Speed", 260: "Dragon Claw",
    261: "Charged Bolt Sentry", 262: "Wake of Fire", 266: "Blade Fury",
    267: "Fade", 268: "Shadow Warrior", 270: "Dragon Tail",
    271: "Lightning Sentry", 272: "Wake of Inferno", 273: "Mind Blast",
    275: "Dragon Flight", 276: "Death Sentry", 277: "Blade Shield",
    278: "Venom", 279: "Shadow Master", 280: "Phoenix Strike",
    # Warlock
    373: "Summon Goatman", 376: "Summon Tainted", 377: "Summon Defiler",
    380: "Blood Boil", 383: "Levitate", 384: "Eldritch Blast",
    387: "Psychic Ward", 388: "Echoing Strike", 389: "Blade Warp",
    391: "Cleave", 392: "Mirrored Blades", 394: "Flame Wave",
    395: "Miasma Bolt", 398: "Ring of Fire", 399: "Miasma Chain",
    401: "Apocalypse", 402: "Abyss",
    # Generic
    219: "Scroll of Town Portal", 220: "Book of Town Portal",
}
ELEMENT = {36: "fire", 41: "fire", 47: "fire", 56: "fire", 62: "fire",
           7: "fire", 16: "fire", 27: "fire", 225: "fire", 229: "fire",
           234: "fire", 244: "fire", 249: "fire", 251: "fire", 262: "fire",
           272: "fire", 394: "fire", 398: "fire", 401: "fire",
           38: "light", 48: "light", 49: "light", 53: "light",
           20: "light", 24: "light", 34: "light", 35: "light",
           121: "light", 256: "light", 261: "light", 271: "light",
           39: "cold", 44: "cold", 45: "cold", 55: "cold", 59: "cold",
           64: "cold", 11: "cold", 21: "cold", 31: "cold", 230: "cold",
           250: "cold",
           15: "poison", 25: "poison", 92: "poison", 238: "poison",
           395: "magic", 399: "magic", 402: "magic", 84: "magic", 93: "magic",
           101: "magic", 112: "magic", 384: "magic", 388: "phys", 392: "phys",
           12: "phys", 22: "phys", 26: "phys", 240: "phys", 245: "phys",
           154: "phys", 140: "phys", 266: "phys"}
# strongest first; a build's own skills are tried before these
ATTACK_ORDER = (64, 56, 59, 53, 47, 55, 62, 45, 49, 48, 39, 38, 36)
ALL_ATTACK_ORDER = ATTACK_ORDER + (
    # Amazon, Necromancer, Paladin, Barbarian, Druid, Assassin, Warlock
    35, 31, 26, 22, 12, 27, 25, 16, 15, 24, 34, 30, 10, 11, 7,
    92, 93, 84, 67, 74,
    112, 121, 101, 106, 97, 107, 111,
    154, 151, 147, 152, 144, 143, 140, 133, 126,
    245, 250, 249, 244, 234, 229, 225, 248, 238, 239, 243, 233,
    271, 276, 272, 262, 251, 280, 266, 273, 255, 270, 260,
    402, 399, 395, 392, 388, 401, 398, 394, 380, 384, 391,
)
ARMOR_ORDER = (60, 50, 40)
MOVEMENT_ORDER = (54, 383, 275, 132, 107)
NON_ATTACK = frozenset({
    0, 1, 2, 3, 217, 218, 219, 220, 42, 54, 58, 40, 50, 60,
    # Passives (cannot be bound to hotkeys: Warmth, Masteries, weapon/dodge passives)
    37, 61, 63, 65, 6, 8, 9, 13, 18, 23, 29, 33, 69, 79, 89,
    127, 128, 129, 134, 135, 136, 141, 145, 148, 153, 252, 263,
    383, 387, 32, 28, 68, 117, 149, 155, 138, 235, 236, 226, 246,
    267, 258, 279, 268, 278, 91, 66, 87, 393, 396, 400, 275, 132,
})


@dataclass
class RolePlan:
    roles: Dict[str, int] = field(default_factory=dict)    # role -> skill

    def describe(self) -> str:
        return ", ".join(f"{r} {NAMES.get(s, s)}"
                         for r, s in self.roles.items())


CHEAP_SINGLE = {"fire": 36, "cold": 39}      # Fire Bolt, Ice Bolt


def plan_roles(learned: Sequence[int], build: Sequence[int] = (),
               profile=None) -> RolePlan:
    """Which learned skill each combat role should cast."""
    have = set(learned)
    plan = RolePlan()
    if profile is not None and getattr(profile, "attack", None) in have:
        plan.roles["primary_aoe"] = profile.attack
        if (getattr(profile, "secondary", None) in have
                and profile.secondary != profile.attack):
            plan.roles["secondary_aoe"] = profile.secondary
    if "primary_aoe" not in plan.roles:
        bset = set(build)
        order = ([s for s in ATTACK_ORDER if s in bset]
                 + [s for s in build if s not in NON_ATTACK]
                 + list(ALL_ATTACK_ORDER))
        attacks = [s for s in dict.fromkeys(order) if s in have]
        if attacks:
            plan.roles["primary_aoe"] = attacks[0]
            other = [s for s in attacks[1:]
                     if ELEMENT.get(s) != ELEMENT.get(attacks[0])]
            if other:
                plan.roles["secondary_aoe"] = other[0]
            elif profile is not None and len(attacks) > 1:
                plan.roles["secondary_aoe"] = attacks[1]
    elif "secondary_aoe" not in plan.roles:
        prim = plan.roles["primary_aoe"]
        bset = set(build)
        order = ([s for s in ATTACK_ORDER if s in bset]
                 + [s for s in build if s not in NON_ATTACK]
                 + list(ALL_ATTACK_ORDER))
        attacks = [s for s in dict.fromkeys(order) if s in have and s != prim]
        other = [s for s in attacks if ELEMENT.get(s) != ELEMENT.get(prim)]
        if other:
            plan.roles["secondary_aoe"] = other[0]
        elif attacks:
            plan.roles["secondary_aoe"] = attacks[0]

    # The single-target spell. A build with a second attack skill uses it:
    # Blizzard / Frozen Orb -- the Orb is the single-target spell, not the
    # 2-point Ice Bolt the bot used to cast at lone monsters and finishers
    # (2026-12-20: "single target skill should be orb"). It stays on the
    # secondary key (one skill has one key in D2; see SkillBinder.run).
    # A build without a second attack gets the cheap one-target spell of
    # its element (Fire Bolt 2.5 mana against Fire Ball's 9 at level 9;
    # Ice Bolt for cold).
    prim = plan.roles.get("primary_aoe")
    sec = getattr(profile, "secondary", None) if profile is not None else None
    if sec is not None and sec in have and sec != prim:
        plan.roles["single_target"] = sec
    else:
        cheap = CHEAP_SINGLE.get(ELEMENT.get(prim, ""))
        if cheap is not None and cheap in have and cheap != prim \
                and cheap != plan.roles.get("secondary_aoe"):
            plan.roles["single_target"] = cheap

    if 42 in have:
        plan.roles["static_field"] = 42
    elif profile is not None and getattr(profile, "curses", None):
        c = next((x for x in profile.curses if x in have), None)
        if c is not None:
            plan.roles["static_field"] = c

    prim = plan.roles.get("primary_aoe")
    for mv in MOVEMENT_ORDER:
        if mv in have and mv != prim:
            plan.roles["teleport"] = mv
            break

    armor = [s for s in ARMOR_ORDER if s in have]
    if armor:
        plan.roles["frozen_armor"] = armor[0]
    elif profile is not None and getattr(profile, "buffs", None):
        b0 = next((b for b in profile.buffs if b in have), None)
        if b0 is not None:
            plan.roles["frozen_armor"] = b0

    if 58 in have:
        plan.roles["energy_shield"] = 58
    elif profile is not None and getattr(profile, "buffs", None):
        b0 = plan.roles.get("frozen_armor")
        b1 = next((b for b in profile.buffs if b in have and b != b0), None)
        if b1 is not None:
            plan.roles["energy_shield"] = b1

    if 220 in have:
        plan.roles["town_portal"] = 220
    elif profile is not None and 219 in have:
        plan.roles["town_portal"] = 219
    return plan


def cell_center(c: int, r: int, k: float = 1.0) -> Tuple[int, int]:
    return (int((CELL_X0 + c * CELL_PITCH) * k),
            int((CELL_Y0 - r * CELL_PITCH) * k))


def changed_cells(before: np.ndarray, after: np.ndarray, k: float = 1.0
                  ) -> List[Tuple[int, int]]:
    """Popup cells that appeared: (col, row), bottom row first."""
    out = []
    half = int(20 * k)
    for r in range(ROWS):
        for c in range(COLS):
            x, y = cell_center(c, r, k)
            a = before[y - half:y + half, x - half:x + half].astype(np.float32)
            b = after[y - half:y + half, x - half:x + half].astype(np.float32)
            if a.size == 0 or a.shape != b.shape:
                continue
            if float(np.abs(a - b).mean()) > CHANGED:
                out.append((c, r))
    return out


class SkillBinder:
    def __init__(self, reader, input_ctl, grab, keys,
                 sleep: Callable[[float], None] = time.sleep,
                 interrupted: Optional[Callable[[], bool]] = None,
                 k: float = 1.0):
        self.r = reader
        self.input = input_ctl
        self.grab = grab                 # () -> full-screen BGR or None
        self.keys = keys
        self.sleep = sleep
        self.interrupted = interrupted or (lambda: False)
        self.k = k
        self.cells: Dict[int, Tuple[int, int]] = {}    # skill -> (col,row)
        self._cells_for: Optional[frozenset] = None
        self.done_for: Optional[frozenset] = None

    # ---- reading ---------------------------------------------------------
    def right(self) -> Optional[int]:
        try:
            return self.r.active_skill(right=True)
        except Exception:
            return None

    def _grab(self) -> Optional[np.ndarray]:
        try:
            return self.grab()
        except Exception:
            return None

    def selects(self, key: str) -> Optional[int]:
        """Press `key`; which right skill does it select?"""
        self.input.press_key(key)
        self.sleep(0.25)
        return self.right()

    # ---- the popup -------------------------------------------------------
    def _open_popup(self) -> None:
        self.input.click(int(RIGHT_BOX[0] * self.k),
                         int(RIGHT_BOX[1] * self.k))
        self.sleep(0.4)

    def map_cells(self, learned: frozenset) -> Dict[int, Tuple[int, int]]:
        """skill id -> popup cell, by clicking each cell once."""
        if self._cells_for == learned and self.cells:
            return self.cells
        self.input.move_to(int(960 * self.k), int(300 * self.k))
        self.sleep(0.2)
        before = self._grab()
        self._open_popup()
        after = self._grab()
        self.input.click(int(RIGHT_BOX[0] * self.k),
                         int(RIGHT_BOX[1] * self.k))     # close it again
        self.sleep(0.3)
        if before is None or after is None:
            logger.warning("SKILL KEYS: no screenshot -- cannot find the "
                           "popup cells")
            return {}
        cells = changed_cells(before, after, self.k)
        logger.info("SKILL KEYS: popup shows %d skill cells", len(cells))
        found: Dict[int, Tuple[int, int]] = {}
        for c, r in cells:
            if self.interrupted():
                break
            self._open_popup()
            self.input.click(*cell_center(c, r, self.k))
            self.sleep(0.3)
            sid = self.right()
            if sid is not None:
                found.setdefault(sid, (c, r))
        self.cells, self._cells_for = found, learned
        logger.info("SKILL KEYS: cells %s", {NAMES.get(s, s): cr
                                             for s, cr in found.items()})
        return found

    def bind(self, skill: int, key: str, cell: Tuple[int, int]) -> bool:
        self._open_popup()
        x, y = cell_center(*cell, self.k)
        self.input.move_to(x, y)
        self.sleep(0.3)
        self.input.press_key(key)               # "Press F1-F8 to bind"
        self.sleep(0.25)
        self.input.click(x, y)                  # select it: closes the popup
        self.sleep(0.3)
        return self.selects(key) == skill

    # ---- the whole job ---------------------------------------------------
    def run(self, build: Sequence[int] = (), profile=None) -> Dict[str, str]:
        """Bind every role whose key does not select its skill yet.
        Returns role -> outcome text (also logged)."""
        learned = self.r.skills()
        if learned is None or self.right() is None:
            logger.warning("SKILL KEYS: skills not readable from memory -- "
                           "leaving the hotkeys alone")
            return {}
        learned = frozenset(learned)
        plan = plan_roles(learned, build, profile=profile)
        out: Dict[str, str] = {}
        key_of_skill: Dict[int, str] = {}     # one skill has one key in D2
        for role, skill in plan.roles.items():
            if self.interrupted():
                break
            key = getattr(self.keys, role, None)
            if not key:
                continue
            name = NAMES.get(skill, skill)
            other = key_of_skill.get(skill)
            if other is not None and other != key:
                # e.g. single_target = Frozen Orb for a Blizzard / Orb sorc:
                # the same skill as secondary_aoe, already on its key. Binding
                # it again would move it off F2 (one skill, one key).
                out[role] = (f"{name} stays on {other.upper()} (the {role} "
                             f"key {key.upper()} is not needed)")
                continue
            if self.selects(key) == skill:
                out[role] = f"{key.upper()} {name} (already)"
                key_of_skill[skill] = key
                continue
            cells = self.map_cells(learned)
            if skill not in cells:
                out[role] = f"{key.upper()} {name}: not in the popup"
                continue
            ok = self.bind(skill, key, cells[skill])
            out[role] = f"{key.upper()} {name}" + (" bound" if ok
                                                   else ": FAILED")
            if ok:
                key_of_skill[skill] = key
        # leave the right button on the main attack
        if plan.roles.get("primary_aoe") is not None and \
                getattr(self.keys, "primary_aoe", None):
            self.selects(self.keys.primary_aoe)
        # roles whose key now casts their skill (combat asks: is the cheap
        # one-target spell really on its key?)
        self.bound = {r: plan.roles[r] for r, v in out.items()
                      if v.endswith("(already)") or v.endswith(" bound")}
        if all(not v.endswith("FAILED") for v in out.values()):
            self.done_for = learned
        logger.info("SKILL KEYS: %s", "; ".join(out.values()) or "nothing "
                    "to bind")
        return out

    def due(self) -> bool:
        learned = self.r.skills()
        return learned is not None and frozenset(learned) != self.done_for
