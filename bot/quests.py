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
  kind "cube"    in town: transmute `recipe` (bot/cube_recipes.py) in the
                 Horadric Cube; `item` is what it makes
  kind "use"     right-click `item` in the bag (the Scroll of Resistance)
  kind "hold"    stay by `anchor` and fight what comes until the stage
                 function moves on (Baal's waves, the Ancients, a seal
                 boss); gives up after `hold_sec`
  kind "boss"    nothing to click: go to `area`, explore and fight; the
                 boss watch (memory/d2r_bosses.py) sees the boss die
  `wield`        an object stage that needs this item in hand (Khalim's
                 Will on the Compelling Orb): it is wielded first and the
                 old weapon put back after
  `insert`       an object stage that takes an item (the Horadric Staff
                 into the Orifice): the object's panel is opened and the
                 item put in its slot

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
    recipe: str = ""                # kind "cube": cube_recipes Recipe.name
    wield: str = ""                 # item code to hold for the object
    insert: str = ""                # item code to put into the object
                                    # (the staff into the Orifice)
    boss_first: Tuple[int, ...] = ()  # monster classes to kill before the
                                    # object is used (the Summoner before
                                    # his Journal)
    # where to look for `objects` when they are not loaded: preset classes
    # of the level (Frozen Anya stands on preset 460, not on her own class)
    preset: Tuple[int, ...] = ()
    # after the click a text box opens that has to be closed (the Altar of
    # the Heavens); success is then judged by `hold` monsters appearing
    dismiss: bool = False
    # kind "hold": stay near `anchor` (an object or monster class) and
    # fight until the stage function moves on (Baal's waves, the Ancients,
    # a seal boss). `hold` are the monsters it is waiting for or on.
    hold: Tuple[int, ...] = ()
    anchor: Tuple[int, ...] = ()
    anchor_is_monster: bool = False
    hold_sec: float = 0.0           # give up waiting after this long (0: 240)
    # record the step after one click even if the object does not change
    # (Frozen Anya: the first click only tells the game she was found)
    step_on_click: bool = False
    # fight everything in the stage's level, as when farming: the stage is
    # a kill (a unique for the Jade Figurine, the High Council for the
    # flail). Otherwise a scripted quest skips fights that are not in its
    # way. (Setup tab Fights: Classic)
    clear: bool = False
    # a talk whose answer may not be ready yet (Alkor brewing the Potion of
    # Life): "not yet" is no failure -- the quest is set aside and the NPC
    # asked again on a town visit at least this many seconds later
    retry_sec: float = 0.0
    # what the stage needs killed, for the fight-or-skip decision
    # (bot/engage.py, Fights: Smart): "elites" (any unique / champion),
    # "all", and/or these monster classes. hold and boss_first count too.
    kill: str = ""
    kill_classes: Tuple[int, ...] = ()


@dataclass
class QuestFacts:
    area: Optional[int]
    codes: Set[str] = field(default_factory=set)   # item codes carried
    steps: Set[str] = field(default_factory=set)   # steps done (saved)
    # Tal Rasha's tomb that leads to Duriel this game (d2r_nav.true_tomb),
    # None until memory has shown it
    true_tomb: Optional[int] = None
    # this game only (the FSM keeps them per game; see WATCH_OBJECTS /
    # WATCH_MONSTERS): object classes seen used (mode != 0), monster
    # classes seen dead, monster classes alive in the loaded rooms now and
    # object classes loaded now
    opened: Set[int] = field(default_factory=set)
    dead: Set[int] = field(default_factory=set)
    alive: Set[int] = field(default_factory=set)
    loaded: Set[int] = field(default_factory=set)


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
MON_SUMMONER = 250
# Harem 1-2, Palace Cellar 1-3, Arcane Sanctuary
PALACE_LEVELS = frozenset({50, 51, 52, 53, 54, 74})

OBJ_CUBE_CHEST = 354
OBJ_STAFF_CHEST = 356
OBJ_SUN_ALTAR = 149
OBJ_JOURNAL = 357
# Tal Rasha's tomb: the Orifice the staff goes into, and the way into
# Duriel's Lair it opens (objects.txt 152 and 100; the classes kolbot's
# Duriel script uses -- TODO verify live)
OBJ_ORIFICE = 152
OBJ_LAIR_ENTRANCE = 100
DURIELS_LAIR = 73

