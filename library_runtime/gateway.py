from typing import Dict, Any, Optional
import os
import json
import datetime


from library_parts.web_tools import WebTools
from library_parts.file_tools import FileTools
from library_parts.completion import Completion
from library_parts.host_tools import HostTools

class ToolGateway(WebTools, FileTools, Completion, HostTools):
    """Gateway that mediates between Panels and external capabilities.

    Open-access mode (default OFF): panel file actions may reach the entire
    filesystem. It may be disabled at runtime, but enabling it requires
    a restart. Python and shell subprocesses inherit the access mode unless
    explicitly configured. They run with the user's privileges. Mutating
    actions receive a best-effort metadata record in
    library/activity/gateway_audit.jsonl; code and file contents are omitted.
    """

    USER_AGENT = "Mozilla/5.0 (TheLibrary-Agent/1.0)"
    _BASE_DIR = os.path.abspath(os.environ.get("LIBRARY_HOME") or os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    AUDIT_LOG = os.path.join(_BASE_DIR, "library", "activity", "gateway_audit.jsonl")

    def __init__(self):
        # Open access: no path sandbox, wildcard permissions honored.
        self.open_access = os.environ.get("LIBRARY_OPEN_ACCESS", "0") != "0"
        # Panel mini-agent manifests (REDESIGN L1), attached by PanelRegistry.
        # None = no contract layer yet; scope checks are skipped.
        self.manifests = None
        # Internal registry of permissions
        # Key: panel_id, Value: list of allowed action slugs
        self._permissions = {
            "search_panel": ["web_search", "crypto_price", "cache_fetch", "ai_completion", "web_fetch_page"],
            "prompt_optimizer": ["text_analyze", "summarize", "ai_completion"],
            "code_runner": ["code_execute"],
            "file_manager": ["file_read", "file_write", "file_list", "file_search", "file_delete", "file_info"],
            "web_reader": ["web_fetch_page"],
            "computer_use": ["system_info", "process_list", "process_kill", "screen_info", "terminal_execute"],
            "terminal": ["terminal_execute"],
            "system_tools": ["file_read", "file_write", "file_list", "code_execute", "system_info"],
            # terminal_execute/process_list added 2026-12-24: the Librarian's
            # 'shell' tool routes through here and hit a 403 Unauthorized in
            # the 'Greetings' session, so streams could not write or run
            # anything yet claimed they had. Still gated by the explicit
            # LIBRARY_ALLOW_TERMINAL_EXECUTION opt-in below.
            "library_core": ["intent_analysis", "ai_completion", "file_read", "file_write", "file_list",
                             "system_info", "module_reload", "gateway_config",
                             "terminal_execute", "process_list"]
        }

    # No control-plane action is implicitly available to every panel.
    ALWAYS_ALLOWED = set()

    def grant_permission(self, panel_id: str, action: str):
        """Allows dynamically registering permissions for new or modified panels."""
        if panel_id not in self._permissions:
            self._permissions[panel_id] = []
        if action not in self._permissions[panel_id]:
            self._permissions[panel_id].append(action)

    def permissions_for(self, panel_id: str):
        """The actions currently granted to a panel (historical contract floor)."""
        return list(self._permissions.get(panel_id, []))

    def grant_all(self, panel_id: str):
        """Grants a panel unrestricted access to every gateway action ('*')."""
        self.grant_permission(panel_id, "*")

    def _audit(self, panel_id: str, action: str, params: Dict[str, Any], result: Dict[str, Any]):
        """Append-only audit trail for mutating actions."""
        try:
            os.makedirs(os.path.dirname(self.AUDIT_LOG), exist_ok=True)
            safe = {k: (str(v)[:400]) for k, v in params.items() if k not in ("content", "code", "script")}
            with open(self.AUDIT_LOG, "a", encoding="utf-8") as fh:
                fh.write(json.dumps({
                    "ts": datetime.datetime.now().isoformat(),
                    "panel": panel_id,
                    "action": action,
                    "params": safe,
                    "ok": "error" not in result,
                }) + "\n")
        except Exception:
            pass

    _MUTATING = {"file_write", "file_delete", "terminal_execute", "code_execute",
                 "process_kill", "module_reload", "gateway_config"}

    def resolve_path(self, path: str = "", base: Optional[str] = None):
        """Resolves a path for file actions. Returns (target, error).

        In open-access mode absolute paths and ~ are honored anywhere on the
        machine. In sandbox mode the legacy workspace-prefix rule applies.
        """
        base = base or self._BASE_DIR
        p = os.path.expanduser((path or "").strip())
        if os.path.isabs(p):
            target = os.path.abspath(p)
        else:
            target = os.path.abspath(os.path.expanduser(os.path.join(base, p)))

        # Resolve symlinks before checking containment. A string-prefix check
        # accepts sibling paths and links that escape the project root.
        target = os.path.realpath(target)
        if not self.open_access:
            root = os.path.realpath(self._BASE_DIR)
            try:
                inside_root = os.path.normcase(os.path.commonpath([root, target])) == os.path.normcase(root)
            except ValueError:
                inside_root = False  # different drives on Windows
            if not inside_root:
                return None, {"error": "Sandboxed file access violation (set LIBRARY_OPEN_ACCESS=1 to allow paths outside the project)"}
        return target, None

    def execute(self, panel_id: str, action: str, params: Dict[str, Any]) -> Dict[str, Any]:
        """Validates and executes an action for a specific panel."""
        if action == "ai_completion" and isinstance(params, dict):
            self._ledger(panel_id, params)
        result = self._dispatch(panel_id, action, params)
        if action in self._MUTATING:
            self._audit(panel_id, action, params or {}, result if isinstance(result, dict) else {"result": str(result)})
        return result

    def _ledger(self, panel_id: str, params: Dict[str, Any]) -> None:
        ledger_record(panel_id, params)


    def _dispatch(self, panel_id: str, action: str, params: Dict[str, Any]) -> Dict[str, Any]:
        """Routes an authorized action to its implementation."""
        # 0. Mini-agent task scope (REDESIGN L1). Independent of open access:
        #    open access widens what an action may touch; the manifest narrows
        #    which actions a panel may call at all. Enforced manifests refuse
        #    out-of-scope actions; observe-only ones record and pass.
        manifests = self.manifests
        if manifests is not None:
            manifest = manifests.get(panel_id)
            if manifest is not None and not manifests.check(panel_id, action):
                if manifest.enforce_scope:
                    self._audit(panel_id, action, params or {},
                                {"scope_violation": True, "task": manifest.task})
                    return {
                        "error": "ScopeViolation", "code": 403, "panel_id": panel_id,
                        "action": action, "task": manifest.task,
                        "allowed_scope": manifest.scope,
                    }
                # Observe-only (hot/custom panels): deviation recorded, call proceeds.
        # 1. Authorization Check (wildcard '*' grants everything; in open-access
        #    mode the gateway does not gate actions, only mediates them).
        allowed = self._permissions.get(panel_id, [])
        if (not self.open_access and "*" not in allowed
                and action not in allowed and action not in self.ALWAYS_ALLOWED):
            print(f" [Gateway] ALERT: Unauthorized access attempt. Panel '{panel_id}' tried to call '{action}'")
            return {"error": "Unauthorized", "code": 403, "panel_id": panel_id, "action": action}
        if os.environ.get("LIBRARY_DEBUG") and self.open_access and action not in allowed and "*" not in allowed:
            print(f" [Gateway] open-access: allowing '{action}' for panel '{panel_id}'")

        # Python and shell subprocesses run with the current user's OS
        # privileges; a subprocess is not a security sandbox. Require a clear
        # opt-in when running in project-only mode.
        execution_opt_in = {
            "code_execute": "LIBRARY_ALLOW_CODE_EXECUTION",
            "terminal_execute": "LIBRARY_ALLOW_TERMINAL_EXECUTION",
        }.get(action)
        if execution_opt_in and os.environ.get(execution_opt_in, "1" if self.open_access else "0").strip().lower() not in ("1", "true", "yes", "on"):
            return {
                "error": f"{action} is disabled by configuration because it runs with the current user's privileges. "
                         f"Set {execution_opt_in}=1 only for a trusted local deployment.",
                "code": 403,
                "action": action,
            }

        # 2. Route to specific execution logic
        try:
            if action == "web_search":
                return self._do_web_search(params)
            elif action == "crypto_price":
                return self._do_crypto_price(params)
            elif action == "web_fetch_page":
                return self._do_web_fetch_page(params)
            elif action == "code_execute":
                return self._do_code_execute(params)
            elif action == "file_list":
                return self._do_file_list(params)
            elif action == "file_read":
                return self._do_file_read(params)
            elif action == "file_write":
                return self._do_file_write(params)
            elif action == "file_search":
                return self._do_file_search(params)
            elif action == "file_delete":
                return self._do_file_delete(params)
            elif action == "file_info":
                return self._do_file_info(params)
            elif action == "system_info":
                return self._do_system_info(params)
            elif action == "process_list":
                return self._do_process_list(params)
            elif action == "process_kill":
                return self._do_process_kill(params)
            elif action == "screen_info":
                return self._do_screen_info(params)
            elif action == "terminal_execute":
                return self._do_terminal_execute(params)
            elif action == "ai_completion":
                return self._do_ai_completion(params)
            elif action == "module_reload":
                return self._do_module_reload(params)
            elif action == "gateway_config":
                return self._do_gateway_config(params)
            elif action == "text_analyze":
                return self._do_text_analyze(params)
            elif action == "cache_fetch":
                return {"status": "not_implemented", "action": "cache_fetch",
                        "note": "Cache fetch is not yet implemented."}
            else:
                return {"error": f"Action '{action}' not implemented in Gateway."}
        except Exception as e:
            return {"error": str(e)}

    def _do_module_reload(self, params: Dict[str, Any]) -> Dict[str, Any]:
        """Do not mix candidate modules into the serving source tree."""
        from library_runtime.blue_green import CORE_UPGRADE
        return {"status": "error", "error": CORE_UPGRADE + " Core modules are never reloaded in place."}

    def _do_gateway_config(self, params: Dict[str, Any]) -> Dict[str, Any]:
        """Read or change the gateway access mode for this process.

        Runtime switching is intentional: Library access is controlled by the
        Library operator, and restricting access must remain reversible without
        a restart. Open-access startup defaults and capability behavior are
        unchanged.
        """
        if "open_access" in params:
            requested = params["open_access"]
            if isinstance(requested, str):
                requested_enabled = requested.strip().lower() in ("1", "true", "yes", "on")
            else:
                requested_enabled = bool(requested)
            self.open_access = requested_enabled
        return {"status": "success", "open_access": self.open_access}


def ledger_record(panel_id: str, params: Dict[str, Any]) -> None:
    """Prompt ledger (Operator, 2026-12-20): one line per model call so prompt
    size and scoping are observable. Atomic-call design law: every call is
    precisely scoped to one step; this makes drift visible.
    Never raises; best-effort append. Module-level so every call site —
    gateway, brain chain, mesh delegation — records the same way."""
    try:
        import json as _json
        import time as _time
        base = os.environ.get("LIBRARY_HOME") or os.getcwd()
        path = os.path.join(base, "library", "activity", "prompt_ledger.jsonl")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        prompt = str(params.get("prompt") or "")
        messages = params.get("messages") or []
        msg_chars = sum(len(str(m.get("content") or "")) for m in messages if isinstance(m, dict))
        rec = {
            "ts": round(_time.time(), 3),
            "panel": panel_id,
            "model": params.get("model"),
            "prompt_chars": len(prompt),
            "messages": len(messages),
            "message_chars": msg_chars,
            "tools": len(params.get("tools") or []),
            "num_predict": params.get("num_predict"),
            "preview": (prompt or (messages[-1].get("content", "") if messages else ""))[:160],
        }
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(_json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception:
        pass
