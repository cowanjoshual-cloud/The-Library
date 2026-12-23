"""Follow Studio across worker restarts. Never start a model, change quant, or reconfigure Studio.

Follow-loaded (Operator, 2026-12-15): the Librarian points at local model studio
regardless of which model is loaded there. Studio itself ignores unknown
model names and serves the loaded model, so readiness is simply "Studio
has a model loaded" — no pinned LIBRARY_LIBRARIAN_MODEL / LIBRARY_QUANT
to match, and swapping the loaded model in Studio needs no Library change.
"""
import json
import os
from urllib.request import urlopen


def ready():
    if os.getenv("LIBRARY_LOCAL_STUDIO") != "1":
        return True, "Configured provider"
    # Env reads stay inside the guarded block: a missing variable must
    # report "waiting", never raise and kill the Desk worker thread.
    base = (os.getenv("LIBRARY_OPENAI_COMPATIBLE_BASE_URL") or "").rstrip("/").removesuffix("/v1")
    if not base:
        return False, "Waiting for local studio configuration (LIBRARY_OPENAI_COMPATIBLE_BASE_URL)"
    try:
        with urlopen(base + "/api/inference/status", timeout=2) as response:
            snapshot = json.load(response)
        loaded = (snapshot.get("loaded") or snapshot.get("serving")
                  or ([snapshot["active_model"]] if snapshot.get("active_model") else []))
        if snapshot.get("is_diffusion"):
            # An image/video generation model is loaded: Studio would serve
            # IT on chat completions (it ignores the requested model name),
            # so the Librarian waits — paused, not failed — until a chat
            # model is loaded again. (Broker media leases pause the queue
            # earlier; this covers a model loaded directly in Studio.)
            return False, f"Waiting for a chat model in local_studio (generation model loaded: {loaded[0] if loaded else '?'})"
        if not loaded:
            return False, "Waiting for local_studio to load a model"
        return True, f"local_studio · {loaded[0]} · {snapshot.get('gguf_variant', '')}"
    except (OSError, TypeError, ValueError) as exc:
        return False, f"Waiting for local_studio · {type(exc).__name__}"
