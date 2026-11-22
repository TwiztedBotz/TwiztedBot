# D2R Bot

Offline single-player Diablo II: Resurrected automation. 100% local — no API
calls, no game-file modification. Memory reading is primary (opt-in, offline
characters only), with screen capture as the verified fallback. Synthetic
mouse and keyboard out.

Python 3.12 · Windows · 1920x1080 windowed or borderless

---

## Build the exe

```
build.bat
```

That creates a virtual environment, installs dependencies, runs the
self-check, and produces **`dist\D2R_Twizted_Bot.exe`**.

Then **right-click the exe → Run as administrator.** This is not optional:
D2R ignores synthetic input from a non-elevated process, and the global
hotkeys cannot install their hook without it. Without admin you get a
window that appears to work and a game that ignores it completely.

To skip the exe and run from source: `python main.py`

---

## Measured from your actual session

The HUD coordinates in this build are **measured off your live game**, not
guessed, and they are stored as fractions of screen size — so the profile
resolves itself to whatever resolution you are running. Three things I saw
that will stop the bot before any code runs:

1. **Turn the automap on (Tab).** The pathfinder has no other input — with
   it off, every route step that moves fails.

   You are running D2R's corner **Mini Map** (Options → Automap → Automap
   Size), clipped to a fixed box in the top-left; V moves it to the right
   corner. The region was measured by watching which edges stayed pinned
   while the character moved: right and bottom held firm at 0.515 / 0.475 of
   the screen while left and top drifted, which is a clipped panel, not a
   world overlay. If you press V, swap in the right-corner bounds commented
   next to `minimap` in `config.py`.

   Still a guess: `nav.scale_x` / `nav.scale_y`, which convert minimap cells
   to screen pixels. Teleport once, see whether the bot lands where it
   intended, and scale them until it does.

2. **No mercenary.** The upper-left portrait area was empty, so the merc life
   bar reads 0% and feeding stays inactive. Hire one from Kashya — a Rogue is
   free after Blood Raven and is worth it for any character.
3. **Your belt is four columns of healing potions.** The default config maps
   column 3 to rejuvenations and column 4 to mana, so as written it would
   drink a healing potion whenever mana ran low. Either restock the belt or
   set all four columns to healing in the Setup tab.

The preflight check (Calibration tab, or automatically on Start) now tests
for all of these and names them in the log.

Going fullscreen moved the control panel down by about 5% of screen height,
so the orb regions were re-measured against the fullscreen capture; the
earlier windowed values read partly off the orb.

Also worth knowing: any overlay sitting over an orb will corrupt a life
reading while it is up. Claude's own "using your computer" toast landed over
the mana orb in two of the captures, which is a good illustration — close
notifications before a run.

## Start here on a fresh install

Every quest and farm route navigates by template image, so with nothing
captured they all die on their first navigation step. That is working as
designed, but it makes a fresh install look broken.

**Stage 0, "Grind where you stand", needs no templates at all.** Walk your
character somewhere with monsters, pick that stage in the Progression tab,
and start. It fights, loots, hops a short distance, and repeats — which
exercises the parts that actually matter (survival, potions, targeting,
kiting, pickit) using only your calibrated regions.

Capture templates once that works. Waypoints and entrances first; the quest
chain last, since it is the least reliable part regardless.

## First-run checklist

Work through this in order. Steps 1–4 take about ten minutes and nothing
works properly without them.

**1. Self-check.** `python main.py --check`, or just read the startup log.
It reports missing packages, admin status, and how many templates you have.

**2. Verify every region.** Calibration tab → pick a region from the
dropdown → **Pick region (INSERT corners in game)**. Switch to D2R, hover the
**top-left** corner of the thing and press **INSERT**, then hover the
**bottom-right** corner and press **INSERT**. That is the whole interaction —
no window to drag in, so it works in fullscreen. A preview window opens in
the app showing the whole screen with your box drawn on it and a zoomed crop
underneath (also saved to `diagnostics/calibration/`). Do all of:
`hp_globe`, `mana_globe`, `merc_hp`, `belt_roi`, `minimap`, `viewport`,
`inventory_grid`, `char_level_roi`. Panels that only exist while open need
opening first: **C** for `char_level_roi`, **I** for `inventory_grid`.

