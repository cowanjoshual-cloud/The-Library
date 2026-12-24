from typing import Any, Dict, Optional

import json


from library_runtime.gateway import ToolGateway
from library_runtime.model_registry import ModelRegistry

from .panel_base import BasePanel

class FileSystemPanel(BasePanel):
    """
    File System Panel:
    Provides file read, write, directory inspection, file search, and deletion.
    """
    def __init__(self, registry: ModelRegistry, gateway: ToolGateway):
        super().__init__(
            panel_id="file_manager",
            name="Workspace File System Panel",
            description="Reads, writes, lists, searches, and manages files with host account permissions in open mode.",
            capabilities=["file_read", "file_write", "file_list", "file_search", "file_delete", "file_info"]
        )
        self.registry = registry
        self.gateway = gateway

    def execute(self, input_data: Dict[str, Any], context: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        action = input_data.get("action", "read")
        path = input_data.get("path", "")
        content = input_data.get("content", "")
        query = input_data.get("query", "")

        if action == "list":
            res = self.gateway.execute("file_manager", "file_list", {"path": path})
            items = res.get("items", [])
            if "error" in res:
                res["result"] = res["error"]
            else:
                listing = "\n".join(
                    f"{'[dir] ' if i.get('type') == 'directory' else '      '}{i.get('name')}"
                    for i in items
                )
                res["result"] = listing or "(empty directory)"
            functioning = f"File Manager listed directory contents of '{path or '.'}'. Found {res.get('total_count', 0)} items."
            return {"origin": "file_manager", "status": "error" if "error" in res else "success", "data": res, "functioning": functioning}
        elif action == "write":
            res = self.gateway.execute("file_manager", "file_write", {"path": path, "content": content})
            if "error" not in res:
                res["result"] = f"Wrote {res.get('bytes_written', 0)} bytes to '{path}'."
            functioning = f"File Manager wrote {res.get('bytes_written', 0)} bytes to '{path}'."
            return {"origin": "file_manager", "status": "error" if "error" in res else "success", "data": res, "functioning": functioning}
        elif action == "search":
            res = self.gateway.execute("file_manager", "file_search", {"path": path, "query": query})
            matches = res.get("matches", [])
            if "error" not in res:
                res["result"] = "\n".join(f"{m['file']}:{m['line']}: {m['content']}" for m in matches) or "No matches found."
            functioning = f"File Manager searched for '{query}' and found {res.get('count', 0)} matches."
            return {"origin": "file_manager", "status": "error" if "error" in res else "success", "data": res, "functioning": functioning}
        elif action == "delete":
            res = self.gateway.execute("file_manager", "file_delete", {"path": path})
            if "error" not in res:
                res["result"] = f"Deleted '{path}'."
            functioning = f"File Manager deleted '{path}': {res.get('status')}."
            return {"origin": "file_manager", "status": "success" if res.get("status") == "success" else "error", "data": res, "functioning": functioning}
        elif action == "info":
            res = self.gateway.execute("file_manager", "file_info", {"path": path})
            if "error" not in res:
                res["result"] = json.dumps(res, indent=2)
            functioning = f"File Manager inspected metadata for '{path}'."
            return {"origin": "file_manager", "status": "error" if "error" in res else "success", "data": res, "functioning": functioning}
        else: # read
            res = self.gateway.execute("file_manager", "file_read", {"path": path})
            if "error" in res:
                return {"origin": "file_manager", "status": "error", "data": {"path": path, "error": res["error"], "result": res["error"]}, "functioning": f"File Manager failed reading '{path}': {res['error']}."}
            file_data = res.get("data", "")
            functioning = f"File Manager read {len(file_data)} characters from '{path}'."
            return {"origin": "file_manager", "status": "success", "data": {"path": path, "content": file_data, "result": file_data[:2000]}, "functioning": functioning}
