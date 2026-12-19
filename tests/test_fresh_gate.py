"""Fresh-install gate (Josh, 2026-12-15): a Library nobody has ever
accessed must not start idle loops, audits, or any self-generated work.
Only first real access (note_access) unlocks autonomous behaviour."""
import threading
from types import SimpleNamespace

from jobs import JobStore
from library_runtime import audits, queue


def _desk(tmp_path):
    desk = queue.Desk.__new__(queue.Desk)
    desk.lib = SimpleNamespace()
    desk.store = JobStore(str(tmp_path / "jobs.json"))
    desk.pause_file = tmp_path / "idle.paused"
    desk.access_file = tmp_path / "user_accessed"
    desk.cv = threading.Condition()
    desk.interval = 180
    desk.next_idle = 0  # idle agenda already due
    desk.next_expedition = float("inf")  # expeditions never due in this test
    return desk


def test_no_idle_work_before_first_access(tmp_path, monkeypatch):
    monkeypatch.setattr(queue, "agenda", lambda lib, jobs: "idle text")
    desk = _desk(tmp_path)
    assert not desk.user_accessed()
    assert desk.select() is None  # due, but never accessed: stays silent
    assert desk.jobs() == []


def test_first_access_unlocks_idle_and_user_enqueue_notes(tmp_path, monkeypatch):
    monkeypatch.setattr(queue, "agenda", lambda lib, jobs: "idle text")
    desk = _desk(tmp_path)
    desk.note_access()
    job = desk.select()
    assert job is not None and job.get("owner") == "idle"
    # A user-origin enqueue also counts as access on a fresh desk.
    desk2 = _desk(tmp_path / "second")
    (tmp_path / "second").mkdir(exist_ok=True)
    desk2.enqueue("hello", "jarvis")
    assert desk2.user_accessed()


def test_audits_stay_silent_before_first_access(tmp_path):
    desk = SimpleNamespace(
        refresh_requested=True, interval=180,
        pause_file=tmp_path / "idle.paused",
        lib=SimpleNamespace(catalog=SimpleNamespace(due=lambda: True)),
        user_accessed=lambda: False)
    assert not audits.wanted(desk)
    desk.user_accessed = lambda: True
    assert audits.wanted(desk)
