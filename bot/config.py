"""
Configuration for the D2R automation framework.

Every screen coordinate, HSV range and hotkey lives here.  Values are the
documented defaults for 1920x1080 windowed/borderless; ALL of them should be
confirmed with the in-GUI Calibration tab before a real run, because D2R's
HUD shifts with UI scale and aspect ratio.

Config is JSON-serialisable so the GUI can round-trip it to profiles/*.json.
"""

from __future__ import annotations

import json
import os
import shutil
import time
from dataclasses import dataclass, field, asdict, fields, is_dataclass
from typing import Dict, List, Optional, Tuple

# --------------------------------------------------------------------------
# Region of interest helper.  mss wants {"top","left","width","height"}.
# --------------------------------------------------------------------------


@dataclass
class ROI:
    top: int
    left: int
    width: int
    height: int

    def as_mss(self) -> Dict[str, int]:
        return {"top": self.top, "left": self.left,
                "width": self.width, "height": self.height}

    @property
    def center(self) -> Tuple[int, int]:
        return (self.left + self.width // 2, self.top + self.height // 2)

    def contains(self, x: int, y: int) -> bool:
        return (self.left <= x < self.left + self.width
                and self.top <= y < self.top + self.height)

    def to_screen(self, x: int, y: int) -> Tuple[int, int]:
        """Convert ROI-local pixel coords to absolute screen coords."""
        return (self.left + x, self.top + y)


HSVRange = Tuple[Tuple[int, int, int], Tuple[int, int, int]]


# --------------------------------------------------------------------------
# Timing.  D2 runs game logic at 25 frames/sec.  Cast duration is measured in
# frames and depends on Faster Cast Rate, so we derive sleeps from the FCR
# breakpoint table instead of hardcoding magic numbers that are too short.
# --------------------------------------------------------------------------

# Teleport FCR breakpoints: fcr% -> animation frames
TELEPORT_FCR_FRAMES: List[Tuple[int, int]] = [
    (0, 13), (22, 12), (32, 11), (48, 10), (63, 9), (86, 8), (105, 7), (200, 6),
]

# Generic spell (Blizzard / Orb / Static) breakpoints
SPELL_FCR_FRAMES: List[Tuple[int, int]] = [
    (0, 19), (9, 18), (18, 17), (26, 16), (37, 15), (48, 14),
    (63, 13), (78, 12), (99, 11), (125, 10), (163, 9), (200, 8),
]

# Sorceress, every spell but Lightning / Chain Lightning (Teleport and Fire
# Ball included), and Lightning / Chain Lightning: the standard D2/D2R tables
# (almarsguides, icy-veins, purediablo; bot/memory/d2r.py _SORC_FCR_BPS).
SORC_FCR_FRAMES: List[Tuple[int, int]] = [
    (0, 13), (9, 12), (20, 11), (37, 10), (63, 9), (105, 8), (200, 7),
]
SORC_LIGHTNING_FCR_FRAMES: List[Tuple[int, int]] = [
    (0, 19), (7, 18), (15, 17), (23, 16), (35, 15), (52, 14), (78, 13),
    (117, 12), (194, 11),
]

GAME_FPS = 25.0


def frames_for_fcr(table: List[Tuple[int, int]], fcr: int) -> int:
    frames = table[0][1]
    for breakpoint_fcr, f in table:
        if fcr >= breakpoint_fcr:
            frames = f
    return frames


@dataclass
class TimingConfig:
    """All sleeps derived from real cast frames, with a safety margin."""
    faster_cast_rate: int = 105          # your gear's total FCR
    network_margin_sec: float = 0.05     # input latency + render buffer
    skill_swap_sec: float = 0.07         # hotkey -> right-click settle (>=1 frame)
    menu_animation_sec: float = 0.25     # ESC menu fade-in before clicking
    post_click_sec: float = 0.08

    # Set at run time (BotEngine._sync_cast_timing) from the gear's FCR read
    # from memory, with the class's table: not config fields, not saved.
    def teleport_sec(self) -> float:
        f = getattr(self, "_live_tele_frames", None) or \
            frames_for_fcr(TELEPORT_FCR_FRAMES, self.faster_cast_rate)
        return f / GAME_FPS + self.network_margin_sec

    def spell_sec(self) -> float:
        f = getattr(self, "_live_spell_frames", None) or \
            frames_for_fcr(SPELL_FCR_FRAMES, self.faster_cast_rate)
        return f / GAME_FPS + self.network_margin_sec


# --------------------------------------------------------------------------
# Hotkeys
# --------------------------------------------------------------------------


@dataclass
class Hotkeys:
    # Skill hotkeys.  IMPORTANT: these must be bound to the RIGHT-CLICK
    # skill slot in game, because every cast is "press key then right-click".
    primary_aoe: str = "f1"         # Blizzard / Frozen Orb
    secondary_aoe: str = "f2"       # off-element for immunes (Fire Ball / Nova)
    static_field: str = "f3"
    teleport: str = "f4"
    frozen_armor: str = "f5"
    energy_shield: str = "f6"
    battle_orders: str = "f7"       # on the CTA weapon set
    # cheap one-target spell (Fire Bolt for fire, Ice Bolt for cold): cast
    # instead of the main spell on a lone or nearly dead monster and when
    # mana runs low (2026-12-13: 699 Fire Balls, 214 mana potions). Shares
    # F7 with Battle Orders, which is only used with a CTA.
    single_target: str = "f7"
    battle_command: str = "f8"      # on the CTA weapon set

    weapon_swap: str = "w"          # CTA switch
    show_items: str = "alt"
    inventory: str = "i"
    character_screen: str = "c"
    merc_panel: str = "o"
    skill_tree: str = "t"
    quest_log: str = "q"
    waypoint_menu_close: str = "esc"
    town_portal: str = "f8"         # Book of Town Portal on a skill slot
    # Belt rows 1-4 are the potion columns; these are the same keys as
    # belt.heal_keys etc. and are listed here only for the town routine.
    clear_screen: str = "space"

    # Bot control (global, handled by the `keyboard` library). These keys
    # also reach the game, so they must be keys D2R does not use: F9-F12
    # are Center / Fade (opacity) / Party / Names on the automap, V is the
    # minimap, the numpad is the "say" messages. Insert/Home/End/Pause are
    # unbound in D2R's defaults.
    probe: str = "insert"
    pause: str = "home"
    kill: str = "end"
    kill_alt: str = "pause"
    hand_back: str = "page down"


@dataclass
class BeltConfig:
    """Belt columns.  D2's belt is 4 columns x N rows; one keypress drinks the
    bottom-most potion of that column.

    `column_types` is the authoritative mapping -- one entry per column,
    one of "healing", "mana", "rejuv". The key lists are derived from it so
    the two cannot drift apart, which they do when both are hand-edited.
    """
    column_types: List[str] = field(default_factory=lambda: [
        "healing", "healing", "mana", "rejuv"])
    heal_keys: List[str] = field(default_factory=lambda: ["1", "2"])
    rejuv_keys: List[str] = field(default_factory=lambda: ["4"])
    mana_keys: List[str] = field(default_factory=lambda: ["3"])
    rows_per_column: int = 4

    def sync_keys(self) -> None:
        """Rebuild the key lists from column_types."""
        self.heal_keys, self.mana_keys, self.rejuv_keys = [], [], []
        target = {"healing": self.heal_keys, "mana": self.mana_keys,
                  "rejuv": self.rejuv_keys}
        for index, kind in enumerate(self.column_types):
            bucket = target.get(kind)
            if bucket is not None:
                bucket.append(str(index + 1))


# --------------------------------------------------------------------------
# Survival thresholds
# --------------------------------------------------------------------------


@dataclass
class SurvivalConfig:
    # Defaults raised toward what a mature, well-tuned bot profile actually
    # runs. Drinking at 65% life means the potion lands after the next hit
    # has already come in; 80% keeps a buffer for the gap between the read
    # and the heal taking effect.
    chicken_hp_pct: float = 28.0
    # Town-portal chicken: below this the character reads a town portal and
    # steps through it -- the game, the merc and the way back are kept
    # (user, 2026-11-26: "I kind of want a chicken that uses town portal
    # instead of exit game"). Save & Exit (chicken_hp_pct) stays as the last
    # resort. 0 turns it off. Live: tuning.json "survival.tp_chicken_hp".
    tp_chicken_hp_pct: float = 45.0
    # ... and, first, when mana is this low with no mana potion left in the
    # belt, or the merc has died, while fighting (user, 2026-11-26:
    # "primarily a mana chicken secondly a merc dead chicken and lastly a
    # health chicken"). Live: "survival.tp_chicken_mana".
    tp_chicken_mana_pct: float = 20.0
    rejuv_hp_pct: float = 47.0
    heal_hp_pct: float = 60.0
    mana_pot_pct: float = 40.0
    merc_heal_pct: float = 60.0

    heal_cooldown_sec: float = 3.0
    rejuv_cooldown_sec: float = 0.6
    mana_cooldown_sec: float = 3.5
    merc_cooldown_sec: float = 2.0

    # How many consecutive all-zero globe reads before we treat it as a real
    # emergency rather than a loading screen.  5 reads @ 20ms = 100ms.
    # HP reads zero but mana does not: an occluded or mis-masked orb. Short
    # grace, because this can be a real death.
    zero_read_grace: int = 25          # 0.5s at 50Hz
    # The whole HUD is dark: a loading screen. A waypoint transition is over
    # two seconds, so this has to outlast one or every zone change chickens.
    zero_read_grace_loading: int = 200  # 4s at 50Hz
    # Chicken verification
    chicken_verify_attempts: int = 3
    sample_hz: float = 50.0


# --------------------------------------------------------------------------
# Combat
# --------------------------------------------------------------------------


@dataclass
class CombatConfig:
    danger_kite_radius_px: int = 220
    safe_cast_distance_px: int = 350
    static_field_radius_px: int = 260
    cluster_merge_radius_px: int = 110
    min_blob_area: int = 80
    max_blob_area: int = 12000

    # Hard ceiling on a single COMBAT_ENGAGE phase.  Without this, an immune
    # pack the bot cannot kill traps the FSM in combat forever.
    engage_timeout_sec: float = 45.0
    clear_confirm_ticks: int = 3
    # Radii in WORLD units, used when targets come from memory rather than
    # pixels. Pixel radii above stay for the vision path.
    kill_radius_world: float = 40.0
    loot_radius_world: float = 60.0

    # Buff durations in seconds, per buff.  Frozen Armor is 120s + 10s/level;
    # these are conservative so we refresh early rather than fight unbuffed.
    frozen_armor_duration_sec: float = 130.0
    energy_shield_duration_sec: float = 170.0
    battle_orders_duration_sec: float = 160.0
    use_energy_shield: bool = False
    use_cta: bool = False

    # Static Field is cast on a fixed cadence, not randomly, so runs are
    # reproducible.  Set to 0 to disable.
    static_field_every_n_casts: int = 3

    # Out of mana: at low levels a character melees with a weapon until the
    # orb refills (the user's standard play). The cost is learned from how
    # much mana each cast actually takes; this is the floor.
    melee_when_oom: bool = True
    melee_when_oom_max_level: int = 15
    min_cast_mana: int = 3
    # Leave melee once mana covers this many casts.
    resume_casting_casts: int = 3
    teleport_kite_min_mana: int = 45
    teleport_kite_close_px: int = 115


# --------------------------------------------------------------------------
# Navigation
# --------------------------------------------------------------------------


@dataclass
class NavConfig:
    grid_w: int = 80
    grid_h: int = 60
    # False = D2R's corner "Mini Map" (Options -> Automap -> Automap Size),
    # a fixed box in a top corner; this is the default because it is a
    # stable rectangle the grid extractor can rely on.
    # True  = the full-screen Tab overlay, drawn in world space across the
    # playfield. That mode needs no scale factor (a wall line at screen
    # (x, y) is a wall there) but it has to separate map lines from
    # torchlight in the same hue range, which is unreliable.
    automap_overlay: bool = False
    # Automap lines are a warm orange. Measured from a live capture; expect
    # to tune it, because torchlight and fire land in the same hue range and
    # will produce phantom walls until you narrow it.
    hsv_automap_wall: HSVRange = ((12, 60, 95), (34, 255, 255))
    # Minimap wall extraction (corner-minimap mode only)
    wall_luma_threshold: int = 115
    wall_dilate_px: int = 3
    wall_cell_threshold: int = 30
    # Grid cell -> screen pixel projection, anchored on the player
    scale_x: float = 18.0
    scale_y: float = 14.0
    max_hop_cells: int = 18
    # World-unit -> screen-pixel scale for the 2:1 isometric projection D2
    # uses, needed to place a monster read from memory onto the screen.
    # Calibrate with tools/diagnose.py once Tier B offsets exist.
    world_scale_x: float = 16.0
    world_scale_y: float = 8.0
    stuck_frames_before_recovery: int = 3
    stuck_diff_threshold: float = 2.5
    max_nav_steps: int = 40
    wp_prefer_dist: float = 85.0
    teleport_min_level: int = 24
    teleport_min_max_mana: int = 150
    teleport_min_mana_pct: float = 60.0
    teleport_min_dist: float = 14.0


# --------------------------------------------------------------------------
# Pickit
# --------------------------------------------------------------------------


@dataclass
class YoloConfig:
    """Settings for a trained detector.

    The weights must expose classes in the order (monster, loot_label,
    npc_or_portal). The NPC class is not optional decoration -- it is what
    stops the bot attacking Charsi, and the loader refuses weights whose
    class order does not match rather than guessing.
    """
    weights_path: str = "d2_yolo.pt"
    monster_conf: float = 0.45
    loot_conf: float = 0.60
    npc_conf: float = 0.50
    # A monster box this close to a confident NPC box is suppressed.
    npc_veto_radius_px: int = 70
    device: str = ""          # "", "cpu", "0" ...


@dataclass
class TownConfig:
    """Town routine behaviour and the UI geometry it needs."""
    # OFF by default and deliberately so. An independent review found three
    # ways the item-moving code can strand an item on the cursor, after
    # which the next click drops it on the floor: the stash always targets
    # cell (0,0) without an occupancy check, the cursor-held flag is assumed
    # rather than observed, and multi-cell items do not fit "first free 1x1
    # cell". Until those are fixed, nothing here touches your items.
    enable_item_handling: bool = False
    identify_before_stash: bool = True
    repair_when_durability_low: bool = True
    repair_at_durability_pct: int = 50
    keep_gold_amount: int = 100000
    run_timeout_sec: int = 180        # abandon a run that stalls this long
    sell_unwanted: bool = False          # off by default: it can sell keepers
    restock_potions: bool = True
    equip_merc: bool = True
    min_gold_to_shop: int = 2000
    town_portal_key: str = "f8"
    # Number of belt columns to keep topped up
    belt_columns: int = 4


@dataclass
class CubeConfig:
    """The Horadric Cube (bot/cube_recipes.py, bot/memory/d2r_cube.py)."""
    # Horadric Staff and Khalim's Will: the campaign needs both
    quest_recipes: bool = True
    # 3 gems -> 1 of the next grade, in town before the stash trip
    upgrade_gems: bool = True
    gem_top_grade: str = "perfect"   # chipped/flawed/normal/flawless/perfect
    gem_keep: int = 0                # leave this many of each gem alone
    gem_kinds: List[str] = field(default_factory=lambda: [
        "amethyst", "topaz", "sapphire", "emerald", "ruby", "diamond",
        "skull"])
    # 3 runes -> the next, up to this rune number (2..10 = Eld..Thul);
    # 0 = never. Off by default: low runes go into runewords.
    rune_top: int = 0
    # The cube section of the stash's Gems/Materials/Runes tabs at
    # 1920x1080 (scaled for other sizes), measured on the user's
    # screenshots 2026-11-23: x0, y0, cell w, cell h; Transmute button
    grid: List[float] = field(default_factory=lambda: [250.0, 456.0,
                                                       57.0, 57.0])
    transmute: List[float] = field(default_factory=lambda: [335.0, 750.0])


@dataclass
class PickitConfig:
    # A D2_Agent pickit imported with tools/import_d2agent_pickit.py (a name
    # under pickit/d2agent/, e.g. "STRICT"). Empty: the bot's own rules.
    d2agent_profile: str = ""
    max_pickups_per_sweep: int = 8
    pickup_range_px: int = 180
    min_free_inventory_cells: int = 4
    max_attempts_per_item: int = 2
    # How the game's Show Items key behaves (D2R lets you choose):
    #   "hold"   labels show only while Alt is held down
    #   "toggle" one tap turns labels on, the next tap turns them off
    # With "toggle" the bot never holds Alt at all.
    show_items_mode: str = "hold"
    # A ground label is text: wide and stroke-filled. A spell glow or torch
    # flame is a round solid blob (the bot picked up its own Fire Bolt as a
    # "rune" on 2026-11-15).
    label_min_aspect: float = 1.8
    label_max_fill: float = 0.72
    # Ground labels sit on a dark box: the ring just outside the text is
    # ~99% dark on a real label, ~50% around a spell glow on lit ground.
    label_ring_dark_min: float = 0.85
    label_min_height: int = 10
    label_max_height: int = 34
    # Inventory grid is 10 columns x 4 rows in D2R
    inventory_cols: int = 10
    inventory_rows: int = 4
    empty_cell_value_max: int = 60   # V channel below this == empty slot
    # Cells never stashed or sold, as (column, row) zero-indexed. This is
    # where the Horadric Cube, the tomes and the keys live. A column-range
    # rule is not enough: the cube is 2x2 and people keep it wherever it
    # fits, so the reserved set has to be explicit.
    protected_slots: List[List[int]] = field(default_factory=lambda: [
        [9, 0], [9, 1], [9, 2], [9, 3],
        [8, 0], [8, 1], [8, 2], [8, 3],
    ])


# --------------------------------------------------------------------------
# Top-level config
# --------------------------------------------------------------------------


# --------------------------------------------------------------------------
# Measured HUD geometry.
#
# These fractions were measured off a live D2R session rather than guessed,
# which is why the ROI defaults below no longer look like the "obvious"
# bottom-corner positions.  D2R insets the control panel from the screen
# edges, so the orbs are nowhere near the corners.
#
# Storing them as fractions of screen size rather than as pixels means the
# same profile works at 1080p, 1440p and ultrawide: call
# BotConfig.apply_resolution() with the real screen size at startup and every
# region is recomputed.  Anything the fractions get slightly wrong, the GUI's
# region picker fixes exactly.
# --------------------------------------------------------------------------

HUD_FRACTIONS: Dict[str, Tuple[float, float, float, float]] = {
    # name: (left, top, width, height) as fractions of screen width/height
    # Re-measured in true fullscreen. Going fullscreen moved the control
    # panel down by about 5% of screen height versus the windowed capture --
    # enough that the earlier values read partly off the orb.
    "hp_globe":       (0.21500, 0.83800, 0.07200, 0.14800),
    "mana_globe":     (0.72550, 0.84000, 0.07500, 0.14500),
    # The mercenary bar sits under the portrait in the upper left.  It is only
    # drawn when a mercenary is hired, so this reads 0% with no merc.
    "merc_hp":        (0.03000, 0.03500, 0.04600, 0.01000),
    # D2R's Automap Size option switches between a full-screen overlay and a
    # corner "Mini Map" clipped to a fixed box roughly a quarter of the
    # screen, in a top corner (V toggles left/right).  These bounds are the
    # LEFT-corner minimap, measured by watching which edges stayed pinned
    # while the player moved: right and bottom held at 0.509 / 0.460 of the
    # screen while left and top drifted, which is a clipped panel whose
    # content does not fill it.
    "minimap":        (0.00000, 0.00000, 0.51500, 0.47500),
    # If you press V to move the minimap to the right corner, use this
    # instead -- mirror of the above:
    #   "minimap":    (0.48500, 0.00000, 0.51500, 0.47500),
    # Playfield, trimmed to exclude the HUD and the chat area so neither
    # registers as a monster.
    "viewport":       (0.05000, 0.06000, 0.90000, 0.70000),
    "message_area":   (0.36000, 0.64000, 0.42000, 0.11000),
    "inventory_grid": (0.67000, 0.51000, 0.15100, 0.10700),
    "char_level_roi": (0.11000, 0.20000, 0.02300, 0.01900),
    # The four belt columns on the HUD. RE-MEASURED in fullscreen by
    # locating the actual potion sprites: they sit at y 0.966 of screen
    # height, not 0.916. The earlier value came from the windowed capture
    # and was 63px too high at 1080p, so it sampled the skill bar instead
    # of the belt -- which is why a belt holding four potions reported
    # "0 healing, 0 mana, 0 rejuv, 4 empty".
    "belt_roi": (0.56390, 0.94380, 0.12920, 0.05500),
    # Mercenary equipment panel (opens with the character screen)
    "merc_panel": (0.05000, 0.14000, 0.22000, 0.45000),
}

# Where the player's feet render, as a fraction of screen size.  Not the
# geometric centre: the bottom HUD pushes the viewport's optical centre up.
PLAYER_CENTER_FRACTION: Tuple[float, float] = (0.50000, 0.46300)

# Save & Exit button in the ESC menu.
SAVE_EXIT_FRACTION: Tuple[float, float] = (0.50000, 0.43500)


@dataclass
class BotConfig:
    screen_width: int = 1920
    screen_height: int = 1080

    # Player's rendered feet position.  The viewport is vertically offset by
    # the bottom HUD, so this is above true screen center.
    player_center_x: int = 960
    player_center_y: int = 500

    # ---- HUD regions ----
    hp_globe: ROI = field(default_factory=lambda: ROI(875, 125, 90, 145))
    mana_globe: ROI = field(default_factory=lambda: ROI(875, 1705, 90, 145))
    merc_hp: ROI = field(default_factory=lambda: ROI(38, 58, 88, 10))
    minimap: ROI = field(default_factory=lambda: ROI(45, 1550, 320, 240))
    viewport: ROI = field(default_factory=lambda: ROI(50, 100, 1720, 800))
    # Where "Inventory is full" / item messages appear
    message_area: ROI = field(default_factory=lambda: ROI(700, 120, 800, 120))
    # Inventory grid top-left cell origin and cell pitch (calibrate!)
    inventory_grid: ROI = field(default_factory=lambda: ROI(555, 1293, 290, 116))
    # NOTE: this is the belt REGION on screen. The potion-column config is
    # `belt` (BeltConfig) below. These were both named `belt` at one point,
    # and because apply_resolution() writes ROIs by name it silently
    # replaced the BeltConfig with an ROI -- which made the bot unable to
    # start at all, and only on a machine where a monitor size was readable.
    belt_roi: ROI = field(default_factory=lambda: ROI(959, 1088, 219, 62))
    merc_panel: ROI = field(default_factory=lambda: ROI(115, 96, 422, 486))
    # Character level digits on the character screen (calibrate!)
    char_level_roi: ROI = field(default_factory=lambda: ROI(216, 196, 44, 20))

    # Save & Exit button in the ESC menu
    save_exit_x: int = 960
    save_exit_y: int = 470

    # ---- Colour masks ----
    # Red wraps 0/180 in OpenCV's hue space, so HP needs two ranges.
    hsv_hp_red_low: HSVRange = ((0, 110, 80), (10, 255, 255))
    hsv_hp_red_high: HSVRange = ((168, 110, 80), (180, 255, 255))
    hsv_mana_blue: HSVRange = ((100, 110, 70), (135, 255, 255))
    # NOTE: D2R's hireling life bar renders RED, not green.  The original
    # framework looked for green here and therefore never fed the merc.
    hsv_merc_low: HSVRange = ((0, 120, 70), (10, 255, 255))
    hsv_merc_high: HSVRange = ((168, 120, 70), (180, 255, 255))

    loot_hsv: Dict[str, HSVRange] = field(default_factory=lambda: {
        "RUNE_ORANGE":  ((10, 170, 160), (22, 255, 255)),
        "UNIQUE_GOLD":  ((20, 95, 135), (30, 210, 240)),
        "SET_GREEN":    ((50, 150, 130), (75, 255, 255)),
        "RARE_YELLOW":  ((26, 175, 180), (35, 255, 255)),
        "MAGIC_BLUE":   ((105, 140, 160), (125, 255, 255)),
        # Socketed / ethereal bases render as light grey: low saturation,
        # high value.  Hue is meaningless here so the full range is allowed.
        "SOCKET_GREY":  ((0, 0, 165), (180, 38, 245)),
    })

    # Globe pixel counts captured at 100% HP/Mana by the calibration tool.
    # 0 means "not calibrated" and the vision layer falls back to an
    # elliptical-area estimate, which is less accurate.
    hp_globe_full_pixels: int = 0
    mana_globe_full_pixels: int = 0

    # ---- Sub-configs ----
    timing: TimingConfig = field(default_factory=TimingConfig)
    keys: Hotkeys = field(default_factory=Hotkeys)
    belt: BeltConfig = field(default_factory=BeltConfig)
    survival: SurvivalConfig = field(default_factory=SurvivalConfig)
    combat: CombatConfig = field(default_factory=CombatConfig)
    nav: NavConfig = field(default_factory=NavConfig)
    pickit: PickitConfig = field(default_factory=PickitConfig)
    yolo: YoloConfig = field(default_factory=YoloConfig)
    town: TownConfig = field(default_factory=TownConfig)
    cube: CubeConfig = field(default_factory=CubeConfig)

    # ---- Runtime options ----
    dry_run: bool = True   # log intended actions, send NO input.  Default ON.
    remote_channel: bool = True   # remote/inbox troubleshooting (read-only)
    # Memory reading (read-only). D2R keeps Battle.net connections open even
    # in offline play, so the bot cannot tell offline from online by itself:
    # you confirm it. Never set this for an online character.
    # Spend stat/skill points on level-up (memory-verified). Set by the user
    # on 2026-11-15: "Yes, use that plan".
    auto_spend_points: bool = False
    memory_enabled: bool = True
    memory_offline_confirmed: bool = False
    # Reads per second of the vitals loop (life/mana). 100 = every 10 ms.
    memory_sample_hz: float = 100.0
    # Town trips from memory: sell junk, restock, identify, wear upgrades,
    # Repair All, stash keepers (bot/memory/d2r_town.py).
    memory_town: bool = True
    template_dir: str = "templates"
    # Regions the user has picked by hand; these survive apply_resolution().
    calibrated_regions: List[str] = field(default_factory=list)
    difficulty: str = "normal"       # normal | nightmare | hell
    character_level: int = 1
    build: str = "blizzard"          # blizzard | orb | meteor | nova

    # ---- strategy (Setup tab). "auto" = the bot decides by itself ----
    class_override: str = "auto"     # auto | Amazon | Sorceress | ... | Warlock
    build_override: str = "auto"     # auto | a build key from bot/build_id.py
    priority: str = "auto"           # auto | questing | leveling | farming
    farm_area: int = 0               # 0 = by character level (farm rules)
    # questing: the quest to do next (a planner quest key), "auto" = the
    # next one in the game's order. The game's own quest flags are not
    # read from memory yet, so the user picks (Setup tab).
    quest_choice: str = "auto"
    # Fights (Setup tab): "classic" -- a scripted quest skips fights not in
    # its way, farming fights everything; "smart" -- each group of monsters
    # is fought or skipped by reason (bot/engage.py)
    fight_policy: str = "classic"

    # ---- chicken recovery and new game ----
    # Seconds to wait before attempting to re-enter after a chicken. The
    # countdown is cancelable from the GUI or by pressing PAUSE/END.
    chicken_countdown_sec: float = 10.0
    # When a farm loop clears its area (or a chicken returns to the menu),
    # attempt to select the character and create a new game automatically.
    # Needs menu templates captured (character_select, start_game, etc.).
    auto_new_game: bool = True
    # The character name to select on the character screen (blank = the last
    # played / highlighted character).
    auto_new_game_character: str = ""

    # ---- AI assistant API ----
    # Local HTTP API the bot exposes so an external AI platform (Gemini,
    # Claude, etc.) can read state and send prompts. Disabled by default.
    ai_api_enabled: bool = False
    ai_api_port: int = 8765
    ai_api_key: str = ""             # bearer token required on every request
    ai_api_platform: str = "custom"  # gemini | claude | custom | none
    # Where the bot forwards user prompts (the AI platform's endpoint).
    ai_forward_endpoint: str = ""    # e.g. https://api.example.com/v1/chat
    ai_forward_api_key: str = ""     # key for the forward endpoint

    # ---- memory input injection ----
    # When user_control is set and this is true, the bot writes input directly
    # into D2R's memory structures (keyboard state, mouse position, buttons)
    # instead of sending OS-level pydirectinput. This lets the bot move and
    # act while the user retains full physical control of mouse and keyboard.
    # Requires memory_enabled and an offset profile with input offsets
    # discovered (memory/offsets.py InputLayout). Disabled by default.
    memory_input_inject: bool = False

    # ------------------------------------------------------------------
    # Serialisation
    # ------------------------------------------------------------------

    def apply_resolution(self, width: int, height: int,
                         keep_custom: bool = True) -> None:
        """Recompute every HUD region for an actual screen size.

        Called at startup with the real monitor size, so one profile works at
        any resolution.  `keep_custom` leaves regions alone once they have
        been picked by hand in the GUI, so calibration is never clobbered by
        a later resolution change.
        """
        if keep_custom and self.calibrated_regions:
            skip = set(self.calibrated_regions)
        else:
            skip = set()
        self.screen_width = int(width)
        self.screen_height = int(height)
        for name, (fl, ft, fw, fh) in HUD_FRACTIONS.items():
            if name in skip or not hasattr(self, name):
                continue
            setattr(self, name, ROI(top=round(ft * height),
                                    left=round(fl * width),
                                    width=round(fw * width),
                                    height=round(fh * height)))
        if "player_center" not in skip:
            self.player_center_x = round(PLAYER_CENTER_FRACTION[0] * width)
            self.player_center_y = round(PLAYER_CENTER_FRACTION[1] * height)
        if "save_exit" not in skip:
            self.save_exit_x = round(SAVE_EXIT_FRACTION[0] * width)
            self.save_exit_y = round(SAVE_EXIT_FRACTION[1] * height)

    def mark_calibrated(self, name: str) -> None:
        """Record that a region was picked by hand so it survives rescaling."""
        if name not in self.calibrated_regions:
            self.calibrated_regions.append(name)

    def to_dict(self) -> dict:
        return asdict(self)

    def save(self, path: str) -> None:
        """Write via a temp file + rename, so a crash or power cut mid-save
        leaves the previous profile intact instead of a truncated one."""
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(self.to_dict(), fh, indent=2)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)

    @classmethod
    def load(cls, path: str) -> "BotConfig":
        with open(path, "r", encoding="utf-8") as fh:
            raw = json.load(fh)
        return cls.from_dict(raw)

    @classmethod
    def from_dict(cls, raw: dict) -> "BotConfig":
        cfg = _build(cls, raw)
        try:
            cfg.control_key_changes = fix_control_keys(cfg.keys)
        except Exception:
            cfg.control_key_changes = []
        try:
            fix_belt_keys(cfg.belt)
        except Exception:
            pass
        return cfg


