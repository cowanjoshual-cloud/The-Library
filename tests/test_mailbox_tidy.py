"""A9 — the mailbox sweep: junk mail (expedition pings, stale verification
notices) gets grouped, summarized into one grounded letter, and archived.
Nothing is ever deleted. Heartbeat tend pass + source throttle."""
import datetime

import pytest

from library_runtime import letters, mailbox_tidy


@pytest.fixture(autouse=True)
def box(tmp_path, monkeypatch):
    monkeypatch.setenv("LIBRARY_HOME", str(tmp_path))
    monkeypatch.setenv("LIBRARY_MAILBOX_TIDY_MIN", "2")
    monkeypatch.setenv("LIBRARY_MAILBOX_TIDY_EVERY_S", "3600")
    monkeypatch.setenv("LIBRARY_LETTERS_MESH_TARGETS", "")
    (tmp_path / "library").mkdir(parents=True, exist_ok=True)
    return tmp_path


def _aged(sender, to, subject, hours_old, letter_type="note", body="x"):
    letter = letters.create(sender, to, body, subject=subject, letter_type=letter_type)
    stamp = (datetime.datetime.now() - datetime.timedelta(hours=hours_old)).isoformat()
    letter["created_at"] = stamp
    letters.save(letter)
    return letter


def test_sweep_archives_old_expedition_notes_keeps_newest():
    old1 = _aged("Librarian", "Josh", "Expedition: 90 projects, 50 steps done", 48)
    old2 = _aged("Librarian", "Josh", "Expedition: 93 projects, 55 steps done", 30)
    fresh = _aged("Librarian", "Josh", "Expedition: 99 projects, 62 steps done", 1)
    result = mailbox_tidy.sweep()
    assert result["archived"] == 2
    assert result["expedition"] == 2
    assert letters.load(old1["id"])["status"] == "archived"
    assert letters.load(old2["id"])["status"] == "archived"
    assert letters.load(fresh["id"])["status"] == "unread"
    # the summary letter is filed, from Jarvis, grounded counts only
    summary = letters.load(result["letter"])
    assert summary["from"] == "Jarvis"
    assert summary["subject"].startswith("Mailbox sweep")
    assert "Expedition progress notes: 2" in summary["body"]
    assert "Nothing was deleted" in summary["body"]


def test_sweep_archives_old_verification_notices():
    old = _aged(None, "Josh", "Verification: ACCEPTED — some task", 72)
    young = _aged(None, "Josh", "Verification: REJECTED — other task", 12)
    exp_old = _aged("Librarian", "Josh", "Expedition: 90 projects, 50 steps done", 72)
    _aged("Librarian", "Josh", "Expedition: 99 projects, 62 steps done", 1)  # newest, kept
    result = mailbox_tidy.sweep()
    assert result["verification"] == 1
    assert result["expedition"] == 1
    assert letters.load(old["id"])["status"] == "archived"
    assert letters.load(young["id"])["status"] == "unread"
    assert letters.load(exp_old["id"])["status"] == "archived"


def test_sweep_below_threshold_does_nothing():
    _aged("Librarian", "Josh", "Expedition: 90 projects, 50 steps done", 48)
    result = mailbox_tidy.sweep()
    assert result["skipped"] == "too-few"
    assert letters.summary()["archive_depth"] == 0


def test_sacred_letters_are_never_swept():
    daily = _aged("Librarian", "Josh", "Daily letter — December 19, 2026", 72,
                  letter_type="daily")
    josh = _aged("Josh", "Librarian", "my own note", 72)
    _aged("Librarian", "Josh", "Expedition: 90 projects, 50 steps done", 48)
    _aged("Librarian", "Josh", "Expedition: 93 projects, 55 steps done", 30)
    mailbox_tidy.sweep()
    assert letters.load(daily["id"])["status"] == "unread"
    assert letters.load(josh["id"])["status"] == "unread"


def test_tend_respects_interval_and_disable():
    _aged("Librarian", "Josh", "Expedition: 90 projects, 50 steps done", 48)
    _aged("Librarian", "Josh", "Expedition: 93 projects, 55 steps done", 30)
    _aged("Librarian", "Josh", "Expedition: 96 projects, 59 steps done", 26)
    first = mailbox_tidy.tend()
    assert first["archived"] == 2
    second = mailbox_tidy.tend()          # the sweep letter is minutes old
    assert second["skipped"] == "interval"
    import os
    os.environ["LIBRARY_MAILBOX_TIDY"] = "0"
    try:
        assert mailbox_tidy.tend() == {"skipped": "disabled"}
    finally:
        del os.environ["LIBRARY_MAILBOX_TIDY"]


def test_expedition_letter_throttle():
    assert mailbox_tidy.expedition_letter_due() is True   # none filed yet
    _aged("Librarian", "Josh", "Expedition: 90 projects, 50 steps done", 1)
    assert mailbox_tidy.expedition_letter_due() is False  # filed an hour ago
    import os
    os.environ["LIBRARY_EXPEDITION_LETTER_EVERY_S"] = "0"
    try:
        assert mailbox_tidy.expedition_letter_due() is True
    finally:
        del os.environ["LIBRARY_EXPEDITION_LETTER_EVERY_S"]


# ------------------------------------------------- heartbeat tend wiring

class FakeMemory:
    def __init__(self, storage_dir):
        self.storage_dir = str(storage_dir)


class FakeLib:
    def __init__(self, storage_dir):
        self.memory = FakeMemory(storage_dir)


class FakeDesk:
    def __init__(self, tmp_path):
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


def test_heartbeat_beat_triggers_sweep(tmp_path, monkeypatch):
    from library_runtime import heartbeat
    monkeypatch.setenv("LIBRARY_HEARTBEAT_CONFIRM_BEATS", "1")
    _aged("Librarian", "Josh", "Expedition: 90 projects, 50 steps done", 48)
    _aged("Librarian", "Josh", "Expedition: 93 projects, 55 steps done", 30)
    _aged("Librarian", "Josh", "Expedition: 96 projects, 59 steps done", 26)
    hb = heartbeat.Heartbeat(FakeDesk(tmp_path), beat_path=tmp_path / "hb.jsonl")
    hb.beat()
    swept = [l for l in letters.all_letters()
             if str(l.get("subject", "")).startswith("Mailbox sweep")]
    assert len(swept) == 1
    assert letters.summary()["archive_depth"] >= 2
