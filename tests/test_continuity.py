"""A5 — the Librarian continuity file: seeding from the day-book, end-of-beat
touches (state, open loops, promises, notes), manual notes, corrupt-file
survival, heartbeat integration, and the API surface."""
import json


from library_runtime import letters
from library_runtime.continuity import Continuity, latest_daybook
from library_runtime.heartbeat import Heartbeat


# ------------------------------------------------------------------ helpers

def make_cont(tmp_path, **kw):
    return Continuity(str(tmp_path / "continuity.json"),
                      shelves_root=str(tmp_path), **kw)


def write_daybook(tmp_path, day="2026-12-14", line="Records on this day: activity 5 · jobs 2."):
    days = tmp_path / "library" / "shelves" / "days"
    days.mkdir(parents=True, exist_ok=True)
    (days / f"{day}.md").write_text(
        f"# Day Book — Sunday\n\n{line}\n\n## Tasks\n\n- something\n",
        encoding="utf-8")


def make_letter(tmp_path, to="Josh", subject="The reading chair", status="unread"):
    letters.create(sender="Jarvis", to=to, subject=subject, body="Sit here.",
                   status=status)


# ------------------------------------------------------------------- seeding

def test_seed_from_latest_daybook(tmp_path):
    write_daybook(tmp_path, "2026-12-13", "Records on this day: activity 1.")
    write_daybook(tmp_path, "2026-12-14", "Records on this day: activity 9 · jobs 3.")
    cont = make_cont(tmp_path)
    assert cont.read()["updated_at"] is None
    cont.seed()
    data = cont.read()
    assert data["seed"]["day"] == "2026-12-14"
    assert "activity 9" in data["seed"]["text"]
    assert len(data["notes"]) == 1
    assert "2026-12-14" in data["notes"][0]["text"]
    # re-seed is a no-op once alive
    cont.seed()
    assert cont.read()["seed"]["day"] == "2026-12-14"


def test_seed_without_daybook(tmp_path):
    cont = make_cont(tmp_path)
    cont.seed()
    data = cont.read()
    assert data["updated_at"] is not None
    assert data["seed"] is None
    assert data["notes"] == []


def test_latest_daybook_missing_dir(tmp_path):
    assert latest_daybook(str(tmp_path)) is None


# -------------------------------------------------------------------- touch

def test_touch_updates_state_and_loops(tmp_path):
    cont = make_cont(tmp_path)
    rec = {"beat": 1, "state": "tending", "reason": "2 letter(s) await a reply"}
    sig = {"queued": 2, "running": False, "pending_letters": 3,
           "pending_verifications": 1, "paused": False, "phase": "Tending"}
    out = cont.touch(rec, sig=sig, phase="Tending")
    assert out["state"] == "tending"
    assert out["was_doing"] == "Tending"
    kinds = {loop["kind"] for loop in out["open_loops"]}
    assert kinds == {"jobs", "letters", "verifications"}
    assert out["beat"] == 1
    # file on disk
    on_disk = json.loads((tmp_path / "continuity.json").read_text())
    assert on_disk["state"] == "tending"


def test_touch_notes_on_transition_and_every_n(tmp_path, monkeypatch):
    monkeypatch.setenv("LIBRARY_CONTINUITY_EVERY", "3")
    cont = make_cont(tmp_path)
    cont.touch({"beat": 1, "state": "idle", "reason": "quiet"}, sig={})
    assert len(cont.read()["notes"]) == 1  # transition from None
    cont.touch({"beat": 2, "state": "idle", "reason": "quiet"}, sig={})
    assert len(cont.read()["notes"]) == 1  # no transition, not every 3
    cont.touch({"beat": 3, "state": "tending", "reason": "letters"}, sig={})
    assert len(cont.read()["notes"]) == 2  # transition
    cont.touch({"beat": 4, "state": "tending", "reason": "letters"}, sig={})
    assert len(cont.read()["notes"]) == 2
    cont.touch({"beat": 6, "state": "tending", "reason": "letters"}, sig={})
    assert len(cont.read()["notes"]) == 3  # beat % 3 == 0


def test_notes_capped(tmp_path):
    cont = make_cont(tmp_path)
    for i in range(1, 40):
        cont.note(f"note {i}", beat=i)
    notes = cont.read()["notes"]
    assert len(notes) == 30
    assert notes[-1]["text"] == "note 39"


