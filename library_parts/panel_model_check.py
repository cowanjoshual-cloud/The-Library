"""R2 — the Librarian model-check panel (Josh, 2026-12-17).

A panel that activates on a library error or once daily, re-checks which
models are actually available (local, Google free tier, OpenRouter/Nvidia
rotation), and assigns them per role. The catalog audit (``Catalog.audit`` ->
``assignments.assign``) is the existing mechanism; this panel is its visible
surface: Josh can open it to see the live inventory and the current per-role
assignments, and force a re-check on demand.

Actions:
- status   live catalog snapshot: models, per-role assignments, rotation state,
           next-check timing, last reason, errors. Fast, never triggers a probe.
- check    force a fresh audit now (probes providers, measures candidates,
           reassigns). Slower — runs on the worker, not here.
- floor    the standing routing floor (DEFAULTS) the resolver falls back to.
"""
from typing import Any, Dict, Optional

from library_parts.panel_base import BasePanel


class ModelCheckPanel(BasePanel):
    def __init__(self, memory=None, gateway=None):
        super().__init__(
            panel_id="model_check",
            name="Model Check Panel",
            description="Re-checks which models are actually available (local, Google "
                        "free tier, OpenRouter/Nvidia rotation) and assigns them per "
                        "role. Fires on a library error or once daily; this panel is "
                        "its visible surface — read the live inventory and force a "
                        "re-check on demand.",
            capabilities=["model_check_status", "model_check_run", "model_floor"],
        )
        self.memory = memory
        self.gateway = gateway

    # The Desk attaches the catalog to lib.catalog once it is built
    # (queue.Desk.__init__ does `lib.catalog = Catalog(lib)`), so the panel
    # reads it lazily rather than holding a reference.
    def _catalog(self):
        cat = getattr(self.lib, "catalog", None)
        if cat is None:
            # Fall back to a freshly built catalog from memory storage dir.
            from library_runtime.catalog import Catalog
            cat = Catalog(self.lib)
        return cat

    def execute(self, input_data: Dict[str, Any], context: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        action = str(input_data.get("action", "status")).strip().lower()

        if action == "status":
            return self._ok("status", self._snapshot())

        if action == "floor":
            from library_runtime.assignments import DEFAULTS
            return self._ok("floor", {"floor": DEFAULTS,
                                      "note": "Roles null fall through to the provider "
                                              "default (local follow-loaded model)."})

        if action == "check":
            # Prefer the async path: queue the audit on the Desk worker so the
            # event loop is never blocked by a multi-second provider probe. The
            # worker runs it between jobs (audits.wanted sees refresh_requested).
            desk = getattr(self.lib, "desk", None)
            if desk is not None and hasattr(desk, "refresh_requested"):
                from library_runtime import audits
                audits.refresh(desk)
                return self._ok("check", {
                    "queued": True,
                    "note": "Audit queued — the Librarian re-checks providers "
                            "between jobs. Use action=status to read the result.",
                })
            # Standalone fallback (no Desk): run the audit synchronously.
            cat = self._catalog()
            return self._ok("check", cat.audit(interrupted=lambda: False))

        return self._err(action, "Unknown action. Actions: status, check, floor.")

    def _snapshot(self) -> Dict[str, Any]:
        cat = self._catalog()
        snap = cat.snapshot()
        import time
        now = int(time.time())
        checked = snap.get("checked", 0)
        next_at = snap.get("next", 0)
        return {
            "assignments": snap.get("assignments", {}),
            "rotation": snap.get("rotation", {}),
            "models": {tok: {"provider": r.get("provider"), "model": r.get("model"),
                             "state": r.get("state"), "tested": r.get("tested"),
                             "passes": r.get("passes", []), "remaining": r.get("remaining"),
                             "error": r.get("error", ""), "rotating": r.get("rotating")}
                       for tok, r in snap.get("models", {}).items()},
            "reason": snap.get("reason", ""),
            "errors": snap.get("errors", {}),
            "checked": checked,
            "checked_age_s": (now - checked) if checked else None,
            "next_check_in_s": max(0, next_at - now) if next_at else None,
            "daily_due": bool(now - checked >= 86400),
        }

    def _ok(self, action: str, data: Dict[str, Any]) -> Dict[str, Any]:
        return {"status": "success", "action": action, "result": data}

    def _err(self, action: str, message: str, extra: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        out = {"status": "error", "action": action, "error": message}
        if extra:
            out.update(extra)
        return out
