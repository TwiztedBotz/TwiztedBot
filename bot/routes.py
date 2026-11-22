"""
Declarative quest and farming routes, Normal -> Nightmare -> Hell.

Everything here is DATA.  The runner in quest_runner.py interprets it, so a
route can be retuned, reordered or extended without touching control flow.

Read this before trusting it end-to-end: steps whose kind is TALK, PORTAL,
WAYPOINT or FIND need a template image to locate their target on screen.
Templates are captured with the GUI's Template Capture tool and listed by
`required_templates()`.  Any step whose template is missing is SKIPPED with a
warning instead of crashing the run, so a partially calibrated install still
does the parts it can.  The quest-dialogue steps are the fragile ones; the
area-clearing and farming loops are the robust ones.

`immunities` on an area is an expectation hint that picks the opening attack
element.  It is not authoritative -- the combat engine's stalemate detector
is what actually saves a run from an unkillable pack.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Dict, List, Optional, Sequence, Set


class Kind(str, Enum):
    TOWN = "town"               # stash, repair, refill belt, sell
    WAYPOINT = "waypoint"       # open the WP panel and travel
    EXPLORE = "explore"         # A* toward a heading until found/exhausted
    FIND = "find"               # locate a template, move onto it
    PORTAL = "portal"           # click a portal/stairs template
    CLEAR = "clear"             # fight until the area is clear
    LOOT = "loot"               # pickit sweep
    TALK = "talk"               # NPC dialogue
    BOSS = "boss"               # boss fight (longer timeout, full buffs)
    POINTS = "points"           # spend skill/stat points
    FARM = "farm"               # repeat a named loop until target level
    GATE = "gate"               # refuse to continue below a level
    DIFFICULTY = "difficulty"   # advance to the next difficulty


@dataclass
class Step:
    kind: Kind
    target: str = ""
    # EXPLORE heading as a grid cell, FIND/TALK/PORTAL template name,
    # WAYPOINT area label, FARM loop name.
    template: str = ""
    grid_goal: Optional[Sequence[int]] = None
    dialogue: List[str] = field(default_factory=list)
    max_steps: int = 25
    timeout_sec: float = 120.0
    optional: bool = False
    note: str = ""


@dataclass
class Area:
    name: str
    immunities: Set[str] = field(default_factory=set)
    level_hint: int = 1


@dataclass
class Route:
    name: str
    difficulty: str
    act: int
    min_level: int
    steps: List[Step]
    note: str = ""


# --------------------------------------------------------------------------
# Immunity expectations.  Only well-established cases are listed; the key
# point for a cold build is that Act 2's Ancient Tunnels has no cold immunes,
# which is exactly why it is the classic Blizzard farming spot.
# --------------------------------------------------------------------------

AREA_IMMUNITIES: Dict[str, Set[str]] = {
    # Hell
    "hell/ancient_tunnels": set(),
    "hell/pit": {"cold"},
    "hell/chaos_sanctuary": {"cold", "lightning", "fire"},
    "hell/worldstone_keep": {"cold"},
    "hell/frozen_river": {"cold"},
    "hell/glacial_trail": {"cold"},
    "hell/travincal": {"fire", "lightning"},
    "hell/durance_of_hate": {"cold"},
    # Nightmare -- immunities begin appearing but are sparse
    "nightmare/chaos_sanctuary": {"fire"},
    "nightmare/worldstone_keep": set(),
}


def immunities_for(difficulty: str, area_key: str) -> Set[str]:
    return AREA_IMMUNITIES.get(f"{difficulty}/{area_key}", set())


# --------------------------------------------------------------------------
# Reusable fragments
# --------------------------------------------------------------------------


def town(note: str = "") -> Step:
    return Step(Kind.TOWN, note=note or "stash / repair / refill")


def points() -> Step:
    return Step(Kind.POINTS, note="allocate skill and stat points")


def clear_and_loot(timeout: float = 120.0) -> List[Step]:
    return [Step(Kind.CLEAR, timeout_sec=timeout), Step(Kind.LOOT)]


# --------------------------------------------------------------------------
# ACT 1
# --------------------------------------------------------------------------


def act1(difficulty: str) -> Route:
    steps: List[Step] = [
        town("start of Act 1"),
        points(),
        # Q1: Den of Evil
        Step(Kind.PORTAL, "blood_moor", template="exits/act1_town_to_blood_moor",
             note="leave Rogue Encampment"),
        Step(Kind.EXPLORE, "den_of_evil", template="entrances/den_of_evil",
             grid_goal=(20, 12), max_steps=20),
        Step(Kind.PORTAL, "den_of_evil", template="entrances/den_of_evil"),
        *clear_and_loot(180),
        Step(Kind.TALK, "akara", template="npc/akara",
             dialogue=["dialogue/first_option"], optional=True,
             note="turn in Den of Evil -> free respec"),
        points(),
        # Q2: Sisters' Burial Grounds
        Step(Kind.WAYPOINT, "cold_plains", template="waypoints/cold_plains",
             optional=True),
        Step(Kind.EXPLORE, "burial_grounds", template="entrances/burial_grounds",
             grid_goal=(14, 46), max_steps=24),
        Step(Kind.BOSS, "blood_raven", timeout_sec=150),
        Step(Kind.LOOT),
        Step(Kind.TALK, "kashya", template="npc/kashya",
             dialogue=["dialogue/first_option"], optional=True,
             note="free rogue mercenary -- take a cold or fire rogue"),
        # Q3: Tools of the Trade
        Step(Kind.WAYPOINT, "outer_cloister",
             template="waypoints/outer_cloister", optional=True),
        Step(Kind.EXPLORE, "barracks", template="entrances/barracks",
             grid_goal=(64, 20), max_steps=22),
        *clear_and_loot(180),
        Step(Kind.FIND, "horadric_malus", template="objects/horadric_malus",
             optional=True),
        # Q4: Search for Cain
        Step(Kind.WAYPOINT, "stony_field", template="waypoints/stony_field",
             optional=True),
        Step(Kind.FIND, "cairn_stones", template="objects/cairn_stones"),
        Step(Kind.PORTAL, "tristram", template="entrances/tristram_portal"),
        *clear_and_loot(200),
        # Q5: The Forgotten Tower (Countess -- rune farming)
        Step(Kind.WAYPOINT, "black_marsh", template="waypoints/black_marsh",
             optional=True),
        Step(Kind.EXPLORE, "forgotten_tower",
             template="entrances/forgotten_tower", grid_goal=(22, 18),
             max_steps=26),
        Step(Kind.PORTAL, "tower_cellar", template="entrances/tower_cellar"),
        Step(Kind.BOSS, "the_countess", timeout_sec=180),
        Step(Kind.LOOT),
        # Q6: Sisters to the Slaughter
        Step(Kind.WAYPOINT, "catacombs_2", template="waypoints/catacombs_2",
             optional=True),
        Step(Kind.EXPLORE, "catacombs_4", template="entrances/catacombs_4",
             grid_goal=(58, 44), max_steps=30),
        town("belt refill before Andariel"),
        Step(Kind.BOSS, "andariel", timeout_sec=240,
             note="Andariel: poison. Antidotes help a lot on Hell."),
        Step(Kind.LOOT),
        town("stash Andariel drops"),
        points(),
    ]
    gates = {"normal": 1, "nightmare": 40, "hell": 62}
    return Route(f"{difficulty}_act1", difficulty, 1, gates[difficulty], steps)


# --------------------------------------------------------------------------
# ACT 2
# --------------------------------------------------------------------------


def act2(difficulty: str) -> Route:
    steps: List[Step] = [
        town("arrive Lut Gholein"),
        points(),
        Step(Kind.TALK, "warriv_travel", template="npc/warriv",
             dialogue=["dialogue/travel_option"], optional=True),
        # Q1: Radament
        Step(Kind.EXPLORE, "sewers", template="entrances/sewers_lvl1",
             grid_goal=(40, 52), max_steps=18, optional=True),
        Step(Kind.BOSS, "radament", timeout_sec=150, optional=True,
             note="Radament drops a free skill book"),
        Step(Kind.LOOT, optional=True),
        # Q2: Horadric Staff
        Step(Kind.WAYPOINT, "dry_hills", template="waypoints/dry_hills",
             optional=True),
        Step(Kind.EXPLORE, "halls_of_the_dead",
             template="entrances/halls_of_the_dead", grid_goal=(60, 30),
             max_steps=24),
        *clear_and_loot(180),
        Step(Kind.FIND, "horadric_cube", template="objects/horadric_cube"),
        Step(Kind.WAYPOINT, "far_oasis", template="waypoints/far_oasis",
             optional=True),
        Step(Kind.EXPLORE, "maggot_lair", template="entrances/maggot_lair",
             grid_goal=(24, 40), max_steps=26),
        Step(Kind.FIND, "staff_of_kings", template="objects/staff_of_kings"),
        Step(Kind.WAYPOINT, "lost_city", template="waypoints/lost_city",
             optional=True),
        Step(Kind.EXPLORE, "claw_viper_temple",
             template="entrances/claw_viper_temple", grid_goal=(50, 20),
             max_steps=26),
        Step(Kind.FIND, "amulet_of_the_viper",
             template="objects/amulet_of_the_viper"),
        town("cube the staff"),
        # Q4/Q5: Arcane Sanctuary + Summoner
        Step(Kind.WAYPOINT, "arcane_sanctuary",
             template="waypoints/arcane_sanctuary", optional=True),
        Step(Kind.EXPLORE, "summoner", template="objects/summoner_platform",
             grid_goal=(70, 10), max_steps=40,
             note="Arcane Sanctuary is a teleport-friendly maze"),
        Step(Kind.BOSS, "the_summoner", timeout_sec=180),
        Step(Kind.FIND, "horazons_journal", template="objects/horazons_journal",
             optional=True),
        # Q6: Seven Tombs
        Step(Kind.WAYPOINT, "canyon_of_the_magi",
             template="waypoints/canyon_of_the_magi", optional=True),
        Step(Kind.EXPLORE, "true_tomb", template="entrances/true_tomb",
             grid_goal=(40, 14), max_steps=30,
             note="the true tomb matches the symbol from Horazon's journal"),
        *clear_and_loot(240),
        Step(Kind.FIND, "orifice", template="objects/tal_rasha_orifice"),
        town("belt refill before Duriel"),
        Step(Kind.BOSS, "duriel", timeout_sec=300,
             note="Duriel: holy freeze. Teleport out of melee immediately."),
        Step(Kind.LOOT),
        town(),
        points(),
    ]
    gates = {"normal": 14, "nightmare": 44, "hell": 66}
    return Route(f"{difficulty}_act2", difficulty, 2, gates[difficulty], steps)


# --------------------------------------------------------------------------
# ACT 3
# --------------------------------------------------------------------------


def act3(difficulty: str) -> Route:
    steps: List[Step] = [
        town("arrive Kurast Docks"),
        points(),
        # Khalim's Will
        Step(Kind.WAYPOINT, "spider_forest", template="waypoints/spider_forest",
             optional=True),
        Step(Kind.EXPLORE, "spider_cavern", template="entrances/spider_cavern",
             grid_goal=(28, 36), max_steps=26),
        Step(Kind.FIND, "khalims_eye", template="objects/khalims_eye"),
        Step(Kind.WAYPOINT, "flayer_jungle", template="waypoints/flayer_jungle",
             optional=True),
        Step(Kind.EXPLORE, "flayer_dungeon",
             template="entrances/flayer_dungeon", grid_goal=(56, 26),
             max_steps=28),
        Step(Kind.FIND, "khalims_brain", template="objects/khalims_brain"),
        Step(Kind.WAYPOINT, "kurast_bazaar", template="waypoints/kurast_bazaar",
             optional=True),
        Step(Kind.EXPLORE, "kurast_sewers", template="entrances/kurast_sewers",
             grid_goal=(34, 44), max_steps=24),
        Step(Kind.FIND, "khalims_heart", template="objects/khalims_heart"),
        # Lam Esen's Tome (free skill point)
        Step(Kind.EXPLORE, "ruined_temple", template="entrances/ruined_temple",
             grid_goal=(62, 34), max_steps=26, optional=True),
        Step(Kind.FIND, "lam_esens_tome", template="objects/lam_esens_tome",
             optional=True, note="free skill point from Alkor"),
        town("cube Khalim's Will"),
        # Travincal
        Step(Kind.WAYPOINT, "travincal", template="waypoints/travincal",
             optional=True),
        Step(Kind.BOSS, "high_council", timeout_sec=240,
             note="Council: fire/lightning enchanted. Kite hard."),
        Step(Kind.LOOT),
        Step(Kind.FIND, "compelling_orb", template="objects/compelling_orb"),
        # Mephisto
        Step(Kind.WAYPOINT, "durance_2", template="waypoints/durance_of_hate_2",
             optional=True),
        Step(Kind.EXPLORE, "durance_3", template="entrances/durance_3",
             grid_goal=(44, 20), max_steps=22),
        town("belt refill before Mephisto"),
        Step(Kind.BOSS, "mephisto", timeout_sec=300,
             note="Mephisto: the classic moat trick works if you want it"),
        Step(Kind.LOOT),
        town(),
        points(),
    ]
    gates = {"normal": 20, "nightmare": 48, "hell": 70}
    return Route(f"{difficulty}_act3", difficulty, 3, gates[difficulty], steps)


# --------------------------------------------------------------------------
# ACT 4
# --------------------------------------------------------------------------


def act4(difficulty: str) -> Route:
    steps: List[Step] = [
        town("arrive Pandemonium Fortress"),
        points(),
        Step(Kind.EXPLORE, "plains_of_despair",
             template="entrances/plains_of_despair", grid_goal=(30, 18),
             max_steps=22, optional=True),
        Step(Kind.BOSS, "izual", timeout_sec=200, optional=True,
             note="Izual: free skill points on turn-in"),
        Step(Kind.WAYPOINT, "river_of_flame",
             template="waypoints/river_of_flame", optional=True),
        Step(Kind.FIND, "hellforge", template="objects/hellforge",
             optional=True, note="Hell Forge rune -- do not skip on Hell"),
        Step(Kind.EXPLORE, "chaos_sanctuary",
             template="entrances/chaos_sanctuary", grid_goal=(66, 30),
             max_steps=30),
        town("belt refill before Diablo"),
        Step(Kind.CLEAR, timeout_sec=300, note="clear to the five seals"),
        Step(Kind.FIND, "seal_1", template="objects/seal", optional=True),
        Step(Kind.BOSS, "diablo", timeout_sec=420,
             note="Diablo: lightning hose. Max lightning resist first."),
        Step(Kind.LOOT),
        town(),
        points(),
    ]
    gates = {"normal": 24, "nightmare": 55, "hell": 74}
    return Route(f"{difficulty}_act4", difficulty, 4, gates[difficulty], steps)


# --------------------------------------------------------------------------
# ACT 5
# --------------------------------------------------------------------------


def act5(difficulty: str) -> Route:
    steps: List[Step] = [
        town("arrive Harrogath"),
        points(),
        Step(Kind.EXPLORE, "bloody_foothills",
             template="entrances/bloody_foothills", grid_goal=(24, 26),
             max_steps=22),
        Step(Kind.BOSS, "shenk", timeout_sec=200, optional=True),
        Step(Kind.WAYPOINT, "frigid_highlands",
             template="waypoints/frigid_highlands", optional=True),
        Step(Kind.FIND, "barbarian_prisoners",
             template="objects/prison_cage", optional=True,
             note="rescuing them gives a free skill point via Qual-Kehk"),
        Step(Kind.WAYPOINT, "crystalline_passage",
             template="waypoints/crystalline_passage", optional=True),
        Step(Kind.EXPLORE, "frozen_river", template="entrances/frozen_river",
             grid_goal=(50, 22), max_steps=26),
        Step(Kind.FIND, "anya", template="npc/anya_frozen",
             note="Anya: free resistance scroll -- important for Hell"),
        Step(Kind.TALK, "malah", template="npc/malah",
             dialogue=["dialogue/first_option"], optional=True),
        Step(Kind.WAYPOINT, "ancients_way", template="waypoints/ancients_way",
             optional=True),
        Step(Kind.EXPLORE, "arreat_summit", template="entrances/arreat_summit",
             grid_goal=(40, 12), max_steps=26),
        town("belt refill before the Ancients -- no portals allowed inside"),
        Step(Kind.BOSS, "the_ancients", timeout_sec=420,
             note="Ancients: cannot town portal out. Full belt or skip."),
        Step(Kind.WAYPOINT, "worldstone_keep_2",
             template="waypoints/worldstone_keep_2", optional=True),
        Step(Kind.EXPLORE, "throne_of_destruction",
             template="entrances/throne_of_destruction", grid_goal=(44, 16),
             max_steps=26),
        Step(Kind.BOSS, "baal_waves", timeout_sec=600,
             note="five minion waves then Baal"),
        Step(Kind.LOOT),
        town(),
        points(),
    ]
    gates = {"normal": 28, "nightmare": 60, "hell": 78}
    return Route(f"{difficulty}_act5", difficulty, 5, gates[difficulty], steps)


# --------------------------------------------------------------------------
# Farming loops -- these are what actually carry you between level gates, and
# they are far more reliable than the quest chain because they are a short
# repeated path with no dialogue.
# --------------------------------------------------------------------------


FARM_LOOPS: Dict[str, Route] = {
    # The only route that needs ZERO templates. Everything else depends on
    # captured images of waypoints, entrances and NPCs, so on a fresh
    # install every real route dies on its first navigation step -- which
    # makes the bot look broken when it is actually just uncalibrated.
    #
    # This one fights what is in front of it, loots, wanders a little, and
    # repeats. It exercises the parts that matter most (survival, potions,
    # targeting, kiting, pickit) and needs nothing but calibrated regions.
    # Walk your character somewhere with monsters, then start it.
    "grind_here": Route("grind_here", "normal", 1, 1, [
        Step(Kind.CLEAR, timeout_sec=90,
             note="fight whatever is on screen"),
        Step(Kind.LOOT),
        Step(Kind.EXPLORE, "wander", grid_goal=(60, 20), max_steps=4,
             timeout_sec=40, note="short hop, no template needed"),
        Step(Kind.CLEAR, timeout_sec=90),
        Step(Kind.LOOT),
    ], note="NO TEMPLATES NEEDED -- start here to validate the setup"),

    "tristram": Route("tristram", "normal", 1, 8, [
        Step(Kind.WAYPOINT, "stony_field", template="waypoints/stony_field"),
        Step(Kind.FIND, "cairn_stones", template="objects/cairn_stones"),
        Step(Kind.PORTAL, "tristram", template="entrances/tristram_portal"),
        *clear_and_loot(180),
        town(),
    ], note="clvl 8-14: dense, close to a waypoint, good early XP"),

    "countess": Route("countess", "normal", 14, 14, [
        Step(Kind.WAYPOINT, "black_marsh", template="waypoints/black_marsh"),
        Step(Kind.EXPLORE, "forgotten_tower",
             template="entrances/forgotten_tower", grid_goal=(22, 18)),
        Step(Kind.PORTAL, "tower_cellar", template="entrances/tower_cellar"),
        Step(Kind.BOSS, "the_countess", timeout_sec=180),
        Step(Kind.LOOT),
        town(),
    ], note="clvl 14-20: runes for Stealth / Ancient's Pledge / Spirit"),

    "tombs": Route("tombs", "normal", 20, 20, [
        Step(Kind.WAYPOINT, "canyon_of_the_magi",
             template="waypoints/canyon_of_the_magi"),
        Step(Kind.EXPLORE, "tomb", template="entrances/any_tomb",
             grid_goal=(40, 14)),
        *clear_and_loot(240),
        town(),
    ], note="clvl 20-26: gets you to Blizzard at 24"),

    "baal_normal": Route("baal_normal", "normal", 28, 28, [
        Step(Kind.WAYPOINT, "worldstone_keep_2",
             template="waypoints/worldstone_keep_2"),
        Step(Kind.EXPLORE, "throne_of_destruction",
             template="entrances/throne_of_destruction", grid_goal=(44, 16)),
        Step(Kind.BOSS, "baal_waves", timeout_sec=600),
        Step(Kind.LOOT),
        town(),
    ], note="clvl 28-40: best XP in Normal"),

    "baal_nightmare": Route("baal_nightmare", "nightmare", 5, 45, [
        Step(Kind.WAYPOINT, "worldstone_keep_2",
             template="waypoints/worldstone_keep_2"),
        Step(Kind.EXPLORE, "throne_of_destruction",
             template="entrances/throne_of_destruction", grid_goal=(44, 16)),
        Step(Kind.BOSS, "baal_waves", timeout_sec=600),
        Step(Kind.LOOT),
        town(),
    ], note="clvl 45-62: the standard pre-Hell grind"),

    "ancient_tunnels": Route("ancient_tunnels", "hell", 2, 62, [
        Step(Kind.WAYPOINT, "lost_city", template="waypoints/lost_city"),
        Step(Kind.EXPLORE, "ancient_tunnels",
             template="entrances/ancient_tunnels", grid_goal=(46, 30)),
        *clear_and_loot(300),
        town(),
    ], note="Hell endgame for a cold build: NO cold immunes here"),

    "pit": Route("pit", "hell", 1, 68, [
        Step(Kind.WAYPOINT, "black_marsh", template="waypoints/black_marsh"),
        Step(Kind.EXPLORE, "tamoe_highland", template="entrances/pit",
             grid_goal=(60, 18)),
        *clear_and_loot(300),
        town(),
    ], note="Hell: best item-level drops outside the ubers"),

    "chaos_hell": Route("chaos_hell", "hell", 4, 74, [
        Step(Kind.WAYPOINT, "river_of_flame",
             template="waypoints/river_of_flame"),
        Step(Kind.EXPLORE, "chaos_sanctuary",
             template="entrances/chaos_sanctuary", grid_goal=(66, 30)),
        Step(Kind.BOSS, "diablo", timeout_sec=420),
        Step(Kind.LOOT),
        town(),
    ], note="Hell endgame XP + drops; expect immunes, secondary element matters"),
}


# --------------------------------------------------------------------------
# The campaign: quest acts interleaved with XP gates and farm loops.
# --------------------------------------------------------------------------


@dataclass
class CampaignStage:
    label: str
    route: Optional[Route] = None
    farm_loop: str = ""
    farm_until_level: int = 0
    max_runs: int = 60
    difficulty: str = "normal"


def build_campaign() -> List[CampaignStage]:
    stages: List[CampaignStage] = [
        CampaignStage(label="Grind where you stand (no templates needed)",
                      farm_loop="grind_here", farm_until_level=100,
                      max_runs=1000, difficulty="normal"),
    ]
    for difficulty, gates in (("normal", (14, 20, 24, 28, 34)),
                              ("nightmare", (44, 48, 55, 60, 62)),
                              ("hell", (66, 70, 74, 78, 82))):
        builders = [act1, act2, act3, act4, act5]
        farms = {
            "normal": ["tristram", "countess", "tombs", "", "baal_normal"],
            "nightmare": ["", "", "", "", "baal_nightmare"],
            "hell": ["ancient_tunnels", "", "", "", "chaos_hell"],
        }[difficulty]
        for idx, builder in enumerate(builders):
            route = builder(difficulty)
            stages.append(CampaignStage(
                label=f"{difficulty.title()} Act {idx + 1}",
                route=route, difficulty=difficulty))
            loop = farms[idx]
            if loop:
                stages.append(CampaignStage(
                    label=f"{difficulty.title()} farm: {loop}",
                    farm_loop=loop, farm_until_level=gates[idx],
                    difficulty=difficulty))
        if difficulty != "hell":
            nxt = "nightmare" if difficulty == "normal" else "hell"
            stages.append(CampaignStage(
                label=f"Advance to {nxt.title()}", difficulty=nxt,
                route=Route(f"to_{nxt}", nxt, 1, 0,
                            [Step(Kind.DIFFICULTY, nxt)])))
    return stages


def all_routes() -> List[Route]:
    out: List[Route] = []
    for difficulty in ("normal", "nightmare", "hell"):
        for builder in (act1, act2, act3, act4, act5):
            out.append(builder(difficulty))
    out.extend(FARM_LOOPS.values())
    return out


def required_templates() -> List[str]:
    """Every template name the routes reference, for the GUI's asset checker."""
    from bot.menu_nav import (
        T_MAIN_MENU, T_OFFLINE, T_ONLINE, T_CHARACTER_SELECT,
        T_CHARACTER_SLOT, T_PLAY, T_CREATE_GAME,
        DIFFICULTY_TEMPLATES,
    )
    names: Set[str] = set()
    for route in all_routes():
        for step in route.steps:
            if step.template:
                names.add(step.template)
            for d in step.dialogue:
                names.add(d)
    # Menu navigation templates (for auto-new-game / chicken rejoin)
    names.add(T_MAIN_MENU)
    names.add(T_OFFLINE)
    names.add(T_ONLINE)
    names.add(T_CHARACTER_SELECT)
    names.add(T_CHARACTER_SLOT)
    names.add(T_PLAY)
    names.add(T_CREATE_GAME)
    names.update(DIFFICULTY_TEMPLATES.values())
    return sorted(names)
