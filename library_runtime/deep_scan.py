"""Thorough local LLM server discovery for the setup wizard.

Probes every well-known inference port on the host (loopback + LAN) for
OpenAI-compatible / Ollama / llama.cpp / vLLM / TGI / LM Studio servers,
and lists GGUF model files the operator could run locally. Pure stdlib,
every probe bounded by its own timeout, never raises — discovery must
not be able to stall or kill the wizard.
"""
from __future__ import annotations

import json
import socket
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Dict, List

# (port, family) — every mainstream local inference server default port.
# Ollama 11434, LM Studio 1234, llama.cpp 8080, vLLM 8000, TGI 8080/3000,
# llama-swap 8085, LocalAI 8080, text-generation-webui 5000/7860,
# koboldcpp 5001, Jan 1337, LocalAE 38383, GPT4All 38383-ish, Ollama-Alt,
# LocalAI-Alt, vLLM-Alt 8001, TGI-Alt 3001, llama-cpp-server 8010,
# exllama 8002, Aphrodite 12393, LocalStack 4010, SGLang 30000,
# Xinference 9997, Local-LLM 8003, FastChat 8004, llamafile 8081.
COMMON_PORTS = (
    11434,  # Ollama
    1234,   # LM Studio
    8080,   # llama.cpp server / LocalAI
    8000,   # vLLM
    3000,   # TGI / generic
    8085,   # llama-swap
    5000,   # text-generation-webui (OAI backend)
    7860,   # text-generation-webui (Gradio)
    5001,   # koboldcpp
    1337,   # Jan
    8001,   # vLLM alt
    3001,   # TGI alt
    8002,   # exllamav2 server
    8003,   # local-llm
    8004,   # FastChat
    8010,   # llama.cpp server alt
    8081,   # llamafile
    12393,  # Aphrodite
    9997,   # Xinference
    30000,  # SGLang
    38383,  # LocalAE / GPT4All-ish
    4010,   # LocalStack-ish
    8888,   # Unsloth Studio / generic OpenAI-compat
    12394,  # Aphrodite alt
    8090,   # generic alt
    8091,   # generic alt
)

# Common LAN prefixes for tailnet/home-lab discovery (bounded: 3 x 254 would
# be too slow, so we probe the operator's own subnet /24 plus a few common
# gateway addresses).
LAN_PREFIXES = ("192.168.1", "192.168.0", "100.", "10.0.0")


def _get_json(url: str, timeout: float) -> Any:
    req = urllib.request.Request(url)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def _openai_models(base: str, timeout: float = 1.2) -> List[Dict[str, Any]]:
    data = _get_json(f"{base.rstrip('/')}/v1/models", timeout)
    out = []
    for m in (data.get("data") if isinstance(data, dict) else None) or []:
        mid = str(m.get("id") or "").strip()
        if mid:
            out.append({"id": mid, "label": mid, "provider": "openai-compat",
                        "endpoint": f"{base.rstrip('/')}/v1", "status": "reachable",
                        "tier": "Local", "isLocal": True})
    return out


def _ollama_models(base: str, timeout: float = 1.2) -> List[Dict[str, Any]]:
    data = _get_json(f"{base.rstrip('/')}/api/tags", timeout)
    out = []
    for m in data.get("models") or []:
        name = str(m.get("name") or "").strip()
        if name:
            out.append({"id": f"ollama:{name}", "label": f"{name} (Ollama)",
                        "provider": "ollama", "endpoint": f"{base.rstrip('/')}/v1",
                        "status": "reachable", "tier": "Local Ollama", "isLocal": True})
    return out


def _tcp_open(host: str, port: int, timeout: float = 0.15) -> bool:
    """Cheap liveness check: is anything listening on host:port?"""
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _probe_port(host: str, port: int, timeout: float = 1.2) -> List[Dict[str, Any]]:
    """Try each known API shape against host:port; return models found.

    A fast TCP connect gates the HTTP probes: closed/filtered ports (the
    overwhelming majority on a LAN sweep) cost one short connect instead of
    two full HTTP timeouts, which keeps the deep sweep to seconds.
    """
    if not _tcp_open(host, port):
        return []
    base = f"http://{host}:{port}"
    probes = (
        lambda: _openai_models(base, timeout),
        lambda: _ollama_models(base, timeout),
    )
    for probe in probes:
        try:
            models = probe()
            if models:
                return models
        except Exception:
            continue
    return []


