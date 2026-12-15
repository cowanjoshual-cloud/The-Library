"""A4 — the task verification loop: the queue store, the evidence weighing,
the heartbeat tend pass, the API surface, the concierge hook, and the shelves
rendering (day-book Verifications + dossier Verdicts)."""
import json
import time
from pathlib import Path

import pytest

from jobs import JobStore
from library_runtime import concierge, letters
from library_runtime.verification import VerificationQueue, weigh
from library_runtime.heartbeat import Heartbeat
from library_runtime import shelves
from memory_ledger import MemoryLedger


# ------------------------------------------------------------------ fixtures

class FakeDesk:
    def __init__(self, tmp_path, ledger=None):
        mem = type("Mem", (), {"storage_dir": str(tmp_path), "ledger": ledger})()
        self.lib = type("Lib", (), {"memory": mem})()
        self.store = JobStore(str(tmp_path / "jobs.json"))
        self.verification = VerificationQueue(str(tmp_path / "library" / "verification.json"))
        self.running = None
        self.phase = "Ready"
        self.thread = None
        self._jobs = []
        self.paused = False
        desk = self
        self.pause_file = type("PF", (), {"exists": lambda self: desk.paused})()

    def jobs(self):
        return list(self._jobs)

    def enqueue(self, text, owner, key=None):
        job = self.store.create("jarvis_panel", owner, {"text": text})
        self._jobs.append(self.store.get(job["id"]))
        return self.store.get(job["id"])


@pytest.fixture
def desk_env(tmp_path, monkeypatch):
    """Isolated LIBRARY_HOME so letters land in tmp, telegram stays quiet."""
    monkeypatch.setenv("LIBRARY_HOME", str(tmp_path))
    monkeypatch.setenv("LIBRARY_LETTERS_TELEGRAM", "0")
    (tmp_path / "library" / "letters").mkdir(parents=True, exist_ok=True)
    return tmp_path


def make_job(desk, status="done", answer="The soil pH is 6.8.", steps=2):
    job = desk.store.create("search_panel", "jarvis", {"text": "measure soil pH"})
    jid = job["id"]
    if status == "done":
        desk.store.dispatch(jid)
        desk.store.mark_working(jid)
        result = {"steps_count": steps}
        if answer:
            result["final_answer"] = answer
        desk.store.complete(jid, result)
    elif status == "failed":
        desk.store.dispatch(jid)
        desk.store.fail(jid, "the panel caught fire")
    elif status == "working":
        desk.store.dispatch(jid)
        desk.store.mark_working(jid)
    return desk.store.get(jid)


# --------------------------------------------------------------- queue store

def test_submit_pending_and_dedupe(desk_env):
    desk = FakeDesk(desk_env)
    rec = desk.verification.submit("measure soil pH", "jarvis", job_id="j1")
    assert rec["status"] == "pending"
    assert rec["id"].startswith("ver_")
    # same job again -> the same record, not a duplicate
    again = desk.verification.submit("measure soil pH", "jarvis", job_id="j1")
    assert again["id"] == rec["id"]
    # a different task without a job files separately
    other = desk.verification.submit("compile the annex")
    assert other["id"] != rec["id"]
    assert desk.verification.pending_count() == 2
    assert desk.verification.get(rec["id"])["task"] == "measure soil pH"


def test_submit_requires_a_task(desk_env):
    desk = FakeDesk(desk_env)
    with pytest.raises(ValueError):
        desk.verification.submit("   ")


def test_summary_counts(desk_env):
    desk = FakeDesk(desk_env)
    j = make_job(desk)
    desk.verification.submit("a", "jarvis", job_id=j["id"])
    desk.verification.submit("b", "jarvis")
    desk.verification.decide(list(desk.verification._records)[0], "accepted", "fine")
    s = desk.verification.summary()
    assert s["total"] == 2 and s["pending"] == 1 and s["accepted"] == 1
    assert s["items"][0]["task"] in ("a", "b")


# ------------------------------------------------------------- evidence rules

def test_weigh_rules(desk_env):
    desk = FakeDesk(desk_env)
    done = make_job(desk, "done", answer="6.8")
    v, why = weigh(desk, {"job_id": done["id"]})
    assert v == "accepted" and "6.8" in why

    silent = make_job(desk.store and desk, "done", answer="")
    v, why = weigh(desk, {"job_id": silent["id"]})
    assert v == "rejected" and "no answer" in why

    failed = make_job(desk, "failed")
    v, why = weigh(desk, {"job_id": failed["id"]})
    assert v == "rejected" and "caught fire" in why

    working = make_job(desk, "working")
    v, _ = weigh(desk, {"job_id": working["id"]})
    assert v is None  # still open -> stays pending

    assert weigh(desk, {"job_id": None}) == (None, "")
    assert weigh(desk, {"job_id": "missing"}) == (None, "")


