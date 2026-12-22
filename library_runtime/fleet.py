"""Fleet discovery and agent conversation (Operator, 2026-12-18: the Library must
look through the computer and the tailscale network on its own, discover the
various Hermes agents, and talk to them).

A Hermes agent is reachable over its gateway api_server platform: an
OpenAI-compatible HTTP surface (/v1/chat/completions, /v1/runs, /v1/capabilities,
/health) guarded by a bearer key (API_SERVER_KEY). Discovery combines:

- this machine: the local gateway (127.0.0.1:8377) and whatever ~/.hermes says,
- the tailscale network: `tailscale status --json` peers, probed on the agent
  ports (8377 api_server default, plus 9119/8642 historically used here),
- bot_peers from the local hermes config (explicit, trusted endpoints).

Everything degrades honestly: tailscale missing -> local-only sweep; a peer
offline or firewalled -> recorded unreachable, never a hang. Probes are short
(3s health, 5s capabilities) and the result is cached (LIBRARY_FLEET_TTL_S,
default 300) so the worker never spins on the network.
"""
from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional

log = logging.getLogger(__name__)

# Ports an agent api_server may listen on. 8377 is the hermes api_server
# default (config: platforms.api_server); 9119/8642 were seen in this fleet's
# bot_peers. Override with LIBRARY_FLEET_PORTS="8377,9119".
DEFAULT_PORTS = (8377, 9119, 8642)

_TTL_S = float(os.getenv("LIBRARY_FLEET_TTL_S", "300"))
_cache: Dict[str, Any] = {"at": 0.0, "agents": []}


def hermes_home() -> Path:
    """Where the local Hermes agent keeps its config/.env.

    Env override wins; otherwise the first candidate directory that actually
    holds a .env or config.yaml (HOME may point at a sandbox home without a
    hermes install — e.g. the local model studio shell)."""
    candidates = []
    env = os.getenv("LIBRARY_HERMES_HOME") or os.getenv("HERMES_HOME")
    if env:
        candidates.append(Path(env))
    candidates.append(Path(os.path.expanduser("~/.hermes")))
    candidates.append(Path("/home/operator/.hermes"))
    for cand in candidates:
        if (cand / ".env").is_file() or (cand / "config.yaml").is_file():
            return cand
    return candidates[-1]


def api_key() -> str:
    """The bearer key for agent gateways: env override, then the local hermes .env."""
    env = os.getenv("LIBRARY_HERMES_API_KEY") or os.getenv("API_SERVER_KEY")
    if env:
        return env.strip()
    env_file = hermes_home() / ".env"
    try:
        for line in env_file.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith("API_SERVER_KEY="):
                return line.split("=", 1)[1].strip()
    except OSError:
        pass
    return ""


def _ports() -> tuple:
    raw = os.getenv("LIBRARY_FLEET_PORTS", "").strip()
    if raw:
        try:
            return tuple(int(p) for p in raw.split(",") if p.strip())
        except ValueError:
            pass
    return DEFAULT_PORTS


def _get(url: str, timeout: float, key: str = "") -> tuple:
    """GET -> (status_code, parsed_json_or_text). Never raises."""
    req = urllib.request.Request(url)
    if key:
        req.add_header("Authorization", "Bearer " + key)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8", errors="replace")
            try:
                return resp.status, json.loads(body)
            except ValueError:
                return resp.status, body
    except urllib.error.HTTPError as exc:
        body = ""
        try:
            body = exc.read().decode("utf-8", errors="replace")
        except Exception:
            pass
        return exc.code, body
    except Exception as exc:
        return 0, f"{type(exc).__name__}: {exc}"


def tailscale_peers() -> List[Dict[str, Any]]:
    """Peers from `tailscale status --json` (empty list when tailscale is absent)."""
    try:
        out = subprocess.run(["tailscale", "status", "--json"], capture_output=True,
                             text=True, timeout=10)
        data = json.loads(out.stdout)
    except Exception:
        return []
    peers = data.get("Peer") or {}
    result = []
    for node in peers.values():
        if not isinstance(node, dict):
            continue
        ips = [ip.split("/")[0] for ip in (node.get("TailscaleIPs") or [])]
        result.append({
            "name": node.get("HostName") or node.get("DNSName") or "?",
            "os": node.get("OS") or "?",
            "online": bool(node.get("Online")),
            "ips": ips,
        })
    return result


def bot_peers() -> List[Dict[str, str]]:
    """Explicit peer endpoints from the local hermes config (bot_peers section)."""
    cfg = hermes_home() / "config.yaml"
    try:
        text = cfg.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    peers, in_section = [], False
    for line in text.splitlines():
        if re.match(r"^bot_peers:\s*$", line):
            in_section = True
            continue
        if in_section:
            if re.match(r"^\S", line):
                break
            m = re.match(r"^\s+url:\s*(\S+)\s*$", line)
            name_m = None
            if m:
                peers.append({"url": m.group(1).rstrip("/")})
            nm = re.match(r"^\s+(\w+):\s*$", line)
            if nm:
                peers.append({"name": nm.group(1)})
    # pair names with following urls by order
    out, pending = [], None
    for p in peers:
        if "name" in p:
            pending = p["name"]
        elif "url" in p:
            out.append({"name": pending or "", "url": p["url"]})
            pending = None
    return out