def test_corrupt_file_reseeds_quietly(tmp_path):
    (tmp_path / "continuity.json").write_text("{not json", encoding="utf-8")
    cont = make_cont(tmp_path)
    assert cont.read()["updated_at"] is None
    cont.touch({"beat": 1, "state": "idle", "reason": "quiet"}, sig={})
    assert cont.read()["state"] == "idle"


def test_touch_never_raises_on_broken_path(tmp_path):
    # a directory where the file should be -> save fails, touch swallows it
    (tmp_path / "continuity.json").mkdir()
    cont = make_cont(tmp_path)
    out = cont.touch({"beat": 1, "state": "idle", "reason": "quiet"}, sig={})
    assert out["state"] == "idle"


# ------------------------------------------------------------------ promises

def test_promises_from_letters_to_operator(tmp_path, monkeypatch):
    monkeypatch.setenv("LIBRARY_HOME", str(tmp_path))
    monkeypatch.setenv("LIBRARY_LETTERS_TELEGRAM", "0")
    (tmp_path / "library" / "letters").mkdir(parents=True)
    make_letter(tmp_path, to="Operator", subject="The reading chair")
    make_letter(tmp_path, to="Jarvis", subject="Not for Operator")
    cont = make_cont(tmp_path)
    cont.touch({"beat": 1, "state": "idle", "reason": "quiet"}, sig={})
    promises = cont.read()["promises"]
    assert len(promises) == 1
    assert "reading chair" in promises[0]["text"]


# ----------------------------------------------------------------- heartbeat

class FakeDesk:
    def __init__(self, tmp_path):
        mem = type("Mem", (), {"storage_dir": str(tmp_path)})()
        self.lib = type("Lib", (), {"memory": mem})()
        self.running = None
        self.phase = "Ready"
        self.thread = None
        self._jobs = []
        self.pause_file = type("PF", (), {"exists": lambda self: False})()

    def jobs(self):
        return list(self._jobs)


def test_heartbeat_writes_continuity(tmp_path, monkeypatch):
    # heartbeat reads letters through the global LIBRARY_HOME; point it at the
    # fixture so the host's real pending letters can't leak into the assertion.
    monkeypatch.setenv("LIBRARY_HOME", str(tmp_path))
    hb = Heartbeat(FakeDesk(tmp_path), beat_path=tmp_path / "heartbeat.jsonl")
    hb.desk._jobs = [{"status": "queued"}]
    hb.beat()
    data = hb.continuity.read()
    assert data["beat"] == 1
    assert data["state"] == "tending"
    assert any(l["kind"] == "jobs" for l in data["open_loops"])
    # status folds the summary in
    st = hb.status()
    assert st["continuity"]["beat"] == 1
    assert st["continuity"]["state"] == "tending"


def test_heartbeat_continuity_failure_not_fatal(tmp_path, monkeypatch):
    monkeypatch.setenv("LIBRARY_HOME", str(tmp_path))
    hb = Heartbeat(FakeDesk(tmp_path), beat_path=tmp_path / "heartbeat.jsonl")
    (tmp_path / "continuity.json").mkdir()  # broken save target
    rec = hb.beat()  # must not raise
    assert rec["beat"] == 1
    assert hb.status()["continuity"]["state"] == "idle"


# ----------------------------------------------------------------------- API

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


def test_api_continuity_endpoints(tmp_path, monkeypatch):
    monkeypatch.setenv("LIBRARY_HOME", str(tmp_path))
    monkeypatch.setenv("LIBRARY_LETTERS_TELEGRAM", "0")
    (tmp_path / "library" / "letters").mkdir(parents=True)
    client, app = _api_client(tmp_path, monkeypatch)

    r = client.get("/api/continuity")
    assert r.status_code == 200
    assert r.json()["updated_at"] is None  # not seeded until a beat

    r = client.post("/api/continuity/note", json={"text": ""})
    assert r.status_code == 400

    r = client.post("/api/continuity/note", json={"text": "The library remembers."})
    assert r.status_code == 200
    body = r.json()
    assert body["note_count"] == 1
    assert body["recent_notes"][-1]["text"] == "The library remembers."

    r = client.get("/api/heartbeat")
    assert r.status_code == 200
    assert r.json()["continuity"]["note_count"] == 1