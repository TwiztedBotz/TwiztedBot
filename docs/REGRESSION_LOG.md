# Regression & Bugfix Log

Records verified bugs, their root causes, the fixes applied, the invariants future changes must preserve, and the tests guarding them.

## How to Use This Log

Before modifying any subsystem listed below (`bot/memory/d2r.py`, `bot/memory/d2r_quests.py`, `bot/menu_nav.py`, `bot/belt_plan.py`, `bot/memory/d2r_town.py`, `bot/planner.py`, `bot/fsm.py`, `bot/readiness.py`, `bot/quest_runner.py`, `bot/memory/d2r_nav.py`, `bot/combat.py`, `bot/input_controller.py`, or UI templates):

1. Check the relevant **Invariant to Preserve** entries below so a refactor does not reintroduce a solved failure mode.
2. Run every test script via `.venv\Scripts\python.exe tests/test_*.py` (expect `FAILED: 0`) and `.venv\Scripts\python.exe main.py --check` (expect `RESULT: ready`).
3. Append a new numbered entry here whenever a user-reported bug or live-run log failure is resolved.

---

### 1. Enemy Detection Dropping Monsters (`type == 1` with `U_SIDE == 0`) & Level 1 Staff Attack Skill
- **Date**: 2026-11-22
- **Symptom**: Level 1–2 Sorceress `Sparky` in Act 1 Blood Moor ran past visible enemies with `targets: []` and failed to attack; live memory dumps showed `type == 1` monsters in `block0` with `unit + 0x20 == 0`.
- **Root Cause**:
  1. `D2RReader` filtered units using `U_SIDE` (`+0x20`) == `pAct`, whereas client-side monster/item units leave `U_SIDE == 0` and store `pAct` at `DynamicPath + 0x20 -> Room1 + 0x48` (`R1_ACT`).
  2. Multi-block pool scanning missed allocator blocks linked through `POOL_LIST1/2` / `Room1` unit chains (`R1_UNIT_FIRST` / `U_ROOM_NEXT`).
  3. Client-copy town NPCs and critters sometimes omit Stat `172` (`ALIGNMENT`), requiring `MonStatsTxt` checks (`MST_FLAGS`, `MST_AI`).
  4. Level 1 Sorceress with `0` spent skill points and an item-granted attack skill (Short Staff `+1 Fire Bolt`, id `36`, `hard == 0`) ended up with `prof.attack = None`.
- **Fix**:
  - [bot/memory/d2r.py](../bot/memory/d2r.py): Added `block_bases()`, `_pool_blocks()`, `_room_act()`, `_dynamic_pos_and_side()`, `_static_pos_and_side()`, `_resolve_pos_side()`, `_mon_non_hostile()`, `_room_units()`, and `Unit.non_hostile` (wired into `Unit.hostile`).
  - [bot/build_id.py](../bot/build_id.py): Updated `_identify()` (`no points spent` branch) to accept item-granted class attack skills (`hard == 0`).
- **Invariant to Preserve**: Never drop `UNIT_MONSTER` / `UNIT_ITEM` solely because `U_SIDE == 0` when `Room1 + R1_ACT == pAct`; always exclude town NPCs/critters via `Unit.non_hostile`; keep `prof.attack` populated for Level 1 item-granted attack skills.
- **Guarding Tests**: `tests/test_d2r_reader.py`, `tests/test_build_id.py`.

---

