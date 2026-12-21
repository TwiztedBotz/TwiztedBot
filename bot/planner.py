"""
What to do next: level up, do a side quest, kill the act boss, or move on
to the next difficulty -- chosen from the character's level, its progress
and its readiness.

Structure taken from D2_Agent's leveling script (GainLevelBot.json in the
user's D2_Agent folder, cold-sorc autoleveling):
  * GainLevelRules: for each difficulty, which area to level in while the
    character's level is in [min_level, leave_level).
  * Side quests, each with the level at which it becomes worth doing.
  * LevelForNightmare / LevelForHell: when to move up a difficulty.
Their Normal table is used as the default; everything is editable in
progression.json next to the exe (written on first start).

Priorities, highest first:
  1. Not ready (no potions, broken gear, ...) -> town. (readiness.py)
  2. A finished quest whose reward was not collected -> collect it
     (Blood Raven's free mercenary, Den of Evil's skill point ...).
  3. The next quest IN ORDER (DEFAULT_QUESTS is the order a player does
     them, act by act) once its level is reached. Quests the bot cannot do
     yet, or gave up on, are skipped; it does not jump ahead to a later
     quest whose level is reached while an earlier one is still waiting
     for its level -- it levels up first.
  4. Otherwise level up in the area the table gives for this level.
  5. Difficulty done and level reached -> next difficulty.

User, 2026-11-15 18:16: "We completely missed The search for Cain quest,
we should attempt to complete quests in order for acts 1-3, act 4 is a bit
different and act 5 has some prerequisites like 1-3." The order and the
prerequisites (Quest.requires) follow the usual way through the game:
  Act 1  Den of Evil, Sisters' Burial Grounds (Blood Raven), The Search for
         Cain, The Forgotten Tower (Countess), Tools of the Trade, Andariel.
  Act 2  The Horadric Cube (Halls of the Dead 3, first: it is
         needed for the staff and Khalim's Will), Radament, the Horadric Staff (the Staff of Kings in Maggot
         Lair first, then the amulet from the Tainted Sun quest), the Arcane Sanctuary and the Summoner
         -- all needed to open Tal Rasha's tomb -- then Duriel.
  Act 3  Golden Bird (a drop), Blade of the Old Religion (Gidbinn), Lam
         Esen's Tome, the Blackened Temple (the council, who drop Khalim's
         Flail), Khalim's Will (eye, brain, heart, flail), Mephisto --
         Khalim's Will opens the Durance.
  Act 4  Izual and the Hellforge are optional; Diablo opens Act 5.
  Act 5  Shenk, the barbarians, Anya, then Nihlathak (needs Anya), the
         Ancients (minimum level 20/40/60), Baal (needs the Ancients).
main=True marks a quest the next act cannot be reached without.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import asdict, dataclass, field
from typing import Dict, List, Optional, Sequence

DIFFICULTIES = ["normal", "nightmare", "hell"]

# Nightmare and Hell: a quest's area may be this many levels above the
# character. 2026-12-14 Sparky (Fire Ball) cleared Nightmare Andariel at
# about 37 (Catacombs Level 4: monster level 43) while the planner still
# asked 45-50 for Nightmare Act 1. Quest levels in progression.json are the
# area's monster level minus this too (never under the Normal level), and
# capped along the quest line (see _cap_quest_levels below).
HIGHER_DIFF_GAP = 6
# a farm area picked on the Setup tab is left alone when its monsters are
# more than this many levels above the character in this difficulty
# (2026-12-20: 'farm Tower Cellar Level 5' from Nightmare carried into Hell,
# monster level 79 at character level 68)
FARM_AREA_GAP = HIGHER_DIFF_GAP

# Levels.txt ids (Act 1..5) used below
AREA_NAMES = {
    1: "Rogue Encampment", 2: "Blood Moor", 3: "Cold Plains",
    4: "Stony Field", 5: "Dark Wood", 6: "Black Marsh", 7: "Tamoe Highland",
    8: "Den of Evil", 16: "Pit Level 2", 17: "Burial Grounds",
    20: "Forgotten Tower", 28: "Barracks", 36: "Catacombs Level 3",
    37: "Catacombs Level 4", 38: "Tristram", 49: "Sewers Level 3",
    65: "Ancient Tunnels", 73: "Duriel's Lair", 76: "Spider Forest",
    83: "Travincal", 94: "Ruined Temple", 102: "Durance of Hate Level 3", 105: "Plains of Despair",
    106: "City of the Damned", 107: "River of Flame",
    108: "Chaos Sanctuary", 110: "Bloody Foothills", 111: "Frigid Highlands",
    114: "Frozen River", 132: "Worldstone Chamber",
}


@dataclass
class FarmRule:
    difficulty: int
    min_level: int
    leave_level: int
    area: int


@dataclass
class Quest:
    key: str
    act: int
    area: int
    level: Dict[str, int]          # difficulty -> level to do it at
    reward: str
    boss: bool = False             # an act boss: unlocks the next act
    npc: str = ""                  # who gives the reward
    claim: str = ""                # what to do to get it
    main: bool = False             # needed to reach the next act
    requires: List[str] = field(default_factory=list)  # quests before it


# D2_Agent's Normal GainLevelRules (areas by Levels.txt id), extended to 100
# and Nightmare / Hell so high-level characters always have a farm area.
DEFAULT_FARM = [
    FarmRule(0, 1, 4, 2), FarmRule(0, 4, 6, 3), FarmRule(0, 6, 9, 4),
    FarmRule(0, 9, 10, 5), FarmRule(0, 10, 11, 6), FarmRule(0, 11, 12, 7),
    FarmRule(0, 12, 15, 36), FarmRule(0, 15, 21, 65),
    FarmRule(0, 21, 24, 76), FarmRule(0, 24, 27, 106),
    FarmRule(0, 27, 29, 107), FarmRule(0, 29, 30, 111),
    FarmRule(0, 30, 100, 132),
    # Nightmare
    FarmRule(1, 1, 43, 36), FarmRule(1, 43, 48, 65),
    FarmRule(1, 48, 52, 76), FarmRule(1, 52, 56, 107),
    FarmRule(1, 56, 60, 111), FarmRule(1, 60, 100, 132),
    # Hell (monster levels in Hell: Cold Plains 68, Catacombs 3 73,
    # Rocky Waste 75, Spider Forest 79, River of Flame 85, Worldstone Keep
    # Level 1 85. The old table sent a level 61-72 character to the Pit
    # Level 2, monster level 85, to level up: 2026-12-20.)
    FarmRule(2, 1, 74, 3), FarmRule(2, 74, 79, 41),
    FarmRule(2, 79, 82, 76), FarmRule(2, 82, 86, 107),
    FarmRule(2, 86, 90, 128), FarmRule(2, 90, 100, 132),
]


def _act_of_area(area: Optional[int]) -> Optional[int]:
    if area is None or area < 1:
        return None
    for act, last in ((1, 39), (2, 74), (3, 102), (4, 108), (5, 136)):
        if area <= last:
            return act
    return None


def pick_farm_area(farm_rules: Sequence[FarmRule], difficulty: int,
                   level: int, act: Optional[int] = None,
                   learner=None, max_act: Optional[int] = None
                   ) -> Optional[int]:
    """Pick the best farming area for (difficulty, level), optionally constrained
    to a specific act, or to acts up to max_act (the acts the character has
    reached: 2026-12-19 a level-51 Nightmare character with Act 2 unfinished
    was sent to farm the Spider Forest in Act 3). Always falls back to the
    highest/nearest matching rule so level 99 characters never get None."""
    if max_act is not None:
        hit = pick_farm_area(
            [r for r in farm_rules if (_act_of_area(r.area) or 99) <= max_act],
            difficulty, level, act, learner)
        if hit is not None and (_act_of_area(hit) or 99) <= max_act:
            return hit
        low = [r for r in DEFAULT_FARM
               if (_act_of_area(r.area) or 99) <= max_act]
        hit = pick_farm_area(low, difficulty, level, act, learner) \
            if low else None
        if hit is not None and (_act_of_area(hit) or 99) <= max_act:
            return hit

    def _match(rules: Sequence[FarmRule], diff: Optional[int]) -> Optional[int]:
        pool = [r for r in rules
                if (diff is None or r.difficulty == diff)
                and (act is None or _act_of_area(r.area) == act)]
        if not pool:
            return None
        if learner is not None:
            cand_rules = [
                r for r in pool
                if r.min_level <= level < r.leave_level
            ]
            cands = list(dict.fromkeys(r.area for r in cand_rules))
            if len(cands) > 1:
                diff_idx = diff if diff is not None else difficulty
                diff_name = (DIFFICULTIES[diff_idx]
                             if 0 <= diff_idx < len(DIFFICULTIES) else "normal")
                try:
                    picked = learner.best_area(cands, diff_name)
                    if picked is not None:
                        return picked
                except Exception:
                    pass
        exact = next((r for r in pool if r.min_level <= level < r.leave_level),
                     None)
        if exact is not None:
            return exact.area
        below = [r for r in pool if r.min_level <= level]
        if below:
            return max(below, key=lambda r: (r.min_level, r.leave_level)).area
        return min(pool, key=lambda r: r.min_level).area

    hit = _match(farm_rules, difficulty)
    if hit is not None:
        return hit
    combined = list(farm_rules) + list(DEFAULT_FARM)
    hit = _match(combined, difficulty)
    if hit is not None:
        return hit
    return _match(combined, None)

DEFAULT_QUESTS = [
    # ---- Act 1 ------------------------------------------------------
    Quest("den_of_evil", 1, 8, {"normal": 5, "nightmare": 30, "hell": 73},
          "1 skill point", npc="akara", claim="talk"),
    Quest("blood_raven", 1, 17, {"normal": 6, "nightmare": 30, "hell": 74},
          "free Rogue mercenary", npc="kashya", claim="talk, then hire"),
    Quest("cain", 1, 5, {"normal": 8, "nightmare": 32, "hell": 62},
          "Cain identifies for free; Akara's reward", npc="akara",
          claim="talk"),
    Quest("countess", 1, 25, {"normal": 10, "nightmare": 36, "hell": 73},
          "runes (rune collection)"),
    Quest("tools_of_the_trade", 1, 28,
          {"normal": 13, "nightmare": 34, "hell": 64},
          "Charsi imbues one item", npc="charsi", claim="talk"),
    Quest("andariel", 1, 37, {"normal": 15, "nightmare": 37, "hell": 67},
          "Act 2", boss=True),
    # ---- Act 2 ------------------------------------------------------
    # The cube first: Halls of the Dead are level 12-13 monsters, and the
    # Horadric Staff and Khalim's Will are both made in it. Not main: a
    # character found past Act 2 is not assumed to have it -- the script
    # sees whether it is carried or stashed.
    Quest("horadric_cube", 2, 60, {"normal": 15, "nightmare": 39,
                                   "hell": 76},
          "the Horadric Cube (staff, Khalim's Will, recipes)"),
    Quest("radament", 2, 49, {"normal": 18, "nightmare": 38, "hell": 69},
          "1 skill point (book)"),
    # The staff before the amulet: Maggot Lair hangs off the Far Oasis, on
    # the way to the Lost City and the Valley of Snakes. User, 2026-11-23:
    # "we are skipping maggot lair for the staff" -- the Tainted Sun came
    # first and the staff had to wait for it. The staff script fetches the
    # Staff of Kings, then the Viper Amulet, then makes the staff; the
    # Tainted Sun is then only Drognan.
    Quest("horadric_staff", 2, 64, {"normal": 19, "nightmare": 40,
                                    "hell": 79},
          "Horadric Staff: opens Tal Rasha's tomb", main=True,
          requires=["horadric_cube"]),
    Quest("tainted_sun", 2, 61, {"normal": 19, "nightmare": 41, "hell": 77},
          "Viper Amulet (staff part)", main=True),
    Quest("arcane_sanctuary", 2, 74, {"normal": 21, "nightmare": 42,
                                      "hell": 73},
          "way to the Summoner", main=True,
          requires=["tainted_sun"]),       # the palace opens after it
    Quest("summoner", 2, 74, {"normal": 21, "nightmare": 42, "hell": 73},
          "way to Tal Rasha's tomb", main=True,
          requires=["arcane_sanctuary"]),
    # after Duriel, Jerhyn: Meshif only sails east once he has been told
    Quest("duriel", 2, 73, {"normal": 22, "nightmare": 43, "hell": 74},
          "Act 3", boss=True, npc="jerhyn", claim="talk",
          requires=["horadric_staff", "summoner"]),
    # ---- Act 3 ------------------------------------------------------
    Quest("golden_bird", 3, 76, {"normal": 23, "nightmare": 43, "hell": 73},
          "potion of life (+20 life)", npc="cain", claim="talk"),
    Quest("gidbinn", 3, 78, {"normal": 23, "nightmare": 44, "hell": 74},
          "a ring from Asheara", npc="ormus", claim="talk"),
    Quest("lam_esen", 3, 94, {"normal": 24, "nightmare": 47, "hell": 79},
          "5 stat points", npc="alkor", claim="talk"),
    # The council first: Khalim's Flail, the fourth part of the Will, drops
    # from them. It used to be the other way round (the temple needed the
    # Will), a deadlock -- neither could ever be done.
    Quest("blackened_temple", 3, 83, {"normal": 25, "nightmare": 48,
                                      "hell": 76},
          "the council (drops Khalim's Flail)", main=True),
    # No requires: the eye, brain and heart can be picked up any time (on
    # the way to other quests -- user, 2026-12-13), and the script's own
    # flail step is the council fight.
    Quest("khalims_will", 3, 85, {"normal": 25, "nightmare": 44,
                                  "hell": 73},
          "Khalim's Will: breaks the Compelling Orb", main=True),
    Quest("mephisto", 3, 102, {"normal": 25, "nightmare": 49, "hell": 77},
          "Act 4", boss=True, requires=["khalims_will",
                                        "blackened_temple"]),
    # ---- Act 4 ------------------------------------------------------
    Quest("izual", 4, 105, {"normal": 24, "nightmare": 50, "hell": 77},
          "2 skill points", npc="tyrael", claim="talk"),
    Quest("hellforge", 4, 107, {"normal": 27, "nightmare": 51, "hell": 79},
          "gems from the Hellforge"),
    Quest("diablo", 4, 108, {"normal": 28, "nightmare": 52, "hell": 79},
          "Act 5", boss=True),
    # ---- Act 5 ------------------------------------------------------
    Quest("shenk", 5, 110, {"normal": 29, "nightmare": 52, "hell": 74},
          "Larzuk sockets one item", npc="larzuk", claim="talk"),
    Quest("rescue_barbarians", 5, 111, {"normal": 30, "nightmare": 53,
                                        "hell": 75},
          "three runes from Qual-Kehk", npc="qual_kehk", claim="talk"),
    Quest("anya", 5, 114, {"normal": 34, "nightmare": 55, "hell": 77},
          "+10 all resistances (scroll)", npc="malah", claim="talk"),
    Quest("nihlathak", 5, 124, {"normal": 36, "nightmare": 58, "hell": 78},
          "Anya personalizes an item", npc="anya", claim="talk",
          requires=["anya"]),
    Quest("ancients", 5, 120, {"normal": 38, "nightmare": 62, "hell": 81},
          "way to the Worldstone Keep (level 20/40/60 needed)", main=True),
    Quest("baal", 5, 132, {"normal": 38, "nightmare": 60, "hell": 79},
          "next difficulty", boss=True, requires=["ancients"]),
]

# where moving up a difficulty takes you: level_for_nightmare / level_for_hell
# below (Blood Moor minus HIGHER_DIFF_GAP)
_LINE_ENTRY = {"nightmare": 30, "hell": 61}


def _uncapped_level(q: "Quest", diff: int, name: str) -> int:
    """The Nightmare/Hell level of `q` by its area alone: monster level
    minus HIGHER_DIFF_GAP, never under the Normal level. The rule before
    2026-12-20 and the 'old default' merge_quests upgrades."""
    from .area_levels import area_level
    alvl = area_level(q.area, diff)
    return max(q.level["normal"],
               (alvl - HIGHER_DIFF_GAP) if alvl else 0)


def _cap_quest_levels() -> None:
    """Nightmare and Hell quest levels follow the quest line: the area's
    rule (_uncapped_level), capped at one level per quest from the
    difficulty's entry level. Since a quest gives at least a level of XP,
    finishing one quest always leaves the character high enough for the
    next in order -- no farming first, and never an area harder than the
    quest itself. 2026-12-20: Hell Den of Evil asked level 73 (its area is
    monster level 79) while Sparky came out of Nightmare at 68, and the
    Hell farm table sent her to the Pit (85) to make up the difference.
    """
    for diff, name in ((1, "nightmare"), (2, "hell")):
        entry = _LINE_ENTRY[name]
        for i, q in enumerate(DEFAULT_QUESTS):
            q.level[name] = min(_uncapped_level(q, diff, name), entry + i)


_cap_quest_levels()


# names as the game's quest log shows them (Setup tab, dashboard)
QUEST_TITLES = {
    "den_of_evil": "Den of Evil",
    "blood_raven": "Sisters' Burial Grounds (Blood Raven)",
    "cain": "The Search for Cain",
    "countess": "The Forgotten Tower (Countess)",
    "tools_of_the_trade": "Tools of the Trade",
    "andariel": "Sisters to the Slaughter (Andariel)",
    "horadric_cube": "The Horadric Cube (Halls of the Dead)",
    "radament": "Radament's Lair",
    "tainted_sun": "The Tainted Sun",
    "horadric_staff": "The Horadric Staff",
    "arcane_sanctuary": "The Arcane Sanctuary",
    "summoner": "The Summoner",
    "duriel": "The Seven Tombs (Duriel)",
    "golden_bird": "The Golden Bird",
    "gidbinn": "Blade of the Old Religion",
    "khalims_will": "Khalim's Will",
    "lam_esen": "Lam Esen's Tome",
    "blackened_temple": "The Blackened Temple",
    "mephisto": "The Guardian (Mephisto)",
    "izual": "The Fallen Angel (Izual)",
    "hellforge": "Hell's Forge",
    "diablo": "Terror's End (Diablo)",
    "shenk": "Siege on Harrogath (Shenk)",
    "rescue_barbarians": "Rescue on Mount Arreat",
    "anya": "Prison of Ice (Anya)",
    "nihlathak": "Betrayal of Harrogath (Nihlathak)",
    "ancients": "Rite of Passage (Ancients)",
    "baal": "Eve of Destruction (Baal)",
}


def quest_title(key: str) -> str:
    return QUEST_TITLES.get(key, key.replace("_", " ").title())


def merge_quests(saved: List[dict]) -> List["Quest"]:
    """The quest list in the game's order (DEFAULT_QUESTS), with the level
    thresholds the user saved in progression.json. A file written before a
    quest was added still gets that quest (with its default levels)."""
    levels = {}
    for q in saved or []:
        try:
            levels[q["key"]] = dict(q.get("level") or {})
        except Exception:
            continue
    out = []
    for d in DEFAULT_QUESTS:
        lv = dict(d.level)
        saved = {k: int(v) for k, v in levels.get(d.key, {}).items()
                 if isinstance(v, (int, float))}
        # a Nightmare/Hell level still equal to the old default (the area
        # rule, uncapped) is upgraded to the quest-line level; a level the
        # user changed by hand is kept
        for diff, name in ((1, "nightmare"), (2, "hell")):
            if saved.get(name) == _uncapped_level(d, diff, name) \
                    and d.level[name] != _uncapped_level(d, diff, name):
                saved[name] = d.level[name]
        lv.update(saved)
        out.append(Quest(d.key, d.act, d.area, lv, d.reward, boss=d.boss,
                         npc=d.npc, claim=d.claim, main=d.main,
                         requires=list(d.requires)))
    return out


@dataclass
class Progression:
    level_for_nightmare: int = 30
    level_for_hell: int = 61
    farm: List[FarmRule] = field(default_factory=lambda: list(DEFAULT_FARM))
    quests: List[Quest] = field(default_factory=lambda: list(DEFAULT_QUESTS))
    side_quests_enabled: bool = True

    @classmethod
    def load(cls, path: str = "progression.json") -> "Progression":
        prog = cls()
        try:
            if os.path.exists(path):
                with open(path, "r", encoding="utf-8") as f:
                    d = json.load(f)
                prog.level_for_nightmare = d.get("level_for_nightmare",
                                                 prog.level_for_nightmare)
                prog.level_for_hell = d.get("level_for_hell",
                                            prog.level_for_hell)
                prog.side_quests_enabled = d.get("side_quests_enabled", True)
                if d.get("farm"):
                    prog.farm = [FarmRule(**r) for r in d["farm"]]
                    norm = [r for r in prog.farm if r.difficulty == 0]
                    if norm and max(r.leave_level for r in norm) <= 48:
                        top = max(norm, key=lambda r: r.leave_level)
                        top.leave_level = max(top.leave_level, 100)
                    have_diffs = {r.difficulty for r in prog.farm}
                    for r in DEFAULT_FARM:
                        if r.difficulty in (1, 2) and r.difficulty not in have_diffs:
                            prog.farm.append(FarmRule(**asdict(r)))
                if d.get("quests"):
                    prog.quests = merge_quests(d["quests"])
                    known = {q.get("key") for q in d["quests"]
                             if isinstance(q, dict)}
                    if any(q.key not in known for q in prog.quests):
                        # new quests in this version: write them in, with
                        # the user's levels kept
                        d["quests"] = [asdict(q) for q in prog.quests]
                        with open(path, "w", encoding="utf-8") as f:
                            json.dump(d, f, indent=1)
            else:
                with open(path, "w", encoding="utf-8") as f:
                    json.dump({"_help": "Leveling plan (from D2_Agent's "
                               "GainLevelRules). farm: level in 'area' while "
                               "min_level <= level < leave_level. quests: the "
                               "level to do each one at, per difficulty.",
                               "level_for_nightmare": prog.level_for_nightmare,
                               "level_for_hell": prog.level_for_hell,
                               "side_quests_enabled": prog.side_quests_enabled,
                               "farm": [asdict(r) for r in prog.farm],
                               "quests": [asdict(q) for q in prog.quests]},
                              f, indent=1)
        except Exception:
            pass
        return prog


@dataclass
class CharProgress:
    """Per character: quests done, rewards collected. Kept in
    progress_<name>.json until quest flags are read from memory."""
    difficulty: int = 0
    done: List[str] = field(default_factory=list)       # "normal:andariel"
    claimed: List[str] = field(default_factory=list)
    failed: Dict[str, int] = field(default_factory=dict)
    # active waypoints (Levels.txt ids) per difficulty, read from the menu
    waypoints: Dict[str, List[int]] = field(default_factory=dict)
    # the hired mercenary once seen ({"cls": 271}): a missing one is dead
    merc: Dict[str, int] = field(default_factory=dict)
    # steps of scripted quests (bot/quests.py): {"normal:cain": ["akara"]}
    steps: Dict[str, List[str]] = field(default_factory=dict)
    # the user's own marks from the Setup tab ({"nightmare:summoner":
    # False}): no guess (sync_for_character) and no quest-log sync changes
    # them; they stay until the user marks the quest again. Kept in the file
    # since 2026-12-19: "Mark not done" was undone within a second by the
    # act guess, and a session-only mark was lost on restart.
    manual: Dict[str, bool] = field(default_factory=dict)

    @classmethod
    def load(cls, path: str) -> "CharProgress":
        try:
            with open(path, "r", encoding="utf-8") as f:
                d = json.load(f)
            names = set(cls.__dataclass_fields__)
            return cls(**{k: v for k, v in d.items() if k in names})
        except Exception:
            return cls()

    def drop_marks(self, quests) -> List[str]:
        """Forget the user's marks on these quests in this difficulty (the
        game's own quest log covers them). The keys dropped."""
        keys = {self.key(q) for q in quests}
        gone = sorted(k for k in self.manual if k in keys)
        for k in gone:
            self.manual.pop(k, None)
        return gone

    def user_set(self, quest: str) -> bool:
        """The user marked this quest on the Setup tab."""
        return self.key(quest) in self.manual

    def save(self, path: str) -> None:
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(asdict(self), f, indent=1)
        except Exception:
            pass

    def key(self, quest: str) -> str:
        return f"{DIFFICULTIES[self.difficulty]}:{quest}"

    def is_done(self, quest: str) -> bool:
        return self.key(quest) in self.done

    def mark_done(self, quest: str) -> None:
        if not self.is_done(quest):
            self.done.append(self.key(quest))

    def is_claimed(self, quest: str) -> bool:
        return self.key(quest) in self.claimed

    def quest_steps(self, quest: str) -> set:
        return set(self.steps.get(self.key(quest), []))

    def mark_step(self, quest: str, step: str) -> None:
        got = self.steps.setdefault(self.key(quest), [])
        if step not in got:
            got.append(step)
            # a step done is progress: earlier failures no longer count
            # (2026-11-24 13:13: three misses at the Tainted Sun altar,
            # then the amulet and the staff, and the planner still had
            # horadric_staff as "gave up")
            self.failed.pop(self.key(quest), None)

    def mark_claimed(self, quest: str) -> None:
        self.mark_done(quest)
        if not self.is_claimed(quest):
            self.claimed.append(self.key(quest))

    def set_done(self, quest: str, done: bool) -> None:
        """The user's word from the Setup tab (the game's quest flags are
        not read yet): done = done and collected; not done = start over
        (steps and failures cleared)."""
        k = self.key(quest)
        if done:
            self.mark_claimed(quest)
        else:
            self.done = [x for x in self.done if x != k]
            self.claimed = [x for x in self.claimed if x != k]
            self.steps.pop(k, None)
        self.failed.pop(k, None)
        self.manual[k] = bool(done)

    def known_waypoints(self) -> Optional[set]:
        got = self.waypoints.get(DIFFICULTIES[self.difficulty])
        return set(got) if got is not None else None

    def set_waypoints(self, levels) -> None:
        self.waypoints[DIFFICULTIES[self.difficulty]] = sorted(levels)

    def apply_quest_log(self, done: set, reward_waiting: set,
                        known: set, allow_unmark: bool = True,
                        keep_claimed: frozenset = frozenset()) -> bool:
        """Make the record match the game's own quest log (read from memory,
        bot/memory/d2r_quests.py) for every quest in `known`: completed ->
        done and collected; reward waiting -> done, not collected; neither
        -> not done. The game is authoritative, so heuristic guesses from
        sync_for_character are overruled. Scripted-quest steps and failure
        counts are left alone. Returns True if anything changed.

        allow_unmark False: only add (done, collected) -- nothing is taken
        off the record. The caller passes False until the same log has been
        read twice: 2026-12-14 10:43:39 MT, during a death, one read
        (readable only that once) showed 4 quests done and un-marked Diablo,
        Hell's Forge, the Gidbinn, Lam Esen and more.

        keep_claimed: quests whose reward the bot saw arrive (skill points
        up after the talk): "reward waiting" does not take them off. 2026-
        12-19 18:51:30 MT, Izual: Tyrael gave the 2 points (spent 18:52:01)
        but the word read 0x2002 until at least 18:52:00 and 0x2001 by
        18:52:17 -- a second trip to Tyrael at 18:52:03, 40 s."""
        before = (list(self.done), list(self.claimed))
        for q in known:
            k = self.key(q)
            if q in done:
                self.mark_claimed(q)
            elif not allow_unmark:
                if q in reward_waiting and not self.is_done(q):
                    self.mark_done(q)
            elif q in reward_waiting:
                if q in keep_claimed:
                    self.mark_claimed(q)
                    continue
                self.mark_done(q)
                self.claimed = [x for x in self.claimed if x != k]
            else:
                self.done = [x for x in self.done if x != k]
                self.claimed = [x for x in self.claimed if x != k]
        return before != (self.done, self.claimed)

    def sync_for_character(self, prog: "Progression", level: int,
                           act: Optional[int] = None,
                           is_new_file: bool = False,
                           keep_quest: Optional[str] = None,
                           quest_points: Optional[int] = None,
                           cain_in_town: bool = False) -> bool:
        """Align quest progress with an existing character's act, level, and
        memory signals (quest skill points, Deckard Cain in town, mercenary,
        waypoints) so characters do not replay already-completed quests."""
        changed = False
        known = self.known_waypoints() or set()
        max_act = max([act or 1] + [a for a in (_act_of_area(w) for w in known)
                                   if a is not None])
        if max_act > 1:
            for q in prog.quests:
                if q.act < max_act and (q.boss or q.main) \
                        and q.key != keep_quest and not self.is_done(q.key) \
                        and not self.user_set(q.key):
                    self.mark_claimed(q.key)
                    changed = True
        if quest_points is not None:
            base = 4 * self.difficulty
            if quest_points >= base + 1 and keep_quest != "den_of_evil" \
                    and not self.is_claimed("den_of_evil") \
                    and not self.user_set("den_of_evil"):
                self.mark_claimed("den_of_evil")
                changed = True
            if quest_points >= base + 2 and keep_quest != "radament" \
                    and not self.is_claimed("radament") \
                    and not self.user_set("radament"):
                self.mark_claimed("radament")
                changed = True
            if quest_points >= base + 4 and keep_quest != "izual" \
                    and not self.is_claimed("izual") \
                    and not self.user_set("izual"):
                self.mark_claimed("izual")
                changed = True
        if cain_in_town and keep_quest != "cain" \
                and not self.is_claimed("cain") \
                    and not self.user_set("cain"):
            self.mark_claimed("cain")
            changed = True
        if self.difficulty == 0 and self.merc.get("cls") == 271 \
                and keep_quest != "blood_raven" \
                and ((quest_points or 0) >= 1 or level >= 8) \
                and not self.is_claimed("blood_raven") \
                    and not self.user_set("blood_raven"):
            self.mark_claimed("blood_raven")
            changed = True
        if is_new_file and level >= 60:
            diff = DIFFICULTIES[self.difficulty]
            for q in prog.quests:
                if q.key == keep_quest or self.is_done(q.key) \
                        or self.user_set(q.key):
                    continue
                if q.level.get(diff, 999) <= level - 25:
                    self.mark_claimed(q.key)
                    changed = True
        return changed


