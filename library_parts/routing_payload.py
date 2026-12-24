from typing import Any, Dict, List, Optional

import re


from library_runtime.memory import LibraryEntry

class RoutingPayload:
    def _fallback_next_panel(self, entry: LibraryEntry) -> Optional[str]:
        has_opt = any(s.panel_id == "prompt_optimizer" for s in entry.steps)
        has_search = any(s.panel_id == "search_panel" for s in entry.steps)
        # On a self-modification run with the router LLM unavailable, keep
        # feeding the self-modifier rather than derailing into search.
        p_lower = (entry.user_prompt or "").lower()
        if self.registry.has_panel("self_modifier") and any(
            w in p_lower for w in self.routing_rules.get("self_modification", ["yourself", "self-modify"])
        ):
            # Only orient once: without a router LLM there is nothing to drive
            # patch/reload steps, so finish with what we have instead of looping.
            if not any(s.panel_id == "self_modifier" for s in entry.steps):
                return "self_modifier"
            return None
        if not has_opt:
            return "prompt_optimizer"
        if not has_search:
            return "search_panel"
        return None

    def _prepare_panel_input(
        self,
        panel_id: str,
        payload: Dict[str, Any],
        entry: LibraryEntry,
        history: List[Dict[str, str]]
    ) -> Dict[str, Any]:
        """Ensures panel inputs are properly structured for the target panel."""
        if panel_id == "prompt_optimizer":
            return {
                "prompt": payload.get("prompt") or payload.get("query") or entry.user_prompt,
                "history": history,
                "target_panel": payload.get("target_panel", "search_panel")
            }
        elif panel_id == "search_panel":
            q = payload.get("query") or payload.get("optimized_query")
            if not q:
                opt_step = next((s for s in reversed(entry.steps) if s.panel_id == "prompt_optimizer"), None)
                if opt_step and isinstance(opt_step.output_data, dict):
                    q = opt_step.output_data.get("optimized_query")
            return {
                "query": q or entry.user_prompt,
                "document_context": payload.get("document_context", []),
                "memory_context": payload.get("memory_context", []),
                "soul_context": payload.get("soul_context", ""),
                "panel_instruction": payload.get("panel_instruction", ""),
            }
        elif panel_id == "code_runner":
            code = payload.get("code") or payload.get("script") or ""
            if not code:
                code_match = re.search(r'```(?:python)?\s*(.*?)\s*```', entry.user_prompt, re.DOTALL)
                code = code_match.group(1) if code_match else entry.user_prompt
            return {"code": code, "panel_instruction": payload.get("panel_instruction", ""),
                    "soul_context": payload.get("soul_context", "")}
        elif panel_id == "file_manager":
            return {
                "action": payload.get("action", "read"),
                "path": payload.get("path", ""),
                "content": payload.get("content", ""),
                "query": payload.get("query", ""),
                "panel_instruction": payload.get("panel_instruction", ""),
                "soul_context": payload.get("soul_context", ""),
            }
        elif panel_id == "web_reader":
            url = payload.get("url", "")
            if not url:
                url_match = re.search(r'https?://[^\s]+', entry.user_prompt)
                url = url_match.group(0) if url_match else ""
            return {"url": url, "panel_instruction": payload.get("panel_instruction", ""),
                    "soul_context": payload.get("soul_context", "")}
        elif panel_id == "self_modifier":
            out = dict(payload or {})
            out.setdefault("action", "list_source")
            return out
        return payload
