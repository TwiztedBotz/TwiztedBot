"""
Control panel look: Gothic-Cyber Hellfire dark theme for every ttk widget,
plus helpers for plain-tk widgets (Text, Listbox, cards, titlebar, assets).

Colours derive from the Twizted Bot key art:
- Carved obsidian & forged iron surfaces (#080A0F / #0C0F17 / #131824 / #0E121B)
- Molten hellfire orange & forged gold accents (#F07222 / #F0A43A)
- Cyber glitch cyan telemetry highlights (#22D3EE)
- Demon-eye crimson, warning amber, and emerald for meaningful state/vitals
"""

from __future__ import annotations

import os
import sys
import tkinter as tk
from tkinter import ttk
from typing import Optional

# Core Gothic Obsidian & Forged Iron surfaces
BG = "#080A0F"            # deepest obsidian void: chrome, header, tab bar, status bar
PAGE_BG = "#0C0F17"       # carved gothic stone: tab page canvas behind cards
SURFACE = "#131824"       # forged iron: cards, label frames, inner controls
WELL = "#0E121B"          # recessed obsidian: entries, tables, text consoles, troughs
RAISED = "#1B2232"        # elevated steel: buttons, combobox buttons, table headings
HOVER = "#242D42"         # hover / active control & row selection
BORDER = "#262E40"        # etched steel hairline border
BORDER_STEEL = "#38435C"  # metallic control border
BORDER_EMBER = "#6E2E17"  # forged bronze/ember highlight border

# Typography colours
FG = "#E8EDF5"            # brushed steel primary text
SILVER = "#B4BFCE"        # secondary silver-steel text
MUTED = "#7D889C"         # dimmed labels and hints

# Molten Hellfire & Forged Gold accents
ACCENT = "#F07222"        # molten hellfire orange
ACCENT_HOVER = "#FF8A3D"
GOLD = "#F0A43A"          # forged ember gold

# Semantic Cyber / Status accents
CYAN = "#22D3EE"
CYAN_BG = "#0B222B"
CYAN_BORDER = "#165E73"

RED = "#F04444"
RED_BG = "#2B1115"
RED_HOVER = "#401920"
RED_BORDER = "#8B232B"

AMBER = "#F59E0B"
AMBER_BG = "#2A1F0D"
AMBER_HOVER = "#3D2D12"
AMBER_BORDER = "#8A5A16"

GREEN = "#22C55E"
GREEN_BG = "#0D261C"
GREEN_BORDER = "#1E7A50"

BLUE = "#29B6F6"          # arcane cyber-blue (mana meter)

SEV_COLOURS = {"error": RED, "warning": AMBER, "info": CYAN}

# Typography
FONT = ("Segoe UI", 10)
FONT_BOLD = ("Segoe UI Semibold", 10)
FONT_SMALL = ("Segoe UI", 9)
FONT_TITLE = ("Bahnschrift SemiBold", 16)
FONT_SUBTITLE = ("Bahnschrift", 9)
FONT_CARD = ("Bahnschrift SemiBold", 10)
FONT_TAB = ("Bahnschrift SemiBold", 10)
FONT_PILL = ("Bahnschrift SemiBold", 9)
FONT_BIG = ("Bahnschrift SemiBold", 20)
MONO = ("Consolas", 10)


def asset_path(filename: str) -> Optional[str]:
    """Locate a bundled visual asset under _MEIPASS, repo root, or cwd."""
    candidates = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(os.path.join(meipass, "assets", filename))
    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    candidates.append(os.path.join(repo_root, "assets", filename))
    candidates.append(os.path.join(os.getcwd(), "assets", filename))
    for path in candidates:
        if os.path.isfile(path):
            return path
    return None


def set_app_user_model_id(app_id: str = "TwiztedBot.D2R.AutonomousAgent") -> None:
    """Group Windows taskbar icon under Twizted Bot instead of generic python.exe."""
    if not sys.platform.startswith("win"):
        return
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(app_id)
    except Exception:
        pass


