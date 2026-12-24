from library_runtime.model_defaults import role_model
from typing import Any, Dict, List, Optional
# Transport hook: test_stateless_router monkeypatches
# router_dynamic.urllib.request.urlopen — deliberate seam, not dead.
import urllib.request  # noqa: F401
from library_runtime.gateway import ToolGateway
from library_runtime.panels import PanelRegistry
from library_runtime.memory import LibraryEntry

from library_parts.routing_loop import RoutingLoop
from library_parts.routing_model import RoutingModel
from library_parts.routing_rules import RoutingRules
from library_parts.routing_payload import RoutingPayload
from library_parts.synthesis import Synthesis
from library_parts.orchestrator import Orchestrator

class DynamicRouter(RoutingLoop, RoutingModel, RoutingRules, RoutingPayload, Synthesis, Orchestrator):
    """
    Autonomous Decision & Reflection Router for The Library.
    Instead of hardcoded rules or dumping all tools into one LLM,
    the router acts as an autonomous coordinator:
    - Inspects the current state of the LibraryEntry
    - Reflects on the output of previous steps
    - Selects the next panel and prepares its input payload
    - Logs every single reflection and routing decision into the human-readable Markdown folio.
    """
    def __init__(
        self,
        gateway: ToolGateway,
        registry: Optional[PanelRegistry] = None,
        model_name: Optional[str] = None
    ):
        from library_runtime.model_registry import ModelRegistry
        self.model_registry = ModelRegistry()
        self.gateway = gateway
        self.registry = registry or PanelRegistry(self.model_registry, self.gateway)
        # Router model is role-driven (config/models.json "roles"). Defaults to the
        # fast 'router' role (lfm3) so routing never waits on a heavy model.
        self.model_name = model_name or role_model("router")
        from library_runtime.local_config import config_path
        self.rules_path = config_path("routing_rules.json")
        self.routing_rules = self._load_routing_rules()

    def _load_routing_rules(self):
        import json as _json, os as _os
        try:
            if _os.path.exists(self.rules_path):
                with open(self.rules_path) as f:
                    raw = _json.load(f)
                if isinstance(raw, dict) and isinstance(raw.get("rules"), dict):
                    return raw["rules"]
                return raw if isinstance(raw, dict) else {}
        except Exception:
            pass
        return {}

    def reload_routing_rules(self):
        self.routing_rules = self._load_routing_rules()
        return self.routing_rules


    def _infer_tags(self, prompt: str) -> List[str]:
        tags = []
        p = prompt.lower()
        if "bitcoin" in p or "btc" in p or "crypto" in p:
            tags.extend(["crypto", "bitcoin", "pricing"])
        if "research" in p or "search" in p:
            tags.append("web-search")
        if "optimize" in p:
            tags.append("optimization")
        if not tags:
            tags.append("general")
        return tags

    def route(self, intent_description: str) -> Dict[str, Any]:
        """Legacy compatibility method."""
        entry = LibraryEntry(
            entry_id="legacy_run",
            user_prompt=intent_description,
            session_name="LegacySession"
        )
        res = self.coordinate_entry(entry)
        return {
            "status": "success",
            "results": {"data": res["final_answer"]},
            "summary": f"Completed via AutonomousRouter with {res['steps_count']} steps."
        }
