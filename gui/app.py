"""
Tkinter control panel.

Threading rule that governs this whole file: tkinter must only be touched
from the thread that created it.  Worker threads therefore never write to a
widget -- they log, and `_poll()` (scheduled with `after`) drains the log
queue and repaints status from the engine's plain data.

Layout (2026-11-15 redesign): a header with the controls and the bot's
state, an alert banner that appears whenever something goes wrong, and a
dashboard with the character, vitals, session, valuable finds and faults.
The look lives in gui/theme.py.
"""

from __future__ import annotations

import os
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from typing import Dict, List, Optional, Tuple

from bot.config import BotConfig
from bot.fsm import BotEngine
from bot.logkit import drain_gui_logs, get_logger
from bot.pickit import DEFAULT_RULES, load_rules
from bot.progression import SKILL_PLANS
from bot.routes import required_templates

from gui import theme as T

logger = get_logger("gui")

PAD = 10
MONO = T.MONO

PRIORITY_CHOICES = [
    ("auto", "Auto - the bot decides (recommended)"),
    ("questing", "Questing - quests and bosses first"),
    ("leveling", "Leveling - experience first, act bosses only"),
    ("farming", "Farming - stay in one area"),
]
# bot/engage.py: fight or skip each group of monsters by reason
FIGHT_CHOICES = [
    ("classic", "Classic - quests skip fights, farming fights all"),
    ("smart", "Smart - fight or skip by reason (new, watch it)"),
]
def _quest_title(key) -> str:
    try:
        from bot.planner import quest_title
        return quest_title(str(key))
    except Exception:
        return str(key)


FARM_AREAS = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17,
              18, 19, 20, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30, 31, 32, 33,
              34, 35, 36, 37, 38, 39]


class LabelledEntry(ttk.Frame):
    """Entry bound to a dotted config path, with type-preserving write-back."""

    def __init__(self, master, cfg: BotConfig, path: str, label: str,
                 width: int = 10, tooltip: str = ""):
        super().__init__(master)
        self.cfg = cfg
        self.path = path
        ttk.Label(self, text=label, width=26, anchor="w").pack(side="left")
        self.var = tk.StringVar(value=_show(self._get()))
        ttk.Entry(self, textvariable=self.var, width=width).pack(side="left")
        if tooltip:
            ttk.Label(self, text=tooltip, style="Muted.TLabel").pack(
                side="left", padx=(8, 0))

    def _resolve(self):
        obj = self.cfg
        parts = self.path.split(".")
        for part in parts[:-1]:
            obj = getattr(obj, part)
        return obj, parts[-1]

    def _get(self):
        obj, attr = self._resolve()
        return getattr(obj, attr)

    def commit(self) -> None:
        obj, attr = self._resolve()
        current = getattr(obj, attr)
        raw = self.var.get().strip()
        try:
            if isinstance(current, bool):
                value = raw.lower() in ("1", "true", "yes", "on")
            elif isinstance(current, int):
                value = int(float(raw))
            elif isinstance(current, float):
                value = float(raw)
            elif isinstance(current, list):
                value = _parse_list(raw)
            else:
                value = raw
            setattr(obj, attr, value)
        except ValueError:
            logger.error("bad value for %s: %r", self.path, raw)


def _show(value) -> str:
    """Lists as 'a, b' -- never Python's "['a', 'b']", which the old Save
    wrote back split on the comma as ["['1'", "'2']"] (2026-11-15)."""
    if isinstance(value, (list, tuple)):
        return ", ".join(str(v) for v in value)
    return str(value)


def _parse_list(raw: str) -> list:
    raw = raw.strip().strip("[]()")
    return [p.strip().strip("'\"").strip() for p in raw.split(",")
            if p.strip().strip("'\"").strip()]


def _area_name(level: int) -> str:
    try:
        from bot.memory.d2r_map import level_name
        return level_name(level)
    except Exception:
        return str(level)


