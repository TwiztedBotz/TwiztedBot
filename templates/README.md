# Template assets

The bot finds things colour alone cannot identify by matching small PNG
crops against the screen. Capture them yourself with the GUI's
**Calibration -> Templates -> Capture** button; they are specific to your
resolution, UI scale and graphics settings, so shared templates from
elsewhere will not match.

## Priority order

Capture these first — they unlock the most functionality per crop:

1. `objects/waypoint` — the waypoint obelisk as it appears in the world.
2. `waypoints/<area>` — each destination's **row in the waypoint panel**
   (not the obelisk). Needed per area you want to travel to.
3. `entrances/<area>` — stairs, cave mouths, and portal entrances.
4. `digits/0` … `digits/9` — single digits from the character screen's
   Level field. These enable automatic level tracking, which is what drives
   skill-point allocation and farm-stage progression.
5. `objects/<quest item>` — the Horadric Cube, Cairn Stones, and so on.
6. `npc/<name>` and `dialogue/first_option` — quest turn-ins. These are the
   least reliable; NPCs animate and wander.

## Tips

- Crop tight. Include the distinctive part and as little background as
  possible — background pixels change with the floor you are standing on.
- Capture at the same gamma/brightness you play at.
- One crop per thing. If a template stops matching, re-capture it rather
  than lowering the match threshold.
- `Refresh list` in the GUI shows exactly which names are still missing.

A step whose template is missing is **skipped with a warning**, so a
partially calibrated install still runs the parts it can. Farm loops need
far fewer templates than the quest chain, which is why they are the
reliable way to level.
