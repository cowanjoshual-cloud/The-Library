import pytest

from jobs import (
    DONE,
    DISPATCHED,
    EXPIRED,
    FAILED,
    QUEUED,
    WORKING,
    JobStore,
    default_store,
)


def test_create_lands_queued(tmp_path):
    store = JobStore(str(tmp_path / "jobs.json"))
    job = store.create("search_panel", "GreenHouse-Hermes", {"query": "soil pH"})
    assert job["status"] == QUEUED
    assert job["panel"] == "search_panel"
    assert job["owner"] == "GreenHouse-Hermes"
    assert job["payload"] == {"query": "soil pH"}
    assert job["attempts"] == 0
    assert job["result"] is None
    assert job["deadline"] > job["created"]


def test_lifecycle_dispatch_working_complete(tmp_path):
    store = JobStore(str(tmp_path / "jobs.json"))
    job = store.create("code_runner", "Mercury", {"code": "print(1+1)"})
    store.dispatch(job["id"])
    assert store.get(job["id"])["status"] == DISPATCHED
    assert store.get(job["id"])["attempts"] == 1
    store.mark_working(job["id"])
    assert store.get(job["id"])["status"] == WORKING
    store.complete(job["id"], {"output": "2"})
    final = store.get(job["id"])
    assert final["status"] == DONE
    assert final["result"] == {"output": "2"}


def test_fail_records_error(tmp_path):
    store = JobStore(str(tmp_path / "jobs.json"))
    job = store.create("web_reader", "GreenHouse-Hermes", {"url": "x"})
    store.dispatch(job["id"])
    store.fail(job["id"], "member offline")
    final = store.get(job["id"])
    assert final["status"] == FAILED
    assert final["result"] == "member offline"


def test_expire_overdue(tmp_path):
    store = JobStore(str(tmp_path / "jobs.json"))
    stale = store.create("search_panel", "Mercury", {}, deadline_s=60)
    fresh = store.create("search_panel", "GreenHouse-Hermes", {}, deadline_s=3600)
    store.dispatch(stale["id"])
    store.dispatch(fresh["id"])
    expired = store.expire_overdue(now=stale["deadline"] + 1)
    assert expired == [stale["id"]]
    assert store.get(stale["id"])["status"] == EXPIRED
    assert store.get(fresh["id"])["status"] == DISPATCHED


def test_list_filters(tmp_path):
    store = JobStore(str(tmp_path / "jobs.json"))
    a = store.create("search_panel", "Mercury", {})
    b = store.create("code_runner", "GreenHouse-Hermes", {})
    store.dispatch(a["id"])
    store.complete(b["id"], "ok")
    assert [j["id"] for j in store.list(status=DISPATCHED)] == [a["id"]]
    assert [j["id"] for j in store.list(owner="GreenHouse-Hermes")] == [b["id"]]
    assert len(store.list()) == 2


def test_persistence_across_reload(tmp_path):
    path = str(tmp_path / "jobs.json")
    store = JobStore(path)
    job = store.create("search_panel", "Mercury", {"q": 1})
    store.dispatch(job["id"])
    reloaded = JobStore(path)
    assert reloaded.get(job["id"])["status"] == DISPATCHED
    assert reloaded.get(job["id"])["attempts"] == 1


def test_unknown_job_raises_and_returns_none(tmp_path):
    store = JobStore(str(tmp_path / "jobs.json"))
    assert store.get("nope") is None
    with pytest.raises(KeyError):
        store.dispatch("nope")


def test_default_store_path(tmp_path, monkeypatch):
    monkeypatch.setenv("LIBRARY_HOME", str(tmp_path))
    store = default_store()
    assert store.path == str(tmp_path / "library" / "jobs.json")