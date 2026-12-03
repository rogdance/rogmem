"""Regression for the 12-03 high-level fix: guardian decision layering.

Before the fix, a missing hub entrance (EXTERNAL fault) still went through the
"busy door is wedged" branch and killed the 18780 forwarder, with no re-launch
because there was no origin to launch with. These tests pin the layering so the
same regression cannot come back.
"""
import sys
from pathlib import Path

# The same regression file runs both from the repo (tests/ -> installer/) and
# from this machine's live deployment (~/.rogmem/).
_ROOT = Path(__file__).resolve().parent.parent
for _candidate in (_ROOT / "installer", Path.home() / ".rogmem", Path(__file__).resolve().parent):
    if (_candidate / "door_guardian.py").is_file():
        sys.path.insert(0, str(_candidate))
        break
else:
    raise RuntimeError("door_guardian.py not found next to this test")
import door_guardian as g  # noqa: E402

OLD = "http://127.0.0.1:10001"
NEW = "http://127.0.0.1:10002"


def test_external_fault_never_kills_the_door():
    # 隧道窗口被关、用户还没点远程访问：入口整体不可达。
    assert g.decide("busy", "", OLD, 50, True) == "wait_entrance"
    assert g.decide("dead", "", OLD, 50, True) == "wait_entrance"
    assert g.decide("healthy", "", OLD, 0, True) == "wait_entrance"


def test_old_policy_would_have_killed_the_door():
    """复现旧缺陷：origin 为空时，busy 计数到阈值仍无条件 kill_stuck_door。"""

    def legacy_effect(state, origin, streak):
        if state == "dead":
            return "launch" if origin else "noop"
        if state == "busy" and streak >= g.BUSY_STUCK_LIMIT:
            return "KILL"  # 旧代码在这里 kill_stuck_door()，随后 origin 为空不重拉
        return "noop"

    assert legacy_effect("busy", "", 50) == "KILL"
    assert g.decide("busy", "", OLD, 50, True) == "wait_entrance"


def test_external_fault_does_not_accumulate_wedge_evidence():
    assert g.streak_after("busy", "wait_entrance", 40) == 0
    # 隧道刚恢复时，旧证据不会让第一次抖动看起来像长期僵死
    assert g.decide("busy", OLD, OLD, 0, True) == "noop"


def test_entrance_drift_swaps_immediately():
    assert g.decide("busy", NEW, OLD, 1, True) == "swap"
    assert g.decide("dead", NEW, OLD, 1, True) == "swap"
    assert g.decide("healthy", NEW, OLD, 0, True) == "swap"


def test_dead_door_launches_only_after_cooldown():
    assert g.decide("dead", OLD, OLD, 0, True) == "launch"
    assert g.decide("dead", OLD, OLD, 0, False) == "noop"


def test_only_an_internal_wedge_is_recycled():
    assert g.decide("busy", OLD, OLD, g.BUSY_STUCK_LIMIT, True) == "recycle"
    assert g.decide("busy", OLD, OLD, g.BUSY_STUCK_LIMIT - 1, True) == "noop"


def test_healthy_is_noop_and_decays_evidence():
    assert g.decide("healthy", OLD, OLD, 0, True) == "noop"
    assert g.streak_after("healthy", "noop", 3) == 2
    assert g.streak_after("busy", "noop", 3) == 4


def test_run_never_touches_the_door_during_an_external_fault(monkeypatch):
    """Drive the real run() loop with all side effects stubbed.

    Entrance unreachable + busy door for 12 cycles (well past BUSY_STUCK_LIMIT):
    the fixed guardian must neither kill nor re-launch the forwarder.
    """
    calls = {"kill": 0, "launch": 0, "remember": 0}

    class StopLoop(Exception):
        pass

    class FakeTime:
        def __init__(self):
            self.n = 0

        def sleep(self, _seconds):
            self.n += 1
            if self.n >= 12:
                raise StopLoop()

        def monotonic(self):
            return 1000.0

    monkeypatch.setattr(g, "time", FakeTime())
    monkeypatch.setattr(g, "log", lambda _msg: None)
    monkeypatch.setattr(g, "hide_channel_windows", lambda: None)
    monkeypatch.setattr(g, "door_state", lambda _hub: "busy")
    monkeypatch.setattr(g, "find_entrance", lambda _hub: "")  # EXTERNAL fault
    monkeypatch.setattr(g, "current_origin", lambda: OLD)
    monkeypatch.setattr(g, "remembered_hub", lambda: "test-hub")
    monkeypatch.setattr(g, "remember", lambda _o: calls.__setitem__("remember", calls["remember"] + 1))
    monkeypatch.setattr(g, "kill_stuck_door", lambda: calls.__setitem__("kill", calls["kill"] + 1) or True)
    monkeypatch.setattr(g, "launch", lambda _o, _h: calls.__setitem__("launch", calls["launch"] + 1))

    try:
        g.run()
    except StopLoop:
        pass
    assert calls["kill"] == 0, "EXTERNAL fault must never kill our own door"
    assert calls["launch"] == 0
    assert calls["remember"] == 0


def test_window_policy_file_is_atomic(tmp_path):
    import json

    p = tmp_path / "guardian_atomic_probe.json"
    g.write_json_atomic(p, [1, 2, 3])
    assert json.loads(p.read_text(encoding="utf-8")) == [1, 2, 3]
    assert g.read_hwnd_set(p) == {1, 2, 3}
    p.unlink()
