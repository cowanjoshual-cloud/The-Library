from typing import Any, Dict, List, Optional, Callable


from .panel_base import BasePanel

class CustomPanel(BasePanel):
    """
    Custom Panel:
    Enables adding and modifying arbitrary panels dynamically from within the agent program.
    """
    def __init__(
        self,
        panel_id: str,
        name: str,
        description: str,
        capabilities: Optional[List[str]] = None,
        handler: Optional[Callable[[Dict[str, Any], Optional[Dict[str, Any]]], Dict[str, Any]]] = None
    ):
        super().__init__(panel_id, name, description, capabilities)
        self.handler = handler

    def execute(self, input_data: Dict[str, Any], context: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        if self.handler:
            return self.handler(input_data, context)
        return {
            "origin": self.id,
            "status": "success",
            "data": input_data,
            "functioning": f"Custom panel '{self.name}' executed default passthrough."
        }
