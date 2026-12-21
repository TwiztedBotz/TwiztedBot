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

Sources:
- https://github.com/blizzhackers/pickits/blob/master/NipGuide.md
- https://bhdocs.github.io/pickit/getting-started
- https://blizzhackers.discourse.group/t/pickit-guides/63
- https://www.diablobytes.com/tools/loot-filter/
- https://atma.purediablo.com/?p=11684
- https://almarsguides.com/Computer/Games/Diablo2/Farming/LootWorthKeeping/UniqueandSetItems/
- https://maxroll.gg/d2/items/runewords