ITEM_CUBE = "box"
ITEM_STAFF_OF_KINGS = "msf"
ITEM_VIPER_AMULET = "vip"
ITEM_HORADRIC_STAFF = "hst"


def _cube_stage() -> Stage:
    return Stage("cube", HALLS_OF_DEAD_3, "object", (OBJ_CUBE_CHEST,),
                 loot=True, item=ITEM_CUBE,
                 note="the Horadric Cube in Halls of the Dead 3")


def horadric_cube_stage(f: QuestFacts) -> Optional[Stage]:
    """Act 2: the Horadric Cube, as soon as the character is in Act 2.
    User, 2026-11-23: "we didnt capture the cube quest in the halls of the
    dead for normal difficulty" -- it was only a step of the Horadric
    Staff (level 20), so the bot farmed past a level-13 area without it.
    Khalim's Will (Act 3) needs the cube too. Items carry over between
    difficulties, so a character that has it is done at once."""
    if "cube" in f.steps or f.codes & {ITEM_CUBE, ITEM_HORADRIC_STAFF}:
        return None
    return _cube_stage()


def horadric_staff_stage(f: QuestFacts) -> Optional[Stage]:
    """Act 2: Staff of Kings + Viper Amulet, transmuted in the Horadric
    Cube -> the Horadric Staff. (The old script talked to Drognan for it:
    the staff is made in the cube, Drognan only points to the palace.)
    Then the staff goes into the Orifice in the true tomb, which opens the
    way into Duriel's Lair."""
    if "reward" in f.steps or "orifice" in f.steps:
        return None
    if ITEM_HORADRIC_STAFF in f.codes:
        # while the true tomb is unknown, head for the lair: the router
        # searches the tombs one at a time and memory names the true one
        return Stage("orifice", f.true_tomb or DURIELS_LAIR, "object",
                     (OBJ_ORIFICE,), insert=ITEM_HORADRIC_STAFF,
                     note="the Horadric Staff into the Orifice in the "
                          "true tomb")
    if ITEM_CUBE not in f.codes and "cube" not in f.steps:
        return _cube_stage()     # normally done earlier: horadric_cube
    if ITEM_STAFF_OF_KINGS not in f.codes:
        return Stage("staff", MAGGOT_LAIR_3, "object", (OBJ_STAFF_CHEST,),
                     loot=True, item=ITEM_STAFF_OF_KINGS,
                     note="the Staff of Kings in Maggot Lair 3")
    if ITEM_VIPER_AMULET not in f.codes:
        return Stage("amulet", CLAW_VIPER_2, "object", (OBJ_SUN_ALTAR,),
                     loot=True, item=ITEM_VIPER_AMULET, seek="center",
                     note="the Viper Amulet in Claw Viper Temple 2")
    return Stage("combine", TOWN_ACT2, "cube", item=ITEM_HORADRIC_STAFF,
                 recipe="Horadric Staff",
                 note="Staff of Kings + Viper Amulet in the cube")


def tainted_sun_stage(f: QuestFacts) -> Optional[Stage]:
    """Act 2: the Viper Amulet from the Tainted Sun Altar, then Drognan.
    Normally the Horadric Staff script has already fetched the amulet (it
    comes after the Staff of Kings), so only the talk is left. Without the
    Staff of Kings the staff goes first: Maggot Lair is on the way."""
    if "reward" in f.steps:
        return None
    if f.codes & {ITEM_VIPER_AMULET, ITEM_HORADRIC_STAFF} \
            or "amulet" in f.steps:
        return Stage("reward", TOWN_ACT2, "talk", npc="drognan",
                     note="tell Drognan the sun is back")
    if ITEM_STAFF_OF_KINGS not in f.codes and "staff" not in f.steps:
        return Stage("staff", MAGGOT_LAIR_3, "object", (OBJ_STAFF_CHEST,),
                     loot=True, item=ITEM_STAFF_OF_KINGS,
                     note="the Staff of Kings in Maggot Lair 3 (on the way)")
    return Stage("amulet", CLAW_VIPER_2, "object", (OBJ_SUN_ALTAR,),
                 loot=True, item=ITEM_VIPER_AMULET, seek="center",
                 note="the Viper Amulet in Claw Viper Temple 2")


