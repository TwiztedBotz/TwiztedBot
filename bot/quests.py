"""
Quest scripts: quests that are more than "clear a level and kill what is
there". Each script looks at what is true now -- where the character is,
what quest items it carries, which steps it has done (CharProgress.steps,
kept in progress_<name>.json) -- and returns the stage to work on. The FSM
(bot/fsm.py, _quest_step) carries a stage out:

  kind "object"  go to `area`, find one of `objects` (object classes from
                 the game's objects.txt), walk up to it and click it; a
                 `portal` object that appears afterwards is taken to
                 `portal_to`
  kind "talk"    go to town and talk to `npc`

The game keeps its own quest flags too, but the copy found in PlayerData
(+0x40/+0x48/+0x50, three 96-byte bit buffers) was all zeros on both player
copies on 2026-11-15 18:25 -- with Den of Evil done -- so it is not the live
data and is not used.

The Search for Cain (Act 1), as a player does it:
  1. Dark Wood: click the Tree of Inifuss (object 30); it drops the Scroll
     of Inifuss (item bks), which is picked up.
  2. Rogue Encampment: talk to Akara; she reads the scroll and it becomes
     the Key to the Cairn Stones (item bkd).
  3. Stony Field: touch the five Cairn Stones (objects 17-21; 22 is a
     decoration); a red portal (object 60) opens to Tristram. Rakanishu and
     his pack guard the stones.
  4. Tristram: click Cain's gibbet (object 26) to free him.
  5. Back in town: talk to Akara for the reward. From then on Cain
     identifies items for free.
Object classes from objects.txt (blizzhackers d2data, checked 18:21):
17 StoneAlpha .. 21 StoneLambda (OperateFn 9), 26 Gibbet "Cain's Been
Captured" (10), 30 inifuss tree (12), 60 Permanent town portal (15).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Dict, Optional, Set, Tuple

TOWN_ACT1 = 1
DARK_WOOD, STONY_FIELD, TRISTRAM = 5, 4, 38

OBJ_TREE = 30
OBJ_STONES = (17, 18, 19, 20, 21)
OBJ_GIBBET = 26
OBJ_RED_PORTAL = 60

ITEM_SCROLL = "bks"            # Scroll of Inifuss (from the tree)
ITEM_KEY = "bkd"               # Key to the Cairn Stones (Akara read it)


@dataclass(frozen=True)
class Stage:
    name: str
    area: int                       # Levels.txt id (1 = Rogue Encampment)
    kind: str                       # "object" | "talk"
    objects: Tuple[int, ...] = ()
    npc: str = ""
    portal: int = 0                 # object class of a portal that opens
    portal_to: int = 0              # ... and where it leads
    loot: bool = False              # the object drops a quest item
    item: str = ""                  # ... this one (item code)
    seek: str = ""                  # "center": head for the level's middle
                                    # until the object is in memory
    note: str = ""


@dataclass
class QuestFacts:
    area: Optional[int]
    codes: Set[str] = field(default_factory=set)   # item codes carried
    steps: Set[str] = field(default_factory=set)   # steps done (saved)


def cain_stage(f: QuestFacts) -> Optional[Stage]:
    """The stage of The Search for Cain to work on, or None when done."""
    if "reward" in f.steps:
        return None
    if "gibbet" in f.steps:
        return Stage("reward", TOWN_ACT1, "talk", npc="akara",
                     note="Cain is free -- Akara's reward")
    if f.area == TRISTRAM:
        # Cain's cage stands in the town square, the middle of Tristram.
        # 19:44-19:46 live the bot fought its way round the edge (room by
        # room, nearest first) for 1.5 min without getting there.
        return Stage("gibbet", TRISTRAM, "object", (OBJ_GIBBET,),
                     seek="center",
                     note="free Cain from the gibbet in Tristram")
    if ITEM_KEY in f.codes or "akara" in f.steps:
        return Stage("stones", STONY_FIELD, "object", OBJ_STONES,
                     portal=OBJ_RED_PORTAL, portal_to=TRISTRAM,
                     note="touch the Cairn Stones, take the portal")
    if ITEM_SCROLL in f.codes:
        return Stage("akara", TOWN_ACT1, "talk", npc="akara",
                     note="Akara reads the Scroll of Inifuss")
    return Stage("tree", DARK_WOOD, "object", (OBJ_TREE,), loot=True,
                 item=ITEM_SCROLL, note="the Tree of Inifuss in Dark Wood")


# Tools of the Trade (Act 1): the Horadric Malus lies on its stand
# (objects.txt 108 "Malus", OperateFn 21) in the Barracks (28), guarded by
# The Smith. Click it, pick up the Malus (item hdm), bring it to Charsi.
# Her reward -- imbuing one item -- is a menu choice left to the user.
BARRACKS = 28
OBJ_MALUS = 108
ITEM_MALUS = "hdm"


def tools_stage(f: QuestFacts) -> Optional[Stage]:
    if "reward" in f.steps:
        return None
    if ITEM_MALUS in f.codes:
        return Stage("charsi", TOWN_ACT1, "talk", npc="charsi",
                     note="give the Horadric Malus to Charsi")
    return Stage("malus", BARRACKS, "object", (OBJ_MALUS,), loot=True,
                 item=ITEM_MALUS, note="the Horadric Malus in the Barracks")


# Act 2 (Lut Gholein) scripted quests:
#   horadric_staff:
#     1. Halls of the Dead Level 3 (60): Horadric Cube chest (354) -> box
#     2. Maggot Lair Level 3 (64): Staff of Kings chest (356) -> msf
#     3. Claw Viper Temple Level 2 (61): Tainted Sun Altar (149) -> vip
#     4. Talk to Drognan in Lut Gholein (40) -> quest ready (hst / cube)
#   arcane_sanctuary:
#     1. Arcane Sanctuary (74): Horazon's Journal (357) -> portal (60) to Canyon (46)
TOWN_ACT2 = 40
HALLS_OF_DEAD_3, CLAW_VIPER_2, MAGGOT_LAIR_3 = 60, 61, 64
ARCANE_SANCTUARY, CANYON_MAGI = 74, 46

OBJ_CUBE_CHEST = 354
OBJ_STAFF_CHEST = 356
OBJ_SUN_ALTAR = 149
OBJ_JOURNAL = 357

ITEM_CUBE = "box"
ITEM_STAFF_OF_KINGS = "msf"
ITEM_VIPER_AMULET = "vip"
ITEM_HORADRIC_STAFF = "hst"


def horadric_staff_stage(f: QuestFacts) -> Optional[Stage]:
    """Act 2: Horadric Cube + Staff of Kings + Viper Amulet -> Drognan."""
    if "reward" in f.steps or ITEM_HORADRIC_STAFF in f.codes:
        return None
    if ITEM_STAFF_OF_KINGS in f.codes and ITEM_VIPER_AMULET in f.codes:
        return Stage("reward", TOWN_ACT2, "talk", npc="drognan",
                     note="talk to Drognan with Staff & Amulet")
    if ITEM_CUBE not in f.codes and "cube" not in f.steps:
        return Stage("cube", HALLS_OF_DEAD_3, "object", (OBJ_CUBE_CHEST,),
                     loot=True, item=ITEM_CUBE,
                     note="the Horadric Cube in Halls of the Dead 3")
    if ITEM_STAFF_OF_KINGS not in f.codes:
        return Stage("staff", MAGGOT_LAIR_3, "object", (OBJ_STAFF_CHEST,),
                     loot=True, item=ITEM_STAFF_OF_KINGS,
                     note="the Staff of Kings in Maggot Lair 3")
    return Stage("amulet", CLAW_VIPER_2, "object", (OBJ_SUN_ALTAR,),
                 loot=True, item=ITEM_VIPER_AMULET, seek="center",
                 note="the Viper Amulet in Claw Viper Temple 2")


def arcane_sanctuary_stage(f: QuestFacts) -> Optional[Stage]:
    """Act 2: find Horazon's Journal in Arcane Sanctuary and take the portal."""
    if "reward" in f.steps or f.area == CANYON_MAGI:
        return None
    return Stage("journal", ARCANE_SANCTUARY, "object", (OBJ_JOURNAL,),
                 portal=OBJ_RED_PORTAL, portal_to=CANYON_MAGI,
                 note="Horazon's Journal in the Arcane Sanctuary")