def _lan_hosts() -> List[str]:
    """Loopback + the host's own subnet (bounded /24 sweep)."""
    hosts = ["127.0.0.1"]
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.connect(("8.8.8.8", 80))
        ip = sock.getsockname()[0]
        sock.close()
        if ip and not ip.startswith("127."):
            hosts.append(ip)
            prefix = ip.rsplit(".", 1)[0]
            for i in range(1, 255):
                addr = f"{prefix}.{i}"
                if addr != ip:
                    hosts.append(addr)
    except OSError:
        pass
    # De-dup, keep order.
    seen, out = set(), []
    for h in hosts:
        if h not in seen:
            seen.add(h)
            out.append(h)
    return out


def _gguf_files(max_count: int = 12) -> List[Dict[str, Any]]:
    """GGUF model files on disk the operator could run locally (bounded)."""
    roots = [
        Path.home() / ".cache" / "huggingface" / "hub",
        Path.home() / ".lmstudio" / "models",
        Path.home() / ".cache" / "lm-studio",
        Path.home() / "models",
        Path.home() / ".ollama" / "models",
        Path("/opt/models"),
    ]
    found: List[Dict[str, Any]] = []
    seen_names = set()
    for root in roots:
        if not root.is_dir():
            continue
        try:
            for p in root.rglob("*.gguf"):
                name = p.name
                if name.lower() in seen_names:
                    continue
                seen_names.add(name.lower())
                try:
                    size_mb = p.stat().st_size / (1024 * 1024)
                except OSError:
                    size_mb = 0.0
                found.append({"name": name, "path": str(p), "size_mb": round(size_mb, 1)})
                if len(found) >= max_count:
                    return found
        except OSError:
            continue
    return found


def run_gguf(path: str, port: int = 8080, model_alias: str = "") -> Dict[str, Any]:
    """Start a local llama-server for a GGUF the scan found. Bounded:
    returns immediately with the command + log path; the process itself is
    detached. Never raises.

    The library already ships a llama-server (Studio uses one), so this reuses
    it; if no llama-server exists, it reports honestly what to install instead
    of pretending.
    """
    import shutil
    import subprocess
    p = Path(path)
    if not p.is_file():
        return {"ok": False, "error": f"Model file not found: {path}"}
    exe = shutil.which("llama-server") or shutil.which("llama.cpp") or shutil.which("llamafile")
    if not exe:
        return {"ok": False, "error": "No local inference server installed "
                "(llama-server / llamafile not found on PATH)."}
    alias = (model_alias or p.stem).strip()[:64]
    log = Path.home() / ".local" / "share" / "the-library" / "local-server.log"
    cmd = [exe, "-m", str(p), "--port", str(port), "--host", "127.0.0.1"]
    try:
        proc = subprocess.Popen(
            cmd, stdout=open(log, "w"), stderr=subprocess.STDOUT,
            start_new_session=True)
        return {"ok": True, "pid": proc.pid, "endpoint": f"http://127.0.0.1:{port}/v1",
                "model": alias, "log": str(log),
                "message": f"Serving {alias} at http://127.0.0.1:{port} (pid {proc.pid})"}
    except Exception as exc:
        return {"ok": False, "error": f"Could not start server: {exc}"}


def deep_scan(deep: bool = True) -> Dict[str, Any]:
    """Scan for running local LLM servers + available local models.

    Returns {"endpoints": [...], "models": [...], "gguf_files": [...],
    "hosts_scanned": N}. Never raises.
    """
    hosts = ["127.0.0.1"]
    if deep:
        hosts = _lan_hosts()

    endpoints: List[Dict[str, Any]] = []
    models: List[Dict[str, Any]] = []
    seen_ids = set()

    # Phase 1: loopback sweep (fast, always runs).
    def _sweep(host_list: List[str]) -> None:
        tasks = []
        with ThreadPoolExecutor(max_workers=128) as pool:
            for host in host_list:
                for port in COMMON_PORTS:
                    tasks.append(pool.submit(_probe_port, host, port))
            for fut in as_completed(tasks):
                try:
                    found = fut.result()
                except Exception:
                    continue
                for m in found:
                    key = (m.get("provider"), m.get("id"), m.get("endpoint"))
                    if key in seen_ids:
                        continue
                    seen_ids.add(key)
                    models.append(m)
                if found:
                    base = found[0].get("endpoint", "").removesuffix("/v1")
                    endpoints.append({"base": base, "provider": found[0].get("provider"),
                                      "count": len(found)})

    # Phase 1: loopback only (fast, always runs).
    _sweep(hosts[:2])
    # Phase 2 (deep): the whole /24 with every port — thorough but slow
    # (minutes on a big subnet), so it runs only when the user asked.
    if deep and len(hosts) > 2:
        _sweep(hosts[2:])

    return {
        "endpoints": endpoints,
        "models": models,
        "gguf_files": _gguf_files(),
        "hosts_scanned": len(hosts),
    }
