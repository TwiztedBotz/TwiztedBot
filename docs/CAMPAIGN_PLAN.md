# Plan: a new character, any class, Act 1 → Act 5

Goal (user, top priority): start a fresh level 1 character of any class,
press Start, and the bot plays Normal from the Rogue Encampment to Baal
without help. Nightmare and Hell reuse the same machinery.

Offline single-player only. Memory stays read-only. Everything the bot does
in the game is ordinary mouse and keyboard input.

Written 2026-11-22 from a code review. File references are where the work
lands; "done when" is the check that closes a phase.

---

## Where things stand

| Area | State |
|---|---|
| Quest order and prerequisites (`planner.py`) | Good. All 27 quests with levels per difficulty. Deadlock fixed in Phase 2. |
| Quest executor (`fsm._quest_step`, `quests.py`) | Handles one pattern: go to area, click object, pick up item, talk to NPC. |
| Act 1 | Close. Cain quest fully scripted. Bosses by area sweep. |
| Act travel between towns | **Missing** in the memory path. Only the old template routes have it. |
| Horadric Cube | Phase 4 built 2026-11-23 (cube at the stash, staff + Will recipes, gems, runes, wield-use-restore); **not yet run live**. |
| Level graph (`d2r_nav.py` WALK/WARP_LINKS) | Phase 2 filled the gaps (tombs, Act 3 dungeons, Act 5); three links to check live. |
| Act 4 / 5 boss setup | **Missing:** Chaos Sanctuary seals, Baal's throne waves. |
| NPC menus, panels, waypoint menu | Screen pixels; menu lines chosen by position, not by meaning. |
| Quest completion | Tracked by hand in `progress_<name>.json`, partly guessed. |
| Classes | Ranged casters work. Melee partial. Summoner / trap not yet. Auto-spend Sorceress only. |
| Gambling | Not implemented. |

---

## Phase 0 — Ground to build on

1. `git init` and a first commit, so every phase is a reviewable diff and
   can be rolled back.
2. Land the review fixes (separate session: AI API auth, remote ids, test
   harness, stale tests). Do not start Phase 1 until the test suite is green
   apart from the machine-dependent throughput check.
3. One test command that runs every file (`python -m pytest tests`), so
   each phase ends with the whole suite, not a hand-picked subset.

**Done when:** clean repo, one green test run.

---

## Phase 1 — Read game state from memory, not the screen  *(also answers request #6)*

Everything later depends on knowing, reliably, which menu is open, which
quests are done and which waypoints are active. Today these are pixel
checks or guesses.

Find with the remote channel's `mem_snapshot` / `mem_diff` (open/close a
panel, finish a quest step, take a waypoint, diff before/after), then add
readers in `bot/memory/`:

| Read | Replaces | Used by |
|---|---|---|
| UI / panel state (inventory, stash, cube, trade, waypoint, NPC menu, ESC menu, loading) | `MemTown.panels()`, `menu_is_visible()`, loading-screen pixels | everything that clicks in a menu |
| NPC interaction: which NPC is engaged, dialog open | `find_menu()` pixel scan | talk, trade, travel, gamble |
| Quest flags per difficulty (player data) | `CharProgress.done` guesses, `sync_for_character` inference | planner, every quest script |
| Waypoint flags per difficulty | waypoint-menu pixel read | `WaypointTravel.choose` |
| Game difficulty | HUD pixel detection (`_sync_ingame_difficulty`) | planner, farm rules |

Keep each screen check as a fallback behind the memory read, the same way
vitals already work.

**Status 2026-11-22:**
- DONE: panel/menu flags (`bot/memory/d2r_ui.py`; inventory, character,
  skill tree, NPC menu, ESC, automap, trade, quest log, waypoint, stash),
  used first by `MemTown.panels()`.
- DONE: quest log and waypoints per difficulty (`bot/memory/d2r_quests.py`),
  same bytes as the .d2s save; the planner's progress and the waypoint
  router now take them from the game instead of guessing.
- DONE: game difficulty from memory (`QuestReader.difficulty`): two static
  copies in D2R.exe that must agree, right in five games (fresh N/NM/H, a
  travelled NM game, a fresh N). An earlier pointer-based source was
  dropped -- it went null after travel.
- FIXED: quest/waypoint records live on only one of the two player copies,
  and which one `player()` returns varies; all copies are read and OR-ed.
