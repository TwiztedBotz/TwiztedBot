"""
Read-only discovery of game state that is still read from the screen today
(open panels, NPC menus, ESC menu, loading), by diffing D2R.exe's writable
static data while a panel is toggled. Plan: docs/CAMPAIGN_PLAN.md, Phase 1.

    python tools/discover_state.py snap <label>          # e.g. none1, inv1
    python tools/discover_state.py find <name> <on,...> <off,...>
    python tools/discover_state.py watch <rva> [<rva> ...]
    python tools/discover_state.py player                 # quests/waypoints

`find` reports bytes that hold ONE value in every "on" snapshot and a
DIFFERENT single value in every "off" snapshot. Take at least three of each,
alternating, so a byte that merely drifts (timers, counters) is ruled out.

Snapshots go to the folder in $D2R_DISCOVER_DIR (default ./diagnostics/
discover). Nothing is ever written to the game: the process is opened with
read access only.
"""

from __future__ import annotations

import json
import os
import struct
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bot.memory.process import attach_to_game          # noqa: E402

OUT = os.environ.get("D2R_DISCOVER_DIR",
                     os.path.join("diagnostics", "discover"))


def _attach():
    # D2R keeps Battle.net sockets open even offline, so the connection
    # check cannot tell; the profile's memory_offline_confirmed is the
    # user's word that the character is offline.
    h = attach_to_game(require_offline=False)
    return h, h.main_module


def _module_regions(h, m):
    return [r for r in h.regions(writable_only=True)
            if m.base <= r.base < m.base + m.size]


def snap(label: str) -> str:
    h, m = _attach()
    os.makedirs(OUT, exist_ok=True)
    index, chunks, pos = [], [], 0
    for r in _module_regions(h, m):
        data = h.read_or_none(r.base, r.size)
        if data is None:
            continue
        index.append({"rva": r.base - m.base, "size": len(data), "pos": pos})
        chunks.append(data)
        pos += len(data)
    with open(os.path.join(OUT, f"{label}.bin"), "wb") as fh:
        fh.write(b"".join(chunks))
    with open(os.path.join(OUT, f"{label}.json"), "w") as fh:
        json.dump({"label": label, "time": time.time(), "regions": index,
                   "module_size": m.size}, fh)
    h.close()
    return f"{label}: {pos // 1024} KB in {len(index)} regions"


def _load(label: str):
    with open(os.path.join(OUT, f"{label}.json")) as fh:
        meta = json.load(fh)
    with open(os.path.join(OUT, f"{label}.bin"), "rb") as fh:
        data = fh.read()
    by_rva = {}
    for reg in meta["regions"]:
        by_rva[reg["rva"]] = data[reg["pos"]:reg["pos"] + reg["size"]]
    return by_rva


def find(name: str, on: list, off: list, limit: int = 40) -> list:
    """Bytes constant within `on`, constant within `off`, and different
    between the two. Returns [(rva, on_value, off_value)]."""
    import numpy as np
    ons = [_load(x) for x in on]
    offs = [_load(x) for x in off]
    common = set(ons[0])
    for s in ons[1:] + offs:
        common &= set(s)
    hits = []
    for rva in sorted(common):
        size = min(len(s[rva]) for s in ons + offs)
        a = np.stack([np.frombuffer(s[rva][:size], np.uint8) for s in ons])
        b = np.stack([np.frombuffer(s[rva][:size], np.uint8) for s in offs])
        same_on = (a == a[0]).all(axis=0)
        same_off = (b == b[0]).all(axis=0)
        mask = same_on & same_off & (a[0] != b[0])
        for i in np.nonzero(mask)[0]:
            hits.append((rva + int(i), int(a[0][i]), int(b[0][i])))
    # Flags first: 0/1 bytes are the likeliest panel switches.
    hits.sort(key=lambda t: (not ({t[1], t[2]} <= {0, 1}), t[0]))
    print(f"{name}: {len(hits)} candidate byte(s)")
    for rva, va, vb in hits[:limit]:
        print(f"  D2R.exe+0x{rva:X}  on={va}  off={vb}")
    return hits


def watch(rvas: list, seconds: float = 20.0) -> None:
    h, m = _attach()
    end = time.monotonic() + seconds
    last = None
    while time.monotonic() < end:
        vals = tuple(h.u8(m.base + r) for r in rvas)
        if vals != last:
            print(time.strftime("%H:%M:%S"),
                  "  ".join(f"+0x{r:X}={v}" for r, v in zip(rvas, vals)))
            last = vals
        time.sleep(0.05)
    h.close()


# ---- quest log and waypoints (PlayerData, verified 2026-11-22) ----------
PD_QUESTS = 0x40        # 3 x ptr (normal, nightmare, hell) -> BitBuffer
PD_WAYPOINTS = 0x58     # 3 x ptr -> {u8 2, u8 1, u8 flags[5] ...}


def player() -> None:
    from bot.memory.d2r import D2RReader, U_DATA
    h, m = _attach()
    r = D2RReader(h, m.base, 1920, 1080)
    p = r.player()
    if p is None:
        print("no player (not in a game)")
        return
    pd = h.pointer(p.addr + U_DATA)
    print("player", r.player_name(), "level", p.stats.get(12))
    for d, name in enumerate(("normal", "nightmare", "hell")):
        bb = h.pointer(pd + PD_QUESTS + 8 * d)
        buf = h.pointer(bb)
        words = struct.unpack("<48H", h.read(buf, 96))
        wp = h.read(h.pointer(pd + PD_WAYPOINTS + 8 * d), 7)
        bits = int.from_bytes(wp[2:7], "little")
        set_words = " ".join(f"{i}:{w:04x}" for i, w in enumerate(words) if w)
        print(f"{name:9} quests {set_words or '(none)'}")
        print(f"{'':9} waypoints {[i for i in range(39) if bits >> i & 1]}")
    h.close()


def main(argv: list) -> int:
    if not argv:
        print(__doc__)
        return 1
    cmd = argv[0]
    if cmd == "snap":
        print(snap(argv[1]))
    elif cmd == "find":
        find(argv[1], argv[2].split(","), argv[3].split(","))
    elif cmd == "watch":
        watch([int(x, 16) for x in argv[1:]])
    elif cmd == "player":
        player()
    else:
        print(__doc__)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
