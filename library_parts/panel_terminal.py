from typing import Any, Dict, Optional
import os


from library_runtime.gateway import ToolGateway
from library_runtime.model_registry import ModelRegistry

from .panel_base import BasePanel

class TerminalPanel(BasePanel):
    """
    Terminal Panel:
    Executes arbitrary shell commands in the project workspace and returns stdout/stderr.
    """
    def __init__(self, registry: ModelRegistry, gateway: ToolGateway):
        super().__init__(
            panel_id="terminal",
            name="Terminal Access Panel",
            description="Runs shell commands in the workspace and returns their output.",
            capabilities=["terminal_execute", "shell", "command"]
        )
        self.registry = registry
        self.gateway = gateway

    def execute(self, input_data: Dict[str, Any], context: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        import subprocess
        from library_runtime.safe_command import run_command, clamp_timeout
        command = input_data.get("command") or input_data.get("cmd") or input_data.get("query") or ""
        timeout = clamp_timeout(input_data.get("timeout", 30))
        cwd = input_data.get("cwd") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        try:
            proc = run_command(command, timeout=timeout, cwd=cwd)
            stdout = proc.stdout
            stderr = proc.stderr
            exit_code = proc.returncode
        except subprocess.TimeoutExpired:
            return {"origin": "terminal", "status": "error", "data": {"error": "timeout"}, "functioning": "Terminal command timed out."}
        except Exception as e:
            return {"origin": "terminal", "status": "error", "data": {"error": str(e)}, "functioning": f"Terminal error: {e}"}

        output_text = stdout if stdout else (stderr if stderr else "Command completed with no output.")
        functioning = f"Terminal executed: {command[:80]}. Exit code: {exit_code}."
        return {
            "origin": "terminal",
            "status": "success" if exit_code == 0 else "error",
            "data": {
                "command": command,
                "stdout": stdout,
                "stderr": stderr,
                "exit_code": exit_code,
                "result": output_text
            },
            "functioning": functioning
        }