def progress_path_for(name: str) -> str:
    """Per-character progress file path (`progress_<name>.json`)."""
    safe = re.sub(r"[^A-Za-z0-9_-]", "_", (name or "").strip()).strip("_")
    return f"progress_{safe}.json" if safe else "progress.json"


@dataclass
class Objective:
    kind: str           # town | claim | quest | boss | farm | difficulty
    area: Optional[int]
    reason: str
    quest: Optional[str] = None

    def describe(self) -> str:
        where = ""
        if self.area:
            where = AREA_NAMES.get(self.area)
            if where is None:
                try:
                    from .memory.d2r_map import level_name
                    where = level_name(self.area)
                except Exception:
                    where = str(self.area)
        return f"{self.kind.upper()} {self.quest or ''} {where} -- {self.reason}"


def current_act(prog: Progression, cp: CharProgress) -> int:
    act = 1
    for q in prog.quests:
        if q.boss and cp.is_done(q.key):
            act = max(act, q.act + 1)
    return min(act, 5)


PRIORITIES = ("auto", "questing", "leveling", "farming")
QUEST_EARLY_LEVELS = 3        # "questing": take quests this many levels early


# A quest that, past a step, waits for another quest. The Horadric Staff is
# made in Act 2 town, but it goes into the Orifice in the true Tal Rasha's
# Tomb, and the tombs are in the Canyon of the Magi, reached through the
# portal the Summoner's death opens (2026-11-24 13:15: the staff was made
# at level 20, before the Arcane Sanctuary).
STEP_REQUIRES = {
    "horadric_staff": ("combine", ["summoner"]),
}


