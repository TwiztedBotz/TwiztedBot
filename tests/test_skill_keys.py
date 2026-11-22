"""Binding F-keys to newly learned skills, verified from memory."""

import os as _os  # noqa: E402
import sys as _sys  # noqa: E402
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))

import types

import numpy as np

from bot.skill_keys import (SkillBinder, cell_center, changed_cells,
                            plan_roles)


def test_roles_follow_the_build():
    # level 5 today: Fire Bolt and the TP book
    p = plan_roles({0, 1, 2, 3, 36, 217, 218, 219, 220})
    assert p.roles == {"primary_aoe": 36, "town_portal": 220}
    # later: cold main + fire backup, armor, static, teleport
    p = plan_roles({36, 39, 40, 42, 47, 54, 59, 64, 50}, build=[36, 39, 47,
                                                               56, 64])
    assert p.roles["primary_aoe"] == 64             # Frozen Orb
    assert p.roles["secondary_aoe"] == 47           # Fire Ball (other element)
    assert p.roles["frozen_armor"] == 50            # Shiver over Frozen
    assert p.roles["static_field"] == 42 and p.roles["teleport"] == 54


def test_changed_cells_finds_icons():
    before = np.zeros((1080, 1920, 3), np.uint8)
    after = before.copy()
    for c, r in ((0, 0), (2, 0), (0, 1), (1, 2)):
        x, y = cell_center(c, r)
        after[y - 28:y + 28, x - 28:x + 28] = 180
    assert sorted(changed_cells(before, after)) == sorted(
        [(0, 0), (2, 0), (0, 1), (1, 2)])


class Game:
    """Popup with Fire Bolt at (0,1), Attack (2,0), TP book (0,2); F1 bound
    to Attack, nothing on F8."""

    def __init__(self):
        self.cells = {(0, 1): 36, (2, 0): 0, (0, 2): 220}
        self.binds = {"f1": 0}
        self.right = 0
        self.popup = False
        self.hover = None

    def screen(self):
        img = np.zeros((1080, 1920, 3), np.uint8)
        if self.popup:
            for (c, r) in self.cells:
                x, y = cell_center(c, r)
                img[y - 28:y + 28, x - 28:x + 28] = 200
        return img

    def cell_at(self, x, y):
        for (c, r), sid in self.cells.items():
            cx, cy = cell_center(c, r)
            if abs(cx - x) < 30 and abs(cy - y) < 30:
                return sid
        return None

    def click(self, x, y, button="left"):
        if abs(x - 1030) < 30 and abs(y - 1040) < 30:
            self.popup = not self.popup
            return
        if self.popup:
            sid = self.cell_at(x, y)
            if sid is not None:
                self.right = sid
            self.popup = False

    def move_to(self, x, y):
        self.hover = self.cell_at(x, y) if self.popup else None

    def press_key(self, k, with_shift=False):
        if self.popup and self.hover is not None:
            self.binds = {kk: v for kk, v in self.binds.items()
                          if v != self.hover}
            self.binds[k] = self.hover
        elif k in self.binds:
            self.right = self.binds[k]


def test_binder_binds_and_verifies():
    g = Game()
    reader = types.SimpleNamespace(
        skills=lambda: {0, 1, 2, 3, 36, 217, 218, 219, 220},
        active_skill=lambda right=True: g.right)
    keys = types.SimpleNamespace(primary_aoe="f1", town_portal="f8")
    b = SkillBinder(reader, g, g.screen, keys, sleep=lambda s: None)
    assert b.due()
    out = b.run()
    assert g.binds["f1"] == 36 and g.binds["f8"] == 220, g.binds
    assert out["primary_aoe"].endswith("bound")
    assert g.right == 36                    # left on the main attack
    assert not b.due()                      # nothing new learned
    out = b.run()
    assert "already" in out["primary_aoe"]

if __name__ == "__main__":
    from tests._selfrun import run
    raise SystemExit(run(globals()))
