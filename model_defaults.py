"""Model discovery and role-mapping utilities for The Library agent."""

import json
import os
import urllib.request
from typing import List, Optional

_cache: dict = {}
# Single source of truth for model roles/panels/chat model: config/models.json
_ROLES_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config", "models.json")
_COMPAT_BASE_ENV = "LIBRARY_OPENAI_COMPATIBLE_BASE_URL"
_COMPAT_KEY_ENV = "LIBRARY_OPENAI_COMPATIBLE_API_KEY"
_COMPAT_MODEL_ENV = "LIBRARY_OPENAI_COMPATIBLE_MODEL"


def compatible_base_url() -> Optional[str]:
    """Return an explicitly configured OpenAI-compatible API base URL."""
    from library_runtime.models import provider
    base = provider()[0]
    return base or None


def compatible_api_key() -> Optional[str]:
    """Return the optional provider credential without logging or persisting it."""
    from library_runtime.models import provider
    key = provider()[1]
    return key or None


def _compatible_model_ids(refresh: bool = False) -> List[str]:
    base = compatible_base_url()
    if not base:
        return []
    cache_key = f"compatible_models:{base}"
    if not refresh and cache_key in _cache:
        return list(_cache[cache_key])
    headers = {}
    key = compatible_api_key()
    if key:
        headers["Authorization"] = f"Bearer {key}"
    try:
        req = urllib.request.Request(f"{base}/models", headers=headers)
        with urllib.request.urlopen(req, timeout=5) as response:
            data = json.loads(response.read())
        models = data.get("data", data.get("models", []))
        ids = [str(item.get("id") or item.get("name") or "").strip()
               for item in models if isinstance(item, dict)]
        ids = [name for name in ids if name]
    except Exception:
        ids = []
    _cache[cache_key] = ids
    return list(ids)


def default_model(refresh: bool = False) -> Optional[str]:
    """Select from the configured provider, or Ollama when none is configured."""
    if compatible_base_url():
        explicit = os.getenv("LIBRARY_LIBRARIAN_MODEL") or os.environ.get(_COMPAT_MODEL_ENV, "").strip()
        if explicit:
            return explicit
        models = _compatible_model_ids(refresh=refresh)
        return models[0] if models else None

    if not refresh and _cache.get("default_model"):
        return _cache["default_model"]
    name = None
    try:
        req = urllib.request.Request("http://localhost:11434/api/tags")
        with urllib.request.urlopen(req, timeout=10) as response:
            data = json.loads(response.read())
        for model in data.get("models", []):
            candidate = model["name"]
            if "embed" not in candidate.lower() and "bge" not in candidate.lower():
                name = candidate
                break
    except Exception:
        pass
    _cache["default_model"] = name
    return name


def role_model(role: str) -> Optional[str]:
    """Return an explicitly configured role, matched to the active provider."""
    roles: dict = {}
    try:
        with open(_ROLES_PATH, encoding="utf-8") as source:
            data = json.load(source)
        roles = data.get("roles", data) if isinstance(data, dict) else {}
        if not isinstance(roles, dict):
            roles = {}
    except Exception:
        roles = {}
    name = roles.get(role)
    if not name and role != "universal":
        name = roles.get("universal")

    if compatible_base_url():
        explicit = os.getenv("LIBRARY_LIBRARIAN_MODEL") or os.environ.get(_COMPAT_MODEL_ENV, "").strip()
        if explicit:
            return explicit
        available = _compatible_model_ids()
        if name in available:
            return name
        return available[0] if available else None
    return name or default_model()


def list_models() -> List[str]:
    """List available models from the active provider."""
    if compatible_base_url():
        return _compatible_model_ids(refresh=True)
    try:
        req = urllib.request.Request("http://localhost:11434/api/tags")
        with urllib.request.urlopen(req, timeout=10) as response:
            data = json.loads(response.read())
        return [
            model["name"]
            for model in data.get("models", [])
            if "embed" not in model["name"].lower() and "bge" not in model["name"].lower()
        ]
    except Exception:
        return []
