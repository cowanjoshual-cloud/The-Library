"""Aggregated host + fleet probes for the GUI /status page (L-53, 2026-12-19).

One request answers "is the Library's world alive right now?":

  - the-library.service    systemctl --user is-active / is-enabled
  - world_model_api :8000  HTTP GET /health          (ant-e-api.service)
  - local model studio :8888   staged probe: server root liveness, then
                           GET /v1/models (+ loaded model id). During a
                           host network outage /v1/models can stall on the
                           HF connectivity check while chat still serves —
                           that is DEGRADED (server up), never DOWN.
  - GPU memory             nvidia-smi csv            (per-GPU used/total/util)
  - tailscale peers        tailscale status --json   (self + peer list)

Every probe is bounded (its own timeout) and degrades honestly: a missing
binary, a dark port or a non-2xx answer is recorded with the reason, never
a hang and never a silent "ok". Stdlib only, so the module also runs from
scripts outside the service venv.

Results are cached for STATUS_TTL_S (default 10s) so page polling does not
spawn processes on every request; pass force=True to bypass the cache.
"""
from __future__ import annotations

import json
import os
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, List, Optional

STATUS_TTL_S = float(os.getenv("LIBRARY_STATUS_TTL_S", "10"))
# A peer offline this many days or longer is STALE — a cleanup candidate,
# not just an offline peer (Operator's fleet-liveness rule: stale peers are work).
STALE_PEER_DAYS = float(os.getenv("LIBRARY_STALE_PEER_DAYS", "7"))

WORLD_MODEL_URL = os.getenv("LIBRARY_WORLD_MODEL_URL", "http://127.0.0.1:8000/health")
STUDIO_URL = os.getenv("LIBRARY_STUDIO_URL", "http://127.0.0.1:8888/v1/models")

_cache: Dict[str, Any] = {"at": 0.0, "data": None}


def _run(cmd: List[str], timeout: float) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