def _blocked_by(q: "Quest", cp: "CharProgress") -> List[str]:
    """The quests `q` waits for now: its own requires, and those of a
    step it has reached."""
    blocked = [r for r in q.requires if not cp.is_done(r)]
    step = STEP_REQUIRES.get(q.key)
    if step is not None and step[0] in cp.quest_steps(q.key):
        blocked += [r for r in step[1]
                    if not cp.is_done(r) and r not in blocked]
    return blocked


def _area_need(q: "Quest", difficulty: int,
               area_gap: Optional[int]) -> Optional[int]:
    """The character level the quest's area asks for (its monster level
    minus area_gap -- HIGHER_DIFF_GAP at least in Nightmare and Hell), or
    None."""
    if area_gap is None:
        return None
    if difficulty > 0:
        area_gap = max(area_gap, HIGHER_DIFF_GAP)
    from .area_levels import area_level
    alvl = area_level(q.area, difficulty)
    return (alvl - area_gap) if alvl else None


def _too_hard(q: "Quest", level: int, difficulty: int,
              area_gap: Optional[int], early: int = 0) -> Optional[str]:
    """Why the quest's area is too hard for `level` now, or None. Once the
    quest is due by its own level threshold (level + early) the quest line
    decides: a quest in order is never too hard, even when its area's
    monster level is above the gap (Hell Den of Evil: 79, due at 61). The
    area check guards quests pulled ahead of their threshold (a pick on
    the Setup tab, questing early)."""
    need = _area_need(q, difficulty, area_gap)
    if need is None or level >= need:
        return None
    diff = DIFFICULTIES[difficulty] if 0 <= difficulty < len(DIFFICULTIES) \
        else "normal"
    if level + early >= q.level.get(diff, 999):
        return None
    from .area_levels import area_level
    return (f"its area's monsters are level "
            f"{area_level(q.area, difficulty)}, level {need} first")