def arcane_sanctuary_stage(f: QuestFacts) -> Optional[Stage]:
    """Act 2: Drognan, then Jerhyn (the palace guards step aside), then
    Horazon's Journal in the Arcane Sanctuary and its portal to the Canyon.
    The two talks are skipped once the character is inside the palace."""
    if "reward" in f.steps or f.area == CANYON_MAGI:
        return None
    inside = f.area in PALACE_LEVELS
    if not inside and "drognan" not in f.steps:
        return Stage("drognan", TOWN_ACT2, "talk", npc="drognan",
                     note="Drognan points to the palace")
    if not inside and "jerhyn" not in f.steps:
        return Stage("jerhyn", TOWN_ACT2, "talk", npc="jerhyn",
                     note="Jerhyn opens the palace")
    # 2026-11-24 16:55: the Journal was clicked over and over while the
    # Summoner and his guards were alive -- chicken at 14% life. The Journal
    # opens the red portal only once he is dead.
    return Stage("journal", ARCANE_SANCTUARY, "object", (OBJ_JOURNAL,),
                 portal=OBJ_RED_PORTAL, portal_to=CANYON_MAGI,
                 boss_first=(MON_SUMMONER,),
                 note="Horazon's Journal in the Arcane Sanctuary")


# Act 3, 4, 5 scripted quests
TOWN_ACT3, TOWN_ACT4, TOWN_ACT5 = 75, 103, 109
FLAYER_JUNGLE, TRAVINCAL, SPIDER_CAVERN = 78, 83, 85
FLAYER_DUNGEON_3, SEWERS_A3_2, RUINED_TEMPLE = 91, 93, 94
RIVER_OF_FLAME = 107
FROZEN_RIVER, ARREAT_SUMMIT = 114, 120

# objects.txt: 251 "gidbinn altar", 252 "gidbinn decoy". 2026-12-14 01:02-01:04
# the bot clicked 252 nine times; it never changed mode ("did nothing").
OBJ_GIDBINN = 251
OBJ_TOME_STAND = 193
OBJ_COMPELLING_ORB = 404
OBJ_KHALIM_HEART_CHEST = 405
OBJ_KHALIM_BRAIN_CHEST = 406
OBJ_KHALIM_EYE_CHEST = 407
OBJ_HELLFORGE = 376
# Frozen Anya is object 558 ("fana", OperateFn 67). 460 is the dummy
# preset "Drehya Start Outside Town" that marks where she stands -- not
# clickable, but it says where to go. (objects.txt *ID column; the d2data
# row keys are one off past row 410.)
OBJ_FROZEN_ANYA = 558
PRESET_ANYA = 460
OBJ_ANCIENTS_ALTAR = 546

# The Gidbinn is weapon g33; g34 is The Golden Bird (misc.txt).
ITEM_GIDBINN = "g33"
ITEM_TOME = "bbb"
ITEM_KHALIM_EYE = "qey"
ITEM_KHALIM_BRAIN = "qbr"
ITEM_KHALIM_HEART = "qhr"
ITEM_KHALIM_FLAIL = "qf1"
ITEM_KHALIM_WILL = "qf2"


# The Golden Bird (Act 3): the first unique monster killed in Act 3 drops a
# Jade Figurine (j34). Meshif trades it for The Golden Bird (g34); Alkor
# turns the bird into a Potion of Life (xyz), drunk for +20 life. It used
# to be "sweep Spider Forest, then talk to Cain", which never had the
# figurine to show and gave nothing.
SPIDER_FOREST = 76
ITEM_JADE_FIGURINE = "j34"
ITEM_GOLDEN_BIRD = "g34"
ITEM_POTION_OF_LIFE = "xyz"


