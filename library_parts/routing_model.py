from typing import Any, Dict, List, Optional
import json
import re


from library_runtime.gateway import ToolGateway

from library_runtime.memory import LibraryEntry

class RoutingModel:
    def _reflect_and_decide(
        self,
        entry: LibraryEntry,
        available_panels: List[Dict[str, Any]],
        history: List[Dict[str, str]],
        current_bounce: int
    ) -> Dict[str, Any]:
        """
        Uses the local LLM to inspect the active entry and output a structured decision.
        Includes a deterministic fallback if the configured model provider is unresponsive or busy.
        """
        # Each router transition is a fresh single-turn LLM request. Deterministic
        # routing is the offline fallback and never resumes a model conversation.
        llm_decision = self._llm_reflection(entry, available_panels, history)
        if llm_decision:
            return llm_decision
        return self._deterministic_reflection(entry)

    def _llm_reflection(
        self,
        entry: LibraryEntry,
        available_panels: List[Dict[str, Any]],
        history: List[Dict[str, str]]
    ) -> Optional[Dict[str, Any]]:
        """Ask the fast router LLM (role 'router', e.g. lfm3) to pick the next
        panel for an ambiguous first-step case. Returns a decision dict, or None
        on any failure so the caller falls back to the deterministic decision.
        Uses the configured gateway provider with a generous timeout to cover a cold model load."""
        panel_descriptions = "\n".join(
            f"- {p['id']}: {p.get('description', '')[:120]} "
            f"[{', '.join(p.get('capabilities', []))}]"
            for p in available_panels[:24]
        )
        recent_steps = [
            f"[{s.panel_id}/{s.action}] {str(s.output_data)[:180]}"
            for s in entry.steps if s.panel_id not in ("AutonomousRouter", "soul")
        ][-4:]
        working = getattr(entry, "working_context", {}) or {}
        memory_summary = "\n".join(
            f"- [{m.get('entry_id', m.get('id', '?'))}] "
            f"{str(m.get('content') or m.get('summary') or '')[:220]}"
            for m in working.get("memory_context", [])[:2]
        )
        soul_state = next(
            (str(s.output_data.get("soul_context", ""))[:700]
             for s in reversed(entry.steps)
             if s.panel_id == "soul" and isinstance(s.output_data, dict)),
            ""
        )
        prompt = (
            "You are The Library's router. This is a new, stateless model request. "
            "Use the current goal and compact state below; do not assume prior chat history. "
            "Pick one available panel or declare completion.\n\n"
            f"Available Panels:\n{panel_descriptions}\n\n"
            f"Goal: {entry.user_prompt}\n"
            f"Soul/location state:\n{soul_state or '(not initialized)'}\n"
            f"Relevant memory:\n{memory_summary or '(none)'}\n"
            f"Recent steps: {('; '.join(recent_steps)) or 'none'}\n\n"
            "Respond ONLY as JSON in this shape: "
            "{\"reflection\": \"...\", \"is_complete\": false, \"next_panel\": \"panel_id\", "
            "\"action\": \"action_name\", \"input_payload\": {}}. "
            "When complete, set is_complete=true and provide synthesis."
        )
        try:
            gateway = getattr(self, "gateway", None) or ToolGateway()
            result = gateway.execute("library_core", "ai_completion", {
                "model": self.model_name,
                "prompt": prompt,
                "temperature": 0.0,
                "num_predict": 200,
            })
            if "error" in result:
                print(f" [AutonomousRouter] LLM reflection note: {result['error']}. Using deterministic decision.")
                return None
            content = str(result.get("response") or "").strip()
            m = re.search(r'\{.*\}', content, re.DOTALL)
            if m:
                decision = json.loads(m.group(0))
                if decision.get("is_complete"):
                    decision.setdefault("synthesis", "")
                    decision.setdefault("input_payload", {})
                    decision["confidence"] = "llm"
                    return decision
                np_id = decision.get("next_panel")
                # Accept only a real, non-router panel target.
                if np_id and self.registry.has_panel(np_id) and np_id != "AutonomousRouter":
                    decision.setdefault("input_payload", {})
                    decision.setdefault("action", "execute")
                    decision["confidence"] = "llm"
                    return decision
                print(
                    f" [AutonomousRouter] LLM reflection gave no usable decision "
                    f"(is_complete={decision.get('is_complete')!r}, next_panel={np_id!r}). "
                    f"Falling back to deterministic. Raw: {content[:300]!r}"
                )
            else:
                print(
                    f" [AutonomousRouter] LLM reflection returned no JSON. "
                    f"Falling back to deterministic. Raw: {content[:300]!r}"
                )
        except Exception as e:
            print(f" [AutonomousRouter] LLM reflection note: {e}. Using deterministic decision.")
        return None