def _build(target_cls, raw):
    """Recursively rebuild nested dataclasses from plain dicts."""
    if not isinstance(raw, dict):
        return raw
    kwargs = {}
    type_hints = {f.name: f.type for f in fields(target_cls)}
    for name, value in raw.items():
        if name not in type_hints:
            continue
        hint = type_hints[name]
        # Resolve string annotations from `from __future__ import annotations`
        resolved = _resolve(hint)
        if is_dataclass(resolved) and isinstance(value, dict):
            kwargs[name] = _build(resolved, value)
        elif resolved is ROI and isinstance(value, dict):
            kwargs[name] = ROI(**value)
        elif isinstance(value, list) and _looks_like_tuple_pair(value):
            kwargs[name] = tuple(tuple(v) for v in value)
        elif isinstance(value, dict) and name == "loot_hsv":
            kwargs[name] = {k: tuple(tuple(c) for c in v) for k, v in value.items()}
        else:
            kwargs[name] = value
    return target_cls(**kwargs)


_DATACLASS_REGISTRY = {
    "ROI": ROI, "TimingConfig": TimingConfig, "Hotkeys": Hotkeys,
    "BeltConfig": BeltConfig, "SurvivalConfig": SurvivalConfig,
    "CombatConfig": CombatConfig, "NavConfig": NavConfig,
    "PickitConfig": PickitConfig, "YoloConfig": YoloConfig,
    "TownConfig": TownConfig, "CubeConfig": CubeConfig,
}