def _probe(base: str, key: str, name: str, os_name: str = "", online: bool = True) -> Dict[str, Any]:
    """One endpoint probe: /health then /v1/capabilities. Fast, never raises."""
    agent = {"name": name, "base": base, "os": os_name, "online": online,
             "kind": "hermes-agent", "state": "unreachable", "version": None,
             "features": {}, "error": None}
    code, health = _get(base + "/health", 3.0, key)
    if code != 200 or not isinstance(health, dict) or health.get("status") != "ok":
        agent["error"] = f"health {code or 'unreachable'}"
        return agent
    agent["state"] = "offline-but-serving" if not online else "online"
    agent["version"] = health.get("version")
    code, caps = _get(base + "/v1/capabilities", 5.0, key)
    if code == 200 and isinstance(caps, dict):
        feats = caps.get("features") or {}
        agent["features"] = {k: feats.get(k) for k in
                             ("chat_completions", "run_submission", "session_chat", "runs_idempotency")}
        agent["state"] = "online"
        agent["error"] = None
    elif code == 401 or code == 403:
        agent["error"] = f"reachable, key rejected (HTTP {code})"
        agent["state"] = "online-unauthorized"
    else:
        agent["error"] = f"capabilities {code or 'unreachable'}"
    return agent


def _ipv4_first(ips: List[str]) -> List[str]:
    """Prefer IPv4 (what hermes binds); keep IPv6 only when there is no IPv4."""
    v4 = [ip for ip in ips if ":" not in ip]
    return v4 or ips



def _machine_id() -> str:
    """Stable machine identifier: based on Tailscale identity, persisted across reboots."""
    machine_id_path = Path(".hermes/machine-id")
    # Expand from the library root or HERMES_HOME
    candidates = []
    env = os.getenv("LIBRARY_HERMES_HOME")
    if env:
        candidates.append(Path(env) / "machine-id")
    candidates.append(Path("~/.hermes/machine-id").expanduser())
    candidates.append(Path("/home/operator/.hermes/machine-id"))
    for p in candidates:
        if p.is_file():
            try:
                return p.read_text(encoding="utf-8").strip()
            except OSError:
                continue
    # Generate and persist new one
    try:
        out = subprocess.run(["tailscale", "status", "--json"], capture_output=True,
                             text=True, timeout=10)
        import json
        data = json.loads(out.stdout)
        hostname = data.get('Self', {}).get('HostName', 'unknown')
        ips = [ip.split('/')[0] for ip in (data.get('Self', {})).get('TailscaleIPs', [])]
        primary_ip = ips[0] if ips else 'none'
        raw = f"{hostname}:{primary_ip}"
        mid = hashlib.sha256(raw.encode()).hexdigest()[:16]
        # Persist to first candidate
        p = candidates[0]
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(mid, encoding="utf-8")
        return mid
    except Exception:
        return "unknown"


def get_machine_id() -> str:
    """Return the stable machine identifier for the current host.
    
    This is the same ID used by fleet discovery for deduplication.
    Generated from Tailscale identity and persisted in ~/.hermes/machine-id.
    """
    from .fleet import _machine_id
    return _machine_id()

def _self_ips() -> set:
    """This machine's own tailscale IPs — a peer with one of them IS us."""
    try:
        out = subprocess.run(["tailscale", "status", "--json"], capture_output=True,
                             text=True, timeout=10)
        data = json.loads(out.stdout)
        return {ip.split("/")[0] for ip in (data.get("Self") or {}).get("TailscaleIPs", [])}
    except Exception:
        return set()