### 2. Auto-Rejoin Selecting Unneeded Main Menu / Offline / Wrong Character Slot
- **Date**: 2026-11-22
- **Symptom**: Auto-rejoin clicked Main Menu `(960, 540)`, Offline `(1790, 50)`, and top Character Slot `(1725, 124)` after Save & Exit, which could select the wrong character (`Testsorc` instead of `Sparky`) when the character was already highlighted on Character Select.
- **Root Cause**: `build_navigation_steps()` included Title Screen, Offline/Online tab, and Character Slot steps ahead of Play, and included online Create Game on offline runs without waiting for any Save & Exit fade-out loading frame.
- **Fix**:
  - [bot/menu_nav.py](../bot/menu_nav.py): Simplified `build_navigation_steps()` to `Play -> optional Difficulty (only when normal_completed or difficulty != "normal") -> Create Game (online only)`; added `is_diff_step` loading/in-game guard before fallback clicks in `execute_navigation()`.
  - [bot/fsm.py](../bot/fsm.py): Added a up-to-`5.0s` `not is_loading_screen(_grab())` wait before `execute_navigation()` in `_attempt_new_game()`.
  - [bot/routes.py](../bot/routes.py): Removed `T_MAIN_MENU`, `T_OFFLINE`, `T_ONLINE`, `T_CHARACTER_SELECT`, and `T_CHARACTER_SLOT` from `required_templates()`.
- **Invariant to Preserve**: Auto-rejoin must only click Play (and Difficulty when unlocked, plus Create Game if online), never switching tabs or clicking character slots; keep `BotConfig.auto_new_game_character` in [bot/config.py](../bot/config.py) for profile backwards compatibility.
- **Guarding Tests**: `test_menu_nav_fallback_and_ai_patch_and_starter_warlock`, `test_attempt_new_game_clears_emergency_and_ignores_pause`, `test_difficulty_hud_detection_and_rejoin_modal_selection` in `tests/test_twizted_features.py`.

---

### 3. Play Button Position Shift (`960, 967` Centered vs `800, 967` Left-of-Lobby) & Mis-Cropped Template
- **Date**: 2026-11-22
- **Symptom**: After rejoin failed at menu (`12:56:57–12:57:04`), user screenshot showed D2R displaying the **Play + Lobby** dual-button bar (`Play` at `(800, 967)`) while the bot clicked hardcoded `(960, 970)`.
- **Root Cause**:
  1. `slice_templates.py` cropped `play.png` at `(822, 868, 1098, 926)` (70px too high above the Play button).
  2. `build_navigation_steps()` used hardcoded `fixed_x=960` instead of template matching `ui/play`, and `_attempt_new_game()` retry used hardcoded `(960, 970)` even after finding `T_PLAY`.
- **Fix**:
  - [slice_templates.py](../slice_templates.py), [templates/ui/play.png](../templates/ui/play.png), [dist/templates/ui/play.png](../dist/templates/ui/play.png): Updated crop box to `(822, 938, 1098, 996)` and regenerated both PNGs (`58x276`).
  - [bot/menu_nav.py](../bot/menu_nav.py): Changed `T_PLAY` in `build_navigation_steps()` from `fixed_x/fixed_y` to `fallback_x=960 if offline else 800, fallback_y=970` so `ui/play` is template-matched first.
  - [bot/fsm.py](../bot/fsm.py): Post-Play retry clicks `(play_m.x, play_m.y)`.
- **Invariant to Preserve**: Match `ui/play` via `TemplateStore` before falling back to fixed coordinates, and update both `templates/ui/play.png` and `dist/templates/ui/play.png` (neither is bundled inside `dist/D2R_Twizted_Bot.exe`).
- **Guarding Tests**: `test_play_button_template_matches_shifted_position` in `tests/test_twizted_features.py`.

---

### 4. Low-Gold / Starter Belt Mana Columns Blocked by Stray Healing Potions
- **Date**: 2026-11-22
- **Symptom**: `Sparky` in Blood Moor had `1:hp[hp] 2:hp[hp] 3:mp[hp] 4:mp[hp]` (`0` mana potions usable on keys `3/4`) even after visiting town with `1` `mp1` in bag, `34` gold, and `sbw` selling for `+50` gold (`84` gold total).
- **Root Cause**:
  1. `town_drinks()` blanket-skipped clearing `hp`/`mp` strays whenever `gold < 200`.
  2. `MemTown.run()` only ran `drink_strays()` once *before* vendor sales (`want_scroll_visit`), so gold raised by selling loot never freed remaining stray columns on that trip.
