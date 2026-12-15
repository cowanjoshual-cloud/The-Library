"""A6 — the daily letter: the Librarian writes Josh one day-book digest a
day, filed to the mailbox and delivered at dawn. Grounded facts only,
deterministic digest as the floor, one per dawn, heartbeat tend pass."""
import datetime
import json

import pytest

from library_runtime import daily_letter, letters
from library_runtime.heartbeat import Heartbeat


@pytest.fixture(autouse=True)
def box(tmp_path, monkeypatch):
    monkeypatch.setenv("LIBRARY_HOME", str(tmp_path))
    monkeypatch.setenv("LIBRARY_LETTERS_TELEGRAM", "1")
    monkeypatch.setenv("LIBRARY_LETTERS_MESH_TARGETS", "")
    pings = []
    monkeypatch.setattr(letters, "_telegram_ping",
                        lambda subject, body: pings.append((subject, body)) or {"ok": True})
    (tmp_path / "library").mkdir(parents=True, exist_ok=True)
    return {"pings": pings, "home": tmp_path}


class FakeMemory:
    def __init__(self, storage_dir):
        self.storage_dir = str(storage_dir)


class FakeLib:
    def __init__(self, storage_dir):
        self.memory = FakeMemory(storage_dir)


class FakeDesk:
    def __init__(self, tmp_path, **kw):
        self.lib = FakeLib(tmp_path)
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
        for k, v in kw.items():
            setattr(self, k, v)

    def jobs(self):
        return list(self._jobs)


def make_hb(tmp_path, **kw):
    desk = FakeDesk(tmp_path, **kw)
    hb = Heartbeat(desk, beat_path=tmp_path / "library" / "heartbeat.jsonl")
    desk.heartbeat = hb
    return hb


def fake_brain(monkeypatch, answer):
    monkeypatch.setattr("library_runtime.models.ask_brain",
                        lambda lib, model, prompt, limit=0, structured=False: answer)
    monkeypatch.setattr("library_runtime.models.assigned", lambda role: "test-model")


def failing_brain(monkeypatch):
    def boom(lib, model, prompt, limit=0, structured=False):
        raise RuntimeError("chain exhausted")
    monkeypatch.setattr("library_runtime.models.ask_brain", boom)


# ---------------------------------------------------------------------- digest

def test_digest_gathers_real_signals(box, tmp_path, monkeypatch):
    monkeypatch.setenv("LIBRARY_DAILY_LETTER_HOUR", "22")
    hb = make_hb(tmp_path)
    hb.beat()  # beat 1, idle
    hb.desk._jobs = [{"status": "queued"}]
    hb.beat()  # beat 2, tending (transition)
    letters.create("Josh", "Librarian", "hello", subject="A question")
    d = daily_letter.digest(hb.desk)
    assert d["pulse"]["beats"] == 2
    assert d["pulse"]["states"] == {"idle": 1, "tending": 1}
    assert d["pulse"]["transitions"] == ["idle→tending"]
    assert d["mailbox"]["total"] == 1
    assert d["mailbox"]["unread"] == 1
    assert d["open_loops"]  # queued job is an open loop
    block = daily_letter.facts_block(d)
    assert "Pulse: 2 heartbeat beat(s)" in block
    assert "Mailbox: 1 letters, 1 unread" in block


def test_daybook_line_read_from_shelves(box, tmp_path):
    days = tmp_path / "library" / "shelves" / "days"
    days.mkdir(parents=True)
    day = datetime.datetime.now().strftime("%Y-%m-%d")
    (days / f"{day}.md").write_text("# Day book\n\n- Records on this day: 5 jobs, 2 letters\n")
    assert "5 jobs, 2 letters" in daily_letter.daybook_line()
    assert daily_letter.daybook_line("1999-01-01") == ""


# --------------------------------------------------------------------- compose

def test_compose_without_brain_files_the_digest_floor(box, tmp_path, monkeypatch):
    fake_brain(monkeypatch, "")  # empty answer -> digest floor
    hb = make_hb(tmp_path)
    hb.beat()
    result = daily_letter.compose(hb.desk)
    letter = result["letter"]
    assert letter["letter_type"] == "daily"
    assert letter["from"] == "Librarian" and letter["to"] == "Josh"
    assert letter["subject"].startswith("Daily letter — ")
    assert letter["status"] == "unread"
    when = datetime.datetime.fromisoformat(letter["deliver_at"])
    assert when.hour == 5
    assert result["composed_by"] == "digest"
    assert letter["metadata"]["composed_by"] == "digest"
    # The body is the real digest, not fantasy.
    assert "Pulse:" in letter["body"]
    loaded = letters.load(letter["id"])
    assert loaded["metadata"]["composed_by"] == "digest"


def test_compose_uses_the_brain_when_it_answers(box, tmp_path, monkeypatch):
    fake_brain(monkeypatch, "Dear Josh, the day was quiet. — the Librarian")
    hb = make_hb(tmp_path)
    result = daily_letter.compose(hb.desk)
    assert result["composed_by"] == "brain"
    assert result["letter"]["body"].startswith("Dear Josh")


def test_compose_survives_a_broken_brain(box, tmp_path, monkeypatch):
    failing_brain(monkeypatch)
    hb = make_hb(tmp_path)
    result = daily_letter.compose(hb.desk)
    assert result["composed_by"] == "digest"
    assert "Pulse:" in result["letter"]["body"]


