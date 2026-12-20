"""Stale-peer fleet liveness (L-63).

A peer dark for days is work, not a footnote: the tailscale probe must flag
peers offline >= STALE_PEER_DAYS as stale and propose cleanup, while online
peers and recently-offline peers stay unflagged. Hermetic: fake _run.
"""
import json
import time
from datetime import datetime, timedelta, timezone

from library_runtime import status_probes as sp


def _fake_tailscale(monkeypatch, peers):
    data = {"Self": {"HostName": "p920", "TailscaleIPs": ["100.126.80.45/32"],
                     "Online": True},
            "Peer": peers}
    class CP:
        returncode = 0
        stdout = json.dumps(data)
        stderr = ""
    monkeypatch.setattr(sp, "_run", lambda cmd, timeout: CP())


def _stamp(days_ago):
    dt = datetime.now(timezone.utc) - timedelta(days=days_ago)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _peer(name, online, last_seen_days=None):
    node = {"HostName": name, "OS": "linux", "Online": online,
            "TailscaleIPs": ["100.1.2.3/32"]}
    if last_seen_days is not None:
        node["LastSeen"] = _stamp(last_seen_days)
    else:
        node["LastSeen"] = "0001-01-01T00:00:00Z"  # never seen
    return node


def test_stale_peer_flagged_and_cleanup_proposed(monkeypatch):
    _fake_tailscale(monkeypatch, {"a": _peer("armor-26-ultra", False, 11)})
    out = sp.probe_tailscale()
    peer = out["peers"][0]
    assert peer["stale"] is True
    assert peer["last_seen_days"] >= 11
    assert out["stale_peers"] == 1
    assert len(out["cleanup"]) == 1
    assert "armor-26-ultra" in out["cleanup"][0]


def test_recently_offline_peer_not_stale(monkeypatch):
    _fake_tailscale(monkeypatch, {"g": _peer("greenhouse", False, 2)})
    out = sp.probe_tailscale()
    assert out["peers"][0]["stale"] is False
    assert out["stale_peers"] == 0
    assert out["cleanup"] == []


def test_online_peer_never_stale_even_with_old_last_seen(monkeypatch):
    _fake_tailscale(monkeypatch, {"h": _peer("home", True, 30)})
    out = sp.probe_tailscale()
    assert out["peers"][0]["stale"] is False
    assert out["online_peers"] == 1