- **Fix**:
  - [bot/belt_plan.py](../bot/belt_plan.py): `town_drinks()` now evaluates exact per-column replacement affordability (own potion already above stray, spare bag potion after empty columns, or `30g` HP / `60g` MP).
  - [bot/memory/d2r_town.py](../bot/memory/d2r_town.py): `MemTown.run()` re-checks `need.drink` right after vendor sales and buys replacement potions when `scroll_npc == potion_npc`.
- **Invariant to Preserve**: Never refuse stray-column clearing solely due to an arbitrary `gold < 200` cutoff when a bag replacement or vendor-affordable potion (`30g`/`60g`) exists; never keep trade panels open while pressing belt drink keys.
- **Guarding Tests**: `test_town_drinks_uses_bag_potion_and_low_gold_for_sparky_belt` (`tests/test_belt_plan.py`), `test_sparky_fixes_belt_planner_den_and_walk_to_town` (`tests/test_twizted_features.py`).

---

### 5. RL Learner Pulling Level 2 Characters Into Level 4+ Farm Areas
- **Date**: 2026-11-22
- **Symptom**: Level 2 `Sparky` (`12:22:29`) received `OBJECTIVE: FARM Cold Plains -- level 2`, sending a fresh character out of Blood Moor (`min_level=1, leave_level=4`) into Cold Plains (`min_level=4, leave_level=6`).
- **Root Cause**: `pick_farm_area()` filtered RL learner candidate rules with `r.min_level - 2 <= level < r.leave_level + 3`, pulling rules 2 levels ahead into candidate selection.
- **Fix**:
  - [bot/planner.py](../bot/planner.py): Tightened RL candidate rule filter to exact `r.min_level <= level < r.leave_level`.
- **Invariant to Preserve**: RL area scoring may choose among rules valid for the character's current level bracket, never below `r.min_level`.
- **Guarding Tests**: `test_sparky_fixes_belt_planner_den_and_walk_to_town` (`tests/test_twizted_features.py`), `test_element_specific_resist_penalty_and_planner_learner` (`tests/test_twizted_features.py`).

---

### 6. Den of Evil Boss-Gate Spin Loop & 0-TP Stranded Chicken in Adjacent Wilderness
- **Date**: 2026-11-22
- **Symptom**:
  1. Entering Den of Evil (`area 8`) at Level 2 with 0 TP scrolls / 0 belt mana triggered `BOSS GATE (Corpsefire (Den of Evil))` and spun `142` consecutive skipped `grind_here` runs in ~55 seconds (`12:23:34–12:24:29`).
  2. Low-mana town trip in Blood Moor (`area 2`) with `0` TP scrolls failed `portal_to_town()` 3 times and triggered `CHICKEN (stranded)` (`12:20:02`) instead of walking back to Rogue Encampment (`area 1`).
- **Root Cause**: `8: "Corpsefire (Den of Evil)"` was listed in `BOSS_AREAS` with strict end-game belt/TP checks, `boss_gate()` gated areas even when transiting through, `_explore_memory` had no backoff on `SKIPPED`, and `town_trip()` never walked back when adjacent to town with `0` TP scrolls.
- **Fix**:
  - [bot/readiness.py](../bot/readiness.py): Removed `8` (`Corpsefire`) from `BOSS_AREAS`.
  - [bot/quest_runner.py](../bot/quest_runner.py): Added `_try_walk_to_town()` in `town_trip()` when carrying `0` TP scrolls in `WALK_LINKS`-adjacent zones; skipped non-urgent mana-only `town_trip()` with `0` TP scrolls outside town-adjacent zones; skipped `boss_gate()` when `target_area != area`; added `2.0s` real-clock backoff on boss-gate `SKIPPED`.
- **Invariant to Preserve**: Adjacent-to-town zones (`WALK_LINKS`) must walk to town on `0` TP scrolls rather than trying portals; transiting through a boss area (`target_area != area`) must not trigger `boss_gate()`.
- **Guarding Tests**: `test_sparky_fixes_belt_planner_den_and_walk_to_town` (`tests/test_twizted_features.py`).

---

