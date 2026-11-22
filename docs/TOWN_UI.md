# Town UI — captured 2026-11-15 (manual walkthrough, Act 1)

The coordinates are in the 1456×819 capture frame. Multiply by 1.3187 for the game's 1920×1080.
The frames are saved locally in work/town_capture (100 JPGs).

## Inputs (taken from the in-game tooltips)
- Buy from a vendor: **Right click** the vendor item.
- Sell: **Ctrl + Left click** an inventory item while trading.
- Equip from the bag: **Shift + Left click**. Potions go to the belt the same way.
- Stash → inventory: **Ctrl + Left click**. Inventory → stash is presumably also Ctrl + Left click (not seen).
- Close panels: the X at the top right of the panel, or **Space**. Never press Esc while Claude is capturing: it triggers the computer-use emergency stop.
- NPC menu after clicking the NPC: Talk / Trade / Cancel. Trade is the 2nd entry. Charsi also offers Repair.
- "You do not have enough gold for that." appears in a box with a "Continue" button.

## Vendor panel (left side)
- Tabs: Armor / Weapons / Weapons / Misc, at y≈86. Approximate x: 75, 200, 310, 420.
- Akara's Misc tab:
  - Right column: potions, scrolls and a key (pots at the bottom).
  - Top-left: the Tome of Town Portal (400 gold) and the Tome of Identify.
- Charsi has a hammer button at the bottom-left (88,584) and the bottom-right (408,584). Both icons look identical. One is Repair and one is Repair All (not yet confirmed which).
- Repair cost for the 0/3 cap was 12 gold. Charsi's sash (+4 belt slots, 2 rows) cost 60 gold.

## Inventory panel (right side, same with a vendor or the stash)
- Bag grid: 10×4, x 986..1416, y 397..567, cell ≈43.
- Equipment slots:
  - head (1200,125), amulet (1283,178)
  - weapon left (1035,180), weapon right (1366,180)
  - armor (1200,253)
  - gloves (1035,338), ring left (1118,360), belt (1200,360), ring right (1283,360), boots (1366,338)
- Gold: (1200,602).
- Belt hotbar: slots 1–4 at (847,792) (893,792) (940,792) (987,792).

## Stash panel
- Tabs at y≈80: Personal 80, Shared 165, Gems 251, Materials 337, Runes 422.
- Grid: 10×10, x 38..470, y 97..527, cell ≈43.
- Shared tab: "Page 1 / 5" with arrows at (187,553) ◄ and (321,553) ►. Hover text: "Shared with offline characters".
- Materials tab: material slots, plus a large **Horadric Cube slot** in the centre (~(256,425)).
- Close: X at (491,18).

## Memory facts confirmed by before/after snapshots (m120/m122)
- Unit `mode` for items:
  - 0 = stored (bag/stash/cube; x,y = grid cell)
  - 1 = equipped (x = body location: ring right = 6, belt = 8, right hand = 4)
  - 2 = in belt (x = belt slot 0..15; row = x//4, column = x%4)
  - 3 = on the ground
- Unidentified ring: flags 0x80000. Identified: 0x10 is set (verify on the next raw dump).
- Tome of Town Portal (cls 533): stat 70 = charges.
- The `items` remote command only walks one allocator block, so equipped cap/armor/staff were missing. Use the inventory linked list (d2r_items.py) instead.
- Merc items (sbw cls 68, mode 1, x 4) appear in the same scan.
