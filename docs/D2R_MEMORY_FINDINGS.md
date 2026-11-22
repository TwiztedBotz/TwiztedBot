# D2R memory layout — verified on the user's machine, 2026-11-15

Implemented in `bot/memory/d2r.py` (reader) and `bot/memory/d2r_targets.py`.

Game: D2R patch 3.4 (Nov 9 2026). D2R.exe module size 0x279c000,
build id `7f2b08c15c71555c`. Found with the read-only remote channel, checked
against the in-game character sheet (Testsorc, L1 Sorceress, 96/500 XP,
Str 10 Dex 25 Vit 10 Ene 35, Life 40/40, Mana 35/35, Stamina 74/74).

## Static root (current best; confirm across a game restart)
- **`D2R.exe + 0x1E15160` is the allocator for unit structs** (element size
  0x1C0, 0x400 per block). `+0x58` (= RVA 0x1E151B8) points at the block
  base; the block holds 1024 unit slots of 0x1C0 bytes. Players, monsters
  and objects all live in it and slots are reused (town NPC slots held
  Blood Moor objects after the user left town). The player happened to be
  slot 0 because it was allocated first; do NOT assume that — scan the
  block for `type == 0`.
- Survived town -> Blood Moor -> town: same block, same player address.
- The classic static unit hash table is NOT at a static address on this
  build (no module pointer to any monster). The table at `D2R.exe+0x1E151B0`
  that looked right is the allocator above. The public MapAssist / d2go
  signatures (`48 03 C7 49 8B 8C C6`,
  `48 8D 0D ?? ?? ?? ?? 48 C1 E0 0A 48 03 C1 C3 CC`) have **no hits**.
- Stat arrays are reallocated on level-up / stat change: always follow
  StatListEx -> array pointer fresh; never cache array addresses.

## Unit (all verified on the player unit)
| off  | type | meaning | player value |
|------|------|---------|--------------|
| 0x00 | u32 | unit type | 0 (player) |
| 0x04 | u32 | txtFileNo / class | 1 (Sorceress) |
| 0x08 | u32 | unit id | 1 |
| 0x0C | u32 | mode | 5 (town neutral) |
| 0x10 | ptr | pUnitData (player: name char[16] at +0) | "Testsorc" |
| 0x20 | ptr | pAct | |
| 0x38 | ptr | pPath | |
| 0x88 | ptr | pStatListEx | |
| 0x90 | ptr | pInventory | |
| 0x150 | ptr | next unit in bucket | (unverified: bucket had one unit) |

## Path
- +0x02 u16 x, +0x06 u16 y (x=5409, y=4063 in the Rogue camp)
- +0x20 pRoom1, +0x40 back-pointer to the unit

## StatListEx
- +0x08 u32 owner type, +0x0C u32 owner unit id
- +0x30 ptr base stats, +0x38 count, +0x40 capacity (18 entries: no gear)
- +0xE0 ptr owner unit
- +0xE8 ptr full stats, +0xF0 count, +0xF8 capacity (24 entries: incl. the
  staff's +1 Fire Bolt [id 107, layer 36], two-hand damage 23/24, durability)
- Stat entry: `{u16 layer, u16 id, i32 value}`, 8 bytes, ascending id.
  Life/mana/stamina (6..11) are fixed point `<< 8`.
- Item stat lists link back to the owner's list (item list +0x78 -> player list).

## Town units seen (monster txtFileNo)
Gheed 147, Akara 148, Kashya 150, camp Rogues 152, Charsi 154, Warriv 155.
Unit ids are per type and count up from 1.

## From the user's screen recording (1920x1080)
- Skill tree tabs along the TOP: Cold (1411,123), Lightning (1582,123),
  Fire (1757,123). Icon lattice origin (1431,211), pitch 151 x 103; click
  the icon to learn. 18 of the 30 old (row,col) entries were wrong.
- Stat '+' buttons: x=277, y = 244 / 393 / 542 / 634 (Str/Dex/Vit/Ene).
- "New Skill" level-up button at (1447,808).
- Stash in patch 3.x has tabs Personal / Shared / Gems / Materials / Runes.

## Confirmed after a full game restart (02:29)
New process, every heap address different; `D2R.exe+0x1E151B8` still led to
the player. Read back: L2, 543 XP, Str 15, Life 41/41, Mana 37/37,
Stamina 75/75, gold 6 -- matching the screen.

## Two copies of every unit
Single-player runs a logic side and a display side in one process. Every
unit appears twice in the allocator; `unit+0x20` differs between the copies
(slot-0 player and its town NPCs share one value). Stale/unused slots have 0
there. The reader keeps only units whose +0x20 equals the player's.

## Friend or foe: stat 172 (alignment)
Gheed, Akara, camp Rogues and the player all carry 172 = 2. Hostile monsters
are expected to be 0, which D2 does not store (zero-valued stats are absent).
**Confirmed 02:43 outside the camp gate:** four Fallen (class 19), a
Zombie (class 5) and a Quill Rat (class 63) all read alignment 0 (stat
absent) with real life values; every camp NPC read 2. Monster life is
fixed point too (Fallen 1-4, Zombie 11 at this level).

## Screen projection (1920x1080)
`sx = 960 + (dx - dy) * 28.5`, `sy = 530 + (dx + dy) * 14.25`, where dx,dy
are world-tile offsets from the player and (960,530) is the player's feet.
Verified on Warriv and Kashya in the Rogue camp.

## Live check of the bot build (02:42-02:43)
`MEMORY ONLINE: level 2, life 41/41, mana 37/37` on startup. Projection
checked again on a camp Rogue at the Blood Moor gate: within ~7 px.

## Skill list (verified 02:52)
`unit+0x100` -> Skills { +0x00 first node, +0x08 left skill, +0x10 right
skill }. Node (0x50 bytes): +0x00 SkillTxt* (record starts with the u16
skill id), +0x08 next node. The list held 0,1,2,3 (default skills),
217-220 (scroll/book skills) and 36 (Fire Bolt) -- a skill appears only once
it has a point, so membership == usable. Right skill pointer -> Fire Bolt.

## First live fight (02:50) -- what happened, fixed in the next build
- Monsters 30-40 tiles south sat just below the screen; the bot only shot at
  on-screen targets. Now: within 30 tiles, aim along the line at the edge.
- "Explore" pressed Teleport (not learned) + right-click = Fire Bolt into
  empty ground; mana 37 -> 10. Now: no Teleport -> walk-click, and explore
  walks toward the nearest hostile.
- Frozen Armor (not learned) did the same at the feet. Now skipped.
- The bot's own Fire Bolt and casting glow read as RUNE labels. Now a label
  must be wide, stroke-filled and sit on a dark box (99% vs ~50%).

## Second live fight (03:00-03:02) -- working
Memory targeting killed the Fallen pack (XP 543 -> 615); dead monsters read
mode 12 with no life stat; markers sat on the Zombie and Quill Rat; it
walked toward the pack and kited on foot; unlearned Frozen Armor skipped.
Stopped remotely when out of mana (4/37).

Next fixes, in order:
1. DONE (03:12): mana from memory; below one cast's cost (learned from real
   mana drops, floor 3) the bot left-clicks the nearest monster (staff
   melee, no kiting) until mana covers 3 casts. The user's standard
   low-level play.
