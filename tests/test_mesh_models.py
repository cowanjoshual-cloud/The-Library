"""REDESIGN L6 increment 1 — mesh model advertisement: peers advertise models
on the Library's own hub, discovery surfaces them as first-class lane rows,
and the completion seam routes `mesh:` model ids to the peer. Hermetic: no
network, no service."""
import json

import pytest

from library_runtime import discovery, provider_http


def _fake_connect(members):
    """Stand-in for websockets.sync.client.connect: presence gets a welcome
    carrying the given roster."""
    class FakeWS:
        def send(self, payload):
            self.sent = json.loads(payload)

        def recv(self, timeout=None):
            return json.dumps({"participants": members})

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    return lambda *args, **kwargs: FakeWS()


def test_peers_emit_one_lane_per_advertised_model(monkeypatch):
    monkeypatch.delenv("LIBRARY_MESH_NAME", raising=False)
    monkeypatch.setattr("websockets.sync.client.connect",
                        _fake_connect([
                            {"name": "Jarvis", "online": True},
                            {"name": "annex", "online": True, "models": ["qwen-local"]},
                            {"name": "phone", "online": False},
                        ]))
    rows = {(r["provider"], r["model"]): r for r in discovery.peers()}
    assert ("mesh", "annex::qwen-local") in rows
    # RD-L6 increment 2: an online advertised model is a benchable candidate —
    # the audit benches it and the router can assign it like any other lane.
    assert rows[("mesh", "annex::qwen-local")]["state"] == "candidate"
    assert not any(model == "Jarvis" for _, model in rows)
    # Offline peers keep a presence row; no lanes are invented for them.
    assert ("mesh", "phone") in rows
    assert rows[("mesh", "phone")]["state"] == "Offline peer"


def test_generate_mesh_branch_delegates(monkeypatch):
    calls = []

    def fake_delegate(peer, task, timeout=300):
        calls.append((peer, task, timeout))
        return {"result": "peer answer"}

    monkeypatch.setattr("library_runtime.mesh.delegate", fake_delegate)
    row = {"provider": "mesh", "model": "annex::qwen-local"}
    assert provider_http.generate(row, "do the thing", {}, 500) == "peer answer"
    assert calls == [("annex", "do the thing", 120)]
    # A malformed row fails loudly instead of guessing a peer.
    with pytest.raises(provider_http.ProviderError):
        provider_http.generate({"provider": "mesh", "model": "no-separator"}, "x", {}, 500)


def test_completion_mesh_token_routes_via_delegate(monkeypatch):
    from library_parts.completion import Completion

    monkeypatch.setattr("library_runtime.mesh.delegate",
                        lambda peer, task, timeout=300: {"result": "mesh answer"})
    out = Completion()._do_mesh_completion("mesh:annex::qwen-local", "task", 0.0, 300, {})
    assert out["status"] == "success" and out["provider"] == "mesh"
    assert out["response"] == "mesh answer"
    # Error and malformed shapes stay errors, never a silent empty answer.
    monkeypatch.setattr("library_runtime.mesh.delegate",
                        lambda peer, task, timeout=300: {"error": "peer offline"})
    assert "error" in Completion()._do_mesh_completion("mesh:annex::m", "t", 0.0, 300, {})
    assert "error" in Completion()._do_mesh_completion("mesh:bad-id", "t", 0.0, 300, {})


def test_benched_mesh_lane_is_assignable():
    """RD-L6 increment 2: a mesh row that passed the bench is assignable —
    assign()'s floor falls back to the best eligible candidate when a role
    has no eligible default, so consult() can spend a mesh-discovered lane."""
    import time
    from library_runtime.assignments import assign, eligible
    now = time.time()
    rows = {"mesh/studio::auto": {
        "provider": "mesh", "model": "studio::auto", "state": "candidate",
        "tested": now, "retry": now, "remaining": 10, "ms": 3000,
        "passes": ["coding", "reasoning", "research", "systems",
                   "archivist", "reviewer"],
        "source": "Library mesh hub",
    }}
    picked, _reason = assign(None, rows)
    assert picked.get("coding") == "mesh/studio::auto"
    assert eligible(rows["mesh/studio::auto"], "coding")


def test_mesh_panel_override_binds_unchanged():
    """RD-L6 increment 2: mesh tokens are first-class lanes — panel binding
    passes them through unchanged even while the provider catalog is stale
    or empty; provider models still bind only when listed live."""
    from panels import _panel_override_applies
    assert _panel_override_applies("mesh:studio::auto", set()) is True
    assert _panel_override_applies("mesh:studio::auto", {"other"}) is True
    assert _panel_override_applies("some-model", None) is True
    assert _panel_override_applies("some-model", {"some-model"}) is True
    assert _panel_override_applies("some-model", set()) is False


def test_peer_discovery_falls_back_to_chat_probe(monkeypatch):
    """L-61: when /v1/models stalls, the peer probes the loaded model id
    through a minimal chat completion instead of advertising nothing —
    stays follow-loaded-safe (no pinned id)."""
    import importlib.util
    import urllib.request
    from pathlib import Path
    script = Path(__file__).resolve().parents[1] / "scripts" / "mesh_model_peer.py"
    spec = importlib.util.spec_from_file_location("mesh_model_peer", script)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    calls = []

    class FakeResp:
        def __init__(self, payload):
            self._payload = payload

        def read(self):
            return json.dumps(self._payload).encode()

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def fake_urlopen(req, timeout=None):
        calls.append(req.full_url)
        if req.full_url.endswith("/models"):
            raise OSError("models endpoint stalled")
        return FakeResp({"model": "loaded-model-id"})

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    assert mod.discover_model("http://127.0.0.1:8888/v1") == "loaded-model-id"
    assert calls == ["http://127.0.0.1:8888/v1/models",
                     "http://127.0.0.1:8888/v1/chat/completions"]