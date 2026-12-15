"""A7 — nightly consolidation: the heartbeat tend pass runs one overnight
pass (shelves compile, dossier stitch, stale-entry sweep, ledger rollup)
at/after the consolidation hour, files the report as its own dossier folio,
and supersedes the previous rollup claim. One per night, never fatal."""
import datetime
import json

import pytest

from library_runtime import consolidation, letters, shelves
from library_runtime.heartbeat import Heartbeat
from memory_ledger import MemoryLedger


@pytest.fixture(autouse=True)
def box(tmp_path, monkeypatch):
    monkeypatch.setenv("LIBRARY_HOME", str(tmp_path))
    monkeypatch.setenv("LIBRARY_LETTERS_TELEGRAM", "1")
    monkeypatch.setenv("LIBRARY_LETTERS_MESH_TARGETS", "")
    (tmp_path / "library").mkdir(parents=True, exist_ok=True)
    (tmp_path / "library" / "entries").mkdir(parents=True, exist_ok=True)
    return {"home": tmp_path}


class FakeMemory:
    def __init__(self, storage_dir, ledger=None):
        self.storage_dir = str(storage_dir)
        self.entries_dir = str(storage_dir / "entries") if hasattr(storage_dir, "__fspath__") else str(storage_dir) + "/entries"
        self.ledger = ledger


class FakeLib:
    def __init__(self, memory):
        self.memory = memory


class FakeDesk:
    def __init__(self, tmp_path, ledger=None):
        self.lib = FakeLib(FakeMemory(tmp_path / "library", ledger))
        self.running = None
        self.phase = "Ready"
        self.thread = None
        self._jobs = []
        self.verification = None
        self.heartbeat = None

        class _PauseFile:
            def exists(self):
                return False

        self.pause_file = _PauseFile()

    def jobs(self):
        return list(self._jobs)


def make_desk(tmp_path, ledger=None, **kw):
    desk = FakeDesk(tmp_path, ledger=ledger)
    hb = Heartbeat(desk, beat_path=tmp_path / "library" / "heartbeat.jsonl")
    desk.heartbeat = hb
    for k, v in kw.items():
        setattr(desk, k, v)
    return desk


def make_ledger(tmp_path):
    return MemoryLedger(str(tmp_path / "library" / "memory_records.jsonl"))


def active_rollups(ledger):
    return [r for r in ledger.list(status="active")
            if r.get("claim_key") == consolidation.ROLLUP_CLAIM_KEY]


# ------------------------------------------------------------------------ run

def test_run_files_report_archive_and_folio(box, tmp_path):
    ledger = make_ledger(tmp_path)
    desk = make_desk(tmp_path, ledger)
    desk.heartbeat.beat()  # one real beat so the pulse section has a beat
    result = consolidation.run(desk)
    day = result["day"]
    report = tmp_path / "library" / "consolidation" / f"{day}.md"
    assert report.is_file()
    text = report.read_text()
    for section in ("## Shelves", "## Pulse", "## Stale-entry sweep",
                    "## Ledger rollup"):
        assert section in text
    assert "1 heartbeat beat(s)" in text
    # The folio: its own dossier page in the entries dir.
    assert result["folio"]
    folios = list((tmp_path / "library" / "entries").glob(
        "*nightly_consolidation*.md"))
    assert len(folios) == 1
    assert "Nightly consolidation" in folios[0].read_text()
    # The compiled shelves picked the folio up as an entry record.
    recs = shelves.collect_entries(str(tmp_path))
    assert any("nightly_consolidation" in r.citation for r in recs)
    # State records the run.
    state = json.loads((tmp_path / "library" / "consolidation" /
                        "state.json").read_text())
    assert state["last_run"]["day"] == day
    assert state["last_run"]["folio"] == result["folio"]


def test_run_without_a_ledger_still_files_a_report(box, tmp_path):
    desk = make_desk(tmp_path, ledger=None)
    del desk.lib.memory.ledger  # no ledger at all
    result = consolidation.run(desk)
    text = (tmp_path / "library" / "consolidation" / f"{result['day']}.md").read_text()
    assert "No ledger attached to the desk." in text
    assert result["summary"]["rollup"]["filed"] is False