**3. Check the previews.** Same tab, **Preview this region (INSERT in game)**,
then INSERT once in the game. Life, mana and merc bar previews show the colour
mask beside the crop with a lit percentage; other regions show the crop, the
question there being only "is the box in the right place". **Pay particular
attention to the mercenary bar** — if its mask comes back empty your merc
will never be fed.

**4. Calibrate the globes.** Stand at full life and mana, then press
**Calibrate full globes**. Life is measured by lit-pixel count against this
reference rather than by liquid height, because the orbs are spherical and
height is not linear in actual life. Skip this and your chicken threshold
will not mean what the number says.

**5. Capture templates.** See `templates/README.md`. Start with
`objects/waypoint`, the `waypoints/*` rows you need, `entrances/*`, and
`digits/0`–`digits/9`.

**6. Set your hotkeys.** Setup tab. Every skill key must be bound to the
**right-click** skill slot in game — the bot casts by pressing the key and
then right-clicking. Also set **Show items: hold / toggle** to match your D2R option —
if one Alt tap leaves labels on until the next tap, it is `toggle`.

**7. Set your FCR.** Setup tab → Faster Cast Rate. Every cast delay is
derived from the real frame table, so a wrong value here means inputs sent
during the cast animation, which the game silently drops.

**8. Run one farm loop in dry run and read the log.** Dry run is ON by
default and logs every intended action without sending any input. This is
how you find a bad coordinate before it costs you a character.

---

## Controls

| Key | Action |
|---|---|
| **INSERT** | Probe cursor — logs position, RGB, HSV, minimap cell, vitals |
| **HOME** | Start / pause |
| **END** or **PAUSE** | Kill switch — releases all input, exits immediately |

The GUI has the same controls plus everything else.

---

## What was fixed from the original script

| Problem | Consequence | Fix |
|---|---|---|
| Pickit held Alt via raw `pydirectinput`, outside the input lock | Survival thread's potion press became Alt+1, which drinks nothing — **no healing and no chicken for the whole loot sweep** | All input routed through `InputController`; modifiers tracked and drained |
| Merc bar matched green | D2R's hireling bar is red → mask empty → merc feeding never fired, silently | Red dual-range mask, plus a warning when the bar reads 0% for 30s |
| `hp == 0 and mana == 0` loading-screen guard | HP misreading 0 with mana non-zero meant no chicken but infinite rejuv spam while dying | Consecutive zero-read counter; a long run triggers the chicken |
| Chicken was fire-and-forget, 80 ms after ESC | One missed click = dead character, and nothing noticed | Waits for the menu animation, verifies it left the game, retries 3× |
| Chicken took the lock normally | Waited for an in-flight cast to finish | Priority flag + short timeout, then proceeds regardless |
| `INTER_NEAREST` minimap downsample | Dropped 1px wall lines in 6 of 8 vertical offsets → A* paths through walls | Dilate → `INTER_AREA` → threshold (8 of 8) |
| A* fell back to `[start, goal]` | Blind long-range teleport into terrain just proved unreachable | Returns empty; caller does a perpendicular probe hop |
| Goal cell could be a wall | A* exhausted the whole grid every call | Goal snapped to nearest walkable cell |
| Threat centroid was a mean over every red blob | Aimed at the empty ground between two packs; kite vector could flee *into* a pack | Connected-component clustering; nearest to flee, densest to nuke |
| No immunity handling | Blizzard sorc vs a cold-immune pack looped in combat **forever** | Per-area immunity hints + empirical stalemate detection → element switch → abandon |
| 0.22 s teleport delay | Shorter than the 0.28 s cast at 105% FCR, so roughly every other teleport was dropped | Delays derived from the FCR frame tables |
| 20 ms between hotkey and right-click | Half a game frame — cast the *previous* skill | 70 ms default, configurable |
| Only Frozen Armor maintained | `energy_shield` / `weapon_swap` were defined and never used | Per-buff timers, Energy Shield, CTA Battle Orders / Battle Command |
| No inventory check | Full inventory → re-click the same item until the budget drained | Inventory grid sampled; sweeps skip and stop when full |
| First contour picked, not nearest | Teleported past a rune to grab a rare | Priority-then-distance ordering |
| Teleports consumed the pickup budget | One distant item ate the whole sweep | Approach moves counted separately |
| No grey loot tier | Socketed and ethereal bases ignored | `SOCKET_GREY` profile added |
| `NipRule` was colour + width + bool | Not a rule engine | `.nip`-subset parser with conditions, actions and priorities |
| `paused.set()` in `run()` | F10 during startup took the wrong branch | Moved to `__init__` |
| Fully random 360° recovery hop | Could hop back into the obstacle | Perpendicular ±90° from last heading |
| `pydirectinput.position()` | Absent in some releases | `GetCursorPos` via ctypes, with fallback |
| `CHICKEN_RECOVERY` logged and did nothing; run completion bypassed it | No real recovery path | A real state that reports, counts, and parks safely |
| Random Static Field (`random() < 0.35`) in a "deterministic" FSM | Non-reproducible runs | Fixed cadence, configurable |
| Bar fill off-by-one | A full bar read 98.9% | `(rightmost + 1) / width` |
| No dry run | Nothing to validate against before going live | Dry run, on by default |

