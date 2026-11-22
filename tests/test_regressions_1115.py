"""
Regressions from the 2026-11-15 live run, replayed against real data.

1. The game closed: the loot sweep held Alt, then pressed the teleport hotkey
   F4 through cast_at, which bypassed modifier suspension -> Alt+F4.
2. The loot sweep read "Gheed" (NPC name on the corner minimap) as a unique
   item 743px away -- that is what sent it teleporting in the first place.
3. Char-level calibration never showed what the user pointed at: the cv2
   picker opened behind fullscreen D2R and the preview used the stored box
   with a full-range mask (924/924 lit, every time).
4. The remote channel must answer, refuse unknown commands, and never run
   anything that is not on its list.
"""

import json
import os
import shutil
import sys
import tempfile
import time

import cv2
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from bot import input_controller as ic          # noqa: E402
from bot.config import BotConfig, ROI           # noqa: E402

FAILS = []
REAL_FRAME = os.path.join(HERE, "data", "2026-11-15_minimap_gheed.png")


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if detail else ""))
    if not cond:
        FAILS.append(name)


# ----------------------------------------------------------------------
# 1. Alt+F4
# ----------------------------------------------------------------------

class FakeDI:
    """Records the OS-level key state the way Windows would see it."""
    def __init__(self):
        self.events = []
        self.down = set()
        self.window_commands = []

    def keyDown(self, k):
        self.events.append(("down", k)); self.down.add(k)

    def keyUp(self, k):
        self.events.append(("up", k)); self.down.discard(k)

    def press(self, k):
        if "alt" in self.down and k.lower() in ("f4", "esc", "tab", "space"):
            self.window_commands.append("alt+" + k)
        self.events.append(("press", k))

    def moveTo(self, *a, **k): self.events.append(("move", a))
    def click(self, *a, **k): self.events.append(("click", k.get("button")))
    def mouseUp(self, *a, **k): pass


def make_ctrl():
    cfg = BotConfig()
    cfg.dry_run = False
    fake = FakeDI()
    ic.pydirectinput = fake
    ic._HAS_INPUT = True
    ic.physically_down = lambda m: m in fake.down
    ctrl = ic.InputController(cfg)
    return ctrl, fake, cfg


ctrl, fake, cfg = make_ctrl()
ctrl.hold_key("alt")
ctrl.cast_at("f4", 800, 400, settle=0)
check("cast_at(F4) while the loot sweep holds Alt sends NO Alt+F4",
      fake.window_commands == [], str(fake.window_commands))
check("...and still casts (F4 pressed, right click sent)",
      ("press", "f4") in fake.events and ("click", "right") in fake.events)
check("...and puts Alt back down for the sweep", "alt" in fake.down)

ctrl, fake, cfg = make_ctrl()
ctrl.hold_key("alt")
ctrl.press_key("f4")
check("press_key(F4) while holding Alt sends NO Alt+F4",
      fake.window_commands == [], str(fake.window_commands))

ctrl, fake, cfg = make_ctrl()
fake.down.add("alt")          # Alt down at OS level, NOT held by the bot
ctrl.cast_at("f4", 800, 400, settle=0)
check("Alt down outside the bot's bookkeeping is lifted before F4",
      fake.window_commands == [], str(fake.window_commands))

ctrl, fake, cfg = make_ctrl()
ic.physically_down = lambda m: m == "alt"     # user's finger is on Alt
ctrl.cast_at("f4", 800, 400, settle=0)
check("F4 is REFUSED while Alt is physically held",
      ("press", "f4") not in fake.events)
check("...and the refused cast does not click", ("click", "right") not in fake.events)

ctrl, fake, cfg = make_ctrl()
ctrl.hold_key("alt")
ctrl.emergency_save_and_exit(verify=lambda: True, attempts=1,
                             menu_visible=lambda: False)
check("chicken ESC never goes out as Alt+Esc", fake.window_commands == [],
      str(fake.window_commands))

ctrl, fake, cfg = make_ctrl()
ctrl.hold_key("alt")
ctrl.press_key("1")
check("potion key during the sweep is a plain '1' (Alt lifted)",
      fake.events[-3:] == [("up", "alt"), ("press", "1"), ("down", "alt")],
      str(fake.events[-3:]))