- DONE: NPC menu options by name (`bot/memory/d2r_npc_menu.py`; verified on
  Warriv, Deckard Cain, Kashya). `MemTown.select_option(npc, "go east")`
  is ready for Phase 3 act travel and for gambling; `open_trade` clicks the
  line the game names "trade" instead of guessing.
- OPEN: cube / mercenary / gamble panel flags; Act V waypoint bits 34-35
  (menu order confirmed, bits not separately); loading-screen detection.
- Online characters keep these records empty -- discovery must only ever
  run on an offline character (one with a local .d2s).

**Done when:** with the game running, the remote `panels`, `objective` and
`health` commands report panel state, quest flags and waypoints from memory,
and they match the screen across a town trip, a waypoint trip and one
finished quest. Replay tests for each reader from recorded dumps.

---

## Phase 2 — Correct level graph and quest prerequisites

1. **Level links** (`bot/memory/d2r_nav.py`):
   - Canyon of the Magi (46) → the seven Tal Rasha tombs (66-72); Duriel's
     Lair (73) only from the true tomb, after the staff is placed.
   - Frozen Tundra (117) → Ancients' Way (118).
   - Harrogath (109) → Nihlathak's Temple (121-124) through Anya's portal.
   - Check every Act 2-5 link against Levels.txt; the Act 4 chain and the
     Palace cellars → Arcane Sanctuary portal in particular.
2. **True tomb:** identify it from memory (the tomb whose level holds the
   orifice object) instead of sweeping all seven.
3. **Deadlock fix** (`planner.py`): Blackened Temple (kill the council) must
   *not* require Khalim's Will — the flail the Will needs drops from the
   council. Khalim's Will requires the council kill instead.
4. **Test:** a table test that every quest's area is reachable from its
   act's town over WALK/WARP links (and the known portals), and that the
   quest `requires` graph has no cycles.

**Done when:** both tests pass; a live walk from Lut Gholein reaches the
true tomb without visiting the others.

**Status 2026-11-22 (code and tests done; not yet checked in the game):**
- DONE: Tal Rasha's tombs. The Canyon links to all seven tombs (66-72);
  Duriel's Lair is linked only from the true tomb, and the old
  Canyon <-> Lair and Canyon -> Arcane Sanctuary links are gone.
- DONE: true tomb from memory (`find_true_tomb` in `d2r_nav.py`). The game
  lists the rooms across an entrance as neighbours, so the lair shows up
  next to the true tomb's rooms only. It's checked every 2 s in the Canyon
  and the tombs. If it isn't visible from the Canyon, the bot enters one
  tomb, reads it, and leaves if the lair isn't linked: no sweeping.
- DONE: Act 3 dungeons fixed (Flayer Dungeon 88-89-91, Swampy Pit
  86-87-90, Kurast Sewers 92-93 from the Bazaar and Upper Kurast, the six
  temples 94-99). Act 5: Arreat Plateau -> Crystalline Passage is a warp,
  Drifter Cavern, Frozen Tundra <-> Ancients' Way, Icy Cellar, Nihlathak's
  Temple 121-124 (behind Anya's portal). Missing ways back added.
- DONE: deadlock fixed. The Blackened Temple (council) comes first and
  Khalim's Will needs it. The Arcane Sanctuary now needs the Tainted Sun.
- DONE: `tests/test_level_graph.py` (14): every quest area reachable from
  its town for each possible true tomb, links stay in their act and have a
  way back, the requires graph has no cycle, planner order.
- CHECK LIVE with `tools/check_links.py` (read-only, refuses characters
  without a .d2s): City of the Damned -> River of Flame (kept as a walk,
  may be stairs), Ancients' Way -> Arreat Summit (kept as a warp),
  Crystalline Passage -> Glacial Trail (warp), and the true tomb.
- LEFT for Phase 4/5: Duriel's Lair entrance is an object, not an entrance
  tile, so the router's warp step may not take it. (`khalims_will_stage`
  now has the flail and cube steps: Phase 4.)

---

## Phase 3 — Act travel

New stage kind `travel` in `bot/quests.py`, executed by `fsm._quest_step`:

| From | How | After |
|---|---|---|
| Act 1 → 2 | Warriv, "Go East" | Andariel |
| Act 2 → 3 | Meshif, "Sail East" | Duriel (talk to Jerhyn / Meshif as the game requires) |
| Act 3 → 4 | Mephisto's red portal in Durance of Hate 3 | Mephisto |
| Act 4 → 5 | Tyrael | Diablo |