2. PARTLY DONE: with memory targets the 12 s timer no longer flips to the
   secondary key. Still to add: switch on real immunity (resist >= 100).
3. Loot potions from memory (ground items = unit type 4), not label pixels.
4. DONE (03:20): auto-spend skill/stat points, each click confirmed by
   stats 4/5 dropping in memory.

## Third session (03:24-03:35): stuck in town -> area + collision from memory
The bot ran 70+ "runs" in the Rogue Encampment pressing the character into
the palisade by Charsi: the screen explorer had walked it back into town and
nothing told it which area it was in. Found and verified:

- Path +0x20 -> Room1; Room1 +0x18 -> Room2; Room2 +0x90 -> Level;
  Level +0x1F8 = level number. Read 1 while the screen said "Rogue
  Encampment"; the next Level in the act list (Level +0x1B8) was 2, Blood
  Moor.
- Level +0x24 = x, y, w, h in tiles (1 tile = 5 world units). Camp 56x40
  tiles at (1056,784); Blood Moor 56x96 at (1056,824) -- directly south.
- Level +0x10 = first Room2; Room2 +0x48 = next Room2 of the same level.
  Camp list: exactly 35 rooms (7x5), Blood Moor: 84 (7x12). Room2 +0x60 =
  x, y, w, h in tiles; +0x58 = Room1 (null unless loaded); +0x10/+0x18 =
  near Room2 array / count (includes rooms of neighbouring levels).
- Room1 +0x00 = near Room1 array (9 around the player, includes itself),
  +0x40 = count, +0x80 = x, y, w, h in world units, +0x38 = CollMap.
  Room1s sit 0xC0 apart.
- CollMap +0x00 = x, y, w, h (world, equals the room's), +0x20 = pointer
  to w*h u16 flags (stored right after the header). Bit 0x1 blocks walking.
  Drawn in the game's projection, the nine loaded maps matched the palisade
  and Charsi's forge in a screenshot taken at the same time.

Used by bot/memory/d2r_map.py (reading) and bot/memory/d2r_nav.py
(planning): leave town via the exit level, sweep the level room by room,
walk to loaded monsters, then on to the next wilderness level. Each move is
planned on the loaded collision (distance field, paths keep one cell off
walls), clicked at the farthest straight-line point on screen. The gate
position is remembered once crossed. Real dumps are replayed in
tests/test_d2r_nav.py.

## Objects, items, warps (04:00)
Types 2 (object), 4 (item) and 5 (warp/tile) use a static path: +0x00
Room1 (null for an item that is carried), +0x10 u32 x, +0x14 u32 y in world
units. Rogue camp: waypoint (object 119) at 5399,4014; stash (object 267)
at 5406,4044. Carried items read room 0 with x,y = their bag/belt cell.
In the camp the pool held 25 objects, 12 monsters and 4 items on our side.

ItemData (unit +0x10) first look, 4 carried items: +0x00 u32 quality
(2 = normal for all four: potions/tome), +0x18 u32 flags (0x10 identified;
0x800000 on the simple items). Item classes seen: 328, 541, 543 (x2). Still
to map: body/storage location (inventory / belt / stash tab / cube /
equipped), item code from the class, and the item's stat list for
comparing gear.

Still open: corpse pickup after a death; entering caves (walk to the warp
unit, click it -- warps are now readable, needs a live test at the Den of
Evil).