def test_one_per_dawn_and_force_bypasses(box, tmp_path):
    hb = make_hb(tmp_path)
    first = daily_letter.compose(hb.desk)
    assert "letter" in first
    second = daily_letter.compose(hb.desk)
    assert second["skipped"] == "already-filed"
    assert second["letter"]["id"] == first["letter"]["id"]
    forced = daily_letter.compose(hb.desk, force=True)
    assert forced["letter"]["id"] != first["letter"]["id"]
    total = sum(1 for l in letters.all_letters() if l["letter_type"] == "daily")
    assert total == 2


# ----------------------------------------------------------------------- tend

def test_tend_delivers_a_due_daily_letter(box, tmp_path, monkeypatch):
    hb = make_hb(tmp_path)
    letter = daily_letter.compose(hb.desk)["letter"]
    # Backdate the dawn so it is due.
    letter["deliver_at"] = (datetime.datetime.now() - datetime.timedelta(minutes=5)).isoformat()
    letters.save(letter)
    out = daily_letter.tend(hb.desk)
    assert letter["id"] in out["delivered"]["delivered"]
    assert letters.load(letter["id"])["dawn_delivered"] is True
    assert box["pings"]  # telegram side channel fired


def test_tend_composes_only_after_the_compose_hour(box, tmp_path, monkeypatch):
    hb = make_hb(tmp_path)
    monkeypatch.setenv("LIBRARY_DAILY_LETTER_HOUR", "23")
    # Force "now" past the hour by composing directly is not the point;
    # instead check the gate via tend with a monkeypatched clock.
    real_now = daily_letter._now
    monkeypatch.setattr(daily_letter, "_now",
                        lambda: real_now().replace(hour=23, minute=30))
    out = daily_letter.tend(hb.desk)
    assert "composed" in out and "letter" in out["composed"]
    # And before the hour, nothing is composed.
    for l in letters.all_letters():
        letters.archive([l["id"]])
    monkeypatch.setattr(daily_letter, "_now",
                        lambda: real_now().replace(hour=10, minute=0))
    out = daily_letter.tend(hb.desk)
    assert out.get("composed", {}).get("skipped") == "already-filed" or "composed" not in out


def test_tend_disabled_by_env(box, tmp_path, monkeypatch):
    hb = make_hb(tmp_path)
    monkeypatch.setenv("LIBRARY_DAILY_LETTER", "0")
    out = daily_letter.tend(hb.desk)
    assert out == {"skipped": "disabled"}


def test_heartbeat_beat_tends_the_daily_letter(box, tmp_path, monkeypatch):
    monkeypatch.setenv("LIBRARY_DAILY_LETTER_HOUR", "0")  # always due
    hb = make_hb(tmp_path)
    rec = hb.beat()
    assert rec["beat"] == 1
    dailies = [l for l in letters.all_letters() if l["letter_type"] == "daily"]
    assert len(dailies) == 1
    # A second beat does not file a second letter.
    hb.beat()
    dailies = [l for l in letters.all_letters() if l["letter_type"] == "daily"]
    assert len(dailies) == 1


def test_broken_letters_never_kill_the_pulse(box, tmp_path, monkeypatch):
    monkeypatch.setenv("LIBRARY_DAILY_LETTER_HOUR", "0")
    hb = make_hb(tmp_path)

    def boom(*a, **kw):
        raise RuntimeError("letterbox on fire")

    monkeypatch.setattr(daily_letter, "deliver_due", boom)
    monkeypatch.setattr(daily_letter, "compose", boom)
    rec = hb.beat()  # the beat must survive the fire
    assert rec["beat"] == 1


# ------------------------------------------------------- morning_deliver (A6)

def test_morning_deliver_covers_daily_letters_too(box, tmp_path):
    past = (datetime.datetime.now() - datetime.timedelta(minutes=5)).isoformat()
    morning = letters.create("Librarian", "Josh", "m", letter_type="morning", deliver_at=past)
    daily = letters.create("Librarian", "Josh", "d", letter_type="daily", deliver_at=past)
    out = letters.morning_deliver()
    assert sorted(out["delivered"]) == sorted([morning["id"], daily["id"]])
    # Idempotent.
    assert letters.morning_deliver()["count"] == 0


def test_morning_deliver_newest_wins_per_type(box, tmp_path):
    past = (datetime.datetime.now() - datetime.timedelta(minutes=5)).isoformat()
    older = letters.create("Librarian", "Josh", "old", letter_type="daily", deliver_at=past)
    newer = letters.create("Librarian", "Josh", "new", letter_type="daily", deliver_at=past)
    out = letters.morning_deliver()
    assert out["delivered"] == [newer["id"]]
    assert out["skipped_duplicates"] == [older["id"]]


# ----------------------------------------------------------------------- API

def test_api_daily_letter_endpoints(box, tmp_path, monkeypatch):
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

    monkeypatch.setattr(api_mod, "assigned", lambda role: None)
    app = api_mod.create(L())
    client = TestClient(app)
    r = client.get("/api/daily-letter")
    assert r.status_code == 200
    body = r.json()
    assert body["enabled"] is True
    assert body["compose_hour"] == 22
    assert body["last"] is None
    r = client.post("/api/daily-letter", json={})
    assert r.status_code == 200
    assert r.json()["composed_by"] in ("brain", "digest")
    r = client.get("/api/daily-letter")
    assert r.json()["last"]["subject"].startswith("Daily letter — ")