# ----------------------------------------------------------------------
# 2. Minimap text is not loot (replayed on the real frame)
# ----------------------------------------------------------------------

from bot.pickit import PickitEngine            # noqa: E402

if os.path.exists(REAL_FRAME):
    img = cv2.imread(REAL_FRAME)

    class Cap:
        def grab(self, r):
            return img[r.top:r.top + r.height, r.left:r.left + r.width].copy()

    pcfg = BotConfig()
    pcfg.apply_resolution(1920, 1080)
    pk = PickitEngine(pcfg, object(), Cap(), rules_path="/nonexistent.nip")
    raw = pk.detect_items()
    check("real frame: old logic sees a UNIQUE label on the minimap",
          any(i.quality == "UNIQUE_GOLD" and i.x < 400 and i.y < 200
              for i in raw), str([(i.quality, i.x, i.y) for i in raw]))
    fixed = pk.detect_items(baseline=Cap().grab(pcfg.viewport))
    check("real frame: 'Gheed' rejected because it is there without Alt",
          not any(i.x < 400 and i.y < 200 for i in fixed),
          str([(i.quality, i.x, i.y) for i in fixed]))

    # A genuine label: appears only in the Alt frame.
    alt = img.copy()
    cv2.putText(alt, "Shako", (1100, 520), cv2.FONT_HERSHEY_SIMPLEX, 0.6,
                (60, 185, 205), 2, cv2.LINE_AA)   # gold-ish BGR

    class CapAlt(Cap):
        def grab(self, r):
            return alt[r.top:r.top + r.height, r.left:r.left + r.width].copy()

    pk2 = PickitEngine(pcfg, object(), CapAlt(), rules_path="/nonexistent.nip")
    with_label = pk2.detect_items(baseline=Cap().grab(pcfg.viewport))
    check("a label that only exists with Alt held is still picked",
          any(abs(i.x - 1130) < 60 and abs(i.y - 515) < 20
              for i in with_label),
          str([(i.quality, i.x, i.y) for i in with_label]))

    # Toggle-mode labels (his game: one Alt tap = on, next tap = off).
    class ToggleGame:
        def __init__(self, on):
            self.on = on
            self.taps = 0

    class ToggleInput:
        def __init__(self, game):
            self.game = game
        def press_key(self, k, with_shift=False):
            self.game.on = not self.game.on
            self.game.taps += 1
        def hold_key(self, k):
            raise AssertionError("toggle mode must never HOLD Alt")
        def release_key(self, k):
            raise AssertionError("toggle mode must never hold Alt")
        def yield_if_priority(self):
            return False
        def click(self, *a, **k):
            pass
        def cast_at(self, *a, **k):
            pass

    class ToggleCap:
        def __init__(self, game):
            self.game = game
        def grab(self, r):
            src = alt if self.game.on else img
            return src[r.top:r.top + r.height, r.left:r.left + r.width].copy()

    # The user plays with labels toggled ON and wants them left on.
    for start_on in (False, True):
        g = ToggleGame(start_on)
        tcfg0 = BotConfig(); tcfg0.apply_resolution(1920, 1080)
        tcfg0.pickit.show_items_mode = "toggle"
        pkx = PickitEngine(tcfg0, ToggleInput(g), ToggleCap(g),
                           rules_path="/nonexistent.nip")
        pkx.inventory_full = lambda: False
        _ts, time.sleep = time.sleep, (lambda s: None)
        try:
            pkx.sweep()
        finally:
            time.sleep = _ts
        check(f"toggle mode: labels {'ON' if start_on else 'off'} before a "
              f"sweep are {'ON' if start_on else 'off'} after it",
              g.on == start_on, f"on={g.on} taps={g.taps}")

    tcfg = BotConfig(); tcfg.apply_resolution(1920, 1080)
    tcfg.pickit.show_items_mode = "toggle"
    for start_on in (False, True):
        g = ToggleGame(start_on)
        pk3 = PickitEngine(tcfg, ToggleInput(g), ToggleCap(g),
                           rules_path="/nonexistent.nip")
        base = pk3._reveal()
        items = pk3.detect_items(baseline=base)
        check(f"toggle mode, labels initially {'ON' if start_on else 'off'}: "
              "ends with labels on and finds the item",
              g.on and any(abs(i.x - 1130) < 60 for i in items),
              f"on={g.on} taps={g.taps} items={[(i.x, i.y) for i in items]}")
        check(f"toggle mode ({'ON' if start_on else 'off'} start): "
              "Gheed still ignored",
              not any(i.x < 400 and i.y < 200 for i in items))
