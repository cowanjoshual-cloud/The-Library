"""GPU broker: exclusive media leases, pause-grant, deadline extension,
identity attestation, and the Desk's lease-aware queue (upgrade item 5)."""
import time

import pytest

from jobs import DONE, EXPIRED, QUEUED, JobStore
from library_parts.panel_gpu import GpuPanel
from library_runtime import gpu_broker
from library_runtime.gpu_broker import GpuBroker
from library_runtime.queue import Desk


# ---------------------------------------------------------------- leases

def test_acquire_release_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setenv("LIBRARY_OPENAI_COMPATIBLE_BASE_URL", "")
    broker = GpuBroker(str(tmp_path / "gpu.json"))
    assert broker.active_lease() is None
    result = broker.acquire("flux-panel", model="unsloth/flux-3-image-klein-FP8")
    assert result["granted"]
    lease = broker.active_lease()
    assert lease["holder"] == "flux-panel"
    released = broker.release()
    assert released["released"]["holder"] == "flux-panel"
    assert broker.active_lease() is None
    events = [h["event"] for h in broker._state["history"]]
    assert "lease_acquired" in events and "lease_released" in events


def test_same_holder_renews_second_holder_denied_force_evicts(tmp_path, monkeypatch):
    monkeypatch.setenv("LIBRARY_OPENAI_COMPATIBLE_BASE_URL", "")
    broker = GpuBroker(str(tmp_path / "gpu.json"))
    broker.acquire("flux-panel")
    denied = broker.acquire("video-panel")
    assert denied["granted"] is False and denied["reason"] == "held"
    assert denied["holder"] == "flux-panel"
    renewed = broker.renew("flux-panel", ttl=60)
    assert renewed["renewed"]
    evicted = broker.acquire("video-panel", force=True)
    assert evicted["granted"]
    assert broker.active_lease()["holder"] == "video-panel"
    events = [h["event"] for h in broker._state["history"]]
    assert "evicted" in events
    # Wrong-holder release is refused, right-holder release works.
    assert broker.release("flux-panel")["released"] is None
    assert broker.release("video-panel")["released"]["holder"] == "video-panel"


def test_expired_lease_auto_replaced(tmp_path, monkeypatch):
    monkeypatch.setenv("LIBRARY_OPENAI_COMPATIBLE_BASE_URL", "")
    broker = GpuBroker(str(tmp_path / "gpu.json"))
    broker.acquire("stale-panel", ttl=0.05)
    assert broker.active_lease() is not None
    time.sleep(0.12)
    assert broker.active_lease() is None  # expired in place
    granted = broker.acquire("fresh-panel")
    assert granted["granted"]
    events = [h["event"] for h in broker._state["history"]]
    assert "lease_expired" in events


def test_missing_holder_denied(tmp_path, monkeypatch):
    monkeypatch.setenv("LIBRARY_OPENAI_COMPATIBLE_BASE_URL", "")
    broker = GpuBroker(str(tmp_path / "gpu.json"))
    assert broker.acquire("  ")["granted"] is False


# ------------------------------------------------------- pause signal

def test_pause_grant_counts_only_while_leased(tmp_path, monkeypatch):
    monkeypatch.setenv("LIBRARY_OPENAI_COMPATIBLE_BASE_URL", "")
    broker = GpuBroker(str(tmp_path / "gpu.json"))
    assert broker.pause_grant() == 0.0  # no lease: no pause
    broker.acquire("flux-panel")
    broker._state["grant"] = time.time() - 30  # 30s of pause since acquire
    assert 29.0 < broker.pause_grant() < 31.0
    # Second call right after: almost nothing new.
    assert broker.pause_grant() < 1.0
    broker.release()
    broker._state["grant"] = time.time() - 100
    assert broker.pause_grant() == 0.0  # released: pause ends even with old clock


# ------------------------------------------------- deadline extension

