"""Model discovery and role resolution for The Library agent.

Single resolver, one precedence (highest first):

1. per-panel override (``config/models.json`` → ``panels[panel]``)
2. per-role env (``LIBRARY_<ROLE>_MODEL``)
3. librarian env (``LIBRARY_LIBRARIAN_MODEL``, then
   ``LIBRARY_OPENAI_COMPATIBLE_MODEL``) — the operator's "use this now"
4. config roles (``config/models.json`` → ``roles[role]``, then
   ``roles["universal"]``)
5. provider default (first model the configured provider lists, or the
   first non-embedding Ollama model)

Tiers 1–3 are explicit operator intent and are honoured verbatim.
Tier 4 is validated against the provider's live model list when the
provider is reachable: a configured-but-absent model (the classic
stale-config-after-model-swap) logs a warning and falls back to the
provider default instead of silently calling a model that isn't there
— or, as before, silently calling whatever happened to be first.

Provider model lists are cached with a TTL (``LIBRARY_MODEL_LIST_TTL_S``,
default 60s) so swapping the loaded model in Unsloth/Ollama is picked
up without a restart.
"""

import json
import logging
import os
import time
from typing import List, Optional, Tuple

log = logging.getLogger(__name__)

_cache: dict = {}
_cache_at: dict = {}
# Discovery resilience (2026-12-17): Studio's /v1/models measures 8-15s under
# load on this host (measured: 14.6s, 9.2s, then 0.08s warm), so two 12s
# attempts burned ~25s per resolution and emptied the catalog. Two guards:
# a failure backoff (stop retrying for a window) and stale-while-error (serve
# the last good catalog instead of nothing while the provider is sick).
_STALE_WINDOW_S = float(os.getenv("LIBRARY_MODEL_STALE_S", "600"))
_FAILURE_BACKOFF_S = float(os.getenv("LIBRARY_MODEL_DISCOVERY_BACKOFF_S", "60"))
_last_failure_at: dict = {}
# Single source of truth for model roles/panels/chat model: config/models.json
from library_runtime.local_config import config_path
from library_runtime import settings as _settings

_COMPAT_BASE_ENV = "LIBRARY_OPENAI_COMPATIBLE_BASE_URL"
_COMPAT_KEY_ENV = "LIBRARY_OPENAI_COMPATIBLE_API_KEY"
_COMPAT_MODEL_ENV = "LIBRARY_OPENAI_COMPATIBLE_MODEL"


def _cache_fresh(key: str, ttl_s: float) -> bool:
    if key not in _cache:
        return False
    at = _cache_at.get(key)
    if at is None:
        return True  # externally seeded (tests): treat as fresh
    return (time.time() - at) < ttl_s


def _cache_put(key: str, value) -> None:
    _cache[key] = value
    _cache_at[key] = time.time()


def _stale_list(key: str) -> List[str]:
    """Last good catalog, if it is still inside the stale window."""
    if key not in _cache:
        return []
    at = _cache_at.get(key)
    if at is not None and (time.time() - at) > _STALE_WINDOW_S:
        return []
    return list(_cache[key])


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
    if not refresh and _cache_fresh(cache_key, _settings.model_list_ttl_s()):
        return list(_cache[cache_key])
    # Failure backoff: after a failed discovery, serve the last GOOD catalog for
    # the backoff window instead of paying 2x12s per caller again. Only when
    # there is a good catalog to serve — with none, fall through and probe, since
    # returning empty is the 2026-12-16 bug this whole path exists to prevent
    # (test_empty_discovery_is_not_cached).
    failed_at = _last_failure_at.get(cache_key, 0.0)
    if failed_at and not refresh and (time.time() - failed_at) < _FAILURE_BACKOFF_S:
        stale = _stale_list(cache_key)
        if stale:
            return stale
    headers = {}
    key = compatible_api_key()
    if key:
        headers["Authorization"] = f"Bearer {key}"
    ids: List[str] = []
    # Two attempts: Studio is often briefly busy (model swap, background
    # download) and a single 5-second hiccup must not empty the catalog
    # for the whole cache TTL — that emptiness is what made every chat
    # answer "I couldn't reach my model" for up to a minute (2026-12-16).
    for attempt in (1, 2):
        try:
            from library_runtime.http_client import get_json
            # 12s, not 8: /v1/models measured 5.5s idle and the download-worker
            # stalls of 2026-12-16/17 pushed past 8s, failing both attempts and
            # emptying the catalog (Librarian then fell back to a stale pin).
            data = get_json(f"{base}/models", timeout=12, headers=headers)
            models = data.get("data", data.get("models", [])) if isinstance(data, dict) else []

            def _is_generation(item):
                # Non-chat generation models (Studio tags them task=text-to-image
                # etc.): the Librarian must never resolve to one as its brain,
                # loaded or not. They stay listed (media panels name them
                # explicitly) but sort after every chat-capable model.
                task = str(item.get("task") or "").lower()
                if any(tag in task for tag in ("text-to-image", "text-to-video",
                                               "text-to-audio", "diffusion",
                                               "image-generation", "video-generation",
                                               "audio-generation", "text-to-speech")):
                    return True
                return bool(item.get("is_diffusion"))

            rows = [(str(item.get("id") or item.get("name") or "").strip(),
                     bool(item.get("loaded"))
                     or str((item.get("status") or {}).get("value") or "").lower() == "loaded",
                     _is_generation(item))
                    for item in models if isinstance(item, dict)]
            # Follow-loaded (Josh, 2026-12-15): the Librarian talks to Unsloth
            # Studio regardless of which (chat) model is loaded there, so a
            # provider whose list carries loaded flags (Studio's /v1/models
            # does) sorts the loaded chat model first — swapping the loaded
            # model in Studio is picked up live with no env change and no
            # restart. Generation models never jump the queue. Providers
            # without flags keep their listed order (stable sort).
            rows = [(name, loaded, gen) for name, loaded, gen in rows if name]
            rows.sort(key=lambda row: (row[2], not row[1]))
            ids = [name for name, _loaded, _gen in rows]
            break
        except Exception as exc:
            log.warning("model discovery at %s/models failed (attempt %d/2): %s",
                        base, attempt, exc)
            if attempt == 1:
                time.sleep(1.0)
    # An empty catalog means "discovery failed", not "no models": don't
    # cache it, so the next call retries instead of serving stale empties.
    if ids:
        _cache_put(cache_key, ids)
        _last_failure_at.pop(cache_key, None)
        return list(ids)
    _last_failure_at[cache_key] = time.time()
    stale = _stale_list(cache_key)
    if stale:
        age = int(time.time() - (_cache_at.get(cache_key) or time.time()))
        log.warning("model discovery failed; serving the last good catalog "
                    "(%d models, %ds old) instead of empty", len(stale), age)
        return stale
    return []