---

## Levelling and progression

**Skill plan.** `bot/progression.py` holds the allocation tables. The
Blizzard path leans on Fire Bolt and Fire Ball early — Blizzard is not
available until level 24 and a one-point cold skill cannot carry Act 1 — then
maxes Blizzard and its three synergies (Ice Bolt, Ice Blast, Glacial Spike)
followed by Cold Mastery. Frozen Orb, Meteor and Nova variants are included.
Plans exist per build; the active plan follows the detected build.

**Campaign.** `bot/routes.py` defines all five acts across all three
difficulties as declarative steps, interleaved with XP-gate farm loops:
Tristram (8–14) → Countess (14–20) → Tombs (20–26) → Normal Baal (28–40) →
Nightmare Baal (45–62) → Ancient Tunnels / Chaos (Hell).

Pick any stage from the Progression tab and the bot starts there.

**Note on Hell:** Ancient Tunnels is the default Hell farm because it has no
cold immunes — the classic spot for a cold build. Chaos Sanctuary and
Worldstone do, which is what the secondary element key and the stalemate
detector exist for.

### Point allocation is OFF by default

Auto-spend clicks fixed positions in the skill tree. If that geometry is not
calibrated it will put points in the wrong skills, and **that cannot be
undone without one of the limited respecs.** Calibrate
`profiles/ui.json`, watch it once in dry run, then enable it.

---

## Memory reading

**Primary, verified on your machine (2026-11-15).** Life, mana, level,
unspent stat/skill points, gold and position are read straight from the game,
and monsters are told apart from NPCs and your merc by the game's own
alignment stat. Nothing is written to the game. Details:
`docs/D2R_MEMORY_FINDINGS.md`.

To turn it on: Setup tab -> **Offline character confirmed** = `true`, then
restart the app. D2R keeps Battle.net connections open even offline, so the
bot cannot tell offline from online by itself; this switch is you telling
it. Never use it on an online character. The log then says
`MEMORY ONLINE: level .., life ../.., mana ../..`.

If a game patch moves things, the reader's layout checks fail and it falls
back to screen reading on its own rather than trusting a wrong address.

**Navigation from memory.** With memory on, the bot also knows which area it
is in and where the walls are (the game's collision map for the rooms around
you). "Explore" then means: if in town, walk out the gate to the wilderness;
otherwise walk to the nearest monster, or sweep the level room by room; when a
level is swept, go to the next one (Blood Moor -> Cold Plains -> Stony Field
...). The log shows `AREA: Rogue Encampment -> Blood Moor`. Teleport is used
once learned (never in town).