Needs: picking a menu option by *meaning*, not by line position (Phase 1
NPC-interaction read, with the line-position fallback per NPC); on arrival,
click the new town's waypoint once so it is registered; record the act in
`CharProgress`.

**Done when:** from a save just after each act boss, the bot reaches the
next town and its waypoint shows active, five out of five times per
transition.

**Status 2026-11-22:** `bot/memory/d2r_acts.py` (ActTravel) is wired into
`D2RNavigator.explore_step` and the planner's act guard. Verified from
memory: Warriv "go east", Meshif "sail east", Tyrael "travel to
harrogath"; the Durance of Hate 3 portal is object 342 (matched on
screen). Live run 2026-11-22: `MemTown.select_option("warriv", "go east")`
took NovaSorc from the Rogue Encampment to Lut Gholein in 1.9 s, arrival
confirmed from memory and on screen. Still to do: live runs of the other
three transitions, and the full planner-driven path on a character that
has not been to the next act.

---

## Phase 4 — Item handling and the Horadric Cube

1. **Item moves you can trust:** every move checks the cursor item from
   memory (`cursor_item()` exists) before and after, and a stranded cursor
   item is put back before anything else happens. Lift the
   `enable_item_handling` gate only for paths that pass this check.
2. **Cube transmute** (`bot/memory/d2r_town.py` or a new `d2r_cube.py`):
   open the cube from the inventory, place the inputs, press Transmute,
   take the output, verify from memory that the inputs are gone and the
   output exists.
3. **Equip-use-restore:** wield a quest item, use it on an object, put the
   real weapon back (Khalim's Will on the Compelling Orb, the Hellforge
   Hammer on the forge).
4. **Place-in-object:** the Horadric Staff into the Orifice.

**Done when:** replay tests for each, and live: Staff of Kings + Viper
Amulet → Horadric Staff in the cube, and the weapon swap round-trips with
nothing left on the cursor.

**Status 2026-11-23 (built, tests pass, not run live):**
- **The cube is in the stash.** This D2R version shows a 3×4 cube section
  and a Transmute button on the stash's Gems / Materials / Runes tabs, but
  only while the cube is in the bag (user's screenshots). Measured at
  1920×1080: grid x0 250, y0 456, 57 px cells; Transmute (335, 750).
  Editable as `cube.grid` / `cube.transmute`.
- `bot/cube_recipes.py` plans what to cube: Horadric Staff (msf + vip),
  Khalim's Will (qey + qbr + qhr + qf1), 3 gems → next grade (top grade
  and "keep N" are settings), 3 runes → next up to Thul (off by default:
  low runes go into runewords). Only bag and cube items are used: gems in
  the stacking tabs are not item units.
- The cube may live in the stash (user: "The cube can in fact be
  stashed"); it only has to be in the bag while cubing. A stashed cube is
  Ctrl-clicked into the bag, used, and put back on its tab afterwards.
- `bot/memory/d2r_cube.py` (`MemCube`) does it, checking every move from
  memory: a stashed cube is borrowed as above, other cube
  contents come out first, inputs are dropped on the cube icon (or a free
  cube cell), Transmute, the result is put on a free bag cell. Cube items
  read page 3 (stash = page 4 in the logs). Screenshots are saved on the
  first use and on any failed click.
- In town, `MemTown.cube_work` runs before the stash step, so gems are
  cubed before they go into the stacking tab.
- Quest stages: kind `"cube"` (a town errand, like a talk) for the staff
  and the Will; the old "talk to Drognan" for the staff was wrong. The
  council stage clears Travincal and picks up Khalim's Flail. The orb
  stage has `wield="qf2"`: Shift-click the Will into hand, click the orb,
  put the old weapon back (`wield` / `rewield`).
- The Horadric Cube is its own Act 2 quest (`horadric_cube`, level 15),
  done first in Act 2.
- OPEN: live run of each recipe; whether a click on the cube icon in the
  bag puts an item in while the stash is open (falls back to a cube
  cell); taking gems out of the stacking tabs for cubing; the Orifice
  (step 4) is Phase 5.

**D2_Agent pickit (added 2026-11-22, ground loot only):**
- `bot/pickit_d2agent.py` reads D2_Agent's Pickup.json and
  AdvancedItemSettings.json. `tools/import_d2agent_pickit.py` copies a
  profile to `pickit/d2agent/<name>/` (and `dist/`). It's chosen with
  `pickit.d2agent_profile` (Pickit tab). The user's NOT STRICT / STRICT /
  VERY STRICT profiles are imported.
- With a profile chosen, it decides gear, runes, gems, charms and jewels.
  Gold, potions, scrolls, keys, quest items and real upgrades for the
  character and the merc still come from the bot's rules.
- Format worked out from the files: quality bit mask, operators
  (0 !=, 1 ==, 2 >=, 3 >, 4 <; -1 = missing), modifier 326 = ethereal,
  2 = sockets. 89 unique/set names mapped to their bases (`NAMED_BASES`);
  3 left unmapped.
- OPEN: about 250 other D2_Agent stat numbers aren't decoded (D2_Agent
  ships no table). Those conditions count as met on magic+ items, as if
  checked after identifying. Rules that depend on them are skipped for
  white items. So the three profiles differ mainly in runes, gems, bases
  and uniques until more modifiers are mapped (`pickit/d2agent/
  modifiers.json`). Keep/sell after identifying doesn't use the file yet.