def golden_bird_stage(f: QuestFacts) -> Optional[Stage]:
    if ITEM_POTION_OF_LIFE in f.codes:
        return Stage("drink", TOWN_ACT3, "use", item=ITEM_POTION_OF_LIFE,
                     note="drink the Potion of Life (+20 life)")
    if "reward" in f.steps:
        return None
    if ITEM_GOLDEN_BIRD in f.codes:
        # user, 2026-12-13 21:57, with the bird from Meshif: "Now it needs
        # to talk to cain" -- Cain first, then Alkor makes the potion
        if "cain" not in f.steps:
            return Stage("cain", TOWN_ACT3, "talk", npc="cain",
                         note="show the Golden Bird to Cain")
        return Stage("alkor", TOWN_ACT3, "talk", npc="alkor",
                     note="give the Golden Bird to Alkor")
    if "alkor" in f.steps or "cain" in f.steps:
        # the bird was given away and no potion came yet: Alkor brews it
        # (user, 2026-12-13 22:17: "the time you have to wait for Alkor to
        # brew the potion") -- asked again later, never a failure
        return Stage("potion", TOWN_ACT3, "talk", npc="alkor",
                     retry_sec=120.0,
                     note="collect the Potion of Life from Alkor")
    if ITEM_JADE_FIGURINE in f.codes:
        return Stage("meshif", TOWN_ACT3, "talk", npc="meshif",
                     note="show the Jade Figurine to Meshif")
    return Stage("figurine", SPIDER_FOREST, "object", (), loot=True,
                 item=ITEM_JADE_FIGURINE, clear=True, kill="elites",
                 note="kill a unique monster in Act 3 for the Jade Figurine")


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
    """Act 3: eye, brain, heart and flail, transmuted into Khalim's Will,
    wielded to smash the Compelling Orb (then the old weapon goes back).
    The game's quest log (word 18) says when it is really done."""
    if "reward" in f.steps or "orb" in f.steps:
        return None
    if ITEM_KHALIM_WILL in f.codes:
        return Stage("orb", TRAVINCAL, "object", (OBJ_COMPELLING_ORB,),
                     seek="center", wield=ITEM_KHALIM_WILL,
                     note="smash the Compelling Orb with Khalim's Will")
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
    if ITEM_KHALIM_FLAIL not in f.codes:
        return _flail_stage()
    if ITEM_CUBE not in f.codes:
        return _cube_stage()     # back to Act 2: the Will is made in it
    return Stage("will", TOWN_ACT3, "cube", item=ITEM_KHALIM_WILL,
                 recipe="Khalim's Will",
                 note="eye + brain + heart + flail in the cube")


MON_COUNCIL = (345, 346, 347)     # councilmember1-3 (and their uniques)


def _flail_stage() -> Stage:
    # no object: the level is cleared (the High Council) and the flail
    # they drop is picked up (_quest_pick looks for `item` on the ground)
    return Stage("flail", TRAVINCAL, "object", (), loot=True,
                 item=ITEM_KHALIM_FLAIL, seek="center", clear=True,
                 kill_classes=MON_COUNCIL,
                 note="kill the High Council in Travincal for Khalim's Flail")


def blackened_temple_stage(f: QuestFacts) -> Optional[Stage]:
    """Act 3: kill the High Council in Travincal. Their flail is the last
    part of Khalim's Will, so the quest is over here once it is carried
    (the game's quest log, word 21, also marks it)."""
    if "reward" in f.steps or f.codes & {ITEM_KHALIM_FLAIL, ITEM_KHALIM_WILL}:
        return None
    return _flail_stage()


def hellforge_stage(f: QuestFacts) -> Optional[Stage]:
    if "reward" in f.steps:
        return None
    return Stage("forge", RIVER_OF_FLAME, "object", (OBJ_HELLFORGE,),
                 seek="center", note="smash Mephisto's Soulstone at the Hellforge")


ITEM_MALAH_POTION = "ice"        # Malah's Potion (thaws Anya)
ITEM_RESIST_SCROLL = "tr2"       # Scroll of Resistance (+10 all res, read)


