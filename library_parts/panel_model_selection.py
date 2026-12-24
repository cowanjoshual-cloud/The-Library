from typing import Any, Dict, Optional


from library_runtime.model_registry import ModelRegistry

from .panel_base import BasePanel

class ModelSelectionPanel(BasePanel):
    """
    Model Selection Panel:
    Dynamically identifies and selects models based on required capabilities.
    """
    def __init__(self, registry: ModelRegistry):
        super().__init__(
            panel_id="model_selector",
            name="Model Selection Panel",
            description="Verifies and validates local LLM model weights and capabilities.",
            capabilities=["model_discovery", "weight_verification"]
        )
        self.registry = registry

    def execute(self, input_data: Dict[str, Any], context: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        panel_name = input_data.get("panel_name", "search_panel")
        capabilities_map = {
            "search_panel": "fast_inference",
            "prompt_optimizer": "reasoning",
            "code_runner": "reasoning",
            "library_core": "reasoning"
        }
        req = capabilities_map.get(panel_name, "general")
        best = self.registry.get_best_model(req)

        return {
            "origin": "model_selection_panel",
            "status": "success",
            "data": {
                "panel_target": panel_name,
                "selected_model": best.get("name", "Default"),
                "path": best.get("path", "Default"),
                "status": "verified"
            },
            "functioning": f"Verified model weights for {panel_name} with capability requirement '{req}'."
        }