ACT_TOWNS = {1, 40, 75, 103, 109}
DETOUR_MAX = 6       # level changes added: a dungeon 3 levels deep, in and out


def _on_the_way(chosen: "Quest", cands: List["Quest"], here: Optional[int],
                stop_of, distance) -> Optional[tuple]:
    """(extra level changes, quest, stop area) of the open quest whose next
    stop -- an item to pick up -- costs the least to take in on the way to
    `chosen`, if that is at most DETOUR_MAX. User, 2026-12-13: on the way to
    the Gidbinn the bot passes Spider Cavern (Khalim's Eye) and Flayer
    Dungeon (his Brain). Fights (the council) keep their place in the
    order."""
    if here is None or distance is None:
        return None
    goal = stop_of(chosen.key, chosen.area) if stop_of else chosen.area
    if goal is None or goal in ACT_TOWNS:
        return None
    direct = distance(here, goal)
    if direct is None:
        return None
    best = None
    for c in cands:
        if c.key == chosen.key or c.boss:
            continue
        stop = stop_of(c.key, c.area, pickup=True) if stop_of else c.area
        if stop is None or stop in ACT_TOWNS:
            continue
        a, b = distance(here, stop), distance(stop, goal)
        if a is None or b is None:
            continue
        beyond = distance(goal, stop)
        if beyond is not None and direct + beyond == a:
            continue          # past the goal: after it, not on the way
        extra = a + b - direct
        if extra <= DETOUR_MAX and (best is None or extra < best[0]):
            best = (extra, c, stop)
    return best


