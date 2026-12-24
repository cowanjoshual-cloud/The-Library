from typing import Any, Dict, Optional

import json


from library_runtime.gateway import ToolGateway
from library_runtime.model_registry import ModelRegistry

from .panel_base import BasePanel

class ComputerUsePanel(BasePanel):
    """
    Computer Use Panel:
    Provides system inspection, process monitoring, resource diagnostics, and desktop environment control.
    Can be used by The Library as a computer-use tool, or directly by the user from the UI.
    """
    def __init__(self, registry: ModelRegistry, gateway: ToolGateway):
        super().__init__(
            panel_id="computer_use",
            name="Computer Use & System Diagnostics Panel",
            description="System inspection, process management, resource diagnostics, and computer control.",
            capabilities=["system_info", "process_list", "process_kill", "screen_info", "terminal_execute"]
        )
        self.registry = registry
        self.gateway = gateway

    def execute(self, input_data: Dict[str, Any], context: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        action = input_data.get("action") or "system_info"
        if action in ["info", "system_info", "status"]:
            res = self.gateway.execute("computer_use", "system_info", {})
            mem = res.get("memory", {})
            disk = res.get("disk", {})
            res["result"] = (
                f"OS: {res.get('os')} ({res.get('machine')}) | CPU cores: {res.get('cpu_count')} | "
                f"RAM: {mem.get('used_mb', 0):.0f}/{mem.get('total_mb', 0):.0f} MB ({mem.get('percent_used', 0)}%) | "
                f"Disk: {disk.get('free_gb', 0)} GB free ({disk.get('percent_used', 0)}% used)"
            )
            functioning = f"Computer Use Panel inspected system hardware: OS={res.get('os')}, CPU cores={res.get('cpu_count')}."
            return {"origin": "computer_use", "status": "success", "data": res, "functioning": functioning}
        elif action in ["ps", "process_list", "processes"]:
            limit = input_data.get("limit", 20)
            res = self.gateway.execute("computer_use", "process_list", {"limit": limit})
            procs = res.get("processes", [])
            res["result"] = "\n".join(
                f"PID {p['pid']} ({p['user']}): {p['command']} [CPU {p['cpu_percent']}%, MEM {p['mem_percent']}%]"
                for p in procs[:15]
            ) or "No processes reported."
            functioning = f"Computer Use Panel inspected {res.get('count', 0)} active processes."
            return {"origin": "computer_use", "status": "success", "data": res, "functioning": functioning}
        elif action in ["kill", "process_kill"]:
            pid = input_data.get("pid")
            res = self.gateway.execute("computer_use", "process_kill", {"pid": pid})
            res["result"] = res.get("error") or f"Sent {res.get('signal')} to PID {pid}."
            functioning = f"Computer Use Panel sent kill signal to PID {pid}: {res.get('status')}."
            return {"origin": "computer_use", "status": "success" if res.get("status") == "success" else "error", "data": res, "functioning": functioning}
        elif action in ["screen", "display", "screen_info"]:
            res = self.gateway.execute("computer_use", "screen_info", {})
            res["result"] = f"Display: {res.get('display')}, Wayland: {res.get('wayland')}, Resolution: {res.get('resolution', 'headless')}"
            functioning = f"Computer Use Panel checked display environment: {res.get('resolution', 'headless')}."
            return {"origin": "computer_use", "status": "success", "data": res, "functioning": functioning}
        elif action in ["run", "command", "terminal_execute"]:
            cmd = input_data.get("command") or input_data.get("cmd") or ""
            res = self.gateway.execute("computer_use", "terminal_execute", {"command": cmd})
            res["result"] = res.get("stdout") or res.get("stderr") or res.get("error") or "Command completed."
            functioning = f"Computer Use Panel executed command '{cmd[:60]}' (exit: {res.get('exit_code')})."
            return {"origin": "computer_use", "status": res.get("status", "success"), "data": res, "functioning": functioning}
        else:
            res = self.gateway.execute("computer_use", "system_info", {})
            res["result"] = json.dumps(res, indent=2)
            return {"origin": "computer_use", "status": "success", "data": res, "functioning": "Computer Use default system check."}
