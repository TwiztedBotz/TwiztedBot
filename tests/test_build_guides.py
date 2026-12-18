"""
Build and playstyle guides for every class (user, 2026-12-17: "dive into
build guides and play style guides ... In all classes"; "play style is
important for how the bot plays, how it kites, how it builds up momentum").

  * bot/skill_tree.py -- every class's tree from the game's tables; its
    Sorceress cells must equal the verified SORC_SKILLS table.
  * bot/build_guides.py + bot/playbook.py -- the Icy Veins leveling tables
    and build guides as plans; Sparky (Blizzard 20, Glacial Spike 10,
    Frozen Orb 4, Cold Mastery 4) is the Blizzard Orb build, whose guide
    holds every one of her points (the Blizzard guide has none in Frozen
    Orb, which is why spending stopped).
  * combat: a skill on cooldown is not pressed -- the other rotation skill
    goes instead; Blizzard aimed ahead of the pack; no Static Field at its
    floor.
"""

import os
import sys
import time
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bot import build_guides as G                                # noqa: E402
from bot import playbook as P                                    # noqa: E402
from bot.skill_tree import SKILLS, lookup                        # noqa: E402

NS = types.SimpleNamespace
SPARKY = {59: 20, 55: 10, 64: 4, 65: 4, 39: 2, 37: 1, 40: 1, 42: 1, 44: 1,
          45: 1, 43: 1, 54: 1}


def test_sorceress_tree_matches_the_verified_table():
    from bot.progression import SORC_SKILLS
    from bot.memory.d2r import SORC_SKILL_IDS
    for name, slot in SORC_SKILLS.items():
        info = SKILLS[SORC_SKILL_IDS[name]]
        assert info.key == name, (name, info.key)
        assert (info.tab, info.row, info.col) == (slot.tree, slot.row,
                                                  slot.col), name


def test_every_class_has_a_full_tree():
    for cls in range(8):
        cells = {(s.tab, s.row, s.col) for s in SKILLS.values()
                 if s.cls == cls}
        assert len(cells) == 30, (cls, len(cells))


def test_game_mechanics_from_the_tables():
    assert lookup("Blizzard").delay == 1.8 and lookup("Blizzard").radius == 7
    assert lookup("Meteor").delay == 1.2 and lookup("Frozen Orb").delay == 1.0
    assert lookup("Tiger Strike").charges and lookup("Dragon Talon").finisher
    assert lookup("Fanaticism").aura and not lookup("Sword Mastery").aura
    assert lookup("Corpse Explosion").corpse and lookup("Zeal").melee


def test_every_guide_name_is_a_skill_of_its_class():
    from bot.build_id import SPECS
    for key, g in G.BUILDS.items():
        assert key in SPECS, key
        assert SPECS[key].cls == g["cls"], key
        for n, _ in g["skills"]:
            assert lookup(n, g["cls"]) is not None, (key, n)
        pl = g.get("play", {})
        for f in ("packs", "single", "aura", "travel_aura", "corpse"):
            if pl.get(f):
                assert lookup(pl[f], g["cls"]) is not None, (key, f)
        for f in ("rotate", "boss", "buffs", "curses", "summons"):
            for n in pl.get(f, ()) or ():
                assert lookup(n, g["cls"]) is not None, (key, f, n)
    for cls, t in G.LEVELING.items():
        assert P.resolve(t["target"]), cls
        for _, n in list(t["rows"]) + list(t.get("after", [])):
            assert n is None or lookup(n, cls) is not None, (cls, n)


def test_plans_fit_a_level_99_character():
    for key in G.BUILDS:
        sch = P.schedule(key)
        assert len(sch) <= 110 and max(lv for lv, _ in sch) <= 99, key
        assert all(SKILLS[s].cls == G.BUILDS[key]["cls"] for _, s in sch)


def test_icy_veins_sorceress_table_is_followed():
    sch = [(lv, SKILLS[s].name) for lv, s in P.schedule("blizzard")
           if lv < 30]
    assert sch[:6] == [(2, "Charged Bolt"), (3, "Charged Bolt"),
                       (4, "Charged Bolt"), (4, "Charged Bolt"),
                       (6, "Frost Nova"), (6, "Static Field")], sch[:6]
    assert (18, "Teleport") in sch and (24, "Blizzard") in sch


def test_prerequisites_come_first():
    # a Fire Ball character at 24 with Fire Ball maxed: Meteor needs Fire
    # Wall <- Blaze <- Inferno, one point each, first
    hard = {36: 10, 47: 20, 40: 1, 42: 1, 43: 1, 54: 1}
    got = [SKILLS[s].name for s in P.next_points("fire_ball", 24, hard, 4)]
    assert got == ["Inferno", "Blaze", "Fire Wall", "Meteor"], got


