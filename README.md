# TwiztedBot

Diablo II: Resurrected automation. It reads the game's memory to know what
is going on, and plays with ordinary mouse and keyboard input. The game
handle is read-only, no game files are changed, and nothing leaves the
machine.

Python 3.12 · Windows · 1920x1080

The goal is a character that plays the campaign from the Rogue Encampment
onward without help. Normal and Nightmare have been completed live on a
Sorceress; Hell is in progress. See [Where it stands](#where-it-stands).

---

## Running it

**Build the exe once:**

```
build.bat
```

It creates `.venv`, installs the dependencies, runs the self-check and writes
**`dist\D2R_Twizted_Bot.exe`**. Run it **as administrator**. D2R ignores
input from a program that is not elevated, and the global hotkeys need it
too.

**Day to day, run from source:**

```
run_dev.bat
```

This runs `main.py` straight from the source, using the exe's data folder
(`dist\`: profiles, progress, learned files, logs). A code change takes
effect the next time you start it, with no rebuild. It asks for administrator
rights the same way the exe does.

The app resolves its project or executable root automatically, so launching
`main.py` from another working directory does not break relative files. When
memory attaches, the D2R install folder is available from the running game
module path; no fixed drive or manual install path is required.

**Change numbers while it runs:** put overrides in `dist\tuning.json`. The
next read picks them up, and the log says `TUNING: key = value (default
...)`. Keys in use today:

| Key | What it sets |
|---|---|
| `survival.tp_chicken_mana` | % mana (with no mana potion left) that sends you to town |
| `survival.tp_chicken_hp` | % life that sends you to town |
| `town.npc_hover_sec` | how long to hover an NPC before clicking |
| `nav.end_stalls` | stalls before a branch end is given up |
| `nav.pad_after_stalls`, `nav.pad_classes` | when and which teleport pads to take |
| `nav.object_entrance_reach` | how close to get to an object entrance |
| `tactics.max_repositions`, `tactics.no_progress_casts`, `tactics.phantom_casts` | when a fight gives up on a spot |
| `hang.stop_sec` | how long a stuck bot waits before stopping |
| `farm.min_kills`, `farm.kill_window_sec` | fewer kills than this in that many seconds in the farm level starts a new game (10 in 180 s; 0 turns it off) |
| `nav.walk_reclick_left` | share of a step left when the next walking click goes out (0.4) |
| `nav.link_read_every` | seconds between reads of a level's links (3) |
| `profile.enabled` | the PROFILE lines in the log (on) |

Example: `{"survival.tp_chicken_mana": 25, "town.npc_hover_sec": 0.25}`.

### Hotkeys

| Key | Action |
|---|---|
| **HOME** | Start / pause |
| **END** or **PAUSE** | Kill switch: releases all input and stops |
| **INSERT** | Probe: logs the cursor position, colour and vitals |

---

## Memory reading

Memory reading is switched on in the Setup tab (**Enabled**) and is on by
default. The game is opened read-only: the handle has no write access, and
memory input injection is disabled, so nothing in the app writes to the
game.

The reader (`bot/memory/d2r.py`) targets a verified D2R build and checks the
layout before trusting it. If a patch moves something, the layout checks
fail and the bot falls back to reading the screen rather than trusting a
wrong address. Findings are in `docs/D2R_MEMORY_FINDINGS.md` and
`README_MEMORY.md`.

---

## What it reads from memory

- **Character:** life, mana, level, stat and skill points, gold (bag and
  stash), position, skills, the mercenary's life.
- **Units:** monsters told apart from NPCs and your merc by the game's own
  alignment, objects (chests, shrines, portals, quest objects), ground items.
- **Items:** inventory, belt, stash, cube, vendor stock, with item stats for
  the pickit.
- **UI:** which panel or NPC menu is open and the waypoint menu.
- **Quests:** quest state, difficulty and waypoints. Opening the quest log
  after a quest is part of the flow, because D2R only marks some quests
  complete once the log has been opened.
- **The map:** the collision grid around you, the level's rooms, preset
  placements in each room, and which rooms link to other levels.

## Navigation is dynamic

Routes are not hard-coded. On every level the bot works from what memory
shows it:

- **Rooms and walls.** The collision grid gives the walkable area. Rooms
  that share an edge form a graph, and its branch ends are where the bot
  looks for what it needs.
- **Presets.** Quest objects, entrances and special tiles are placed per
  room in memory. When the target's preset is loaded, the bot walks
  straight to it.
- **Level links, learned.** Exits to other levels are read from the rooms
  as they load and saved in `dist\level_links.json`. Memory only ever adds
  links; a few suggested ones are kept as hints. An entrance link counts only
  when the level graph backs it or the bot has actually crossed it.
- **Room pieces, learned.** Each level's layout pieces are recorded in
  `dist\room_pieces.json`, so the bot knows which branch ends are worth
  visiting and which can be skipped.
- **Special cases, read rather than guessed:**
  - **The true Tal Rasha tomb** is read from the act's own data in memory.
    If that read fails, finding the Orifice settles it.
  - **Arcane Sanctuary:** the bot takes teleport pads on purpose to cross
    between arms, and avoids stepping on them by accident.
  - **Object entrances** such as the Arcane portal and Duriel's lair hole.
- **Teleport** is used once learned, never in town.

The map is limited to rooms near the player; a full level at once could
make every path search take tens of seconds.

## What it does

**Quests.** `bot/planner.py` picks what to do next from the character's
level, progress and readiness: level up, do a side quest, kill the act
boss, or move on. `bot/quests.py` turns each quest into stages (go to an
area, find and use an object, pick up an item, talk to an NPC, cube
something, kill a boss), covering all five acts. Some quests have an order
inside them; for example, the Summoner is killed before the Journal is read.

**Town.** Revive the merc first, using gold from the bag and the stash.
Then:
- sell loot, buy and refill potions (shift + right-click fills the empty
  belt slots of one kind in one click), keep tomes topped up, repair,
  identify, stash;
- use the Horadric Cube straight from the bag.

NPC clicks wait for the character to stop moving and re-read positions
first, because memory runs ahead of the drawn frame while running.

**Survival.** Potions and merc feeding run on their own thread. There are
two chickens.

The **town-portal chicken** takes the first reason that applies, in this
order:
1. mana low with no mana potion left, while fighting;
2. the merc died, while fighting;
3. life below the threshold.

It casts the portal and clicks it at once. It gives up after 6 s, or as soon
as life drops under the exit chicken, and drinks a healing potion while it
waits. In town it restocks, goes straight back through the portal and fights
on arrival.

The **Save & Exit chicken** stays armed below that, for when the town portal
can't save you.

**After a death** the corpse is picked up in town first, even when the
death itself was missed: a dead player unit in town can only be your own
corpse. The reader always takes the living character, never the corpse, and
no objective is chosen until the character's level is in memory.

**When something repeats.** The same error 20 times in a row pauses the
bot. A goal that cannot be reached from where the character stands is
reported as blocked instead of being clicked over and over.

**Farming.** A farm level counts as done, and a new game starts, when every
room has been walked, when three runs in a row give no kill and no
experience, or when fewer than `farm.min_kills` monsters die in
`farm.kill_window_sec` seconds spent there. Memory only holds the monsters
near the character (about a screen away), so "no monsters left" can only be
judged that way.

**Readiness.** `bot/readiness.py` keeps a boss from being engaged with an
empty belt, a full bag or broken gear.

**Loot.** `.nip` rules (`pickit.nip`), or the D2_Agent pickit profiles
imported into `pickit/d2agent/` (`bot/pickit_d2agent.py`), judged on real
item stats from memory.

**Learning.** The brain (`bot/rl_learner.py`) learns combat and area
preferences from every run and keeps them in `logs/ai_brain.json`; the
scoreboard keeps the honest numbers. Fixed tables in the code are
suggestions it can weigh, not rules.

**Skills and stats.** Allocation plans live in `bot/progression.py`.
Automatic point spending is **off by default** (`auto_spend_points`): a
wrong click spends a point that can only be undone with a respec. It is
wired for the Sorceress only.

---

## Where it stands

| Area | State |
|---|---|
| Campaign | Normal and Nightmare completed live; Hell in progress (level 65+). |
| Act 1 | Runs live. |
| Act 2 | Runs live through the Arcane Sanctuary, the Summoner, the tombs, the staff and the Orifice. |
| Act 3-4 | Played live, including Lam Esen's Tome, the Gidbinn, Izual, the Chaos Sanctuary seals and Diablo. |
| Act 5 | Played live through Anya, Nihlathak, the Ancients and Baal's waves. |
| Act travel | All act transitions run live. |
| Duriel | Scripted and reached live; readiness and merc survival tuning continues. |
| Hellforge | Finds the forge; Hellforge Hammer/Soulstone handling is still partial. |
| Merc | Resurrected at Tyrael in Act 4 live. |
| Classes | Sorceress and Warlock builds are supported; other classes are partial. |
| Gambling | Not implemented. |
| Screen fallback | Vitals, belt and panels still work from the screen when memory reading is off. Template-based routes remain from the earlier design, but memory navigation replaced them. |

Open items are tracked in `docs/KNOWN_ISSUES_2026-12-20.md`.

Live notes are kept in `docs/run_notes_*.md`, the plan in
`docs/CAMPAIGN_PLAN.md`, and regressions in `docs/REGRESSION_LOG.md`.

---

## Troubleshooting

**Nothing happens in game.** The bot is not running as administrator. That
is almost always the whole answer.

**Where the time goes.** Every 30 s of exploring the log has a `TIMING`
line (walking, path maps, map reads, threat scans ...), and every minute of
running a `PROFILE` line: where the bot thread was, who made the memory
reads, and which line of a move it was on.

**Logs and snapshots.** Logs go to `dist\logs\` (the exe and `run_dev.bat`).
On start, pause, a failed step and a chicken, a full snapshot goes to
`dist\diagnostics\latest\`, with the last 12 kept alongside. It holds
`SUMMARY.md`, `report.json`, annotated screenshots and the log tail. Failed
clicks save a screenshot to `dist\logs\` named after what went wrong
(`no_menu_fara.png`, `portal_not_taken.png`, ...).

**Remote channel.** While the app is open it watches `remote\inbox\`. A
request is a small JSON file, for example `{"id": "x1", "cmd": "status"}`;
the answer appears in `remote\outbox\x1.json`, and `remote\heartbeat.json`
updates every two seconds. It has 46 read-only commands (`help` lists them
from the running app):

* general: `ping`, `stacks`, `help`, `status`, `diagnose`, `screenshot`,
  `probe`, `runewords`, `log_tail`, `config_get`, `pause`, `stop`
* game state: `units`, `nav`, `items`, `health`, `vitals_trace`,
  `inventory`, `vendor`, `town_plan`, `panels`, `objects`, `pool`, `skills`,
  `belt`, `character`, `alerts`, `merc`, `stash_tabs`, `objective`
* memory tools: `mem_attach`, `mem_modules`, `mem_regions`, `mem_read`,
  `mem_chain`, `mem_pattern`, `mem_find_value`, `mem_find_pointer_to`,
  `mem_scan_bytes`, `mem_fields`, `mem_hash_walk`, `mem_snapshot`,
  `mem_diff`

It cannot start the bot, press keys, write memory or run code. Turn it off
with `"remote_channel": false` in the profile.

---

## Tests

Most test files are plain scripts: each runs its checks and exits non-zero
on a failure. Twelve of the 114 files hold only `test_` functions and must
be run with `pytest`; run as plain scripts they do nothing. To run them all:

```powershell
Get-ChildItem tests\test_*.py | ForEach-Object {
  $text = Get-Content $_.FullName -Raw
  if ($text -match '__main__' -or $text -match '(?m)^check\(') {
    .venv\Scripts\python.exe $_.FullName *> $null
  } else {
    .venv\Scripts\python.exe -m pytest -q $_.FullName *> $null
  }
  if ($LASTEXITCODE) { "FAIL $($_.Name)" } }
```

No output means everything passed. `test_twizted_features.py` needs tkinter
(the GUI).

---

## Layout

```
main.py                 entry point and self-check
build.bat, d2r_bot.spec build the exe (asks for admin)
run_dev.bat             run from source with dist\'s data
bot/
  fsm.py                state machine and engine
  planner.py            what to do next
  quests.py             quest stages, all five acts
  quest_runner.py       runs a stage: explore, fight, loot, town trips
  survival.py           potions, merc feeding, both chickens
  readiness.py          is the character ready for this fight
  combat.py, targeting.py   casting, kiting, choosing targets
  pickit*.py            loot rules (.nip and D2_Agent profiles)
  progression.py        skill and stat plans
  rl_learner.py         the learning brain
  tuning.py             live overrides from tuning.json
  remote.py             the remote channel
  memory/
    d2r.py              the reader: units, stats, positions
    d2r_map.py          rooms, collision, presets, level links, true tomb
    d2r_nav.py          dynamic navigation
    d2r_town.py         NPCs, vendors, merc, stash
    d2r_cube.py         Horadric Cube and the Orifice
    d2r_quests.py, d2r_waypoints.py, d2r_ui.py, ...
gui/                    control panel
docs/                   findings, plan, run notes, regression log
tools/                  offset discovery, link checker, diagnostics
tests/                  one script per area
```