else:
    check("real frame present for replay", False, REAL_FRAME)

# The bot's own Fire Bolt glow was read as a rune label (02:50).
if os.path.exists(REAL_FRAME):
    glow = img.copy()
    cv2.circle(glow, (1195, 380), 22, (40, 150, 255), -1)      # solid orange
    class CapGlow(Cap):
        def grab(self, r):
            return glow[r.top:r.top + r.height, r.left:r.left + r.width].copy()
    pk5 = PickitEngine(pcfg, object(), CapGlow(), rules_path="/nonexistent.nip")
    blob_items = pk5.detect_items(baseline=Cap().grab(pcfg.viewport))
    check("a round spell glow is not an item label",
          not any(abs(i.x - 1195) < 40 and abs(i.y - 380) < 40
                  for i in blob_items),
          str([(i.quality, i.x, i.y) for i in blob_items]))

# Real frame from the first fight: Fire Bolt in flight + casting glow at the
# feet were both read as RUNE labels. Neither has a dark label box.
FB = os.path.join(HERE, "data", "2026-11-15_firebolt_inflight.png")
BOLTS = os.path.join(HERE, "data", "2026-11-15_bolts_label_1456.jpg")
if os.path.exists(FB) and os.path.exists(BOLTS):
    fb_img = cv2.imread(FB)

    class CapFB:
        def grab(self, r):
            return fb_img[r.top:r.top + r.height, r.left:r.left + r.width].copy()

    fcfg = BotConfig(); fcfg.apply_resolution(1920, 1080)
    pk6 = PickitEngine(fcfg, object(), CapFB(), rules_path="/nonexistent.nip")
    runes = [(i.x, i.y) for i in pk6.detect_items() if i.quality == "RUNE_ORANGE"]
    check("real frame: in-flight Fire Bolt and casting glow are not runes",
          runes == [], str(runes))
    rec = cv2.imread(BOLTS)
    ring = PickitEngine.ring_dark_fraction(
        cv2.cvtColor(rec, cv2.COLOR_BGR2HSV), 1132, 328, 53, 12)
    check("a real ground label ('Bolts', your recording) passes the dark-box "
          "test", ring >= fcfg.pickit.label_ring_dark_min, f"{ring:.2f}")
else:
    check("fight-1 frames present", False)

from bot.vision import blank_regions, hud_exclusions   # noqa: E402
hcfg = BotConfig(); hcfg.apply_resolution(1920, 1080)
frame = np.full((hcfg.viewport.height, hcfg.viewport.width, 3), 200, np.uint8)
blank_regions(frame, hcfg.viewport, hud_exclusions(hcfg))
tr = frame[0:20, frame.shape[1] - 20:]
check("area-name / clock corner is blanked out of detection",
      int(tr.max()) == 0)
