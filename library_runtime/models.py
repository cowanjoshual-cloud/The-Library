"""One stateless request per turn. Provider discovery is separate from role selection."""
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def provider():
    descriptor = os.getenv("LIBRARY_PROVIDER_FILE")
    if descriptor:
        data = json.loads(Path(descriptor).expanduser().read_text())
        return data["base_url"].rstrip("/"), data.get("api_key")
    base = os.getenv("LIBRARY_OPENAI_COMPATIBLE_BASE_URL", "").strip().rstrip("/")
    key = os.getenv("LIBRARY_OPENAI_COMPATIBLE_API_KEY", "").strip() or None
    if not base:
        # Onboarding fallback: honour the endpoint a visitor saved through the
        # setup portal (providers.json custom_model_url + custom_token). Without
        # this, a first-time user who completes onboarding with a custom URL is
        # still told "no model provider configured" — the portal is a dead end.
        try:
            from . import setup as _setup
            data = _setup.load()
            base = str(data.get("custom_model_url") or "").strip().rstrip("/")
            if base:
                key = (str((data.get("provider_keys") or {}).get("custom_token") or "").strip()
                       or key)
        except Exception:
            pass
    return (base or None), key


def assigned(role):
    """The model for a role — delegates to the single resolver in
    model_defaults (panel/role env/librarian env/config/provider).
    Jarvis stays on the Google Live model (free tier by default); it is not
    role-configurable through model_defaults."""
    if role == "jarvis":
        from .google_live import jarvis_model
        return jarvis_model()
    from library_runtime.model_defaults import resolve_model
    return resolve_model(role)


def _parse_decision(answer, structured):
    if not structured:
        return answer.strip()
    obj = json.loads(answer[answer.find("{"):answer.rfind("}") + 1])
    if not isinstance(obj, dict):
        raise ValueError("Expected a decision object")
    return obj


def ask(lib, model, prompt, limit=500, structured=True):
    result = lib.gateway.execute("library_core", "ai_completion", {
        "prompt": prompt, "model": model, "num_predict": limit, "json": structured})
    if result.get("error"):
        raise RuntimeError(result["error"])
    answer = result.get("response", "")
    if not answer or not answer.strip():
        raise ValueError("The model returned an empty response")
    if not structured:
        return answer.strip()
    return _parse_decision(answer, structured)


class BrainChainExhausted(RuntimeError):
    """Every brain hop failed. .attempts lists them in chain order."""

    def __init__(self, attempts):
        self.attempts = attempts
        summary = "; ".join(a["hop"] + ": " + a["error"] for a in attempts)
        super().__init__("Brain chain exhausted (" + summary[:400] + ")")


def _eligible_rows(lib):
    """Catalog-tested provider models, best first (the Model Desk shortlist
    order). Empty when no catalog is attached or nothing passed testing."""
    from .assignments import eligible
    try:
        snap = lib.catalog.snapshot()
    except Exception:
        return []
    rows = [row for row in snap.get("models", {}).values() if eligible(row)]
    rows.sort(key=lambda r: (-len(r.get("passes", [])), r.get("ms", 0)))
    return rows[:3]


def brain_chain(lib, chief):
    """Ordered hops for the Librarian's own voice (router-owned, Operator +
    Mercury, 2026-12-17): the chief model, then the operator-set
    LIBRARY_BRAIN_FAILOVER alternates. Catalog-tested providers and mesh
    peers were self-evacuation surfaces — the Librarian could evacuate
    itself to anything in its own catalog or on the mesh. The chain is now
    a hardcoded list; auto-evict on the local lane is owned by the Desk
    (bounded wait on a transient reload, then dispatch into this chain).
    Every hop is explicit and recorded; nothing swaps silently."""
    chain, seen = [], set()

    def add(hop):
        label = hop[1].get("model") if hop[0] == "provider" else hop[1]
        if label and label not in seen:
            seen.add(label)
            chain.append(hop)

    add(("gateway", chief))
    for name in os.getenv("LIBRARY_BRAIN_FAILOVER", "").split(","):
        if name.strip():
            add(("gateway", name.strip()))
    return chain


def ask_brain(lib, model, prompt, limit=500, structured=True):
    """ask() with the never-hard-fail chain. A successful failover carries
    _failover (when structured) so the folio records which hop answered.
    Provider hops may send host paths to external free models — the chain
    is Operator's design rule; panel work keeps its public_task discipline."""
    from .provider_http import generate
    from .mesh import delegate
    from library_runtime.gateway import ledger_record
    attempts = []
    for kind, target in brain_chain(lib, model):
        label = target.get("model") if kind == "provider" else target
        try:
            if kind == "gateway":
                out = ask(lib, target, prompt, limit, structured)
            elif kind == "provider":
                ledger_record("librarian_brain", {"prompt": prompt, "model": label,
                                                  "num_predict": limit})
                answer = generate(target, prompt, {}, length=max(900, limit * 2))
                out = _parse_decision(answer, structured)
            else:
                brief = prompt + ("\n\nReply with only the JSON decision described above."
                                  if structured else "")
                ledger_record("librarian_brain", {"prompt": brief, "model": label,
                                                  "num_predict": limit})
                res = delegate(target, brief, timeout=90)
                if res.get("error"):
                    raise RuntimeError(str(res["error"]))
                out = _parse_decision(str(res.get("result", "")), structured)
            if attempts and structured and isinstance(out, dict):
                out = dict(out, _failover=[{"hop": a["hop"], "error": a["error"]}
                                           for a in attempts])
            return out
        except Exception as exc:
            attempts.append({"hop": kind + ":" + str(label), "error": str(exc)[:200]})
    raise BrainChainExhausted(attempts)
