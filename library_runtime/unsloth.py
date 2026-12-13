"""Follow Studio across worker restarts. Never start a model, change quant, or reconfigure Studio."""
import json
import os
from urllib.request import urlopen


def ready():
    if os.getenv("LIBRARY_UNSLOTH") != "1":
        return True, "Configured provider"
    # Env reads stay inside the guarded block: a missing variable must
    # report "waiting", never raise and kill the Desk worker thread.
    base = (os.getenv("LIBRARY_OPENAI_COMPATIBLE_BASE_URL") or "").rstrip("/").removesuffix("/v1")
    model = os.getenv("LIBRARY_LIBRARIAN_MODEL") or ""
    quant = os.getenv("LIBRARY_QUANT")
    if not base or not model:
        return False, "Waiting for Unsloth configuration (LIBRARY_OPENAI_COMPATIBLE_BASE_URL / LIBRARY_LIBRARIAN_MODEL)"
    try:
        with urlopen(base + "/api/inference/status", timeout=2) as response:
            snapshot = json.load(response)
        if model not in (snapshot.get("loaded") or []):
            return False, "Waiting for Unsloth to load " + model
        if quant and snapshot.get("gguf_variant") != quant:
            return False, "Waiting for Unsloth " + quant
        return True, f"Unsloth · {model} · {snapshot.get('gguf_variant', '')}"
    except (OSError, TypeError, ValueError) as exc:
        return False, f"Waiting for Unsloth · {type(exc).__name__}"