def _http_get(url: str, timeout: float = 4.0) -> Dict[str, Any]:
    """One GET -> {ok, status, body, latency_ms, error}. Never raises."""
    started = time.time()
    req = urllib.request.Request(url, headers={"User-Agent": "library-status-probe"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            # 5KB: enough for /v1/models (loaded-model parse) and health bodies;
            # display snippets are truncated separately.
            body = resp.read(5000).decode("utf-8", "replace").strip()
            return {"ok": 200 <= resp.status < 300, "status": resp.status,
                    "body": body[:200], "full": body,
                    "latency_ms": int((time.time() - started) * 1000),
                    "error": None}
    except urllib.error.HTTPError as exc:
        return {"ok": False, "status": exc.code, "body": "", "full": "",
                "latency_ms": int((time.time() - started) * 1000),
                "error": f"HTTP {exc.code}"}
    except Exception as exc:
        return {"ok": False, "status": None, "body": "", "full": "",
                "latency_ms": None, "error": f"{type(exc).__name__}: {exc}"}


def probe_service() -> Dict[str, Any]:
    """the-library.service: active state + boot persistence (is-enabled).

    Both are reported because active-but-disabled dies on reboot (a recorded
    regression from 2026-12-18) — 'running' alone is not healthy.
    """
    out: Dict[str, Any] = {"state": "unknown", "active": None, "enabled": None,
                           "error": None}
    try:
        act = _run(["systemctl", "--user", "is-active", "the-library.service"], 5)
        out["active"] = act.stdout.strip() or "unknown"
        out["state"] = "ok" if out["active"] == "active" else "down"
        if out["state"] == "ok":
            en = _run(["systemctl", "--user", "is-enabled", "the-library.service"], 5)
            out["enabled"] = en.stdout.strip() or "unknown"
            if out["enabled"] != "enabled":
                out["state"] = "degraded"
                out["error"] = f"active but is-enabled={out['enabled']} (dies on reboot)"
    except FileNotFoundError:
        out.update(state="unavailable", error="systemctl not found")
    except Exception as exc:
        out.update(state="error", error=f"{type(exc).__name__}: {exc}")
    return out


def probe_world_model() -> Dict[str, Any]:
    """world_model_api on :8000 (ant-e-api.service)."""
    res = _http_get(WORLD_MODEL_URL, 3.0)
    return {"state": "ok" if res["ok"] else "down", "url": WORLD_MODEL_URL,
            "status": res["status"], "latency_ms": res["latency_ms"],
            "detail": res["body"], "error": res["error"]}


def probe_studio() -> Dict[str, Any]:
    """local model studio on :8888 — staged liveness plus the loaded model id.

    The server root answers fast even when /v1/models stalls on Studio's HF
    connectivity check during a host network outage (chat still serves), so
    liveness is the root probe and a stalled catalog endpoint is DEGRADED,
    never DOWN. Only a silent server is DOWN.
    """
    out = {"state": "down", "url": STUDIO_URL, "status": None,
           "latency_ms": None, "loaded_model": None, "error": None}
    parts = urllib.parse.urlsplit(STUDIO_URL)
    origin = f"{parts.scheme}://{parts.netloc}/" if parts.netloc else ""
    root = _http_get(origin, 3.0) if origin else {
        "ok": False, "status": None, "latency_ms": None,
        "error": "STUDIO_URL has no host"}
    if not root["ok"]:
        out["error"] = (f"server not answering: "
                        f"{root['error'] or root['status']}")
        return out
    out["server_lat_ms"] = root["latency_ms"]
    res = _http_get(STUDIO_URL, 5.0)
    if not res["ok"]:
        out["state"] = "degraded"
        out["error"] = (f"server up (root answered in {root['latency_ms']}ms) but "
                        f"/v1/models stalled: {res['error'] or res['status']} — "
                        f"loaded model unknown (often the HF connectivity check "
                        f"during a network outage; chat lane may still serve)")
        return out
    out["state"] = "ok"
    out["status"] = res["status"]
    out["latency_ms"] = res["latency_ms"]
    try:
        data = json.loads(res["full"])
        models = data.get("data") or []
        # Studio lists every registered model with a loaded flag; the
        # brain lane is whichever one is actually resident.
        loaded = [m for m in models
                  if isinstance(m, dict) and m.get("loaded")]
        if loaded:
            out["loaded_model"] = loaded[0].get("id")
    except ValueError:
        pass  # body was not JSON — liveness still stands
    return out


def probe_gpu() -> Dict[str, Any]:
    """GPU memory + utilisation via nvidia-smi (MiB, per GPU)."""
    out: Dict[str, Any] = {"state": "ok", "gpus": [], "error": None}
    try:
        cp = _run(["nvidia-smi",
                   "--query-gpu=index,name,memory.used,memory.total,utilization.gpu",
                   "--format=csv,noheader,nounits"], 8)
    except FileNotFoundError:
        return {"state": "unavailable", "gpus": [], "error": "nvidia-smi not found"}
    except Exception as exc:
        return {"state": "error", "gpus": [], "error": f"{type(exc).__name__}: {exc}"}
    if cp.returncode != 0:
        return {"state": "error", "gpus": [],
                "error": (cp.stderr or cp.stdout).strip()[:200]}
    for line in cp.stdout.strip().splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 5:
            continue
        try:
            used, total = int(parts[2]), int(parts[3])
        except ValueError:
            continue
        out["gpus"].append({"index": parts[0], "name": parts[1],
                            "mem_used_mib": used, "mem_total_mib": total,
                            "mem_pct": round(100.0 * used / total, 1) if total else None,
                            "util_pct": parts[4]})
    if not out["gpus"]:
        out.update(state="error", error="nvidia-smi returned no parsable rows")
    return out


def _last_seen_days(raw, now: float) -> Optional[float]:
    """Days since a tailscale LastSeen stamp. Accepts RFC3339 strings
    ('2026-12-09T02:08:31.1Z'), epoch numbers, and the zero stamp
    ('0001-01-01T00:00:00Z' = never seen -> None). None-safe."""
    if raw in (None, "", 0):
        return None
    if isinstance(raw, (int, float)):
        if raw <= 0:
            return None
        return round((now - raw) / 86400.0, 1)
    text = str(raw).strip()
    if text.startswith("0001-01-01"):
        return None
    try:
        from datetime import datetime, timezone
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return round((now - dt.timestamp()) / 86400.0, 1)
    except ValueError:
        return None


def probe_tailscale() -> Dict[str, Any]:
    """Self + peers from `tailscale status --json` (stdlib parse, no deps).

    Peers offline for STALE_PEER_DAYS or longer are flagged stale with a
    cleanup proposal — a peer dark for days is work, not a footnote."""
    out: Dict[str, Any] = {"state": "ok", "self": None, "peers": [],
                           "online_peers": 0, "stale_peers": 0,
                           "cleanup": [], "error": None}
    try:
        cp = _run(["tailscale", "status", "--json"], 10)
    except FileNotFoundError:
        return {"state": "unavailable", "self": None, "peers": [],
                "online_peers": 0, "stale_peers": 0, "cleanup": [],
                "error": "tailscale not found"}
    except Exception as exc:
        return {"state": "error", "self": None, "peers": [],
                "online_peers": 0, "stale_peers": 0, "cleanup": [],
                "error": f"{type(exc).__name__}: {exc}"}
    if cp.returncode != 0:
        return {"state": "error", "self": None, "peers": [], "online_peers": 0,
                "stale_peers": 0, "cleanup": [],
                "error": (cp.stderr or cp.stdout).strip()[:200] or "tailscale status failed"}
    try:
        data = json.loads(cp.stdout)
    except ValueError:
        return {"state": "error", "self": None, "peers": [], "online_peers": 0,
                "stale_peers": 0, "cleanup": [], "error": "unparsable tailscale JSON"}
    self_node = data.get("Self") or {}
    if self_node:
        out["self"] = {
            "name": self_node.get("HostName") or self_node.get("DNSName") or "?",
            "ips": [ip.split("/")[0] for ip in (self_node.get("TailscaleIPs") or [])],
            "online": bool(self_node.get("Online")),
        }
    now = time.time()
    for node in (data.get("Peer") or {}).values():
        if not isinstance(node, dict):
            continue
        last_seen_days = _last_seen_days(node.get("LastSeen"), now)
        peer = {
            "name": node.get("HostName") or node.get("DNSName") or "?",
            "os": node.get("OS") or "?",
            "online": bool(node.get("Online")),
            "ips": [ip.split("/")[0] for ip in (node.get("TailscaleIPs") or [])],
            "last_seen": node.get("LastSeen"),
            "last_seen_days": last_seen_days,
            "stale": (not node.get("Online") and last_seen_days is not None
                      and last_seen_days >= STALE_PEER_DAYS),
        }
        out["peers"].append(peer)
        if peer["online"]:
            out["online_peers"] += 1
        if peer["stale"]:
            out["stale_peers"] += 1
            out["cleanup"].append(
                f"{peer['name']} — offline {last_seen_days:g}d; remove from the "
                f"tailnet (admin console) or re-onboard")
    out["peers"].sort(key=lambda p: (not p["online"], p["name"]))
    return out


UPLINK_URL = os.getenv("LIBRARY_UPLINK_URL", "https://9.9.9.9")
UPLINK_DNS_NAME = os.getenv("LIBRARY_UPLINK_DNS_NAME", "github.com")


def _default_gateway() -> Optional[str]:
    try:
        cp = _run(["ip", "route", "show", "default"], 4)
        if cp.returncode != 0:
            return None
        parts = cp.stdout.split()
        if "via" in parts:
            return parts[parts.index("via") + 1]
    except Exception:
        pass
    return None


def probe_uplink() -> Dict[str, Any]:
    """Host uplink, staged: DNS resolution, LAN gateway, upstream HTTP.

    A dead uplink strands every push (the drift watchdog carries them when
    the network returns), so the board must be able to say WHY pushes are
    pending: LAN dark vs DNS-only failure vs fully up. Staged honestly:
    upstream answers = ok; gateway answers but DNS/upstream are dark =
    degraded (LAN up, uplink down); nothing answers = down.
    """
    out: Dict[str, Any] = {"state": "down", "dns": None, "gateway": None,
                           "upstream": None, "upstream_url": UPLINK_URL,
                           "error": None}
    # 1. DNS resolution (bounded; getent, no Python resolver surprises)
    try:
        cp = _run(["getent", "hosts", UPLINK_DNS_NAME], 5)
        out["dns"] = cp.returncode == 0 and bool(cp.stdout.strip())
    except Exception as exc:
        out["dns"] = False
        out["error"] = f"dns check failed: {type(exc).__name__}"
    # 2. LAN default gateway
    gw = _default_gateway()
    out["gateway_ip"] = gw
    if gw:
        try:
            cp = _run(["ping", "-c", "1", "-W", "2", gw], 4)
            out["gateway"] = cp.returncode == 0
        except Exception:
            out["gateway"] = False
    # 3. Upstream HTTP (IP literal, so a dead DNS cannot mask a live uplink)
    res = _http_get(UPLINK_URL, 5.0)
    out["upstream"] = res["ok"]
    if out["upstream"]:
        out["state"] = "ok"
    elif out["gateway"]:
        out["state"] = "degraded"
        out["error"] = (f"LAN gateway {gw} answers but DNS and upstream are dark "
                        f"(dns={out['dns']}) — pushes strand until the uplink "
                        f"returns; the drift watchdog auto-pushes when it does")
    else:
        out["error"] = "no default gateway answering — host network is dark"
    return out


_PROBES = [
    ("service", probe_service),
    ("world_model_api", probe_world_model),
    ("studio", probe_studio),
    ("gpu", probe_gpu),
    ("tailscale", probe_tailscale),
    ("uplink", probe_uplink),
]


def collect(force: bool = False) -> Dict[str, Any]:
    """All probes in parallel, each bounded by its own timeout. Cached."""
    if not force and _cache["data"] is not None \
            and time.time() - _cache["at"] < STATUS_TTL_S:
        return _cache["data"]
    results: Dict[str, Any] = {}
    with ThreadPoolExecutor(max_workers=len(_PROBES)) as pool:
        futures = {}
        for name, fn in _PROBES:
            futures[name] = pool.submit(fn)
        for name, fut in futures.items():
            try:
                results[name] = fut.result()
            except Exception as exc:  # a probe must never kill the page
                results[name] = {"state": "error", "error": f"{type(exc).__name__}: {exc}"}
    data = {"at": time.time(), "probes": results}
    _cache.update(at=time.time(), data=data)
    return data


if __name__ == "__main__":
    print(json.dumps(collect(force=True), indent=2))