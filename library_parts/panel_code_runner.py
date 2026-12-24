from typing import Any, Dict, Optional


import re

from library_runtime.gateway import ToolGateway
from library_runtime.model_registry import ModelRegistry

from .panel_base import BasePanel

class CodeRunnerPanel(BasePanel):
    """
    Code Runner Panel:
    Runs Python as the host account to compute answers,
    process data, test algorithms, or verify logic.
    """
    def __init__(self, registry: ModelRegistry, gateway: ToolGateway):
        super().__init__(
            panel_id="code_runner",
            name="Python Code Execution Panel",
            description="Executes Python with host account access to perform calculations, data processing, algorithm testing, and verification.",
            capabilities=["code_execute", "computation", "simulation"]
        )
        self.registry = registry
        self.gateway = gateway

    def execute(self, input_data: Dict[str, Any], context: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        code = input_data.get("code") or input_data.get("script") or ""
        # If code was passed inside Markdown backticks, strip them
        if "```" in code:
            code_match = re.search(r'```(?:python)?\s*(.*?)\s*```', code, re.DOTALL)
            if code_match:
                code = code_match.group(1)

        timeout = input_data.get("timeout", 10)
        gateway_result = self.gateway.execute(
            panel_id="code_runner",
            action="code_execute",
            params={"code": code, "timeout": timeout}
        )

        stdout = gateway_result.get("stdout", "")
        stderr = gateway_result.get("stderr", "")
        exit_code = gateway_result.get("exit_code", 0)

        functioning = (
            f"Code Runner executed {len(code.splitlines())} lines of Python on the host. "
            f"Exit Code: {exit_code}. Duration: {gateway_result.get('duration_seconds', 0)}s. "
            f"Stdout: {stdout[:100] if stdout else 'None'}."
        )

        output_text = stdout if stdout else (stderr if stderr else "Code executed successfully with no stdout.")
        return {
            "origin": "code_runner",
            "status": "success" if exit_code == 0 else "error",
            "data": {
                "code": code,
                "stdout": stdout,
                "stderr": stderr,
                "exit_code": exit_code,
                "result": output_text
            },
            "functioning": functioning
        }
