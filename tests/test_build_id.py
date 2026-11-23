"""Class and build identification from hard points (bot/build_id.py)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bot.build_id import BUILDS, CLASSES, identify   # noqa: E402

GENERIC = [(0, "Attack"), (1, "Kick"), (2, "Throw"), (3, "Unsummon"),
           (217, "Scroll of Identify"), (218, "Book of Identify"),
           (219, "Scroll of Townportal"), (220, "Book of Townportal")]


def char(cls, points, extra=(), unspent=0):
    """points: {skill id: hard}; extra: item skills (hard 0)."""
    out = [{"id": i, "name": n, "cls": 255, "hard": 1} for i, n in GENERIC]
    out += [{"id": s, "name": f"skill{s}", "cls": cls, "hard": h}
            for s, h in points.items()]
    out += [{"id": s, "name": f"skill{s}", "cls": 255, "hard": 0}
            for s in extra]
    return out


def test_live_level_7_sorceress():
    # remote `skills raw` 16:34: Fire Bolt 6, Static Field 1, Den point
    sk = char(1, {36: 6, 42: 1})
    p = identify(1, 7, sk, {0: 31, 2: 25, 3: 25, 1: 35, 5: 0}, "Masim")
    assert p.class_name == "Sorceress"
    assert p.build == "fire_bolt" and p.attack == 36
    assert p.leveling and p.support == "yes"
    assert p.points_spent == 7 and p.quest_points == 1      # Den of Evil
    print("\n".join(p.summary()))


def test_blizzard_99_with_enigma():
    pts = {59: 20, 45: 20, 55: 20, 39: 20, 65: 17, 54: 1, 40: 1, 50: 1,
           60: 1, 58: 1, 42: 1, 44: 1, 37: 1}
    p = identify(1, 99, char(1, pts), {5: 0})
    assert p.build == "blizzard" and p.attack == 59
    assert p.secondary == 55 and not p.leveling
    assert p.buffs == [60, 58] and "Teleport" in p.movement
    assert p.confidence > 0.5


def test_meteorb_beats_fire_ball_and_orb():
    pts = {56: 20, 64: 20, 47: 20, 36: 20, 61: 15, 54: 1, 39: 1}
    p = identify(1, 95, char(1, pts))
    assert p.build == "meteorb"


def test_lightning_sorc():
    p = identify(1, 92, char(1, {53: 20, 49: 20, 38: 20, 63: 20, 57: 1,
                                 42: 1, 54: 1}))
    assert p.build == "lightning" and p.attack in (53, 49)


def test_hammerdin_and_foh():
    p = identify(3, 94, char(3, {112: 20, 113: 20, 115: 20, 108: 20,
                                 117: 1, 101: 1}))
    assert p.build == "hammerdin" and p.aura == 113 and p.buffs == [117]
    assert p.support == "partial"
    p = identify(3, 92, char(3, {121: 20, 101: 20, 123: 20, 113: 1}))
    assert p.build == "foh" and p.secondary == 101


def test_warcry_barb_is_not_whirlwind():
    p = identify(4, 90, char(4, {154: 20, 130: 20, 138: 20, 149: 20,
                                 155: 1, 151: 1, 142: 10}))
    assert p.build == "singer" and 149 in p.buffs


def test_summoner_necro_and_bone():
    p = identify(2, 90, char(2, {70: 20, 69: 20, 80: 20, 95: 15, 91: 1,
                                 66: 1, 74: 5}))
    assert p.build == "summoner" and p.support == "not yet"
    assert p.curses == [91, 66]
    p = identify(2, 91, char(2, {84: 20, 93: 20, 67: 20, 78: 20, 68: 1}))
    assert p.build == "bone"


def test_javazon_wind_trapsin():
    assert identify(0, 93, char(0, {35: 20, 24: 20, 34: 20, 20: 20,
                                    32: 1})).build == "lightning_fury"
    assert identify(5, 92, char(5, {245: 20, 250: 20, 240: 20, 230: 15,
                                    235: 1})).build == "wind"
    assert identify(6, 91, char(6, {271: 20, 276: 20, 256: 20, 261: 20,
                                    258: 1, 267: 1})).build == "trapsin"


def test_warlock_builds():
    p = identify(7, 95, char(7, {388: 20, 389: 20, 391: 10, 383: 1,
                                 387: 1, 377: 1, 381: 1}))
    assert p.class_name == "Warlock" and p.build == "echoing_strike"
    assert "Levitate" in p.movement and p.buffs == [387]
    assert identify(7, 93, char(7, {402: 20, 397: 20, 399: 20, 395: 20,
                                    383: 1})).build == "abyss"
    assert identify(7, 90, char(7, {398: 20, 401: 20, 394: 20, 380: 5})
                    ).build == "fire_warlock"
    assert identify(7, 90, char(7, {373: 20, 376: 20, 377: 20, 374: 20,
                                    382: 1})).build == "warlock_summoner"


def test_custom_and_fresh():
    p = identify(1, 1, char(1, {}))
    assert p.build == "custom" and p.build_name == "no points spent"
    assert p.attack is None
    p_staff = identify(1, 1, char(1, {}) + [
        {"id": 36, "name": "Fire Bolt", "cls": 1, "hard": 0}
    ])
    assert p_staff.build == "custom"
    assert p_staff.build_name == "no points spent"
    assert p_staff.attack == 36
    p = identify(4, 40, char(4, {126: 20, 139: 10}))       # Bash + Stun
    assert p.build == "custom" and "skill126" in p.build_name


def test_every_class_has_builds_and_ids_are_own_class():
    for cls in CLASSES:
        assert any(b.cls == cls for b in BUILDS), cls
    ranges = {0: (6, 35), 1: (36, 65), 2: (66, 95), 3: (96, 125),
              4: (126, 155), 5: (221, 250), 6: (251, 280), 7: (373, 402)}
    for b in BUILDS:
        lo, hi = ranges[b.cls]
        for s in b.signature + b.support + b.all_of + b.secondary + b.aura:
            assert lo <= s <= hi, (b.key, s)


def test_spend_guard():
    from types import SimpleNamespace
    from bot.fsm import BotEngine
    from bot.progression import blizzard_plan
    eng = SimpleNamespace(progression=SimpleNamespace(plan=blizzard_plan()))
    guard = lambda: BotEngine._spend_guard(eng)          # noqa: E731
    eng.character = None
    assert guard() is None                                # unknown: as before
    eng.character = identify(1, 7, char(1, {36: 6, 42: 1}))
    assert guard() is None                                # on the plan
    eng.character = identify(1, 90, char(1, {53: 20, 49: 20, 38: 20}))
    assert "never uses" in guard()                        # lightning sorc
    eng.character = identify(3, 94, char(3, {112: 20, 113: 20}))
    assert "Paladin" in guard()


def test_spend_with_memory_respects_the_guard():
    from types import SimpleNamespace
    from bot.progression import spend_with_memory
    clicks = []
    pm = SimpleNamespace(
        mem_stats=lambda: {12: 99, 5: 3, 4: 5}, auto_spend_points=True,
        spend_guard=lambda: "this is a Paladin; the skill plan is for a "
                            "Sorceress",
        input=SimpleNamespace(press_key=clicks.append,
                              click=lambda *a: clicks.append(a)))
    assert spend_with_memory(pm) == {"skills": 0, "stats": 0}
    assert clicks == []


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
