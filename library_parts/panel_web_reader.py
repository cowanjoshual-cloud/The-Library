from typing import Any, Dict, Optional


from library_runtime.gateway import ToolGateway
from library_runtime.model_registry import ModelRegistry

from .panel_base import BasePanel

class WebReaderPanel(BasePanel):
    """
    Web Reader Panel:
    Performs deep web reading by fetching URL content and extracting clean readable markdown/text.
    """
    def __init__(self, registry: ModelRegistry, gateway: ToolGateway):
        super().__init__(
            panel_id="web_reader",
            name="Web Page Deep Reader Panel",
            description="Fetches full web pages from URLs, stripping boilerplate HTML and returning clean readable text.",
            capabilities=["web_fetch_page"]
        )
        self.registry = registry
        self.gateway = gateway

    def execute(self, input_data: Dict[str, Any], context: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        url = input_data.get("url", "")
        res = self.gateway.execute("web_reader", "web_fetch_page", {"url": url})

        title = res.get("title", url)
        content = res.get("content", "")
        functioning = f"Web Reader fetched URL '{url}'. Extracted page title '{title}' with {res.get('length', 0)} chars."

        return {
            "origin": "web_reader",
            "status": "success" if "error" not in res else "error",
            "data": {
                "url": url,
                "title": title,
                "result": content[:1200],
                "raw": res
            },
            "functioning": functioning
        }
