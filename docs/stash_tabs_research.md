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

## Verified live 2026-12-18 03:40-04:30 ET (build 7f2b08c15c71555c, offline, Sparky lvl 44)

Read-only, through the remote channel (`mem_read`, `mem_scan_bytes`).

* The shared stash tabs and the stacking tabs are held by **hidden player units**
  in the unit pool: type 0, class 1 (Sorceress), name "Sparky" in PlayerData,
  **side (+0x20) = 0**, mode 0, an inventory at +0x90. There were 12 of them, 9 empty.
  The character is the only type-0 unit with a side (mode 1); its own inventory
  holds the bag (page 0) and the personal stash (page 4).
* **One proxy holds every stacking slot** (unit 0x1fa1790bda0, inventory
  0x1f9c69c3c50, 38 slot items): one item unit per class, mode 0, page 4,
  flags 0xa00010, **count = byte at ItemData+0x9c**. A class whose last one was
  taken out keeps its slot with count 0 (gcy, gcb, r02, r06, gfr, gfb, skc).
* Counts read: gcg 2, gcv 1, gcr 1, gcw 2, gfv 1, gfy 1, gfg 2, gsr 1, gsv 3, gsw 1,
  gsb 2, gsg 4, gsy 1, glg 4, glr 2, glb 2, gly 1, glw 2, gzv 3, skf 1, sku 2, skz 1;
  runes r01 El 1, r03 Tir 1, r05 Eth 1, r09 Ort 3, r10 Thul 2, r11 Amn 1, r12 Sol 3,
  r13 Shael 1, r15 Hel 1. No Ral (r08) and no Tal (r07).
* Every count is at least the number of deposits in the bot's remaining logs
  (r12 3 >= 2 logged, r09 3 >= 1, r10 2 >= 1, r13 1 >= 1, glw 2 >= 1, gsb 2 >= 1,
  gsv 3 >= 1, sku 2 >= 1). Older logs were deleted in the 12-17 cleanup, and the
  user also stashes by hand, so the totals cannot be checked against the logs.
* Two other proxies are shared tabs with ordinary items (count byte 0): one holds
  7sr, zhb, lsd, brs, 2ax, 2hs, vou, wax, hal, 9ax, spl and the **Insight Colossus
  Voulge** (7vo, runeword flag); its runes sit in the voulge's own socket inventory
  (mode 6, page 255): Ral, Tir, Tal, Sol.
* Not found: a pointer from the character to the proxies (scans for pointers to
  the stacking proxy and its inventory near the heap found only its own items).
  The reader walks the unit pool instead (it is read every frame anyway).

## Done (commit "Read the Gems / Materials / Runes stash tabs")

* `bot/memory/d2r_items.py`: `stash_proxies()`, `stash_tab_slots()` (TabSlot: item,
  count), `stash_tab_counts() -> {code: count}`. Only misc classes; the proxy with
  counted slots is the stacking proxy; counts above 99 are not believed.
* Remote command `stash_tabs` (args.shared lists the shared-tab items too).
* `MemTown.tab_count(code)`; the stash log line now says e.g.
  `-> a stacking tab (r12 3 -> 4)`, which checks the count byte live on every deposit.
* `tests/test_stash_tabs.py` (fake process).
* Checked against the live game with the new reader over a read-only snapshot:
  it returned exactly the counts above.

## Still to do

1. After the next restart: the first `stashed ... -> a stacking tab (X a -> b)` lines
   should show b = a + 1. If not, the count byte is wrong and this needs another look.
2. Taking an item out of a stacking tab (UI: open the tab, click the slot) for cube
   recipes and socketing; then feed `stash_tab_counts()` to cube_recipes and the
   runeword planner (tasks #7-#11).
3. Materials tab: no essences, keys or tokens were stashed yet, so their slots have
   not been seen. They are expected in the same proxy.
