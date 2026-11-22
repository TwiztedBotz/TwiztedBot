# D2R bot roadmap (from Abraham's list, 2026-11-15)

Offline single-player only. Memory stays read-only; everything the bot
does in the game is ordinary mouse and keyboard input.

## Status of every request (04:35, 2026-11-15)

| Request | Status |
|---|---|
| Inventory opened between every action | FIXED, seen live: only at start, after a pickup, or every 10 min |
| Stuck at / running into the town wall | FIXED, seen live: left town in 12 s, swept 82 of 84 Blood Moor rooms; gate remembered; map memory resets each new game (built, not yet run) |
| Hotkeys clashing with game keys | FIXED: F9-F12 are D2R automap keys. Bot uses HOME start/pause, END or PAUSE stop, INSERT calibrate; old profiles auto-migrate. Also warns when two skills share a key |
| Missed low-level loot (the armor) | Memory loot WRITTEN, not yet run: picks magic+, superior, socketed, gold, potions/gems/runes; plain white gear skipped and logged. The rock clicks came from the old screen-label looter |
| Go to town and sell junk | NOT STARTED -- part of step 1 below |
| Compare gear, sort into use / later / other character / junk | IN PROGRESS -- step 1 below |
| Learning "brain" | STARTED: every loot decision is logged (logs/loot_decisions.jsonl). Review-and-learn tool is step 5 |
| Any class / build, selectable | PLANNED -- step 3 |
| Auto-hotkey skills | PLANNED -- step 3 |
| Crafting, gem/rune collection | PLANNED -- step 4 |
| All 5 stash tabs; cube moves between tabs since Reign of the Warlock (cube from Act 2) | PLANNED -- step 4 |
| Enter Den of Evil, Pit, Underground Passage, etc. | PLANNED -- step 2. Cave entrances are now readable from memory; the bot already knows Den of Evil, Cold Plains and Stony Field exist next to Blood Moor |

Built and waiting for the next build/test: memory loot, safer life
reading (lower of the two copies), potions at 60% with a 3 s gap, Save &
Exit waits up to 3 s before retrying, new-game reset, `items` remote
command.

## Order of work

### 0. Memory health first (requested 04:29)
- Find which of the two in-memory life values updates instantly (sample
  both many times a second in a fight, compare to the orb), use that one.
- No 60-second fallback: on a failed read or a new game, find the
  character again on the very next read.
- One fast memory loop (100+ reads/s) for life, mana, position, monsters;
  potions, chicken, combat and walking all act on its newest values.
- Health readout in the app and the remote channel: age of the last good
  read, read time, failures, and time from "life low" to "potion key".

### 1. Items from memory
- For every item: where it is (ground / bag / belt / equipped / stash tab /
  cube), base type and name (needs the game's item table, to be located in
  memory), quality, sockets, ethereal, stats. Already read: quality,
  flags, position, the bag's item list.
- Loot from memory (written; live test next).
- Gear comparison per class and build: score items against what is worn.
  Each item becomes EQUIP NOW, KEEP FOR LATER, KEEP FOR ANOTHER CHARACTER,
  CUBE/CRAFT MATERIAL, SELL or DROP.
- Town loop: sell junk, buy potions, repair, identify, stash keepers.

### 2. Entering areas
- Walk to a cave/dungeon entrance, click it, confirm the level changed:
  Den of Evil, Cave, Underground Passage, Hole, Pit, Forgotten Tower,
  Crypt/Mausoleum, then acts 2-5.
- Use and collect waypoints; recover the corpse after a death; simple
  levelling quests (Den of Evil skill point).

### 3. Class and build separated from the bot
- `classes/<class>/<build>`: skills and rotation, skill/stat plan, gear
  weights, hotkeys. The core (navigation, loot, town, survival) never
  mentions a class. GUI dropdown for class + build; all 8 classes
  including the Warlock, Sorceress first.
- Auto-hotkey skills: bind each newly learned skill to a free key in the
  game's skill menu and verify it from memory (the left/right skill
  pointers are already readable).

### 4. Stash, gems, runes, crafting
- All five tabs: Personal, Shared, Gems, Materials, Runes. Gems, runes and
  materials stack to 99 and sort into their tabs; since Reign of the
  Warlock the Horadric Cube moves between tabs for crafting.
- Track gems and runes, know which cube recipes and runewords are
  reachable, run cube recipes when inputs are complete.

### 5. Learning from moderated play
Not an LLM in the game loop (too slow for combat, would not learn by
itself). Every decision is logged with the game state; in a review session
(Abraham, or Claude over the remote channel) decisions are marked good or
bad and the bot fits its scoring to those marks. Learning runs only while a
moderator is reviewing.
