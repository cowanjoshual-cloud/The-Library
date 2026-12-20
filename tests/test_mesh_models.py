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
    assert rows[("mesh", "annex::qwen-local")]["state"] == "Connected peer"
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