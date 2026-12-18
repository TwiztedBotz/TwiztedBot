# Reading the Gems / Materials / Runes stash tabs (RotW, patch 3.x)

User, 2026-12-17: "We need the bot to be able to read those tabs for crafting".

## What is known (source: synpoox/pd2-resurrected, plugin/core-rules/stash_stacks.cpp,
## plugin/common/stash_stack.h, PR #1558)

* Each tab slot is ONE item unit per item class ("slot item"), not a grid of items.
* Its count is a byte at **ItemData + 0x9c** (u8; D2R refuses a deposit at 99 --
  `cmp al,0x63`; saved as 8 bits). Withdrawing lowers it and hands out a new single.
* Server-side deposit 0x4f92f0 (builds 93847 and 95032): lookup (stash proxy rdi,
  item class r15d) -> the class's slot item; D2RCore `IncrementAdvancedStashItemQuantity`
  does the +1 (`mov ecx,[rdi+0x9c]`).
* UI widget: AdvancedStashSlotWidget draws the count itself.
* The deposited unit is destroyed (that is why bot/memory/d2r_town.py stash() sees
  the rune "disappear").

## Next steps (not done yet)

1. With the game running: remote `pool` census / `items` (raw ItemData) -> find type-4
   units whose class is a rune/gem the tabs hold; read ItemData+0x9c and compare with
   the counts the Runes tab shows.
2. Find how they are owned (owner id, inventory, page, node) so the reader can list
   them without walking the whole pool.
3. Add `stash_tab_counts(reader) -> {code: count}` to bot/memory/d2r_items.py, a
   remote command, tests; feed it to cube_recipes and the runeword planner (task #7-#11).