class BotGUI(tk.Tk):
    def __init__(self, engine: BotEngine):
        super().__init__()
        self.engine = engine
        self.cfg = engine.cfg
        self._entries: List[LabelledEntry] = []
        self._alert_version = -1
        self._finds_version = -1
        self._banner_shown = False

        self.title("TWIZTED BOT  —  D2R Autonomous Agent")
        self.geometry("1240x860")
        self.minsize(1080, 760)
        self._assets: Dict[str, tk.PhotoImage] = {}
        T.set_app_user_model_id()
        T.apply(self)
        self._load_window_icons()
        T.apply_dark_titlebar(self)
        self.bind_all("<MouseWheel>", self._wheel, add="+")

        self._build_header()
        self._build_banner()
        self._build_tabs()
        self._build_statusbar()

        self.engine.on_state_change = lambda s: None   # polled instead
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.after(200, self._poll)
        self.engine.bind_hotkeys()
        self.engine.start_remote()
        self.engine.start_user_watch()
        self._log_missing_templates()

    def _load_asset(self, key: str, filename: str) -> Optional[tk.PhotoImage]:
        path = T.asset_path(filename)
        if not path:
            return None
        try:
            img = tk.PhotoImage(file=path)
            self._assets[key] = img
            return img
        except Exception as exc:
            logger.debug("Could not load asset %s: %s", filename, exc)
            return None

    def _load_window_icons(self) -> None:
        ico = T.asset_path("twizted_icon.ico")
        if ico:
            try:
                self.iconbitmap(default=ico)
            except Exception as exc:
                logger.debug("iconbitmap skipped: %s", exc)
        icon_png = self._load_asset("icon", "twizted_emblem_128.png")
        if icon_png is not None:
            try:
                self.iconphoto(True, icon_png)
            except Exception as exc:
                logger.debug("iconphoto skipped: %s", exc)

    # ------------------------------------------------------------------
    # Header: identity, state, the controls you actually use
    # ------------------------------------------------------------------

    def _build_header(self) -> None:
        bar = ttk.Frame(self, style="Header.TFrame", padding=(14, 10))
        bar.pack(fill="x")

        ident = ttk.Frame(bar, style="Header.TFrame")
        ident.pack(side="left")

        emblem_box = tk.Canvas(
            ident, width=60, height=60, bg=T.BG, highlightthickness=0, bd=0
        )
        emblem_box.pack(side="left")
        emblem_img = self._load_asset("emblem", "twizted_emblem_52.png")
        if emblem_img is not None:
            emblem_box.create_image(30, 30, image=emblem_img)
        else:
            emblem_box.create_oval(
                10, 10, 50, 50, outline=T.ACCENT, width=2, fill=T.SURFACE
            )
            emblem_box.create_text(
                30, 30, text="TB", fill=T.GOLD, font=T.FONT_CARD
            )
        # Inner ember border & tactical gold corner reticle brackets
        emblem_box.create_rectangle(3, 3, 56, 56, outline=T.BORDER_EMBER, width=1)
        arm = 8
        for (x0, y0, dx, dy) in (
            (1, 1, 1, 1),
            (58, 1, -1, 1),
            (1, 58, 1, -1),
            (58, 58, -1, -1),
        ):
            emblem_box.create_line(x0, y0, x0 + dx * arm, y0, fill=T.GOLD, width=1)
            emblem_box.create_line(x0, y0, x0, y0 + dy * arm, fill=T.GOLD, width=1)

        brand = ttk.Frame(ident, style="Header.TFrame")
        brand.pack(side="left", padx=(10, 0))
        wordmark = self._load_asset("wordmark", "twizted_wordmark.png")
        if wordmark is not None:
            tk.Label(brand, image=wordmark, bg=T.BG, bd=0).pack(anchor="w")
        else:
            ttk.Label(brand, text="TWIZTED BOT", style="Title.TLabel").pack(
                anchor="w"
            )
        self.subtitle = ttk.Label(
            brand,
            text="D2R AUTONOMOUS AGENT  ·  NO CHAR",
            style="Subtitle.TLabel",
        )
        self.subtitle.pack(anchor="w", pady=(1, 0))

        pills = ttk.Frame(bar, style="Header.TFrame")
        pills.pack(side="left", padx=(12, 0))
        self.state_pill = tk.Label(
            pills,
            text="IDLE",
            font=T.FONT_PILL,
            bg=T.RAISED,
            fg=T.MUTED,
            padx=8,
            pady=3,
            highlightthickness=1,
            highlightbackground=T.BORDER_STEEL,
        )
        self.state_pill.pack(side="left")
        self.mode_pill = tk.Label(
            pills,
            text="DRY RUN",
            font=T.FONT_PILL,
            bg=T.CYAN_BG,
            fg=T.CYAN,
            padx=8,
            pady=3,
            highlightthickness=1,
            highlightbackground=T.CYAN_BORDER,
        )
        self.mode_pill.pack(side="left", padx=(6, 0))
        self.state_detail = ttk.Label(
            pills, text="", style="StateDetail.TLabel"
        )
        self.state_detail.pack(side="left", padx=(8, 0))

        controls = ttk.Frame(bar, style="Header.TFrame")
        controls.pack(side="right")
        self.btn_cancel_rejoin = ttk.Button(
            controls, text="Cancel Rejoin",
            command=self._cancel_rejoin, width=11)
        # hidden by default; shown only during CHICKEN_COUNTDOWN
        self.btn_start = ttk.Button(controls, text="Start (HOME)",
                                    style="Accent.TButton",
                                    command=self._start, width=11)
        self.btn_start.pack(side="left")
        self.btn_pause = ttk.Button(controls, text="Pause",
                                    command=self._pause, width=6)
        self.btn_pause.pack(side="left", padx=(5, 0))
        ttk.Button(controls, text="Stop", command=self.engine.stop,
                   width=5).pack(side="left", padx=(5, 0))
        ttk.Button(controls, text="Kill (END)", style="Danger.TButton",
                   command=self._kill, width=9).pack(side="left",
                                                     padx=(5, 0))
        self.dry_var = tk.BooleanVar(value=self.cfg.dry_run)
        ttk.Checkbutton(controls, text="Dry run", style="Header.TCheckbutton",
                        variable=self.dry_var,
                        command=self._toggle_dry).pack(side="left",
                                                       padx=(8, 0))
        T.accent_rule(self).pack(fill="x")

    # ------------------------------------------------------------------
    # Alert banner: shown only while there are faults
    # ------------------------------------------------------------------

    def _build_banner(self) -> None:
        self.banner = tk.Frame(self, bg=T.RED_BG)
        self.banner_bottom = tk.Frame(self.banner, bg=T.RED_BORDER, height=1)
        self.banner_bottom.pack(side="bottom", fill="x")
        self.banner_stripe = tk.Frame(self.banner, bg=T.RED, width=5)
        self.banner_stripe.pack(side="left", fill="y")
        self.banner_text = tk.Label(self.banner, bg=T.RED_BG, fg=T.FG,
                                    font=T.FONT, anchor="w", justify="left",
                                    padx=12, pady=8)
        self.banner_text.pack(side="left", fill="x", expand=True)
        for text, cmd in (("Dismiss", self._dismiss_alerts),
                          ("View", self._show_alerts)):
            tk.Button(self.banner, text=text, command=cmd, bg=T.RED_BG,
                      fg=T.FG, activebackground=T.RED_HOVER,
                      activeforeground=T.FG, relief="flat", bd=0,
                      highlightthickness=0, padx=12, font=T.FONT_BOLD,
                      cursor="hand2").pack(side="right", padx=4)

    def _show_banner(self, alerts) -> None:
        worst = "error" if any(a.severity == "error" for a in alerts) \
            else "warning"
        bg = T.RED_BG if worst == "error" else T.AMBER_BG
        hover = T.RED_HOVER if worst == "error" else T.AMBER_HOVER
        stripe = T.RED if worst == "error" else T.AMBER
        border = T.RED_BORDER if worst == "error" else T.AMBER_BORDER
        top = alerts[0]
        n = len(alerts)
        msg = (f"{n} active issue{'s' if n != 1 else ''}  -  "
               f"{top.message[:150]}"
               + (f"  (x{top.count})" if top.count > 1 else "")
               + f"   {time.strftime('%H:%M:%S', time.localtime(top.last))}")
        self.banner.configure(bg=bg)
        self.banner_text.configure(text=msg, bg=bg)
        self.banner_stripe.configure(bg=stripe)
        self.banner_bottom.configure(bg=border)
        for w in self.banner.winfo_children():
            if isinstance(w, tk.Button):
                w.configure(bg=bg, activebackground=hover)
        if not self._banner_shown:
            self.banner.pack(fill="x", before=self.nb)
            self._banner_shown = True

    def _hide_banner(self) -> None:
        if self._banner_shown:
            self.banner.pack_forget()
            self._banner_shown = False

    def _dismiss_alerts(self) -> None:
        self.engine.alerts.dismiss()
        self._hide_banner()

    def _show_alerts(self) -> None:
        self.nb.select(0)

    # ------------------------------------------------------------------

    def _build_tabs(self) -> None:
        self.nb = ttk.Notebook(self)
        self.nb.pack(fill="both", expand=True)
        self._tab_dashboard(self.nb)
        self._tab_char_stats(self.nb)
        self._tab_setup(self.nb)
        self._tab_calibration(self.nb)
        self._tab_progression(self.nb)
        self._tab_pickit(self.nb)
        self._tab_log(self.nb)
        self._tab_ai(self.nb)

    # ---------------- Dashboard ----------------

    def _kv(self, parent, rows: List[Tuple[str, str]], wrap: int = 250
            ) -> Dict[str, ttk.Label]:
        out = {}
        for i, (label, key) in enumerate(rows):
            ttk.Label(parent, text=label, style="Key.TLabel").grid(
                row=i, column=0, sticky="nw", pady=2, padx=(0, 14))
            val = ttk.Label(parent, text="--", style="Value.TLabel",
                            wraplength=wrap, justify="left")
            val.grid(row=i, column=1, sticky="nw", pady=2)
            out[key] = val
        parent.columnconfigure(1, weight=1)
        return out

    def _tab_dashboard(self, nb: ttk.Notebook) -> None:
        tab = ttk.Frame(nb, style="Page.TFrame", padding=(16, 14))
        nb.add(tab, text="Dashboard")

        top = ttk.Frame(tab, style="Page.TFrame")
        top.pack(fill="x")
        for c in range(4):
            top.columnconfigure(c, weight=1, uniform="cards")

        char = T.card(top, "Character", accent=T.ACCENT)
        char.outer.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        self.char_labels = self._kv(char, [
            ("Name", "name"), ("Class", "class"), ("Build", "build"),
            ("Level", "level"), ("Area", "area"), ("Objective", "objective"),
            ("Priority", "priority"), ("Gear", "gear")], wrap=190)

        vit = T.card(top, "Vitals", accent=T.RED)
        vit.outer.grid(row=0, column=1, sticky="nsew", padx=8)
        self.hp_bar = self._meter(vit, "Life", "Life", T.RED)
        self.mana_bar = self._meter(vit, "Mana", "Mana", T.BLUE)
        ttk.Separator(vit).pack(fill="x", pady=(10, 8))
        quick = ttk.Frame(vit)
        quick.pack(fill="x")
        self.quick_labels = {}
        for i, (label, key) in enumerate((("Potions used", "potions"),
                                          ("Chickens", "chickens"))):
            cell = ttk.Frame(quick)
            cell.grid(row=0, column=i, sticky="w", padx=(0, 30))
            ttk.Label(cell, text=label, style="Key.TLabel").pack(anchor="w")
            v = ttk.Label(cell, text="0", style="Big.TLabel")
            v.pack(anchor="w")
            self.quick_labels[key] = v

        merc = T.card(top, "Mercenary", accent=T.GREEN)
        merc.outer.grid(row=0, column=2, sticky="nsew", padx=8)
        self.merc_bar = self._meter(merc, "Life", "Merc", T.GREEN)
        mk = ttk.Frame(merc)
        mk.pack(fill="x")
        self.merc_labels = self._kv(mk, [
            ("Merc", "kind"), ("Resists", "res"), ("Weapon", "right_hand"),
            ("Helm", "head"), ("Armor", "torso"), ("Shield", "left_hand")],
            wrap=170)

        ses = T.card(top, "Session", accent=T.CYAN)
        ses.outer.grid(row=0, column=3, sticky="nsew", padx=(8, 0))
        self.stat_labels = self._kv(ses, [
            ("State", "state"), ("Uptime", "uptime"), ("Runs", "runs"),
            ("Items picked", "items"), ("Valuable finds", "finds"),
            ("Bosses killed", "bosses"), ("Current step", "step")],
            wrap=150)

        bottom = ttk.Frame(tab, style="Page.TFrame")
        bottom.pack(fill="both", expand=True, pady=(16, 0))
        bottom.columnconfigure(0, weight=3, uniform="tables")
        bottom.columnconfigure(1, weight=2, uniform="tables")
        bottom.rowconfigure(0, weight=1)

        finds = T.card(bottom, "Valuable finds", accent=T.GOLD)
        finds.outer.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        frow = ttk.Frame(finds)
        frow.pack(fill="x", side="bottom", pady=(8, 0))
        self.finds_tree = self._table(finds, (
            ("time", "Time", 70), ("item", "Item", 230),
            ("lvl", "Char lvl", 64), ("area", "Area", 130),
            ("why", "Why", 170)))
        for tag, colour in (("unique", T.GOLD), ("set", T.GREEN),
                            ("rune", T.ACCENT), ("other", T.FG)):
            self.finds_tree.tag_configure(tag, foreground=colour)
        ttk.Button(frow, text="View saved history", style="Small.TButton",
                   command=self._show_finds_history).pack(side="left")
        ttk.Button(frow, text="Open log file", style="Small.TButton",
                   command=self._open_finds_file).pack(side="left", padx=6)
        ttk.Button(frow, text="Clear session", style="Small.TButton",
                   command=self._clear_session_finds).pack(side="left")
        self.finds_count = ttk.Label(frow, text="0 this session",
                                     style="Muted.TLabel")
        self.finds_count.pack(side="right")

        al = T.card(bottom, "Alerts", accent=T.AMBER)
        al.outer.grid(row=0, column=1, sticky="nsew", padx=(8, 0))
        row = ttk.Frame(al)
        row.pack(fill="x", side="bottom", pady=(8, 0))
        self.alert_tree = self._table(al, (
            ("time", "Last", 66), ("sev", "Level", 76),
            ("msg", "Issue", 200), ("n", "x", 34)))
        for sev, colour in T.SEV_COLOURS.items():
            self.alert_tree.tag_configure(sev, foreground=colour)
        ttk.Button(row, text="Dismiss banner", style="Small.TButton",
                   command=self._dismiss_alerts).pack(side="left")
        ttk.Button(row, text="Clear all", style="Small.TButton",
                   command=self._clear_alerts).pack(side="left", padx=6)
        self.alert_count = ttk.Label(row, text="", style="Muted.TLabel")
        self.alert_count.pack(side="right")

    def _table(self, parent, cols) -> ttk.Treeview:
        frame = ttk.Frame(parent)
        frame.pack(fill="both", expand=True)
        tree = ttk.Treeview(frame, columns=[c[0] for c in cols],
                            show="headings", height=9, selectmode="browse")
        for key, title, width in cols:
            tree.heading(key, text=title, anchor="w")
            tree.column(key, width=width, minwidth=40, anchor="w",
                        stretch=key in ("item", "msg", "why", "area"))
        bar = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=bar.set)
        tree.pack(side="left", fill="both", expand=True)
        bar.pack(side="right", fill="y")
        return tree

    def _meter(self, parent, label: str, style: str,
               value_colour: Optional[str] = None):
        row = ttk.Frame(parent)
        row.pack(fill="x", pady=(2, 8))
        head = ttk.Frame(row)
        head.pack(fill="x")
        ttk.Label(head, text=label, style="Key.TLabel").pack(side="left")
        val_kw = {"foreground": value_colour} if value_colour else {}
        value = ttk.Label(head, text="--", style="Value.TLabel", **val_kw)
        value.pack(side="right")
        bar = ttk.Progressbar(row, maximum=100.0,
                              style=f"{style}.Horizontal.TProgressbar")
        bar.pack(fill="x", pady=(4, 0))
        return (bar, value)

    # ---------------- Char Stats ----------------

    def _tab_char_stats(self, nb: ttk.Notebook) -> None:
        outer = T.ScrollFrame(nb)
        nb.add(outer, text="Char Stats")
        tab = ttk.Frame(outer.body, style="Page.TFrame", padding=(16, 14))
        tab.pack(fill="both", expand=True)

        head = ttk.Frame(tab, style="Page.TFrame")
        head.pack(fill="x", pady=(0, 10))
        ttk.Label(head, text="LIVE CHARACTER STATS  //  MEMORY TELEMETRY",
                  style="PageCard.TLabel").pack(side="left")
        self.cs_status_label = ttk.Label(
            head, text="Waiting for in-game character...",
            style="PageCyan.TLabel")
        self.cs_status_label.pack(side="right")

        grid = ttk.Frame(tab, style="Page.TFrame")
        grid.pack(fill="x")
        grid.columnconfigure(0, weight=1, uniform="cs")
        grid.columnconfigure(1, weight=1, uniform="cs")

        core_card = T.card(grid, "Core Attributes & Vitals", accent=T.ACCENT)
        core_card.outer.grid(row=0, column=0, sticky="nsew", padx=(0, 8), pady=(0, 12))
        self.cs_core_labels = self._kv(core_card, [
            ("Level / XP", "level_xp"),
            ("Life / Mana", "life_mana"),
            ("Stamina", "stamina"),
            ("Strength / Dexterity", "str_dex"),
            ("Vitality / Energy", "vit_ene"),
            ("Unspent Pts (Stat/Skill)", "unspent"),
            ("Gold (Inv / Stash)", "gold"),
            ("Defense / Block %", "def_block"),
            ("+ All Skills", "all_skills"),
        ], wrap=280)

        spd_card = T.card(grid, "Hidden Speed & Breakpoints (FCR / FHR / FRW / IAS)", accent=T.CYAN)
        spd_card.outer.grid(row=0, column=1, sticky="nsew", padx=(8, 0), pady=(0, 12))
        self.cs_speed_labels = self._kv(spd_card, [
            ("Faster Cast Rate (FCR)", "fcr"),
            ("Faster Hit Recovery (FHR)", "fhr"),
            ("Faster Run/Walk (FRW/FSR)", "frw"),
            ("Increased Attack Speed (IAS)", "ias"),
            ("Faster Block Rate (FBR)", "fbr"),
            ("Mana Regen %", "mana_regen"),
            ("Replenish Life", "hp_regen"),
            ("+ Exp Gained / Light Radius", "exp_light"),
        ], wrap=280)

        res_card = T.card(grid, "Resistances, DR & Absorb", accent=T.GOLD)
        res_card.outer.grid(row=1, column=0, sticky="nsew", padx=(0, 8), pady=(0, 12))
        self.cs_res_labels = self._kv(res_card, [
            ("Fire Resist", "fire"),
            ("Cold Resist", "cold"),
            ("Lightning Resist", "lightning"),
            ("Poison Resist", "poison"),
            ("Physical DR % / Flat", "phys_dr"),
            ("Magic Resist / MDR", "magic_dr"),
            ("Elemental Absorb", "absorb"),
            ("Cannot Be Frozen", "cbf"),
        ], wrap=280)

        cmb_card = T.card(grid, "Magic Find & Combat Modifiers", accent=T.GREEN)
        cmb_card.outer.grid(row=1, column=1, sticky="nsew", padx=(8, 0), pady=(0, 12))
        self.cs_combat_labels = self._kv(cmb_card, [
            ("Magic Find (MF)", "mf"),
            ("Gold Find (GF)", "gf"),
            ("Mana / Life After Kill", "maek_laek"),
            ("Life / Mana Steal", "leech"),
            ("CB / DS / Open Wounds", "melee_mods"),
            ("Fire Mastery / Pierce", "fire_mod"),
            ("Cold Mastery / Pierce", "cold_mod"),
            ("Light Mastery / Pierce", "light_mod"),
        ], wrap=280)

        raw_card = T.card(tab, "All Active Stat IDs in Memory (Non-Zero)", accent=T.BORDER_STEEL)
        raw_card.outer.pack(fill="x", pady=(2, 0))
        self.cs_raw_label = ttk.Label(
            raw_card, text="--", style="Muted.TLabel",
            wraplength=920, justify="left")
        self.cs_raw_label.pack(fill="x", anchor="w")

    def _repaint_char_stats(self) -> None:
        if not hasattr(self, "cs_core_labels"):
            return
        d2r = getattr(self.engine, "d2r", None)
        if d2r is None or not hasattr(d2r, "character_stats_sheet"):
            self.cs_status_label.configure(
                text="Memory reader not attached (start D2R offline)")
            return
        sheet = d2r.character_stats_sheet()
        if not sheet.get("available"):
            self.cs_status_label.configure(text="Waiting for character in-game...")
            return
        c = sheet["core"]
        h = sheet["hidden"]
        r = sheet["resistances"]
        mc = sheet["magic_combat"]
        self.cs_status_label.configure(
            text=f"Synced  |  Level {c['level']}  |  {len(sheet.get('raw_stats', {}))} stats active")

        self.cs_core_labels["level_xp"].configure(
            text=f"{c['level']}  (XP {c['experience']:,})")
        self.cs_core_labels["life_mana"].configure(
            text=f"{c['life']} / {c['max_life']}   |   {c['mana']} / {c['max_mana']}")
        self.cs_core_labels["stamina"].configure(
            text=f"{c['stamina']} / {c['max_stamina']}")
        self.cs_core_labels["str_dex"].configure(
            text=f"STR {c['strength']}   /   DEX {c['dexterity']}")
        self.cs_core_labels["vit_ene"].configure(
            text=f"VIT {c['vitality']}   /   ENE {c['energy']}")
        self.cs_core_labels["unspent"].configure(
            text=f"{c['stat_points']} stat  /  {c['skill_points']} skill")
        self.cs_core_labels["gold"].configure(
            text=f"{c['gold']:,} inv   |   {c['gold_stash']:,} stash")
        self.cs_core_labels["def_block"].configure(
            text=f"{c['defense']} def   /   {c['block_pct']}% block")
        self.cs_core_labels["all_skills"].configure(
            text=f"+{c['all_skills']}")

        fcr_nxt = f"next {h['fcr_next_bp']}%" if h["fcr_next_bp"] is not None else "max bp"
        fhr_nxt = f"next {h['fhr_next_bp']}%" if h["fhr_next_bp"] is not None else "max bp"
        fbr_nxt = f"next {h['fbr_next_bp']}%" if h["fbr_next_bp"] is not None else "max bp"
        self.cs_speed_labels["fcr"].configure(
            text=f"{h['fcr']}%  ({h['fcr_frames']}f cast, {fcr_nxt})")
        self.cs_speed_labels["fhr"].configure(
            text=f"{h['fhr']}%  ({h['fhr_frames']}f hit, {fhr_nxt})")
        self.cs_speed_labels["frw"].configure(text=f"{h['frw']}%")
        self.cs_speed_labels["ias"].configure(text=f"{h['ias']}%")
        self.cs_speed_labels["fbr"].configure(
            text=f"{h['fbr']}%  ({h['fbr_frames']}f block, {fbr_nxt})")
        self.cs_speed_labels["mana_regen"].configure(text=f"{h['mana_regen']}%")
        self.cs_speed_labels["hp_regen"].configure(text=f"{h['hp_regen']}")
        self.cs_speed_labels["exp_light"].configure(
            text=f"+{h['exp_gain']}% XP  |  +{h['light_radius']} light")

        self.cs_res_labels["fire"].configure(
            text=f"{r['fire']}%  (max {r['max_fire']}%)")
        self.cs_res_labels["cold"].configure(
            text=f"{r['cold']}%  (max {r['max_cold']}%)")
        self.cs_res_labels["lightning"].configure(
            text=f"{r['lightning']}%  (max {r['max_lightning']}%)")
        self.cs_res_labels["poison"].configure(
            text=f"{r['poison']}%  (max {r['max_poison']}%)")
        self.cs_res_labels["phys_dr"].configure(
            text=f"{r['physical_dr_pct']}% DR  |  {r['physical_dr_flat']} flat")
        self.cs_res_labels["magic_dr"].configure(
            text=f"{r['magic_resist']}%  (max {r['max_magic_resist']}%)  |  {r['magic_dr_flat']} MDR")
        self.cs_res_labels["absorb"].configure(
            text=(f"F {r['fire_absorb_pct']}%/{r['fire_absorb']}  "
                  f"C {r['cold_absorb_pct']}%/{r['cold_absorb']}  "
                  f"L {r['light_absorb_pct']}%/{r['light_absorb']}"))
        self.cs_res_labels["cbf"].configure(
            text="Yes" if r["cannot_be_frozen"] else "No")

        self.cs_combat_labels["mf"].configure(text=f"{mc['magic_find']}%")
        self.cs_combat_labels["gf"].configure(text=f"{mc['gold_find']}%")
        self.cs_combat_labels["maek_laek"].configure(
            text=f"+{mc['mana_after_kill']} MAEK  |  +{mc['life_after_kill']} LAEK")
        self.cs_combat_labels["leech"].configure(
            text=f"{mc['life_leech']}% LL  |  {mc['mana_leech']}% ML")
        self.cs_combat_labels["melee_mods"].configure(
            text=f"{mc['crushing_blow']}% CB  |  {mc['deadly_strike']}% DS  |  {mc['open_wounds']}% OW")
        self.cs_combat_labels["fire_mod"].configure(
            text=f"+{mc['fire_skill_dmg']}% dmg  |  -{mc['pierce_fire']}% enemy res")
        self.cs_combat_labels["cold_mod"].configure(
            text=f"+{mc['cold_skill_dmg']}% dmg  |  -{mc['pierce_cold']}% enemy res")
        self.cs_combat_labels["light_mod"].configure(
            text=f"+{mc['light_skill_dmg']}% dmg  |  -{mc['pierce_light']}% enemy res")

        raw_pairs = [f"{sid}:{val}" for sid, val in sheet.get("raw_stats", {}).items()]
        self.cs_raw_label.configure(
            text="   ".join(raw_pairs) if raw_pairs else "--")

    # ---------------- Setup ----------------

    def _tab_setup(self, nb: ttk.Notebook) -> None:
        outer = T.ScrollFrame(nb)
        nb.add(outer, text="Setup")
        tab = ttk.Frame(outer.body, style="Page.TFrame", padding=(16, 14))
        tab.pack(fill="both", expand=True)

        self._strategy_card(tab)

        cols = ttk.Frame(tab, style="Page.TFrame")
        cols.pack(fill="x", pady=(14, 0))
        cols.columnconfigure(0, weight=1, uniform="setup")
        cols.columnconfigure(1, weight=1, uniform="setup")
        left = ttk.Frame(cols, style="Page.TFrame")
        left.grid(row=0, column=0, sticky="nsew")
        right = ttk.Frame(cols, style="Page.TFrame")
        right.grid(row=0, column=1, sticky="nsew", padx=(14, 0))

        surv = ttk.LabelFrame(left, text="SURVIVAL THRESHOLDS (%)")
        surv.pack(fill="x")
        for path, label, tip in [
            ("survival.chicken_hp_pct", "Chicken below", "exit the game"),
            ("survival.rejuv_hp_pct", "Rejuvenation below", ""),
            ("survival.heal_hp_pct", "Healing potion below", ""),
            ("survival.mana_pot_pct", "Mana potion below", ""),
            ("survival.merc_heal_pct", "Feed mercenary below", ""),
        ]:
            self._entry(surv, path, label, tooltip=tip)

        belt = ttk.LabelFrame(left, text="BELT COLUMNS (KEYS 1-4)")
        belt.pack(fill="x", pady=PAD)
        self._entry(belt, "belt.column_types", "Columns", width=24,
                    tooltip="healing / mana / rejuv")

        timing = ttk.LabelFrame(left, text="TIMING")
        timing.pack(fill="x")
        self._entry(timing, "timing.faster_cast_rate", "Faster Cast Rate %",
                    tooltip="drives every cast delay")
        self._entry(timing, "timing.skill_swap_sec", "Skill swap settle (s)",
                    tooltip=">= 0.04")
        self._entry(timing, "timing.menu_animation_sec", "ESC menu wait (s)")

        mem = ttk.LabelFrame(left, text="MEMORY READING (OFFLINE ONLY)")
        mem.pack(fill="x", pady=PAD)
        self._entry(mem, "memory_offline_confirmed",
                    "Offline character confirmed", width=8,
                    tooltip="true / false")
        ttk.Label(mem, style="Muted.TLabel", wraplength=500,
                  justify="left",
                  text="Reads life, mana, level, points and monsters straight "
                       "from the game (read-only). D2R keeps Battle.net "
                       "connections open even offline, so the bot cannot "
                       "tell by itself. Never for online characters. Restart "
                       "the app after changing.").pack(anchor="w",
                                                       pady=(4, 0))
        rejoin = ttk.LabelFrame(left, text="AUTO REJOIN")
        rejoin.pack(fill="x", pady=PAD)
        self._entry(rejoin, "auto_new_game",
                    "Auto rejoin after chicken / clear", width=8,
                    tooltip="true / false")
        self._entry(rejoin, "chicken_countdown_sec",
                    "Countdown (s)", width=8)
        self._entry(rejoin, "auto_new_game_character",
                    "Character name (blank = last)", width=20)

        keys = ttk.LabelFrame(right, text="SKILL HOTKEYS")
        keys.pack(fill="x")
        ttk.Label(keys, style="Warn.TLabel", wraplength=500,
                  justify="left",
                  text="Bound to the RIGHT-CLICK skill slot in game: press "
                       "the key, then right-click.").pack(
            anchor="w", pady=(0, 6))
        for path, label in [("keys.primary_aoe", "Primary AoE"),
                            ("keys.secondary_aoe", "Secondary (for immunes)"),
                            ("keys.static_field", "Static Field"),
                            ("keys.teleport", "Teleport"),
                            ("keys.frozen_armor", "Frozen Armor"),
                            ("keys.energy_shield", "Energy Shield"),
                            ("keys.battle_orders", "Battle Orders (CTA)"),
                            ("keys.weapon_swap", "Weapon swap"),
                            ("keys.show_items", "Show items key")]:
            self._entry(keys, path, label, width=8)
        self._entry(keys, "pickit.show_items_mode",
                    "Show items: hold / toggle", width=8)

        comb = ttk.LabelFrame(right, text="COMBAT")
        comb.pack(fill="x", pady=PAD)
        for path, label, tip in [
            ("combat.danger_kite_radius_px", "Kite inside (px)", ""),
            ("combat.safe_cast_distance_px", "Kite out to (px)", ""),
            ("combat.engage_timeout_sec", "Engage timeout (s)",
             "escapes immune packs"),
            ("combat.static_field_every_n_casts", "Static every N casts", ""),
        ]:
            self._entry(comb, path, label, tooltip=tip)
        self.cta_var = tk.BooleanVar(value=self.cfg.combat.use_cta)
        ttk.Checkbutton(comb, text="Use CTA weapon swap (Battle Orders)",
                        variable=self.cta_var).pack(anchor="w", pady=(6, 0))
        self.es_var = tk.BooleanVar(value=self.cfg.combat.use_energy_shield)
        ttk.Checkbutton(comb, text="Maintain Energy Shield",
                        variable=self.es_var).pack(anchor="w")

        actions = ttk.Frame(tab, style="Page.TFrame")
        actions.pack(fill="x", pady=(12, 4))
        ttk.Button(actions, text="Apply settings", style="Accent.TButton",
                   command=self._apply).pack(side="right")
        ttk.Button(actions, text="Save profile",
                   command=self._save).pack(side="right", padx=8)
        ttk.Button(actions, text="Load profile",
                   command=self._load).pack(side="right")

    def _strategy_card(self, tab) -> None:
        box = ttk.LabelFrame(tab, text="CHARACTER & STRATEGY")
        box.pack(fill="x")
        ttk.Label(box, style="Muted.TLabel", wraplength=1000,
                  justify="left",
                  text="Auto is the default: the bot reads the class and "
                       "build from the game and picks quests, levelling or "
                       "farming by itself. Override only when the detection "
                       "is wrong or you want a different plan.").pack(
            anchor="w", pady=(0, 8))
        grid = ttk.Frame(box)
        grid.pack(fill="x")

        ttk.Label(grid, text="Character class", width=16).grid(
            row=0, column=0, sticky="w", pady=4)
        self.class_var = tk.StringVar()
        self.class_combo = ttk.Combobox(grid, textvariable=self.class_var,
                                        state="readonly", width=36)
        self.class_combo.grid(row=0, column=1, sticky="w", pady=4)
        self.class_combo.bind("<<ComboboxSelected>>",
                              lambda e: self._fill_builds())

        ttk.Label(grid, text="Build", width=16).grid(
            row=1, column=0, sticky="w", pady=4)
        self.build_ovr_var = tk.StringVar()
        self.build_combo = ttk.Combobox(grid, textvariable=self.build_ovr_var,
                                        state="readonly", width=36)
        self.build_combo.grid(row=1, column=1, sticky="w", pady=4)

        ttk.Label(grid, text="Priority", width=12).grid(
            row=0, column=2, sticky="w", padx=(24, 0), pady=4)
        self.prio_var = tk.StringVar()
        self.prio_combo = ttk.Combobox(
            grid, textvariable=self.prio_var, state="readonly", width=40,
            values=[label for _, label in PRIORITY_CHOICES])
        self.prio_combo.grid(row=0, column=3, sticky="w", pady=4)
        self.prio_combo.bind("<<ComboboxSelected>>",
                             lambda e: self._farm_state())

        ttk.Label(grid, text="Farm area", width=12).grid(
            row=1, column=2, sticky="w", padx=(24, 0), pady=4)
        self.farm_var = tk.StringVar()
        self._farm_choices = [(0, "Auto - by character level")] + [
            (a, _area_name(a)) for a in FARM_AREAS]
        self.farm_combo = ttk.Combobox(
            grid, textvariable=self.farm_var, state="readonly", width=40,
            values=[label for _, label in self._farm_choices])
        self.farm_combo.grid(row=1, column=3, sticky="w", pady=4)

        ttk.Label(grid, text="Fights", width=12).grid(
            row=3, column=0, sticky="w", pady=4)
        self.fight_var = tk.StringVar()
        self.fight_combo = ttk.Combobox(
            grid, textvariable=self.fight_var, state="readonly", width=60,
            values=[label for _, label in FIGHT_CHOICES])
        self.fight_combo.grid(row=3, column=1, columnspan=2, sticky="w",
                              pady=4)

        # quest pick (questing) and done/not done marks: the game's own
        # quest log is not read from memory yet (user, 18:47)
        ttk.Label(grid, text="Quest", width=16).grid(
            row=2, column=0, sticky="w", pady=4)
        self.quest_var = tk.StringVar()
        self.quest_combo = ttk.Combobox(grid, textvariable=self.quest_var,
                                        state="readonly", width=60)
        self.quest_combo.grid(row=2, column=1, columnspan=2, sticky="w",
                              pady=4)
        marks = ttk.Frame(grid)
        marks.grid(row=2, column=3, sticky="w", pady=4)
        ttk.Button(marks, text="Mark done",
                   command=lambda: self._mark_quest(True)).pack(side="left")
        ttk.Button(marks, text="Mark not done",
                   command=lambda: self._mark_quest(False)).pack(
            side="left", padx=6)
        ttk.Label(box, style="Muted.TLabel", wraplength=1000,
                  justify="left",
                  text="Quest: with Questing priority the bot does the "
                       "quest you pick first (any level), then carries on "
                       "in the game's order. The bot cannot read the game's "
                       "quest log yet -- use Mark done / Mark not done for "
                       "quests you finished yourself. Auto, Leveling and "
                       "Farming choose by character level.").pack(
            anchor="w", pady=(6, 0))

        foot = ttk.Frame(box)
        foot.pack(fill="x", pady=(10, 0))
        self.detected_label = ttk.Label(foot, text="Detected: --",
                                        style="Muted.TLabel")
        self.detected_label.pack(side="left")
        ttk.Button(foot, text="Apply strategy", style="Accent.TButton",
                   command=self._apply_strategy).pack(side="right")
        ttk.Button(foot, text="Back to auto",
                   command=self._strategy_auto).pack(side="right", padx=8)
        self._load_strategy()

    # strategy helpers ----------------------------------------------------
    def _detected(self):
        return getattr(self.engine, "character", None)

    def _class_choices(self) -> List[Tuple[str, str]]:
        from bot.build_id import CLASSES
        prof = self._detected()
        det = (CLASSES.get(prof.detected_class
                           if prof.detected_class is not None
                           else prof.class_id)
               if prof else None)
        auto = f"Auto - detected {det}" if det else "Auto - detect in game"
        return [("auto", auto)] + [(n, n) for n in CLASSES.values()]

    def _build_choices(self) -> List[Tuple[str, str]]:
        from bot.build_id import CLASS_IDS, builds_for
        prof = self._detected()
        auto = "Auto - detect from skill points"
        if prof and not prof.overridden:
            auto = f"Auto - detected {prof.build_name}"
        cls_key = self._key_of(self.class_var.get(), self._class_choices())
        if cls_key and cls_key != "auto":
            cid = CLASS_IDS.get(cls_key.lower())
            auto = f"Auto - best match for a {cls_key}"
        else:
            cid = (prof.detected_class if prof and prof.detected_class
                   is not None else (prof.class_id if prof else None))
        return [("auto", auto)] + [(b.key, b.name) for b in builds_for(cid)]

    @staticmethod
    def _key_of(label: str, choices) -> Optional[str]:
        return next((k for k, lab in choices if lab == label), None)

    @staticmethod
    def _label_of(key, choices) -> str:
        return next((lab for k, lab in choices if k == key), choices[0][1])

    def _fill_builds(self) -> None:
        choices = self._build_choices()
        self.build_combo.configure(values=[lab for _, lab in choices])
        if self._key_of(self.build_ovr_var.get(), choices) is None:
            self.build_ovr_var.set(choices[0][1])

    def _farm_state(self) -> None:
        prio = self._key_of(self.prio_var.get(), PRIORITY_CHOICES)
        self.farm_combo.configure(state="readonly" if prio == "farming"
                                  else "disabled")

    def _quest_choices(self) -> List[Tuple[str, str]]:
        out = [("auto", "Next in the game's order (recommended)")]
        try:
            rows = self.engine.quest_list()
        except Exception as exc:
            logger.debug("quest list: %s", exc)
            rows = []
        for key, act, title, done, can_do, failed in rows:
            tags = []
            if done:
                tags.append("done")
            elif not can_do:
                tags.append("bot can't do it yet")
            elif failed:
                tags.append(f"failed {failed}/3")
            out.append((key, f"Act {act}: {title}"
                        + (f"   [{', '.join(tags)}]" if tags else "")))
        return out

    def _fill_quests(self, keep: Optional[str] = None) -> None:
        choices = self._quest_choices()
        self.quest_combo.configure(values=[lab for _, lab in choices])
        key = keep or getattr(self.cfg, "quest_choice", "auto")
        self.quest_var.set(self._label_of(key, choices))

    def _mark_quest(self, done: bool) -> None:
        key = self._key_of(self.quest_var.get(), self._quest_choices())
        if not key or key == "auto":
            self._set_status("Pick a quest in the Quest list first.")
            return
        try:
            self.engine.set_quest_done(key, done)
        except Exception as exc:
            logger.error("Could not mark the quest: %s", exc)
            return
        self._fill_quests(keep=key)
        self._set_status(f"Quest marked {'done' if done else 'not done'}.")

    def _load_strategy(self) -> None:
        cc = self._class_choices()
        self.class_combo.configure(values=[lab for _, lab in cc])
        self.class_var.set(self._label_of(
            getattr(self.cfg, "class_override", "auto"), cc))
        bc = self._build_choices()
        self.build_combo.configure(values=[lab for _, lab in bc])
        self.build_ovr_var.set(self._label_of(
            getattr(self.cfg, "build_override", "auto"), bc))
        self.prio_var.set(self._label_of(getattr(self.cfg, "priority",
                                                 "auto"), PRIORITY_CHOICES))
        self.farm_var.set(self._label_of(getattr(self.cfg, "farm_area", 0),
                                         self._farm_choices))
        self.fight_var.set(self._label_of(getattr(self.cfg, "fight_policy",
                                                  "classic"), FIGHT_CHOICES))
        self._fill_quests()
        self._farm_state()

    def _strategy_auto(self) -> None:
        self.cfg.class_override = "auto"
        self.cfg.build_override = "auto"
        self.cfg.priority = "auto"
        self.cfg.farm_area = 0
        self.cfg.quest_choice = "auto"
        self._load_strategy()
        self._apply_strategy()

    def _apply_strategy(self) -> None:
        cls_key = self._key_of(self.class_var.get(), self._class_choices())
        build_key = self._key_of(self.build_ovr_var.get(),
                                 self._build_choices())
        prio = self._key_of(self.prio_var.get(), PRIORITY_CHOICES) or "auto"
        farm = self._key_of(self.farm_var.get(), self._farm_choices) or 0
        self.cfg.class_override = cls_key or "auto"
        self.cfg.build_override = build_key or "auto"
        self.cfg.priority = prio
        self.cfg.farm_area = int(farm) if prio == "farming" else 0
        self.cfg.fight_policy = self._key_of(
            self.fight_var.get(), FIGHT_CHOICES) or "classic"
        quest = self._key_of(self.quest_var.get(),
                             self._quest_choices()) or "auto"
        note = ""
        try:
            self.engine.choose_quest(quest)
            row = next((r for r in self.engine.quest_list()
                        if r[0] == quest), None)
            if row is not None and prio != "questing":
                note = " The quest pick is used with Questing priority."
            elif row is not None and not row[4]:
                note = (f" The bot cannot do {row[2]} yet; it goes on in "
                        "the game's order.")
            elif row is not None and row[3]:
                note = f" {row[2]} is marked done; mark it not done to redo."
        except Exception as exc:
            logger.error("Could not set the quest: %s", exc)
        self.cfg.quest_choice = quest
        logger.info("Strategy: class %s, build %s, priority %s, fights "
                    "%s%s",
                    self.cfg.class_override, self.cfg.build_override,
                    self.cfg.priority, self.cfg.fight_policy,
                    f", farm area {_area_name(self.cfg.farm_area)}"
                    if self.cfg.farm_area else "")
        try:
            self.engine.save_profile()
        except Exception as exc:
            logger.error("Could not save the profile: %s", exc)
        self.engine.reidentify()
        self._fill_quests()
        self._set_status("Strategy applied and saved. The bot uses it from "
                         "its next decision." + note)

    def _entry(self, parent, path: str, label: str, width: int = 10,
               tooltip: str = "") -> None:
        widget = LabelledEntry(parent, self.cfg, path, label, width, tooltip)
        widget.pack(fill="x", pady=2)
        self._entries.append(widget)

    # ---------------- Calibration ----------------

    def _tab_calibration(self, nb: ttk.Notebook) -> None:
        tab = ttk.Frame(nb, style="Page.TFrame", padding=(16, 14))
        nb.add(tab, text="Calibration")

        probe = ttk.LabelFrame(tab, text="PIXEL PROBE")
        probe.pack(fill="x")
        ttk.Label(probe, wraplength=1000, justify="left",
                  style="Muted.TLabel",
                  text="Hover the cursor over something in D2R and press "
                       "INSERT, or use the button. Logs position, RGB, HSV "
                       "and the minimap grid cell under the cursor.").pack(
            anchor="w")
        row0 = ttk.Frame(probe)
        row0.pack(anchor="w", pady=(6, 0))
        ttk.Button(row0, text="Probe cursor now",
                   command=self.engine.probe_cursor).pack(side="left")
        ttk.Button(row0, text="Run preflight check",
                   command=self._preflight).pack(side="left", padx=8)

        globes = ttk.LabelFrame(tab, text="GLOBE CALIBRATION")
        globes.pack(fill="x", pady=PAD)
        ttk.Label(globes, wraplength=1000, justify="left",
                  style="Muted.TLabel",
                  text="Only used when memory reading is off. Life and mana "
                       "are measured by lit-pixel count against a full-orb "
                       "reference. Stand at FULL life and mana, then press "
                       "this.").pack(anchor="w")
        ttk.Button(globes, text="Calibrate full globes (at 100%)",
                   command=self._calibrate_globes).pack(anchor="w",
                                                        pady=(6, 0))
        self.globe_label = ttk.Label(globes, text="", style="Muted.TLabel")
        self.globe_label.pack(anchor="w")

        rois = ttk.LabelFrame(tab, text="REGIONS OF INTEREST")
        rois.pack(fill="x")
        row = ttk.Frame(rois)
        row.pack(fill="x")
        self.roi_choice = tk.StringVar(value="hp_globe")
        ttk.Combobox(row, textvariable=self.roi_choice, width=20,
                     state="readonly",
                     values=["hp_globe", "mana_globe", "merc_hp", "belt_roi",
                             "minimap", "viewport", "inventory_grid",
                             "char_level_roi", "merc_panel",
                             "message_area"]).pack(side="left")
        ttk.Button(row, text="Pick region",
                   command=self._pick_roi).pack(side="left", padx=8)
        ttk.Button(row, text="Preview region",
                   command=self._preview_mask).pack(side="left")
        ttk.Button(row, text="Cancel pick",
                   command=self._cancel_pick).pack(side="left", padx=8)
        ttk.Label(rois, wraplength=1000, justify="left",
                  style="Muted.TLabel",
                  text="Done from INSIDE the game with INSERT, so it works "
                       "in fullscreen: press a button, switch to D2R, hover "
                       "the top-left corner and press INSERT, then the "
                       "bottom-right corner and press INSERT. A preview "
                       "window opens here (also saved in "
                       "diagnostics\\calibration).").pack(anchor="w",
                                                         pady=(6, 0))
        self.roi_label = ttk.Label(rois, text="", wraplength=1000,
                                   justify="left", style="Muted.TLabel")
        self.roi_label.pack(anchor="w", pady=(6, 0))

        tpl = ttk.LabelFrame(tab, text="TEMPLATES")
        tpl.pack(fill="both", expand=True, pady=PAD)
        row2 = ttk.Frame(tpl)
        row2.pack(fill="x")
        ttk.Label(row2, text="Name").pack(side="left")
        self.tpl_name = tk.StringVar()
        self.tpl_combo = ttk.Combobox(row2, textvariable=self.tpl_name,
                                      width=40,
                                      values=required_templates())
        self.tpl_combo.pack(side="left", padx=8)
        ttk.Button(row2, text="Capture (INSERT corners in game)",
                   command=self._capture_template).pack(side="left")
        ttk.Button(row2, text="Refresh list",
                   command=self._log_missing_templates).pack(side="left",
                                                             padx=8)
        ttk.Button(row2, text="Discover input offsets",
                   command=self._discover_input_offsets).pack(side="left",
                                                              padx=8)
        self.tpl_text = T.text(tpl, height=10, wrap="none")
        self.tpl_text.pack(fill="both", expand=True, pady=(8, 0))

    # ---------------- Progression ----------------

    def _tab_progression(self, nb: ttk.Notebook) -> None:
        tab = ttk.Frame(nb, style="Page.TFrame", padding=(16, 14))
        nb.add(tab, text="Progression")

        top = ttk.LabelFrame(tab, text="SKILL PLAN")
        top.pack(fill="x")
        row = ttk.Frame(top)
        row.pack(fill="x")
        ttk.Label(row, text="Plan").pack(side="left")
        self.build_var = tk.StringVar(value=self.cfg.build)
        ttk.Combobox(row, textvariable=self.build_var, width=14,
                     state="readonly",
                     values=list(SKILL_PLANS.keys())).pack(side="left",
                                                           padx=(8, 16))
        ttk.Label(row, text="Level").pack(side="left")
        self.level_var = tk.StringVar(value=str(self.cfg.character_level))
        ttk.Entry(row, textvariable=self.level_var, width=6).pack(
            side="left", padx=(8, 16))
        ttk.Label(row, text="Difficulty").pack(side="left")
        self.diff_var = tk.StringVar(value=self.cfg.difficulty)
        ttk.Combobox(row, textvariable=self.diff_var, width=12,
                     state="readonly",
                     values=["normal", "nightmare", "hell"]).pack(
            side="left", padx=(8, 16))
        ttk.Button(row, text="Apply", style="Accent.TButton",
                   command=self._apply_progression).pack(side="left")
        ttk.Label(top, style="Muted.TLabel", wraplength=1000,
                  justify="left",
                  text="With memory reading on, the level and unspent points "
                       "come from the game; the level here is only the "
                       "screen-reading fallback.").pack(anchor="w",
                                                        pady=(6, 0))

        self.autospend_var = tk.BooleanVar(
            value=self.engine.progression.auto_spend_points)
        spend = ttk.LabelFrame(tab, text="POINT ALLOCATION")
        spend.pack(fill="x", pady=PAD)
        ttk.Checkbutton(spend, text="Auto-spend skill and stat points",
                        variable=self.autospend_var,
                        command=self._toggle_autospend).pack(anchor="w")
        ttk.Label(spend, wraplength=1000, justify="left",
                  style="Warn.TLabel",
                  text="Points follow the Sorceress skill plan and every "
                       "click is confirmed in memory. The bot never spends "
                       "on another class or on a build that already went "
                       "its own way.").pack(anchor="w", pady=(4, 0))

        stage = ttk.LabelFrame(tab, text="CAMPAIGN STAGE (SCREEN ROUTES)")
        stage.pack(fill="both", expand=True)
        self.stage_list = T.listbox(stage, height=14)
        self.stage_list.pack(side="left", fill="both", expand=True)
        scroll = ttk.Scrollbar(stage, command=self.stage_list.yview)
        scroll.pack(side="left", fill="y")
        self.stage_list.config(yscrollcommand=scroll.set)
        for i, st in enumerate(self.engine.campaign):
            suffix = (f"  (farm to level {st.farm_until_level})"
                      if st.farm_loop else "")
            self.stage_list.insert("end", f"{i:3d}  {st.label}{suffix}")
        side = ttk.Frame(stage)
        side.pack(side="left", fill="y", padx=PAD)
        ttk.Button(side, text="Jump to selected",
                   command=self._jump_stage).pack(pady=2, anchor="w")
        self.plan_text = T.text(side, width=36, height=12)
        self.plan_text.pack(pady=8)

    # ---------------- Pickit ----------------

    def _tab_pickit(self, nb: ttk.Notebook) -> None:
        tab = ttk.Frame(nb, style="Page.TFrame", padding=(16, 14))
        nb.add(tab, text="Pickit")
        d2a = ttk.LabelFrame(tab, text="D2_AGENT PICKIT (memory loot)")
        d2a.pack(fill="x", pady=(0, PAD))
        ttk.Label(d2a, wraplength=1100, justify="left",
                  style="PageMuted.TLabel",
                  text="Name of a profile imported with tools/import_d2agent_"
                       "pickit.py (NOT STRICT, STRICT, VERY STRICT). It then "
                       "decides gear, runes, gems and charms; gold, potions "
                       "and upgrades for you and your merc are still picked. "
                       "Leave empty for the bot's own rules. Save settings "
                       "to apply.").pack(anchor="w")
        self._entry(d2a, "pickit.d2agent_profile", "Profile", width=24)
        ttk.Label(d2a, wraplength=1100, justify="left",
                  style="PageMuted.TLabel",
                  text="Bot's own rules (`pickit/classes/<class>.json`, "
                       "`pickit/farming.json`): 'auto' / 'leveling' uses "
                       "your class list for your level tier (early 1-24, "
                       "mid 25-59, endgame 60+); 'farming' uses the "
                       "multi-class list for all 8 classes.").pack(anchor="w")
        self._entry(d2a, "pickit.mode", "Rules", width=16)
        ru = ttk.LabelFrame(tab, text="RUNES (memory loot list)")
        ru.pack(fill="x", pady=(0, PAD))
        ttk.Label(ru, wraplength=1100, justify="left",
                  style="PageMuted.TLabel",
                  text="Runes to pick up: codes r01 (El) .. r33 (Zod), "
                       "numbers 1..33 or rune names (El..Zod), ranges like "
                       "r01-r33 or Lem-Zod, 'all' for every rune. Empty = "
                       "no rune. Every rune is picked unless the list leaves "
                       "it out (the RotW Runes stash tab stacks them). Saved "
                       "to pickit/runes.json next to the app.").pack(anchor="w")
        ru_row = ttk.Frame(ru, style="Page.TFrame")
        ru_row.pack(fill="x", pady=2)
        self.runes_var = tk.StringVar(value=self._runes_text())
        ttk.Entry(ru_row, textvariable=self.runes_var,
                  width=72).pack(side="left")
        ttk.Button(ru_row, text="Save runes", style="Accent.TButton",
                   command=self._save_runes).pack(side="left", padx=8)
        ttk.Button(ru_row, text="All runes",
                   command=lambda: self.runes_var.set("r01-r33")).pack(
                       side="left")
        cube = ttk.LabelFrame(tab, text="HORADRIC CUBE")
        cube.pack(fill="x", pady=(0, PAD))
        ttk.Label(cube, wraplength=1100, justify="left",
                  style="PageMuted.TLabel",
                  text="Cubed at the stash (Gems tab cube section), in town "
                       "before stashing. A stashed cube is taken into the "
                       "bag for it and put back after. "
                       "Quest recipes: Horadric Staff, Khalim's Will. Gems: "
                       "3 -> next grade, up to the top grade (chipped, "
                       "flawed, normal, flawless, perfect). Runes: 3 -> "
                       "next, up to rune number 2-10 (Eld..Thul); 0 = "
                       "never. Save settings to apply.").pack(anchor="w")
        self._entry(cube, "cube.quest_recipes", "Quest recipes", width=8)
        self._entry(cube, "cube.upgrade_gems", "Upgrade gems", width=8)
        self._entry(cube, "cube.gem_top_grade", "Top gem grade", width=12)
        self._entry(cube, "cube.gem_keep", "Keep of each gem", width=8)
        self._entry(cube, "cube.rune_top", "Top rune number", width=8)
        ttk.Label(tab, wraplength=1100, justify="left", style="PageMuted.TLabel",
                  text="Screen-reading pickit (used when memory reading is "
                       "off). One rule per line; fields are [quality] "
                       "[width] [height] [distance]. Highest matching "
                       "[priority] wins.").pack(anchor="w")
        self.rule_text = T.text(tab, wrap="none", height=22)
        self.rule_text.pack(fill="both", expand=True, pady=PAD)
        path = self.engine.pickit.rules_path
        try:
            with open(path, "r", encoding="utf-8") as fh:
                self.rule_text.insert("1.0", fh.read())
        except Exception:
            self.rule_text.insert("1.0", DEFAULT_RULES)
        row = ttk.Frame(tab, style="Page.TFrame")
        row.pack(fill="x")
        ttk.Button(row, text="Save and reload rules", style="Accent.TButton",
                   command=self._save_rules).pack(side="left")
        ttk.Button(row, text="Restore defaults",
                   command=lambda: (self.rule_text.delete("1.0", "end"),
                                    self.rule_text.insert("1.0", DEFAULT_RULES))
                   ).pack(side="left", padx=8)
        ttk.Button(row, text="Test sweep now (dry run safe)",
                   command=self._test_sweep).pack(side="left")

    def _runes_text(self) -> str:
        """The pickit rune list as shown in the Pickit tab."""
        try:
            from bot.diagnostics import app_dir
            from bot.pickit_rules import (RUNE_CODES, format_rune_list,
                                          rune_keep_allowed)
            allowed = rune_keep_allowed(app_dir())
            if allowed is None:
                allowed = set(RUNE_CODES)
            return format_rune_list(sorted(allowed))
        except Exception:
            return "r01-r33"

    def _save_runes(self) -> None:
        from bot.diagnostics import app_dir
        from bot.pickit_rules import (RUNE_CODES, format_rune_list,
                                      parse_rune_list, save_rune_list)
        text = self.runes_var.get().strip()
        if text.lower() == "none":
            text = ""
        try:
            codes = parse_rune_list(text)
        except ValueError as exc:
            messagebox.showerror("Runes", str(exc), parent=self)
            return
        try:
            path = save_rune_list(codes, app_dir())
        except Exception as exc:
            messagebox.showerror("Runes", f"could not save: {exc}",
                                 parent=self)
            return
        self.runes_var.set(format_rune_list(codes))
        self._set_status(
            f"Rune list saved: {len(codes)} of {len(RUNE_CODES)} runes "
            f"({path}). Takes effect on the next loot sweep.")

    # ---------------- Log ----------------

    def _tab_log(self, nb: ttk.Notebook) -> None:
        tab = ttk.Frame(nb, style="Page.TFrame", padding=(16, 14))
        nb.add(tab, text="Log")
        body = ttk.Frame(tab, style="Page.TFrame")
        body.pack(fill="both", expand=True)
        self.log_text = T.text(body, wrap="none")
        scroll = ttk.Scrollbar(body, command=self.log_text.yview)
        scroll.pack(side="right", fill="y")
        self.log_text.pack(side="left", fill="both", expand=True)
        self.log_text.config(yscrollcommand=scroll.set)
        self.log_text.tag_configure("warn", foreground=T.AMBER)
        self.log_text.tag_configure("err", foreground=T.RED)
        self.log_text.tag_configure("good", foreground=T.GOLD)
        row = ttk.Frame(tab, style="Page.TFrame")
        row.pack(fill="x", pady=(8, 0))
        self.autoscroll = tk.BooleanVar(value=True)
        ttk.Checkbutton(row, text="Auto-scroll", style="Page.TCheckbutton",
                        variable=self.autoscroll).pack(side="left")
        ttk.Button(row, text="Clear", style="Small.TButton",
                   command=lambda: self.log_text.delete("1.0", "end")
                   ).pack(side="left", padx=8)

    # ---------------- AI Assistant ----------------

    # ---------------- Onboard AI Brain ----------------

    def _tab_ai(self, nb: ttk.Notebook) -> None:
        tab = ttk.Frame(nb, style="Page.TFrame", padding=(16, 14))
        nb.add(tab, text="AI Brain")

        top = ttk.LabelFrame(
            tab, text="ONBOARD ADAPTIVE AI BRAIN  //  logs/ai_brain.json"
        )
        top.pack(fill="x")
        top_left = ttk.Frame(top)
        top_left.pack(side="left", fill="both", expand=True)
        self.rl_status_label = ttk.Label(
            top_left, style="Muted.TLabel", wraplength=820, justify="left",
            text="Adaptive RL Learner: 0 updates | avg reward: 0.00 | "
                 "top stance: balanced | gear eff: 0% | town avg: 0.0s")
        self.rl_status_label.pack(anchor="w", pady=(0, 10))
        btns = ttk.Frame(top_left)
        btns.pack(fill="x", anchor="sw")
        ttk.Button(btns, text="Refresh", style="Accent.TButton",
                   command=self._refresh_brain_tab).pack(side="left")
        ttk.Button(btns, text="Save Brain", style="Small.TButton",
                   command=self._save_brain).pack(side="left", padx=(8, 0))
        ttk.Button(btns, text="Reset Brain", style="Danger.TButton",
                   command=self._reset_brain).pack(side="left", padx=(8, 0))

        banner_img = self._load_asset("banner", "twizted_banner.png")
        if banner_img is not None:
            art_box = ttk.Frame(top)
            art_box.pack(side="right", padx=(16, 0))
            tk.Label(art_box, image=banner_img, bg=T.SURFACE, bd=0).pack()

        dbg = ttk.LabelFrame(
            tab,
            text="LEARNED STANCES, AREA YIELDS, GEAR EFFICIENCY & TOWN TELEMETRY",
        )
        dbg.pack(fill="both", expand=True, pady=PAD)
        self.ai_brain_text = T.text(dbg, wrap="word", height=20)
        self.ai_brain_text.pack(side="left", fill="both", expand=True)
        scroll = ttk.Scrollbar(dbg, command=self.ai_brain_text.yview)
        scroll.pack(side="right", fill="y")
        self.ai_brain_text.config(yscrollcommand=scroll.set)
        self._refresh_brain_tab()

    def _refresh_brain_tab(self) -> None:
        learner = getattr(self.engine, "learner", None)
        if learner is None or not hasattr(self, "ai_brain_text"):
            return
        try:
            report = learner.detailed_report()
            self.ai_brain_text.delete("1.0", "end")
            self.ai_brain_text.insert("1.0", report)
        except Exception:
            pass

    def _save_brain(self) -> None:
        learner = getattr(self.engine, "learner", None)
        if learner is not None:
            learner.save()
            self._set_status("Saved onboard AI brain to logs/ai_brain.json.")
            self._refresh_brain_tab()

    def _reset_brain(self) -> None:
        learner = getattr(self.engine, "learner", None)
        if learner is None:
            return
        if messagebox.askyesno(
            "Reset AI Brain",
            "Reset all learned combat stances, area yields, gear outcomes, "
            "and town NPC offsets in logs/ai_brain.json?",
        ):
            learner.reset()
            self._set_status("AI brain reset to clean baseline.")
            self._refresh_brain_tab()


    def _build_statusbar(self) -> None:
        bar = ttk.Frame(self, style="Status.TFrame")
        bar.pack(fill="x", side="bottom", before=self.nb)
        self.status = ttk.Label(bar, anchor="w", style="Status.TLabel")
        self.status.pack(side="left", fill="x", expand=True)
        ttk.Label(
            bar,
            text="[HOME] START/PAUSE   ·   [INSERT] PROBE   ·   [END] KILL",
            style="StatusHint.TLabel",
            anchor="e",
        ).pack(side="right")
        tk.Frame(self, bg=T.BORDER_EMBER, height=1).pack(
            fill="x", side="bottom", before=self.nb
        )
        self._set_status("Ready. Dry run is ON -- no input will be sent."
                         if self.cfg.dry_run else "Ready.")

    def _set_status(self, text: str) -> None:
        self.status.configure(text=text)

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------

    def _start(self) -> None:
        if (not self.cfg.dry_run and self.cfg.hp_globe_full_pixels == 0
                and not getattr(self.cfg, "memory_offline_confirmed", False)):
            if not messagebox.askyesno(
                    "Globes not calibrated",
                    "Memory reading is off and the life and mana globes "
                    "have not been calibrated, so the chicken may fire late."
                    "\n\nStart anyway?"):
                return
        self._apply()
        self.engine.start()
        self._set_status("Running.")

    def _pause(self) -> None:
        self.engine.pause()
        self._set_status("Paused.")

    def _kill(self) -> None:
        if messagebox.askyesno("Kill switch",
                               "Release all input and exit immediately?"):
            self.engine.kill()

    def _toggle_dry(self) -> None:
        enabled = self.dry_var.get()
        self.engine.set_dry_run(enabled)
        if not enabled:
            messagebox.showwarning(
                "Dry run disabled",
                "The bot will now move your mouse and press keys.\n\n"
                "Kill switch: END or PAUSE.")
        self._set_status("Dry run ON -- no input sent." if enabled
                         else "LIVE -- input is being sent.")

    def _cancel_rejoin(self) -> None:
        self.engine.cancel_chicken_countdown()
        self._hide_rejoin_overlay()
        self._set_status("Rejoin cancelled -- parked at the menu.")

    def _show_rejoin_overlay(self, secs: int) -> None:
        win = getattr(self, "_rejoin_overlay", None)
        if win is None or not win.winfo_exists():
            win = tk.Toplevel(self)
            self._rejoin_overlay = win
            win.overrideredirect(True)
            win.attributes("-topmost", True)
            win.configure(bg=T.BG, highlightbackground=T.ACCENT,
                          highlightthickness=2)
            sw = self.winfo_screenwidth()
            w, h = 320, 56
            win.geometry(f"{w}x{h}+{(sw - w) // 2}+18")
            frm = tk.Frame(win, bg=T.BG, padx=12, pady=8)
            frm.pack(fill="both", expand=True)
            self._rejoin_lbl = tk.Label(
                frm, text="", font=T.FONT_BOLD, bg=T.BG, fg=T.AMBER)
            self._rejoin_lbl.pack(side="left")
            ttk.Button(frm, text="Cancel", style="Danger.TButton",
                       command=self._cancel_rejoin).pack(side="right")
        self._rejoin_lbl.configure(text=f"AUTO REJOIN IN {secs}s...")

    def _hide_rejoin_overlay(self) -> None:
        win = getattr(self, "_rejoin_overlay", None)
        if win is not None:
            try:
                if win.winfo_exists():
                    win.destroy()
            except tk.TclError:
                pass
            self._rejoin_overlay = None

    def _clear_session_finds(self) -> None:
        self.engine.valuables.clear_session()
        self._set_status(
            "Session valuable finds cleared (saved history file preserved).")

    def _open_finds_file(self) -> None:
        path = os.path.abspath(self.engine.valuables.path)
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        if not os.path.exists(path):
            try:
                with open(path, "a", encoding="utf-8"):
                    pass
            except OSError as exc:
                messagebox.showerror("Valuable finds",
                                     f"Could not create {path}: {exc}")
                return
        opener = getattr(os, "startfile", None)
        if callable(opener):
            try:
                opener(path)
                self._set_status(f"Opened {path}")
                return
            except OSError as exc:
                messagebox.showerror("Valuable finds",
                                     f"Could not open {path}: {exc}")
                return
        messagebox.showinfo("Valuable finds file", f"Saved at:\n{path}")

    @staticmethod
    def _finds_tag(rec: dict) -> str:
        why = rec.get("why", "")
        q = rec.get("quality", "")
        if q == "Unique":
            return "unique"
        if q == "Set":
            return "set"
        if "rune" in why:
            return "rune"
        return "other"

    def _show_finds_history(self) -> None:
        existing = getattr(self, "_history_win", None)
        if existing is not None:
            try:
                if existing.winfo_exists():
                    existing.deiconify()
                    existing.lift()
                    existing.focus_force()
                    if callable(getattr(self, "_history_refresh", None)):
                        self._history_refresh()
                    return
            except tk.TclError:
                pass

        win = tk.Toplevel(self)
        self._history_win = win
        win.title("TWIZTED BOT  —  Saved Valuable Finds History")
        win.geometry("920x520")
        win.minsize(720, 380)
        win.configure(bg=T.PAGE_BG)
        T.apply_dark_titlebar(win)

        top = ttk.Frame(win, style="Page.TFrame", padding=(14, 10))
        top.pack(fill="x")
        ttk.Label(top, text="SAVED HISTORICAL FINDS",
                  style="PageCard.TLabel").pack(side="left")
        count_lbl = ttk.Label(top, text="", style="PageMuted.TLabel")
        count_lbl.pack(side="right")

        body = ttk.Frame(win, style="Page.TFrame", padding=(14, 0))
        body.pack(fill="both", expand=True)
        cols = (("time", "Timestamp", 145), ("char", "Character", 110),
                ("lvl", "Lvl", 48), ("item", "Item", 230),
                ("area", "Area", 140), ("why", "Why", 170))
        tree = ttk.Treeview(body, columns=[c[0] for c in cols],
                            show="headings", selectmode="browse")
        for key, title, width in cols:
            tree.heading(key, text=title, anchor="w")
            tree.column(key, width=width, minwidth=40, anchor="w",
                        stretch=key in ("item", "area", "why"))
        for tag, colour in (("unique", T.GOLD), ("set", T.GREEN),
                            ("rune", T.ACCENT), ("other", T.FG)):
            tree.tag_configure(tag, foreground=colour)
        bar = ttk.Scrollbar(body, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=bar.set)
        tree.pack(side="left", fill="both", expand=True)
        bar.pack(side="right", fill="y")

        def populate() -> None:
            tree.delete(*tree.get_children())
            recs = self.engine.valuables.read_history(500)
            total = self.engine.valuables.history_count()
            for rec in recs:
                tree.insert("", "end", tags=(self._finds_tag(rec),), values=(
                    rec.get("t", ""), rec.get("character", ""),
                    rec.get("char_level", ""), rec.get("item", ""),
                    rec.get("area", ""), rec.get("why", "")))
            count_lbl.configure(
                text=f"Showing {len(recs)} of {total} saved find(s) in "
                     f"{self.engine.valuables.path}")

        self._history_refresh = populate
        populate()

        foot = ttk.Frame(win, style="Page.TFrame", padding=(14, 10))
        foot.pack(fill="x")
        ttk.Button(foot, text="Refresh", style="Small.TButton",
                   command=populate).pack(side="left")
        ttk.Button(foot, text="Open log file", style="Small.TButton",
                   command=self._open_finds_file).pack(side="left", padx=8)
        ttk.Button(foot, text="Close", style="Small.TButton",
                   command=win.destroy).pack(side="right")

    def _apply(self) -> None:
        for widget in self._entries:
            widget.commit()
        from bot.config import fix_belt_keys
        fix_belt_keys(self.cfg.belt)
        self.cfg.combat.use_cta = self.cta_var.get()
        self.cfg.combat.use_energy_shield = self.es_var.get()
        self.cfg.dry_run = self.dry_var.get()
        self.engine.input.dry_run = self.cfg.dry_run
        logger.info("Settings applied")
        self._set_status("Settings applied.")

    def _apply_progression(self) -> None:
        self.cfg.build = self.build_var.get()
        self.cfg.difficulty = self.diff_var.get()
        try:
            self.cfg.character_level = max(1, min(99, int(self.level_var.get())))
        except ValueError:
            pass
        self.engine.progression.plan = SKILL_PLANS[self.cfg.build]()
        self.engine.progression.spent_through_level = 0
        self._refresh_plan()
        logger.info("Build=%s level=%d difficulty=%s", self.cfg.build,
                    self.cfg.character_level, self.cfg.difficulty)

    def _toggle_autospend(self) -> None:
        value = self.autospend_var.get()
        self.engine.progression.auto_spend_points = value
        self.cfg.auto_spend_points = value
        if value:
            messagebox.showwarning(
                "Auto-spend enabled",
                "Misplaced skill points cannot be undone without one of the "
                "limited respecs. The bot confirms every click in memory and "
                "only follows the Sorceress plan.")

    def _jump_stage(self) -> None:
        sel = self.stage_list.curselection()
        if sel:
            self.engine.set_stage(sel[0])
            self._set_status(f"Stage -> {self.engine.campaign[sel[0]].label}")

    def _refresh_plan(self) -> None:
        self.plan_text.delete("1.0", "end")
        self.plan_text.insert("1.0", "Next skill points:\n")
        for line in self.engine.progression.plan_summary(
                self.cfg.character_level, lookahead=10):
            self.plan_text.insert("end", f"  {line}\n")

    def _preflight(self) -> None:
        def work():
            problems = self.engine.preflight()
            if not problems:
                logger.info("Preflight clean -- nothing blocking a run.")
        threading.Thread(target=work, daemon=True).start()

    def _calibrate_globes(self) -> None:
        result = self.engine.calibrate_globes()
        self.globe_label.configure(
            text=f"full life = {result['hp']} px, "
                 f"full mana = {result['mana']} px")

    def _pick_roi(self) -> None:
        name = self.roi_choice.get()
        self.roi_label.configure(
            text=self.engine.arm_corner_capture(name, "roi"))

    def _preview_mask(self) -> None:
        name = self.roi_choice.get()
        self.roi_label.configure(
            text=self.engine.arm_corner_capture(name, "preview"))

    def _cancel_pick(self) -> None:
        self.engine.cancel_corner_capture()
        self.roi_label.configure(text="Pick cancelled. INSERT probes again.")

    def _capture_template(self) -> None:
        name = self.tpl_name.get().strip()
        if not name:
            messagebox.showinfo("Template", "Pick or type a template name.")
            return
        self.roi_label.configure(
            text=self.engine.arm_corner_capture(name, "template"))

    def _show_calibration_result(self, info: Dict[str, object]) -> None:
        """Open the preview PNG in a window of our own (Tk reads PNG itself,
        no OpenCV window that could hide behind the fullscreen game)."""
        text = (f"{info.get('name')} ({info.get('kind')}): "
                f"{info.get('roi')}")
        if "lit_pct" in info:
            text += f"  mask lit {info['lit_pct']}%"
        self.roi_label.configure(text=text)
        try:
            win = tk.Toplevel(self)
            win.title(f"Calibration: {info.get('name')}")
            win.configure(bg=T.PAGE_BG)
            T.apply_dark_titlebar(win)
            img = tk.PhotoImage(file=str(info["path"]))
            label = ttk.Label(win, image=img)
            label.image = img                      # keep a reference
            label.pack()
            ttk.Label(win, text=text, style="PageMuted.TLabel").pack(
                anchor="w", padx=8, pady=6)
            win.attributes("-topmost", True)
        except Exception as exc:
            logger.error("Could not open the preview window (%s); the image "
                         "is at %s", exc, info.get("path"))

    def _log_missing_templates(self) -> None:
        self.engine.templates.reload()
        missing = self.engine.missing_templates()
        have = self.engine.templates.names()
        self.tpl_text.delete("1.0", "end")
        self.tpl_text.insert("end", f"Captured ({len(have)}):\n")
        for name in have:
            self.tpl_text.insert("end", f"  [x] {name}\n")
        self.tpl_text.insert("end", f"\nMissing ({len(missing)}) -- only "
                                    f"the screen-reading routes need these; "
                                    f"memory navigation does not:\n")
        for name in missing:
            self.tpl_text.insert("end", f"  [ ] {name}\n")

    def _discover_input_offsets(self) -> None:
        """Discover input offsets (key state, mouse position) for memory-based
        input injection. Uses the already-attached game handle from the engine."""
        def work():
            try:
                from bot.memory.input_inject import discover_input_offsets
                
                # Use the engine's existing attached handle (already verified)
                handle = getattr(self.engine, 'game', None)
                if handle is None:
                    raise RuntimeError("Bot is not attached to the game. Start the bot with memory enabled first.")
                
                module = handle.main_module
                result = discover_input_offsets(handle, module.base, min_key_score=0.7)
                key_candidates = result.get("key_state", [])
                mouse_candidates = result.get("mouse_xy", [])
                
                msg_lines = []
                if key_candidates:
                    best = key_candidates[0]
                    msg_lines.append(f"Key state: 0x{best['addr']:X} (score {best['score']:.2f})")
                else:
                    msg_lines.append("No key state buffer found")
                    
                if mouse_candidates:
                    best = mouse_candidates[0]
                    msg_lines.append(f"Mouse X: 0x{best['x_addr']:X}, Y: 0x{best['y_addr']:X}")
                else:
                    msg_lines.append("No mouse position found")
                
                if key_candidates and mouse_candidates:
                    msg_lines.append("Input offsets discovered (saved for "
                                     "reference; memory input injection is "
                                     "disabled in this build, so no write "
                                     "handle is opened)")
                    # Save input offsets into profiles/offsets.json
                    from bot.memory.offsets import OffsetProfile, InputLayout
                    import os
                    path = os.path.join("profiles", "offsets.json")
                    profile = OffsetProfile.load(path)
                    if profile is None:
                        profile = OffsetProfile()
                    if key_candidates:
                        profile.input.key_state_addr = key_candidates[0]["addr"]
                    if mouse_candidates:
                        profile.input.mouse_x_addr = mouse_candidates[0]["x_addr"]
                        profile.input.mouse_y_addr = mouse_candidates[0]["y_addr"]
                    profile.save(path)
                    msg_lines.append(f"Saved input offsets to {path}")
                    # No injector is attached here: it would need the game
                    # opened with PROCESS_VM_WRITE and InputController never
                    # routes input to it (_use_memory_inject is off).
                else:
                    msg_lines.append("Input offsets incomplete -- memory input injection unavailable")

                show("\n".join(msg_lines) + "\n")
            except Exception as exc:
                show(f"Input offset discovery failed: {exc}\n")

        def show(text: str) -> None:
            # Tk widgets may only be touched from the GUI thread; this runs
            # on the worker, so hand the update to the Tk event loop.
            def apply() -> None:
                self.tpl_text.delete("1.0", "end")
                self.tpl_text.insert("end", text)
            try:
                self.after(0, apply)
            except Exception:
                pass

        threading.Thread(target=work, daemon=True).start()

    def _save_rules(self) -> None:
        path = self.engine.pickit.rules_path
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(self.rule_text.get("1.0", "end"))
        self.engine.pickit.reload_rules()
        count = len(load_rules(path))
        self._set_status(f"{count} pickit rules loaded.")

    def _test_sweep(self) -> None:
        def work():
            picked = self.engine.pickit.sweep()
            logger.info("Test sweep picked %d item(s)", picked)
        threading.Thread(target=work, daemon=True).start()

    def _save(self) -> None:
        self._apply()
        self.engine.save_profile()
        self._set_status(f"Saved {self.engine.profile_path}")

    def _load(self) -> None:
        path = filedialog.askopenfilename(
            initialdir="profiles", filetypes=[("JSON", "*.json")])
        if not path:
            return
        try:
            self.engine.cfg = BotConfig.load(path)
            messagebox.showinfo("Profile",
                                "Loaded. Restart the app so every subsystem "
                                "picks up the new values.")
        except Exception as exc:
            messagebox.showerror("Profile", f"Could not load: {exc}")

    def _clear_alerts(self) -> None:
        self.engine.alerts.clear()
        self._hide_banner()

    def _wheel(self, event) -> None:
        """Mouse wheel scrolls the scrollable page under the pointer."""
        w = self.winfo_containing(event.x_root, event.y_root)
        while w is not None:
            if isinstance(w, T.ScrollFrame):
                w.canvas.yview_scroll(int(-event.delta / 120), "units")
                return
            if isinstance(w, (tk.Text, tk.Listbox, ttk.Treeview)):
                return                  # these scroll themselves
            w = w.master

    def _on_close(self) -> None:
        try:
            self.engine.stop()
        finally:
            self.destroy()

    # ------------------------------------------------------------------
    # Polling: the only place widgets are written
    # ------------------------------------------------------------------

    def _poll(self) -> None:
        try:
            self._repaint()
        except Exception as exc:                        # never kill the loop
            print("GUI repaint error:", exc)
        self.after(250, self._poll)

    def _bring_to_front(self) -> None:
        try:
            self.deiconify()
            self.lift()
            self.attributes("-topmost", True)
            self.after(400, lambda: self.attributes("-topmost", False))
            self.focus_force()
        except tk.TclError:
            pass

    def _repaint_header(self, dash: dict) -> None:
        eng = self.engine
        paused = bool(eng.is_running and eng.is_paused)
        if paused and not getattr(self, "_was_paused", False):
            # the bot holds mouse and keyboard while it runs: when it is
            # paused (PAUSE/HOME in game), bring the panel to the front
            self._bring_to_front()
        self._was_paused = paused
        if eng.is_running and eng.is_paused:
            text, bg, fg, bdr = "PAUSED", T.AMBER_BG, T.AMBER, T.AMBER_BORDER
        elif eng.is_running:
            text, bg, fg, bdr = "RUNNING", T.GREEN_BG, T.GREEN, T.GREEN_BORDER
        else:
            text, bg, fg, bdr = "STOPPED", T.RAISED, T.MUTED, T.BORDER_STEEL
        self.state_pill.configure(
            text=text, bg=bg, fg=fg, highlightbackground=bdr
        )
        live = not self.cfg.dry_run
        self.mode_pill.configure(
            text="LIVE INPUT" if live else "DRY RUN",
            bg=T.RED_BG if live else T.CYAN_BG,
            fg=T.RED if live else T.CYAN,
            highlightbackground=T.RED_BORDER if live else T.CYAN_BORDER,
        )
        detail = eng.state.name.replace("_", " ").upper()

        # Chicken countdown: show remaining time, header button, and topmost overlay
        in_countdown = (eng.state.name == "CHICKEN_COUNTDOWN"
                        and eng._chicken_deadline is not None)
        if in_countdown:
            remaining = max(0.0, eng._chicken_deadline - time.monotonic())
            secs = int(remaining) + 1
            detail += f" - {secs}s"
            self.btn_cancel_rejoin.pack(side="left", padx=(8, 0))
            self._show_rejoin_overlay(secs)
        else:
            self.btn_cancel_rejoin.pack_forget()
            self._hide_rejoin_overlay()

        self.state_detail.configure(text=detail)
        if dash.get("name") or dash.get("class"):
            self.subtitle.configure(text=(
                f"{dash.get('name') or '?'}  ·  "
                f"Lv {dash.get('level')} {dash.get('class')} · "
                f"{dash.get('build')}"))

    def _repaint_dashboard(self, dash: dict) -> None:
        data = self.engine.state_data
        for (bar, label), value in ((self.hp_bar, data.hp_pct),
                                    (self.mana_bar, data.mana_pct)):
            bar["value"] = value
            label.configure(text=f"{value:.0f}%")
        self._repaint_merc(dash.get("merc"), data.merc_hp_pct)
        self.quick_labels["potions"].configure(text=str(data.potions_drunk))
        self.quick_labels["chickens"].configure(text=str(data.chicken_count))
        learner = getattr(self.engine, "learner", None)
        if learner is not None and hasattr(self, "rl_status_label"):
            s = learner.summary()
            imps = s.get("improvements") or []
            imp_txt = f" | {imps[0]}" if imps else ""
            self.rl_status_label.configure(
                text=(f"Adaptive RL Learner: {s['updates']} updates "
                      f"({s['episodes']} episodes) | "
                      f"avg reward: {s['avg_reward']:+.2f} | "
                      f"top stance: {s['top_stance']} | "
                      f"areas: {s['areas_tracked']} | "
                      f"gear eff: {s.get('gear_efficiency_pct', 0.0):.0f}% | "
                      f"town avg: {s.get('avg_town_sec', 0.0):.1f}s{imp_txt}"))
            now_t = time.monotonic()
            if now_t - getattr(self, "_last_brain_refresh", 0.0) >= 2.0:
                self._last_brain_refresh = now_t
                self._refresh_brain_tab()

        build = dash.get("build") or "--"
        if dash.get("overridden"):
            build += "  (your override)"
        elif dash.get("confidence"):
            build += f"  ({dash['confidence']:.0%} sure)"
        prio = dash.get("priority", "auto")
        values = {
            "name": dash.get("name") or "--",
            "class": dash.get("class") or "--",
            "build": build,
            "level": str(dash.get("level") or self.cfg.character_level),
            "area": dash.get("area") or "--",
            "objective": dash.get("objective") or "--",
            "priority": "Auto (bot decides)" if prio == "auto"
            else (f"Questing: {_quest_title(dash.get('quest_choice'))}"
                  if prio == "questing" and dash.get("quest_choice")
                  not in (None, "", "auto") else prio.title()),
            "gear": dash.get("gear") or "--",
        }
        for key, val in values.items():
            self.char_labels[key].configure(text=val)

        session = self.engine.session
        stats = self.engine.stats
        minutes, seconds = divmod(int(session.uptime_sec), 60)
        hours, minutes = divmod(minutes, 60)
        self.stat_labels["state"].configure(
            text=self.engine.state.name.replace("_", " ").title())
        self.stat_labels["uptime"].configure(
            text=f"{hours:02d}:{minutes:02d}:{seconds:02d}")
        self.stat_labels["runs"].configure(
            text=f"{session.runs_completed} / {session.runs_started}")
        self.stat_labels["items"].configure(text=str(stats.items_picked))
        self.stat_labels["finds"].configure(
            text=str(len(self.engine.valuables.items)))
        self.stat_labels["bosses"].configure(text=str(stats.bosses_killed))
        self.stat_labels["step"].configure(text=stats.current_step or "--")

    def _repaint_merc(self, m: Optional[dict], pct: float) -> None:
        bar, label = self.merc_bar
        if not m or not m.get("present"):
            dead = bool(m and m.get("dead"))
            bar["value"] = 0
            label.configure(text="dead" if dead else "--")
            self.merc_labels["kind"].configure(
                text="DEAD - resurrect in town" if dead else "none seen")
            for key in ("res", "right_hand", "head", "torso", "left_hand"):
                self.merc_labels[key].configure(text="--")
            return
        mx = m.get("maxlife") or 0
        value = 100.0 * m.get("life", 0) / mx if mx else pct
        bar["value"] = value
        label.configure(text=f"{m.get('life', 0)}/{mx}" if mx
                        else f"{value:.0f}%")
        self.merc_labels["kind"].configure(
            text=f"{m.get('kind')}, level {m.get('level')}")
        fr, co, li, po = (m.get("resists") or [0, 0, 0, 0])[:4]
        self.merc_labels["res"].configure(
            text=f"F {fr}  C {co}  L {li}  P {po}")
        gear = m.get("gear") or {}
        for key in ("right_hand", "head", "torso", "left_hand"):
            self.merc_labels[key].configure(text=gear.get(key, "nothing"))

    def _repaint_tables(self) -> None:
        vals = self.engine.valuables
        hc = vals.history_count()
        version_changed = vals.version != self._finds_version
        if version_changed:
            self._finds_version = vals.version
            self.finds_tree.delete(*self.finds_tree.get_children())
            for rec in vals.recent(150):
                why = rec.get("why", "")
                self.finds_tree.insert("", "end", tags=(self._finds_tag(rec),),
                                       values=(
                    str(rec.get("t", ""))[-8:], rec.get("item", ""),
                    rec.get("char_level", ""), rec.get("area", ""), why))
        if version_changed or hc != getattr(self, "_finds_hist_count", -1):
            self._finds_hist_count = hc
            self.finds_count.configure(
                text=f"{len(vals.items)} this session ({hc} saved)")
        center = self.engine.alerts
        if center.version != self._alert_version:
            self._alert_version = center.version
            self.alert_tree.delete(*self.alert_tree.get_children())
            alerts = center.snapshot()
            for a in alerts[:200]:
                self.alert_tree.insert("", "end", tags=(a.severity,), values=(
                    time.strftime("%H:%M:%S", time.localtime(a.last)),
                    a.severity.upper(), a.message, a.count))
            errors = sum(1 for a in alerts if a.severity == "error")
            self.alert_count.configure(
                text=f"{len(alerts)} alerts, {errors} errors")
        active = center.active()
        if active:
            self._show_banner(active)
        else:
            self._hide_banner()

    def _repaint(self) -> None:
        while True:
            try:
                info = self.engine.calibration_results.get_nowait()
            except Exception:
                break
            self._show_calibration_result(info)
        dash = self.engine.dashboard()
        self._repaint_header(dash)
        self._repaint_dashboard(dash)
        now_cs = time.monotonic()
        if now_cs - getattr(self, "_last_stats_refresh", 0.0) >= 0.5:
            self._last_stats_refresh = now_cs
            self._repaint_char_stats()
        self._repaint_tables()
        prof = self._detected()
        if prof is not None:
            self.detected_label.configure(text=(
                f"Detected: {prof.name or '?'} - level {prof.level} "
                f"{prof.class_name}, {prof.build_name}"
                + (" (your override)" if prof.overridden
                   else f" ({prof.confidence:.0%} sure)")))
            if getattr(self, "_class_auto_label", None) != \
                    self._class_choices()[0][1]:
                self._class_auto_label = self._class_choices()[0][1]
                self._load_strategy()

        self.btn_pause.configure(
            text="Resume" if (self.engine.is_running and self.engine.is_paused)
            else "Pause")
        self.btn_start.configure(
            text="Start (HOME)" if not self.engine.is_running
            else "Running")

        lines = drain_gui_logs(300)
        if lines:
            for line in lines:
                tag = ("err" if " [E] " in line else
                       "warn" if " [W] " in line else
                       "good" if "VALUABLE:" in line else None)
                self.log_text.insert("end", line + "\n",
                                     (tag,) if tag else ())
            if self.autoscroll.get():
                self.log_text.see("end")
            # Keep the widget bounded
            if int(self.log_text.index("end-1c").split(".")[0]) > 4000:
                self.log_text.delete("1.0", "2000.0")


def launch(engine: Optional[BotEngine] = None) -> None:
    engine = engine or BotEngine()
    app = BotGUI(engine)
    app._refresh_plan()
    app.mainloop()