def _resolve(hint):
    if isinstance(hint, str):
        return _DATACLASS_REGISTRY.get(hint.strip(), hint)
    return hint


def _looks_like_tuple_pair(value) -> bool:
    return (len(value) == 2
            and all(isinstance(v, (list, tuple)) and len(v) == 3 for v in value))


# D2R's default PC bindings (2026-11-15, checked against published control
# lists). The bot's own control keys must avoid every one of these.
GAME_KEYS = {
    "f1", "f2", "f3", "f4", "f5", "f6", "f7", "f8",       # skill hotkeys
    "f9", "f10", "f11", "f12",                             # automap
    "tab", "v", "alt", "z", "space", "esc", "enter", "`", "~",
    "1", "2", "3", "4", "a", "b", "c", "i", "t", "s", "q", "p", "o",
    "m", "h", "n", "w", "r", "g", "shift", "ctrl",
    "num 0", "num 1", "num 2", "num 3", "num 4", "num 5", "num 6",
    "num 7", "num 8", "num 9",
}
CONTROL_KEYS = ("probe", "pause", "kill", "kill_alt", "hand_back")
CONTROL_DEFAULTS = {"probe": "insert", "pause": "home", "kill": "end",
                    "kill_alt": "pause", "hand_back": "page down"}


BELT_KINDS = ("healing", "mana", "rejuv")


