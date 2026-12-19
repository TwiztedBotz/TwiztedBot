# -*- mode: python ; coding: utf-8 -*-
"""
PyInstaller spec.  Build with:   pyinstaller d2r_bot.spec --noconfirm

Notes:
* uac_admin=True matters.  D2R ignores synthetic input from a non-elevated
  process, and the `keyboard` package cannot install global hooks without it.
* console=False (user, 2026-11-15: no cmd window with the control panel).
  Tracebacks still land on disk: main.py sends stdout/stderr and any
  uncaught exception to logs/console.log.
* templates/ and profiles/ are NOT bundled -- they are your calibration data
  and must stay editable next to the exe.
"""

import os
import shutil

_src_prof = os.path.join('profiles', 'default.json')
_dst_prof = os.path.join('dist', 'profiles', 'default.json')
if os.path.isfile(_src_prof) and os.path.isdir(os.path.dirname(_dst_prof)) and not os.path.exists(_dst_prof):
    shutil.copy2(_src_prof, _dst_prof)

block_cipher = None

a = Analysis(
    ['main.py'],
    pathex=[],
    binaries=[
        ('tools/interception/interception.dll', '.'),
    ],
    datas=[
        ('assets/twizted_emblem_52.png', 'assets'),
        ('assets/twizted_emblem_128.png', 'assets'),
        ('assets/twizted_wordmark.png', 'assets'),
        ('assets/twizted_banner.png', 'assets'),
        ('assets/twizted_icon.ico', 'assets'),
    ],
    hiddenimports=[
        'cv2', 'numpy', 'mss', 'mss.windows',
        'pydirectinput', 'keyboard',
        'tkinter', 'tkinter.ttk', 'tkinter.filedialog', 'tkinter.messagebox',
        'bot', 'bot.config', 'bot.vision', 'bot.input_controller',
        'bot.background_input',
        'bot.survival', 'bot.navigation', 'bot.combat', 'bot.pickit',
        'bot.progression', 'bot.routes', 'bot.quest_runner', 'bot.fsm',
        'bot.skill_tree', 'bot.build_guides', 'bot.playbook', 'bot.charms', 'bot.runewords', 'bot.runeword_table',
        'bot.logkit', 'bot.belt', 'bot.targeting',
        'bot.diagnostics', 'bot.remote', 'bot.calibrate_flow', 'bot.rl_learner',
        'gui', 'gui.app', 'gui.theme', 'bot.alerts', 'bot.valuables',
        'bot.merc', 'bot.quests', 'bot.user_watch',
        'bot.memory', 'bot.memory.winapi', 'bot.memory.process',
        'bot.memory.scanner', 'bot.memory.structs', 'bot.memory.offsets',
        'bot.memory.discovery', 'bot.memory.telemetry',
        'bot.memory.unit_discovery', 'bot.memory.d2r',
        'bot.memory.d2r_targets', 'bot.memory.d2r_map',
        'bot.memory.d2r_nav', 'bot.memory.d2r_loot', 'bot.memory.vitals',
        'bot.memory.d2r_items', 'bot.memory.d2r_town', 'bot.memory.world', 'bot.memory.world_proc', 'bot.memory.world_child',
        'bot.memory.d2r_objects', 'bot.memory.item_table',
        'bot.memory.d2r_tactics', 'bot.memory.d2r_bosses',
        'bot.memory.d2r_waypoints', 'bot.memory.d2r_ui',
        'bot.memory.d2r_npc_menu', 'bot.memory.d2r_acts',
        'bot.memory.d2r_quests', 'bot.memory.input_inject',
        'bot.build_id',
        'bot.belt_plan', 'bot.skill_keys', 'bot.gear', 'bot.pickit_rules',
        'bot.readiness', 'bot.shopping', 'bot.planner', 'bot.price_ocr',
        'bot.menu_nav',
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['matplotlib', 'scipy', 'pandas', 'PyQt5', 'PySide2', 'IPython'],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name='D2R_Twizted_Bot',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    uac_admin=True,
    icon='assets/twizted_icon.ico',
)
