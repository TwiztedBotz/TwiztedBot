"""D2_Agent pickit files (Pickup.json + AdvancedItemSettings.json) used for
ground loot from memory (bot/pickit_d2agent.py)."""

import json
import os
import shutil
import sys
import tempfile
import types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from bot.memory.d2r_items import code_to_cls, item_info            # noqa
from bot.pickit_d2agent import (NAMED_BASES, TYPE_EXAMPLE,          # noqa
                                D2AgentPickit, type_ids)

ETH, IDENT = 0x400000, 0x10
Q = {"low": 1, "normal": 2, "superior": 3, "magic": 4, "set": 5,
     "rare": 6, "unique": 7}


def item(code, quality="normal", eth=False, stats=None):
    return types.SimpleNamespace(cls=code_to_cls(code), quality=Q[quality],
                                 flags=ETH if eth else 0, stats=stats or {},
                                 layered={}, kind="misc")


def rule(title, codes=(), types_=(), q=0, req=(), opt=(), opt_min=0,
         identify=True, enable=True):
    def sr(m, items):
        return {"Modifier": m, "StatItems": [{"Operator": o, "Value": v}
                                             for o, v in items]}
    return {"Title": title, "Enable": enable, "NeedToIdentify": identify,
            "ItemQualities": q, "ItemCodes": list(codes),
            "ItemTypes": list(types_), "ItemLevels": 0, "MaxCount": -1,
            "TriggerGold": -1, "ItemDestination": 0,
            "ReqStatRules": [sr(m, its) for m, its in req],
            "OptStatRules": [sr(m, its) for m, its in opt],
            "OptStatRulesMin": opt_min}


def make(pickup=None, rules=()):
    d = tempfile.mkdtemp(prefix="d2a_")
    prof = os.path.join(d, "P")
    os.makedirs(prof)
    with open(os.path.join(prof, "AdvancedItemSettings.json"), "w",
              encoding="utf-8") as fh:
        json.dump({"ItemRules": list(rules)}, fh)
    if pickup is not None:
        with open(os.path.join(prof, "Pickup.json"), "w",
                  encoding="utf-8") as fh:
            json.dump(pickup, fh)
    try:
        return D2AgentPickit.load(prof)
    finally:
        shutil.rmtree(d, ignore_errors=True)


# ---- reading the rules ----------------------------------------------------

def test_ethereal_is_modifier_326_present_or_missing():
    pk = make(rules=[rule("Shako ETH", ["uap"], q=128,
                          req=[(326, [(0, -1.0)])])])
    assert pk.match(item("uap", "unique", eth=True))
    assert not pk.match(item("uap", "unique", eth=False))
    pk = make(rules=[rule("Shako NON ETH", ["uap"], q=128,
                          req=[(326, [(1, -1.0)])])])
    assert pk.match(item("uap", "unique")) and \
        not pk.match(item("uap", "unique", eth=True))


def test_sockets_are_modifier_2_and_no_sockets_reads_zero():
    pk = make(rules=[rule("4os Monarch", ["uit"], q=12,
                          req=[(2, [(2, 4.0)])])])
    assert pk.match(item("uit", stats={194: 4}))
    assert not pk.match(item("uit", stats={194: 3}))
    pk = make(rules=[rule("0os", ["uit"], q=12, req=[(2, [(1, 0.0)])])])
    assert pk.match(item("uit"))                  # no socket stat at all


def test_quality_mask_and_item_types():
    pk = make(rules=[rule("unique orbs", types_=["orb"], q=128),
                     rule("magic helms", types_=["helm"], q=16)])
    assert pk.match(item("ob1", "unique"))
    assert not pk.match(item("ob1", "rare"))
    assert pk.match(item("ci0", "magic"))        # a circlet is a helm too
    assert not pk.match(item("rin", "magic"))


def test_unknown_modifier_is_not_checked_and_counted():
    pk = make(rules=[rule("Claws 40IAS", types_=["h2h"], q=16,
                          req=[(106, [(2, 40.0)])])])
    assert pk.match(item("ktr", "magic"))
    assert pk.report.unknown_modifiers == {106: 1}


def test_white_items_are_not_taken_on_a_stat_that_cannot_be_read():
    # "DRUID 2DS/3TORNADO" (any quality, pelts): with +3 Tornado unreadable
    # it took every crude and plain pelt in the 2026-11-22 replay
    pk = make(rules=[rule("DRUID 3TORNADO", types_=["pelt"], q=0,
                          req=[(240, [(2, 3.0)])])])
    assert not pk.match(item("dr1", "low"))
    assert not pk.match(item("dr1", "normal"))
    assert pk.match(item("dr1", "magic"))         # checked after identify
    # a white base with only readable conditions still counts
    pk = make(rules=[rule("4os white Monarch", ["uit"], q=12,
                          req=[(2, [(2, 4.0)])])])
    assert pk.match(item("uit", "normal", stats={194: 4}))


