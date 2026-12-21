# Reading D2R's memory

The bot reads the game's process memory instead of relying on pixels for
game state. That gives exact values: life, mana, level, stat and skill
points, gold, position, skills, quests, waypoints, monsters, items, NPC
menus, map rooms, presets and level links. It is build-specific and breaks
when D2R patches.

The reader targets `D2R.exe` build `7f2b08c15c71555c` (patch 3.4). Offsets
live with their readers in `bot/memory/` (`d2r.py`, `d2r_ui.py`,
`d2r_quests.py`, `d2r_items.py`, `d2r_map.py`, ...) and are checked before
use. Findings are recorded in `docs/D2R_MEMORY_FINDINGS.md` and each
module's docstring.

The older pointer-chain discovery path (`profiles/offsets.json`,
`tools/find_offsets.py`, `bot/memory/telemetry.py`) remains as a fallback
when the verified reader cannot attach.

---

## Guard rails

**It only reads.** `ProcessHandle` opens the game with `READ_ONLY_ACCESS`
(`PROCESS_QUERY_INFORMATION | PROCESS_VM_READ`), so the OS itself rejects a
write. `WriteProcessMemory` and `open_write()` exist only for the disabled
memory-input injector: `InputController._use_memory_inject()` is hard-wired
off and `BotEngine._wire_input_injector()` returns before opening a write
handle. Nothing in the app calls `open_write()`.

**Stale offsets fail closed.** The reader checks the unit-allocator header
and the game build before trusting the layout. Every read is range-checked
and the live telemetry cross-checks against the orb; disagreement or a
failed layout check demotes the bot to screen reading with a loud log line.

---

## Pointer-chain discovery (fallback)

```
python tools/find_offsets.py
```

Run as Administrator, with a character standing in game.

It works like this, and the middle step is what makes it trustworthy:

1. **Sweep.** Collect every aligned `u32` in writable memory that falls in a
   plausible life range. Life is fixed point with 8 fractional bits — a
   1200-life character holds `307200`, not `1200` — so both are allowed for.
2. **Narrow.** Each time your life changes, keep only addresses that moved
   *the same direction the orb moved*. Three or four hits takes millions of
   candidates down to dozens. You supply the changes: take a hit, drink a
   potion, cast until you are low on mana.
3. **Validate by prediction.** For each surviving candidate `C`, look nearby
   for a second value `M` where `C/M` matches the orb percentage — across
   every sample, not just one. Life and max-life sit near each other in the
   same stat array. A pair that *predicts* the orb at five different life
   levels is life and max-life; almost nothing else in memory behaves that
   way. This is the difference between a found address and a guess.
4. **Anchor it.** A raw address is useless next launch because the heap
   moves. The tool walks backwards from the address to a static pointer
   inside `D2R.exe`, giving `module+offset → deref → offset → …`, which
   survives a restart.
5. **Verify.** It re-reads through the finished chain and compares against
   the orb five more times. If the worst disagreement exceeds 6% it refuses
   to save.

Bigger life swings converge faster. Aim for 15%+ between samples.

Once saved, the bot picks it up on next start and the preflight line reads
`Telemetry source: memory`.

---

## Verified reader (current)

The primary reader (`bot/memory/d2r.py`) needs no profile file. It walks the
unit pool from the static allocator, reads unit types/ids/modes, stat lists,
skills, paths, inventory, ground items, objects and warps. Related readers
cover:

- UI panel flags and NPC/waypoint menus (`d2r_ui.py`, `d2r_npc_menu.py`)
- quests, waypoints and difficulty (`d2r_quests.py`, `d2r_waypoints.py`)
- items, stash tabs, cube, vendors and town state (`d2r_items.py`,
  `d2r_cube.py`, `d2r_town.py`)
- map rooms, collision, presets, acts and bosses (`d2r_map.py`,
  `d2r_acts.py`, `d2r_bosses.py`)
- navigation, tactics and targets (`d2r_nav.py`, `d2r_tactics.py`,
  `d2r_targets.py`)
- discovery helpers (`structs.py`, `unit_discovery.py`, `discovery.py`) and
  the optional background world readers (`world*.py`)

`tools/discover_state.py` snapshots and diffs D2R.exe's writable data to
find new panel or flag bytes. `tools/check_links.py` compares the level
graph against a live game.

Stat IDs (`bot/memory/offsets.py`, class `Stat`) are game design from
itemstatcost.txt, not memory layout.

---

## Map data

D2's maps are generated at game creation from a seed. No map regeneration is
attempted: the bot reads the loaded rooms and collision grid directly
(`Room1` / `Room2` / `CollMap` in `d2r_map.py`), builds its local map from
the rooms near the player, and learns level links and room pieces as it
plays.

---

## When D2R updates

The build id and layout checks reject the reader after a patch; the bot logs
why and falls back to screen reading. Re-verify the offsets in `bot/memory/`
against the new build and update `VERIFIED_BUILD` where used. Keep the vision
layer calibrated: it is both the fallback and the ground truth the discovery
tools depend on.
