"""A3 — presence lamp truth: the lamp state is derived server-side from real
signals (heartbeat pulse, panel activity, letters, jobs, pause file) and comes
with *why*-lines for the tooltip. Exposed on /api/presence and folded into
/api/jarvis/status as `presence`."""
import datetime as dt
import time

import pytest

from library_runtime import presence


class FakeHB:
    """A heartbeat stand-in: fixed signals + status."""

    def __init__(self, signals=None, status=None):
        self._signals = signals or {}
        self._status = status or {"state": None}

    def signals(self):
        return dict(self._signals)

    def status(self):
        return dict(self._status)


class FakeDesk:
    def __init__(self, heartbeat=None, running=None, phase="Ready", jobs=None,
                 paused=False):
        self.heartbeat = heartbeat
        self.running = running
        self.phase = phase
        self._jobs = jobs or []
        self.paused = paused

        class _PauseFile:
            def exists(self_inner):
                return self.paused

        self.pause_file = _PauseFile()

    def jobs(self):
        return list(self._jobs)


def ts(minutes_ago):
    return (dt.datetime.now() - dt.timedelta(minutes=minutes_ago)).strftime(
        "%Y-%m-%dT%H:%M:%S")


@pytest.fixture
def panels(monkeypatch):
    """Control library/activity/_state.json through activity.get_state."""
    import activity
    state = {}

    def fake_get_state(pid=None):
        return state if pid is None else state.get(pid, {"status": "idle"})

    monkeypatch.setattr(activity, "get_state", fake_get_state)
    return state


def quiet_desk(**kw):
    """A desk with a heartbeat that reports everything quiet."""
    return FakeDesk(heartbeat=FakeHB(
        signals={"running": False, "phase": "", "queued": 0,
                 "pending_letters": 0, "paused": False},
        status={"state": "idle", "interval_s": 60.0, "beat_count": 3,
                "last_beat": {"reason": "the library is quiet",
                              "next_beat_in_s": 42.0}}), **kw)


# --------------------------------------------------------------- derivation

def test_quiet_library_is_idle(panels):
    snap = presence.snapshot(quiet_desk())
    assert snap["state"] == "idle"
    assert snap["label"] == presence.STATE_LABELS["idle"]
    assert snap["reasons"]  # always says why
    assert snap["heartbeat"]["state"] == "idle"


def test_heartbeat_tending_makes_the_lamp_manage(panels):
    desk = FakeDesk(heartbeat=FakeHB(
        signals={"running": False, "phase": "", "queued": 0,
                 "pending_letters": 0, "paused": False},
        status={"state": "tending", "interval_s": 300.0, "beat_count": 5,
                "last_beat": {"reason": "2 job(s) queued", "next_beat_in_s": 300}}))
    snap = presence.snapshot(desk)
    assert snap["state"] == "managing"
    assert "2 job(s) queued" in snap["reasons"]


def test_running_deep_job_is_deep(panels):
    desk = quiet_desk()
    desk.heartbeat = FakeHB(
        signals={"running": True, "phase": "compilation", "queued": 0,
                 "pending_letters": 0, "paused": False},
        status={"state": "deep"})
    snap = presence.snapshot(desk)
    assert snap["state"] == "deep"
    assert "deep work in progress (compilation)" in snap["reasons"]


def test_running_tending_job_is_managing(panels):
    desk = quiet_desk()
    desk.heartbeat = FakeHB(
        signals={"running": True, "phase": "dispatch", "queued": 1,
                 "pending_letters": 0, "paused": False},
        status={"state": "tending"})
    snap = presence.snapshot(desk)
    assert snap["state"] == "managing"


def test_paused_library_rests_to_idle(panels):
    desk = quiet_desk()
    desk.heartbeat = FakeHB(
        signals={"running": False, "phase": "", "queued": 4,
                 "pending_letters": 2, "paused": True},
        status={"state": "idle"})
    snap = presence.snapshot(desk)
    assert snap["state"] == "idle"
    assert "desk paused" in snap["reasons"][0]


def test_letters_lift_a_quiet_lamp(panels):
    desk = quiet_desk()
    desk.heartbeat = FakeHB(
        signals={"running": False, "phase": "", "queued": 0,
                 "pending_letters": 1, "paused": False},
        status={"state": "idle"})
    snap = presence.snapshot(desk)
    assert snap["state"] == "managing"
    assert any("letter" in r for r in snap["reasons"])


def test_running_panel_lifts_the_lamp(panels):
    panels["soul"] = {"status": "running", "updated": ts(0.2)}
    snap = presence.snapshot(quiet_desk())
    assert snap["state"] == "managing"
    assert snap["panels"]["active"] == ["soul"]
    assert "the soul panel is running" in snap["reasons"]


def test_recent_panel_lifts_a_quiet_lamp(panels):
    panels["memory"] = {"status": "success", "updated": ts(4)}
    panels["systems"] = {"status": "success", "updated": ts(11)}
    snap = presence.snapshot(quiet_desk())
    assert snap["state"] == "managing"
    assert any(r.startswith("memory ran 4m ago") for r in snap["reasons"])
    assert any("2 panels tended recently" in r for r in snap["reasons"])


def test_stale_panel_does_not_lift(panels):
    panels["old"] = {"status": "success", "updated": ts(90)}
    snap = presence.snapshot(quiet_desk())
    assert snap["state"] == "idle"
    assert snap["panels"]["recent"] == []


def test_panel_error_is_mentioned(panels):
    panels["router"] = {"status": "error", "updated": ts(6)}
    snap = presence.snapshot(quiet_desk())
    assert any("router panel last errored 6m ago" in r for r in snap["reasons"])


def test_no_heartbeat_at_all_still_works(panels, monkeypatch):
    # Desk without a heartbeat: presence reads the desk directly.
    import library_runtime.letters as letters_mod
    monkeypatch.setattr(letters_mod, "summary", lambda: {"unread": 0, "total": 0,
                                                          "archive_depth": 0, "latest": None})
    desk = FakeDesk(running=None, phase="Ready", jobs=[], paused=False)
    snap = presence.snapshot(desk)
    assert snap["state"] == "idle"
    assert snap["heartbeat"] == {}


def test_broken_activity_state_degrades(panels):
    panels["_weird"] = "not a dict"
    panels["bad"] = {"status": "success", "updated": "garbage"}
    snap = presence.snapshot(quiet_desk())
    assert snap["state"] == "idle"
    assert snap["panels"] == {"active": [], "recent": []}


# ------------------------------------------------------------------ minutes

def test_minutes_ago_and_labels():
    assert presence._minutes_ago(ts(5)) == pytest.approx(5.0, abs=0.2)
    assert presence._minutes_ago("nope") is None
    assert presence._when_label(0.4) == "just now"
    assert presence._when_label(5) == "5m ago"
    assert presence._when_label(150) == "2h ago"
    assert presence._when_label(3000) == "2d ago"


# --------------------------------------------------------------------- api

def test_presence_endpoints():
    from fastapi.testclient import TestClient
    from gui import app
    client = TestClient(app)
    r = client.get("/api/presence")
    assert r.status_code == 200
    snap = r.json()
    assert snap["state"] in ("idle", "managing", "deep")
    assert snap["label"] and snap["reasons"]
    st = client.get("/api/jarvis/status").json()
    assert "presence" in st and st["presence"]["state"] == snap["state"]