# --------------------------------------------------------------- deciding

def test_decide_writes_letter_and_ledger(desk_env):
    ledger = MemoryLedger(str(desk_env / "memory_records.jsonl"))
    desk = FakeDesk(desk_env, ledger=ledger)
    job = make_job(desk)
    rec = desk.verification.submit("measure soil pH", "jarvis", job_id=job["id"])

    decided = desk.verification.decide(rec["id"], "accepted",
                                       "Job completed and left a result.", desk=desk)
    assert decided["status"] == "accepted"
    assert decided["verdict"] == "accepted"
    assert decided["decided_at"]

    # the rationale letter exists in the letterbox
    assert decided["letter_id"]
    folios = list((desk_env / "library" / "letters").glob("*.json"))
    assert folios, "no letter written"
    letter = json.loads(folios[0].read_text())
    assert letter["letter_type"] == "verification"
    assert "measure soil pH" in letter["body"]
    assert "ACCEPTED" in letter["body"] or "Accepted" in letter["body"] or "accepted" in letter["body"]

    # the decision stands on the ledger
    assert decided["memory_id"]
    active = ledger.list(status="active")
    claims = [r for r in active if r.get("claim_key") == f"verification.{rec['id']}"]
    assert len(claims) == 1
    assert claims[0]["source_refs"] == ["library/verification.json"]
    assert "verification" in claims[0]["tags"]

    # persisted on disk, idempotent re-decide
    disk = json.loads((desk_env / "library" / "verification.json").read_text())
    assert disk["records"][rec["id"]]["status"] == "accepted"
    again = desk.verification.decide(rec["id"], "rejected", "changed my mind", desk=desk)
    assert again["status"] == "accepted"  # decided once is decided


def test_decide_survives_a_broken_echo(desk_env, monkeypatch):
    """No ledger, no letterbox writes: the queue record still decides."""
    desk = FakeDesk(desk_env, ledger=None)
    rec = desk.verification.submit("orphan work", "jarvis")
    monkeypatch.setattr(letters, "create", lambda *a, **kw: (_ for _ in ()).throw(OSError("nope")))
    decided = desk.verification.decide(rec["id"], "rejected", "nothing to show", desk=desk)
    assert decided["status"] == "rejected"
    assert decided["memory_id"] is None
    assert decided["letter_id"] is None


# ------------------------------------------------------------- review pass

def test_review_pending_decides_only_weighable(desk_env):
    desk = FakeDesk(desk_env)
    done = make_job(desk, "done", answer="6.8")
    failed = make_job(desk, "failed")
    working = make_job(desk, "working")
    desk.verification.submit("done task", "jarvis", job_id=done["id"])
    desk.verification.submit("failed task", "jarvis", job_id=failed["id"])
    desk.verification.submit("working task", "jarvis", job_id=working["id"])
    desk.verification.submit("no job at all", "jarvis")

    decided = desk.verification.review_pending(desk)
    verdicts = {d["task"]: d["verdict"] for d in decided}
    assert verdicts == {"done task": "accepted", "failed task": "rejected"}
    assert desk.verification.pending_count() == 2  # working + no-job stay


def test_review_pending_respects_the_limit(desk_env):
    desk = FakeDesk(desk_env)
    for i in range(4):
        j = make_job(desk, "done", answer=f"answer {i}")
        desk.verification.submit(f"task {i}", "jarvis", job_id=j["id"])
    decided = desk.verification.review_pending(desk, limit=2)
    assert len(decided) == 2
    assert desk.verification.pending_count() == 2


def test_review_limit_env(desk_env, monkeypatch):
    monkeypatch.setenv("LIBRARY_VERIFICATION_PER_BEAT", "1")
    desk = FakeDesk(desk_env)
    for i in range(3):
        j = make_job(desk, "done", answer=f"a{i}")
        desk.verification.submit(f"task {i}", "jarvis", job_id=j["id"])
    assert len(desk.verification.review_pending(desk)) == 1


# ---------------------------------------------------------- heartbeat wiring

