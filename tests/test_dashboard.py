"""Dashboard feeds: alerts from the log, valuable finds by character level."""
import logging
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bot.alerts import AlertCenter, AlertLogHandler          # noqa: E402
from bot.valuables import ValuableLog, item_name, why_valuable  # noqa: E402


def make():
    center = AlertCenter(clock=lambda: 1000.0)
    log = logging.getLogger("d2r.test_dash")
    log.handlers[:] = []
    log.addHandler(AlertLogHandler(center))
    log.setLevel(logging.INFO)
    log.propagate = False
    return center, log


def test_faults_become_alerts_noise_does_not():
    c, log = make()
    log.warning("TOWN: FAILED identify magic lea#269@bag unid")
    log.warning("TOWN: FAILED identify magic lea#301@bag unid")
    log.warning("Orb reads 27% but memory says 61% -- using memory")
    log.warning("TOWN: inventory not seen after pressing I (try 1, ...)")
    log.error("memory town trip failed: boom")
    log.warning("WAYPOINT: the waypoint menu did not open -- walking")
    log.info("GEAR: hands off -- level 99")
    log.info("an ordinary line")
    alerts = c.snapshot()
    msgs = [a.message for a in alerts]
    assert not any("Orb reads" in m or "try 1" in m for m in msgs), msgs
    ident = [a for a in alerts if "identify" in a.message]
    assert len(ident) == 1 and ident[0].count == 2      # same fault
    assert ident[0].severity == "error"                 # FAILED
    sev = {a.message.split(":")[0]: a.severity for a in alerts}
    assert sev["memory town trip failed"] == "error"
    assert sev["WAYPOINT"] == "warning" and sev["GEAR"] == "info"
    assert len(c.active()) == 3                          # info not active
    c.dismiss()
    assert c.active() == []


def test_valuable_depends_on_level():
    assert why_valuable("lgl", 6, "armor", 8) == "rare: possible upgrade"
    assert why_valuable("lgl", 6, "armor", 90) is None
    assert why_valuable("r07", 2, "misc", 8) == "rune for runewords"
    assert why_valuable("r07", 2, "misc", 85) is None
    assert why_valuable("r30", 2, "misc", 85) == "high rune"
    assert why_valuable("buc", 7, "armor", 99) == "unique"
    assert why_valuable("cm2", 4, "misc", 12) is not None
    assert why_valuable("cm2", 4, "misc", 80) is None
    assert why_valuable("cm3", 4, "misc", 80) is not None
    assert "socket" in why_valuable("wnd", 2, "weapon", 8, sockets=2)
    assert why_valuable("wnd", 2, "weapon", 8, sockets=0) is None
    assert why_valuable("hp1", 2, "misc", 8) is None
    assert why_valuable("pk1", 2, "misc", 80) is not None
    assert item_name("r30") == "Ber Rune (#30)"
    assert item_name("gpv") == "Perfect Amethyst"
    assert item_name("gzv") == "Flawless Amethyst"
    assert item_name("gcw") == "Chipped Diamond"


def test_valuable_log_persists():
    d = tempfile.mkdtemp()
    path = os.path.join(d, "finds.jsonl")
    v = ValuableLog(path)
    v.add("r07", 2, "misc", 7, "Cold Plains", "rune for runewords", "Test")
    v.add("buc", 7, "armor", 8, "Stony Field", "unique", "Test")
    again = ValuableLog(path)
    recent = again.recent()
    assert [r["item"] for r in recent] == ["Unique Buckler",
                                           "Tal Rune (#7)"]
    assert recent[0]["char_level"] == 8 and recent[0]["area"] == \
        "Stony Field"


def test_engine_records_a_find_with_level_and_area():
    from types import SimpleNamespace
    from bot.fsm import BotEngine
    from bot.build_id import identify
    from bot.memory.d2r_items import code_to_cls
    d = tempfile.mkdtemp()
    eng = SimpleNamespace(
        character=identify(1, 8, [{"id": 36, "name": "Fire Bolt", "cls": 1,
                                   "hard": 7}], {}, "Testsorc"),
        cfg=SimpleNamespace(character_level=1),
        valuables=ValuableLog(os.path.join(d, "f.jsonl")),
        mem_nav=SimpleNamespace(_area=4))
    eng.area_name = lambda: BotEngine.area_name(eng)
    item = SimpleNamespace(cls=code_to_cls("r07"), quality=2, kind="misc",
                           stats={}, ethereal=False)
    BotEngine._loot_found(eng, item, "misc")
    junk = SimpleNamespace(cls=code_to_cls("hp1"), quality=2, kind="misc",
                           stats={}, ethereal=False)
    BotEngine._loot_found(eng, junk, "misc")
    recs = eng.valuables.recent()
    assert len(recs) == 1
    assert recs[0]["char_level"] == 8 and recs[0]["area"] == "Stony Field"