# Act 3, 4, 5 scripted quests
TOWN_ACT3, TOWN_ACT4, TOWN_ACT5 = 75, 103, 109
FLAYER_JUNGLE, TRAVINCAL, SPIDER_CAVERN = 78, 83, 85
FLAYER_DUNGEON_3, SEWERS_A3_2, RUINED_TEMPLE = 91, 93, 94
RIVER_OF_FLAME = 107
FROZEN_RIVER, ARREAT_SUMMIT = 114, 120

OBJ_GIDBINN = 252
OBJ_TOME_STAND = 193
OBJ_COMPELLING_ORB = 404
OBJ_KHALIM_HEART_CHEST = 405
OBJ_KHALIM_BRAIN_CHEST = 406
OBJ_KHALIM_EYE_CHEST = 407
OBJ_HELLFORGE = 376
OBJ_FROZEN_ANYA = 460
OBJ_ANCIENTS_ALTAR = 546

ITEM_GIDBINN = "g34"
ITEM_TOME = "bbb"
ITEM_KHALIM_EYE = "qey"
ITEM_KHALIM_BRAIN = "qbr"
ITEM_KHALIM_HEART = "qhr"
ITEM_KHALIM_FLAIL = "qf1"
ITEM_KHALIM_WILL = "qf2"


def gidbinn_stage(f: QuestFacts) -> Optional[Stage]:
    if "reward" in f.steps:
        return None
    if ITEM_GIDBINN in f.codes:
        return Stage("reward", TOWN_ACT3, "talk", npc="ormus",
                     note="give the Gidbinn to Ormus")
    return Stage("gidbinn", FLAYER_JUNGLE, "object", (OBJ_GIDBINN,),
                 loot=True, item=ITEM_GIDBINN,
                 note="the Gidbinn in Flayer Jungle")


