# Known issues -- night of 2026-12-19/20 (logs 02:39 .. 10:54 ET Dec 20; earlier hours rotated out)

Times are Eastern (log times are Mountain + 2 h). Source: dist/logs/d2r_bot.log*.
Overnight: 637 runs, +62.3M XP, level 57 -> 65. Not pushed: commits 02920b8..45a0c5a,
plus bot/trials.py (written, NOT wired in, NOT tested, not committed).

Status after the next session (2026-12-20 evening):
- 1. Fixed: the anya script ends with the talk to Anya; a planner claim
  for a scripted quest with no stage left marks it collected; claim trips
  are capped (3 per quest per game, then set aside 30 min).
  The game's quest log read from memory (d2r_quests.QUEST_LIVE_RVA) stays
  the primary source: with it readable, a step is recorded as collected
  only when the log says done (reward waiting = done, not collected); the
  script's steps are the fallback when the log cannot be read.
  Tests: tests/test_anya_claim.py, tests/test_act5_quests.py.
- 2. Fixed: the watchdog's "stayed within" box is kept per level; the
  WATCHDOG line names the repeated objective (ProgressWatch.objectives).
  Tests: tests/test_watchdog.py.
- 3. Fixed: take_portal clicks points beside the vortex first (screenshots
  show her standing IN it, the centre click hit her own body), 6 spots x
  3 rounds, 1 s each. Tests: tests/test_portal_back.py.
- 9 (trials): wired in -- started from fsm.start_user_watch, bot presses
  counted in InputController._emit. Tests: tests/test_trials.py.
- Still open: 4-8, item 10 (Baal portal before the waves, cow level,
  pickup priority by level/class, valuables tracker/user pickups).

Status after the review of the live Hell session (2026-12-20 evening):
- Hell min levels: Nightmare/Hell quest levels are capped along the quest
  line (enter + one level per quest, never above the area rule): Hell Den
  of Evil 73 -> 61, Blood Raven 74 -> 62, Countess 73 -> 64 ... Following
  the line no longer stalls on a level only a harder area could give.
  A due quest is never "too hard" by its area (Fights: Smart still guards
  early picks). Saved progression.json values equal to the old area rule
  migrate to the line levels; hand-edited ones are kept.
  DEFAULT_FARM Hell: Cold Plains (68) 1-74, Rocky Waste (75) 74-79, Spider
  Forest (79) 79-82, River of Flame (85) 82-86, Worldstone Keep 1 (85)
  86-90, Worldstone Chamber 90-100 (was: the Pit Level 2, 85, for 1-72).
  A Setup-tab farm area from another difficulty is left alone when its
  monster level here is more than 6 above the character (Tower Cellar 5
  is 79 in Hell). Tests: tests/test_difficulty_levels.py.
- Hands off at 60+ (206x BOSS GATE "no room for the drop"): the town plan
  never stashed, so the bag could not be emptied; it now stashes what it
  keeps (still never sells, drops, equips, identifies or buys gear) and
  assess() ignores gear it will not wear. A boss gate that still refuses
  the area 3 times in a game pauses the bot with the reason.
  Tests: tests/test_hands_off.py.
- Tactics: a failed move to a casting spot no longer walk-clicks into the
  pack; a caster leaves that target alone 3 s, the move's status/detail is
  logged. Tests: tests/test_tactics.py.
- Baal portal failures were the old pre-waves clicks (see the opened-mode
  fix); the warning now says the portal's mode.
- Bag pickup watch (valuables tracker): new item ids in the bag in the
  field are recorded whoever picked them up (bot or the user by hand),
  once per item. Tests: tests/test_pickup_watch.py.
- Town walk to our own portal stepping into it: no more "left town while
  walking" (15x) -- it is the portal taken. Object clicks try a taller
  point on the second attempt (18x "did not open after 2 clicks").
- Gear advisor: once per game in hands off mode, logs better gear the
  character already owns (bag or stash); read-only.
- Not done: teleport landing accuracy / prefetch reuse (needs more than a
  quick pass), "could not pick it up" for non-valuables (already 2 spots
  and 6 for valuables), cow level and pickit priority rules.