def test_valuable_session_resets_while_saving_history():
    d = tempfile.mkdtemp()
    path = os.path.join(d, "finds.jsonl")
    v1 = ValuableLog(path, load_existing=False)
    v1.add("r07", 2, "misc", 7, "Cold Plains", "rune for runewords", "Sorc1")
    v1.add("buc", 7, "armor", 8, "Stony Field", "unique", "Sorc1")
    assert v1.history_count() == 2

    # Simulated restart: load_existing=False clears Dashboard session items
    v2 = ValuableLog(path, load_existing=False)
    assert v2.recent() == []
    assert v2.history_count() == 2
    assert [r["item"] for r in v2.read_history()] == [
        "Unique Buckler", "Tal Rune (#7)"]

    # New session finds append to disk alongside prior finds
    v2.add("r30", 2, "misc", 85, "Chaos Sanctuary", "high rune", "Sorc2")
    assert len(v2.recent()) == 1
    assert v2.history_count() == 3
    assert [r["item"] for r in v2.read_history()] == [
        "Ber Rune (#30)", "Unique Buckler", "Tal Rune (#7)"]

    # Clearing the session clears memory only, preserving disk history
    ver_before = v2.version
    v2.clear_session()
    assert v2.recent() == []
    assert v2.version > ver_before
    assert v2.history_count() == 3


def test_user_control_hand_back_and_resume():
    import threading
    import time
    from bot.config import BotConfig
    import bot.input_controller as ic
    from bot.input_controller import InputController

    # This covers the "no background input" behaviour (workers wait while
    # the user has control). With D2R running on the test machine, the real
    # is_available() would say yes and workers would not wait -- so pin it.
    real_available = ic.background_input.is_available
    ic.background_input.is_available = lambda: False
    try:
        _hand_back_and_resume(BotConfig, InputController, threading, time)
    finally:
        ic.background_input.is_available = real_available


def _hand_back_and_resume(BotConfig, InputController, threading, time):
    actions = []
    cfg = BotConfig()
    cfg.dry_run = True
    inp = InputController(cfg, on_action=actions.append)

    inp.hold_key("alt")
    assert "alt" in inp._held
    assert inp.set_user_control(True) is True
    assert inp.user_control is True
    assert "alt" not in inp._held
    assert any("release_all" in a for a in actions)

    # Must not steal window focus while user has Mouse/KB
    assert inp.ensure_game_focus(100, 100) is False

    # Main thread and SurvivalThread must not block in _blocked()
    assert inp._blocked() is True
    surv_res = []
    t_surv = threading.Thread(
        target=lambda: surv_res.append(inp._blocked()),
        name="SurvivalThread",
    )
    t_surv.start()
    t_surv.join(timeout=1.0)
    assert surv_res == [True]

    # active_clock() pauses while user holds control
    t0 = inp.active_clock()
    time.sleep(0.15)
    t1 = inp.active_clock()
    assert (t1 - t0) < 0.05

    # Worker thread holds until user hands control back
    worker_done = threading.Event()
    actions.clear()

    def worker():
        inp.click(120, 240)
        worker_done.set()

    t_work = threading.Thread(target=worker, name="FSMThread", daemon=True)
    t_work.start()
    assert not worker_done.wait(timeout=0.15)
    assert not any("click left" in a for a in actions)

    assert inp.set_user_control(False) is False
    assert worker_done.wait(timeout=2.0)
    assert any("click left (120,240)" in a for a in actions)

    # stop_check unblocks a waiting worker without firing the queued click
    inp.stop_check = lambda: True
    inp.set_user_control(True)
    actions.clear()
    stopped_done = threading.Event()
    t_stop = threading.Thread(
        target=lambda: (inp.click(50, 60), stopped_done.set()),
        name="FSMThread",
        daemon=True,
    )
    t_stop.start()
    assert stopped_done.wait(timeout=1.0)
    assert not any("click left" in a for a in actions)
    inp.set_user_control(False)


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
