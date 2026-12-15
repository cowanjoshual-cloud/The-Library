"""A1 — self-modulating heartbeat: state derivation, interval modulation,
beat logging, and API exposure."""
import json
import time
from pathlib import Path

import pytest

from library_runtime.heartbeat import Heartbeat


class FakeMemory:
    def __init__(self, storage_dir):
        self.storage_dir = str(storage_dir)


class FakeLib:
    def __init__(self, storage_dir):
        self.memory = FakeMemory(storage_dir)


class FakeDesk:
    def __init__(self, lib):
        self.lib = lib
        self.running = None
        self.phase = "Ready"
        self.thread = None
        self._jobs = []
        self._letters = 0
        self.paused = False

        class _PauseFile:
            def __init__(self, desk):
                self.desk = desk

            def exists(self):
                return self.desk.paused

        self.pause_file = _PauseFile(self)

    def jobs(self):
        return list(self._jobs)


def make_desk(tmp_path, **kw):
    desk = FakeDesk(FakeLib(tmp_path))
    for k, v in kw.items():
        setattr(desk, k, v)
    return Heartbeat(desk, beat_path=tmp_path / "heartbeat.jsonl")


# --------------------------------------------------------------- derivation

def test_idle_when_quiet(tmp_path):
    hb = make_desk(tmp_path)
    sig = hb.signals()
    state, reason = hb.derive_state(sig)
    assert state == "idle"
    assert "quiet" in reason


def test_deep_phase_slows_the_pulse(tmp_path):
    hb = make_desk(tmp_path, running="job-1", phase="Compiling knowledge folios")
    sig = hb.signals()
    state, _ = hb.derive_state(sig)
    assert state == "deep"
    assert hb.choose_interval("deep") >= hb.choose_interval("tending") >= hb.choose_interval("idle")


def test_running_job_is_tending(tmp_path):
    hb = make_desk(tmp_path, running="job-1", phase="Writing a mailbox reply")
    state, _ = hb.derive_state(hb.signals())
    assert state == "tending"


def test_queued_jobs_are_tending(tmp_path):
    hb = make_desk(tmp_path)
    hb.desk._jobs = [{"status": "queued"}]
    state, reason = hb.derive_state(hb.signals())
    assert state == "tending"
    assert "queued" in reason


def test_paused_rests_to_idle(tmp_path):
    hb = make_desk(tmp_path, running="job-1", phase="Deep research")
    hb.desk.paused = True
    state, _ = hb.derive_state(hb.signals())
    assert state == "idle"


def test_env_overrides(monkeypatch, tmp_path):
    monkeypatch.setenv("LIBRARY_HEARTBEAT_IDLE", "5")
    monkeypatch.setenv("LIBRARY_HEARTBEAT_DEEP", "120")
    hb = make_desk(tmp_path)
    assert hb.choose_interval("idle") == 5.0
    assert hb.choose_interval("deep") == 120.0


# ------------------------------------------------------------------- beats

def test_beat_logs_and_modulates(tmp_path):
    hb = make_desk(tmp_path)
    first = hb.beat()
    assert first["state"] == "idle"
    assert first["beat"] == 1
    assert first["interval_s"] > 0

    hb.desk.running = "job-2"
    hb.desk.phase = "Deep consolidation pass"
    second = hb.beat()
    assert second["state"] == "deep"
    assert second["prev_state"] == "idle"
    assert second["transition"] is True
    assert second["interval_s"] > first["interval_s"]

    lines = [json.loads(l) for l in hb.beat_path.read_text().splitlines()]
    assert len(lines) == 2
    assert lines[1]["state"] == "deep"
    assert "reason" in lines[0] and "signals" in lines[0]


def test_status_counts_transitions(tmp_path):
    hb = make_desk(tmp_path)
    hb.beat()
    hb.desk._jobs = [{"status": "queued"}]
    hb.beat()
    st = hb.status()
    assert st["state"] == "tending"
    assert st["beat_count"] == 2
    assert st["transitions"][-1] == {"ts": pytest.approx(st["transitions"][-1]["ts"], abs=5),
                                     "from": "idle", "to": "tending", "beat": 2}
    assert len(st["recent"]) >= 1


def test_thread_starts_stops_and_beats(tmp_path):
    hb = make_desk(tmp_path)
    hb.start()
    try:
        deadline = time.time() + 5
        while time.time() < deadline and hb.beat_count < 1:
            time.sleep(0.05)
        assert hb.beat_count >= 1
        assert hb.status()["running"] is True
    finally:
        hb.stop(timeout=3)
    assert hb.status()["running"] is False
    assert hb.beat_path.exists()


# --------------------------------------------------------------------- API

def test_api_exposes_heartbeat(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    import library_runtime.api as api_mod

    class Mem:
        storage_dir = str(tmp_path)
        entries_dir = str(tmp_path)

        def status(self):
            return {}

    class Reg:
        def __init__(self):
            self._d = {}

        def get(self, pid):
            return self._d.get(pid)

        def register(self, panel):
            self._d[getattr(panel, "id", str(panel))] = panel

    class L:
        memory = Mem()
        panel_registry = Reg()
        gateway = type("G", (), {"open_access": False})()
        document_rag = Mem()

        def list_panels(self):
            return []

    lib = L()
    monkeypatch.setattr(api_mod, "assigned", lambda role: None)
    app = api_mod.create(lib)
    client = TestClient(app)
    r = client.get("/api/heartbeat")
    assert r.status_code == 200
    body = r.json()
    assert body["state"] in ("idle", "tending", "deep")
    assert "log" in body