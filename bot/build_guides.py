"""
Build and playstyle guides for every class, as data the bot can follow.

User, 2026-12-17: "We should also dive into build guides and play style
guides for such builds. In all classes" -- "play style is important for how
the bot plays, how it kites, how it builds up momentom".

Where it comes from (looked up 2026-12-17; D2R is at patch 3.4 / ladder
season 16, and 3.3 and 3.4 changed no class skills, so guides updated for
3.2 are current for skills):

  * LEVELING -- Icy Veins "<class> Fastest Leveling Build" tables, level by
    level (updated May 22 2026 for patch 3.2 by MrLlamaSC; the Druid page
    shows no update date). Rows a summary garbled are left out, never
    guessed (noted where it happens).
  * BUILDS -- Icy Veins build pages (skills, stats, mercenary, gear,
    breakpoints), with playstyle from Icy Veins, Maxroll, d2runewizard,
    PureDiablo and GamerGuides where those say more. Every play note is a
    paraphrase of a named source; mechanics (cooldowns, radii, charges)
    come from the game's own skill table (bot/skill_tree.py), not from
    the guides.

Skill names are the game's (or a guide name bot/skill_tree.ALIASES maps).
"skills" lists the build's skills in the order the guide maxes them;
prerequisites get their one point from the game data (playbook.py), so the
guides' "1 point to all prerequisites" needs no listing here.

Playstyle fields (all optional):
  kind      ranged | nova | melee | summon | trap   (build_id.BuildSpec)
  packs     the skill for groups;  single  for bosses / lone tough targets
  rotate    skills cast in turn while the others cool down (no global
            cooldown since patch 2.4 -- Icy Veins, Blizzard Orb page)
  aim       target | ahead (in front of the pack, so it walks in) | self
            (point blank around you) | line | corpse
  range     far | mid | close | melee
  kite      True: step away when monsters close in;  through: kite so
            they walk through the ground spell
  boss      skills to open bosses with (Static Field stops at its floor)
  momentum  how the build keeps its pace (charges, buffs, moving on)
  immune    element -> what the guides do about it
  buffs / curses / aura / travel_aura / corpse / summons
"""

from __future__ import annotations

IV = "https://www.icy-veins.com/d2/"
SOURCES = {
    "iv_lvl": "Icy Veins fastest leveling builds (May 22 2026, patch 3.2)",
    "iv": "Icy Veins build guides (header May 22 2026; Warlock pages "
          "updated for patch 3.2 on May 21 2026)",
    "mx_blizz": "https://maxroll.gg/d2/guides/blizzard-sorceress "
                "(Aug 10 2024, Season 8)",
    "mx_blizzfb": "https://maxroll.gg/d2/guides/blizzard-fireball-sorceress",
    "mx_light": "https://maxroll.gg/d2/guides/lightning-sorceress",
    "rw_blizz": "https://d2runewizard.com/guides/blizz-sorc (Apr 11 2025)",
    "rw_hammer": "https://d2runewizard.com/guides/hammerdin (Apr 11 2025)",
    "rw_summon": "https://d2runewizard.com/guides/summonmancer (Jul 22 2025)",
    "rw_echo": "https://d2runewizard.com/guides/echoing-strike-warlock-guide "
               "(Feb 22 2026)",
    "pd_blizz": "https://www.purediablo.com/?p=10665 (2021)",
    "gg_trap": "https://www.gamerguides.com/diablo-ii-resurrected/guide/"
               "characters/assassin-builds/trap-assassin",
    "gg_wind": "https://gamerguides.com/diablo-ii-resurrected/guide/"
               "characters/druid-builds/wind-druid",
    "patch34": "https://news.blizzard.com/en-us/article/24316567 (patch 3.4: "
               "no class skill changes)",
}

# Static Field cannot take a monster below this % of its life (Normal,
# Nightmare, Hell) -- Maxroll, Blizzard/Fire Ball Sorceress guide.
STATIC_FLOOR = (0.0, 33.0, 50.0)

# ---------------------------------------------------------------------------
# Leveling: Icy Veins tables. (level, skill): the point of that level;
# ("q", skill): a quest point (Den of Evil, Radament, Izual -- listed where
# the table lists it); (level, None): the table saves that point.
# ---------------------------------------------------------------------------


def _run(a, b, skill):
    return [(lv, skill) for lv in range(a, b + 1)]


