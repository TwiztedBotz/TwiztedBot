"""Quest bosses: done when the boss is dead, not when the level is swept."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bot.memory.d2r import Unit                       # noqa: E402
from bot.memory.d2r_bosses import BossWatch, QUEST_BOSSES  # noqa: E402
from bot.planner import (CharProgress, Progression,    # noqa: E402
                         next_objective)


class FakeReader:
    def __init__(self, units, at=(10.0, 20.0)):
        self.list = units
        self.at = at

    def units(self, types=None):
        return list(self.list)

    def player(self):
        import types as _t
        return _t.SimpleNamespace(x=self.at[0], y=self.at[1])


def mon(uid, cls, mode=1, life=100):
    return Unit(addr=0x1000 + uid, type=1, cls=cls, id=uid, mode=mode,
                x=10.0, y=20.0, stats={6: life})


def test_countess_alive_then_dead():
    countess = mon(7, 45)
    stalker = mon(8, 45)
    flags = {7: 0x02, 8: 0}
    r = FakeReader([stalker, countess])
    w = BossWatch(r, lambda uid, addr=None: flags.get(uid, 0))
    assert w.check("countess", 24) == "unseen"        # not her level
    assert w.check("countess", 25) == "alive"
    countess.mode = 12
    assert w.check("countess", 25) == "dead"
    r.list = []                                        # corpse unloaded
    assert w.check("countess", 25) == "dead"           # remembered


def test_ordinary_dark_stalker_is_not_the_countess():
    r = FakeReader([mon(8, 45, mode=12)])
    w = BossWatch(r, lambda uid, addr=None: 0)
    assert w.check("countess", 25) == "unseen"


def test_any_super_unique_in_her_level_counts():
    # class table off: still the only super unique in Tower Cellar 5
    r = FakeReader([mon(9, 46, mode=0)])
    w = BossWatch(r, lambda uid, addr=None: 0x02 | 0x08)
    assert w.check("countess", 25) == "dead"


def test_andariel_by_class():
    r = FakeReader([mon(3, 156, life=0)])
    w = BossWatch(r, lambda uid, addr=None: 0)
    assert w.check("andariel", 37) == "dead"


def test_planner_sends_level_10_to_tower_cellar_5():
    prog = Progression()
    cp = CharProgress()
    cp.mark_done("den_of_evil")
    cp.claimed.append(cp.key("den_of_evil"))
    obj = next_objective(10, prog, cp,
                         can_do={"den_of_evil", "claim:den_of_evil",
                                 "countess"})
    assert obj.kind == "quest" and obj.quest == "countess"
    assert obj.area == QUEST_BOSSES["countess"].area == 25
    cp.mark_done("countess")
    obj = next_objective(10, prog, cp,
                         can_do={"den_of_evil", "claim:den_of_evil",
                                 "countess"})
    assert obj.quest != "countess"


def test_route_reaches_tower_cellar_5():
    from bot.memory.d2r_nav import route_hop
    here, path = 1, []
    for _ in range(20):
        hop = route_hop(here, 25)
        if hop is None:
            break
        path.append(hop)
        here = hop[0]
    assert here == 25
    assert (20, "warp") in path and (25, "warp") in path
    assert (10, "warp") in path        # Stony Field -> Underground Passage


def test_swept_without_boss_resweeps_then_fails():
    from types import SimpleNamespace
    from bot import fsm as F
    cls = next(v for v in vars(F).values()
               if isinstance(v, type) and hasattr(v, "_boss_missing"))
    cp = CharProgress()
    saved = []
    cp.save = lambda path: saved.append(path)
    nav = SimpleNamespace(cleared={25}, visited={25: {1, 2}},
                          area=lambda: 25)
    me = SimpleNamespace(BOSS_SWEEPS=3, _char_progress=cp,
                         _progress_path="p.json",
                         boss_watch=BossWatch(FakeReader([]),
                                              lambda u, a=None: 0))
    obj = SimpleNamespace(quest="countess", area=25)
    assert cls._boss_missing(me, obj, nav) is True     # sweep 2
    assert 25 not in nav.cleared and nav.visited[25] == set()
    nav.cleared.add(25)
    assert cls._boss_missing(me, obj, nav) is True     # sweep 3
    assert cp.failed == {}
    nav.cleared.add(25)
    assert cls._boss_missing(me, obj, nav) is True     # failure counted
    assert cp.failed == {cp.key("countess"): 1}
    # a quest without a boss: the sweep finishes it
    assert cls._boss_missing(me, SimpleNamespace(quest="den_of_evil",
                                                 area=8), nav) is False


def test_a_sweep_elsewhere_does_not_count():
    """17:44 live: obj.area 20 (old progression.json) was 'swept' in the
    one-room Forgotten Tower: 3 sweeps and a failure in one second."""
    from types import SimpleNamespace
    from bot import fsm as F
    cls = next(v for v in vars(F).values()
               if isinstance(v, type) and hasattr(v, "_boss_missing"))
    cp = CharProgress()
    cp.save = lambda path: None
    nav = SimpleNamespace(cleared={20}, visited={}, area=lambda: 20)
    me = SimpleNamespace(BOSS_SWEEPS=3, _char_progress=cp,
                         _progress_path="p.json",
                         boss_watch=BossWatch(FakeReader([]),
                                              lambda u, a=None: 0))
    obj = SimpleNamespace(quest="countess", area=20)
    for _ in range(5):
        nav.cleared.add(20)
        assert cls._boss_missing(me, obj, nav) is True
    assert cp.failed == {} and 20 not in nav.cleared


def test_saved_plan_cannot_move_a_quest():
    import json
    import tempfile
    from bot.planner import Progression
    d = tempfile.mkdtemp()
    path = os.path.join(d, "progression.json")
    Progression.load(path)                       # writes the defaults
    data = json.load(open(path))
    for q in data["quests"]:
        if q["key"] == "countess":
            q["area"] = 20                       # the 13:47 file
            q["level"]["normal"] = 11            # a user preference
    json.dump(data, open(path, "w"))
    prog = Progression.load(path)
    c = next(q for q in prog.quests if q.key == "countess")
    assert c.area == 25 and c.level["normal"] == 11


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)


def test_countess_gone_after_being_hurt_counts_as_dead():
    # 18:28 live: killed in a fight before a town trip; back from town her
    # body was unloaded and she stayed "seen alive" -> 3 more sweeps
    countess = mon(7, 45, life=900)
    countess.stats[7] = 1000
    r = FakeReader([countess])
    w = BossWatch(r, lambda uid, addr=None: 0x02)
    assert w.check("countess", 25) == "alive"
    countess.stats[6] = 300                        # hurt: 30%
    assert w.check("countess", 25) == "alive"
    r.list = []                                    # gone, we stand there
    assert w.check("countess", 25) == "dead"


def test_countess_out_of_sight_at_full_life_is_not_dead():
    countess = mon(7, 45, life=1000)
    countess.stats[7] = 1000
    r = FakeReader([countess])
    w = BossWatch(r, lambda uid, addr=None: 0x02)
    assert w.check("countess", 25) == "alive"
    r.list = []
    assert w.check("countess", 25) == "alive"      # never hurt: not dead
    countess.stats[6] = 200
    r.list = [countess]
    assert w.check("countess", 25) == "alive"
    r.list = []
    r.at = (300.0, 300.0)                          # we walked far away
    assert w.check("countess", 25) == "alive"      # her room is unloaded