def anya_stage(f: QuestFacts) -> Optional[Stage]:
    """Act 5, Prison of Ice, as a player does it:
      1. Frozen River: click Anya, frozen on her platform (preset 460) --
         nothing thaws yet, the game now wants Malah.
      2. Harrogath: Malah gives Malah's Potion (ice).
      3. Frozen River: click Anya with the potion in the bag: she thaws.
      4. Harrogath: Malah gives the Scroll of Resistance (tr2), which is
         read (right-click) for +10 to all resistances.
      5. Harrogath: talk to Anya -- the quest's last step (she opens the
         red portal to Nihlathak's Temple). Until then the game's quest
         log still asks for it, and Malah has nothing more to give:
         2026-12-20, 612 town trips to Malah in one night.
    The game's quest log (word 37) says when the quest itself is done."""
    if ITEM_RESIST_SCROLL in f.codes:
        return Stage("scroll", TOWN_ACT5, "use", item=ITEM_RESIST_SCROLL,
                     note="read the Scroll of Resistance")
    if "reward" in f.steps:
        if "anya_talk" not in f.steps:
            return Stage("anya_talk", TOWN_ACT5, "talk", npc="anya",
                         note="talk to Anya -- the quest's last step "
                              "(the portal to Nihlathak's Temple)")
        return None
    if "thaw" in f.steps:
        return Stage("reward", TOWN_ACT5, "talk", npc="malah",
                     note="Malah's reward: the Scroll of Resistance")
    if ITEM_MALAH_POTION in f.codes:
        return Stage("thaw", FROZEN_RIVER, "object", (OBJ_FROZEN_ANYA,),
                     preset=(PRESET_ANYA,),
                     note="thaw Anya with Malah's Potion")
    if "found" in f.steps:
        return Stage("potion", TOWN_ACT5, "talk", npc="malah",
                     note="Malah's Potion, to thaw Anya")
    return Stage("found", FROZEN_RIVER, "object", (OBJ_FROZEN_ANYA,),
                 preset=(PRESET_ANYA,), step_on_click=True,
                 note="find Anya frozen in the Frozen River")


# Act 5, Betrayal of Harrogath: once Anya is back in town she opens a red
# portal (object 60) to Nihlathak's Temple; Nihlathak waits at the end of
# the Halls of Vaught. Halls of Pain has a waypoint for later trips.
NIHLATHAKS_TEMPLE, HALLS_OF_ANGUISH, HALLS_OF_PAIN, HALLS_OF_VAUGHT = \
    121, 122, 123, 124
TEMPLE_LEVELS = frozenset({NIHLATHAKS_TEMPLE, HALLS_OF_ANGUISH,
                           HALLS_OF_PAIN, HALLS_OF_VAUGHT})


def nihlathak_stage(f: QuestFacts) -> Optional[Stage]:
    if "reward" in f.steps:
        return None
    if f.area in TEMPLE_LEVELS:
        # in the temple: the router walks the halls (or takes the Halls of
        # Pain waypoint on a later trip), the boss watch sees him die
        return Stage("nihlathak", HALLS_OF_VAUGHT, "boss",
                     note="kill Nihlathak in the Halls of Vaught")
    if "anya_talk" not in f.steps:
        return Stage("anya_talk", TOWN_ACT5, "talk", npc="anya",
                     note="Anya opens the portal to Nihlathak's Temple")
    return Stage("temple", TOWN_ACT5, "object", (OBJ_RED_PORTAL,),
                 portal=OBJ_RED_PORTAL, portal_to=NIHLATHAKS_TEMPLE,
                 note="Anya's portal to Nihlathak's Temple")


# Act 5, Rite of Passage: the Altar of the Heavens on Arreat Summit calls
# the three Ancients (the statues 537-539 come alive as 540-542: Talic,
# Madawc, Korlic). Clicking it opens a text box that has to be closed.
# Kill all three and the door to the Worldstone Keep (object 547) opens.
# They reset if the character leaves, so this is all one visit.
MON_ANCIENTS = (540, 541, 542)
OBJ_KEEP_DOOR = 547
WORLDSTONE_KEEP_1 = 128