Status 2026-12-20 late (user: "filling up the bag with junk still ... the 2
polearms in the inventory right now are useless. we need well defined
pickit lists"):
- Pickit lists are explicit now (bot/pickit_rules.py, pickit/classes/*.json,
  pickit/farming.json, pickit/README.md): uniques and sets only by base
  code on the class's keep list (unique pax Poleaxe, 8hb Razor Bow, 2ax
  Double Axe, gis Giant Sword, axe -> left on the ground; uap, oba, uit,
  Tal Rasha's set -> kept). pickit.mode auto/leveling = own class list at
  every level; the multi-class farming list only when pickit.mode=farming.
  Rare/magic gated by can_use + thresholds; rare armour no longer kept
  wholesale. Tests: tests/test_pickit_and_combat_fixes.py.
- Still open from item 10: cow level; pickit priority by class/level is
  now list-driven for pickup (the lists can be edited in pickit/).

Status 2026-12-20 night:
- Runes: all El..Zod collected (RotW stackable Runes tab), and the rune
  list is editable in the Pickit tab (`pickit/runes.json`: r01-r33, numbers,
  names, ranges, 'all'; empty = none). The bot's own rules only; a chosen
  D2_Agent profile still decides its own runes.
- A Blizzard/Orb Sorceress cast Ice Bolt (F7) at lone / low-life monsters:
  the single-target spell is now the build's SECOND attack skill when it
  has one (Frozen Orb, on the F2 secondary key; one skill = one key, the
  binder no longer binds it to F7), else the cheap Fire/Ice Bolt as before.
- Old code: dist\D2R_Twizted_Bot.exe rebuilt (was 12/17, pre-list pickit);
  main.py --check fixed (stale `blizzard_plan` import since 12/18);
  d2r_loot no longer falls back to the old default_rule (any magic+ item)
  when the bag cannot be read in memory mode -- the sweep waits.
- A bot app started 21:58 (source) predates the rune-list UI / single-target
  edits: restart it (or run the rebuilt exe) to load them.
- Accidental pickups in hands-off mode (level 60+): the gear plan had moved
  every sell/drop into "keep", so an item the pickit would not pick (magic
  bow, off-list unique ...) stayed in the bag while the plan listed it as
  keep. MemTown._accidental_junk now runs on every town plan in hands-off
  mode: a bag gear item the pickit would leave on the ground is sold
  (plan.sell -> vendor), while supplies, charms, keys, quest items, items
  on the keep lists, runeword bases and merc upgrades stay. check_readiness
  and the remote town_plan command pass hands_off to assess() too.

## 1. Anya reward loop -- biggest time sink (FIX FIRST)
- 612 town trips "collect from malah: +10 all resistances (scroll) (talk)" from 02:40 ET
  until ~10:50 ET. Every trip: talk to Malah, back out, same objective again.
- Cause (user, 2026-12-20 11:00 ET): the Malah step was ALREADY done; the quest's last
  step is talking to ANYA in Harrogath. The bot does not know that step exists until
  the Nihlathak quest starts (it only saw it at 10:50 ET: "CLAIM nihlathak -- Anya opens
  the portal to Nihlathak's Temple (talk to anya)"), so it kept re-claiming at Malah.
- Also logged 5x: "QUEST: anya -- no stage to work on (the script says done) -- exploring".
- Fix: add "talk to Anya" as the final step of the anya quest (fsm QUEST_CLAIMS has
  "anya": ("malah", "talk") -- the claim NPC is wrong/incomplete; check bot/quests.py
  SCRIPTS for anya). Also cap repeat CLAIM trips per quest per game so a wrong NPC
  cannot loop all night.

## 2. Watchdog (new, 45a0c5a) -- worked, needs tuning
- 5 new games ("REJOIN: the watchdog saw no progress"), all while stuck in the Anya loop
  in Bloody Foothills / Arreat Plateau / Frigid Highlands / Harrogath.
- Bug: "stayed within N units" mixes coordinates across levels (423-2371 units).
  Reset the box on area change, or report it per level.
- Town trips that only walk/talk (no gold change) do not count as progress, so the
  Malah loop looked "stuck" while it was really a planner loop -- the line should
  name the repeated objective.

## 3. Town portal not taken
- 3x "TOWN portal: a portal is open but clicking it did not take the character to town"
  -> "TOWN TRIP: could not open a portal" (04:40, ... 10:02 ET).

## 4. Combat
- 14x "Engagement timeout (45s) -- abandoning pack" (02:47 .. 10:25 ET).
- 200x "TACTICS: N casts, no damage: changing position -> could not move";
  14x "behind a wall: walking round -> could not move"; 9x "off screen: closing in ->
  could not move".
- 1x [E] "Belt is OUT of heal potions" at 07:12 ET; 2x rejuvenation at HP ~45%.

## 5. Navigation (Act 5)
- 132 "giving up on the room ... in Bloody Foothills (closest reachable point)",
  24 Arreat Plateau, 9+2 Frigid Highlands; 15 "giving up on the Bloody Foothills border
  ... not crossed"; 8 "giving up on the room (to Bloody Foothills border)".

## 6. Town
- 8x "TOWN: left town while walking -- stopping" (03:11 .. 10:17 ET).
- 8 no-menu retries at Malah/Anya ("something stood in front of it", "maybe the speech
  started by itself").
- Town trips: 737, median 17.0 s, max 70.8 s (TOWN TIME lines).

## 7. Objects / loot
- "did not open after N clicks": jar 29, ChestSR 29, chest 27, deadbarbarian 15,
  shrine 6, barrel 2, weapon rack 1, burial chest 1.
- 8x "[LOOT] could not pick it up -- leaving it".

## 8. Other warnings
- 3x "CHICKEN: D2R was not the active window -- brought it to the front" (with rejoins).
- 4x "GEAR: hands off -- level 62 (60+)" (info as a warning; expected).
- Panel guard (8ff9cc2) closed: npc_menu 9x, waypoint 2x, a left panel 1x while moving.

## 9. Measurements to follow up
- Teleport: 5980 casts, 4216 (70%) landed on the cell aimed at.
- Path maps worked out during the jump: 5011, used on landing 1666 (33%).
- Reader's local map: in the last WORLD window 55 used by the bot, 0 read by the bot itself.
- Deferred: Goldwrap/belt scoring; Stealth (Tal Eth) for spl#76646464 once an Eth drops.
- Human trials: bot/trials.py records "you" vs "bot" per level/town visit; wire it in
  (start from fsm.start_user_watch, count bot presses in InputController._emit), test.

## 10. Reported by the user, 2026-12-20 12:50 ET
- Baal fight (Throne of Destruction): the bot tries to enter the portal to the
  Worldstone Chamber before the minion waves are killed. All waves must die first.
- Cow level: it needs Wirt's Leg (Tristram) cubed with a Tome of Town Portal (in
  Rogue Encampment, after Baal is dead in that difficulty). The bot has no such step.
- Pickup priority by level and class: a level 68 Sorceress picks up magic polearms,
  bows and similar items she cannot use and that are no runeword base or anything else
  of value. Revisit the pickit rules for level and character class.
- Valuable items tracker (the bot window): it misses some items. Items the user
  picks up by hand are not tracked at all.
- Inventory management is still an issue (no specific case given yet; collect
  examples next time).
