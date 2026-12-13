"""Fetch operator-configured provider catalogs without exposing their credentials."""

import json
import os
import re
import subprocess
from http.client import HTTPException
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

CAPABILITIES = {"text", "vision", "research", "reasoning"}
MAX_MODELS = 200
IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_./:@+ -]{0,159}")


def identifier(value):
    return isinstance(value, str) and IDENTIFIER.fullmatch(value) is not None


def normalize_models(models):
    entries = {}
    for item in models[:MAX_MODELS] if isinstance(models, list) else []:
        if not isinstance(item, dict):
            continue
        provider, model = item.get("provider"), item.get("model")
        if not identifier(provider) or not identifier(model):
            continue
        price = item.get("price")
        capabilities = item.get("capabilities")
        entries[provider, model] = {
            "provider": provider, "model": model,
            "price": price if price in ("free", "local", "paid") else "unknown",
            "capabilities": sorted({
                capability for capability in capabilities if isinstance(capability, str) and capability in CAPABILITIES
            }) if isinstance(capabilities, list) else [],
        }
    return list(entries.values())


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def source_models(source):
    provider = source.get("provider")
    url = source.get("url", "")
    if not identifier(provider) or not isinstance(url, str):
        return []
    parsed = urlsplit(url)
    local = source.get("kind") == "local"
    if parsed.username or parsed.password or parsed.fragment or not (
        parsed.scheme == "https" or (
            local and parsed.scheme == "http" and parsed.hostname in {"localhost", "127.0.0.1", "::1"}
        )
    ):
        return []
    headers = {}
    token_env = source.get("token_env")
    if not local and not isinstance(token_env, str):
        return []
    if token_env:
        token = os.environ.get(token_env)
        if not token:
            return []
        headers["x-goog-api-key" if source.get("kind") == "gemini" else "Authorization"] = (
            token if source.get("kind") == "gemini" else f"Bearer {token}"
        )
    with build_opener(NoRedirect()).open(Request(url, headers=headers), timeout=5) as response:
        content = response.read(4_000_001)
    if len(content) > 4_000_000:
        return []
    payload = json.loads(content)
    result = []
    gemini = source.get("kind") == "gemini"
    for item in payload.get("models" if gemini else "data", []):
        if not isinstance(item, dict):
            continue
        if gemini and "generateContent" not in item.get("supportedGenerationMethods", []):
            continue
        model = item.get("name" if gemini else "id", "")
        if not identifier(model):
            continue
        if gemini:
            model = model.removeprefix("models/")
        pricing = item.get("pricing")
        price = "local" if local else "unknown"
        if isinstance(pricing, dict):
            try:
                costs = [float(pricing[key]) for key in ("prompt", "completion")]
                price = "free" if costs == [0, 0] else "paid" if any(cost > 0 for cost in costs) else "unknown"
            except (TypeError, ValueError, KeyError):
                pass
        architecture = item.get("architecture") or {}
        modalities = architecture.get("input_modalities", []) if isinstance(architecture, dict) else []
        parameters = item.get("supported_parameters") or []
        capabilities = ["text"]
        if "image" in modalities or source.get("vision") is True:
            capabilities.append("vision")
        if "reasoning" in parameters:
            capabilities.append("reasoning")
        if source.get("research") is True and ("tools" in parameters or source.get("tools") is True):
            capabilities.append("research")
        result.append({"provider": provider, "model": model, "price": price, "capabilities": capabilities})
    return result


def hermes_defaults(executable):
    """Read the current Hermes model configuration through its redacted CLI."""
    try:
        output = subprocess.run([executable, "config", "get", "model", "--json"],
                                capture_output=True, check=True, timeout=8)
        value = json.loads(output.stdout)
        return value if isinstance(value, dict) else {"default": value}
    except (OSError, subprocess.SubprocessError, ValueError):
        return {}


def read_catalog(path, defaults=None):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    sources = data.get("sources") if isinstance(data, dict) else []
    sources = sources[:8] if isinstance(sources, list) else []
    defaults = defaults or {}
    base_url = defaults.get("base_url")
    if isinstance(base_url, str):
        try:
            parsed = urlsplit(base_url)
        except ValueError:
            parsed = urlsplit('')
        if parsed.hostname in {"localhost", "127.0.0.1", "::1"} and not parsed.query:
            sources.append({"provider": defaults.get("provider"), "kind": "local",
                            "url": base_url.rstrip("/") + "/models"})
    models = []
    for source in sources:
        try:
            models.extend(source_models(source))
        except (AttributeError, HTTPException, OSError, TypeError, ValueError):
            continue
    # Prefer free and local entries when a provider lists hundreds of paid variants.
    models.sort(key=lambda model: model["price"] not in {"free", "local"})
    return normalize_models(models)


def resolve_image(root, filename):
    if not isinstance(filename, str) or not filename or root is None or Path(filename).is_absolute():
        return None
    try:
        folder = root.resolve(strict=True)
        image = (folder / filename).resolve(strict=True)
        if image.is_relative_to(folder) and image.is_file() and image.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}:
            return image
    except (OSError, ValueError, RuntimeError):
        pass
    return None