def test_signals_and_derivation(tmp_path, monkeypatch):
    monkeypatch.setenv("LIBRARY_HOME", str(tmp_path))
    monkeypatch.setenv("LIBRARY_LETTERS_TELEGRAM", "0")
    desk = FakeDesk(tmp_path)
    hb = Heartbeat(desk, beat_path=tmp_path / "heartbeat.jsonl")
    assert hb.signals()["pending_verifications"] == 0

    job = make_job(desk, "working")
    desk.verification.submit("measure soil pH", "jarvis", job_id=job["id"])
    sig = hb.signals()
    assert sig["pending_verifications"] == 1
    state, reason = hb.derive_state(sig)
    assert state == "tending" and "verdict" in reason


def test_beat_tends_the_queue(tmp_path, monkeypatch):
    monkeypatch.setenv("LIBRARY_HOME", str(tmp_path))
    monkeypatch.setenv("LIBRARY_LETTERS_TELEGRAM", "0")
    ledger = MemoryLedger(str(tmp_path / "memory_records.jsonl"))
    desk = FakeDesk(tmp_path, ledger=ledger)
    hb = Heartbeat(desk, beat_path=tmp_path / "heartbeat.jsonl")
    job = make_job(desk, "done", answer="6.8")
    rec = desk.verification.submit("measure soil pH", "jarvis", job_id=job["id"])

    hb.beat()
    assert desk.verification.pending_count() == 0
    assert desk.verification.get(rec["id"])["verdict"] == "accepted"
    tended = hb.status()["verifications"]
    assert len(tended) == 1
    assert tended[0]["id"] == rec["id"] and tended[0]["verdict"] == "accepted"


def test_beat_without_a_queue_is_fine(tmp_path, monkeypatch):
    monkeypatch.setenv("LIBRARY_HOME", str(tmp_path))
    monkeypatch.setenv("LIBRARY_LETTERS_TELEGRAM", "0")

    class NoQueueDesk(FakeDesk):
        def __init__(self, p):
            super().__init__(p)
            del self.verification

    desk = NoQueueDesk(tmp_path)
    hb = Heartbeat(desk, beat_path=tmp_path / "heartbeat.jsonl")
    rec = hb.beat()  # no explosion, no verdicts
    assert rec["beat"] == 1
    assert hb.status()["verifications"] == []


# ------------------------------------------------------------ concierge hook

def test_concierge_submit_files_a_verification(desk_env):
    desk = FakeDesk(desk_env)
    out = concierge.submit(desk, "ask the Librarian to measure soil pH", "jarvis", key="k1")
    pend = desk.verification.pending()
    assert len(pend) == 1
    assert pend[0]["job_id"] == out["job"]
    assert pend[0]["task"] == "ask the Librarian to measure soil pH"


def test_concierge_submit_skips_completed_work(desk_env):
    desk = FakeDesk(desk_env)
    job = desk.store.create("jarvis_panel", "jarvis", {"text": "old work"})
    # mark the store's job done so enqueue's idempotent path returns it
    desk.store.dispatch(job["id"])
    desk.store.mark_working(job["id"])
    desk.store.complete(job["id"], {"final_answer": "already here"})

    class DoneDesk(FakeDesk):
        def enqueue(self, text, owner, key=None):
            return self.store.get(job["id"])

    out = concierge.submit(DoneDesk(desk_env), "old work", "jarvis", key="k1")
    assert out["final_answer"].startswith("That work already completed")
    assert desk.verification.pending_count() == 0


# ---------------------------------------------------------------------- API

def _api_client(tmp_path, monkeypatch):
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
        base_dir = str(tmp_path)

        def list_panels(self):
            return []

    lib = L()
    monkeypatch.setattr(api_mod, "assigned", lambda role: None)
    app = api_mod.create(lib)
    return TestClient(app), app


