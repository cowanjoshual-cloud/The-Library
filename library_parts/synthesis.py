from typing import Any, Dict, List, Optional
import json
import re


from library_runtime.gateway import ToolGateway

from library_runtime.memory import LibraryEntry

class Synthesis:
    def _needs_synthesis(self, entry: LibraryEntry, final_answer: str) -> bool:
        """True when the raw answer benefits from LLM synthesis using gathered
        panel evidence and recalled memory. Short, exact outputs (live crypto
        price, code output, ls listing, terminal stdout) pass through untouched."""
        if not final_answer:
            return True
        if re.match(r"^Today'?s price of \w+ \*\*[^*]+\*\* is \$", final_answer):
            return False
        if len(final_answer) < 40:
            return False
        last = entry.steps[-1] if entry.steps else None
        if last and last.panel_id in ("search_panel", "web_reader", "librarian", "memory", "prompt_optimizer"):
            return True
        if last and last.panel_id == "AutonomousRouter":
            prev_workers = [s for s in entry.steps if s.panel_id not in ("AutonomousRouter", "soul")]
            if prev_workers and prev_workers[-1].panel_id in ("search_panel", "web_reader", "librarian", "memory", "prompt_optimizer"):
                return True
        # No real worker panel produced output (only soul / router / optimizer steps):
        # the answer is a state artifact or a raw memory fallback. Compose a clean
        # answer from recalled memory instead of leaking the dump through.
        worker_steps = [s for s in entry.steps if s.panel_id not in ("AutonomousRouter", "soul", "prompt_optimizer")]
        return not worker_steps

    def _format_step_output(self, step) -> str:
        """Extracts a clean human-readable string from any panel step's output_data."""
        if not step:
            return ""
        out = step.output_data
        if isinstance(out, dict):
            for key in ("result", "answer", "summary", "stdout", "content", "message"):
                val = out.get(key)
                if val:
                    return str(val)
            if "items" in out:
                return "\n".join(
                    f"{'[dir] ' if i.get('type') == 'directory' else ''}{i.get('name')}"
                    for i in out["items"]
                )
            return json.dumps(out, indent=2, ensure_ascii=False, default=str)
        return str(out or "")

    def _fallback_synthesis_from_memory(self, entry: LibraryEntry, query: str) -> str:
        """Produces a useful grounded answer from recalled memory when no LLM or web step resolved it."""
        if entry.recalled_context:
            notes = []
            for n in entry.recalled_context[:3]:
                title = n.get("title") or n.get("entry_id") or "Memory Node"
                snippet = " ".join(str(n.get("summary") or n.get("content") or "").split())[:220]
                if snippet:
                    notes.append(f"- **{title}**: {snippet}")
            if notes:
                return f"Based on recalled Library memory for \"{query}\":\n" + "\n".join(notes)
        return f"Processed '{query}' in The Library (no external model or panel output was needed)."

    def _synthesize(
        self, user_prompt: str, steps,
        recalled_context: Optional[List[Dict[str, Any]]] = None,
        soul_context: str = ""
    ) -> Optional[str]:
        """Compose a clean final answer from panel evidence and recalled memory using
        the synthesis model (role 'synthesis'). Returns None on failure so the
        caller keeps the raw answer."""
        evidence = []
        if recalled_context:
            for n in recalled_context[:3]:
                eid = n.get("entry_id") or n.get("id", "memory")
                txt = " ".join(str(n.get("summary") or n.get("content") or "").split())[:300]
                if txt:
                    evidence.append(f"[recalled_memory:{eid}] {txt}")
        # Keep the latest worker evidence even after many routing transitions.
        for step in reversed(steps):
            if step.panel_id in ("AutonomousRouter", "soul", "prompt_optimizer"):
                continue
            value = self._format_step_output(step)
            if value:
                evidence.append(f"[{step.panel_id}] {value[:500]}")
            if sum(map(len, evidence)) >= 2500:
                break
        ev = "\n".join(evidence)[:2500]
        user = (
            "You are The Library, a personal knowledge and tools agent. Write a direct, "
            "clear, helpful final answer to the user's request using ONLY the gathered "
            "evidence below (and recalled library memory if provided). Do not mention panels, "
            "routers, tools, or that you are an AI assistant. Keep it concise. If the evidence "
            "is insufficient, say so plainly and suggest the best next step.\n\n"
            "Evidence rule (mandatory): recalled library memory is evidence about this "
            "user and this library's own past work — it outranks web/search snippets. "
            "Before relying on any search or web evidence, account for EVERY recalled "
            "item below: either use it and cite its id (e.g. [recalled_memory:<id>]), "
            "or explicitly discard it in one short clause saying why it does not apply "
            "(irrelevant, stale, or superseded). Never silently ignore recalled memory, "
            "and never pass raw search-result junk through as the answer when recalled "
            "memory addresses the request.\n\n"
            f"Library Soul and current location:\n{soul_context[:900] or '(not loaded)'}\n\n"
            f"Request: {user_prompt}\n\nEvidence:\n{ev}\n\nFinal answer:"
        )
        try:
            gateway = getattr(self, "gateway", None) or ToolGateway()
            result = gateway.execute("library_core", "ai_completion", {
                "model": self._synth_model,
                "prompt": user,
                "temperature": 0.2,
                "num_predict": 350,
            })
            if "error" in result:
                print(f" [AutonomousRouter] Synthesis note: {result['error']}. Keeping raw answer.")
                return None
            content = str(result.get("response") or "").strip()
            if "<think>" in content:
                content = re.sub(r'<think>.*?</think>', '', content, flags=re.DOTALL).strip()
            return content or None
        except Exception as exc:
            print(f" [AutonomousRouter] Synthesis note: {exc}. Keeping raw answer.")
            return None

    def _extract_latest_result(self, entry: LibraryEntry) -> str:
        # Prefer actual worker panel outputs over optimizer/router steps
        for s in reversed(entry.steps):
            if s.panel_id in ("AutonomousRouter", "prompt_optimizer", "soul"):
                continue
            formatted = self._format_step_output(s)
            if formatted:
                # Deterministic cite-or-discard floor: raw search/web output
                # must never be the whole answer while recalled memory sits
                # unaccounted-for (the 2026-12-13 smoke failure: DDG junk
                # answered while the right recalled node was ignored). When
                # no synthesis model composes the answer, surface the
                # recalled evidence alongside — labeled, never hidden.
                if s.panel_id in ("search_panel", "web_reader") and entry.recalled_context:
                    notes = []
                    for n in entry.recalled_context[:3]:
                        eid = n.get("entry_id") or n.get("id", "memory")
                        txt = " ".join(str(n.get("summary") or n.get("content") or "").split())[:220]
                        if txt:
                            notes.append(f"- [{eid}] {txt}")
                    if notes:
                        return (formatted + "\n\nRecalled Library memory "
                                "(cite or explicitly discard before relying on "
                                "the search results above):\n" + "\n".join(notes))
                return formatted
        for s in reversed(entry.steps):
            if isinstance(s.output_data, dict):
                if "result" in s.output_data and s.output_data["result"]:
                    return str(s.output_data["result"])
                if "optimized_query" in s.output_data:
                    return str(s.output_data["optimized_query"])
        return self._fallback_synthesis_from_memory(entry, entry.user_prompt)