def apply_dark_titlebar(win: tk.Misc) -> None:
    """Apply Windows 10/11 dark obsidian caption styling to a top-level window."""
    if not sys.platform.startswith("win"):
        return
    try:
        import ctypes
        win.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(win.winfo_id()) or win.winfo_id()
        dwmapi = ctypes.windll.dwmapi

        def _set_attr(attr: int, val: int) -> None:
            cval = ctypes.c_int(val)
            dwmapi.DwmSetWindowAttribute(
                ctypes.c_void_p(hwnd),
                ctypes.c_uint(attr),
                ctypes.byref(cval),
                ctypes.sizeof(cval),
            )

        _set_attr(20, 1)            # DWMWA_USE_IMMERSIVE_DARK_MODE (Win10 2004+/Win11)
        _set_attr(19, 1)            # fallback for older Win10 builds
        _set_attr(35, 0x000F0A08)   # DWMWA_CAPTION_COLOR = #080A0F (BGR)
        _set_attr(34, 0x00172E6E)   # DWMWA_BORDER_COLOR  = #6E2E17 (BGR)
        _set_attr(36, 0x00F5EDE8)   # DWMWA_TEXT_COLOR    = #E8EDF5 (BGR)
    except Exception:
        pass


def accent_rule(parent: tk.Misc, height: int = 3) -> tk.Canvas:
    """Segmented Cyber-Cyan / Molten-Hellfire / Forged-Bronze divider strip."""
    canvas = tk.Canvas(
        parent, height=height, bg=BG, highlightthickness=0, bd=0
    )

    def _draw(event=None) -> None:
        w = max(canvas.winfo_width(), 100)
        h = max(height, 1)
        canvas.delete("all")
        cyan_end = int(w * 0.14)
        gap = 2
        hero_start = cyan_end + gap
        hero_end = hero_start + int(w * 0.48)
        bronze_end = hero_end + int(w * 0.24)
        canvas.create_rectangle(0, 0, cyan_end, h, fill=CYAN, outline="")
        canvas.create_rectangle(hero_start, 0, hero_end, h, fill=ACCENT, outline="")
        canvas.create_rectangle(hero_end, 0, bronze_end, h, fill=BORDER_EMBER, outline="")
        canvas.create_rectangle(bronze_end, 0, w, h, fill=BORDER, outline="")

    canvas.bind("<Configure>", _draw)
    return canvas


