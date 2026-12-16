from .panel_base import BasePanel

class RouterPanel(BasePanel):
    """
    Router Panel:
    Exposes the Autonomous Router's registered panels and last routing decisions.
    """
    def __init__(self, registry, gateway):
        super().__init__(
            panel_id="router",
            name="Autonomous Router Panel",
            description="Displays the router's panel registry and routing visibility.",
            capabilities=["routing", "orchestration"]
        )
        self.registry = registry
        self.gateway = gateway

    def execute(self, input_data, context=None):
        panels = self.registry.list_panels() if hasattr(self.registry, "list_panels") else []
        trace = getattr(self.registry, "routing_trace", []) or []
        return {
            "origin": "router",
            "status": "success",
            "data": {"panels": panels, "routing_trace": trace[-20:], "result": "Router is active. Routing trace attached."},
            "functioning": f"Router panel listed {len(panels)} registered panels; {len(trace)} routing decisions recorded."
        }
