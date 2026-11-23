"""
Import a D2_Agent pickit profile (a folder with Pickup.json and/or
AdvancedItemSettings.json) so the bot can use it for ground loot.

    python tools/import_d2agent_pickit.py "<folder>" [name]

The two files are copied to pickit/d2agent/<name>/ (and to dist/pickit/...
when the built exe is there), then loaded once to print what the bot will
and will not use. Choose it with the setting pickit.d2agent_profile = <name>
(Pickit tab). Only the JSON files are read; nothing else in the D2_Agent
folder is touched.
"""

from __future__ import annotations

import json
import os
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

FILES = ("Pickup.json", "AdvancedItemSettings.json")


def import_profile(src: str, name: str, root: str = ROOT) -> list:
    found = [f for f in FILES if os.path.isfile(os.path.join(src, f))]
    if not found:
        raise SystemExit(f"No Pickup.json or AdvancedItemSettings.json in {src}")
    for f in found:                                    # must be valid JSON
        with open(os.path.join(src, f), "r", encoding="utf-8-sig") as fh:
            json.load(fh)
    targets = [os.path.join(root, "pickit", "d2agent", name)]
    if os.path.isdir(os.path.join(root, "dist")):
        targets.append(os.path.join(root, "dist", "pickit", "d2agent", name))
    for t in targets:
        os.makedirs(t, exist_ok=True)
        for f in found:
            shutil.copyfile(os.path.join(src, f), os.path.join(t, f))
    return targets


def main(argv: list) -> int:
    if not argv:
        print(__doc__)
        return 1
    src = argv[0]
    name = argv[1] if len(argv) > 1 else os.path.basename(os.path.normpath(src))
    targets = import_profile(src, name)
    from bot.pickit_d2agent import D2AgentPickit
    pk = D2AgentPickit.load(targets[0])
    print(f"Imported '{name}' to " + " and ".join(targets))
    print(f"  {len(pk.codes)} rune/gem/misc codes, "
          f"{sum(len(v) for v in pk.bases.values())} bases, "
          f"{len(pk.named)} uniques/sets by name")
    for line in pk.report.lines():
        print("  " + line)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