- Replay of 2,545 logged ground items: each profile picks about 65 (magic,
  rare, listed bases). The bot's own rules picked 190.

---

## Phase 5 — Finish the quest scripts

Rewrite the stages in `bot/quests.py` on top of Phases 3-4:

| Quest | Missing today |
|---|---|
| Horadric Staff | cube combine (not Drognan); place staff in the true tomb's orifice |
| Arcane Sanctuary / Summoner | confirm the palace gating (Drognan → Jerhyn) and the portal in Palace Cellar 3 |
| Duriel | enter from the true tomb after the staff; talk to Tyrael after |
| Khalim's Will | kill council → flail; eye + brain + heart + flail in the cube; wield; smash the Compelling Orb |
| Mephisto | the red portal (Phase 3) |
| Hellforge | Soulstone from Cain; kill Hephasto; take and wield the Hammer; smash at the forge |
| Diablo | open the five Chaos Sanctuary seals; kill Grand Vizier, Lord De Seis, Infector; then Diablo |
| Anya | Malah's potion first, then free Anya, then the reward |
| Nihlathak | Anya's portal → Halls of Pain/Vaught |
| Ancients | altar, fight all three, survive to the Worldstone Keep |
| Baal | throne-room waves (5), then his portal into the Worldstone Chamber |

Each script becomes a sequence of stages whose "done" is a **quest flag from
memory** (Phase 1), not a guess.

**Done when:** each quest completes live from a save at its start, and the
planner moves on because the game's own flag changed.

**Status 2026-11-23 — the end of Act 2 (built, tests pass, not run live):**
- **Palace:** `arcane_sanctuary` now talks to Drognan, then Jerhyn, before
  the journal; both talks are skipped once the character is in the palace
  (levels 50-54, 74).
- **Orifice:** `horadric_staff` goes on after the cube: stage `orifice`,
  object 152 in the true tomb, `insert="hst"`. While the true tomb is
  unknown the stage targets Duriel's Lair, so the router searches the
  tombs; `QuestFacts.true_tomb` then points it at the right one.
  `d2r_cube.place_in_object` clicks the Orifice until its panel opens,
  picks the staff up and tries a few points in the middle of the left
  panel for its slot (not measured: a screenshot is saved when the panel
  opens). Done when the staff is gone from the bag and cursor and is not
  on the ground (if it fell, it is picked up again).
- **Lair entrance:** `d2r_nav.OBJECT_ENTRANCES = {73: {100}}`:
  `warp_step` walks to object 100 in the true tomb and enters it like a
  portal; while it is not loaded, the normal tile search goes on.
- **After Duriel:** Tyrael in the lair (`tyrael_lair`, monster class 251)
  is talked to once, best effort; the quest is collected from Jerhyn
  (`duriel` claim), which Meshif needs before he sails east.
- Object classes 152 and 100 are the ones kolbot's Duriel script uses;
  class 251 sits between the Summoner (250) and Asheara (252). All three
  are marked TODO verify live.