def next_objective(level: int, prog: Progression, cp: CharProgress,
                   ready: bool = True, ready_why: str = "",
                   can_do: Optional[set] = None, priority: str = "auto",
                   farm_area: Optional[int] = None,
                   quest_choice: Optional[str] = None,
                   learner=None, area_gap: Optional[int] = None,
                   here: Optional[int] = None, stop_of=None, distance=None
                   ) -> Objective:
    """can_do: quest keys the bot is able to carry out now (navigation and
    scripts exist). Others are reported as due but skipped.

    priority (Setup tab):
      auto      quests when due, act bosses, otherwise level by the farm
                rules -- the bot decides (default)
      questing  quests and bosses first, up to QUEST_EARLY_LEVELS early
      leveling  no side quests; act bosses only (they open the next act),
                otherwise the farm rules for the level
      farming   no quests at all; stay in farm_area (or the level's area)
    Finished quests are still collected in every mode.

    quest_choice (questing only): the quest picked on the Setup tab comes
    first, whatever its level and place in the order, until it is done;
    then the game's order again. "auto"/None = the order.

    area_gap (Fights: Smart): a quest whose area's monsters are more than
    this many levels above the character waits -- level first -- whatever
    its threshold says (user, 2026-12-13: "how difficult the enemies will
    be in the next area we want to reach"). None: thresholds only.

    here, stop_of(key, default_area, pickup=False), distance(a, b): where
    the character is, where a quest's next stop is (None: in town or
    nothing left; with pickup=True only an item to pick up in the field)
    and how many level changes apart two levels are. Given all three, an
    open quest whose next stop is an item at most DETOUR_MAX level changes
    off the way to the chosen one is done first."""
    diff = DIFFICULTIES[cp.difficulty]
    if not ready:
        return Objective("town", 1, ready_why or "not ready")
    priority = priority if priority in PRIORITIES else "auto"
    if priority == "farming":
        for q in prog.quests:
            if q.npc and cp.is_done(q.key) and not cp.is_claimed(q.key) \
                    and (can_do is None or ("claim:" + q.key) in can_do):
                return Objective("claim", None,
                                 f"collect from {q.npc}: {q.reward} "
                                 f"({q.claim})", q.key)
        why = ""
        area = farm_area or None
        if area is not None:
            from .area_levels import area_level
            alvl = area_level(area, cp.difficulty)
            if alvl and level < alvl - FARM_AREA_GAP:
                # the picked farm area belongs to another difficulty (or is
                # above the character now): the farm rules decide instead
                why = (f"; farm area {area} is monsters level {alvl} here, "
                       f"{alvl - FARM_AREA_GAP} first")
                area = None
        if area is None:
            area = pick_farm_area(prog.farm, cp.difficulty, level,
                                  learner=learner,
                                  max_act=current_act(prog, cp))
        return Objective("farm", area,
                         f"level {level} (farming priority{why})")
    early = QUEST_EARLY_LEVELS if priority == "questing" else 0
    act = current_act(prog, cp)
    unclaimed = []
    for q in prog.quests:
        if q.npc and cp.is_done(q.key) and not cp.is_claimed(q.key):
            if can_do is None or ("claim:" + q.key) in can_do:
                return Objective("claim", None,
                                 f"collect from {q.npc}: {q.reward} "
                                 f"({q.claim})", q.key)
            unclaimed.append(f"{q.reward} from {q.npc}")
    skipped: List[str] = []
    waiting: Optional[Quest] = None
    if priority == "questing" and quest_choice and quest_choice != "auto":
        q = next((x for x in prog.quests if x.key == quest_choice), None)
        if q is not None and not cp.is_done(q.key):
            why = None
            if can_do is not None and q.key not in can_do:
                why = "the bot cannot do it yet"
            elif cp.failed.get(cp.key(q.key), 0) >= 3:
                why = "failed 3 times"
            elif _blocked_by(q, cp):
                why = "needs " + ", ".join(
                    quest_title(r) for r in _blocked_by(q, cp))
            elif _too_hard(q, level, cp.difficulty, area_gap, early):
                why = _too_hard(q, level, cp.difficulty, area_gap, early)
            if why is None:
                return Objective("boss" if q.boss else "quest", q.area,
                                 f"your pick on the Setup tab: {q.reward}",
                                 q.key)
            skipped.append(f"your pick {quest_title(q.key)} ({why})")
    pick_note = f" ({skipped[0]})" if skipped else ""
    diff_no = cp.difficulty

    def open_now(q: "Quest") -> bool:
        """Could be done now, its level threshold aside."""
        if q.act > act or cp.is_done(q.key):
            return False
        if not (q.boss or q.main) and (not prog.side_quests_enabled
                                       or priority == "leveling"):
            return False
        if cp.failed.get(cp.key(q.key), 0) >= 3:
            return False
        if can_do is not None and q.key not in can_do:
            return False
        return not _blocked_by(q, cp)

    def detour_ok(q: "Quest", stop: int) -> bool:
        """Smart fights: the stop's monsters are what count; classic: the
        quest's own level threshold."""
        if area_gap is None:
            return level + early >= q.level.get(diff, 999)
        from .area_levels import area_level
        mlvl = area_level(stop, diff_no)
        return mlvl is not None and mlvl <= level + area_gap

    def with_detour(chosen: "Quest", obj: Objective) -> Objective:
        if distance is None or here is None:
            return obj
        cands = [q for q in prog.quests if open_now(q)]
        memo: Dict[tuple, Optional[int]] = {}

        def dist(a, b):
            if (a, b) not in memo:
                try:
                    memo[(a, b)] = distance(a, b)
                except Exception:
                    memo[(a, b)] = None
            return memo[(a, b)]

        def stop(key, default, pickup=False):
            if stop_of is None:
                return default
            return stop_of(key, default, pickup=pickup)

        ok = [c for c in cands
              if (stop(c.key, c.area, pickup=True) is not None
                  and detour_ok(c, stop(c.key, c.area, pickup=True)))]
        best = _on_the_way(chosen, ok, here, stop, dist)
        if best is None:
            return obj
        extra, c, _s = best
        return Objective("boss" if c.boss else "quest", c.area,
                         f"level {level}: {c.reward} -- on the way to "
                         f"{quest_title(chosen.key)} (+{extra} level "
                         f"change{'s' if extra != 1 else ''})", c.key)

    for q in prog.quests:                 # the game's order
        if q.act > act or cp.is_done(q.key):
            continue
        if not (q.boss or q.main) and (not prog.side_quests_enabled
                                       or priority == "leveling"):
            continue                      # side quests are off
        if cp.failed.get(cp.key(q.key), 0) >= 3:
            skipped.append(f"{q.key} (gave up)")
            continue
        if can_do is not None and q.key not in can_do:
            skipped.append(q.key)
            continue
        blocked = _blocked_by(q, cp)
        if blocked:
            skipped.append(f"{q.key} (needs {', '.join(blocked)})")
            continue
        need = q.level.get(diff, 999)
        if level + early < need or _too_hard(q, level, cp.difficulty,
                                             area_gap, early):
            waiting = q                   # level up first, do not jump ahead
            break
        if q.boss:
            if q.key == "baal" and cp.difficulty < 2:
                need_d = (prog.level_for_nightmare if cp.difficulty == 0
                          else prog.level_for_hell)
                if level >= need_d:
                    return with_detour(q, Objective(
                        "boss", q.area,
                        f"then {DIFFICULTIES[cp.difficulty + 1]}", q.key))
            return with_detour(q, Objective(
                "boss", q.area, f"level {level}: {q.reward}{pick_note}",
                q.key))
        return with_detour(q, Objective(
            "quest", q.area, f"level {level} >= {need}: {q.reward}"
            f"{pick_note}", q.key))
    area = pick_farm_area(prog.farm, cp.difficulty, level, learner=learner,
                          max_act=current_act(prog, cp))
    note = ""
    if waiting is not None:
        # the quest line decides once a quest's threshold is reached (a due
        # quest is never 'too hard' by its area): the threshold is the wait
        need_lv = waiting.level.get(diff, 999) - early
        note += f" (next quest: {waiting.key} at level {need_lv})"
    if skipped:
        note += f" (skipped for now: {', '.join(skipped)})"
    if unclaimed:
        note += f" (reward waiting: {'; '.join(unclaimed)} -- collect it " \
                "yourself for now)"
    if priority != "auto":
        note += f" ({priority} priority)"
    return Objective("farm", area, f"level {level}{note}")