def lam_esen_stage(f: QuestFacts) -> Optional[Stage]:
    if "reward" in f.steps:
        return None
    if ITEM_TOME in f.codes:
        return Stage("reward", TOWN_ACT3, "talk", npc="alkor",
                     note="give Lam Esen's Tome to Alkor")
    return Stage("tome", RUINED_TEMPLE, "object", (OBJ_TOME_STAND,),
                 loot=True, item=ITEM_TOME,
                 note="Lam Esen's Tome in Ruined Temple")


def khalims_will_stage(f: QuestFacts) -> Optional[Stage]:
    if "reward" in f.steps or ITEM_KHALIM_WILL in f.codes:
        return None
    if ITEM_KHALIM_EYE not in f.codes:
        return Stage("eye", SPIDER_CAVERN, "object", (OBJ_KHALIM_EYE_CHEST,),
                     loot=True, item=ITEM_KHALIM_EYE,
                     note="Khalim's Eye in Spider Cavern")
    if ITEM_KHALIM_BRAIN not in f.codes:
        return Stage("brain", FLAYER_DUNGEON_3, "object",
                     (OBJ_KHALIM_BRAIN_CHEST,),
                     loot=True, item=ITEM_KHALIM_BRAIN,
                     note="Khalim's Brain in Flayer Dungeon 3")
    if ITEM_KHALIM_HEART not in f.codes:
        return Stage("heart", SEWERS_A3_2, "object", (OBJ_KHALIM_HEART_CHEST,),
                     loot=True, item=ITEM_KHALIM_HEART,
                     note="Khalim's Heart in Kurast Sewers 2")
    return Stage("orb", TRAVINCAL, "object", (OBJ_COMPELLING_ORB,),
                 seek="center", note="the Compelling Orb in Travincal")


def blackened_temple_stage(f: QuestFacts) -> Optional[Stage]:
    if "reward" in f.steps:
        return None
    return Stage("orb", TRAVINCAL, "object", (OBJ_COMPELLING_ORB,),
                 seek="center", note="the Council & Compelling Orb in Travincal")


def hellforge_stage(f: QuestFacts) -> Optional[Stage]:
    if "reward" in f.steps:
        return None
    return Stage("forge", RIVER_OF_FLAME, "object", (OBJ_HELLFORGE,),
                 seek="center", note="smash Mephisto's Soulstone at the Hellforge")


def anya_stage(f: QuestFacts) -> Optional[Stage]:
    if "reward" in f.steps:
        return None
    if "anya" in f.steps:
        return Stage("reward", TOWN_ACT5, "talk", npc="malah",
                     note="talk to Malah for the Scroll of Resistance")
    return Stage("anya", FROZEN_RIVER, "object", (OBJ_FROZEN_ANYA,),
                 note="free Anya in the Frozen River")


def ancients_stage(f: QuestFacts) -> Optional[Stage]:
    if "reward" in f.steps:
        return None
    return Stage("altar", ARREAT_SUMMIT, "object", (OBJ_ANCIENTS_ALTAR,),
                 seek="center", note="the Altar of the Heavens on Arreat Summit")


SCRIPTS: Dict[str, Callable[[QuestFacts], Optional[Stage]]] = {
    "cain": cain_stage,
    "tools_of_the_trade": tools_stage,
    "horadric_staff": horadric_staff_stage,
    "arcane_sanctuary": arcane_sanctuary_stage,
    "gidbinn": gidbinn_stage,
    "lam_esen": lam_esen_stage,
    "khalims_will": khalims_will_stage,
    "blackened_temple": blackened_temple_stage,
    "hellforge": hellforge_stage,
    "anya": anya_stage,
    "ancients": ancients_stage,
}


def stage_for(quest: str, facts: QuestFacts) -> Optional[Stage]:
    fn = SCRIPTS.get(quest)
    return fn(facts) if fn is not None else None


def talk_result(quest: str, stage: Stage, before: QuestFacts,
                after: QuestFacts) -> Tuple[Optional[str], str]:
    """After talking to stage.npc: (step to record or None, what happened).
    A None step means the talk did not do what it was for."""
    if quest == "cain" and stage.name == "akara":
        if ITEM_KEY in after.codes:
            return "akara", "Akara read the scroll: Key to the Cairn Stones"
        if ITEM_SCROLL not in after.codes and ITEM_SCROLL in before.codes:
            return "akara", "the scroll is gone from the bag (read)"
        return None, "the Scroll of Inifuss is still unread"
    if quest == "tools_of_the_trade" and stage.name == "charsi":
        if ITEM_MALUS not in after.codes:
            return "reward", ("Charsi has the Malus -- her imbue is yours "
                              "to choose (talk to her: Imbue)")
        return None, "the Malus is still in the bag"
    if stage.name == "reward":
        return "reward", f"talked to {stage.npc}"
    return stage.name, f"talked to {stage.npc}"
