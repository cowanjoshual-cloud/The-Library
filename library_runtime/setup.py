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
        from model_defaults import default_model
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


def _get_json(url: str, timeout: float = 5.0) -> Any:
    req = urllib.request.Request(url)
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def _scan_openai_endpoint(base: str) -> tuple[List[Dict[str, str]], bool]:
    """One OpenAI-compatible /models endpoint -> (model entries, reachable)."""
    try:
        data = _get_json(base.rstrip("/") + "/models")
        entries = [{"id": str(m.get("id", "")), "label": str(m.get("id", "")),
                    "provider": "local"} for m in data.get("data", []) if m.get("id")]
        return entries, True
    except Exception:
        return [], False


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
    models: List[Dict[str, str]] = []
    bases = [data.get("custom_model_url") or ""]
    try:
        from model_defaults import compatible_base_url
        bases.append(compatible_base_url() or "")
    except Exception:
        pass
    for base in bases:
        if not base:
            continue
        entries, reachable = _scan_openai_endpoint(base)
        endpoints.append({"url": base, "reachable": reachable, "kind": "openai"})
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