def _ollama_models(refresh: bool = False) -> List[str]:
    """Ollama model names (embeddings filtered), TTL-cached."""
    cache_key = "ollama_models"
    if not refresh and _cache_fresh(cache_key, _settings.model_list_ttl_s()):
        return list(_cache[cache_key])
    names: List[str] = []
    try:
        from library_runtime.http_client import get_json
        data = get_json("http://localhost:11434/api/tags", timeout=10)
        names = [
            model["name"]
            for model in (data.get("models", []) if isinstance(data, dict) else [])
            if "embed" not in model["name"].lower() and "bge" not in model["name"].lower()
        ]
    except Exception as exc:
        log.warning("Ollama discovery at localhost:11434 failed: %s", exc)
    _cache_put(cache_key, names)
    return list(names)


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
    names = _ollama_models(refresh=refresh)
    name = names[0] if names else None
    _cache_put("default_model", name)
    return name


def _load_model_config() -> dict:
    """Operator model config. Malformed/missing tolerates to {} — but loudly."""
    try:
        with open(config_path("models.json"), encoding="utf-8") as source:
            data = json.load(source)
        return data if isinstance(data, dict) else {}
    except FileNotFoundError:
        return {}
    except (ValueError, OSError) as exc:
        log.warning("config/models.json unreadable (%s); treating as empty", exc)
        return {}


def _resolve(role: str, panel: Optional[str] = None) -> Tuple[Optional[str], str]:
    """(model, tier) by the precedence in the module docstring."""
    cfg = _load_model_config()
    panels = cfg.get("panels")
    if not isinstance(panels, dict):
        panels = {}
    if panel:
        saved = panels.get(panel)
        if isinstance(saved, str) and saved.strip():
            return saved.strip(), "panel"
    role_env = os.getenv("LIBRARY_" + role.upper() + "_MODEL", "").strip()
    if role_env:
        return role_env, "role_env"
    explicit = os.getenv("LIBRARY_LIBRARIAN_MODEL") or os.environ.get(_COMPAT_MODEL_ENV, "").strip()
    if explicit:
        return explicit, "librarian_env"
    roles = cfg.get("roles")
    if not isinstance(roles, dict):
        roles = {}
    name = roles.get(role)
    if not name and role != "universal":
        name = roles.get("universal")
    if isinstance(name, str) and name.strip():
        return name.strip(), "config"
    return None, "provider_default"


# Model ids owned by an external lane (Google generateContent / OpenRouter).
# These are never served by the local OpenAI-compatible provider, so the
# config-tier availability check must not reject them.
EXTERNAL_PREFIXES = ("gemini-", "gemma-", "nvidia/")


def resolve_model(role: str, panel: Optional[str] = None,
                  refresh: bool = False) -> Optional[str]:
    """THE model resolver. See module docstring for precedence/tiers."""
    name, tier = _resolve(role, panel)
    if compatible_base_url():
        if tier == "config" and name:
            if name.startswith(EXTERNAL_PREFIXES):
                return name  # external lane: routed by the completion path itself
            available = _compatible_model_ids(refresh=refresh)
            if available and name not in available:
                log.warning(
                    "configured model %r for role %r is not served by %s "
                    "(available: %s); falling back to %r",
                    name, role, compatible_base_url(), ", ".join(available), available[0])
                return available[0]
            if available:
                return name
            return name  # provider unreachable: honour config, completion will fail loudly
        if name:
            return name
        return default_model(refresh=refresh)
    return name or default_model(refresh=refresh)


def role_model(role: str) -> Optional[str]:
    """Back-compat wrapper: the model for a role, matched to the provider."""
    return resolve_model(role)


def list_models() -> List[str]:
    """List available models from the active provider."""
    if compatible_base_url():
        return _compatible_model_ids(refresh=True)
    return _ollama_models(refresh=True)
