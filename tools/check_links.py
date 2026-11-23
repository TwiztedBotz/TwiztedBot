"""
Check the level graph (bot/memory/d2r_nav.py) against the running game.
Read-only. Plan: docs/CAMPAIGN_PLAN.md, Phase 2.

    python tools/check_links.py

Stand in a level and run it. It lists every level the game links to the one
you are in, and whether the link is a walkable border (the two levels' rooms
touch) or a warp (an entrance, stairs or door: the rooms are listed as
neighbours but sit elsewhere on the map), next to what the link tables say.
In the Canyon of the Magi or a tomb it also says which tomb is the true one.

It only runs on an offline character: the loaded character must have a .d2s
save in Saved Games\\Diablo II Resurrected (online characters have none).
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bot.memory.process import attach_to_game          # noqa: E402

SAVE_DIR = os.path.join(os.path.expanduser("~"), "Saved Games",
                        "Diablo II Resurrected")
TOUCH = 5          # world units (one tile): rooms this close share a border


def offline_save(name: str) -> bool:
    return bool(name) and os.path.isfile(os.path.join(SAVE_DIR, f"{name}.d2s"))


def touching(a, b) -> bool:
    return (a.x - TOUCH <= b.x + b.w and b.x - TOUCH <= a.x + a.w
            and a.y - TOUCH <= b.y + b.h and b.y - TOUCH <= a.y + a.h)


def seen_links(maps) -> dict:
    """level -> "walk" | "warp" for every level the game links to here."""
    here_addr = maps.level_addr()
    rooms = maps.level_rooms(here_addr) if here_addr else []
    here = maps.level_no(here_addr) if here_addr else None
    out: dict = {}
    other_rooms: dict = {}
    for room in rooms:
        for n2 in maps._near_room2(room.addr):
            lv = maps._room2_level(n2)
            no = maps.level_no(lv) if lv else None
            if not no or no == here:
                continue
            if no not in other_rooms:
                other_rooms[no] = maps.level_rooms(lv)
            walk = any(touching(room, o) for o in other_rooms[no])
            if walk or out.get(no) != "walk":
                out[no] = "walk" if walk else "warp"
    return out


def main() -> int:
    from bot.memory import d2r_nav as N
    from bot.memory.d2r import D2RReader
    from bot.memory.d2r_map import MapReader, level_name

    h = attach_to_game(require_offline=False)
    try:
        r = D2RReader(h, h.main_module.base, 1920, 1080)
        name = r.player_name()
        if not offline_save(name):
            print(f"Refusing: '{name}' has no {name}.d2s in {SAVE_DIR} -- "
                  "load an offline character.")
            return 2
        maps = MapReader(r)
        here = maps.area()
        if here is None:
            print("Not in a game (no level under the player).")
            return 1
        seen = seen_links(maps)
        table = {}
        for b, kind in N.all_links(include_portals=True).get(here, []):
            table.setdefault(b, kind)
        print(f"{name} in {level_name(here)} ({here})")
        print(f"  {'level':32} {'game':6} {'table':6}")
        bad = 0
        for no in sorted(set(seen) | set(table)):
            g, t = seen.get(no, "-"), table.get(no, "-")
            note = ""
            if t == "portal":
                note = "(portal object: not listed by the game)"
            elif g != t:
                note = "<-- DIFFERENT"
                bad += 1
            print(f"  {level_name(no) + f' ({no})':32} {g:6} {t:6} {note}")
        if here in N.MemNavigator.TOMB_AREAS:
            t = N.find_true_tomb(maps)
            print("  true tomb:", level_name(t) if t else
                  "not visible from here yet")
        print("all links match" if not bad else f"{bad} link(s) differ")
        return 0 if not bad else 3
    finally:
        h.close()


if __name__ == "__main__":
    sys.exit(main())