def test_extend_deadlines_pushes_open_jobs_only(tmp_path):
    store = JobStore(str(tmp_path / "jobs.json"))
    working = store.create("librarian", "jarvis", {"text": "a"}, deadline_s=100)
    store.dispatch(working["id"])
    store.mark_working(working["id"])
    queued = store.create("librarian", "jarvis", {"text": "b"}, deadline_s=100)
    done_job = store.create("librarian", "librarian", {"text": "c"}, deadline_s=100)
    store.dispatch(done_job["id"])
    store.mark_working(done_job["id"])
    store.complete(done_job["id"], {"final_answer": "ok"})

    before = {j["id"]: j["deadline"] for j in store.list()}
    assert store.extend_deadlines(500) == 2  # working + queued only
    after = {j["id"]: j["deadline"] for j in store.list()}
    assert after[working["id"]] - before[working["id"]] == pytest.approx(500, abs=1)
    assert after[queued["id"]] - before[queued["id"]] == pytest.approx(500, abs=1)
    assert after[done_job["id"]] == before[done_job["id"]]  # terminal untouched
    assert store.extend_deadlines(0) == 0


def test_paused_job_survives_the_sweep(tmp_path):
    store = JobStore(str(tmp_path / "jobs.json"))
    job = store.create("librarian", "jarvis", {"text": "a"}, deadline_s=10)
    store.extend_deadlines(3600)  # the lease pause outlives the old deadline
    assert store.expire_overdue() == []
    assert store.get(job["id"])["status"] == QUEUED


# ------------------------------------------------------- Desk wiring

class _StubRegistry:
    def __init__(self):
        self._panels = {}

    def get(self, pid):
        return self._panels.get(pid)

    def register(self, panel):
        self._panels[panel.id] = panel


class _StubMemory:
    def __init__(self, storage_dir):
        self.storage_dir = storage_dir


class _StubLib:
    def __init__(self, storage_dir):
        self.panel_registry = _StubRegistry()
        self.memory = _StubMemory(str(storage_dir))
        self.calls = []

    def process_input(self, owner, text, **kwargs):
        self.calls.append(text)
        return {"status": "success", "entry_id": "stub", "final_answer": "ok",
                "steps_count": 1}


def make_desk(tmp_path, monkeypatch):
    monkeypatch.setenv("LIBRARY_OPENAI_COMPATIBLE_BASE_URL", "")
    monkeypatch.delenv("LIBRARY_UNSLOTH", raising=False)
    lib = _StubLib(tmp_path)
    desk = Desk(lib)
    desk.broker = GpuBroker(str(tmp_path / "gpu.json"))
    return desk, lib


def test_desk_pauses_on_lease_and_resumes_after_release(tmp_path, monkeypatch):
    desk, lib = make_desk(tmp_path, monkeypatch)
    job = desk.store.create("librarian", "jarvis", {"text": "paint a barn"},
                            deadline_s=100)
    deadline_before = desk.store.get(job["id"])["deadline"]

    desk.broker.acquire("flux-panel", model="unsloth/flux-3-image-klein-FP8")
    # Simulate 60 seconds of generation pause since the lease began.
    desk.broker._state["grant"] = time.time() - 60
    assert desk._loop_once() is True

    paused = desk.store.get(job["id"])
    assert paused["status"] == QUEUED  # paused, NOT dispatched, NOT expired
    assert paused["deadline"] - deadline_before == pytest.approx(60, abs=5)
    assert "GPU lease" in desk.phase and "flux-panel" in desk.phase
    assert lib.calls == []

    desk.broker.release()
    assert desk._loop_once() is True  # lease gone: the job runs
    assert desk.store.get(job["id"])["status"] == DONE
    assert lib.calls == ["paint a barn"]
    assert desk.phase == "Ready"


# ------------------------------------------------------ attestation

FAKE_STATUS = {
    "loaded": ["test/Qwen4-Brain"],
    "gguf_variant": "Q8_0",
    "active_model": "test/Qwen4-Brain",
    "chat_template": "{#- fake jinja template -#}\n{{ messages }}",
}
FAKE_MODELS = {"data": [
    {"id": "test/Qwen4-Brain", "quant": "Q8_0", "context_length": 131072,
     "loaded": True},
]}