def apply(root: tk.Tk) -> ttk.Style:
    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except tk.TclError:
        pass

    root.configure(bg=BG)
    root.option_add("*Font", FONT)
    root.option_add("*TCombobox*Listbox.background", WELL)
    root.option_add("*TCombobox*Listbox.foreground", FG)
    root.option_add("*TCombobox*Listbox.selectBackground", ACCENT)
    root.option_add("*TCombobox*Listbox.selectForeground", BG)
    root.option_add("*TCombobox*Listbox.font", FONT)

    style.configure(
        ".",
        background=SURFACE,
        foreground=FG,
        fieldbackground=WELL,
        bordercolor=BORDER,
        lightcolor=SURFACE,
        darkcolor=SURFACE,
        troughcolor=WELL,
        focuscolor=ACCENT,
        selectbackground=ACCENT,
        selectforeground=BG,
        insertcolor=FG,
        font=FONT,
    )

    # Surfaces
    style.configure("Page.TFrame", background=PAGE_BG)
    style.configure("Header.TFrame", background=BG)
    style.configure("Status.TFrame", background=BG)
    style.configure("TFrame", background=SURFACE)
    style.configure(
        "Card.TFrame",
        background=SURFACE,
        bordercolor=BORDER,
        relief="solid",
        borderwidth=1,
    )

    # Labels (card/surface defaults)
    style.configure("TLabel", background=SURFACE, foreground=FG)
    style.configure("Muted.TLabel", background=SURFACE, foreground=MUTED, font=FONT_SMALL)
    style.configure("Card.TLabel", background=SURFACE, foreground=GOLD, font=FONT_CARD)
    style.configure("Key.TLabel", background=SURFACE, foreground=MUTED, font=FONT_SMALL)
    style.configure("Value.TLabel", background=SURFACE, foreground=FG, font=FONT_BOLD)
    style.configure("Big.TLabel", background=SURFACE, foreground=FG, font=FONT_BIG)
    style.configure("Warn.TLabel", background=SURFACE, foreground=AMBER, font=FONT_SMALL)

    # Labels on tab pages (PAGE_BG canvas)
    style.configure("PageCard.TLabel", background=PAGE_BG, foreground=GOLD, font=FONT_CARD)
    style.configure("PageMuted.TLabel", background=PAGE_BG, foreground=MUTED, font=FONT_SMALL)
    style.configure("PageCyan.TLabel", background=PAGE_BG, foreground=CYAN, font=FONT_SMALL)

    # Header & Status labels (BG chrome)
    style.configure("Header.TLabel", background=BG, foreground=FG)
    style.configure("Title.TLabel", background=BG, foreground=GOLD, font=FONT_TITLE)
    style.configure("Subtitle.TLabel", background=BG, foreground=SILVER, font=FONT_SUBTITLE)
    style.configure("StateDetail.TLabel", background=BG, foreground=MUTED, font=FONT_SUBTITLE)
    style.configure(
        "Status.TLabel",
        background=BG,
        foreground=SILVER,
        font=FONT_SMALL,
        padding=(14, 5),
    )
    style.configure(
        "StatusHint.TLabel",
        background=BG,
        foreground=MUTED,
        font=FONT_SUBTITLE,
        padding=(14, 5),
    )

    # Buttons
    style.configure(
        "TButton",
        background=RAISED,
        foreground=FG,
        bordercolor=BORDER_STEEL,
        lightcolor=RAISED,
        darkcolor=RAISED,
        padding=(12, 6),
        focusthickness=0,
        font=FONT,
    )
    style.map(
        "TButton",
        background=[("disabled", SURFACE), ("pressed", BORDER), ("active", HOVER)],
        foreground=[("disabled", MUTED)],
        bordercolor=[("active", ACCENT), ("pressed", ACCENT)],
    )

    style.configure(
        "Accent.TButton",
        background=ACCENT,
        foreground=BG,
        bordercolor=ACCENT,
        lightcolor=ACCENT,
        darkcolor=ACCENT,
        padding=(12, 6),
        font=FONT_BOLD,
    )
    style.map(
        "Accent.TButton",
        background=[("disabled", BORDER), ("pressed", ACCENT), ("active", ACCENT_HOVER)],
        foreground=[("disabled", MUTED)],
        bordercolor=[("active", ACCENT_HOVER)],
    )

    style.configure(
        "Danger.TButton",
        background=RED_BG,
        foreground=RED,
        bordercolor=RED_BORDER,
        lightcolor=RED_BG,
        darkcolor=RED_BG,
        padding=(12, 6),
        font=FONT_BOLD,
    )
    style.map(
        "Danger.TButton",
        background=[("active", RED_HOVER), ("pressed", RED_HOVER)],
        bordercolor=[("active", RED), ("pressed", RED)],
    )

    style.configure("Small.TButton", padding=(9, 4), font=FONT_SMALL)

    # Inputs
    style.configure(
        "TEntry",
        fieldbackground=WELL,
        foreground=FG,
        bordercolor=BORDER_STEEL,
        lightcolor=WELL,
        darkcolor=WELL,
        padding=(6, 4),
    )
    style.map(
        "TEntry",
        bordercolor=[("focus", ACCENT)],
        lightcolor=[("focus", ACCENT)],
    )

    style.configure(
        "TCombobox",
        fieldbackground=WELL,
        background=RAISED,
        foreground=FG,
        arrowcolor=MUTED,
        bordercolor=BORDER_STEEL,
        lightcolor=WELL,
        darkcolor=WELL,
        padding=(6, 4),
    )
    style.map(
        "TCombobox",
        fieldbackground=[("readonly", WELL), ("disabled", SURFACE)],
        foreground=[("readonly", FG), ("disabled", MUTED)],
        background=[("active", HOVER)],
        bordercolor=[("focus", ACCENT)],
        arrowcolor=[("active", GOLD)],
    )

    style.configure(
        "TCheckbutton",
        background=SURFACE,
        foreground=FG,
        indicatorbackground=WELL,
        indicatorforeground=ACCENT,
        bordercolor=BORDER_STEEL,
        focusthickness=0,
    )
    style.map(
        "TCheckbutton",
        background=[("active", SURFACE)],
        indicatorbackground=[("selected", WELL), ("active", HOVER)],
        indicatorforeground=[("selected", ACCENT)],
    )

    style.configure(
        "Header.TCheckbutton",
        background=BG,
        foreground=SILVER,
        indicatorbackground=WELL,
        indicatorforeground=ACCENT,
        bordercolor=BORDER_STEEL,
        focusthickness=0,
    )
    style.map(
        "Header.TCheckbutton",
        background=[("active", BG)],
        foreground=[("active", FG)],
        indicatorbackground=[("selected", WELL), ("active", HOVER)],
        indicatorforeground=[("selected", ACCENT)],
    )

    style.configure(
        "Page.TCheckbutton",
        background=PAGE_BG,
        foreground=FG,
        indicatorbackground=WELL,
        indicatorforeground=ACCENT,
        bordercolor=BORDER_STEEL,
        focusthickness=0,
    )
    style.map(
        "Page.TCheckbutton",
        background=[("active", PAGE_BG)],
        indicatorbackground=[("selected", WELL), ("active", HOVER)],
        indicatorforeground=[("selected", ACCENT)],
    )

    # Notebook
    style.configure(
        "TNotebook",
        background=BG,
        borderwidth=0,
        tabmargins=(14, 6, 14, 0),
    )
    style.configure(
        "TNotebook.Tab",
        background=BG,
        foreground=MUTED,
        padding=(16, 8),
        borderwidth=0,
        font=FONT_TAB,
        lightcolor=BG,
        bordercolor=BG,
    )
    style.map(
        "TNotebook.Tab",
        background=[("selected", PAGE_BG), ("active", SURFACE)],
        foreground=[("selected", ACCENT), ("active", FG)],
        lightcolor=[("selected", ACCENT)],
    )

    # Group boxes (Setup / Calibration / Progression / AI sections)
    style.configure(
        "TLabelframe",
        background=SURFACE,
        bordercolor=BORDER,
        lightcolor=SURFACE,
        darkcolor=SURFACE,
        relief="solid",
        borderwidth=1,
        padding=(12, 10),
    )
    style.configure(
        "TLabelframe.Label",
        background=SURFACE,
        foreground=GOLD,
        font=FONT_CARD,
    )

    # Tables
    style.configure(
        "Treeview",
        background=WELL,
        fieldbackground=WELL,
        foreground=FG,
        bordercolor=BORDER,
        lightcolor=WELL,
        darkcolor=WELL,
        rowheight=27,
        font=FONT,
    )
    style.map(
        "Treeview",
        background=[("selected", HOVER)],
        foreground=[("selected", FG)],
    )
    style.configure(
        "Treeview.Heading",
        background=RAISED,
        foreground=SILVER,
        bordercolor=BORDER,
        lightcolor=RAISED,
        darkcolor=RAISED,
        relief="flat",
        font=FONT_PILL,
        padding=(8, 6),
    )
    style.map(
        "Treeview.Heading",
        background=[("active", HOVER)],
        foreground=[("active", GOLD)],
    )

    # Meters
    for name, colour in (
        ("Life", RED),
        ("Mana", BLUE),
        ("Merc", GREEN),
        ("Gold", GOLD),
    ):
        style.configure(
            f"{name}.Horizontal.TProgressbar",
            background=colour,
            troughcolor=WELL,
            bordercolor=BORDER,
            lightcolor=colour,
            darkcolor=colour,
            thickness=13,
        )

    style.configure(
        "TScrollbar",
        background=RAISED,
        troughcolor=WELL,
        bordercolor=WELL,
        arrowcolor=MUTED,
        lightcolor=RAISED,
        darkcolor=RAISED,
        gripcount=0,
    )
    style.map("TScrollbar", background=[("active", HOVER)])
    style.configure("TSeparator", background=BORDER)
    return style