def test_one_per_night_and_force_bypasses(box, tmp_path):
    desk = make_desk(tmp_path, make_ledger(tmp_path))
    first = consolidation.run(desk)
    assert "summary" in first
    second = consolidation.run(desk)
    assert second["skipped"] == "already-run"
    assert second["report"] == first["report"]
    forced = consolidation.run(desk, force=True)
    assert forced["summary"]["day"] == first["day"]
    # Force files a fresh folio (same day, new folio id).
    assert forced["folio"] != first["folio"]
    assert len(list((tmp_path / "library" / "entries").glob(
        "*nightly_consolidation*.md"))) == 2


def test_compile_failure_never_kills_the_pass(box, tmp_path, monkeypatch):
    desk = make_desk(tmp_path, make_ledger(tmp_path))

    def boom(root):
        raise RuntimeError("shelves on fire")

    monkeypatch.setattr(shelves, "compile_shelves", boom)
    result = consolidation.run(desk)
    text = (tmp_path / "library" / "consolidation" / f"{result['day']}.md").read_text()
    assert "Compile failed: shelves on fire" in text
    assert result["summary"]["compile_error"]


# ------------------------------------------------------------- stale sweep

def test_stale_sweep_lists_old_candidates_only(box, tmp_path, monkeypatch):
    ledger = make_ledger(tmp_path)
    # One controllable clock for both the ledger's stamps and the sweep's
    # now (the ledger's _now is a str, the sweep's is a datetime). Dust is
    # proposed ten days before the shifted now; fresh is proposed at it.
    import memory_ledger as _ml
    real_now = consolidation._now
    fixed = real_now()
    shifted = fixed + datetime.timedelta(days=10)
    stamp = {"t": fixed.isoformat()}
    monkeypatch.setattr(_ml, "_now", lambda: stamp["t"])
    ledger.propose("A candidate left to gather dust for ten days.",
                   kind="fact", tags=["sweep-test"],
                   source_refs=["library/entries/dust.md"])
    stamp["t"] = shifted.isoformat()
    monkeypatch.setattr(consolidation, "_now", lambda: shifted)
    desk = make_desk(tmp_path, ledger)
    fresh = ledger.propose("A candidate proposed just now.",
                           kind="fact", tags=["sweep-test"],
                           source_refs=["library/entries/fresh.md"])
    stale = consolidation.stale_sweep(desk)
    assert len(stale) == 1
    assert stale[0]["id"] != fresh["id"]
    assert stale[0]["age_days"] == 10
    # The sweep reports, it never deletes.
    assert ledger.get(stale[0]["id"]) is not None
    # And the report names it.
    result = consolidation.run(desk, force=True)
    text = (tmp_path / "library" / "consolidation" / f"{result['day']}.md").read_text()
    assert "awaiting the Librarian's judgment: 1" in text


def test_stale_days_env(box, tmp_path):
    monkeypatch_days = 30
    assert consolidation.stale_days() == 7
    import os
    os.environ["LIBRARY_CONSOLIDATION_STALE_DAYS"] = str(monkeypatch_days)
    try:
        assert consolidation.stale_days() == monkeypatch_days
    finally:
        del os.environ["LIBRARY_CONSOLIDATION_STALE_DAYS"]


# ------------------------------------------------------------------- rollup

def test_rollup_claim_filed_then_superseded(box, tmp_path):
    ledger = make_ledger(tmp_path)
    ledger.propose("Some fact.", kind="fact", source_refs=["library/entries/fact.md"])
    ledger.confirm(ledger.list(status="candidate")[0]["id"])
    desk = make_desk(tmp_path, ledger)
    consolidation.run(desk)
    rollups = active_rollups(ledger)
    assert len(rollups) == 1
    assert "Nightly consolidation rollup" in rollups[0]["content"]
    # The next night: the rollup supersedes, still exactly one active.
    state_path = tmp_path / "library" / "consolidation" / "state.json"
    state = json.loads(state_path.read_text())
    state["last_run"]["day"] = "2020-01-01"  # pretend the last run was ages ago
    state_path.write_text(json.dumps(state))
    consolidation.run(desk)
    rollups = active_rollups(ledger)
    assert len(rollups) == 1
    assert rollups[0]["supersedes"]  # it superseded the previous rollup


def test_rollup_counts_and_pulse_claim(box, tmp_path):
    ledger = make_ledger(tmp_path)
    ledger.propose("The Librarian's pulse turned from idle to tending — "
                   "a job is running.", kind="project_state",
                   claim_key="heartbeat.pulse_state",
                   source_refs=["library/entries/pulse.md"])
    ledger.confirm(ledger.list(status="candidate")[0]["id"])
    desk = make_desk(tmp_path, ledger)
    rollup = consolidation.ledger_rollup(desk)
    assert rollup["available"] is True
    assert rollup["by_status"]["active"] == 1
    assert rollup["slotted_active"] == 1
    assert "pulse turned" in rollup["pulse_claim"]


