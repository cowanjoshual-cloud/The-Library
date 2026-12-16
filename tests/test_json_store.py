"""JsonStore: atomic writes, locked read-modify-write, corrupt quarantine."""
import json
import threading

from library_runtime.json_store import JsonStore, atomic_write_json, read_json


def test_write_read_roundtrip_and_no_tmp_left(tmp_path):
    p = tmp_path / "state.json"
    atomic_write_json(p, {"a": 1})
    assert read_json(p) == {"a": 1}
    assert list(tmp_path.glob("*.tmp.*")) == []


def test_update_mutator_and_missing_default(tmp_path):
    store = JsonStore(tmp_path / "cfg.json")
    out = store.update(lambda d: {**d, "x": 1}, default={})
    assert out == {"x": 1}
    out = store.update(lambda d: {**d, "x": d["x"] + 1}, default={})
    assert out == {"x": 2}
    assert store.read() == {"x": 2}


def test_corrupt_file_quarantined_and_default_returned(tmp_path):
    p = tmp_path / "cfg.json"
    p.write_text("{not json at all{{{")
    assert read_json(p, default={"safe": True}) == {"safe": True}
    assert not p.exists()
    quarantined = list(tmp_path.glob("cfg.json.corrupt.*"))
    assert len(quarantined) == 1
    assert quarantined[0].read_text() == "{not json at all{{{"


def test_missing_file_returns_default_copy(tmp_path):
    default = {"nested": [1]}
    got = read_json(tmp_path / "absent.json", default=default)
    got["nested"].append(2)
    assert default == {"nested": [1]}  # deep copy: caller's default untouched


def test_concurrent_updates_do_not_lose_writes(tmp_path):
    store = JsonStore(tmp_path / "counter.json")
    store.write({"n": 0})

    def bump():
        for _ in range(5):
            store.update(lambda d: {"n": d["n"] + 1}, default={"n": 0})

    threads = [threading.Thread(target=bump) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert store.read() == {"n": 30}
    assert json.loads((tmp_path / "counter.json").read_text()) == {"n": 30}