### 7. Zone-Border Ping-Pong (`Cold Plains <-> Blood Moor`) While Farming `target_area`
- **Date**: 2026-11-22
- **Symptom**: Level 3 `Sparky` (`13:10:45–13:11:44`) crossed back and forth across the `Cold Plains <-> Blood Moor` seam (`AREA: Cold Plains -> Blood Moor` / `AREA: Blood Moor -> Cold Plains` >15 times in one run) after activating Cold Plains waypoint.
- **Root Cause**:
  1. `explore_step()` chased loaded `r.hostiles(max_dist=90.0)` standing across the border in Cold Plains even while `target_area == Blood Moor`.
  2. `goto_level()` targeted `argmin(dist)` (the very first border cell `0` steps into `target_area`), leaving the character standing right on the seam where combat kiting / `explore_step` immediately stepped back over the border.
  3. `move_toward()` allowed paths inside `target_area` to shortcut through loaded adjacent-zone cells when routing around terrain near the border.
- **Fix**:
  - [bot/memory/d2r_nav.py](../bot/memory/d2r_nav.py): Filtered `explore_step()` hostiles against `LocalMap.level` (`lvl_at != area`) when `tgt == area`; made `goto_level()` step `>= min_d + 10` cells deep inside `level_no`; confined `move_toward()` paths to `m.level == target_area` when `self._area == self.target_area` and reachable within `target_area`.
- **Invariant to Preserve**: Never chase cross-border monsters out of `target_area`; when crossing a walkable level border into `level_no`, aim deep inside `level_no` rather than stopping on cell `0` of the seam.
- **Guarding Tests**: `test_nav_border_no_ping_pong` (`tests/test_twizted_features.py`).

---

### 8. Sluggish Warp Clicking, Transit Kite-Without-Attacking, and Per-Cast Input Latency
- **Date**: 2026-11-22
- **Symptom**: Live runs entering Den of Evil (`13:59:36–14:09:54`) felt sluggish when walking/clicking entrances (`try 1` missed at `+20px` followed by a blind `1.45s` freeze) and ignored nearby attackers on the way to / around the Den entrance (11 `walk-kiting` steps + 8 `loot: monsters back in range -- stopping` stalls for only 1 `Fire Bolt` cast).
- **Root Cause**:
  1. `MemNavigator.WARP_LIFTS` tried `20` before `45` (missing cave entrances on `try 1`), had no learned-lift persistence, slept `0.25s + 1.2s` unconditionally instead of polling `area()` or close hostiles, and `_wait_arrival()` blocked up to `2.2s` even when monsters closed into melee range.
  2. `QuestRunner._explore_memory()` broke out of transit clear after `distance_px > close_r + 60px` even with `casts == 0` (after one walk-kite), then invoked `loot.sweep()` while monsters were still nearby.
  3. Non-teleport `SorceressCombat.tick()` allowed 2 consecutive walk-kites before shooting (`0.28s` sleep each), and `InputController.cast_at()` unconditionally re-tapped the active right-click hotkey (`+70 ms`) on every consecutive same-skill cast.
- **Fix**:
  - [bot/memory/d2r_nav.py](../bot/memory/d2r_nav.py): Reordered `WARP_LIFTS` (`45` first), added `warp_lift` learning (`warp_lifts.json`), reduced hover wait (`0.08s`), added `50 ms` reactive polling on `area()` and `_has_close_hostile()`, made `_wait_arrival()` abort early on melee threats (`still_since > 0.12s`), triggered `_jiggle()` at `stuck >= 2`, and added `near_warp_entrance()`.
  - [bot/quest_runner.py](../bot/quest_runner.py): Engaged attackers around warp entrances (`340px`), waited for a cast before breaking transit clear on non-abandoned packs, and skipped transit `loot.sweep()` whenever threats remain nearby.
  - [bot/combat.py](../bot/combat.py): Lowered walk-kite sleep (`0.18s`) and capped walking consecutive kites to `1` (`2` with Teleport).
  - [bot/input_controller.py](../bot/input_controller.py): Cached active right-click skill (`_SKILL_CACHE_TTL_SEC = 8.0`), skipping redundant hotkey re-taps across consecutive casts and potion presses (`1..4`) while invalidating on non-potion keys, area transitions, emergency chicken, user hand-back, and `release_all()`.