- NEXT in Phase 5: Hellforge (Soulstone from Cain, Hephasto, wield the
  hammer: `wield` exists now), Anya (Malah's potion), the Chaos Sanctuary
  seals, Baal's waves.

---

## Phase 6 — Every class

1. **Combat kinds** in `combat.py` / `d2r_tactics.py`: melee (close in,
   stay in range, leap/charge where the build has it), summoner (raise and
   keep the army, fight from behind it), traps (place, then hold back),
   auras/buffs per class. `build_id.py` already reports which builds are
   supported; move each from "not yet" to "yes".
2. **Skill and stat plans** for all eight classes (`progression.py`), one
   levelling build each to start (e.g. Hammerdin, Summon Necro, Fury/Wind
   Druid, Trapsin, Whirlwind Barb, Javazon, Blizzard Sorc, the Warlock).
3. **Auto-spend for every class:** skill-tree positions per class tab,
   verified by the spent point appearing in memory (already how the
   Sorceress works).
4. **Hotkeys:** `skill_keys.py` binds whatever the class learns.

**Done when:** a level 1 character of each class reaches the end of Act 1
on its own.

---

## Phase 7 — Economy, switching characters, gambling  *(requests #4 and #5)*

1. **Per-character settings:** belt column layout, priority and difficulty
   move from the profile into the character's own file, so switching from
   a level 20 to a level 1 changes them too.
2. **Real prices:** potion and scroll cost by tier from the vendor (store
   stock is already read from memory; `price_ocr.py` as fallback) instead
   of the fixed 30/60.
3. **Level-scaled reserves:** gold reserve and bag potions by level, in one
   table, shared by readiness, town and pickup.
4. **Gambling:** at Gheed, Elzix, Alkor, Jamella, and Anya once she is
   back (Nihlathak before that). Open Gamble, read the stock from memory,
   buy by rules (rings, amulets, circlets, class items), keep the gold
   reserve, identify and score with `gear.py`. Off by default; triggered
   when gold nears the carry/stash cap.

**Done when:** switching characters mid-session logs the new layout and
reserves; one gamble session spends only the surplus and keeps or sells
each buy by rule.

---

## Phase 8 — End-to-end runs

- A campaign log per character: act, quest, level, deaths, chickens, time
  per quest.
- Runs: fresh Sorceress, Normal, Act 1 → Baal unattended; then one melee
  and one summoner class.
- Every failure becomes a replay test before it is fixed.

**Done when:** three classes finish Normal unattended.

---

## Order and what can run in parallel

```
0 ─► 1 ─► 2 ─► 3 ─► 5 ─► 8
          │         ▲
          └─► 4 ────┘
6 (after 1) and 7 (after 1) can run alongside 2-5.
```

Phases 1 and 4 are the foundations: without reliable menu state and item
moves, the quest scripts stay fragile however well they are written.

---

## Learning track (requested 2026-11-22: proficiency, no memorized routes)

Goal: the bot gets measurably faster and safer from its own runs. It learns
from what the character sees right now (egocentric features), never area
ids plus coordinates, and the proof is held-out areas: train on some
levels, test on levels it never trained on.

1. **Honest learning data + scoreboard -- DONE 2026-11-22.**
   - One learning folder for exe and source (`diagnostics.learning_dir`).
   - `bot/run_ledger.py`: time, real XP (None when unreadable, never the
     old 1,000 placeholder) and kills credited to the area they happened
     in, towns excluded.
   - Combat stance chosen once per fight and scored once (kills = monster
     ids seen in the fight that are dead in memory; time; life lost).
   - Gear hook fixed (read `item.info.code`).
   - `bot/scoreboard.py`: per-session XP/kills/items/deaths/chickens per
     hour, town share and failure rate, fight length; compared with the
     previous session; `scoreboard.jsonl` in the learning folder.
   - Brain version 2: a v1 brain is backed up to `ai_brain.v1.json`; its
     combat and area stats are dropped, NPC positions/town totals kept.
   - Takes effect in the exe only after rebuilding (`build.bat`).
2. Run recorder (situation -> choice -> result per decision) and an
   after-session improvement report ranking where time was lost.
3. Exploration value network (which unexplored room next: expected
   seconds to the objective/exit) -- small numpy MLP, trained between runs.
4. Shadow mode + champion/challenger: a new model suggests while the
   current one acts; promoted only when the scoreboard says it is better,
   rolled back if deaths or time get worse.
5. Fight-or-skip, combat, town timing and loot networks; imitation of the
   user's own play (`user_actions.jsonl`) as the starting point.
Safety rules (chicken, potions, offline only) stay hand-written; a network
only chooses among safe options.