# -------------------------------------------------------------------- tend

def test_tend_respects_the_consolidation_hour(box, tmp_path, monkeypatch):
    desk = make_desk(tmp_path, make_ledger(tmp_path))
    real_now = consolidation._now
    monkeypatch.setattr(consolidation, "_now",
                        lambda: real_now().replace(hour=10, minute=0))
    out = consolidation.tend(desk)
    assert out == {"skipped": "before-hour"}
    assert not list((tmp_path / "library" / "consolidation").glob("*.md"))
    monkeypatch.setattr(consolidation, "_now",
                        lambda: real_now().replace(hour=23, minute=30))
    out = consolidation.tend(desk)
    assert "summary" in out
    assert out["summary"]["day"] == consolidation._today()


def test_tend_disabled_by_env(box, tmp_path, monkeypatch):
    desk = make_desk(tmp_path, make_ledger(tmp_path))
    monkeypatch.setenv("LIBRARY_CONSOLIDATION", "0")
    assert consolidation.tend(desk) == {"skipped": "disabled"}


def test_heartbeat_beat_tends_the_consolidation(box, tmp_path, monkeypatch):
    monkeypatch.setenv("LIBRARY_CONSOLIDATION_HOUR", "0")  # always due
    monkeypatch.setenv("LIBRARY_DAILY_LETTER_HOUR", "23")  # letters stay quiet
    desk = make_desk(tmp_path, make_ledger(tmp_path))
    rec = desk.heartbeat.beat()
    assert rec["beat"] == 1
    assert len(list((tmp_path / "library" / "consolidation").glob("*.md"))) == 1
    # A second beat does not file a second report.
    desk.heartbeat.beat()
    assert len(list((tmp_path / "library" / "consolidation").glob("*.md"))) == 1


def test_broken_consolidation_never_kills_the_pulse(box, tmp_path, monkeypatch):
    monkeypatch.setenv("LIBRARY_CONSOLIDATION_HOUR", "0")
    monkeypatch.setenv("LIBRARY_DAILY_LETTER_HOUR", "23")
    desk = make_desk(tmp_path, make_ledger(tmp_path))

    def boom(d):
        raise RuntimeError("consolidation on fire")

    monkeypatch.setattr(consolidation, "tend", boom)
    rec = desk.heartbeat.beat()  # the beat must survive the fire
    assert rec["beat"] == 1


# ------------------------------------------------------------------ status

def test_status_reflects_the_last_pass(box, tmp_path):
    desk = make_desk(tmp_path, make_ledger(tmp_path))
    s = consolidation.status()
    assert s["enabled"] is True
    assert s["hour"] == 23
    assert s["stale_days"] == 7
    assert s["ran_today"] is False
    assert s["last"] is None
    consolidation.run(desk)
    s = consolidation.status()
    assert s["ran_today"] is True
    assert s["last"]["report"].endswith(".md")


# ---------------------------------------------------------------------- API

def test_api_consolidation_endpoints(box, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    import library_runtime.api as api_mod

    mem = MemoryLedger(str(tmp_path / "library" / "memory_records.jsonl"))

    class Mem:
        storage_dir = str(tmp_path)
        entries_dir = str(tmp_path / "library" / "entries")
        ledger = mem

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

    monkeypatch.setattr(api_mod, "assigned", lambda role: None)
    app = api_mod.create(L())
    client = TestClient(app)
    r = client.get("/api/consolidation")
    assert r.status_code == 200
    body = r.json()
    assert body["enabled"] is True
    assert body["hour"] == 23
    assert body["ran_today"] is False
    assert body["last"] is None
    r = client.post("/api/consolidation", json={})
    assert r.status_code == 200
    result = r.json()
    assert result["summary"]["day"] == consolidation._today()
    assert (tmp_path / "library" / "consolidation" /
            f"{result['day']}.md").is_file()
    # The rollup claim really landed on the ledger.
    assert len(active_rollups(mem)) == 1
    r = client.get("/api/consolidation")
    assert r.json()["ran_today"] is True
    # A second POST without force skips.
    r = client.post("/api/consolidation", json={})
    assert r.json()["skipped"] == "already-run"
    r = client.post("/api/consolidation", json={"force": True})
    assert "summary" in r.json()