- **Invariant to Preserve**: First `cast_at()` (or after any non-potion keypress, area change, `release_all()`, or TTL expiry) must always send the hotkey tap (including Alt-safety refusal); Teleport kiting keeps `2` consecutive kites; `_warp_click` retains `(here, key, ts)` 3-tuple shape; `WARP_LIFT_FILE` can be overridden cleanly in tests.
- **Guarding Tests**: `test_warp_lift_learning_and_early_poll` (`tests/test_warps.py`), `test_responsiveness_transit_combat_kiting_and_skill_cache` (`tests/test_twizted_features.py`).

---

### 9. Empty Quest Log Overwrites, `_plan_objective` Recursion Spam, Lost Merc & Setup-Tab Overrides
- **Date**: 2026-11-22
- **Symptom**: `Sparky` (`15:21–15:55`) suffered quest-tracking instability:
  1. Completed quests (`den_of_evil`, `blood_raven`) were wiped back to `done: []` by `apply_quest_log()` whenever memory read an all-zero quest log, causing objective flip-flops (`QUEST den_of_evil` vs `FARM Stony Field`).
  2. `_plan_objective()` recursed ~980 times per 25s logging `QUEST: den_of_evil -- 8 cleared, going for the reward` (6,935 total lines in one log) because `nav.cleared` wasn't discarded and `_progress()` inside recursive re-plans wiped `cp.done` again.
  3. Setup-tab `set_quest_done()` changes were reverted immediately on the next tick; `cp.merc` was cleared on startup when `_merc_cache` was still `None`; `_wp_known()` dropped saved waypoints (`{1, 3}` -> `{1}`).
- **Root Cause**:
  1. `QuestReader._all_pdata()` only scanned block0 via `_pool_raw()` and skipped `U_SIDE == 0` player slots.
  2. `_mem_quest_log()` returned an all-zero `QuestLog` instead of `None`, so `_progress()` treated all-zeros as "0 quests complete" and skipped `sync_for_character()`.
  3. `_plan_objective()` had no recursion depth bound, re-ran `_progress()` at `_depth > 0`, and never discarded `obj.area` from `nav.cleared`.
  4. `_progress()` cleared `cp.merc` before `merc_status()` populated `_merc_cache`, did not preserve `_manual_quests`, and `_wp_known()` returned raw `{1}` from memory instead of merging with saved `CharProgress` waypoints.
- **Fix**:
  - [bot/memory/d2r_quests.py](../bot/memory/d2r_quests.py): Updated `QuestReader._all_pdata()` to scan all blocks via `_pool_blocks()` (fallback `_pool_raw()`) and include `U_SIDE == 0` player units matching our character's name.
  - [bot/fsm.py](../bot/fsm.py): Returned `None` from `_mem_quest_log()` when `log.empty()`; added `_depth` limit + `nav.cleared.discard(obj.area)` and top-level-only `self._progress()` in `_plan_objective()`; preserved Setup-tab toggles via `_manual_quests`; stopped clearing `cp.merc` when `_merc_cache is None` (and opportunistically recorded `d2r.merc()`); merged memory & saved waypoints in `_wp_known()`.
- **Invariant to Preserve**: An all-zero `QuestLog` (`log.empty()`) must never invoke `apply_quest_log()` to wipe saved/inferred progress; `_plan_objective()` must bound recursion and clear `nav.cleared`; Setup-tab `set_quest_done()` must stick; `_wp_known()` must not discard previously recorded waypoints when memory sees only `{1}`.
- **Guarding Tests**: `test_all_pdata_scans_extra_pool_blocks_and_side_zero` (`tests/test_d2r_quests.py`), `test_quest_tracking_empty_log_recursion_setup_override_and_waypoints` (`tests/test_twizted_features.py`).