### Screen capture (verified fallback)

When memory is not attached — the game is at the menu, offsets are stale, or
memory reading is switched off — the bot reads vitals, the belt, panels and
templates from the screen instead. Memory access is read-only in practice:
the game handle is opened without write access, and nothing in the app asks
for one. (`WriteProcessMemory` is still bound in `bot/memory/winapi.py` /
`process.py` for an experimental memory-input injector, which is disabled
and never attached -- the bot does not open the game for writing.) It
refuses to attach to an online session, and it falls back to screen reading
automatically when a game patch invalidates the offsets. Offsets are
**discovered on your machine**, never hardcoded — run
`python tools/find_offsets.py` as Administrator with an offline character in
game.

Keep the vision layer calibrated regardless — it is both the fallback and the
ground truth the discovery tool uses to find the addresses in the first place.

## Remote troubleshooting

**The bot writes its own diagnostics.** On start, on pause, when a route
fails and when it chickens, it dumps a full snapshot to:

```
<app folder>/diagnostics/latest/
```

with a timestamped copy kept alongside (last 12). There is nothing to run.
`tools/diagnose.py` still exists for a snapshot at a moment of your
choosing, but you should not need it.

The bundle holds `SUMMARY.md`, `report.json`, and annotated images: every
configured region drawn on a live screenshot, each colour mask beside its
source, **what the bot believes is an enemy** with the kite and cast radii
drawn, the belt, the walkability grid, and the log tail.

**Logs go beside the app, not beside your shell.** Run from source and they
land in the project's `logs/`; run the built exe and they land in
`dist/logs/`. That used to depend on the working directory, which meant the
folder you went looking in was usually the empty one.

If the app folder is anywhere under a connected folder, all of this can be
read directly — no pasting, no describing.

**Claude can ask the app questions directly.** While the app is open it
watches `remote/inbox/` beside the exe. A request is a small JSON file
(`{"id": "x1", "cmd": "status"}`); the answer appears in
`remote/outbox/x1.json`, and `remote/heartbeat.json` is refreshed every two
seconds so the other side knows the app is alive. An `id` must be 1-64 of
`A-Z a-z 0-9 _ -`; anything else is replaced by a generated id (it becomes a
file name in `outbox/`). The 40 commands (`help` returns the same list with
descriptions, from the running app):

* general: `ping`, `help`, `status`, `diagnose`, `screenshot`, `probe`,
  `log_tail`, `config_get`, `pause`, `stop`
* memory tools (read-only): `mem_attach`, `mem_modules`, `mem_regions`,
  `mem_read`, `mem_chain`, `mem_pattern`, `mem_find_value`,
  `mem_find_pointer_to`, `mem_scan_bytes`, `mem_fields`, `mem_hash_walk`,
  `mem_snapshot`, `mem_diff`
* game state from memory: `units`, `nav`, `items`, `health`,
  `vitals_trace`, `inventory`, `vendor`, `town_plan`, `panels`, `objects`,
  `pool`, `skills`, `belt`, `character`, `alerts`, `merc`, `objective`

It cannot start the bot, send input to the game, write memory or run code —
a request is a command name from that list plus typed arguments, nothing
else. Memory access refuses a game with external connections unless the
request explicitly confirms the character is offline. Turn the whole thing
off with `"remote_channel": false` in your profile.

**Local AI API (off by default).** `ai_api_enabled` starts an HTTP API on
`127.0.0.1:ai_api_port` (status, logs, prompt, pause, **resume**). It
requires `ai_api_key` in the profile and refuses to start without one; send
it as `Authorization: Bearer <key>`. Requests from a browser (any request
with an `Origin` header) are rejected, so a web page cannot drive the bot.


## Knowing what is an enemy

This is the problem that sinks most D2R bots, so detection is pluggable
(`bot/targeting.py`) with three backends, chosen automatically by trust:

