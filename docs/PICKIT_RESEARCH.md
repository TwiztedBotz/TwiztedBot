# Pickit / loot filter research (2026-12-20)

Why: issue list 2026-12-20, item 10 -- a level 68 Sorceress picks up magic polearms,
bows and similar items that are no use to her, no runeword base and worth nothing.

## How the mature bots do it (kolbot / d2bs NIP files)
- Rules are data, one line per keep rule: `{properties} # {stats} # {maxquantity}`.
  Properties: [type] [name] [class] (normal/exceptional/elite) [quality] [flag]
  (ethereal, identified ...) [level] (item level). Stats: any alias, e.g. [fcr],
  [frw], [fireresist], [maxhp], [sockets], [itemaddskilltab]. Operators == != > >= < <=
  && || ( ) + - * /. Comments //.
  e.g. `[type] == boots && [quality] == rare # [frw] >= 10 && [fireresist] >= 10`,
  `[name] == helrune # # [maxquantity] == 3`.
- A line with no stat part keeps the item UNIDENTIFIED (pick, never id). Lines with
  stats mean: pick, identify, keep only if the stats match -- else sell.
- [maxquantity] caps how many are kept (runes, gems, bases).
- Pickit files are chosen per character; separate files per purpose (runes/gems/keys,
  bases, uniques, sets, rares, charms, crafting ingredients, unid).
- Advice from their docs: keep lines simple; catch-all lines = two required stats plus
  optional alternatives; careful with >=/<= on [name]/[quality] (picks unwanted items);
  validate files (NipCheck / Nipper) -- a bot that shows no error can still pick wrong.

## The in-game D2R loot filter (Reign of the Warlock, Feb 2026)
- Show/hide rules on the ground labels; "show and hide both match -> shown".
- It cannot filter by socket count, item level or stats, so it cannot replace the bot's
  own rules. Use: hide junk so Alt-labels on screen are fewer (less clutter for the
  screen-based parts). The bot itself decides from memory.

## What players agree is worth picking (single player, our case)
- Runes; gems (crafting / socketing); runeword bases: socketed normal/superior items
  of the right type and socket count (2os armor/helm, 3os/4os armor, 4os polearms for
  the merc's Insight, 4-5os swords, crystal sword/flail etc.), elite and ethereal bases
  for the merc; skip low quality / damaged / cracked.
- Uniques and sets: most are worthless; keep a curated list (by name; an unidentified
  unique can often be told by its base code). Lists: atma.purediablo.com "what to keep",
  almarsguides "Loot worth keeping".
- Magic/rare: jewelry (rings, amulets), circlets, charms, jewels, class items for her
  class (orbs) -- these need identifying, then a stats check.
- Gold: worth nothing once gold is near the cap (she sits near 1.27M spare budget).

## Proposed changes for our bot (bot/pickit_rules.py + pickit/*.json)
1. Ask the kolbot questions per item: pick? identify? keep? Make "keep" a rule match,
   not "could be an upgrade someday".
2. Class and merc filter BEFORE walking to it:
   - Weapons: only types she or the merc can use well. Sorceress: orbs, staves, wands,
     daggers/swords (1-hand + shield). Act 2 merc: polearms and spears.
   - Magic/rare weapons of other types (bows, crossbows, javelins, claws, axes ...):
     skip unless unique/set on the keep list.
   - Magic polearms: skip unless the merc score beats what he wears (rare).
3. Runeword bases: only socket counts/types that a runeword in runeword_table.py the
   planner would actually make for her or the merc (plan_runewords already scores
   gain); cap bases per runeword ([maxquantity] idea).
4. Vendor trash: off when gold >= cap (or spare budget > some level); also off
   at level 60+ (already "zero vendor trash" in the endgame tier -- check it applies).
5. Time cost: skip items whose walk is long while monsters are near, and tighten
   rules as the bag fills.
6. Tracker: detect pickups by watching the inventory in memory (new item ids), not
   the bot's own click -- this catches the user's manual pickups too (issue list
   item 10, "valuable items tracker").
7. Validate rule files on load and log a "would pick / would skip" line per ground
   item for a session, so rules can be tuned from the logs.

## What was done (2026-12-20)

User: "Having an issue with filling up the bag with junk still, for example
the 2 polearms in the inventory right now are useless. we need well defined
pickit lists". The loot log showed the sources: 10:15 unique `pax` (Poleaxe),
13:11 unique `8hb` (Razor Bow), 11:19 unique `2ax` (Double Axe), plus unique
`axe`, `gis`, and rare armours ("farming rare armor/class").

- Uniques and sets are picked by explicit keep lists per class
  (`unique_keep_codes`, `set_keep_codes` in `pickit/classes/<class>.json`;
  rings/amulets/charms by type). `UNIQUE_KEEP_ANY` + `CLASS_UNIQUE_KEEP` +
  `CLASS_SET_KEEP` in `bot/pickit_rules.py`. Anything else of those
  qualities is left on the ground (was: every unique/set/crafted kept).
- `pickit.mode`: auto/leveling = the character's own class list at its level
  tier, at every level. The multi-class `farming.json` (all 8 classes) is
  only used when `pickit.mode = farming`; before, level 60+, priority
  Farming or a chosen farm area silently switched to it.
- Rare/magic: only what the character can wear counts (plus jewellery,
  circlet, charms, jewels). Rare armour is no longer kept wholesale; a
  magic class item needs +skills (endgame +2, `magic_class_skill_min` /
  `magic_skill_min`). Endgame generic socket bases: only the listed
  `socket_bases` (no catch-all 2/3/4-socket bases).
- `pickit/classes/*.json` and `pickit/farming.json` regenerated; an older
  file gets the new keys (keep lists, thresholds) from the defaults when
  loaded.
- Runes: every rune (r01 El .. r33 Zod) is collected (RotW stackable Runes
  tab); the list is editable in the Pickit tab and stored in
  `pickit/runes.json` (codes, numbers, names, ranges, `all`; empty = none;
  no file = all). `parse_rune_list` / `format_rune_list` /
  `save_rune_list` / `rune_keep_allowed` in bot/pickit_rules.py.
- Legacy fallback: with memory loot on, if the bag cannot be read the
  sweep now waits instead of using d2r_loot.default_rule (which took any
  magic+ item).

Sources:
- https://github.com/blizzhackers/pickits/blob/master/NipGuide.md
- https://bhdocs.github.io/pickit/getting-started
- https://blizzhackers.discourse.group/t/pickit-guides/63
- https://www.diablobytes.com/tools/loot-filter/
- https://atma.purediablo.com/?p=11684
- https://almarsguides.com/Computer/Games/Diablo2/Farming/LootWorthKeeping/UniqueandSetItems/
- https://maxroll.gg/d2r/items/runewords
