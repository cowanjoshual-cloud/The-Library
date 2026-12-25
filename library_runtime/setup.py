"""First-run setup wizard backend (desk/setup.js) — port of the TS server's
/api/setup/* endpoints. State persists in config/setup.json next to the
model config; discovery scans the configured OpenAI-compatible endpoint and
an optional Ollama URL. Kept deliberately small: the wizard stores choices
and shows what is reachable, nothing more.
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, List

from .credentials import secret

KEY_NAMES = (
    "custom_token",
    "nvidia",
    "openrouter",
    "groq",
    "cerebras",
    "mistral",
    "deepseek",
    "huggingface",
    "together",
    "sambanova",
    "nous",
)


def _root() -> Path:
    return Path(os.environ.get("LIBRARY_HOME") or str(Path(__file__).resolve().parents[1]))


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[1]


def firebase_public_config() -> Dict[str, Any] | None:
    for base in (_root(), _repo_root()):
        cfg_path = base / "firebase-applet-config.json"
        if cfg_path.is_file():
            try:
                raw = json.loads(cfg_path.read_text(encoding="utf-8"))
                if isinstance(raw, dict) and raw.get("apiKey") and raw.get("projectId"):
                    return raw
            except (OSError, ValueError):
                pass
    return None


def path() -> Path:
    return _root() / "config" / "setup.json"


def load() -> Dict[str, Any]:
    try:
        data = json.loads(path().read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data
    except (OSError, ValueError):
        pass
    return {}


def save(data: Dict[str, Any]) -> Dict[str, Any]:
    p = path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return data


def _already_configured() -> bool:
    """A host with a working chat model is past first run."""
    if os.getenv("LIBRARY_LIBRARIAN_MODEL"):
        return True
    try:
        data = load()
        if data.get("librarian_model"):
            return True
    except Exception:
        pass
    try:
        from library_runtime.model_defaults import default_model
        return bool(default_model())
    except Exception:
        return False


def status_payload() -> Dict[str, Any]:
    data = load()
    keys = data.get("provider_keys") or {}
    gemini_configured = bool(str(secret("GEMINI_API_KEY") or "").strip())
    lib_model = data.get("librarian_model") or "gemini-4-hydrogen"
    lib_fallback = bool(data.get("librarian_fallback_gemini", True))
    key_status = {k: bool(str(keys.get(k) or "").strip()) for k in KEY_NAMES}
    return {
        "setupCompleted": bool(data.get("setup_completed")) or _already_configured(),
        "userName": data.get("user_name") or "",
        "userEmail": data.get("user_email") or "",
        "googlePhotoUrl": data.get("google_photo_url") or "",
        "customModelUrl": data.get("custom_model_url") or "",
        "ollamaUrl": data.get("ollama_url") or "",
        "librarianModel": lib_model,
        "conciergeDefaultModel": "gemini-3.5-flash-lite",
        "librarianFallbackGemini": lib_fallback,
        "geminiConfigured": gemini_configured,
        "conciergeGeminiReady": gemini_configured,
        "librarianGeminiReady": gemini_configured and (str(lib_model).startswith("gemini-") or lib_fallback),
        "googleAuthConfigured": firebase_public_config() is not None,
        "keyStatus": key_status,
        "discoveredModels": data.get("discovered_models") or [],
        "router": None,
    }


def verify_gemini() -> Dict[str, Any]:
    api_key = str(secret("GEMINI_API_KEY") or "").strip()
    if not api_key:
        return {
            "ok": False,
            "verified": False,
            "conciergeModel": "gemini-3.5-flash-lite",
            "message": "GEMINI_API_KEY is not set in this host's environment.",
        }
    req = urllib.request.Request(
        "https://generativelanguage.googleapis.com/v1beta/models?pageSize=3",
        headers={"x-goog-api-key": api_key},
    )
    try:
        with urllib.request.urlopen(req, timeout=8.0) as resp:
            if 200 <= resp.status < 300:
                return {
                    "ok": True,
                    "verified": True,
                    "conciergeModel": "gemini-3.5-flash-lite",
                    "message": "Server-side Gemini API key is active for Concierge and The Librarian.",
                }
    except urllib.error.HTTPError as exc:
        return {
            "ok": False,
            "verified": False,
            "conciergeModel": "gemini-3.5-flash-lite",
            "message": f"Gemini API returned HTTP {exc.code}. Check GEMINI_API_KEY.",
        }
    except Exception as exc:
        return {
            "ok": False,
            "verified": False,
            "conciergeModel": "gemini-3.5-flash-lite",
            "message": f"Gemini check failed: {exc}",
        }
    return {
        "ok": False,
        "verified": False,
        "conciergeModel": "gemini-3.5-flash-lite",
        "message": "Gemini API did not verify.",
    }


def verify_key(provider: str, key: str) -> Dict[str, Any]:
    """Verify a visitor-supplied provider key before saving it (portal NIM flow).

    Calls the provider's model-list endpoint with the key; ok=True only when
    the provider accepts it. Never stores the key — the caller does that via
    complete() if it wants to.
    """
    provider = (provider or "").strip().lower()
    key = (key or "").strip()
    if not key:
        return {"ok": False, "error": "No key provided."}
    # OpenAI-compatible chat/completions endpoints that accept a models list
    # or a cheap completions call: probe /models first, fall back to /models/list.
    endpoints = {
        "nvidia": "https://integrate.api.nvidia.com/v1",
        "openrouter": "https://openrouter.ai/api/v1",
        "groq": "https://api.groq.com/openai/v1",
        "cerebras": "https://api.cerebras.ai/v1",
        "mistral": "https://api.mistral.ai/v1",
        "deepseek": "https://api.deepseek.com/v1",
        "huggingface": "https://router.huggingface.co/v1",
        "together": "https://api.together.xyz/v1",
        "sambanova": "https://api.sambanova.ai/v1",
        "nous": "https://inference-api.nousresearch.com/v1",
    }
    base = endpoints.get(provider)
    if not base:
        return {"ok": False, "error": f"Unknown provider '{provider}'."}
    # /models alone does not authenticate on every provider (NIM returns a
    # public list even for a bogus key), so verify with a real completions
    # call against a known model id and check the HTTP status.
    probe_model = {
        "nvidia": "meta/llama-3.3-70b-instruct",
        "openrouter": "openai/gpt-4o-mini",
        "groq": "llama-3.1-8b-instant",
        "cerebras": "llama3.1-8b",
        "mistral": "mistral-tiny",
        "deepseek": "deepseek-chat",
        "huggingface": "meta-llama/Llama-3.1-8B-Instruct",
        "together": "meta-llama/Llama-3.2-3B-Instruct-Turbo",
        "sambanova": "Meta-Llama-3.1-8B-Instruct",
        "nous": "NousResearch/Hermes-3-Llama-3.1-8B",
    }.get(provider, "")
    if not probe_model:
        return {"ok": False, "error": f"No probe model known for '{provider}'."}
    body = json.dumps({
        "model": probe_model,
        "messages": [{"role": "user", "content": "ok"}],
        "max_tokens": 1,
        "stream": False,
    }).encode("utf-8")
    req = urllib.request.Request(
        f"{base}/chat/completions",
        data=body,
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=15.0) as resp:
            if 200 <= resp.status < 300:
                return {"ok": True, "provider": provider,
                        "message": f"{provider} accepted the key."}
            return {"ok": False, "error": f"{provider} returned HTTP {resp.status}."}
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = json.loads(exc.read(400).decode("utf-8", errors="replace")).get("error", {}).get("message", "")
        except Exception:
            pass
        return {"ok": False, "error": f"{provider} rejected the key (HTTP {exc.code}). {detail}".strip()}
    except Exception as exc:
        return {"ok": False, "error": f"Could not reach {provider}: {exc}"}


def _get_json(url: str, timeout: float = 5.0) -> Any:
    req = urllib.request.Request(url)
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def _probe_ollama_endpoint(base: str) -> tuple[List[Dict[str, Any]], bool]:
    clean = (base or "http://127.0.0.1:11434").rstrip("/")
    try:
        data = _get_json(f"{clean}/api/tags", timeout=1.5)
        raw_list = data.get("models") or []
        models: List[Dict[str, Any]] = []
        for m in raw_list:
            name = str(m.get("name") or "").strip()
            if not name:
                continue
            models.append({
                "id": f"ollama:{name}",
                "label": f"{name} (Ollama)",
                "provider": "ollama",
                "endpoint": f"{clean}/v1",
                "status": "reachable",
                "tier": "Local Ollama",
                "recommendedFor": "librarian",
                "isLocal": True,
            })
        return models, True
    except Exception:
        return [], False


def _probe_lmstudio_endpoint(base: str = "http://127.0.0.1:1234") -> tuple[List[Dict[str, Any]], bool]:
    clean = (base or "http://127.0.0.1:1234").rstrip("/")
    try:
        data = _get_json(f"{clean}/v1/models", timeout=1.5)
        raw_list = data.get("data") or []
        models: List[Dict[str, Any]] = []
        for m in raw_list:
            mid = str(m.get("id") or "").strip()
            if not mid:
                continue
            models.append({
                "id": f"lmstudio:{mid}",
                "label": f"{mid} (LM Studio)",
                "provider": "lmstudio",
                "endpoint": f"{clean}/v1",
                "status": "reachable",
                "tier": "Local LM Studio",
                "recommendedFor": "librarian",
                "isLocal": True,
            })
        return models, True
    except Exception:
        return [], False


def _scan_openai_endpoint(base: str) -> tuple[List[Dict[str, Any]], bool]:
    """Probe an OpenAI-compatible /v1/models endpoint; returns (entries, reachable)."""
    clean = (base or "").rstrip("/")
    if not clean:
        return [], False
    try:
        data = _get_json(f"{clean}/v1/models", timeout=2.5)
    except Exception:
        return [], False
    raw_list = data.get("data") if isinstance(data, dict) else None
    models: List[Dict[str, Any]] = []
    for m in raw_list or []:
        mid = str(m.get("id") or "").strip()
        if not mid:
            continue
        models.append({
            "id": f"openai:{mid}",
            "label": f"{mid} (OpenAI-compatible)",
            "provider": "openai",
            "endpoint": f"{clean}/v1",
            "status": "reachable",
            "tier": "Custom Endpoint",
            "recommendedFor": "librarian",
            "isLocal": _is_loopback(clean),
        })
    return models, True


def _is_loopback(url: str) -> bool:
    try:
        host = (urllib.parse.urlparse(url).hostname or "").lower()
    except Exception:
        return False
    return host in {"localhost", "127.0.0.1", "::1", "[::1]"}


def discover(payload: Dict[str, Any]) -> Dict[str, Any]:
    data = load()
    if str(payload.get("customModelUrl") or "").strip():
        data["custom_model_url"] = str(payload["customModelUrl"]).strip().rstrip("/")
    if str(payload.get("ollamaUrl") or "").strip():
        data["ollama_url"] = str(payload["ollamaUrl"]).strip().rstrip("/")
    keys = data.get("provider_keys") or {}
    for k, v in (payload.get("keys") or {}).items():
        if k in KEY_NAMES and str(v or "").strip():
            keys[k] = str(v).strip()
    data["provider_keys"] = keys

    endpoints: List[Dict[str, Any]] = []
    models: List[Dict[str, Any]] = []

    # 1. Probe Ollama on host (custom URL or default port 11434)
    ollama_url = data.get("ollama_url") or "http://127.0.0.1:11434"
    o_models, o_ok = _probe_ollama_endpoint(ollama_url)
    endpoints.append({"name": "Ollama Local", "url": ollama_url, "reachable": o_ok, "count": len(o_models)})
    models.extend(o_models)

    # 2. Probe LM Studio on host (port 1234)
    lm_models, lm_ok = _probe_lmstudio_endpoint("http://127.0.0.1:1234")
    if lm_ok or lm_models:
        endpoints.append({"name": "LM Studio Local", "url": "http://127.0.0.1:1234", "reachable": lm_ok, "count": len(lm_models)})
        models.extend(lm_models)

    # 3. Custom OpenAI-compatible endpoint
    bases = [data.get("custom_model_url") or ""]
    try:
        from library_runtime.model_defaults import compatible_base_url
        bases.append(compatible_base_url() or "")
    except Exception:
        pass
    for base in bases:
        if not base:
            continue
        entries, reachable = _scan_openai_endpoint(base)
        endpoints.append({"name": "Custom Endpoint", "url": base, "reachable": reachable, "kind": "openai", "count": len(entries)})
        models.extend(entries)

    seen, uniq = set(), []
    for m in models:
        if m["id"] and m["id"] not in seen:
            seen.add(m["id"])
            uniq.append(m)
    data["discovered_models"] = uniq
    save(data)
    return {"models": uniq, "endpoints": endpoints, "status": status_payload()}


def complete(payload: Dict[str, Any]) -> Dict[str, Any]:
    data = load()
    if str(payload.get("userName") or "").strip():
        data["user_name"] = str(payload["userName"]).strip()
    if isinstance(payload.get("userEmail"), str):
        data["user_email"] = payload["userEmail"].strip()
    if isinstance(payload.get("googlePhotoUrl"), str):
        data["google_photo_url"] = payload["googlePhotoUrl"].strip()
    if str(payload.get("customModelUrl") or "").strip():
        data["custom_model_url"] = str(payload["customModelUrl"]).strip().rstrip("/")
    if str(payload.get("ollamaUrl") or "").strip():
        data["ollama_url"] = str(payload["ollamaUrl"]).strip().rstrip("/")
    if str(payload.get("librarianModel") or "").strip():
        data["librarian_model"] = str(payload["librarianModel"]).strip()
    if isinstance(payload.get("librarianFallbackGemini"), bool):
        data["librarian_fallback_gemini"] = payload["librarianFallbackGemini"]
    keys = data.get("provider_keys") or {}
    for k, v in (payload.get("keys") or {}).items():
        if k in KEY_NAMES and str(v or "").strip():
            keys[k] = str(v).strip()
    data["provider_keys"] = keys
    if isinstance(payload.get("enabledRouterModels"), list):
        data["enabled_router_models"] = [str(m) for m in payload["enabledRouterModels"]]
    data["setup_completed"] = True
    save(data)
    return {"ok": True, "status": status_payload()}