def ancients_stage(f: QuestFacts) -> Optional[Stage]:
    if "reward" in f.steps:
        return None
    if f.area == ARREAT_SUMMIT:
        if set(MON_ANCIENTS) & f.alive:
            return Stage("fight", ARREAT_SUMMIT, "hold", hold=MON_ANCIENTS,
                         anchor=(OBJ_ANCIENTS_ALTAR,), hold_sec=300.0,
                         note="kill the three Ancients")
        if set(MON_ANCIENTS) <= f.dead:
            return None              # the game's log marks it done
        if OBJ_ANCIENTS_ALTAR in f.opened:
            # called: they come out of their statues
            return Stage("wake", ARREAT_SUMMIT, "hold", hold=MON_ANCIENTS,
                         anchor=(OBJ_ANCIENTS_ALTAR,), hold_sec=20.0,
                         note="the Ancients are waking")
    return Stage("altar", ARREAT_SUMMIT, "object", (OBJ_ANCIENTS_ALTAR,),
                 preset=(OBJ_ANCIENTS_ALTAR,), seek="center", dismiss=True,
                 hold=MON_ANCIENTS,
                 note="the Altar of the Heavens: call the Ancients")


# Act 5, Eve of Destruction. Baal sits on his throne (monster 543) in the
# Throne of Destruction and sends five waves (Colenzo's Warped Fallen and
# Shamans, Achmel's mummies, Bartuc's council, Ventar's Venom Lords,
# Lister's minions). After the fifth he walks into his portal (object 563)
# to the Worldstone Chamber, where Baal himself (544) is fought.
THRONE_OF_DESTRUCTION, WORLDSTONE_CHAMBER = 131, 132
MON_BAAL_THRONE = 543
MON_BAAL_CRAB = 544             # Baal himself, in the Worldstone Chamber
OBJ_BAAL_PORTAL = 563
WAVE_MONSTERS = (23, 62, 105, 381, 557, 558, 571)


def baal_stage(f: QuestFacts) -> Optional[Stage]:
    if MON_BAAL_CRAB in f.dead:
        return None
    if f.area == WORLDSTONE_CHAMBER:
        return Stage("baal", WORLDSTONE_CHAMBER, "boss",
                     note="kill Baal in the Worldstone Chamber")
    if f.area == THRONE_OF_DESTRUCTION and OBJ_BAAL_PORTAL in f.opened:
        # opened (mode != 0), not merely loaded: the portal object stands in
        # the throne room from the start and only becomes active after the
        # fifth wave dies and Baal walks into it (user, 2026-12-20: the bot
        # tried to enter it before the minion waves were killed)
        return Stage("portal", THRONE_OF_DESTRUCTION, "object",
                     (OBJ_BAAL_PORTAL,), portal=OBJ_BAAL_PORTAL,
                     portal_to=WORLDSTONE_CHAMBER,
                     note="Baal's portal to the Worldstone Chamber")
    return Stage("waves", THRONE_OF_DESTRUCTION, "hold",
                 hold=WAVE_MONSTERS, anchor=(MON_BAAL_THRONE,),
                 anchor_is_monster=True, hold_sec=420.0,
                 note="clear the throne room and Baal's five waves")


# Act 4, Terror's End. The five seals of the Chaos Sanctuary (objects.txt
# 392-396). Three of them call a seal boss when opened (OperateFn 54/55/56):
# 396 the Grand Vizier of Chaos (super unique on fingermage3, 306), 394
# Lord De Seis (doomknight3, 312), 392 the Infector of Souls (megademon3,
# 362). 395 and 393 are the plain halves of the Vizier and Infector pairs.
# With all five open and the three dead, Diablo (243) comes to the star.
CHAOS_SANCTUARY = 108
SEAL_GROUPS = (
    ("vizier", (395, 396), 306, "the Grand Vizier of Chaos"),
    ("seis", (394,), 312, "Lord De Seis"),
    ("infector", (393, 392), 362, "the Infector of Souls"),
)
ALL_SEALS = tuple(s for _n, seals, _b, _t in SEAL_GROUPS for s in seals)
SEAL_BOSSES = tuple(b for _n, _s, b, _t in SEAL_GROUPS)
MON_DIABLO = 243