def test_api_verification_endpoints(tmp_path, monkeypatch):
    monkeypatch.setenv("LIBRARY_HOME", str(tmp_path))
    monkeypatch.setenv("LIBRARY_LETTERS_TELEGRAM", "0")
    (tmp_path / "library" / "letters").mkdir(parents=True, exist_ok=True)
    client, app = _api_client(tmp_path, monkeypatch)
    desk = app.state.desk

    r = client.get("/api/verification")
    assert r.status_code == 200 and r.json()["total"] == 0

    r = client.post("/api/verification/submit", json={"task": "  "})
    assert r.status_code == 400

    r = client.post("/api/verification/submit",
                    json={"task": "measure soil pH", "submitted_by": "jarvis"})
    assert r.status_code == 200
    rec = r.json()
    assert rec["status"] == "pending"

    r = client.post(f"/api/verification/{rec['id']}/decide", json={"verdict": "maybe"})
    assert r.status_code == 400
    r = client.post("/api/verification/nope/decide", json={"verdict": "accepted"})
    assert r.status_code == 404

    r = client.post(f"/api/verification/{rec['id']}/decide",
                    json={"verdict": "accepted", "rationale": "the result checks out"})
    assert r.status_code == 200
    assert r.json()["status"] == "accepted"
    assert r.json()["letter_id"]

    r = client.get("/api/verification")
    s = r.json()
    assert s["accepted"] == 1 and s["pending"] == 0

    r = client.get("/api/jarvis/status")
    v = r.json()["verification"]
    assert v["accepted"] == 1 and "items" not in v


# ------------------------------------------------------------------- shelves

def _write_shelves_root(root: Path, job_id):
    (root / "library").mkdir(parents=True, exist_ok=True)
    created = time.time() - 86400
    jobs = {job_id: {"panel": "soil", "owner": "jarvis", "status": "done",
                     "created": created,
                     "payload": {"text": "measure soil pH"},
                     "result": {"final_answer": "6.8", "steps_count": 2}}}
    (root / "library" / "jobs.json").write_text(json.dumps({"jobs": jobs}))
    verif = {"version": 1, "updated_at": "2026-12-14T09:00:00", "records": {
        "ver_20261214_090000_aabbcc": {
            "id": "ver_20261214_090000_aabbcc", "task": "measure soil pH",
            "submitted_by": "jarvis", "job_id": job_id, "status": "accepted",
            "submitted_at": "2026-12-14T08:00:00", "decided_at": "2026-12-14T09:00:00",
            "verdict": "accepted", "rationale": "Job completed and left a result.",
            "letter_id": "let_x", "memory_id": "mem_x", "decided_by": "librarian"}}}
    (root / "library" / "verification.json").write_text(json.dumps(verif))


def test_collect_and_render_verification(tmp_path):
    job_id = "54f115f320efabcd"
    _write_shelves_root(tmp_path, job_id)

    recs = shelves.collect_verification(str(tmp_path))
    assert len(recs) == 1
    r = recs[0]
    assert r.kind == "verification" and r.day == "2026-12-14"
    assert r.fields["verdict"] == "ACCEPTED"
    assert r.citation == "library/verification.json"

    report = shelves.compile_shelves(str(tmp_path))
    assert report["counts"].get("verification") == 1

    day = (tmp_path / "library" / "shelves" / "days" / "2026-12-14.md").read_text()
    assert "## Verifications" in day
    assert "**ACCEPTED**" in day and "measure soil pH" in day
    assert "verifications 1" in day

    index = (tmp_path / "library" / "shelves" / "index.md").read_text()
    assert "verifications 1" in index

    dossiers = list((tmp_path / "library" / "shelves" / "dossiers").glob("*.md"))
    assert dossiers
    dos = dossiers[0].read_text()
    assert "## Verdicts" in dos and "**ACCEPTED**" in dos


def test_collect_verification_tolerates_junk(tmp_path):
    (tmp_path / "library").mkdir(parents=True)
    assert shelves.collect_verification(str(tmp_path)) == []
    (tmp_path / "library" / "verification.json").write_text("{not json")
    assert shelves.collect_verification(str(tmp_path)) == []
    (tmp_path / "library" / "verification.json").write_text(json.dumps(
        {"records": {"v1": {"id": "v1", "status": "pending", "decided_at": None},
                      "v2": {"id": "v2", "status": "accepted", "decided_at": "bad"},
                      "v3": {"id": "v3", "status": "rejected",
                             "decided_at": "2026-12-14T09:00:00",
                             "task": "x", "rationale": "y"}}}))
    recs = shelves.collect_verification(str(tmp_path))
    assert len(recs) == 1 and recs[0].fields["id"] == "v3"


# ------------------------------------------------------------------ presence

def test_presence_says_why_the_lamp_glights(desk_env):
    from library_runtime import presence

    class NoHeartbeat(FakeDesk):
        def __init__(self, p):
            super().__init__(p)
            self.heartbeat = None

    desk = NoHeartbeat(desk_env)
    desk.verification.submit("measure soil pH", "jarvis")
    snap = presence.snapshot(desk)
    assert snap["state"] == "managing"
    assert any("verdict" in r for r in snap["reasons"])
    assert snap["signals"]["pending_verifications"] == 1