def text(parent, **kw) -> tk.Text:
    """A tk.Text in the theme's recessed obsidian palette."""
    opts = dict(
        bg=WELL,
        fg=FG,
        insertbackground=ACCENT,
        relief="flat",
        highlightthickness=1,
        highlightbackground=BORDER,
        highlightcolor=ACCENT,
        selectbackground=ACCENT,
        selectforeground=BG,
        font=MONO,
        padx=10,
        pady=8,
    )
    opts.update(kw)
    return tk.Text(parent, **opts)


def listbox(parent, **kw) -> tk.Listbox:
    opts = dict(
        bg=WELL,
        fg=FG,
        relief="flat",
        highlightthickness=1,
        highlightbackground=BORDER,
        highlightcolor=ACCENT,
        selectbackground=ACCENT,
        selectforeground=BG,
        font=MONO,
        activestyle="none",
    )
    opts.update(kw)
    return tk.Listbox(parent, **opts)


def card(parent, title: str, accent: Optional[str] = None, **pack) -> ttk.Frame:
    """A forged-iron card with a molten accent top bar and tactical header."""
    bar_colour = accent or ACCENT
    title_colour = accent or GOLD

    outer = tk.Frame(
        parent,
        bg=SURFACE,
        highlightthickness=1,
        highlightbackground=BORDER,
        highlightcolor=BORDER,
    )
    if pack:
        outer.pack(**pack)

    tk.Frame(outer, bg=bar_colour, height=2).pack(fill="x")
    inner = ttk.Frame(outer, padding=(14, 9, 14, 11))
    inner.pack(fill="both", expand=True)

    head = ttk.Frame(inner)
    head.pack(fill="x", pady=(0, 8))
    tk.Label(
        head,
        text="◈",
        bg=SURFACE,
        fg=bar_colour,
        font=FONT_CARD,
    ).pack(side="left", padx=(0, 5))
    tk.Label(
        head,
        text=title.upper(),
        bg=SURFACE,
        fg=title_colour,
        font=FONT_CARD,
    ).pack(side="left", padx=(0, 8))
    tk.Frame(head, bg=BORDER, height=1).pack(
        side="left", fill="x", expand=True, pady=(1, 0)
    )

    body = ttk.Frame(inner)
    body.pack(fill="both", expand=True)
    body.outer = outer
    return body


class ScrollFrame(ttk.Frame):
    """A page frame whose content scrolls vertically."""

    def __init__(self, parent, **kw):
        kw.setdefault("style", "Page.TFrame")
        super().__init__(parent, **kw)
        self.canvas = tk.Canvas(
            self, bg=PAGE_BG, highlightthickness=0, borderwidth=0
        )
        bar = ttk.Scrollbar(
            self, orient="vertical", command=self.canvas.yview
        )
        self.body = ttk.Frame(self.canvas, style="Page.TFrame")
        self.body.bind(
            "<Configure>",
            lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")),
        )
        self._win = self.canvas.create_window(
            (0, 0), window=self.body, anchor="nw"
        )
        self.canvas.bind(
            "<Configure>",
            lambda e: self.canvas.itemconfigure(self._win, width=e.width),
        )
        self.canvas.configure(yscrollcommand=bar.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        bar.pack(side="right", fill="y")
        self.canvas.bind("<MouseWheel>", self._wheel)

    def _wheel(self, event) -> None:
        self.canvas.yview_scroll(int(-event.delta / 120), "units")