def fix_belt_keys(belt: "BeltConfig") -> bool:
    """Rebuild the belt key lists from column_types on every load.

    column_types is the authoritative mapping. 2026-11-15 the saved profile
    held heal_keys ["['1'", "'2']"] -- a list written out as text by the old
    app's Save and read back split on the comma. Returns True if it changed
    anything."""
    kinds = [str(k).strip().lower() for k in (belt.column_types or [])]
    if len(kinds) != 4 or any(k not in BELT_KINDS for k in kinds):
        kinds = ["healing", "healing", "mana", "rejuv"]
    before = (list(belt.heal_keys), list(belt.mana_keys),
              list(belt.rejuv_keys), list(belt.column_types))
    belt.column_types = kinds
    belt.sync_keys()
    return before != (belt.heal_keys, belt.mana_keys, belt.rejuv_keys,
                      belt.column_types)


def fix_control_keys(keys: "Hotkeys") -> List[str]:
    """Move bot control keys off keys the game uses. Returns what changed.
    (On 2026-11-15 the old F10 start key also faded the minimap, F9 centred
    it and F12 toggled NPC names.)"""
    changed = []
    for name in CONTROL_KEYS:
        cur = str(getattr(keys, name, "")).lower()
        if cur in GAME_KEYS:
            new = CONTROL_DEFAULTS[name]
            setattr(keys, name, new)
            changed.append(f"{name}: {cur.upper()} -> {new.upper()}")
    return changed


