# Pickit Rules

Every ground item is judged before the bot walks to it: it is
picked up only when a rule names it. What is NOT named is left
on the ground.

- `classes/<class>.json`: the character's own list, used by
  default (`pickit.mode` = auto / leveling). Tiers: `early`
  (1-24), `mid` (25-59), `endgame` (60-99), for all 8 classes
  (`amazon`, `sorceress`, `necromancer`, `paladin`,
  `barbarian`, `druid`, `assassin`, `warlock`).
- `farming.json`: the multi-class list for all 8 classes, used
  only when `pickit.mode` = farming.

## What is in a class file

- `unique_keep_codes`: base codes of uniques worth picking up
  for this class and its mercenary (e.g. `uap` Harlequin Crest,
  `ulc` Arachnid Mesh, `oba` The Oculus). Every other unique is
  vendor trash for this character and is left alone.
- `set_keep_codes`: base codes of the set pieces worth keeping
  (e.g. Tal Rasha's Wrappings `amu oba uth xsk zmb`).
- `unique_keep_types` / `set_keep_types`: item types always
  worth a look: rings (10), amulets (12), charms (83-85).
- `runes.json`: the runes to pick up, codes r01 (El) to r33
  (Zod). Edit it in the Pickit tab (`Runes`, e.g. `r01-r33`,
  `Lem-Zod`, `all`; empty = no rune); with no file every rune
  is collected. The RotW Runes stash tab stacks them.
  `min_rune` / `utility_runes` in the tiers are kept for
  reference only and no longer skip a rune.
- `tiers.<tier>.gem_grades`: gem grades (chipped ... perfect).
- `tiers.<tier>.socket_bases`: runeword bases -- socket counts,
  types or codes, for this class and its mercenary (Spirit
  sword/Monarch, Insight/Infinity polearms, ...).
- `tiers.<tier>.rare_min_score`, `magic_skill_min`,
  `magic_class_skill_min`: thresholds for rare and magic items
  the character can wear; jewellery, circlets, charms and
  jewels are always identified.
- `weapon_types`, `class_types`, `chase_magic_types`: what the
  class wields.

Edit the JSON files, save, restart the bot (a file written
before a key existed gets the missing key from the defaults).