def diablo_stage(f: QuestFacts) -> Optional[Stage]:
    if MON_DIABLO in f.dead:
        return None
    if f.area != CHAOS_SANCTUARY:
        return Stage("sanctuary", CHAOS_SANCTUARY, "boss",
                     note="to the Chaos Sanctuary")
    for name, seals, boss, title in SEAL_GROUPS:
        shut = tuple(s for s in seals if s not in f.opened)
        if shut:
            return Stage(f"seal_{name}", CHAOS_SANCTUARY, "object", shut,
                         preset=shut, boss_first=SEAL_BOSSES,
                         note=f"open the {title} seal"
                              + ("s" if len(shut) > 1 else ""))
        if boss not in f.dead:
            return Stage(name, CHAOS_SANCTUARY, "hold", hold=(boss,),
                         anchor=(seals[-1],), hold_sec=90.0,
                         note=f"kill {title} at the seal")
    return Stage("diablo", CHAOS_SANCTUARY, "boss", seek="center",
                 note="Diablo comes to the star")


SCRIPTS: Dict[str, Callable[[QuestFacts], Optional[Stage]]] = {
    "cain": cain_stage,
    "tools_of_the_trade": tools_stage,
    "horadric_cube": horadric_cube_stage,
    "horadric_staff": horadric_staff_stage,
    "tainted_sun": tainted_sun_stage,
    "arcane_sanctuary": arcane_sanctuary_stage,
    "golden_bird": golden_bird_stage,
    "gidbinn": gidbinn_stage,
    "lam_esen": lam_esen_stage,
    "khalims_will": khalims_will_stage,
    "blackened_temple": blackened_temple_stage,
    "hellforge": hellforge_stage,
    "anya": anya_stage,
    "nihlathak": nihlathak_stage,
    "ancients": ancients_stage,
    "baal": baal_stage,
    "diablo": diablo_stage,
}

# What the FSM watches per game for QuestFacts.opened / dead / alive /
# loaded, and in which levels (reading every unit everywhere would cost a
# memory pass per quest step for nothing).
WATCH_AREAS = frozenset({TOWN_ACT5, FROZEN_RIVER, ARREAT_SUMMIT,
                         THRONE_OF_DESTRUCTION, WORLDSTONE_CHAMBER,
                         CHAOS_SANCTUARY})
WATCH_OBJECTS = frozenset(ALL_SEALS + (OBJ_ANCIENTS_ALTAR, OBJ_BAAL_PORTAL,
                                       OBJ_RED_PORTAL, OBJ_FROZEN_ANYA))
WATCH_MONSTERS = frozenset(MON_ANCIENTS + SEAL_BOSSES + WAVE_MONSTERS
                           + (MON_BAAL_THRONE, MON_BAAL_CRAB, MON_DIABLO))


def stage_for(quest: str, facts: QuestFacts) -> Optional[Stage]:
    fn = SCRIPTS.get(quest)
    return fn(facts) if fn is not None else None


WAIT = "(wait)"     # talk_result: not ready yet -- ask again later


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
    if quest == "golden_bird" and stage.name == "meshif":
        if ITEM_GOLDEN_BIRD in after.codes:
            return "meshif", "Meshif traded the figurine for the Golden Bird"
        return None, "the Jade Figurine is still in the bag"
    if quest == "golden_bird" and stage.name in ("alkor", "potion"):
        if ITEM_POTION_OF_LIFE in after.codes:
            return "alkor", "Alkor made the Potion of Life"
        if stage.name == "alkor" and ITEM_GOLDEN_BIRD not in after.codes:
            return "alkor", "Alkor has the bird (no potion yet)"
        if stage.name == "potion" and ITEM_GOLDEN_BIRD not in after.codes:
            return WAIT, "Alkor is still brewing the Potion of Life"
        return None, "the Golden Bird is still in the bag"
    if quest == "anya" and stage.name == "potion":
        if ITEM_MALAH_POTION in after.codes:
            return "potion", "Malah gave her potion"
        return None, "no potion from Malah (Anya not found frozen yet?)"
    if quest == "anya" and stage.name == "reward":
        if ITEM_RESIST_SCROLL in after.codes:
            return "reward", "Malah gave the Scroll of Resistance"
        return "reward", "talked to Malah (no scroll seen in the bag)"
    if quest == "anya" and stage.name == "anya_talk":
        return "anya_talk", ("talked to Anya -- the quest is done and her "
                             "portal to Nihlathak's Temple opens")
    if stage.name == "reward":
        return "reward", f"talked to {stage.npc}"
    return stage.name, f"talked to {stage.npc}"