| Backend | Signal | Reliability |
|---|---|---|
| **memory** | `dwType` from the game's unit list | Exact. A monster is a monster by definition. |
| **yolo** | Trained detector with an explicit `npc_or_portal` class | Good. The NPC class is what stops it attacking Charsi. |
| **heuristic** | High-saturation red | Poor. Fires on blood, fire, lava, torches. |

Point `yolo.weights_path` at a `d2_yolo.pt` whose classes are exactly
`(monster, loot_label, npc_or_portal)`. **Weights with a different class
order are refused, not reordered** — a silent mismatch would relabel every
NPC as a monster, which is the worst failure this component can have.

Deliberately not used: frame-to-frame motion differencing. Town NPCs walk,
rogues patrol, fire and water animate, and the camera pans whenever you
move. It trades a colour false-positive problem for a motion false-positive
problem and solves nothing.

## Live-run incidents

**2026-11-15 — the bot closed the game.** First live run of "Grind where you
stand". The loot sweep saw the NPC name *Gheed* on the corner minimap,
classed the gold text as a unique item 743 px away, and teleported toward it
while still holding Alt to show item labels. Teleport is on F4. Alt+F4 is
Windows' close-window command. Two fixes, each sufficient on its own:

* Every key the bot presses now goes through one path that lifts held
  modifiers first. F4, Esc, Tab and Space additionally force Alt up, and are
  refused outright if Alt is still down at the OS level.
* A ground-item label must be absent from a frame grabbed *before* Alt is
  pressed. HUD text (minimap names, area name, waypoint names) is there
  either way and is ignored. Replayed on the real frame from that run in
  `tests/test_regressions_1115.py`.

## Independent review: what is fixed and what is not

A fresh-context adversarial review (by a model that did not write this code)
found defects that the original test suites did not cover. Fixed and now
regression-tested in `tests/test_survival.py`:

| | Defect | Effect |
|---|---|---|
| C1 | `BotConfig` declared `belt` **twice** — a region and the potion config | `apply_resolution` replaced the potion config with an ROI. **The bot could not start on any machine where a monitor size was readable.** Only Linux's missing `mss` hid it from the tests. |
| C2 | A failed chicken set `chickened` and paused survival | Character still in the fight, below threshold, with potions switched off. Now a failed chicken keeps drinking and retries; input is silenced only on a *confirmed* exit. |
| C3 | ESC pressed blindly on every retry | ESC is a toggle, so attempt 2 closed the menu attempt 1 opened. Now the menu state is checked first. |
| C4 | 100 ms of grace before treating HP 0 as death | Every waypoint (2.2 s) and portal (2.4 s) would have fired the chicken. Now 4 s when the whole HUD is dark, 0.5 s when only the orb is, plus explicit suspension across transitions. |
| C5 | Stale-pointer demotion could never trigger | Every plausible read reset the same counter the 5-second cross-check incremented. Simulated: 120 disagreements over ten minutes, never demoted, 100% life reported throughout. Disagreements are now counted separately and sticky. |
| H8 | Belt cells tested brightness before colour | A potion covering under ~50% of its cell read as `empty`, so a **full belt could read as confidently empty** and quit the run. Colour is now tested first; unrecognised cells are `UNKNOWN`, not `empty`. |
| H10 | The Alt-during-potion bug was **not actually fixed** | Routing through the lock stopped the key events interleaving but left Alt physically down, so the game still received Alt+1. `press_key` now lifts held modifiers and restores them. |
| H11 | `identify_items` searched for the tome before opening the inventory | Always returned NO_TEMPLATE. |

**Gated off rather than fixed** — `town.enable_item_handling` defaults to
`False`. The review found three ways the item-moving code strands an item on
the cursor, after which the next click drops it: the stash always targets
cell (0,0) with no occupancy check, the cursor-held flag is assumed rather
than observed, and multi-cell items do not fit "first free 1×1 cell". Until
those are fixed, nothing in the town routine touches your items.

