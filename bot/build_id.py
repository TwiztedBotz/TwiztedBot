"""
Who is this character? Class and build from the game's own data.

Read from memory (bot/memory/d2r.py, verified 2026-11-15):
  * class: the player unit's class id (0 Amazon .. 6 Assassin, 7 Warlock)
  * skills: every skill node with its HARD points (points spent; +skills
    from gear do not count, so a level 99 Blizzard sorceress reads Blizzard
    20 whatever she wears) and the skills.txt name and owning class
  * level, strength/dexterity/vitality/energy

The build is matched against BUILDS below: each build has signature skills
(the damage skill people max) and support skills (synergies, masteries).
The best score wins; a character with points that fit nothing is reported
as "custom" with its top skills, never forced into a build.

Skill ids are skills.txt rows. Classic classes from the LoD table; the
Warlock's 30 skills (373-402) and class id 7 were read live from the
SkillTxt table on 2026-11-15.

What the bot can play today is reported honestly in `support`:
  "yes"      ranged casting at the target (what combat.py does now)
  "partial"  the attack works by casting at the target but the build
             wants positioning the bot does not do yet (Nova, hammers,
             traps)
  "not yet"  melee and summoner builds
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

CLASSES = {0: "Amazon", 1: "Sorceress", 2: "Necromancer", 3: "Paladin",
           4: "Barbarian", 5: "Druid", 6: "Assassin", 7: "Warlock"}

# skills.txt rows where the display name differs from the internal name
DISPLAY = {251: "Fire Blast", 256: "Shock Web", 261: "Charged Bolt Sentry",
           272: "Wake of Inferno", 223: "Werewolf", 228: "Werebear"}


@dataclass(frozen=True)
class BuildSpec:
    key: str
    name: str
    cls: int
    signature: Tuple[int, ...]           # any of these is the main skill
    support: Tuple[int, ...] = ()        # synergies / masteries
    all_of: Tuple[int, ...] = ()         # hybrid: every one must be invested
    secondary: Tuple[int, ...] = ()      # second attack (immunes, bosses)
    aura: Tuple[int, ...] = ()           # paladin aura to hold
    kind: str = "ranged"                 # ranged | nova | melee | summon | trap


B = BuildSpec
BUILDS: List[BuildSpec] = [
    # ---- Amazon (0)
    B("lightning_fury", "Lightning Fury Javazon", 0, (35,), (24, 34, 20, 14),
      secondary=(24, 34)),
    B("lightning_strike", "Lightning Strike Javazon", 0, (34, 24),
      (35, 20, 14), kind="melee"),
    B("bowazon", "Multishot/Strafe Bowazon", 0, (12, 26, 22), (33, 32, 9)),
    B("freezing_arrow", "Freezing Arrow Bowazon", 0, (31,), (11, 21)),
    B("fire_arrow", "Immolation Arrow Bowazon", 0, (27, 16), (7,)),
    B("poison_jav", "Poison Javazon", 0, (25, 15), ()),
    B("fend", "Fend Amazon", 0, (30,), (10,), kind="melee"),
    # ---- Sorceress (1)
    B("meteorb", "Meteorb Sorceress", 1, (56, 64), (47, 36, 61, 39, 65),
      all_of=(56, 64), secondary=(64,)),
    B("blizzard", "Blizzard Sorceress", 1, (59,), (39, 45, 55, 65),
      secondary=(55, 45, 64)),
    # Icy Veins "Blizzard Orb": Blizzard and Frozen Orb both maxed, cast
    # in each other's cooldowns (no global cooldown since patch 2.4)
    B("blizzard_orb", "Blizzard Orb Sorceress", 1, (59, 64),
      (65, 39, 55, 45), all_of=(59, 64), secondary=(64, 55)),
    B("frozen_orb", "Frozen Orb Sorceress", 1, (64,), (39, 65),
      secondary=(59, 45)),
    B("fire_ball", "Fire Ball Sorceress", 1, (47,), (36, 56, 61),
      secondary=(56,)),
    B("meteor", "Meteor Sorceress", 1, (56,), (36, 47, 61), secondary=(47,)),
    B("lightning", "Lightning Sorceress", 1, (53, 49), (38, 57, 48, 63),
      secondary=(49, 53)),
    B("nova", "Nova Sorceress", 1, (48,), (38, 42, 63), secondary=(53,),
      kind="nova"),
    B("hydra", "Hydra Sorceress", 1, (62,), (36, 47, 61)),
    B("fire_wall", "Fire Wall Sorceress", 1, (51,), (41, 46, 61)),
    B("enchant", "Enchant Sorceress", 1, (52,), (37,), kind="melee"),
    B("fire_bolt", "Fire Bolt Sorceress", 1, (36,), (47, 56, 61)),
    # ---- Necromancer (2)
    B("summoner", "Summoner Necromancer", 2, (70, 80, 95),
      (69, 79, 75, 85, 90, 94, 74), secondary=(74,), kind="summon"),
    B("bone", "Bone Necromancer", 2, (84, 93), (67, 78, 88, 68),
      secondary=(93, 84)),
    B("poison_nova", "Poison Nova Necromancer", 2, (92,), (73, 83, 91),
      kind="nova"),
    # ---- Paladin (3)
    B("hammerdin", "Hammerdin", 3, (112,), (113, 115, 108, 117),
      aura=(113,), kind="nova"),
    B("foh", "FoH Paladin", 3, (121,), (101, 123), secondary=(101,),
      aura=(123,)),
    B("smiter", "Smiter", 3, (97,), (122, 117), aura=(122,), kind="melee"),
    B("zealot", "Zealot", 3, (106,), (122, 98), aura=(122, 98),
      kind="melee"),
    B("charger", "Charger Paladin", 3, (107,), (98, 115), aura=(98,),
      kind="melee"),
    B("avenger", "Avenger Paladin", 3, (111,), (100, 105, 110, 123),
      aura=(123,), kind="melee"),
    B("holy_bolt", "Holy Bolt Paladin", 3, (101,), (112, 121, 99)),
    B("auradin", "Auradin", 3, (102, 114, 118), (100, 105, 110, 125),
      aura=(118, 102, 114), kind="melee"),
    # ---- Barbarian (4)
    B("whirlwind", "Whirlwind Barbarian", 4, (151,), (127, 128, 129, 134,
                                                       136), kind="melee"),
    B("frenzy", "Frenzy Barbarian", 4, (147,), (133, 127), kind="melee"),
    B("berserk", "Berserk Barbarian", 4, (152,), (130, 138), kind="melee"),
    B("singer", "Warcry Barbarian (Singer)", 4, (154,), (130, 138, 149, 155,
                                                          137), kind="nova"),
    B("leap_attack", "Leap Attack Barbarian", 4, (143,), (132,),
      kind="melee"),
    B("throw", "Throw Barbarian", 4, (140,), (135, 133)),
    B("concentrate", "Concentrate Barbarian", 4, (144,), (126, 139, 146),
      kind="melee"),
    # ---- Druid (5)
    B("wind", "Wind Druid", 5, (245, 250), (240, 230, 235), secondary=(250,)),
    B("fire_druid", "Elemental Fire Druid", 5, (234, 244, 249), (225, 229),
      kind="nova"),
    B("summon_druid", "Summoner Druid", 5, (247, 237), (227, 226, 236, 246,
                                                        241, 231, 222),
      kind="summon"),
    B("fury", "Fury Werewolf", 5, (248,), (223, 224, 232), kind="melee"),
    B("rabies", "Rabies Werewolf", 5, (238,), (222, 223, 224, 232),
      kind="melee"),
    B("werebear", "Werebear (Maul/Shock Wave)", 5, (233, 243), (228, 224),
      kind="melee"),
    B("fire_claws", "Fire Claws Druid", 5, (239,), (225, 229, 234),
      kind="melee"),
    # ---- Assassin (6)
    B("trapsin", "Trapsin (Lightning Sentry)", 6, (271, 276),
      (256, 261, 251), kind="trap"),
    B("fire_trapsin", "Fire Trapsin", 6, (272, 262), (251,), kind="trap"),
    B("kicksin", "Kicksin (Dragon Talon)", 6, (255,), (), kind="melee"),
    B("phoenix", "Phoenix Strike Assassin", 6, (280,), (259, 269, 274),
      kind="melee"),
    B("claws", "Martial Arts Assassin", 6, (260, 269, 274, 259, 254, 265),
      (252,), kind="melee"),
    B("blades", "Blade Assassin", 6, (266, 257, 277), ()),
    B("dragon_tail", "Dragon Tail Assassin", 6, (270,), (), kind="melee"),
    B("mind_blast", "Mind Blast Assassin", 6, (273,), (253,)),
    # ---- Warlock (7) -- builds per 2026 guides (Icy Veins, DiabloBytes)
    B("echoing_strike", "Echoing Strike Warlock", 7, (388,), (389, 391, 384),
      secondary=(389,)),
    B("mirrored_blades", "Mirrored Blades Warlock", 7, (392,), (388, 390)),
    B("abyss", "Abyss Warlock", 7, (402,), (397, 399, 395),
      secondary=(399,)),
    B("miasma", "Miasma Warlock", 7, (399, 395), (397, 402)),
    B("fire_warlock", "Fire Warlock", 7, (398, 401, 394), (380,),
      secondary=(401, 394)),
    B("blood_boil", "Blood Boil Warlock", 7, (380,), (378, 379),
      kind="nova"),
    B("warlock_summoner", "Summoner Warlock", 7, (373, 376, 377),
      (374, 382, 378), kind="summon"),
    B("cleave", "Cleave Warlock", 7, (391,), (), kind="melee"),
    B("eldritch_blast", "Eldritch Blast Warlock", 7, (384,), ()),
]

# Buffs to keep up, in order of preference within a group (first learned
# one of a group is used). Ids per class.
BUFFS: Dict[int, List[Tuple[int, ...]]] = {
    0: [(32,), (28,)],                         # Valkyrie, Decoy
    1: [(60, 50, 40), (58,), (57,)],           # armors, Energy Shield, TS
    2: [(68,)],                                # Bone Armor
    3: [(117,)],                               # Holy Shield
    4: [(149,), (155,), (138,)],               # BO, BC, Shout
    5: [(235,), (236, 226, 246)],              # Cyclone Armor, spirit
    6: [(267, 258), (279, 268), (278,)],       # Fade/BoS, shadow, Venom
    7: [(387,)],                               # Psychic Ward
}
CURSES: Dict[int, Tuple[int, ...]] = {
    2: (91, 66, 87),                           # Lower Resist, Amp, Decrep
    7: (393, 396, 400),                        # sigils
}
MOVEMENT = {54: "Teleport", 383: "Levitate", 275: "Dragon Flight",
            132: "Leap", 107: "Charge", 258: "Burst of Speed"}
SUPPORT = {"ranged": "yes", "nova": "partial", "trap": "partial",
           "melee": "not yet", "summon": "not yet"}


@dataclass
class Skill:
    id: int
    name: str
    cls: int
    hard: int = 0

    @property
    def label(self) -> str:
        return DISPLAY.get(self.id, self.name)


@dataclass
class CharacterProfile:
    class_id: Optional[int]
    class_name: str
    level: int
    stats: Dict[str, int] = field(default_factory=dict)
    skills: List[Skill] = field(default_factory=list)
    build: str = "custom"
    build_name: str = ""
    confidence: float = 0.0
    alternatives: List[Tuple[str, float]] = field(default_factory=list)
    kind: str = ""
    # the build guide that replaced the top-scoring build because that
    # one's guide never uses some of the character's points ("" = none)
    guide_fit: str = ""
    support: str = "not yet"
    attack: Optional[int] = None
    secondary: Optional[int] = None
    aura: Optional[int] = None
    buffs: List[int] = field(default_factory=list)
    curses: List[int] = field(default_factory=list)
    movement: List[str] = field(default_factory=list)
    leveling: bool = False
    points_spent: int = 0
    unspent: int = 0
    quest_points: Optional[int] = None
    name: str = ""
    detected_class: Optional[int] = None
    overridden: str = ""          # "", "class" or "build" (Setup tab)

    def skill(self, sid: Optional[int]) -> Optional[Skill]:
        return next((s for s in self.skills if s.id == sid), None)

    def label(self, sid: Optional[int]) -> str:
        s = self.skill(sid)
        return s.label if s else (str(sid) if sid is not None else "-")

    def summary(self) -> List[str]:
        top = sorted((s for s in self.skills
                      if s.hard > 0 and s.cls == self.class_id),
                     key=lambda s: -s.hard)[:8]
        lines = [
            f"CHARACTER: {self.name or '?'} -- level {self.level} "
            f"{self.class_name}; build: {self.build_name}"
            f"{' (leveling)' if self.leveling else ''} "
            + (f"[set by you: {self.overridden} override]"
               if self.overridden else f"[{self.confidence:.0%} sure]"),
            "  skills (hard points): " + (", ".join(
                f"{s.label} {s.hard}" for s in top) or "none"),
            "  stats: " + ", ".join(f"{k} {v}" for k, v in
                                     self.stats.items()),
            f"  attack: {self.label(self.attack)}; second: "
            f"{self.label(self.secondary)}"
            + (f"; aura: {self.label(self.aura)}" if self.aura else "")
            + (f"; buffs: {', '.join(self.label(b) for b in self.buffs)}"
               if self.buffs else "")
            + (f"; curses: {', '.join(self.label(c) for c in self.curses)}"
               if self.curses else "")
            + (f"; movement: {', '.join(self.movement)}"
               if self.movement else ""),
            f"  bot can play it: {self.support} ({self.kind})",
        ]
        if self.alternatives:
            lines.append("  also close: " + ", ".join(
                f"{n} {c:.0%}" for n, c in self.alternatives))
        if self.quest_points is not None:
            lines.append(f"  skill points: {self.points_spent} spent + "
                         f"{self.unspent} unspent = level "
                         f"{max(0, self.level - 1)} + {self.quest_points} "
                         f"from quests")
        if self.guide_fit:
            lines.insert(1, f"  build guide: the {self.guide_fit} guide never "
                         f"uses some of these points -- {self.build_name} "
                         "holds them all")
        return lines

    def as_dict(self) -> dict:
        return {
            "name": self.name, "class_id": self.class_id,
            "class": self.class_name, "level": self.level,
            "stats": self.stats, "build": self.build,
            "build_name": self.build_name,
            "confidence": round(self.confidence, 3),
            "alternatives": [[n, round(c, 3)] for n, c in self.alternatives],
            "kind": self.kind, "support": self.support,
            "attack": [self.attack, self.label(self.attack)],
            "secondary": [self.secondary, self.label(self.secondary)],
            "aura": [self.aura, self.label(self.aura)] if self.aura else None,
            "buffs": [[b, self.label(b)] for b in self.buffs],
            "curses": [[c, self.label(c)] for c in self.curses],
            "movement": self.movement, "leveling": self.leveling,
            "points_spent": self.points_spent, "unspent": self.unspent,
            "quest_points": self.quest_points,
            "overridden": self.overridden,
            "detected_class": CLASSES.get(self.detected_class),
            "skills": [[s.id, s.label, s.hard] for s in self.skills
                       if s.hard > 0 or s.cls == self.class_id],
        }


def score(spec: BuildSpec, hard: Dict[int, int]) -> float:
    if spec.all_of:
        if any(hard.get(s, 0) <= 0 for s in spec.all_of):
            return 0.0
        main = 1.6 * min(hard[s] for s in spec.all_of)
    else:
        main = max((hard.get(s, 0) for s in spec.signature), default=0)
    if main <= 0:
        return 0.0
    # Once Fire Ball (47) is learned, Fire Bolt (36) is its synergy rather than
    # the primary AoE attack -- let Fire Ball win over Fire Bolt.
    if spec.key == "fire_bolt" and hard.get(47, 0) >= 1:
        main = 0.2 * float(main)
    return float(main) + 0.25 * sum(min(20, hard.get(s, 0))
                                    for s in spec.support)


CLASS_IDS = {v.lower(): k for k, v in CLASSES.items()}
SPECS = {b.key: b for b in BUILDS}


def builds_for(class_id: Optional[int]) -> List[BuildSpec]:
    return [b for b in BUILDS if b.cls == class_id]


def identify(class_id: Optional[int], level: int,
             skills: Sequence[dict], stats: Optional[Dict[int, int]] = None,
             name: str = "", force_class: Optional[str] = None,
             force_build: Optional[str] = None) -> CharacterProfile:
    """skills: dicts from D2RReader.skill_info() (id, name, cls, hard).
    force_class / force_build: the user's override from the Setup tab
    ("auto" or None = use what was detected)."""
    detected_class = class_id
    spec_forced = SPECS.get(force_build) if force_build not in (
        None, "", "auto") else None
    if spec_forced is not None:
        class_id = spec_forced.cls
    elif force_class and force_class.lower() in CLASS_IDS:
        class_id = CLASS_IDS[force_class.lower()]
    prof = _identify(class_id, level, skills, stats, name)
    prof.detected_class = detected_class
    if spec_forced is not None:
        _apply_spec(prof, spec_forced,
                    {s.id: s.hard for s in prof.skills
                     if s.cls == class_id and s.hard > 0})
        prof.confidence = 1.0
        prof.alternatives = []
        prof.overridden = "build"
    elif class_id != detected_class:
        prof.overridden = "class"
    return prof


def _apply_spec(prof: "CharacterProfile", best: BuildSpec,
                own: Dict[int, int]) -> None:
    prof.build, prof.build_name = best.key, best.name
    prof.kind = best.kind
    prof.support = SUPPORT.get(best.kind, "not yet")
    sig = best.all_of or best.signature
    prof.attack = max(sig, key=lambda s: own.get(s, 0))
    prof.secondary = next((s for s in best.secondary
                           if s != prof.attack and own.get(s, 0) > 0), None)
    prof.aura = next((a for a in best.aura if own.get(a, 0) > 0), None)


def _identify(class_id: Optional[int], level: int,
              skills: Sequence[dict], stats: Optional[Dict[int, int]] = None,
              name: str = "") -> CharacterProfile:
    stats = stats or {}
    sk = [Skill(int(s["id"]), str(s.get("name", s["id"])),
                int(s.get("cls", 255)), int(s.get("hard", 0) or 0))
          for s in skills]
    prof = CharacterProfile(
        class_id=class_id, class_name=CLASSES.get(class_id, f"class "
                                                  f"{class_id}"),
        level=int(level or 0), skills=sk, name=name,
        stats={"str": stats.get(0, 0), "dex": stats.get(2, 0),
               "vit": stats.get(3, 0), "ene": stats.get(1, 0)})
    own = {s.id: s.hard for s in sk if s.cls == class_id and s.hard > 0}
    learned = {s.id for s in sk}
    prof.points_spent = sum(own.values())
    prof.unspent = int(stats.get(5, 0) or 0)
    if prof.level >= 1:
        prof.quest_points = prof.points_spent + prof.unspent - (prof.level
                                                                 - 1)
    ranked = sorted(((score(b, own), b) for b in BUILDS
                     if b.cls == class_id), key=lambda t: -t[0])
    ranked = [(sc, b) for sc, b in ranked if sc > 0]
    if ranked:
        best_sc, best = ranked[0]
        total = sum(sc for sc, _ in ranked[:3])
        _apply_spec(prof, best, own)
        prof.confidence = best_sc / total if total else 0.0
        # Build guides: the top score is a guess from the main skills; when
        # its guide has no place for some of the points and another guide
        # build holds every one, the character is that build (Sparky,
        # 2026-12-17: Blizzard 20 + Frozen Orb 4 scored "Blizzard", whose
        # guide never puts points in Frozen Orb -- Icy Veins' Blizzard Orb
        # maxes both).
        try:
            from .playbook import fitting_build, off_plan, resolve
            if resolve(best.key) and off_plan(best.key, own, prof.level):
                fit = fitting_build(class_id, own, prof.level,
                                    prefer=[b.key for _, b in ranked])
                if fit and fit != best.key and fit in SPECS:
                    _apply_spec(prof, SPECS[fit], own)
                    prof.guide_fit = best.key
        except Exception:
            pass
        prof.alternatives = [(b.name, sc / total) for sc, b in ranked[1:3]
                             if sc / total >= 0.15]
    else:
        top = sorted(own.items(), key=lambda t: -t[1])
        if top:
            prof.build_name = "custom: " + ", ".join(
                prof.label(s) for s, _ in top[:3])
            prof.attack = top[0][0]
            prof.kind = "unknown"
        else:
            prof.build_name = "no points spent"
            prof.kind = "ranged" if class_id in (0, 1, 2, 5, 7) else "melee"
            prof.support = SUPPORT.get(prof.kind, "yes")
            from .skill_keys import ALL_ATTACK_ORDER
            granted = {s.id for s in sk if s.cls == class_id}
            prof.attack = next((sid for sid in ALL_ATTACK_ORDER
                                if sid in granted), None)
    for group in BUFFS.get(class_id, []):
        got = next((b for b in group if b in learned), None)
        if got is not None:
            prof.buffs.append(got)
    prof.curses = [c for c in CURSES.get(class_id, ()) if own.get(c, 0) > 0]
    prof.movement = [n for sid, n in MOVEMENT.items() if sid in learned]
    prof.leveling = prof.level < 30 or max(own.values(), default=0) < 15
    return prof