def duplicate_skill_keys(keys: "Hotkeys", ignore=()) -> List[str]:
    """Two different jobs on one game key (e.g. Town Portal and Battle
    Command both on F8)."""
    jobs = ("primary_aoe", "secondary_aoe", "static_field", "teleport",
            "frozen_armor", "energy_shield", "battle_orders",
            "battle_command", "town_portal", "single_target")
    seen: Dict[str, str] = {}
    out = []
    for j in jobs:
        k = str(getattr(keys, j, "")).lower()
        if not k or j in ignore:
            continue
        if k in seen:
            out.append(f"{seen[k]} and {j} are both on {k.upper()}")
        else:
            seen[k] = j
    return out


DEFAULT_PROFILE = os.path.join("profiles", "default.json")


def load_or_default(path: Optional[str] = None) -> BotConfig:
    path = path or DEFAULT_PROFILE
    if os.path.exists(path):
        try:
            return BotConfig.load(path)
        except Exception as exc:
            # Do not fall back silently: the next Save would overwrite the
            # user's calibration with defaults. Keep the unreadable file.
            keep = f"{path}.unreadable-{time.strftime('%Y%m%d-%H%M%S')}"
            try:
                shutil.copy2(path, keep)
            except OSError:
                keep = "(could not copy)"
            try:
                from .logkit import get_logger
                get_logger("config").error(
                    "Profile %s could not be read (%s). Using DEFAULTS; the "
                    "unreadable file was kept as %s", path, exc, keep)
            except Exception:
                print(f"Profile {path} could not be read ({exc}); using "
                      f"defaults, kept as {keep}")
    return BotConfig()
