"""A1 — self-modulating heartbeat: state derivation, interval modulation,
beat logging, and API exposure. A2/A8 — the pulse files real records on the
typed memory ledger (pulse-state claims on transitions, pulse notes every N
beats)."""
import json
import time

import pytest

from library_runtime.heartbeat import Heartbeat, PULSE_CLAIM_KEY
from memory_ledger import MemoryLedger


class FakeMemory:
    def __init__(self, storage_dir, ledger=None):
        self.storage_dir = str(storage_dir)
        self.ledger = ledger


class FakeLib:
    def __init__(self, storage_dir, ledger=None):
        # Mirrors the real shape: TheLibrary facade -> memory (TheLibraryMemory)
        # -> ledger (MemoryLedger).
        self.memory = FakeMemory(storage_dir, ledger=ledger)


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


def make_desk(tmp_path, ledger=None, **kw):
    desk = FakeDesk(FakeLib(tmp_path, ledger=ledger))
    for k, v in kw.items():
        setattr(desk, k, v)
    hb = Heartbeat(desk, beat_path=tmp_path / "heartbeat.jsonl")
    # X4 hysteresis is OFF in the mechanics tests by default (a single differing
    # beat transitions, as before); the dedicated hysteresis test enables it.
    hb.confirm_beats = 1
    return hb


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


def test_hysteresis_requires_consecutive_beats(tmp_path):
    """X4: a state change must persist ``confirm_beats`` consecutive beats before
    it is declared (a pulse-state claim filed), so one-beat flaps never pollute
    the ledger. 33 transitions / 43 pulse claims on 2026-12-17 were mostly flaps.
    """
    ledger = MemoryLedger(str(tmp_path / "memory_records.jsonl"))
    hb = make_desk(tmp_path, ledger=ledger)
    hb.confirm_beats = 3
    hb.beat()  # beat 1: idle, committed
    hb.desk.running = "job-1"
    hb.desk.phase = "Deep consolidation pass"
    hb.beat()  # beat 2: deep candidate, pending 1/3 — NOT declared
    assert hb.status()["transitions"] == []
    assert ledger.list(status="active") == []
    assert hb.status()["state"] == "idle"  # committed state unchanged
    hb.beat()  # beat 3: deep candidate, pending 2/3 — NOT declared
    assert hb.status()["transitions"] == []
    hb.beat()  # beat 4: deep confirmed (3 consecutive) — declared + claim filed
    assert len(hb.status()["transitions"]) == 1
    active = ledger.list(status="active")
    assert len(active) == 1
    assert active[0]["claim_key"] == PULSE_CLAIM_KEY
    assert "pulse turned from idle to deep" in active[0]["content"]
    assert hb.status()["state"] == "deep"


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


# ------------------------------------------------------------- memory (A2/A8)

def test_transition_files_a_pulse_claim(tmp_path):
    ledger = MemoryLedger(str(tmp_path / "memory_records.jsonl"))
    hb = make_desk(tmp_path, ledger=ledger)
    hb.beat()  # first beat: no transition yet, no memory write
    assert ledger.list() == []
    hb.desk.running = "job-9"
    hb.desk.phase = "Deep consolidation pass"
    hb.beat()  # idle -> deep: a transition
    active = ledger.list(status="active")
    assert len(active) == 1
    rec = active[0]
    assert rec["type"] == "project_state"
    assert rec["claim_key"] == PULSE_CLAIM_KEY
    assert "pulse turned from idle to deep" in rec["content"]
    assert rec["status"] == "active"
    assert rec["source_refs"][0].startswith("library/heartbeat.jsonl#L")
    assert rec["confidence"] == 0.9
    writes = hb.status()["memory_writes"]
    assert writes[-1]["kind"] == "transition"
    assert writes[-1]["memory_id"] == rec["id"]


def test_second_transition_supersedes_the_first(tmp_path):
    ledger = MemoryLedger(str(tmp_path / "memory_records.jsonl"))
    hb = make_desk(tmp_path, ledger=ledger)
    hb.beat()
    hb.desk.running = "job-9"
    hb.desk.phase = "Deep consolidation pass"
    hb.beat()  # idle -> deep
    hb.desk.running = None
    hb.desk.phase = "Ready"
    hb.beat()  # deep -> idle
    active = ledger.list(status="active")
    pulse = [r for r in active if r.get("claim_key") == PULSE_CLAIM_KEY]
    assert len(pulse) == 1
    assert "pulse turned from deep to idle" in pulse[0]["content"]
    superseded = ledger.list(status="superseded")
    assert len(superseded) == 1
    assert superseded[0]["superseded_by"] == pulse[0]["id"]
    assert hb.status()["memory_writes"][-1]["superseded"] == superseded[0]["id"]