**Known and not yet fixed** (see the review for detail): `TownManager` is
built but not wired into the route runner, so a `TOWN` step does not travel
to town — it now says so in the log. Skill-tree cell coordinates are
unverified and roughly half may be wrong, which is why `auto_spend_points`
stays off. Several build plans are missing prerequisite skills. The memory
targeting backend treats every type-1 unit as hostile, which would include
your own mercenary.

## Honest limitations

Read this part. It is the difference between "works unattended" and "works".

**Full quest automation from level 1 to Hell is not something this bot does
unattended today.** What it actually does:

- **Reliable:** farm loops. A waypoint, a short path, a fight, a loot sweep,
  a town trip. These only need "is there a threat on screen" and "teleport
  along this path", and they will grind levels for hours.
- **Workable with calibration:** area traversal, boss fights, waypoint
  travel, point allocation.
- **Fragile:** NPC dialogue and quest turn-ins. They depend on templates
  matching sprites that animate, wander and get occluded. Expect to do these
  by hand, and expect the odd route to end early with a "missing or stale
  template" warning.
- **Partially implemented:** the pre-game menus. Creating a game and changing
  difficulty happen on screens this bot does not yet drive. Enable
  `auto_new_game` in the profile and the bot will attempt a 10-second
  cancelable countdown to re-enter after a chicken or after a farm loop
  clears an area. Until you calibrate the menu templates, it pauses so you
  can create the game yourself and resume.

**Monster detection is the weakest link in the whole design.** D2R only draws
a life bar for the monster under your cursor, so there is no bar to find for
anything you have not hovered. What the detector actually keys on is
high-saturation red, which also matches blood decals, fire, lava and red chat
text. The engage timeout is what rescues a run from a false positive. The
real upgrade is capturing monster name-label templates under Alt, the same
way the pickit reads item labels.

**Item rules can only see what the screen shows.** Label colour and label
geometry. Anything conditional on actual item stats would need the tooltip
read by OCR, which is a separate project.

Everything in this build is per-resolution. At anything other than 1920x1080
every coordinate needs re-picking.

---

## Layout

```
main.py              entry point, self-check
build.bat            one-click exe build
d2r_bot.spec         PyInstaller config (uac_admin=True)
pickit.nip           your loot rules (created on first run)
bot/
  config.py          every coordinate, colour range and hotkey
  vision.py          capture, globe/bar measurement, templates, clustering
  input_controller.py thread-safe input, priority lock, verified chicken
  survival.py        50 Hz potions, merc feeding, chicken
  navigation.py      walkability grid, A*, teleport hops
  combat.py          buffs, clustering, kiting, element switching
  pickit.py          label detection, .nip rules, inventory checks
  progression.py     skill/stat plans, point allocation
  routes.py          quest and farm route data
  quest_runner.py    step interpreter
  fsm.py             state machine + BotEngine facade
  logkit.py          console / file / GUI logging
gui/
  app.py             control panel
bot/calibrate_flow.py  INSERT-corner region/template picking + preview images
bot/remote.py          file-based troubleshooting channel (see below)
templates/           your captured PNGs
profiles/            saved settings
logs/                rotating log files
```

---

## Troubleshooting

**Nothing happens in game.** Not running as administrator. That is almost
always the whole answer.

**Hotkeys do nothing.** Same cause. Also check INSERT/HOME/END are not bound to
skills in game.

**The bot teleports into walls.** Minimap ROI is wrong, or
`wall_luma_threshold` needs tuning. Probe a wall pixel with INSERT and compare.

**It fights nothing, constantly.** False positives from red scenery. Narrow
the viewport ROI to exclude the chat area, or raise `min_blob_area`.

**It stands still in a fight.** Skill keys are not bound to the right-click
slot, or `skill_swap_sec` is too low.

**Chicken fires late.** Globes are not calibrated.

**The merc dies constantly.** Merc bar mask is empty — check the preview.

**A route ends early.** A required template did not match. The log names it.