def test_sparky_is_blizzard_orb():
    from bot.build_id import identify
    sk = [{"id": i, "name": str(i), "cls": 1, "hard": h}
          for i, h in SPARKY.items()]
    p = identify(1, 43, sk, {12: 43}, "Sparky")
    assert p.build == "blizzard_orb" and p.guide_fit == "blizzard"
    assert p.attack == 59 and p.secondary == 64
    assert P.off_plan("blizzard", SPARKY, 43) == 4          # Frozen Orb
    assert P.off_plan("blizzard_orb", SPARKY, 43) == 0
    nxt = [SKILLS[s].name for s in P.next_points("blizzard_orb", 43,
                                                 SPARKY, 3)]
    assert nxt == ["Frozen Orb"] * 3, nxt       # max after Blizzard


def test_a_build_of_its_own_is_left_alone():
    # Echoing Strike 20 + Hex Purge 20 + Cleave 10 fits no encoded guide:
    # stays Echoing Strike, no guide swap
    from bot.build_id import identify
    sk = [{"id": i, "name": str(i), "cls": 7, "hard": h} for i, h in
          {388: 20, 389: 20, 391: 10, 383: 1, 387: 1}.items()]
    p = identify(7, 95, sk, {12: 95})
    assert p.build == "echoing_strike" and not p.guide_fit


def _combat(play, attack=59, secondary=64):
    from bot.combat import SorceressCombat
    from bot.config import BotConfig
    cfg = BotConfig()
    casts = []
    inp = NS(cast_at=lambda k, x, y: casts.append((k, x, y)),
             click=lambda *a, **kw: None, cast_self=lambda k: None,
             press_key=lambda k: None)
    c = SorceressCombat(cfg, inp, None, targeting=None)
    c.character = NS(attack=attack, secondary=secondary, class_id=1,
                     kind="ranged")
    c.playstyle = play
    clock = [100.0]
    c._now_cd = lambda: clock[0]
    return c, cfg, clock


def test_rotation_casts_the_other_skill_while_one_cools_down():
    c, cfg, clock = _combat(P.playstyle("blizzard_orb"))
    k = cfg.keys
    assert c._rotation_key(k.primary_aoe) == k.primary_aoe
    c._note_cast(k.primary_aoe)                    # Blizzard: 1.8 s
    clock[0] += 0.4
    assert c._rotation_key(k.primary_aoe) == k.secondary_aoe   # Frozen Orb
    c._note_cast(k.secondary_aoe)                  # Frozen Orb: 1.0 s
    clock[0] += 0.4
    assert c._rotation_key(k.primary_aoe) is None  # both cooling down
    clock[0] += 0.7                                # 1.5 s: Orb ready again
    assert c._rotation_key(k.primary_aoe) == k.secondary_aoe
    clock[0] += 0.4                                # 1.9 s: Blizzard ready
    assert c._rotation_key(k.primary_aoe) == k.primary_aoe


def test_no_rotation_without_a_guide_skill():
    # the Blizzard guide rotates Glacial Spike / Ice Blast, not Frozen Orb
    c, cfg, clock = _combat(P.playstyle("blizzard"))
    c._note_cast(cfg.keys.primary_aoe)
    clock[0] += 0.3
    assert c._rotation_key(cfg.keys.primary_aoe) is None
    c.character.secondary = 55                     # Glacial Spike
    assert c._rotation_key(cfg.keys.primary_aoe) == cfg.keys.secondary_aoe


def test_blizzard_lands_ahead_of_the_pack():
    c, cfg, _ = _combat(P.playstyle("blizzard_orb"))
    t = NS(world=(10, 0), x=0, y=0)
    sx, sy = c._aim_ahead(cfg.keys.primary_aoe, t, (0, 0))
    # radius 7: half of it is 3.5, 30% of 10 units is 3 -> 7 units out
    assert sx == int(cfg.player_center_x + 7 * cfg.nav.world_scale_x)
    assert sy == int(cfg.player_center_y + 7 * cfg.nav.world_scale_y)
    assert c._aim_ahead(cfg.keys.secondary_aoe, t, (0, 0)) is None
    c.playstyle = P.playstyle("fire_ball")
    assert c._aim_ahead(cfg.keys.primary_aoe, t, (0, 0)) is None


def test_no_static_field_at_its_floor():
    c, _, _ = _combat({})
    for diff, life, worth in ((2, 52, False), (2, 60, True), (1, 36, False),
                              (1, 45, True), (0, 20, True)):
        c.difficulty_now = lambda d=diff: d
        assert c._static_worth(NS(life_pct=life)) is worth, (diff, life)


if __name__ == "__main__":
    from tests._selfrun import run
    raise SystemExit(run(globals()))