LEVELING = {
    1: {  # Sorceress
        "url": IV + "sorceress-fastest-leveling-build",
        "target": "blizzard", "respec_level": 30,
        "rows": (_run(2, 4, "Charged Bolt") + [("q", "Charged Bolt"),
                 (5, None), (6, "Frost Nova"), (6, "Static Field")]
                 + _run(7, 11, "Charged Bolt") + _run(12, 17, "Nova")
                 + [("q", "Telekinesis"), (18, "Teleport"), (19, "Nova"),
                    (20, "Nova"), (21, "Ice Bolt"), (22, "Ice Blast"),
                    (23, "Glacial Spike"), ("q", "Nova"), ("q", "Nova")]
                 + _run(24, 29, "Blizzard")),
        "respec": [("Blizzard", 7), ("Cold Mastery", 1), ("Teleport", 1),
                   ("Static Field", 1), ("Frozen Armor", 1),
                   ("Glacial Spike", 13), ("Ice Blast", 6)],
        "respec_stats": {"strength": 35, "energy": 15},
        "after": (_run(31, 43, "Blizzard") + [("q", "Cold Mastery")] * 4
                  + _run(44, 57, "Cold Mastery") + [("q", "Cold Mastery")]
                  + _run(58, 63, "Glacial Spike") + [("q", "Glacial Spike")]
                  + _run(64, 75, "Ice Blast") + [("q", "Ice Blast")] * 2),
        "stats": "Str at 9-11 and 20-21; respec 35 Str and 15 Energy; "
                 "the rest Vitality",
        "note": "Hell immunes: a strong mercenary, or a few points in Fire "
                "Wall or Meteor.",
    },
    3: {  # Paladin
        "url": IV + "paladin-fastest-leveling-build",
        "target": "hammerdin", "respec_level": 18,
        "rows": ([(2, "Might"), (3, "Sacrifice"), (4, "Resist Fire"),
                  ("q", "Resist Fire"), (5, "Resist Fire")]
                 + _run(6, 11, "Holy Fire") + [(12, "Zeal")]
                 + _run(13, 17, "Holy Fire") + [("q", "Holy Fire")]),
        "respec": [("Blessed Hammer", 1), ("Vigor", 1), ("Blessed Aim", 7),
                   ("Concentration", 1)],
        "respec_stats": {"strength": 10},
        # (the table's extra Vigor/Blessed Aim/Concentration rows at levels
        # 19-20 did not survive the summary and are left out)
        "after": (_run(19, 37, "Blessed Hammer") + [("q", "Vigor")] * 2
                  + [("q", "Smite"), ("q", "Charge")]
                  + _run(38, 52, "Vigor")
                  + [("q", "Holy Shield"), ("q", "Concentration")]
                  + _run(53, 65, "Concentration")
                  + [("q", "Concentration")] * 2
                  + [("q", "Blessed Aim")] * 2
                  + _run(66, 75, "Blessed Aim")),
        "stats": "Dex 5 at level 2, Str at the respec and 24-25, Dex 39-46, "
                 "then 3 Vit + 2 Dex a level",
        "note": "Holy Fire early adds fire to physical hits; from 18-19 "
                "Blessed Hammer's magic damage clears almost anything -- "
                "learn its spiral's blind spots.",
    },
    2: {  # Necromancer
        "url": IV + "necromancer-fastest-leveling-build",
        "target": "bone", "respec_level": 28,
        "rows": (_run(2, 4, "Teeth") + [("q", "Teeth"), (5, "Teeth"),
                 (6, "Clay Golem")] + _run(7, 10, "Teeth")
                 + [(11, "Amplify Damage"), (12, "Iron Maiden")]
                 + _run(13, 17, "Teeth") + [("q", "Corpse Explosion")]
                 + _run(18, 27, "Bone Spear") + [("q", "Teeth")] * 2),
        "respec": [("Bone Spear", 11), ("Corpse Explosion", 5),
                   ("Bone Prison", 5), ("Bone Wall", 8)],
        "respec_stats": {"strength": 30},
        "after": (_run(29, 37, "Bone Spear") + [("q", "Bone Prison")] * 2
                  + _run(38, 48, "Bone Prison") + [("q", "Bone Prison")] * 2
                  + _run(49, 59, "Bone Wall") + [("q", "Bone Wall")]
                  + _run(60, 75, "Bone Spirit") + [("q", "Bone Spirit")] * 3),
        "stats": "Str at 9-10 and 20-21, 30 Str at the respec, the rest "
                 "Vitality",
        "note": "Bone Spear carries from 18; Bone Prison fills the screen to "
                "trap packs, then spear them and explode the corpses.",
    },
    0: {  # Amazon
        "url": IV + "amazon-fastest-leveling-build",
        "target": "lightning_fury", "respec_level": 35,
        "rows": ([(2, "Jab"), (3, None), (4, None), ("q", None), (5, None)]
                 + [x for lv in range(6, 10)
                    for x in ((lv, "Power Strike"), (lv, "Poison Javelin"))]
                 + _run(10, 17, "Poison Javelin") + [("q", "Lightning Bolt")]
                 + _run(18, 28, "Charged Strike")
                 + [("q", "Power Strike")] * 2 + [(29, "Plague Javelin")]
                 + _run(30, 34, "Lightning Fury")
                 + [("q", "Charged Strike")]),
        "respec": [("Lightning Fury", 6), ("Pierce", 4),
                   ("Lightning Strike", 4), ("Charged Strike", 18)],
        "respec_stats": {"strength": 25, "dexterity": 25},
        "after": (_run(36, 49, "Lightning Fury")
                  + [("q", "Charged Strike"), ("q", "Charged Strike"),
                     ("q", "Lightning Strike")]
                  + _run(50, 62, "Lightning Strike")
                  + [("q", "Lightning Strike")] * 2
                  + _run(63, 75, "Power Strike") + [("q", "Power Strike")] * 2),
        "stats": "Dex 5 at 2, Str 9 and 20-21, respec 25 Str + 25 Dex, "
                 "the rest Vitality (more Dex if the weapon needs it)",
        "note": "Poison Javelin early for kiting; Charged Strike from 18, "
                "Lightning Fury from ~35; Valkyrie around 45-50. Fragile, "
                "weak crowd control.",
    },
    6: {  # Assassin
        "url": IV + "assassin-fastest-leveling-build",
        "target": "trapsin", "respec_level": 35,
        "rows": (_run(2, 4, "Fire Blast") + [("q", "Fire Blast"),
                 (5, "Claw Mastery")] + _run(6, 10, "Burst of Speed")
                 + [(11, "Fire Blast")] + _run(12, 31, "Wake of Fire")
                 + [("q", "Fire Blast")] * 4 + _run(32, 34, "Fire Blast")),
        "respec": [("Mind Blast", 1), ("Burst of Speed", 5),
                   ("Death Sentry", 6), ("Lightning Sentry", 12),
                   ("Charged Bolt Sentry", 10)],
        "respec_stats": {"strength": 25},
        "after": (_run(36, 42, "Lightning Sentry") + [("q", "Lightning Sentry")]
                  + [("q", "Death Sentry")] * 2 + _run(43, 54, "Death Sentry")
                  + _run(55, 69, "Fire Blast") + [("q", "Fire Blast")] * 4
                  + _run(70, 75, "Shock Web")),
        "stats": "Str 9, 20-21, 25 at the respec; the rest Vitality",
        "note": "Wake of Fire carries for many levels; Burst of Speed also "
                "lays traps faster; Fire Blast from 55 for lightning "
                "immunes.",
    },
    4: {  # Barbarian
        "url": IV + "barbarian-fastest-leveling-build",
        "target": "singer", "respec_level": 30,
        "rows": ([(2, "Bash"), (3, "Mace Mastery"), (4, "Mace Mastery"),
                  ("q", "Mace Mastery"), (5, "Mace Mastery"),
                  (6, "Double Swing")] + _run(7, 14, "Bash")
                 + [(15, "Leap"), ("q", "Bash"), (16, "Bash"), (17, "Bash")]),
        # first respec at 18: Mace Mastery, Leap Attack, 13 Leap (53 Str,
        # 35 Dex total); then Leap Attack 19-29 (the table's unlabelled
        # Leap rows did not survive the summary)
        "respec18": [("Mace Mastery", 1), ("Leap Attack", 1), ("Leap", 13)],
        "mid": _run(19, 29, "Leap Attack") + [("q", "Leap")] * 2,
        "respec": [("War Cry", 1), ("Natural Resistance", 1),
                   ("Increased Speed", 1), ("Mace Mastery", 1),
                   ("Concentrate", 1), ("Leap Attack", 1),
                   ("Battle Command", 1), ("Battle Orders", 5),
                   ("Battle Cry", 13)],
        "respec_stats": {"strength": 50, "dexterity": 35, "energy": 30},
        "after": (_run(31, 49, "War Cry") + [("q", "Battle Cry")] * 3
                  + _run(50, 53, "Battle Cry") + _run(54, 60, "Battle Orders")
                  + [("q", "Battle Orders"), ("q", "Taunt")]
                  + _run(61, 75, "Taunt") + [("q", "Taunt")] * 2),
        "stats": "50 Str, 35 Dex, 30 Energy at the level 30 respec; the rest "
                 "Vitality",
        "note": "Malice or a 3-socket flail with Tal runes early; War Cry "
                "falls off in Hell and needs mana sources.",
    },
    5: {  # Druid -- the page shows no update date (guide added 2021)
        "url": IV + "druid-fastest-leveling-build",
        "target": "wind", "respec_level": 45,
        "rows": (_run(2, 5, "Firestorm") + [("q", "Firestorm"),
                 (6, "Molten Boulder"), (7, "Molten Boulder")]
                 + _run(8, 11, "Firestorm") + _run(12, 31, "Fissure")
                 + [("q", "Firestorm")] * 4 + _run(32, 38, "Firestorm")
                 + _run(39, 44, "Volcano") + [("q", "Volcano")] * 2),
        "respec": [("Hurricane", 16), ("Tornado", 20), ("Cyclone Armor", 15)],
        "respec_stats": {"strength": 30},
        "after": (_run(46, 49, "Hurricane")
                  + [(50, "Oak Sage"), (51, "Raven"),
                     (52, "Summon Spirit Wolf"), (53, "Summon Dire Wolf"),
                     (54, "Summon Grizzly")]
                  + _run(55, 59, "Cyclone Armor") + [("q", "Twister")]
                  + _run(60, 74, "Twister") + [("q", "Twister")] * 3
                  + [(75, "Summon Grizzly")]),
        "stats": "Str at 9-10, 30 Str at the respec, the rest Vitality",
        "note": "Fissure carries early and mid game, Volcano 39-44; after "
                "the respec Tornado + Hurricane, Cyclone Armor for safety.",
    },
    7: {  # Warlock
        "url": IV + "warlock-fastest-leveling-build",
        "target": "miasma", "respec_level": 49,
        "rows": (_run(2, 4, "Miasma Bolt") + [("q", "Miasma Bolt"),
                 (5, "Miasma Bolt")] + _run(6, 17, "Ring of Fire")
                 + [("q", "Sigil: Lethargy")] + _run(18, 29, "Flame Wave")
                 + [("q", "Sigil: Rancor"), ("q", "Sigil: Death")]
                 + _run(30, 48, "Apocalypse")
                 + [("q", "Apocalypse"), ("q", "Flame Wave"),
                    ("q", "Flame Wave"), ("q", "Flame Wave")]),
        "respec": [("Miasma Bolt", 9), ("Miasma Chain", 20),
                   ("Enhanced Entropy", 1), ("Abyss", 20),
                   ("Summon Goatman", 1), ("Summon Tainted", 1),
                   ("Summon Defiler", 1), ("Demonic Mastery", 1),
                   ("Blood Oath", 1), ("Consume", 1)],
        "respec_stats": {"strength": 30, "energy": 10},
        "after": (_run(50, 59, "Miasma Bolt") + [("q", "Miasma Bolt")]
                  + _run(60, 75, "Enhanced Entropy")
                  + [("q", "Enhanced Entropy")] * 3),
        "stats": "Str at 9-11 and 20-21, respec 30 Str + 10 Energy, the "
                 "rest Vitality",
        "note": "Fire carries through Nightmare (struggles in Act 4); the "
                "respec to magic handles immunities better; a demon summon "
                "(Goatman, Tainted) or a strong mercenary for Hell.",
    },
}