def discover(force: bool = False, root: Optional[str] = None) -> List[Dict[str, Any]]:
    """Sweep the fleet. Cached for LIBRARY_FLEET_TTL_S; persists to root/fleet.json
    when root is given (the app's own store — runtime data is written through it).

    Probes run in parallel and offline tailscale peers are recorded without
    probing, so a full sweep stays inside ~15s even with a dark network."""
    if not force and time.time() - _cache["at"] < _TTL_S and _cache["agents"]:
        return _cache["agents"]
    key = api_key()
    agents: List[Dict[str, Any]] = []
    seen = set()

    def add(agent):
        if agent["base"] in seen:
            return
        seen.add(agent["base"])
        agents.append(agent)

    probes = []  # (base, name, os, online) — executed in parallel

    # 1. This machine's own gateway(s).
    try:
        host = subprocess.run(["hostname"], capture_output=True, text=True, timeout=5).stdout.strip() or "local"
    except Exception:
        host = "local"
    for port in _ports():
        probes.append((f"http://127.0.0.1:{port}", f"{host} (local)", "local", True))

    # 2. Explicit bot_peers from the hermes config (trusted endpoints, any port).
    for peer in bot_peers():
        url = peer.get("url", "")
        if url:
            probes.append((url, peer.get("name") or url, "peer", True))

    # 3. Tailscale peers on the agent ports (IPv4 first; offline peers recorded dark).
    for peer in tailscale_peers():
        name, online = peer["name"], peer.get("online", False)
        ips = _ipv4_first(peer.get("ips", []))
        if not online:
            for ip in ips or [""]:
                add({"name": f"{name} ({ip})" if ip else name, "base": f"http://{ip}" if ip else "",
                     "os": peer.get("os", ""), "online": False, "kind": "hermes-agent",
                     "state": "offline", "version": None, "features": {},
                     "error": "tailscale peer offline"})
            continue
        for ip in ips:
            for port in _ports():
                base = f"http://{ip}:{port}"
                if base not in seen:
                    probes.append((base, f"{name} ({ip})", peer.get("os", ""), True))

    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=12) as pool:
        futures = [pool.submit(_probe, base, key, name, os_name, online)
                   for base, name, os_name, online in probes]
        for fut in futures:
            add(fut.result())

    # Only one endpoint per host counts: prefer the best state, drop the rest.
    by_host: Dict[str, Dict[str, Any]] = {}
    rank = {"online": 3, "online-unauthorized": 2, "offline-but-serving": 1,
            "unreachable": 0, "offline": 0}
    self_ips = _self_ips()
    for agent in agents:
        host = re.sub(r":\d+$", "", agent["base"].split("//", 1)[-1]) or agent["name"]
        if host in ("127.0.0.1", "localhost") or \
                any(ip in self_ips for ip in re.findall(r"\d+\.\d+\.\d+\.\d+", host)):
            host = "local"  # loopback or our own tailscale IP: the same machine
        # Use machine ID as hostkey for local agents to avoid duplicate/loopback collisions
        # (the original code set host="local" for all loopback/self-IP agents, causing
        # different machines to share the "local" key and get deduplicated incorrectly)
        if host == "local":
            hostkey = _machine_id()  # each physical machine gets a unique key
        else:
            hostkey = host
        cur = by_host.get(hostkey)
        if cur is None or rank.get(agent["state"], 0) > rank.get(cur["state"], 0):
            by_host[hostkey] = agent
    result = sorted(by_host.values(), key=lambda a: (-rank.get(a["state"], 0), a["name"]))
    _cache["agents"] = result
    _cache["at"] = time.time()
    if root:
        try:
            from .json_store import atomic_write_json
            atomic_write_json(Path(root) / "fleet.json",
                              {"at": _cache["at"], "agents": result})
        except Exception:
            log.exception("fleet.json write failed")
    return result


def ask_agent(agent: Dict[str, Any], prompt: str, timeout: float = 120.0,
               session_key: str = "library-expedition") -> Dict[str, Any]:
    """Talk to one agent over its OpenAI-compatible completions lane.

    Hermes runs the agent server-side (tools execute on its host), so this is a
    real conversation, not a static model call. A stable session key keeps the
    thread continuous across expedition cycles. Never raises.
    """
    base = agent.get("base", "")
    if not base:
        return {"error": "no endpoint", "text": ""}
    key = api_key()
    req = urllib.request.Request(base + "/v1/chat/completions", method="POST")
    req.add_header("Content-Type", "application/json")
    if key:
        req.add_header("Authorization", "Bearer " + key)
    if session_key:
        req.add_header("X-Hermes-Session-Key", session_key)
    payload = {
        "model": "hermes-agent",
        "messages": [{"role": "user", "content": prompt}],
        "stream": False,
    }
    try:
        data = json.dumps(payload).encode("utf-8")
    except (TypeError, ValueError):
        return {"error": "payload not serializable", "text": ""}
    try:
        with urllib.request.urlopen(req, data=data, timeout=timeout) as resp:
            body = json.loads(resp.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", errors="replace")[:300]
        except Exception:
            pass
        return {"error": f"HTTP {exc.code}: {detail or exc.reason}", "text": ""}
    except Exception as exc:
        return {"error": f"{type(exc).__name__}: {exc}", "text": ""}
    try:
        text = body["choices"][0]["message"]["content"] or ""
    except (KeyError, IndexError, TypeError):
        return {"error": "unexpected response shape", "text": "", "raw": str(body)[:300]}
    return {"text": text.strip(), "error": None}


def summarize(agents: Optional[List[Dict[str, Any]]] = None) -> str:
    """One human line per agent — for digests, folios and the agenda."""
    agents = agents if agents is not None else _cache["agents"]
    if not agents:
        return "No agents discovered yet."
    lines = []
    for a in agents:
        feats = a.get("features") or {}
        talk = "talkable" if feats.get("chat_completions") else "no chat lane"
        lines.append(f"- {a['name']}: {a['state']} ({a.get('error') or talk}, "
                     f"version {a.get('version') or '?'})")
    return "\n".join(lines)