def test_optional_stats_need_their_minimum():
    pk = make(rules=[rule("eth 4os", ["uit"], q=12, opt_min=2,
                          opt=[(326, [(0, -1.0)]), (2, [(2, 4.0)])])])
    assert pk.match(item("uit", eth=True, stats={194: 4}))
    assert not pk.match(item("uit", eth=True, stats={194: 2}))


def test_turned_off_rules_are_skipped():
    pk = make(rules=[rule("off", ["uap"], q=128, enable=False)])
    assert not pk.match(item("uap", "unique")) and pk.report.rules_off == 1


# ---- Pickup.json -----------------------------------------------------------

def test_runes_gems_misc_and_bases():
    pk = make(pickup={
        "Runes": [{"Code": "r20", "Upgrade": True}],
        "Gems": [{"Code": "gpv", "Upgrade": False}],
        "Miscs": [{"Code": "mbr"}],
        "Substrates": [{"Code": "7wa", "General": False, "Ethereal": True,
                        "Ed": 15, "Socket4": True, "Socket5": True}]})
    assert pk.match(item("r20")) and pk.match(item("gpv"))
    assert pk.match(item("mbr")) and not pk.match(item("r19"))
    good = item("7wa", "superior", eth=True, stats={194: 5, 17: 15})
    assert pk.match(good)
    assert not pk.match(item("7wa", "superior", eth=False,
                             stats={194: 5, 17: 15}))       # not ethereal
    assert not pk.match(item("7wa", "superior", eth=True,
                             stats={194: 3, 17: 15}))       # 3 sockets
    assert not pk.match(item("7wa", "normal", eth=True,
                             stats={194: 5}))               # no 15% ED
    assert not pk.match(item("7wa", "rare", eth=True, stats={194: 5, 17: 20}))


def test_uniques_by_name_through_rule_titles_or_the_name_table():
    pk = make(pickup={"Uniques": [
        {"Code": "Harlequin Crest", "General": True, "Ethereal": False},
        {"Code": "Goldskin", "General": True, "Ethereal": False},
        {"Code": "Nobody Knows", "General": True, "Ethereal": True}],
        "Sets": [{"Code": "Sigon's Visor", "General": True,
                  "Ethereal": False}]},
        rules=[rule("Harlequin Crest (Shako) 141 DEF", ["uap"], q=128,
                    enable=False)])
    assert pk.match(item("uap", "unique"))          # from the rule title
    assert pk.match(item("ful", "unique"))          # from NAMED_BASES
    assert not pk.match(item("ful", "unique", eth=True))   # not wanted eth
    assert pk.match(item("ghm", "set"))
    assert not pk.match(item("ghm", "unique"))
    assert pk.report.named_unresolved == ["Nobody Knows"]


def test_type_and_name_tables_use_bases_the_bot_knows():
    for t, code in TYPE_EXAMPLE.items():
        assert code_to_cls(code) is not None, (t, code)
        assert type_ids(t), t
    for name, code in NAMED_BASES.items():
        assert code_to_cls(code) is not None, (name, code)
    assert type_ids("h2h") == {item_info(code_to_cls("ktr")).type}


# ---- inside the bot's pickup decision -------------------------------------

def test_bot_still_takes_potions_and_gold_with_a_strict_file():
    from bot.pickit_rules import evaluate_ground_item
    pk = make(pickup={"Runes": [{"Code": "r30", "Upgrade": False}]})
    hp = item("hp5")
    assert evaluate_ground_item(hp, None, external=pk) == "potion"
    assert evaluate_ground_item(item("r30"), None,
                                external=pk).startswith("d2agent")
    # a rune the file does not list: left, though the bot's own rules
    # would take it
    assert evaluate_ground_item(item("r05"), None, external=pk) is None
    assert evaluate_ground_item(item("r05"), None) is not None


def test_import_tool_copies_both_files_and_checks_json():
    sys.path.insert(0, os.path.join(ROOT, "tools"))
    import import_d2agent_pickit as T
    src, root = tempfile.mkdtemp(), tempfile.mkdtemp()
    try:
        for f in T.FILES:
            with open(os.path.join(src, f), "w") as fh:
                json.dump({"ItemRules": []} if f.startswith("Adv") else {},
                          fh)
        out = T.import_profile(src, "MINE", root=root)
        assert all(os.path.isfile(os.path.join(out[0], f)) for f in T.FILES)
    finally:
        shutil.rmtree(src, ignore_errors=True)
        shutil.rmtree(root, ignore_errors=True)


# ---- the user's own three profiles, when imported -------------------------

def _real(name):
    p = os.path.join(ROOT, "pickit", "d2agent", name)
    return D2AgentPickit.load(p) if os.path.isdir(p) else None


def test_the_users_profiles_load_and_differ_in_strictness():
    loose, very = _real("NOT STRICT"), _real("VERY STRICT")
    if loose is None or very is None:
        return                                    # not imported here
    assert loose.match(item("r01")) and not very.match(item("r01"))
    assert very.match(item("r20")) and loose.match(item("r20"))
    assert very.match(item("7wa", "superior", eth=True,
                           stats={194: 5, 17: 15}))
    assert loose.match(item("uap", "unique"))     # Harlequin Crest rules
    assert len(loose.rules) > len(very.rules)
