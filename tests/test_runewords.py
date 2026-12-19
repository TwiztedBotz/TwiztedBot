"""
Runewords (bot/runewords.py): every runeword of the game, for every class,
made when it beats what the wearer has (user, 2026-12-18: "Will the bot
automatically make rune words it can that it knows will benifit it ...
even if they are spread throughout the shared stash tabs?", and "This needs
to be applied to all runewords and across all classes for their own unique
specific needs").

Fixtures are the live reads of 2026-12-18 ~21:00 MT (Sparky, level 46
Blizzard Orb Sorceress, str 48 dex 25; Desert Guard level 45, str 135
dex 94): the Insight polearm in the shared tab, the Casque, Kite Shield and
War Scythe bases in the personal stash, the worn Spiked Shield holding two
flawless diamonds, the Runes tab without a Tal.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bot import merc as M                                          # noqa: E402
from bot import runewords as RW                                    # noqa: E402
from bot.gear import BuildProfile, KeepRules, plan_gear            # noqa: E402
from bot.memory.d2r_items import (Inventory, OwnedItem,             # noqa: E402
                                  code_to_cls)

_ids = [5000]


def item(code, stats=None, layered=None, q=2, flags=0x800810, mode=0,
         body=0, page=4, x=0, y=0, iid=None):
    _ids[0] += 1
    return OwnedItem(addr=0, cls=code_to_cls(code), id=iid or _ids[0],
                     mode=mode, quality=q, flags=flags, body=body, page=page,
                     x=x, y=y, stats=dict(stats or {}),
                     layered=dict(layered or {}))


def worn(code, slot, stats, q=2):
    from bot.memory.d2r_items import SLOT_BODY
    return item(code, stats, q=q, mode=1, body=SLOT_BODY[slot], page=0xFF)


def sorc():
    return BuildProfile(char_class="sorceress", main_skills={59, 64, 55})


def barb():
    # Whirlwind, Berserk: a melee barbarian
    return BuildProfile(char_class="barbarian", main_skills={151, 152})


# live stats, 2026-12-18
WSC = {23: 15, 24: 36, 68: 10, 72: 39, 73: 55, 194: 4}
XLM = {31: 68, 72: 16, 73: 24, 194: 2}
KIT = {20: 8, 31: 18, 72: 29, 73: 30, 194: 2}
SPK = {20: 10, 31: 25, 39: 28, 41: 28, 43: 28, 45: 28, 72: 40, 73: 40,
       194: 2}
YWN = {9: 106, 21: 2, 22: 8, 68: -10, 72: 15, 73: 15, 105: 20}
GIS = {21: 3, 22: 16, 23: 9, 24: 28, 72: 29, 73: 50, 194: 2}
MERC_9PA = {23: 34, 24: 75, 68: -10, 72: 52, 73: 65, 93: 10}
MERC_XHM = {0: 15, 31: 217, 72: 34, 73: 40, 99: 30, 136: 35, 141: 15}
MERC_GTH = {31: 170, 41: 30, 67: -5, 72: 46, 73: 55}
INSIGHT_LIVE = {0: 5, 1: 5, 2: 5, 3: 5, 21: 9, 23: 67, 24: 572, 48: 5,
                49: 30, 57: 154, 58: 154, 59: 125, 68: -10, 72: 28, 73: 50,
                80: 23, 105: 35, 119: 207, 138: 2, 159: 9, 194: 4, 326: 1}
RUNES_LIVE = {"r01": 1, "r02": 1, "r03": 1, "r04": 1, "r05": 1, "r08": 2,
              "r09": 5, "r10": 2, "r11": 2, "r12": 3, "r13": 1, "r14": 1,
              "r15": 1}


def sparky(worn_items=None):
    w = worn_items or {"right_hand": worn("ywn", "right_hand", YWN, q=4),
                       "left_hand": worn("spk", "left_hand", SPK)}
    return RW.Wearer("char", 46, 48, 25, w)


def desert_guard(weapon_stats=MERC_9PA):
    st = M.MercStatus(present=True, cls=338, level=45, strength=135,
                      dexterity=94)
    return RW.Wearer("merc", 45, 135, 94,
                     {"right_hand": worn("9pa", "right_hand", weapon_stats,
                                         q=4),
                      "head": worn("xhm", "head", MERC_XHM, q=5),
                      "torso": worn("gth", "torso", MERC_GTH, q=5)}, st)


def names(jobs):
    return {(j.rw.name, j.who, j.slot) for j in jobs}


# ---- the tables --------------------------------------------------------------

def test_every_complete_runeword_is_in_the_table():
    assert len(RW.ALL) == 99
    for name in ("Insight", "Lore", "Rhyme", "Spirit", "Enigma", "Infinity",
                 "Call to Arms", "Heart of the Oak", "Stealth", "Steel"):
        assert name in RW.BY_NAME, name
    assert RW.BY_NAME["Insight"].runes == ("r08", "r03", "r07", "r12")
    assert RW.BY_NAME["Lore"].runes == ("r09", "r12")
    assert RW.BY_NAME["Rhyme"].runes == ("r13", "r05")


def test_level_requirement_is_the_highest_rune():
    assert RW.BY_NAME["Insight"].level_req == 27       # Sol
    assert RW.BY_NAME["Lore"].level_req == 27
    assert RW.BY_NAME["Rhyme"].level_req == 29         # Shael
    assert RW.BY_NAME["Stealth"].level_req == 17       # Tal


def test_item_types_follow_the_game_hierarchy():
    insight, lore, rhyme, spirit = (RW.BY_NAME[n] for n in
                                    ("Insight", "Lore", "Rhyme", "Spirit"))
    assert insight.fits(34) and not insight.fits(30)   # polearm, not sword
    assert lore.fits(37) and lore.fits(76)             # helm, circlet
    assert rhyme.fits(2) and not rhyme.fits(37)
    assert spirit.fits(30) and spirit.fits(2)          # swords and shields
    # class-only bases count as their parents: paladin shields, necro heads
    assert rhyme.fits(71) and rhyme.fits(70)
    assert RW.socket_kind(34) == "weapon"
    assert RW.socket_kind(71) == "shield"
    assert RW.socket_kind(3) == "helm"                 # body armor too


# ---- the finished item ----------------------------------------------------

def test_insight_in_the_war_scythe_matches_the_live_insight():
    made = RW.made_item(RW.BY_NAME["Insight"], item("wsc", WSC), 45)
    st, lay = made.stats, made.layered
    assert made.runeword
    assert lay[(151, 120)] == 14                       # Meditation 12-17
    assert lay[(97, 9)] == 3                           # Critical Strike 1-6
    for sid in (0, 1, 2, 3):
        assert st[sid] == 5                            # +5 all attributes
    assert st[80] == 23 and st[105] == 35              # MF, FCR
    assert (st[48], st[49]) == (5, 30)                 # Ral: fire damage
    assert (st[57], st[58], st[59]) == (154, 154, 125) # Tal: poison
    assert st[138] == 2                                # Tir: mana per kill
    assert st[21] == 9                                 # Sol, as the game
    assert st[23] == int(15 * 3.30) + 9 and st[24] == int(36 * 3.30)
    # the same stats the game shows on the live Insight
    rw_keys = {0, 1, 2, 3, 21, 23, 24, 48, 49, 57, 58, 59, 80, 105, 119,
               138}
    assert rw_keys <= set(INSIGHT_LIVE) and rw_keys <= set(st)


def test_lore_and_rhyme_carry_the_runes_own_bonuses():
    lore = RW.made_item(RW.BY_NAME["Lore"], item("xlm", XLM), 46).stats
    assert lore[1] == 10 and lore[127] == 1 and lore[89] == 2
    assert lore[41] == 30                              # Ort in a helm
    assert lore[34] == 7                               # Sol in a helm
    rhyme = RW.made_item(RW.BY_NAME["Rhyme"], item("kit", KIT), 46).stats
    for sid in (39, 41, 43, 45):
        assert rhyme[sid] == 25
    assert rhyme[80] == 25 and rhyme[79] == 50
    assert rhyme[102] == 40                            # Rhyme 20 + Shael 20
    assert rhyme[27] == 15                             # Eth: mana regen


# ---- the plan: the live stash ---------------------------------------------

def live_bases():
    return [RW.Base(item("xlm", XLM), "personal"),
            RW.Base(item("kit", KIT), "personal"),
            RW.Base(item("wsc", WSC), "personal"),
            RW.Base(item("7vo", INSIGHT_LIVE, flags=0x4800810,
                         layered={(97, 9): 2, (151, 120): 14}), "shared")]


def test_live_stash_rhyme_now_lore_waits_insight_short_of_a_tal():
    plan = RW.plan_runewords(live_bases(), RUNES_LIVE, sorc(), sparky(),
                             desert_guard())
    assert names(plan.jobs) == {("Rhyme", "char", "left_hand")}
    job = plan.jobs[0]
    assert job.runes == ("r13", "r05") and job.base.where == "personal"
    assert job.new > job.old + 10
    lore = [n for n in plan.waiting if n.rw.name == "Lore" and n.who == "char"]
    assert lore and lore[0].why == "needs 59 strength, has 48"
    short = [n for n in plan.short if n.rw.name == "Insight"
             and n.who == "merc"]
    assert short and short[0].missing == ("r07",)
    # the finished Insight polearm is never a base
    assert not any(j.base.item.info.code == "7vo" for j in plan.jobs)


def test_a_tal_makes_insight_for_the_merc():
    runes = dict(RUNES_LIVE, r07=1)
    plan = RW.plan_runewords(live_bases(), runes, sorc(), sparky(),
                             desert_guard())
    assert ("Insight", "merc", "right_hand") in names(plan.jobs)
    job = next(j for j in plan.jobs if j.rw.name == "Insight")
    assert job.base.item.info.code == "wsc"
    assert job.runes == ("r08", "r03", "r07", "r12")


def test_runes_kept_for_a_better_runeword_one_rune_short():
    # Tir is needed by Insight (merc, one Tal short) and by Steel / Strength
    # in a two-socket sword for a barbarian: worth less, so held
    bases = live_bases() + [RW.Base(item("gis", GIS), "shared")]
    char = RW.Wearer("char", 46, 120, 80,
                     {"right_hand": worn("ywn", "right_hand", YWN, q=4)})
    plan = RW.plan_runewords(bases, RUNES_LIVE, barb(), char, desert_guard())
    insight = next(n for n in plan.short if n.rw.name == "Insight"
                   and n.who == "merc")
    for j in plan.jobs:
        if "r03" in j.runes:                     # spends the only Tir
            assert j.gain >= insight.gain
    shorts = {n.rw.name for n in plan.short}
    for n in plan.held:
        assert n.why.split(" (")[0].replace("runes kept for ", "") in shorts


def test_each_class_wants_its_own_runewords():
    bases = [RW.Base(item("gis", GIS), "bag")]
    runes = {"r03": 1, "r01": 1, "r11": 1}               # Tir El Amn
    melee = RW.plan_runewords(
        bases, runes, barb(),
        RW.Wearer("char", 46, 120, 80,
                  {"right_hand": worn("ywn", "right_hand", YWN, q=4)}))
    caster = RW.plan_runewords(bases, runes, sorc(), RW.Wearer(
        "char", 46, 120, 80,
        {"right_hand": worn("ywn", "right_hand", YWN, q=4)}))
    assert any(j.rw.name in ("Steel", "Strength") for j in melee.jobs)
    assert not caster.jobs                          # a sword is no wand


def test_paladin_shield_takes_shield_runewords_only_for_a_paladin():
    pal = BuildProfile(char_class="paladin", main_skills={112, 113})
    aegis = item("pa1", {31: 30, 20: 20, 194: 2})        # Targe
    assert aegis.info.class_only == "paladin"
    runes = {"r13": 1, "r05": 1}
    w = RW.Wearer("char", 46, 100, 60, {})
    assert ("Rhyme", "char", "left_hand") in names(
        RW.plan_runewords([RW.Base(aegis, "bag")], runes, pal, w).jobs)
    assert not RW.plan_runewords([RW.Base(aegis, "bag")], runes, sorc(),
                                 w).jobs


def test_a_job_cut_short_is_finished():
    base = RW.Base(item("kit", KIT), "bag", inside=("r13",))
    plan = RW.plan_runewords([base], {"r05": 1}, sorc(), sparky())
    assert plan.jobs and plan.jobs[0].runes == ("r05",)
    assert plan.jobs[0].describe().startswith("finish Rhyme")
    wrong = RW.Base(item("kit", KIT), "bag", inside=("r05",))
    assert not RW.plan_runewords([wrong], {"r13": 1}, sorc(),
                                 sparky()).jobs


def test_rules_switch_it_off_or_skip_a_runeword():
    off = RW.RunewordRules.of(KeepRules(make_runewords=False))
    assert not RW.plan_runewords(live_bases(), RUNES_LIVE, sorc(), sparky(),
                                 rules=off).jobs
    never = RW.RunewordRules(never=("Rhyme",))
    assert not RW.plan_runewords(live_bases(), RUNES_LIVE, sorc(), sparky(),
                                 rules=never).jobs


def test_magic_items_and_failed_bases_are_not_bases():
    kit = item("kit", KIT, q=4)
    assert not RW.plan_runewords([RW.Base(kit, "bag")], RUNES_LIVE, sorc(),
                                 sparky()).jobs
    kit = item("kit", KIT)
    assert not RW.plan_runewords([RW.Base(kit, "bag")], RUNES_LIVE, sorc(),
                                 sparky(), failed={kit.id}).jobs


def test_high_runes_need_a_bigger_gain():
    assert RW.rune_cost("r12") == 0.0
    assert RW.rune_cost("r30") == 45.0                  # Ber
    assert RW.rune_cost("r30") > RW.rune_cost("r20") > 0


# ---- what the merc carries is worth more to the build it helps ----------------

def test_meditation_on_the_merc_is_worth_most_to_a_caster():
    ins = RW.made_item(RW.BY_NAME["Insight"], item("wsc", WSC), 45)
    caster = M.score(ins, "right_hand", party="caster")
    melee = M.score(ins, "right_hand", party="melee")
    plain = M.score(ins, "right_hand")
    assert caster > melee > plain
    assert caster - plain == 14 * RW.AURA_VALUE[120]["caster"]


def test_merc_upgrades_count_the_aura_for_the_party():
    ins = RW.made_item(RW.BY_NAME["Insight"], item("wsc", WSC, page=0), 45)
    st = M.MercStatus(present=True, cls=338, level=45, strength=135,
                      dexterity=94)
    cur = worn("9pa", "right_hand", MERC_9PA, q=4)
    with_party = M.upgrades([ins], [cur], st, party="caster")
    without = M.upgrades([ins], [cur], st)
    assert with_party and with_party[0].gain > (without[0].gain
                                                if without else 0)


# ---- the gear plan never sells a runeword ------------------------------------

def test_a_runeword_in_the_bag_is_stashed_not_sold():
    ins = item("wsc", {**WSC, 80: 23}, flags=0x4800810, page=0,
               x=0, y=0)
    inv = Inventory(items=[ins], level=46, strength=48, dexterity=25,
                    gold=50000)
    plan = plan_gear(inv, sorc(), where="town")
    assert [d.item.id for d in plan.stash] == [ins.id]
    assert not plan.sell and not plan.drop


# ---- the Runes tab ------------------------------------------------------------

def test_rune_slot_points():
    assert RW.rune_slot_point("r07") == (457, 185)       # Tal
    assert RW.rune_slot_point("r01") == (94, 185)        # El, top left
    assert RW.rune_slot_point("r10")[1] > RW.rune_slot_point("r01")[1]
    assert RW.rune_slot_point("r33")[0] > RW.rune_slot_point("r32")[0]
    assert RW.rune_slot_point("r07", k=2.0) == (914, 370)
    assert RW.rune_slot_point("xyz") is None


# ---- the town trip: every step checked in memory (a simulated game) ----------

class SimStash:
    """The stash open, a base on the personal tab, runes in the Runes tab.
    `swap` makes the Runes tab hand out another rune than the one clicked
    (a wrong slot position)."""

    def __init__(self, swap=None, to_bag_after=None, vanish=False):
        import types
        from bot.memory import d2r_town as T
        self.T = T
        self.base = item("kit", KIT, x=2, y=1)          # personal stash
        self.items = [self.base]
        self.counts = {"r13": 1, "r05": 1}
        self.inside = []
        self.cursor = None
        self.tab = "personal"
        self.held = []
        self.swap = swap or {}
        self.clicks = []
        # the game puts the rune straight into the bag, a few reads later
        # (2026-12-18 23:31 MT: the count went down, the rune was not seen
        # 0.15 s after); or never shows it at all
        self.to_bag_after = to_bag_after
        self.vanish = vanish
        self.pending = []
        t = T.MemTown.__new__(T.MemTown)
        t.k = 1.0
        t.r = None
        t.nav = types.SimpleNamespace(_game=3)
        t.input = types.SimpleNamespace(
            click=self.click, hold_key=self.held.append,
            release_key=self.held.remove)
        t.sleep = lambda s: None
        t.interrupted = lambda: False
        t.inv = self.inv
        t.cursor_item = lambda: self.cursor
        t._held = lambda expected=None: self.cursor
        t.log = lambda *a, **k: None
        t._save_shot = lambda *a, **k: self.clicks.append(("shot", a))
        t._clear_cursor = lambda *a, **k: self.cursor is None
        self.t = t
        T.stash_tab_counts = lambda r: dict(self.counts)
        T.items_of = lambda r, addr: [object()] * len(self.inside) \
            if addr == self.base.addr else []
        self.base.addr = 0xBA5E

    def inv(self):
        for p in list(self.pending):
            p[1] -= 1
            if p[1] <= 0:
                self.pending.remove(p)
                free = [(cx, cy) for cy in range(4) for cx in range(10)
                        if not any(i.page == 0 and i is not self.cursor
                                   and i.x <= cx < i.x + i.size[0]
                                   and i.y <= cy < i.y + i.size[1]
                                   for i in self.items)]
                p[0].mode, p[0].page = 0, 0
                p[0].x, p[0].y = free[-1]
                self.items.append(p[0])
        return Inventory(items=[i for i in self.items
                                if i is not self.cursor],
                         level=46, strength=48, dexterity=25)

    def click(self, x, y, button="left"):
        T = self.T
        self.clicks.append((x, y, tuple(self.held)))
        for name, (tx, ty) in T.STASH_TABS.items():
            if (x, y) == (tx, ty):
                self.tab = name
                return
        ctrl = "ctrl" in self.held
        if self.tab == "personal" and ctrl and self.base.page == 4:
            w, h = self.base.size
            if (x, y) == T.grid_point(T.STASH_GRID, 2, 1, w, h, 1.0):
                self.base.page, self.base.x, self.base.y = 0, 0, 0
                return
        if self.tab == "runes" and not ctrl:
            for code in self.counts:
                if (x, y) == RW.rune_slot_point(code):
                    got = self.swap.get(code, code)
                    if self.counts.get(got, 0) > 0:
                        self.counts[got] -= 1
                        r = item(got, {}, q=2, flags=0x10, mode=4, page=0)
                        if self.vanish:
                            return
                        if self.to_bag_after is not None:
                            self.pending.append([r, self.to_bag_after])
                            return
                        self.items.append(r)
                        self.cursor = r
                    return
        bag = [i for i in self.items if i.page == 0 and i is not self.cursor]
        for it in bag:
            w, h = it.size
            if (x, y) != T.grid_point(T.BAG_GRID, it.x, it.y, w, h, 1.0):
                continue
            if ctrl and it.info.type == 75:         # back into the Runes tab
                self.items.remove(it)
                self.counts[it.info.code] = self.counts.get(it.info.code, 0) + 1
            elif self.cursor is None:
                self.cursor = it                    # picked up
                it.mode = 4
            elif it is self.base:
                self.inside.append(self.cursor.info.code)
                self.items.remove(self.cursor)
                self.cursor = None
                if self.inside == ["r13", "r05"]:
                    self.base.flags |= 0x4000000
            return
        if self.cursor is not None:                  # an empty bag cell
            for cx in range(10):
                for cy in range(4):
                    if (x, y) == T.grid_point(T.BAG_GRID, cx, cy, 1, 1, 1.0):
                        self.cursor.mode, self.cursor.page = 0, 0
                        self.cursor.x, self.cursor.y = cx, cy
                        self.cursor = None
                        return


def _rep():
    import types
    oks, fails = [], []
    return types.SimpleNamespace(ok=oks.append, fail=fails.append), oks, fails


def _restore(sim):
    from bot.memory import d2r_items
    sim.T.stash_tab_counts = d2r_items.stash_tab_counts
    sim.T.items_of = d2r_items.items_of


def test_town_makes_rhyme_base_from_stash_runes_from_the_tab():
    sim = SimStash()
    try:
        job = RW.Job(RW.BY_NAME["Rhyme"], RW.Base(sim.base, "personal"),
                     "char", "left_hand", ("r13", "r05"), 109.0, 67.0)
        rep, oks, fails = _rep()
        assert sim.T.MemTown.make_runeword(sim.t, job, rep), fails
        assert sim.inside == ["r13", "r05"] and sim.base.runeword
        assert sim.counts == {"r13": 0, "r05": 0}
        assert sim.cursor is None
        assert oks and oks[-1].startswith("made Rhyme")
        assert (RW.rune_slot_point("r13") + ((),)) in sim.clicks
    finally:
        _restore(sim)


def test_town_puts_a_wrong_rune_back_and_stops_for_the_game():
    sim = SimStash(swap={"r13": "r05"})        # Shael's spot gives an Eth
    try:
        job = RW.Job(RW.BY_NAME["Rhyme"], RW.Base(sim.base, "personal"),
                     "char", "left_hand", ("r13", "r05"), 109.0, 67.0)
        rep, oks, fails = _rep()
        assert not sim.T.MemTown.make_runeword(sim.t, job, rep)
        assert sim.inside == []                       # nothing socketed
        assert sim.counts == {"r13": 1, "r05": 1}     # the Eth went back
        assert "all" in sim.t._runeword_failed_now()
        assert any(c[0] == "shot" for c in sim.clicks)
        assert fails
    finally:
        _restore(sim)


def test_a_rune_that_lands_in_the_bag_a_moment_later_is_used():
    sim = SimStash(to_bag_after=4)
    try:
        job = RW.Job(RW.BY_NAME["Rhyme"], RW.Base(sim.base, "personal"),
                     "char", "left_hand", ("r13", "r05"), 109.0, 67.0)
        rep, oks, fails = _rep()
        assert sim.T.MemTown.make_runeword(sim.t, job, rep), fails
        assert sim.inside == ["r13", "r05"] and sim.base.runeword
    finally:
        _restore(sim)


def test_a_rune_nowhere_to_be_seen_stops_runewords_for_the_game():
    sim = SimStash(vanish=True)
    cleared = []
    sim.t._clear_cursor = lambda *a, **k: cleared.append(1) or True
    try:
        job = RW.Job(RW.BY_NAME["Rhyme"], RW.Base(sim.base, "personal"),
                     "char", "left_hand", ("r13", "r05"), 109.0, 67.0)
        rep, oks, fails = _rep()
        assert not sim.T.MemTown.make_runeword(sim.t, job, rep)
        assert sim.inside == []
        assert "all" in sim.t._runeword_failed_now()
        assert cleared                                  # cursor made safe
        assert any(c[0] == "shot" for c in sim.clicks)
    finally:
        _restore(sim)


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