check("the middle of the play area is untouched",
      int(frame[frame.shape[0] // 2, frame.shape[1] // 2].min()) == 200)

# ----------------------------------------------------------------------
# 3. F9-corner calibration
# ----------------------------------------------------------------------

from bot import fsm as fsm_mod                  # noqa: E402
from bot.calibrate_flow import roi_from_corners # noqa: E402

check("corners in either order make the same box",
      roi_from_corners((300, 200), (100, 50), 1920, 1080)
      == roi_from_corners((100, 50), (300, 200), 1920, 1080)
      == ROI(50, 100, 200, 150))
check("a click-click on one spot is rejected",
      roi_from_corners((100, 100), (101, 102), 1920, 1080) is None)

tmp = tempfile.mkdtemp()
os.chdir(tmp)
os.makedirs("profiles", exist_ok=True)
engine = fsm_mod.BotEngine()
screen = np.zeros((1080, 1920, 3), np.uint8)
screen[216:237, 211:255] = (255, 255, 255)       # old default box: white
screen[300:330, 500:560] = (40, 40, 200)         # where the user points


class ScreenCap:
    def grab(self, r):
        return screen[r.top:r.top + r.height, r.left:r.left + r.width].copy()


engine.capture = ScreenCap()
import bot.diagnostics as diag                    # noqa: E402
diag.app_dir = lambda: tmp
cursor = [(0, 0)]
fsm_mod._cursor_position = lambda: cursor[0]

engine.arm_corner_capture("char_level_roi", "roi")
cursor[0] = (500, 300); engine.probe_cursor()
check("first F9 records a corner and keeps the job armed",
      engine.corner_job is not None and len(engine.corner_job["points"]) == 1)
cursor[0] = (560, 330); info = engine.probe_cursor()
check("second F9 sets the region to WHERE THE USER POINTED",
      engine.cfg.char_level_roi == ROI(300, 500, 60, 30),
      str(engine.cfg.char_level_roi))
check("region is pinned (survives a resolution change)",
      "char_level_roi" in engine.cfg.calibrated_regions)
check("profile saved to disk immediately",
      os.path.exists(engine.profile_path))
check("preview PNG written for the GUI and for Claude",
      os.path.exists(info["path"]), str(info.get("path")))
prev = cv2.imread(info["path"])
check("preview shows the picked area (red), not the old default (white)",
      prev is not None and prev[-40:, :, 2].max() > 150
      and prev[-40:, :, 0].max() < 120, "")
got = engine.calibration_results.get_nowait()
check("GUI is told to open the preview window", got["path"] == info["path"])
check("F9 goes back to probing after the pick", engine.corner_job is None)

engine.arm_corner_capture("hp_globe", "preview")
cursor[0] = (5, 5); info2 = engine.probe_cursor()
check("hp_globe preview reports a real mask percentage (not the 100% "
      "full-range default)", "lit_pct" in info2 and info2["lit_pct"] < 100.0,
      str(info2.get("lit_pct")))

engine.arm_corner_capture("exits/test_tpl", "template")
cursor[0] = (500, 300); engine.probe_cursor()
cursor[0] = (560, 330); engine.probe_cursor()
check("template capture writes templates/<name>.png",
      os.path.exists(os.path.join(engine.cfg.template_dir,
                                  "exits", "test_tpl.png")))

# ----------------------------------------------------------------------
# 4. Remote channel
# ----------------------------------------------------------------------

from bot.remote import RemoteChannel              # noqa: E402

root = os.path.join(tmp, "remote")
ch = RemoteChannel(engine, root, poll_sec=0.05)
ch.start()


def ask(cmd, args=None, rid=None, timeout=5.0):
    rid = rid or f"t{int(time.time() * 1000)}_{cmd}"
    with open(os.path.join(root, "inbox", rid + ".json"), "w") as fh:
        json.dump({"id": rid, "cmd": cmd, "args": args or {}}, fh)
    out = os.path.join(root, "outbox", rid + ".json")
    end = time.time() + timeout
    while time.time() < end:
        if os.path.exists(out):
            with open(out) as fh:
                return json.load(fh)
        time.sleep(0.05)
    return None


r = ask("ping")
check("remote: ping answers", r is not None and r["ok"] and r["pong"])
time.sleep(2.2)
check("remote: heartbeat file is written",
      os.path.exists(os.path.join(root, "heartbeat.json")))
r = ask("status")
check("remote: status reports state and calibrated regions",
      r and r["ok"] and r["state"] == "IDLE"
      and "char_level_roi" in r["calibrated_regions"], str(r)[:200])
r = ask("screenshot")
check("remote: screenshot written", r and r["ok"] and os.path.exists(r["image"]))
r = ask("config_get", {"path": "survival.chicken_hp_pct"})
check("remote: config_get reads a value", r and r["ok"] and r["value"] == 28,
      str(r)[:200])
r = ask("config_get", {"path": "__class__.__init__"})
check("remote: private attributes refused", r and not r["ok"])
r = ask("start")
check("remote: 'start' is NOT a command (no gameplay over the channel)",
      r and not r["ok"] and "unknown command" in r["error"])
r = ask("exec", {"code": "import os"})
check("remote: arbitrary code refused", r and not r["ok"])
r = ask("mem_read", {"addr": "0x1000", "size": 16})
check("remote: memory commands need an explicit attach first",
      r and not r["ok"] and "mem_attach" in r["error"], str(r)[:300])
check("remote: processed requests leave the inbox",
      not [n for n in os.listdir(os.path.join(root, "inbox"))
           if n.endswith(".json")])
ch.stop()

# Memory commands against a fake that SUBCLASSES the real ProcessHandle, so
# properties stay properties. (The first fake defined `alive` and
# `main_module` as methods; tests passed and every memory command failed on
# the real handle with "'bool' object is not callable".)
import struct                                     # noqa: E402
from bot.memory.process import (MemoryReadError, Module, ProcessHandle,  # noqa: E402
                                Region)

MB, HB = 0x140000000, 0x20000000


class FakeProc(ProcessHandle):
    def __init__(self):                    # no OpenProcess
        self.pid, self.name, self._handle = 1, "D2R.exe", 1
        self._modules = {"d2r.exe": Module("D2R.exe", MB, 0x4000, "")}
        self.mod = bytearray(0x4000)
        self.heap = bytearray(0x10000)
        self.mod[0x1230:0x1238] = bytes.fromhex("488B0D11223344C3")
        struct.pack_into("<Q", self.mod, 0x2000, HB + 0x100)   # static ptr
        struct.pack_into("<Q", self.heap, 0x100 + 0x18, HB + 0x800)
        struct.pack_into("<I", self.heap, 0x800 + 0x40, 1337)   # "life"

    def read(self, a, n):
        for base, buf in ((MB, self.mod), (HB, self.heap)):
            if base <= a < base + len(buf):
                return bytes(buf[a - base:a - base + n])
        raise MemoryReadError("unmapped")

    def regions(self, writable_only=True):
        r = [Region(HB, len(self.heap), 4, 0x20000)]
        return r if writable_only else [Region(MB, len(self.mod), 2, 0)] + r

    def modules(self, refresh=False):
        return self._modules


check("fake handle keeps the real property semantics",
      isinstance(type(FakeProc()).__dict__.get("alive",
                 ProcessHandle.__dict__["alive"]), property)
      and FakeProc().alive is True
      and FakeProc().main_module.base == MB)

ch2 = RemoteChannel(engine, os.path.join(tmp, "remote2"), poll_sec=0.05)
ch2._mem = FakeProc()
r = ch2.c_mem_find_value({"value": 1337, "width": 4}, "x")
check("mem_find_value finds the planted value",
      r["hits"] == [hex(HB + 0x840)], str(r))
r = ch2.c_mem_chain({"base": "0x2000", "module_relative": True,
                     "offsets": ["0x18", "0x40"]}, "x")
check("mem_chain walks static -> struct -> field",
      r["result"] == hex(HB + 0x840), str(r))
r = ch2.c_mem_pattern({"pattern": "48 8B 0D ?? ?? ?? ?? C3"}, "x")
check("mem_pattern finds a wildcard signature in the module",
      r["hits"] and r["hits"][0]["rva"] == "0x1230", str(r))
r = ch2.c_mem_find_pointer_to({"addr": hex(HB + 0x800), "span": "0x100"}, "x")
check("mem_find_pointer_to finds who points into a struct",
      hex(HB + 0x118) in r["hits"], str(r))
r = ch2.c_mem_read({"addr": hex(HB + 0x840), "size": 8, "view": "u32"}, "x")
check("mem_read returns hex and a typed view", r["u32"][0] == hex(1337),
      str(r))

# A tiny unit hash table: 4 buckets, bucket 1 -> unitA -> unitB (next @0x150)
fp = ch2._mem
TBL, UA, UB = 0x3000, HB + 0x2000, HB + 0x3000
struct.pack_into("<4Q", fp.mod, TBL, 0, UA, 0, 0)
struct.pack_into("<II", fp.heap, 0x2000, 0, 1)        # type 0, class 1
struct.pack_into("<Q", fp.heap, 0x2000 + 0x150, UB)
struct.pack_into("<II", fp.heap, 0x3000, 1, 5)        # type 1, class 5
fp.heap[0x3010:0x3018] = b"Testsorc"
r = ch2.c_mem_hash_walk({"table": hex(TBL), "module_relative": True,
                         "buckets": 4, "next_offset": "0x150",
                         "fields": {"type": [0, "u32"], "cls": [4, "u32"]}},
                        "x")
check("mem_hash_walk follows bucket heads and next pointers",
      [(n["type"], n["cls"]) for n in r["nodes"]] == [(0, 1), (1, 5)],
      str(r))
r = ch2.c_mem_fields({"addr": hex(UB), "fields": {"name": [0x10, "str16"],
                                                  "type": [0, "u32"]}}, "x")
check("mem_fields reads typed fields and strings",
      r["fields"] == {"name": "Testsorc", "type": 1}, str(r))
r = ch2.c_mem_scan_bytes({"pattern": "54 65 73 74 73 6F ?? 63"}, "x")
check("mem_scan_bytes finds a wildcard pattern in writable memory",
      r["hits"] == [hex(HB + 0x3010)], str(r))
ch2.c_mem_snapshot({"addr": hex(HB + 0x800), "size": 0x80, "name": "u"},
                   "x")
struct.pack_into("<I", fp.heap, 0x840, 1300)
r = ch2.c_mem_diff({"name": "u"}, "x")
check("mem_diff reports the changed word",
      r["changes"] == [{"off": "0x40", "before": 1337, "after": 1300}],
      str(r))


# ----------------------------------------------------------------------
# 5. Skill tree / stat buttons, measured from the user's own recording
# ----------------------------------------------------------------------
from bot.progression import SORC_SKILLS, UICoords   # noqa: E402

# Icon centres read off the recording (1456x819 frames), per skill.
SEEN_1456 = {
    "fire_bolt": (1200, 160), "warmth": (1315, 160), "inferno": (1085, 238),
    "blaze": (1085, 315), "fire_ball": (1200, 315), "fire_wall": (1085, 393),
    "enchant": (1315, 393), "meteor": (1200, 472), "fire_mastery": (1200, 550),
    "hydra": (1315, 550),
    "ice_bolt": (1200, 160), "frozen_armor": (1315, 160),
    "frost_nova": (1085, 238), "ice_blast": (1200, 238),
    "shiver_armor": (1315, 315), "glacial_spike": (1200, 393),
    "blizzard": (1085, 472), "chilling_armor": (1315, 472),
    "frozen_orb": (1085, 550), "cold_mastery": (1200, 550),
    "charged_bolt": (1200, 160), "static_field": (1085, 238),
    "telekinesis": (1315, 238), "nova": (1085, 315), "lightning": (1200, 315),
}
ui = UICoords()
k = 1456 / 1920
bad = []
for skill, (ex, ey) in SEEN_1456.items():
    x, y = ui.skill_plus_xy(SORC_SKILLS[skill])
    if abs(x * k - ex) > 6 or abs(y * k - ey) > 6:
        bad.append((skill, (round(x * k), round(y * k)), (ex, ey)))
check("every skill click lands on its icon in the user's skill tree",
      not bad, str(bad))
check("stat '+' buttons are at the measured spots",
      ui.stat_plus["strength"] == (277, 244)
      and ui.stat_plus["energy"] == (277, 634))
tdir = tempfile.mkdtemp()
old_ui = os.path.join(tdir, "ui.json")
with open(old_ui, "w") as fh:
    json.dump({"tree_tabs": [[1363, 905], [1480, 905], [1597, 905]]}, fh)
check("a ui.json saved with the old wrong layout is ignored",
      UICoords.load(old_ui).tree_tabs[0] == (1411, 123))
shutil.rmtree(tdir, ignore_errors=True)

os.chdir(HERE)
shutil.rmtree(tmp, ignore_errors=True)

print()
print(f"{'ALL PASS' if not FAILS else str(len(FAILS)) + ' FAILED'}")
sys.exit(1 if FAILS else 0)
