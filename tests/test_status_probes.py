"""Studio status probe staging (L-61).

During a host network outage Studio's /v1/models can stall on its HF
connectivity check while the server still answers chat — the status board
must report DEGRADED (server up, catalog slow), never DOWN. Only a silent
server is DOWN.
"""
import pytest

from library_runtime import status_probes as sp


def _fake_routes(monkeypatch, root, models):
    """Route the fake _http_get by URL: STUDIO_URL -> models, else root."""
    def fake_get(url, timeout=4.0):
        return models if url == sp.STUDIO_URL else root
    monkeypatch.setattr(sp, "_http_get", fake_get)


_OK_ROOT = {"ok": True, "status": 200, "body": "<html>", "full": "<html>",
            "latency_ms": 15, "error": None}
_DEAD = {"ok": False, "status": None, "body": "", "full": "",
         "latency_ms": None, "error": "TimeoutError: timed out"}


def test_studio_degraded_when_catalog_stalls(monkeypatch):
    """Server answers the root but /v1/models stalls -> DEGRADED, not DOWN."""
    _fake_routes(monkeypatch, _OK_ROOT, _DEAD)
    out = sp.probe_studio()
    assert out["state"] == "degraded"
    assert "server up" in out["error"]
    assert out["server_lat_ms"] == 15


def test_studio_down_only_when_server_silent(monkeypatch):
    """A silent server (root dead) is the only DOWN."""
    _fake_routes(monkeypatch, _DEAD, _DEAD)
    out = sp.probe_studio()
    assert out["state"] == "down"
    assert "server not answering" in out["error"]


def test_studio_ok_still_parses_loaded_model(monkeypatch):
    """Healthy path unchanged: catalog served -> ok + loaded model id."""
    body = ('{"data": [{"id": "other", "loaded": false},'
            ' {"id": "brain-lane", "loaded": true}]}')
    ok_models = {"ok": True, "status": 200, "body": body[:200], "full": body,
                 "latency_ms": 120, "error": None}
    _fake_routes(monkeypatch, _OK_ROOT, ok_models)
    out = sp.probe_studio()
    assert out["state"] == "ok"
    assert out["loaded_model"] == "brain-lane"


def test_uplink_degraded_when_gateway_up_but_upstream_dark(monkeypatch):
    """LAN gateway answers but DNS/upstream are dark -> DEGRADED with the
    strand explanation (today's live failure: pushes pending, board silent)."""
    def fake_run(cmd, timeout):
        class R:
            returncode = 0
            stdout = "default via 192.168.25.2 dev eth0" if cmd[:3] == ["ip", "route", "show"] else ""
        if cmd[0] == "ip":
            return R()
        if cmd[0] == "getent":
            return R()  # dns fails (empty stdout)
        return R()      # ping gateway ok
    monkeypatch.setattr(sp, "_run", fake_run)
    monkeypatch.setattr(sp, "_http_get", lambda url, timeout=4.0: _DEAD)
    out = sp.probe_uplink()
    assert out["state"] == "degraded"
    assert out["gateway"] is True
    assert out["upstream"] is False
    assert "pushes strand" in out["error"]


def test_uplink_down_when_no_gateway_answers(monkeypatch):
    """Nothing answers -> DOWN (host network dark)."""
    def fake_run(cmd, timeout):
        class R:
            returncode = 1
            stdout = ""
        return R()
    monkeypatch.setattr(sp, "_run", fake_run)
    monkeypatch.setattr(sp, "_http_get", lambda url, timeout=4.0: _DEAD)
    out = sp.probe_uplink()
    assert out["state"] == "down"
    assert out["gateway"] is None
    assert "host network is dark" in out["error"]