# ---------------------------------------------------------------------------
# Builds
# ---------------------------------------------------------------------------

A2_MIGHT_HF = "Act 2 Nightmare desert guard: Might (offense) or Holy Freeze"
STATS_CASTER = "Str and Dex for gear only, the rest Vitality, no Energy"

BUILDS = {
    # ---------------- Sorceress ----------------
    "blizzard": {
        "cls": 1, "url": IV + "blizzard-sorceress-build",
        "skills": [("Static Field", 1), ("Teleport", 1), ("Frozen Armor", 1),
                   ("Blizzard", 20), ("Cold Mastery", 20),
                   ("Glacial Spike", 20), ("Ice Blast", 20), ("Ice Bolt", 20),
                   ("Warmth", 1)],
        "stats": STATS_CASTER,
        "merc": A2_MIGHT_HF + " -- Might preferred (cold immunes); "
                "Insight early for mana (Maxroll)",
        "gear": ["Death's Fathom", "Spirit (Monarch)", "Chains of Honor",
                 "Nightwing's Veil", "Trang-Oul's Claws / Magefist",
                 "Sandstorm Trek", "Arachnid Mesh", "Stone of Jordan",
                 "Mara's Kaleidoscope", "Call to Arms + Spirit swap"],
        "leveling_gear": ["Spirit", "Stealth", "Lore", "Ancients' Pledge",
                          "Insight (mercenary)"],
        "breakpoints": {"fcr": 105, "fhr": 86},
        "play": {
            "kind": "ranged", "packs": "Blizzard", "single": "Glacial Spike",
            "rotate": ["Blizzard", "Glacial Spike", "Ice Blast"],
            "aim": "ahead", "range": "far", "kite": "through",
            "boss": ["Static Field"],
            "momentum": [
                "Blizzard falls where you cast it: put it slightly ahead of "
                "the pack so it walks in (d2runewizard, Maxroll).",
                "Kite the pack through the Blizzard; keep your distance "
                "and watch their auras (Maxroll).",
                "Glacial Spike in tight spots and on big groups: it "
                "freezes (Maxroll, d2runewizard).",
                "Teleport across empty ground pack to pack; don't stand in "
                "melee (d2runewizard).",
            ],
            "immune": {"cold": "Static Field + mercenary (Might), or "
                       "teleport past unless it blocks the way (PureDiablo, "
                       "Maxroll)"},
            "buffs": ["Frozen Armor"],   # + Call to Arms BC/BO (Maxroll)
        },
        "sources": ["iv", "mx_blizz", "mx_blizzfb", "rw_blizz", "pd_blizz"],
    },
    "blizzard_orb": {
        "cls": 1, "url": IV + "blizzard-frozen-orb-sorceress-build",
        "skills": [("Static Field", 1), ("Teleport", 1), ("Frozen Armor", 1),
                   ("Blizzard", 20), ("Frozen Orb", 20), ("Cold Mastery", 20),
                   ("Ice Bolt", 20), ("Glacial Spike", 20), ("Ice Blast", 1),
                   ("Warmth", 1)],
        "stats": STATS_CASTER + " (156 Str for a Monarch; 250+ Vitality)",
        "merc": A2_MIGHT_HF,
        "breakpoints": {"fcr": 105, "fhr": 86},
        "play": {
            "kind": "ranged", "packs": "Blizzard", "single": "Frozen Orb",
            "rotate": ["Blizzard", "Frozen Orb", "Glacial Spike"],
            "aim": "ahead", "range": "far", "kite": "through",
            "boss": ["Static Field"],
            "momentum": [
                "No global cooldown since patch 2.4: cast Frozen Orb while "
                "Blizzard cools down and the other way round (Icy Veins).",
                "Weak monsters: one Blizzard and move on; tough ones: "
                "alternate both (Icy Veins).",
            ],
            "immune": {"cold": "Static Field + mercenary"},
            "buffs": ["Frozen Armor"],
        },
        "sources": ["iv"],
    },
    "fire_ball": {
        "cls": 1, "url": IV + "fireball-sorceress-build",
        "skills": [("Static Field", 1), ("Teleport", 1), ("Frozen Armor", 1),
                   ("Fire Ball", 20), ("Meteor", 20), ("Fire Bolt", 20),
                   ("Fire Mastery", 20), ("Lightning Mastery", 1)],
        "stats": STATS_CASTER,
        "merc": A2_MIGHT_HF,
        "gear": ["Eschuta's Temper / Heart of the Oak", "Spirit (Monarch)",
                 "Chains of Honor", "Flickering Flame / Harlequin Crest",
                 "Magefist", "Sandstorm Trek", "Arachnid Mesh",
                 "Stone of Jordan", "Mara's Kaleidoscope"],
        "breakpoints": {"fhr": 86},
        "play": {
            "kind": "ranged", "packs": "Meteor", "single": "Fire Ball",
            "rotate": ["Meteor", "Fire Ball"],
            "aim": "target", "range": "far", "kite": True,
            "boss": ["Static Field"],
            "momentum": [
                "Fire Ball the pack, pop it, move on; Meteor (1.2 s "
                "cooldown) on groups (Maxroll, Icy Veins).",
                "Teleport pack to pack; the mercenary takes the hits when "
                "you land (Maxroll).",
            ],
            "immune": {"fire": "a second element: Lightning Mastery option "
                       "(Icy Veins), Static Field + mercenary"},
            "buffs": ["Frozen Armor"],
        },
        "sources": ["iv", "mx_blizzfb"],
    },
    "meteorb": {
        "cls": 1, "url": IV + "meteor-frozen-orb-sorceress-meteorb-build",
        "skills": [("Static Field", 1), ("Teleport", 1), ("Frozen Armor", 1),
                   ("Frozen Orb", 20), ("Meteor", 20), ("Fire Ball", 20),
                   ("Fire Bolt", 20), ("Ice Bolt", 1), ("Fire Mastery", 1),
                   ("Cold Mastery", 10)],
        "stats": STATS_CASTER,
        "merc": A2_MIGHT_HF,
        "play": {
            "kind": "ranged", "packs": "Meteor", "single": "Fire Ball",
            "rotate": ["Frozen Orb", "Meteor", "Fire Ball"],
            "aim": "target", "range": "far", "kite": True,
            "boss": ["Static Field"],
            "momentum": ["Frozen Orb for crowd control and cold; Meteor and "
                         "Fire Ball for the damage -- two elements cover "
                         "immunes (Icy Veins)."],
            "buffs": ["Frozen Armor"],
        },
        "sources": ["iv"],
    },
    "lightning": {
        "cls": 1, "url": IV + "lightning-sorceress-build",
        "skills": [("Teleport", 1), ("Static Field", 1), ("Frozen Armor", 1),
                   ("Chain Lightning", 20), ("Lightning", 20),
                   ("Lightning Mastery", 20), ("Charged Bolt", 20),
                   ("Nova", 20)],
        "stats": STATS_CASTER + " (Energy only with Energy Shield)",
        "merc": A2_MIGHT_HF + " -- Infinity for Conviction",
        "breakpoints": {"fcr": 117, "fhr": 86},
        "play": {
            "kind": "ranged", "packs": "Chain Lightning",
            "single": "Lightning", "rotate": ["Chain Lightning", "Lightning"],
            "aim": "target", "range": "mid", "kite": True,
            "boss": ["Static Field"],
            "momentum": [
                "Chain Lightning for packs, Lightning for single targets "
                "and lined-up monsters (Maxroll).",
                "Static Field a few times at close range on bosses and "
                "big crowds, then finish (Maxroll).",
                "Keep teleporting forward instead of clearing trash "
                "solo; bring the mercenary close for Conviction (Maxroll).",
            ],
            "immune": {"lightning": "Infinity mercenary / Lower Resist "
                       "wand, else the mercenary or skip (Maxroll)"},
            "buffs": ["Frozen Armor", "Thunder Storm"],
        },
        "sources": ["iv", "mx_light"],
    },
    "nova": {
        "cls": 1, "url": IV + "nova-sorceress-build",
        "skills": [("Teleport", 1), ("Frozen Armor", 1), ("Warmth", 1),
                   ("Nova", 20), ("Static Field", 20),
                   ("Lightning Mastery", 20), ("Telekinesis", 20),
                   ("Thunder Storm", 1)],
        "stats": STATS_CASTER,
        "merc": "Act 2 Nightmare Holy Freeze preferred; Infinity",
        "breakpoints": {"fcr": 105, "fhr": 86},
        "play": {
            "kind": "nova", "packs": "Nova", "single": "Static Field",
            "aim": "self", "range": "close", "kite": False,
            "boss": ["Static Field"],
            "momentum": ["Teleport into the middle of the pack and Nova "
                         "before it hits back (Icy Veins)."],
            "immune": {"lightning": "Infinity's Conviction (Icy Veins)"},
            "buffs": ["Frozen Armor"],
        },
        "sources": ["iv"],
    },
    # ---------------- Paladin ----------------
    "hammerdin": {
        "cls": 3, "url": IV + "blessed-hammer-paladin-hammerdin-build",
        "skills": [("Blessed Hammer", 20), ("Concentration", 20),
                   ("Blessed Aim", 20), ("Vigor", 20), ("Holy Shield", 20)],
        "stats": "Str ~103 (gear), Dex 130-170 for 75% block, Vitality "
                 "250+, no Energy",
        "merc": A2_MIGHT_HF,
        "gear": ["Void / Heart of the Oak", "Herald of Zakarum / Spirit",
                 "Enigma", "Hellwarden's Will / Harlequin Crest",
                 "Trang-Oul's / Magefist", "Sandstorm Trek",
                 "Gheed's / Arachnid", "Mara's / Entropy Locket"],
        "breakpoints": {"fcr": 125, "fhr": 86},
        "play": {
            "kind": "nova", "packs": "Blessed Hammer", "aim": "self",
            "range": "close", "kite": False, "aura": "Concentration",
            "travel_aura": "Vigor",
            "momentum": [
                "Teleport (Enigma) next to the pack and cast while moving in "
                "small circles; hammers start just ahead of you and spiral "
                "out (d2runewizard).",
                "Vigor while moving, Concentration before casting "
                "(d2runewizard).",
            ],
            "immune": {"magic": "rare; slower single target (Baal)"},
            "buffs": ["Holy Shield"],
        },
        "sources": ["iv", "rw_hammer"],
    },
    "foh": {
        "cls": 3, "url": IV + "fist-of-the-heavens-foh-paladin-build",
        "skills": [("Holy Shield", 1), ("Fist of the Heavens", 20),
                   ("Holy Bolt", 20), ("Conviction", 20), ("Holy Shock", 20),
                   ("Salvation", 1)],
        "stats": "Str ~150, Dex ~150 for max block, the rest Vitality",
        "merc": "Infinity, Fortitude, Andariel's Visage",
        "breakpoints": {"fcr": 125, "fhr": 86},
        "play": {
            "kind": "ranged", "packs": "Fist of the Heavens",
            "single": "Holy Bolt", "aim": "target", "range": "mid",
            "aura": "Conviction",
            "momentum": ["Conviction lowers resistances; Fist of the Heavens "
                         "hits undead and demons since 2.4 (Icy Veins)."],
            "buffs": ["Holy Shield"],
        },
        "sources": ["iv"],
    },
    "smiter": {
        "cls": 3, "url": IV + "smiter-paladin-build",
        "skills": [("Smite", 20), ("Fanaticism", 20), ("Holy Shield", 20)],
        "stats": "Str ~150, Dex ~150 for max block, the rest Vitality",
        "merc": A2_MIGHT_HF + " (often none for Uber Tristram)",
        "gear": ["Grief / Last Wish (Phase Blade)", "Exile / Herald of "
                 "Zakarum", "Chains of Honor", "Guillaume's Face",
                 "Dracul's Grasp", "Goblin Toe", "Thundergod's Vigor",
                 "Raven Frost", "Mara's Kaleidoscope"],
        "play": {
            "kind": "melee", "packs": "Smite", "single": "Smite",
            "aim": "target", "range": "melee", "aura": "Fanaticism",
            "momentum": ["Smite never misses and stuns: Crushing Blow and "
                         "leech carry it; little area damage, so pick "
                         "bosses (Icy Veins)."],
            "buffs": ["Holy Shield"],
        },
        "sources": ["iv"],
    },
    "zealot": {
        "cls": 3, "url": IV + "zealot-paladin-build",
        "skills": [("Zeal", 20), ("Fanaticism", 20), ("Sacrifice", 20),
                   ("Holy Shield", 20)],
        "stats": "Str ~150, Dex ~150 for max block, the rest Vitality",
        "merc": A2_MIGHT_HF,
        "play": {
            "kind": "melee", "packs": "Zeal", "single": "Zeal",
            "aim": "target", "range": "melee", "aura": "Fanaticism",
            "momentum": ["Zeal + Fanaticism: very fast hits, on-hit effects "
                         "and leech; weak in dense areas (Icy Veins)."],
            "buffs": ["Holy Shield"],
        },
        "sources": ["iv"],
    },
    # ---------------- Necromancer ----------------
    "bone": {
        "cls": 2, "url": IV + "bone-necromancer-build",
        "skills": [("Amplify Damage", 1), ("Bone Armor", 1),
                   ("Corpse Explosion", 1), ("Bone Spear", 20),
                   ("Bone Spirit", 20), ("Bone Prison", 20),
                   ("Bone Wall", 20), ("Teeth", 20)],
        "stats": "Str ~150 (gear), the rest Vitality",
        "merc": A2_MIGHT_HF,
        "breakpoints": {"fcr": 125, "fhr": 86},
        "play": {
            "kind": "ranged", "packs": "Bone Spear", "single": "Bone Spirit",
            "aim": "line", "range": "far", "kite": True,
            "corpse": "Corpse Explosion", "curses": ["Amplify Damage"],
            "momentum": [
                "Bone Spear for groups in a line, Bone Spirit for single "
                "targets; Corpse Explosion once a few die (Icy Veins).",
                "Bone Prison to trap big groups, then spear and explode "
                "(Icy Veins).",
            ],
            "buffs": ["Bone Armor"],
        },
        "sources": ["iv_lvl", "iv"],
    },
    "poison_nova": {
        "cls": 2, "url": IV + "poison-necromancer-build",
        "skills": [("Lower Resist", 1), ("Corpse Explosion", 1),
                   ("Poison Nova", 20), ("Poison Explosion", 20),
                   ("Poison Dagger", 20)],
        "stats": "Str and Dex for gear, the rest Vitality",
        "merc": A2_MIGHT_HF,
        "play": {
            "kind": "nova", "packs": "Poison Nova", "aim": "self",
            "range": "close", "curses": ["Lower Resist"],
            "corpse": "Corpse Explosion",
            "momentum": ["Lower Resist is the main curse; Corpse Explosion "
                         "for poison immunes (Icy Veins)."],
        },
        "sources": ["iv"],
    },
    "summoner": {
        "cls": 2, "url": IV + "summoner-necromancer-build",
        "skills": [("Raise Skeleton", 20), ("Skeleton Mastery", 20),
                   ("Clay Golem", 1), ("Corpse Explosion", 1),
                   ("Summon Resist", 1), ("Amplify Damage", 1),
                   ("Decrepify", 1)],
        "stats": "Str ~150 (gear), the rest Vitality",
        "merc": "Act 2 Nightmare Might (no cold to shatter corpses)",
        "play": {
            "kind": "summon", "packs": "Corpse Explosion",
            "aim": "corpse", "range": "far",
            "summons": ["Raise Skeleton", "Raise Skeletal Mage", "Revive",
                        "Clay Golem"],
            "curses": ["Amplify Damage", "Decrepify"],
            "corpse": "Corpse Explosion",
            "momentum": [
                "Raise skeletons, curse with Amplify Damage, and explode "
                "corpses once the first monster dies (d2runewizard).",
                "Bosses: Decrepify plus a Clay Golem to slow them; stay "
                "behind the army; teleport (Enigma) repositions it "
                "(d2runewizard).",
            ],
        },
        "sources": ["iv", "rw_summon"],
    },
    # ---------------- Amazon ----------------
    "lightning_fury": {
        "cls": 0, "url": IV + "lightning-fury-charged-strike-amazon-javazon"
                              "-build",
        "skills": [("Pierce", 1), ("Valkyrie", 1), ("Lightning Fury", 20),
                   ("Charged Strike", 20), ("Lightning Bolt", 20),
                   ("Lightning Strike", 20)],
        "stats": "Str and Dex ~150 each (gear), the rest Vitality",
        "merc": A2_MIGHT_HF + " -- Might for lightning immunes; Infinity",
        "play": {
            "kind": "ranged", "packs": "Lightning Fury",
            "single": "Charged Strike", "aim": "target", "range": "mid",
            "kite": True, "summons": ["Valkyrie"],
            "momentum": [
                "Lightning Fury (with Pierce) clears the screen; Charged "
                "Strike for what is left and for bosses -- it is a close "
                "range stab (Icy Veins).",
                "Glass cannon with little mobility: positioning matters "
                "(Icy Veins). Very mana hungry; Cannot Be Frozen is a must.",
            ],
            "immune": {"lightning": "Might / Infinity mercenary"},
        },
        "sources": ["iv"],
    },
    "bowazon": {
        "cls": 0, "url": IV + "multiple-shot-guided-arrow-amazon-physical-"
                              "bowazon-build",
        "skills": [("Strafe", 20), ("Guided Arrow", 20),
                   ("Multiple Shot", 20), ("Critical Strike", 10),
                   ("Pierce", 9), ("Valkyrie", 17)],
        "stats": "Str ~100, Dex 150-300, the rest Vitality",
        "merc": "Act 1 cold (Faith) with Windforce, else Act 2",
        "play": {
            "kind": "ranged", "packs": "Multiple Shot", "single":
            "Guided Arrow", "rotate": ["Multiple Shot", "Strafe"],
            "aim": "target", "range": "far", "kite": True,
            "summons": ["Valkyrie"],
            "momentum": ["Multiple Shot for groups of 10+, Strafe in "
                         "general, Guided Arrow for single targets; long "
                         "range is the strength, Valkyrie tanks (Icy "
                         "Veins)."],
        },
        "sources": ["iv"],
    },
    # ---------------- Assassin ----------------
    "trapsin": {
        "cls": 6, "url": IV + "lightning-death-sentry-assassin-trapsin-build",
        "skills": [("Burst of Speed", 1), ("Fade", 1), ("Mind Blast", 1),
                   ("Lightning Sentry", 20), ("Death Sentry", 20),
                   ("Shock Web", 20), ("Charged Bolt Sentry", 20),
                   ("Fire Blast", 20)],
        "stats": "Str ~150 (gear), the rest Vitality",
        "merc": A2_MIGHT_HF + "; Infinity",
        "play": {
            "kind": "trap", "packs": "Lightning Sentry",
            "single": "Lightning Sentry", "aim": "target", "range": "mid",
            "kite": True, "corpse": "Death Sentry",
            "momentum": [
                "Five traps at a time, about four Lightning Sentries to "
                "one Death Sentry (Icy Veins).",
                "Lightning Sentries first; Death Sentry once there are "
                "corpses, to chain the explosions (GamerGuides).",
                "Traps are not aimed: lure the pack onto them and kite "
                "near them; Mind Blast stuns and converts (GamerGuides).",
            ],
            "immune": {"lightning": "Death Sentry corpse explosions, Fire "
                       "Blast"},
            "buffs": ["Burst of Speed", "Fade"],
        },
        "sources": ["iv", "iv_lvl", "gg_trap"],
    },
    "claws": {  # Mosaic Phoenix Strike
        "cls": 6, "url": IV + "mosaic-phoenix-strike-assassin-build",
        "skills": [("Burst of Speed", 1), ("Fade", 1), ("Cloak of Shadows", 1),
                   ("Mind Blast", 1), ("Venom", 1), ("Phoenix Strike", 20),
                   ("Claws of Thunder", 20), ("Blades of Ice", 20),
                   ("Fists of Fire", 20), ("Dragon Talon", 5)],
        "stats": "Str and Dex for the claws, the rest Vitality",
        "merc": A2_MIGHT_HF + "; Infinity",
        "play": {
            "kind": "melee", "packs": "Dragon Talon",
            "rotate": ["Phoenix Strike", "Claws of Thunder", "Blades of Ice"],
            "aim": "target", "range": "melee",
            "momentum": [
                "Charge up with the charge skills (game data: progressive "
                "skills hold up to 3 charges), then release them all with "
                "Dragon Talon; Mosaic claws keep the charges (Icy Veins).",
                "Fade and Burst of Speed up; Cloak of Shadows and Mind "
                "Blast for crowd control (Icy Veins).",
            ],
            "buffs": ["Burst of Speed", "Fade"],
        },
        "sources": ["iv"],
    },
    # ---------------- Barbarian ----------------
    "whirlwind": {
        "cls": 4, "url": IV + "whirlwind-barbarian-build",
        "skills": [("Leap Attack", 1), ("Increased Speed", 1),
                   ("Natural Resistance", 1), ("Battle Command", 1),
                   ("Shout", 1), ("Whirlwind", 20), ("Sword Mastery", 20),
                   ("Battle Orders", 20)],
        "stats": "Str ~150, Dex for gear, the rest Vitality",
        "merc": "Act 2 Nightmare Might, or Act 2 Hell Blessed Aim",
        "play": {
            "kind": "melee", "packs": "Whirlwind", "aim": "through",
            "range": "melee",
            "momentum": [
                "Battle Command, then Battle Orders, then Shout before the "
                "fight (Icy Veins: BO is the big life buff, BC +1 skill).",
                "Whirlwind cuts a path through the pack -- the only area "
                "attack the class has; Leap Attack to move (Icy Veins).",
            ],
            "buffs": ["Battle Command", "Battle Orders", "Shout"],
        },
        "sources": ["iv"],
    },
    "frenzy": {
        "cls": 4, "url": IV + "frenzy-barbarian-build",
        "skills": [("Increased Speed", 1), ("Natural Resistance", 1),
                   ("Battle Command", 1), ("Shout", 1), ("Frenzy", 20),
                   ("Double Swing", 20), ("Sword Mastery", 20),
                   ("Battle Orders", 20)],
        "stats": "Str and Dex for gear, the rest Vitality",
        "merc": A2_MIGHT_HF + " (Might preferred)",
        "play": {
            "kind": "melee", "packs": "Frenzy", "single": "Frenzy",
            "aim": "target", "range": "melee",
            "momentum": [
                "Frenzy builds attack and run speed with every hit and "
                "loses it when the hits stop (game data: velocity / attack "
                "speed min-max and a duration): keep swinging and move "
                "straight on to the next pack.",
                "Dual wield, fast; Cannot Be Frozen past Normal (Icy "
                "Veins).",
            ],
            "buffs": ["Battle Command", "Battle Orders", "Shout"],
        },
        "sources": ["iv"],
    },
    "singer": {
        "cls": 4, "url": IV + "war-cry-barbarian-singer-build",
        "skills": [("Battle Command", 1), ("Increased Speed", 1),
                   ("Natural Resistance", 1), ("Leap", 1), ("Howl", 1),
                   ("War Cry", 20), ("Battle Orders", 20),
                   ("Battle Cry", 20), ("Taunt", 20)],
        "stats": "Str and Dex for gear, the rest Vitality",
        "merc": A2_MIGHT_HF + " (Might preferred); Insight",
        "play": {
            "kind": "nova", "packs": "War Cry", "aim": "self",
            "range": "close",
            "momentum": [
                "War Cry is the damage and the stun; Battle Cry lowers "
                "their defense and damage; Battle Orders for life and mana "
                "(Icy Veins).",
                "Needs good mana sources; Leap and Increased Speed to move "
                "(Icy Veins).",
            ],
            "buffs": ["Battle Command", "Battle Orders"],
        },
        "sources": ["iv", "iv_lvl"],
    },
    # ---------------- Druid ----------------
    "wind": {
        "cls": 5, "url": IV + "wind-druid-build",
        "skills": [("Oak Sage", 1), ("Tornado", 20), ("Hurricane", 20),
                   ("Twister", 20), ("Cyclone Armor", 20)],
        "stats": STATS_CASTER,
        "merc": A2_MIGHT_HF,
        "breakpoints": {"fcr": 163, "fhr": 63},
        "play": {
            "kind": "ranged", "packs": "Tornado", "single": "Tornado",
            "aim": "line", "range": "mid",
            "momentum": [
                "Hurricane around you slows and chips the pack (cold); "
                "Tornado is the physical main attack, so elemental immunes "
                "die too (Icy Veins).",
                "Cyclone Armor soaks elemental damage; summons buy time to "
                "line up Tornado shots (Icy Veins, GamerGuides).",
            ],
            "buffs": ["Cyclone Armor", "Hurricane", "Oak Sage"],
        },
        "sources": ["iv", "gg_wind"],
    },
    "fire_druid": {
        "cls": 5, "url": IV + "fire-druid-build",
        "skills": [("Fissure", 20), ("Firestorm", 20), ("Volcano", 20),
                   ("Oak Sage", 20)],
        "stats": STATS_CASTER,
        "merc": A2_MIGHT_HF + " (Might preferred)",
        "play": {
            "kind": "ranged", "packs": "Fissure", "single": "Volcano",
            "aim": "target", "range": "mid",
            "momentum": ["Fissure is the main area damage; Firestorm close "
                         "range burst; Volcano for slow bosses like Baal "
                         "(Icy Veins)."],
            "immune": {"fire": "many in Hell -- farm areas with few; Might "
                       "mercenary"},
            "buffs": ["Oak Sage"],
        },
        "sources": ["iv"],
    },
    "fury": {
        "cls": 5, "url": IV + "fury-druid-build",
        "skills": [("Werewolf", 20), ("Lycanthropy", 20), ("Fury", 20),
                   ("Feral Rage", 1), ("Oak Sage", 20)],
        "stats": "Str and Dex for gear, the rest Vitality",
        "merc": A2_MIGHT_HF,
        "play": {
            "kind": "melee", "packs": "Fury", "single": "Fury",
            "aim": "target", "range": "melee",
            "momentum": [
                "Werewolf form first (attack speed, life); Feral Rage for "
                "life steal charges; Oak Sage for life (Icy Veins).",
                "Better single target than crowds -- don't get surrounded; "
                "Cannot Be Frozen past Normal (Icy Veins).",
            ],
            "buffs": ["Werewolf", "Oak Sage"],
        },
        "sources": ["iv"],
    },
    "summon_druid": {
        "cls": 5, "url": IV + "summoner-druid-build",
        "skills": [("Summon Dire Wolf", 20), ("Summon Grizzly", 20),
                   ("Summon Spirit Wolf", 20), ("Oak Sage", 20)],
        "stats": "Str and Dex for gear, the rest Vitality",
        "merc": A2_MIGHT_HF + " (Might preferred); Pride",
        "play": {
            "kind": "summon",
            "summons": ["Raven", "Summon Dire Wolf", "Summon Spirit Wolf",
                        "Summon Grizzly", "Oak Sage"],
            "momentum": ["All summons can be out at once since 2.4 (Icy "
                         "Veins)."],
        },
        "sources": ["iv"],
    },
    # ---------------- Warlock ----------------
    "echoing_strike": {
        "cls": 7, "url": IV + "echoing-strike-warlock-build",
        "skills": [("Bind Demon", 1), ("Sigil: Lethargy", 1),
                   ("Psychic Ward", 1), ("Consume", 1), ("Hex: Bane", 1),
                   ("Echoing Strike", 20), ("Mirrored Blades", 20),
                   ("Blade Warp", 20), ("Levitation Mastery", 20)],
        "stats": STATS_CASTER,
        "merc": A2_MIGHT_HF,
        "play": {
            "kind": "ranged", "packs": "Echoing Strike",
            "single": "Mirrored Blades", "aim": "target", "range": "mid",
            "boss": ["Sigil: Lethargy"], "curses": ["Hex: Bane"],
            "momentum": [
                "Ranged physical: weapon copies fly out and back, up to "
                "five at once; uses cast rate, not attack speed (Icy "
                "Veins).",
                "Mirrored Blades for boss burst (d2runewizard); Sigil: "
                "Lethargy slows bosses; Psychic Ward stuns melee "
                "attackers; leech keeps it alive (Icy Veins).",
            ],
            "summons": ["Bind Demon"],
        },
        "sources": ["iv", "rw_echo"],
    },
    "miasma": {  # Icy Veins "Magic Warlock"; the leveling respec target
        "cls": 7, "url": IV + "magic-warlock-build",
        "skills": [("Levitation Mastery", 1), ("Summon Defiler", 1),
                   ("Miasma Chain", 20), ("Miasma Bolt", 20), ("Abyss", 20),
                   ("Consume", 20), ("Demonic Mastery", 10),
                   ("Enhanced Entropy", 1)],
        "stats": STATS_CASTER,
        "merc": A2_MIGHT_HF,
        "play": {
            "kind": "ranged", "packs": "Abyss", "single": "Miasma Chain",
            "rotate": ["Miasma Chain", "Abyss"], "aim": "target",
            "range": "mid",
            "momentum": ["Miasma Chain is the main skill, Abyss for big "
                         "packs; Consume a Defiler for more magic damage; "
                         "few monsters resist magic (Icy Veins)."],
            "summons": ["Summon Defiler"],
        },
        "sources": ["iv", "iv_lvl"],
    },
    "fire_warlock": {
        "cls": 7, "url": IV + "fire-warlock-build",
        "skills": [("Sigil: Death", 1), ("Sigil: Lethargy", 1),
                   ("Ring of Fire", 20), ("Flame Wave", 20),
                   ("Apocalypse", 20), ("Consume", 20), ("Bind Demon", 15),
                   ("Demonic Mastery", 5), ("Summon Tainted", 1)],
        "stats": STATS_CASTER,
        "merc": A2_MIGHT_HF,
        "play": {
            "kind": "ranged", "packs": "Flame Wave", "single": "Apocalypse",
            "rotate": ["Apocalypse", "Flame Wave", "Ring of Fire"],
            "aim": "target", "range": "mid",
            "momentum": ["Ring of Fire, Flame Wave and Apocalypse; Consume "
                         "Tainteds for fire damage; Sigil: Lethargy keeps "
                         "monsters in range, Sigil: Death adds explosions "
                         "(Icy Veins)."],
            "immune": {"fire": "Fire Sunder charm"},
        },
        "sources": ["iv"],
    },
    "blood_boil": {
        "cls": 7, "url": IV + "blood-boil-warlock-build",
        "skills": [("Death Mark", 1), ("Sigil: Lethargy", 1),
                   ("Sigil: Rancor", 1), ("Sigil: Death", 1),
                   ("Blood Boil", 20), ("Summon Tainted", 20),
                   ("Demonic Mastery", 20), ("Engorge", 20),
                   ("Blood Oath", 20)],
        "stats": STATS_CASTER,
        "merc": "Act 2 Might (bound demon and merc damage) or Holy Freeze",
        "play": {
            "kind": "summon", "packs": "Blood Boil", "aim": "self",
            "summons": ["Summon Tainted"],
            "momentum": [
                "Up to 3 demons; Blood Boil ruptures them, hurting what "
                "stands near; Death Mark sends the demons to a target -- "
                "teleport onto packs with it (Icy Veins).",
                "Engorge heals the demons; Lethargy slows, Rancor turns "
                "monsters on each other, Death finishes low-life ones "
                "(Icy Veins).",
            ],
        },
        "sources": ["iv"],
    },
    "warlock_summoner": {
        "cls": 7, "url": IV + "demon-warlock-build",
        "skills": [("Sigil: Lethargy", 1), ("Sigil: Death", 1),
                   ("Engorge", 1), ("Summon Goatman", 20), ("Bind Demon", 20),
                   ("Demonic Mastery", 20), ("Blood Oath", 20)],
        "stats": STATS_CASTER,
        "merc": "Act 2 Might (Goatmen, physical demons) or Holy Freeze "
                "(caster demons)",
        "play": {
            "kind": "summon", "summons": ["Summon Goatman", "Bind Demon"],
            "momentum": ["Up to 3 demons; a bound demon stays bound between "
                         "games; Death Mark sends demons to a target (Icy "
                         "Veins)."],
        },
        "sources": ["iv"],
    },
    "eldritch_blast": {
        "cls": 7, "url": IV + "eldritch-blast-warlock-build",
        "skills": [("Bind Demon", 1), ("Blood Oath", 1),
                   ("Levitation Mastery", 1), ("Hex: Siphon", 1),
                   ("Summon Defiler", 1), ("Eldritch Blast", 20),
                   ("Cleave", 20), ("Hex: Purge", 20), ("Blade Warp", 20),
                   ("Psychic Ward", 5), ("Consume", 20)],
        "stats": STATS_CASTER,
        "merc": "Act 2 Holy Freeze",
        "play": {
            "kind": "nova", "packs": "Eldritch Blast", "aim": "self",
            "range": "close",
            "momentum": ["Dive in, hex what is near, let the pulse finish "
                         "them; Eldritch Blast leeches life and mana (Icy "
                         "Veins)."],
        },
        "sources": ["iv"],
    },
}

# Older bot names for the same plans
ALIASES = {"orb": "frozen_orb", "meteor": "meteorb", "frozen_orb":
           "blizzard_orb"}
