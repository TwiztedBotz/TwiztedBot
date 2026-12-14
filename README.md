# D2R Bot

Offline single-player Diablo II: Resurrected automation. It reads the game's
memory to know what is going on, and plays with ordinary mouse and keyboard
input. Nothing is written to the game, no game files are changed, and
nothing leaves the machine.

Python 3.12 · Windows · 1920x1080 · **offline characters only**

The goal is a character that plays the campaign from the Rogue Encampment
onward without help. Acts 1-4 of Normal have been played live (an offline
Fire Ball Sorceress, to level 27); Act 5 is written but not yet run in a
game. See [Where it stands](#where-it-stands).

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

## Offline only

Memory reading is switched on per character in the Setup tab (**Offline
character confirmed**). D2R keeps Battle.net connections open even offline,
so the bot cannot tell an offline character from an online one by itself.
This switch is you telling it. **Never use it on an online character.**

The game is opened read-only: the handle has no write access, and nothing
in the app asks for one. Offsets are found on your machine
(`tools/find_offsets.py`, run as administrator with an offline character in
game), never hard-coded. If a patch moves something, the layout checks fail
and the bot falls back to reading the screen rather than trusting a wrong
address. Findings are in `docs/D2R_MEMORY_FINDINGS.md` and `README_MEMORY.md`.

---

## What it reads from memory

- **Character:** life, mana, level, stat and skill points, gold (bag and
  stash), position, skills, the mercenary's life.
- **Units:** monsters told apart from NPCs and your merc by the game's own
  alignment, objects (chests, shrines, portals, quest objects), ground items.
- **Items:** inventory, belt, stash, cube, vendor stock, with item stats for
  the pickit.
- **UI:** which panel or NPC menu is open, the waypoint menu, loading screens.
- **Quests:** quest state and waypoints. Opening the quest log after a quest
  is part of the flow, because D2R only marks some quests complete once the
  log has been opened.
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
death itself was missed: offline, a dead player unit in town can only be
your own corpse. The reader always takes the living character, never the
corpse, and no objective is chosen until the character's level is in
memory.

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
| Act 1 | Runs live. |
| Act 2 | Runs live through the Arcane Sanctuary, the Summoner, the tombs, the staff and the Orifice. |
| Duriel | Reached. Early on, the merc dies fast and a solo caster rarely survives; a readiness gate for this fight is still to come. |
| Act travel | All four act exits checked in game; Acts 1 → 2 → 3 → 4 run live. |
| Acts 3-4 | Played live: Lam Esen's Tome, the Golden Bird, the Gidbinn, Izual, City of the Damned and River of Flame. |
| Hellforge | Needs a hand: the bot finds the forge but does not yet pick up the Hellforge Hammer, take Mephisto's Soulstone from the stash or strike the forge. |
| Act 5 | Quest stages written, not yet run live. Chaos Sanctuary seals and Baal's waves are not done. |
| Merc in Act 4 | Fixed 2026-12-14, not yet seen live: Tyrael's resurrect menu (wings drawn over its frame) was never found; it now is when memory says a menu is open, and the line clicked is the one memory names, never Travel. |
| Mana | Runs dry every minute or two in the tombs on a 2-row belt. |
| Classes | Ranged casters work. Melee is partial; summoner and trap builds are not done. |
| Gambling | Not implemented. |
| Screen fallback | Vitals, belt and panels still work from the screen when memory is off. Template-based routes remain from the earlier design, but memory navigation replaced them. |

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
updates every two seconds. It has 41 read-only commands (`help` lists them
from the running app):

* general: `ping`, `help`, `status`, `diagnose`, `screenshot`, `probe`,
  `log_tail`, `config_get`, `pause`, `stop`
* game state: `nav`, `units`, `objects`, `items`, `inventory`, `belt`,
  `stacks`, `vendor`, `town_plan`, `panels`, `objective`, `character`,
  `skills`, `merc`, `health`, `vitals_trace`, `alerts`, `pool`
* memory tools: `mem_attach`, `mem_modules`, `mem_regions`, `mem_read`,
  `mem_chain`, `mem_pattern`, `mem_find_value`, `mem_find_pointer_to`,
  `mem_scan_bytes`, `mem_fields`, `mem_hash_walk`, `mem_snapshot`,
  `mem_diff`

It cannot start the bot, press keys, write memory or run code. Turn it off
with `"remote_channel": false` in the profile.

**Local AI API (off by default).** With `ai_api_enabled`, an HTTP API runs
on `127.0.0.1:ai_api_port` for status, logs, prompts, pause and resume. It
refuses to start without `ai_api_key` (sent as `Authorization: Bearer
<key>`), and it rejects browser requests, so a web page cannot drive the
bot.

---

## Tests

Most test files are plain scripts: each runs its checks and exits non-zero
on a failure. The ones with no `if __name__ == "__main__":` block (18 of
80) hold only `test_` functions and must be run with `pytest`; run as plain
scripts they do nothing. To run them all:

```powershell
Get-ChildItem tests\test_*.py | ForEach-Object {
  if (Select-String -Quiet '__main__' $_.FullName) { .venv\Scripts\python.exe $_.FullName *> $null }
  else { .venv\Scripts\python.exe -m pytest -q $_.FullName *> $null }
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