def fake_studio(monkeypatch, cache_dir):
    monkeypatch.setenv("LIBRARY_OPENAI_COMPATIBLE_BASE_URL", "http://x:8888/v1")
    monkeypatch.setenv("LIBRARY_LIBRARIAN_MODEL", "test/Qwen4-Brain")
    monkeypatch.setenv("LIBRARY_QUANT", "Q8_0")
    monkeypatch.setenv("HF_HOME", str(cache_dir))
    snapshots = cache_dir / "hub" / "models--test--Qwen4-Brain" / "snapshots" / "abc"
    snapshots.mkdir(parents=True)
    (snapshots / "brain-Q8_0-00001-of-00002.gguf").write_bytes(b"shard-one" * 100)
    (snapshots / "brain-Q8_0-00002-of-00002.gguf").write_bytes(b"shard-two" * 200)
    (snapshots / "mmproj-BF16.gguf").write_bytes(b"projector")  # excluded

    def studio(path, timeout=3):
        if path == "/v1/status":
            return dict(FAKE_STATUS)
        if path == "/v1/models":
            return dict(FAKE_MODELS)
        return None

    monkeypatch.setattr(gpu_broker, "_studio", studio)


def test_attest_identity_fields_and_shard_hashes(tmp_path, monkeypatch):
    fake_studio(monkeypatch, tmp_path / "hf")
    broker = GpuBroker(str(tmp_path / "gpu.json"))
    att = broker.attest()
    assert att["model"] == "test/Qwen4-Brain"
    assert att["quant"] == "Q8_0"
    assert att["context_length"] == 131072
    assert att["loaded"] is True
    assert att["resident_since"] and att["template_chars"] > 0
    assert len(att["template_sha256"]) == 32
    import hashlib
    assert att["template_sha256"] == hashlib.sha256(
        FAKE_STATUS["chat_template"].encode()).hexdigest()[:32]
    # mmproj excluded, both shards hashed in the background.
    assert broker.join_hashes(timeout=30)
    hashes = broker.hash_status("test/Qwen4-Brain")
    assert hashes["status"] == "done"
    assert len(hashes["files"]) == 2
    for entry in hashes["files"]:
        assert entry["sha256"] and len(entry["sha256"]) == 64
        assert "mmproj" not in entry["file"]
    # Resident-since is recorded once and kept across re-attestation.
    first = att["resident_since"]
    again = broker.attest()
    assert again["resident_since"] == first


def test_attest_degrades_without_studio(tmp_path, monkeypatch):
    monkeypatch.setenv("LIBRARY_OPENAI_COMPATIBLE_BASE_URL", "")
    monkeypatch.setenv("LIBRARY_LIBRARIAN_MODEL", "test/Qwen4-Brain")
    monkeypatch.delenv("HF_HOME", raising=False)
    broker = GpuBroker(str(tmp_path / "gpu.json"))
    status = broker.status()
    assert status["studio"]["reachable"] is False
    att = broker.attest()
    assert att["loaded"] is False
    assert att["template_sha256"] is None


# ------------------------------------------------------------- panel

def test_panel_actions(tmp_path, monkeypatch):
    monkeypatch.setenv("LIBRARY_OPENAI_COMPATIBLE_BASE_URL", "")
    broker = GpuBroker(str(tmp_path / "gpu.json"))
    panel = GpuPanel(broker=broker)

    out = panel.execute({"action": "acquire", "holder": "video-panel"})
    assert out["status"] == "success" and out["result"]["lease"]["holder"] == "video-panel"
    out = panel.execute({"action": "acquire", "holder": "other-panel"})
    assert out["status"] == "error" and out["holder"] == "video-panel"
    out = panel.execute({"action": "renew", "holder": "video-panel", "ttl": 120})
    assert out["status"] == "success"
    out = panel.execute({"action": "acquire", "holder": ""})
    assert out["status"] == "error" and "holder" in out["error"]
    out = panel.execute({"action": "release", "holder": "video-panel"})
    assert out["status"] == "success"
    out = panel.execute({"action": "status"})
    assert out["status"] == "success" and out["result"]["lease"] is None
    out = panel.execute({"action": "bogus"})
    assert out["status"] == "error" and "Unknown action" in out["error"]


# ---------------------------------------------------------- singleton

def test_get_singleton_is_stable(tmp_path, monkeypatch):
    monkeypatch.setattr(gpu_broker, "_broker", None)
    monkeypatch.setenv("LIBRARY_HOME", str(tmp_path))
    first = gpu_broker.get()
    assert gpu_broker.get() is first
    assert first.path == tmp_path / "library" / "gpu_broker.json"