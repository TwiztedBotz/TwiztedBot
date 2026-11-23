"""Belt manager: drinking, pickup and town decisions (2026-11-15 runs)."""

import os as _os  # noqa: E402
import sys as _sys  # noqa: E402
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))

from bot.belt_plan import (BeltLayout, BeltView, CachedBelt, column_needs,
                           drink_column, landing_column, pickup_decision,
                           town_drinks)

L = BeltLayout(("hp", "hp", "mp", "rv"))


def test_layout_from_profile():
    class Cfg:
        class belt:
            column_types = ["healing", "healing", "mana", "rejuv"]
    assert BeltLayout.from_config(Cfg()).kinds == ("hp", "hp", "mp", "rv")

    class Bad:
        class belt:
            column_types = ["['1'", "'2']"]
    assert BeltLayout.from_config(Bad()).kinds == ("hp", "hp", "mp", "rv")


def test_landing_rule():
    # same kind with room first, else the first EMPTY column, else the bag
    v = BeltView.of(2, "hp hp", "hp", "", "")
    assert landing_column(v, "hp") == 1
    v = BeltView.of(2, "hp hp", "hp hp", "", "")
    assert landing_column(v, "hp") == 2          # the mana column!
    v = BeltView.of(2, "hp hp", "hp hp", "mp mp", "rv rv")
    assert landing_column(v, "hp") is None       # bag


def test_pickup_keeps_columns_for_their_kind():
    full_hp = BeltView.of(2, "hp hp", "hp hp", "", "")
    call = pickup_decision(full_hp, L, "hp", {"hp": 0, "mp": 1, "rv": 0}, 20)
    assert not call.pick and "mana column 3" in call.reason
    # ...but a mana potion goes straight into its column
    assert pickup_decision(full_hp, L, "mp", {}, 20).pick
    # an empty rejuv column may take overflow while no rejuv is owned
    v = BeltView.of(2, "hp hp", "hp hp", "mp mp", "")
    call = pickup_decision(v, L, "hp", {"hp": 0, "mp": 0, "rv": 0}, 20)
    assert call.pick and call.lands == 3
    # ...not once a rejuv sits in the bag waiting for that column
    call = pickup_decision(v, L, "hp", {"hp": 0, "mp": 0, "rv": 1}, 20)
    assert not call.pick
    # rejuvenation is always taken
    assert pickup_decision(full_hp, L, "rv", {}, 20).pick


def test_pickup_when_out_of_a_kind_entirely():
    # no healing anywhere: a healing potion in the mana column beats none
    v = BeltView.of(2, "", "", "mp", "rv")
    v.cols[0] = ["mp"]               # the healing columns hold mana strays
    v.cols[1] = ["mp"]
    call = pickup_decision(v, L, "hp", {"hp": 0}, 20)
    assert call.pick


def test_pickup_to_bag_has_a_limit():
    full = BeltView.of(2, "hp hp", "hp hp", "mp mp", "rv rv")
    assert pickup_decision(full, L, "hp", {"hp": 1}, 20).pick
    assert not pickup_decision(full, L, "hp", {"hp": 4}, 20).pick
    assert not pickup_decision(full, L, "mp", {"mp": 0}, 0).pick


def test_drink_strays_first():
    # 13:53 belt: healing in the mana and rejuv columns
    v = BeltView.of(2, "hp hp", "hp hp", "hp hp", "hp")
    assert drink_column(v, L, "hp") == 2         # key 3: frees the mana column
    v = BeltView.of(2, "hp", "hp hp", "mp", "")
    assert drink_column(v, L, "hp") == 1         # fuller healing column
    assert drink_column(v, L, "mp") == 2
    assert drink_column(v, L, "rv") is None      # really out


def test_town_plan_for_the_1353_belt():
    v = BeltView.of(2, "hp hp", "hp hp", "hp hp", "hp")
    bag = {"hp": 0, "mp": 0, "rv": 1}
    drinks = town_drinks(v, L, bag, gold=1789)
    assert drinks == [2, 2, 3]
    need = column_needs(v, L, drinks)
    assert need["mp"] == 2 and need["hp"] == 0
    # no rejuv in the bag: the rejuv column keeps its healing overflow
    drinks = town_drinks(v, L, {"rv": 0}, gold=1789)
    assert drinks == [2, 2]
    # broke: nothing drunk that cannot be bought back
    assert town_drinks(v, L, {"rv": 0}, gold=50) == []


def test_cached_belt_rereads_after_invalidate():
    calls = []

    class Inv:
        belt_rows = 1

        def belt(self):
            return {}

    def read():
        calls.append(1)
        return Inv()
    cb = CachedBelt(read, ttl=60)
    cb(); cb()
    assert len(calls) == 1
    cb.invalidate(); cb()
    assert len(calls) == 2


