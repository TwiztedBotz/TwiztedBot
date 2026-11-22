# Reading D2R's memory

The bot can take its vitals from the game's process memory instead of from
the screen. This is strictly more accurate — exact values, no HSV
calibration, no orb occlusion, no 20 ms sampling budget — but it is also
build-specific and will break every time D2R patches.

**Nothing in this repo contains hardcoded offsets.** They are discovered on
your machine and written to `profiles/offsets.json`.

---

## Scope, honestly

| Tier | What you get | Effort |
|---|---|---|
| **A** | Life, max life, mana, max mana — exact | **Automated.** Run one tool. |
| **B** | Monsters, immunities, ground items, positions | Manual reverse engineering |
| **C** | True map collision data | A project of its own |

Tier A is implemented end to end and replaces the survival layer. Tier B has
working code but needs struct offsets you have to find yourself; until they
exist, those features fall back to the vision path. Tier C is not attempted —
see the end of this file for why.

---

## Guard rails

**It only reads.** The process handle is opened without `PROCESS_VM_WRITE`,
so the OS itself would reject a write. The bot needs to know the game's state
to decide what keys to press; it never needs to change that state.

One caveat, stated plainly: `WriteProcessMemory` *is* bound in
`bot/memory/winapi.py` and `ProcessHandle.open_write()` exists in
`process.py`, left over from an experimental memory-input injector. That
injector is disabled (`InputController._use_memory_inject()` is hard-wired
off, `BotEngine._wire_input_injector()` returns before opening a write
handle, and the GUI's offset discovery no longer attaches it), so nothing in
the app calls `open_write()`. Removing those bindings outright would restore
the stronger "no write primitive at all" guarantee.

**It refuses online sessions.** `attach_to_game()` checks whether the D2R
process holds established TCP connections and declines if it does. Reading
your own offline character affects nobody; the same code on battle.net is an
account-ending action that also affects other people. The check is a false
negative in some setups, which is why it is a refusal you have to
deliberately override rather than a warning you can scroll past.

**Stale offsets are treated as failure, not data.** This is the subtle one. A
pointer that goes stale after a patch does not raise — it returns whatever
now lives at that address. A confident `100%` from a dead pointer means the
chicken never fires. So the profile records a hash of `D2R.exe` and is
rejected outright when the binary changes, every read is range-checked, and
the live reader cross-checks against the orb every five seconds. Disagreement
demotes it to screen reading with a loud log line.

---

## Tier A: run the tool

```
python tools/find_offsets.py
```

Run as Administrator, with an **offline** character standing in game.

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

## Tier B: what it needs from you

Monster and item enumeration needs D2R's `UnitAny` struct layout, which
changes per patch and cannot be derived from the screen. The code is written
and tested (`bot/memory/structs.py`, exercised against a synthetic process in
`tests/test_memory.py`); what is missing is the offsets in
`profiles/offsets.json` under `unit`, `stats` and `path`.

The practical route, given you already have a working Tier A chain:

1. Your life chain terminates at a stat entry. The entry is 8 bytes —
   `{u16 subindex, u16 statId, u32 value}` — and the entries are contiguous.
   Walk backwards from it to find the array start, and the pointer to that
   array gives you the StatList.
2. Find what points at the StatList: that is `UnitAny.pStatsList`, and the
   offset you add to reach it is `unit.p_stats_list`.
3. From that unit base, `dwType` is a small integer 0–5 near offset 0 — 0 for
   your player. `pPath` points at a struct holding two `u16` world
   coordinates that change as you walk, which is how you identify it.
4. `pListNext` is the field that, followed repeatedly, yields other units
   with sane `dwType` values. Verify it by counting monsters on screen.

`StructReader` refuses to run until these are present rather than reading
offset 0, so a partial profile degrades to vision rather than lying.

Stat IDs themselves (`bot/memory/offsets.py`, class `Stat`) are game design,
not memory layout, and have been stable since Lord of Destruction.

### What Tier B would actually buy you

Real immunity flags per monster, replacing the stalemate detector's
guesswork. Real monster positions, replacing the red-blob detector that
currently fires on blood and lava. Item data before pickup, replacing label
colour and width. It is the single biggest accuracy upgrade available to
this bot.

---

## Tier C: map data

Not attempted. D2's maps are generated at game creation from a seed; the
install holds the tile and room pieces, but your current Cold Plains exists
only after the game computes it. Getting real collision data means reading
the seed from memory *and* reimplementing Blizzard's generator. That is a
project in its own right, not a module in this one. The minimap scraper
stays.

---

## When D2R updates

Everything in `profiles/offsets.json` becomes invalid. The bot detects this
on startup via the binary hash, refuses the profile, logs why, and falls back
to screen reading — so it keeps working, just less precisely. Re-run
`tools/find_offsets.py` when convenient.

Keep the vision layer calibrated for exactly this reason. It is both the
fallback and the ground truth the discovery tool depends on.