def test_pulse_note_every_n_beats(tmp_path, monkeypatch):
    monkeypatch.setenv("LIBRARY_HEARTBEAT_MEM_EVERY", "3")
    ledger = MemoryLedger(str(tmp_path / "memory_records.jsonl"))
    hb = make_desk(tmp_path, ledger=ledger)
    hb.beat()
    hb.beat()
    assert ledger.list() == []  # beats 1-2: nothing filed
    hb.beat()  # beat 3: idle — gated (Josh 2026-12-17: no self-narrated resting)
    assert ledger.list() == []
    hb.desk.running = "job-9"
    hb.desk.phase = "Deep consolidation pass"
    hb.beat()  # beat 4: idle -> deep — a transition claim, not a note
    assert ledger.list(status="active")[0]["claim_key"] == PULSE_CLAIM_KEY
    hb.beat()  # beat 5: deep, 5 % 3 != 0 — nothing filed
    hb.beat()  # beat 6: deep, 6 % 3 == 0 — a pulse note (real activity)
    notes = [r for r in ledger.list(status="active") if r.get("claim_key") is None]
    assert len(notes) == 1
    assert "pulse-note" in notes[0]["tags"]
    assert "Pulse note #6" in notes[0]["content"]
    assert "the library is deep" in notes[0]["content"]
    assert hb.status()["memory_writes"][-1]["kind"] == "note"


def test_no_ledger_means_no_writes(tmp_path):
    hb = make_desk(tmp_path)  # FakeLib with ledger=None
    hb.beat()
    hb.desk.running = "job-1"
    hb.desk.phase = "Deep pass"
    hb.beat()
    assert hb.beat_path.exists()
    assert hb.status()["memory_writes"] == []


def test_broken_ledger_never_kills_the_pulse(tmp_path):
    class BrokenLedger:
        def list(self, **kw):
            raise RuntimeError("ledger on fire")

        def propose(self, *a, **kw):
            raise RuntimeError("ledger on fire")

        def confirm(self, *a, **kw):
            raise RuntimeError("ledger on fire")

        def supersede(self, *a, **kw):
            raise RuntimeError("ledger on fire")

    hb = make_desk(tmp_path, ledger=BrokenLedger())
    rec = hb.beat()
    assert rec["beat"] == 1
    hb.desk.running = "job-1"
    hb.desk.phase = "Deep pass"
    rec = hb.beat()  # transition through a broken ledger: beat still logs
    assert rec["transition"] is True
    lines = hb.beat_path.read_text().splitlines()
    assert len(lines) == 2


def test_flat_lib_ledger_fallback(tmp_path):
    # A facade exposing lib.ledger directly (no .memory) must still work.
    ledger = MemoryLedger(str(tmp_path / "memory_records.jsonl"))
    hb = make_desk(tmp_path, ledger=ledger)
    hb.desk.lib = type("FlatLib", (), {"ledger": ledger})()
    hb.beat()
    hb.desk.running = "job-1"
    hb.desk.phase = "Deep pass"
    hb.beat()
    assert len(ledger.list(status="active")) == 1


def test_beat_lineno_reflects_the_beat_log(tmp_path):
    ledger = MemoryLedger(str(tmp_path / "memory_records.jsonl"))
    hb = make_desk(tmp_path, ledger=ledger)
    hb.beat()
    hb.desk.running = "job-1"
    hb.desk.phase = "Deep pass"
    hb.beat()
    rec = ledger.list(status="active")[0]
    assert rec["source_refs"] == ["library/heartbeat.jsonl#L2"]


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


def test_heartbeat_loop_supervises_beat_failures(tmp_path, monkeypatch):
    """A beat() that raises must be counted + exposed in status()
    (loop_errors/consecutive_errors), never silently kill the pulse
    thread or vanish into stderr (2026-12-15 code upgrades)."""
    hb = make_desk(tmp_path)
    hb.interval = 0.1
    calls = {"n": 0}

    def flaky_beat():
        calls["n"] += 1
        if calls["n"] <= 2:
            raise RuntimeError("boom")
        return {"interval_s": 0.1, "state": "idle"}

    monkeypatch.setattr(hb, "beat", flaky_beat)
    hb.start()
    try:
        deadline = time.time() + 10
        while time.time() < deadline and calls["n"] < 3:
            time.sleep(0.05)
    finally:
        hb.stop(timeout=3)
    st = hb.status()
    assert calls["n"] >= 3  # recovered and kept beating
    assert st["consecutive_errors"] == 0  # reset on first success
    assert len(st["loop_errors"]) == 2
    assert st["loop_errors"][0]["error"] == "boom"
    assert st["loop_errors"][1]["consecutive"] == 2