def test_survival_drinks_from_memory_belt():
    import types
    from bot.survival import SurvivalMonitor
    pressed = []
    sm = SurvivalMonitor.__new__(SurvivalMonitor)
    sm.input = types.SimpleNamespace(
        press_key=lambda k, with_shift=False: pressed.append(k))
    sm.state = types.SimpleNamespace(potions_drunk=0)
    sm._empty_warned = {}
    sm.belt = types.SimpleNamespace(
        _last_read=1.0, state=types.SimpleNamespace(summary=lambda: "-"),
        available=lambda *a: "1")
    view = BeltView.of(2, "hp hp", "hp hp", "hp hp", "hp")
    sm.mem_belt = lambda: view
    sm.belt_layout = L
    assert sm._drink("heal") and pressed == ["3"]   # the stray in col 3
    assert not sm._drink("mana")                   # memory: really none
    assert pressed == ["3"]
    assert not sm.belt_empty("heal") and sm.belt_empty("mana")


def test_rejuv_blocking_the_mana_column():
    from bot.belt_plan import rejuv_blocking
    # 14:57: rejuvenation picked up into the empty mana column
    v = BeltView.of(2, "hp hp", "hp hp", "rv", "hp")
    assert rejuv_blocking(v, L, "mp") == 2
    assert rejuv_blocking(BeltView.of(2, "hp", "hp", "mp", "rv"), L,
                          "mp") is None


def test_bag_reserve_of_mana_is_bought():
    from bot.readiness import plan_supplies

    class Info:
        def __init__(self, potion=None, code="x"):
            self.potion, self.code = potion, code

    class It:
        def __init__(self, potion, slot):
            self.info, self.x = Info(potion), slot

    class Inv:
        belt_rows = 2
        gold = 1861

        def belt(self):
            return {0: It("hp", 0), 4: It("hp", 4), 1: It("hp", 1),
                    5: It("hp", 5), 2: It("rv", 2), 3: It("hp", 3)}

        def potions(self, where):
            return {"hp": 0, "mp": 0, "rv": 0}

        def bag_free_cells(self):
            return 20

        def charges(self, a, b):
            return 10

        def tome(self, code):
            class Tome:
                quantity = 10
            return Tome()

        def bag(self):
            return []

        def in_slot(self, slot):
            # a 2-row sash is worn (belt_rows = 2); nothing else matters here
            return It(None, 8) if slot == "belt" else None
    need = plan_supplies(Inv(), None, ("hp", "hp", "mp", "rv"))
    # the mana column is blocked by a rejuv: the bag reserve (2 since the
    # user's 18:31 clutter report) is bought anyway (was 0 at 14:57)
    assert need.mp == 2, need.as_dict()


def test_survival_uses_blocking_rejuv_for_mana():
    import types
    from bot.survival import SurvivalMonitor
    pressed = []
    sm = SurvivalMonitor.__new__(SurvivalMonitor)
    sm.input = types.SimpleNamespace(
        press_key=lambda k, with_shift=False: pressed.append(k))
    sm.state = types.SimpleNamespace(potions_drunk=0)
    sm._empty_warned = {}
    sm.belt = types.SimpleNamespace(
        _last_read=1.0, state=types.SimpleNamespace(summary=lambda: "-"),
        available=lambda *a: None)
    view = BeltView.of(2, "hp hp", "hp hp", "rv", "hp")
    sm.mem_belt = lambda: view
    sm.belt_layout = L
    assert not sm._drink("mana")
    assert sm._drink_blocking_rejuv("mp") and pressed == ["3"]


def test_town_drinks_uses_bag_potion_and_low_gold_for_sparky_belt():
    layout = BeltLayout(("hp", "hp", "mp", "mp"))
    v = BeltView.of(1, "hp", "hp", "hp", "hp")
    # 34 gold + 1 mp1 in bag: frees column 3 for bag mp1, keeps column 4 (cannot afford 60g)
    assert town_drinks(v, layout, {"hp": 2, "mp": 1, "rv": 0}, gold=34) == [2]
    # 84 gold + 1 mp1 in bag: frees both columns (col 3 <- bag, col 4 <- buy 1 mp1 at 60g)
    assert town_drinks(v, layout, {"hp": 2, "mp": 1, "rv": 0}, gold=84) == [2, 3]
    # 84 gold + 0 mp1 in bag: frees only 1 column (affordable at 60g)
    assert town_drinks(v, layout, {"hp": 2, "mp": 0, "rv": 0}, gold=84) == [2]
    # 34 gold + 0 mp1 in bag: cannot refill either mana column
    assert town_drinks(v, layout, {"hp": 2, "mp": 0, "rv": 0}, gold=34) == []


if __name__ == "__main__":
    from tests._selfrun import run
    raise SystemExit(run(globals()))
