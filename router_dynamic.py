from model_defaults import role_model
from typing import Any, Dict, List, Optional
import json
import re
import os
import urllib.request  # shared provider transport hook for existing integrations
from gateway import ToolGateway
from panels import PanelRegistry, BasePanel
from memory import LibraryEntry

# Trailing conversational filler that is not part of a shell command.
_CMD_FILLER = [
    r'\s+in\s+the\s+terminal', r'\s+in\s+a\s+terminal', r'\s+in\s+terminal',
    r'\s+in\s+the\s+shell', r'\s+in\s+shell', r'\s+in\s+the\s+workspace',
    r'\s+in\s+the\s+project', r'\s+in\s+my\s+home', r'\s+in\s+home',
    r'\s+and\s+then\s+tell\s+me[^.]*', r'\s+and\s+tell\s+me[^.]*',
    r'\s+then\s+tell\s+me[^.]*', r'\s+and\s+give\s+me\s+the\s+result',
    r'\s+let\s+me\s+know', r'\s+for\s+me', r'\s+please',
]


def _extract_terminal_cmd(prompt):
    """Pull the actual shell command out of a request like
    'run ls in the terminal' -> 'ls', dropping trailing filler."""
    import re
    p = prompt.strip()
    m = re.search(r'\b(?:run|execute|exec|bash)\s+(.+)$', p, re.I)
    cmd = m.group(1) if m else p
    # Iteratively strip trailing filler phrases (they may stack).
    changed = True
    while changed:
        changed = False
        for pat in _CMD_FILLER:
            new = re.sub(pat, '', cmd, flags=re.I)
            if new != cmd:
                cmd, changed = new, True
    cmd = cmd.strip().strip('"\'').strip()
    return cmd if cmd else p


class DynamicRouter:
    """
    Autonomous Decision & Reflection Router for The Library.
    Instead of hardcoded rules or dumping all tools into one LLM,
    the router acts as an autonomous coordinator:
    - Inspects the current state of the LibraryEntry
    - Reflects on the output of previous steps
    - Selects the next panel and prepares its input payload
    - Logs every single reflection and routing decision into the human-readable Markdown folio.
    """
    def __init__(
        self,
        gateway: ToolGateway,
        registry: Optional[PanelRegistry] = None,
        model_name: Optional[str] = None
    ):
        from model_registry import ModelRegistry
        self.model_registry = ModelRegistry()
        self.gateway = gateway
        self.registry = registry or PanelRegistry(self.model_registry, self.gateway)
        # Router model is role-driven (config/model_roles.json). Defaults to the
        # fast 'router' role (lfm3) so routing never waits on a heavy model.
        self.model_name = model_name or role_model("router")
        import json as _json, os as _os
        self.rules_path = _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "config", "routing_rules.json")
        self.routing_rules = self._load_routing_rules()

    def _load_routing_rules(self):
        import json as _json, os as _os
        try:
            if _os.path.exists(self.rules_path):
                with open(self.rules_path) as f:
                    raw = _json.load(f)
                if isinstance(raw, dict) and isinstance(raw.get("rules"), dict):
                    return raw["rules"]
                return raw if isinstance(raw, dict) else {}
        except Exception:
            pass
        return {}

    def reload_routing_rules(self):
        self.routing_rules = self._load_routing_rules()
        return self.routing_rules
    def coordinate_entry(
        self,
        entry: LibraryEntry,
        session_history: Optional[List[Dict[str, str]]] = None,
        max_bounces: int = 6,
        synthesis_model: Optional[str] = None,
        checkpoint=None
    ) -> Dict[str, Any]:
        """
        Coordinates the stateful bounce loop to fulfill and complete the LibraryEntry.
        At each bounce, the router reflects on the trajectory and decides the next step.
        """
        user_prompt = entry.user_prompt
        latest_context = dict(entry.working_context or {})

        def persist(event):
            nonlocal latest_context
            if checkpoint:
                try:
                    result = checkpoint(entry, event) or {}
                    latest_context = {**latest_context, **result}
                    entry.working_context = latest_context
                except Exception as exc:
                    entry.add_step(
                        panel_id="memory", action="checkpoint_error",
                        input_data={"event": event},
                        functioning_explanation="Could not persist or retrieve a router checkpoint.",
                        output_data={"error": str(exc)}
                    )
            return latest_context

        def update_soul(location, next_need):
            soul_panel = self.registry.get("soul")
            if not soul_panel:
                return {}
            prior = entry.steps[-1].to_dict() if entry.steps else None
            result = soul_panel.execute({
                "entry_id": entry.id, "location": location, "phase": "before_panel",
                "next_need": next_need or user_prompt,
                "memory_refs": [
                    item.get("entry_id") or item.get("id")
                    for item in latest_context.get("memory_context", [])[:6]
                ],
                "last_step": prior
            }, context={"entry_id": entry.id, "caller": "router"})
            data = result.get("data", {})
            soul_context = data.get("soul_context", "")
            entry.add_step(
                panel_id="soul", action="reload_and_locate",
                input_data={"location": location, "next_need": next_need or user_prompt},
                functioning_explanation=result.get("functioning", "Soul reloaded."),
                output_data={"state": data.get("state"), "soul_context": soul_context}
            )
            persist("soul_location:" + location)
            return {
                "soul_context": soul_context,
                "identity": data.get("identity", ""),
                "self_guide": data.get("self_guide", "")
            }

        history = session_history or []
        self._synth_model = synthesis_model or role_model("synthesis")
        available_panels = self.registry.list_panels()

        print(f" [AutonomousRouter] Coordinating entry '{entry.id}' using model '{self.model_name}'...")
        
        current_bounce = 0
        final_answer = ""

        while current_bounce < max_bounces:
            current_bounce += 1
            # The router is a room too: reload identity/location and checkpoint
            # its compact state before every fresh routing-model request.
            update_soul("router", user_prompt)
            print(f" [AutonomousRouter] Bounce {current_bounce}/{max_bounces}: Reflecting on entry state...")

            decision = self._reflect_and_decide(
                entry=entry,
                available_panels=available_panels,
                history=history,
                current_bounce=current_bounce
            )

            reflection = decision.get("reflection", "Reflecting on current state...")
            is_complete = decision.get("is_complete", False)
            next_panel_id = decision.get("next_panel")
            action = decision.get("action", "execute")
            payload = decision.get("input_payload")
            input_payload = dict(payload) if isinstance(payload, dict) else {}
            if next_panel_id == "memory" and action in ("answer", "recall", "search_documents"):
                input_payload.setdefault("action", action)
            synthesis = decision.get("synthesis", "")

            # Record routing decision into registry trace for visibility
            try:
                self.registry.routing_trace.append({
                    "bounce": current_bounce,
                    "next_panel": next_panel_id,
                    "action": action,
                    "is_complete": is_complete,
                })
            except Exception:
                pass

            # 2. Record the Router's Reflection and Decision into the Library Folio
            entry.add_step(
                panel_id="AutonomousRouter",
                action="reflect_and_route",
                input_data={
                    "bounce": current_bounce,
                    "completed_steps_count": len(entry.steps),
                    "candidate_panels": [p["id"] for p in available_panels]
                },
                functioning_explanation=f"Autonomous Reflection: {reflection}",
                output_data={
                    "is_complete": is_complete,
                    "selected_panel": next_panel_id,
                    "action": action,
                    "input_payload": input_payload
                }
            )

            persist("route_decision")

            # 3. Check for Completion
            if is_complete or synthesis:
                final_answer = synthesis if synthesis else self._extract_latest_result(entry)
                print(f" [AutonomousRouter] Goal resolved. Finalizing entry synthesis.")
                break

            # 4. Resolve Target Panel
            if not next_panel_id or not self.registry.has_panel(next_panel_id):
                # Fallback to intelligent next step if panel ID is invalid
                next_panel_id = self._fallback_next_panel(entry)
                if not next_panel_id:
                    final_answer = self._extract_latest_result(entry)
                    break

            panel = self.registry.get(next_panel_id)
            if not panel:
                final_answer = self._extract_latest_result(entry)
                break

            has_just_optimized = any(
                s.panel_id == "prompt_optimizer"
                and isinstance(s.output_data, dict)
                and s.output_data.get("target_panel") == next_panel_id
                for s in reversed(entry.steps[-2:])
            ) if entry.steps else False
            should_optimize = (
                next_panel_id != "prompt_optimizer"
                and next_panel_id != "self_modifier"
                and not has_just_optimized
                and self.registry.has_panel("prompt_optimizer")
            )
            next_need = input_payload.get("query") or input_payload.get("prompt") or input_payload.get("code") or user_prompt
            soul_context = update_soul("prompt_optimizer" if should_optimize else panel.id, next_need)

            # Self-modifier receives structured action payloads (action/path/old/new);
            # rewriting those through the optimizer would corrupt them, so it is exempt.
            if should_optimize:
                opt_panel = self.registry.get("prompt_optimizer")
                print(f" [AutonomousRouter] -> Prompt Optimizer rewriting prompt with memory injection for '{panel.name}' (`{panel.id}`)...")
                opt_input = {
                    "prompt": input_payload.get("query") or input_payload.get("prompt") or input_payload.get("code") or entry.user_prompt,
                    "target_panel": panel.id,
                    "history": history,
                    "inject_memory": True,
                    "recalled_context": latest_context.get("memory_context", []),
                    "soul_context": soul_context.get("soul_context", "")
                }
                opt_result = opt_panel.execute(opt_input, context={"entry_id": entry.id, "caller": "router"})
                opt_data = opt_result.get("data", {})
                if isinstance(opt_data.get("optimized_payload"), dict):
                    opt_data["optimized_payload"].setdefault("document_context", latest_context.get("document_context", []))
                    opt_data["optimized_payload"].setdefault("memory_context", latest_context.get("memory_context", []))
                    opt_data["optimized_payload"]["soul_context"] = soul_context.get("soul_context", "")

                # Record prompt optimization step in the Library folio for complete visibility
                entry.add_step(
                    panel_id="prompt_optimizer",
                    action="prompt_optimization",
                    input_data=opt_input,
                    functioning_explanation=opt_result.get("functioning") or f"Distilled prompt with memory injection for {panel.name}.",
                    output_data=opt_data
                )

                persist("prompt_optimized")

                # Merge optimized payload while preserving structured fields set by the router
                if opt_data.get("optimized_payload") and isinstance(opt_data["optimized_payload"], dict):
                    merged = dict(opt_data["optimized_payload"])
                    for k, v in input_payload.items():
                        if v not in (None, ""):
                            merged.setdefault(k, v)
                    for k in ("action", "path", "content", "command", "url", "code", "input", "pid", "folio_id"):
                        if k in input_payload and input_payload[k] not in (None, ""):
                            merged[k] = input_payload[k]
                    input_payload = merged

            # 5. Execute Panel & Log Execution Step
            print(f" [AutonomousRouter] -> Dispatching to panel '{panel.name}' (`{panel.id}`) with action '{action}'...")
            try:
                if should_optimize:
                    soul_context = update_soul(panel.id, input_payload.get("query") or input_payload.get("prompt") or user_prompt)
                # Ensure appropriate payload structure
                prepared_input = self._prepare_panel_input(panel.id, input_payload, entry, history)
                if isinstance(prepared_input, dict) and soul_context:
                    prepared_input["soul_context"] = soul_context.get("soul_context", "")
                entry.add_step(
                    panel_id="AutonomousRouter", action="panel_dispatch",
                    input_data={"panel": panel.id, "action": action, "prepared_input": prepared_input},
                    functioning_explanation=f"Persisted dispatch context before invoking {panel.id}.",
                    output_data={"status": "dispatching"}
                )
                persist("panel_dispatch")
                import activity
                activity.set_live(panel.id, "running")
                try:
                    panel_result = panel.execute(prepared_input, context={"entry_id": entry.id, "caller": "router"})
                finally:
                    activity.set_live(panel.id, "idle")
                
                # Record step into human-readable Library Folio
                functioning_note = panel_result.get("functioning") or f"Executed {panel.name} for action '{action}'."
                entry.add_step(
                    panel_id=panel.id,
                    action=action,
                    input_data=prepared_input,
                    functioning_explanation=functioning_note,
                    output_data=panel_result.get("data", panel_result)
                )

                persist("panel_result")

                # Check if this panel provided the definitive final answer (e.g. search panel result)
                if panel.id == "search_panel" and "data" in panel_result:
                    data = panel_result["data"]
                    if "result" in data and data["result"]:
                        final_answer = data["result"]
                        # One more bounce can verify or finalize

            except Exception as e:
                print(f" [AutonomousRouter] Panel execution error on {next_panel_id}: {e}")
                entry.add_step(
                    panel_id=panel.id,
                    action=action,
                    input_data=input_payload,
                    functioning_explanation=f"Panel encountered execution error: {e}. Router will reflect and self-correct.",
                    output_data={"error": str(e)}
                )
                persist("panel_error")

        # Final Synthesis and Folio Completion
        if not final_answer:
            final_answer = self._extract_latest_result(entry)
        if not final_answer:
            final_answer = f"Completed Library exploration for: {user_prompt}"

        # Compose a clean, human answer from raw panel evidence / recalled memory
        # when needed. Short or already-clean answers (crypto price, code result,
        # ls listing) pass through untouched.
        raw_final = final_answer
        if self._needs_synthesis(entry, final_answer):
            synthesis_soul = update_soul("final_synthesis", user_prompt)
            composed = self._synthesize(
                user_prompt, entry.steps, latest_context.get("memory_context", entry.recalled_context),
                soul_context=synthesis_soul.get("soul_context", "")
            )
            if composed:
                final_answer = composed

        entry.complete(synthesis=final_answer, tags=self._infer_tags(user_prompt))
        persist("entry_complete")

        result = {
            "status": "success",
            "entry_id": entry.id,
            "final_answer": final_answer,
            "bounces_count": current_bounce,
            "steps_count": len(entry.steps),
            "steps": [s.to_dict() for s in entry.steps],
        }
        if raw_final and raw_final != final_answer:
            result["raw_final"] = raw_final
        return result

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

    @staticmethod
    def _has_kw(p_lower: str, keywords: List[str]) -> bool:
        """Whole-word/phrase keyword matcher to avoid substring false positives (e.g. 'compute' in 'computer')."""
        for w in keywords:
            kw = (w or "").strip().lower()
            if not kw:
                continue
            if re.search(rf'(?<!\w){re.escape(kw)}(?!\w)', p_lower):
                return True
        return False

    def _deterministic_reflection(self, entry: LibraryEntry) -> Dict[str, Any]:
        """Provides reliable state machine reflection if local LLM is temporarily saturated."""
        p_lower = entry.user_prompt.lower()
        has_opt = any(s.panel_id == "prompt_optimizer" for s in entry.steps)
        has_search = any(s.panel_id == "search_panel" for s in entry.steps)
        has_code = any(s.panel_id == "code_runner" for s in entry.steps)
        has_file = any(s.panel_id == "file_manager" for s in entry.steps)
        has_reader = any(s.panel_id == "web_reader" for s in entry.steps)
        has_selfmod = any(s.panel_id == "self_modifier" for s in entry.steps)

        # -2. Explicit panel targeting (e.g. "Use the <panel_id> panel: ..." or dynamic/hotloaded panels)
        for p_dict in self.registry.list_panels():
            pid = p_dict["id"]
            if pid in ("prompt_optimizer", "AutonomousRouter"):
                continue
            pid_pat = re.escape(pid).replace(r"\_", r"[\s_-]?")
            if re.search(rf'\b(?:use|with|via|ask|run|call)\s+(?:the\s+)?{pid_pat}(?:\s+panel)?\b', p_lower):
                has_target = any(s.panel_id == pid for s in entry.steps)
                if not has_target:
                    cleaned_inp = re.sub(
                        rf'^.*?\b{pid_pat}(?:\s+panel)?\s*[:,-]?\s*', '', entry.user_prompt, count=1, flags=re.I
                    ).strip() or entry.user_prompt
                    return {
                        "reflection": f"User explicitly targeted '{pid}' panel. Routing directly to `{pid}`.",
                        "is_complete": False,
                        "next_panel": pid,
                        "action": "execute",
                        "input_payload": {"input": cleaned_inp, "query": cleaned_inp, "prompt": cleaned_inp}
                    }
                else:
                    t_step = next((s for s in reversed(entry.steps) if s.panel_id == pid), None)
                    return {
                        "reflection": f"Targeted panel `{pid}` completed execution. Formulating response.",
                        "is_complete": True,
                        "synthesis": self._format_step_output(t_step)
                    }

        # Conversational / meta questions about the system itself
        if any(w in p_lower for w in ["what are you running", "what model", "what stack", "who are you", "what is your name", "are you there"]):
            if not has_opt:
                return {"reflection": "System identity question. Answering directly.", "is_complete": True, "synthesis": "I am The Library, running through Ollama with a panel-based routing system. How can I help you?"}
        # Conversational greetings / small talk: whole-word match so 'hi' never triggers inside 'which'/'this'
        greet_words = self.routing_rules.get("conversational", ["hello","hi","hey","how are you","thanks","thank you"])
        if any(re.search(rf'\b{re.escape(w)}\b', p_lower) for w in greet_words) and ("? " not in entry.user_prompt) and len(entry.user_prompt.split()) <= 6:
            if not has_opt:
                return {
                    "reflection": "Simple conversational input. Answering directly without panel routing.",
                    "is_complete": True,
                    "synthesis": "Hello! I'm The Library. How can I help you today?"
                }

        # -1. Self-modification intent: rewriting/improving the Library itself.
        # First bounce goes deterministically to list_source (cheap orientation);
        # subsequent bounces defer to the router LLM, which sees the step summary
        # and can drive patch -> reload_module -> git_snapshot sequences.
        if self.registry.has_panel("self_modifier") and self._has_kw(
            p_lower, self.routing_rules.get("self_modification", ["yourself", "your own code", "self-modify"])
        ):
            if not has_selfmod:
                return {
                    "reflection": "Self-modification intent detected. Routing to Self-Modification Panel for source orientation (list_source).",
                    "is_complete": False,
                    "next_panel": "self_modifier",
                    "action": "list_source",
                    "input_payload": {"action": "list_source"}
                }
            return {
                "reflection": "Self-Modification Panel step complete. Deferring to router LLM to drive the next edit/reload/snapshot step.",
                "is_complete": False,
                "confident": False
            }

        # 0. Arithmetic expression detection (e.g. "what is 2+2", "2 * 3")
        expr_match = re.search(r'\d+\s*[+\-*/]\s*\d+', entry.user_prompt)
        if expr_match and not has_code:
            expr = expr_match.group(0)
            return {
                "reflection": "Detected arithmetic expression. Routing to Code Runner Panel.",
                "is_complete": False,
                "next_panel": "code_runner",
                "action": "code_execute",
                "input_payload": {"code": f"print({expr})"}
            }
        if has_code and expr_match:
            code_step = next((s for s in entry.steps if s.panel_id == "code_runner"), None)
            res_out = code_step.output_data.get("result", "") if code_step else ""
            return {
                "reflection": "Code Runner completed arithmetic. Formulating response.",
                "is_complete": True,
                "synthesis": f"Result: {res_out}"
            }

        # 0b. Computer Use / System Diagnostics intent
        if self.registry.has_panel("computer_use") and self._has_kw(
            p_lower, self.routing_rules.get("computer_use", ["cpu", "ram", "memory usage", "disk space", "system info", "running processes", "display resolution", "screen info"])
        ):
            has_cu = any(s.panel_id == "computer_use" for s in entry.steps)
            if not has_cu:
                cu_action = "process_list" if "process" in p_lower else ("screen_info" if ("screen" in p_lower or "display" in p_lower) else "system_info")
                return {
                    "reflection": f"Detected computer-use/system diagnostics request. Routing to Computer Use Panel ({cu_action}).",
                    "is_complete": False,
                    "next_panel": "computer_use",
                    "action": cu_action,
                    "input_payload": {"action": cu_action}
                }
            else:
                cu_step = next((s for s in entry.steps if s.panel_id == "computer_use"), None)
                return {
                    "reflection": "Computer Use Panel completed system inspection. Formulating response.",
                    "is_complete": True,
                    "synthesis": self._format_step_output(cu_step)
                }

        # 1. Code execution / math / computation intent
        if self._has_kw(p_lower, self.routing_rules.get("code", ["calculate","compute","run code","python code","fibonacci","math","eval","execute code"])):
            if not has_code:
                # Extract code or generate simple calculation
                code = entry.user_prompt
                if "fibonacci" in p_lower:
                    code = "def fib(n):\n    a, b = 0, 1\n    for _ in range(n):\n        yield a\n        a, b = b, a + b\nprint(list(fib(10)))"
                elif "compound interest" in p_lower:
                    code = "p, r, t = 10000, 0.07, 10\nfinal = p * ((1 + r) ** t)\nprint(f'Total: ${final:,.2f}')"
                return {
                    "reflection": "User inquiry requires computational execution or algorithm evaluation. Routing to Code Runner Panel.",
                    "is_complete": False,
                    "next_panel": "code_runner",
                    "action": "code_execute",
                    "input_payload": {"code": code}
                }
            else:
                code_step = next((s for s in entry.steps if s.panel_id == "code_runner"), None)
                res_out = code_step.output_data.get("result", "") if code_step else ""
                return {
                    "reflection": "Code Runner successfully completed execution. Formulating final response.",
                    "is_complete": True,
                    "synthesis": f"Result: {res_out}"
                }

        # 2. Workspace File System intent
        if self._has_kw(p_lower, self.routing_rules.get("file", ["list files","directory","read file","read todo","list sessions"])):
            if not has_file:
                target_path = "sessions" if "sessions" in p_lower else ("todo.json" if "todo" in p_lower else "")
                action = "read" if target_path.endswith(".json") else "list"
                return {
                    "reflection": f"User inquiry requires inspecting workspace files. Routing to File System Panel with action '{action}'.",
                    "is_complete": False,
                    "next_panel": "file_manager",
                    "action": action,
                    "input_payload": {"action": action, "path": target_path}
                }
            else:
                file_step = next((s for s in entry.steps if s.panel_id == "file_manager"), None)
                data = self._format_step_output(file_step)
                return {
                    "reflection": "File System Panel completed workspace query. Formulating response.",
                    "is_complete": True,
                    "synthesis": f"Workspace Filesystem Result:\n{data}"
                }

        # 3. Web Reader intent (URL provided)
        if "http://" in p_lower or "https://" in p_lower:
            url_match = re.search(r'https?://[^\s]+', entry.user_prompt)
            if url_match and not has_reader:
                url = url_match.group(0)
                return {
                    "reflection": f"Detected web URL '{url}' in prompt. Routing to Web Deep Reader Panel.",
                    "is_complete": False,
                    "next_panel": "web_reader",
                    "action": "web_fetch_page",
                    "input_payload": {"url": url}
                }
            elif has_reader:
                read_step = next((s for s in entry.steps if s.panel_id == "web_reader"), None)
                content = read_step.output_data.get("result", "") if read_step and isinstance(read_step.output_data, dict) else ""
                return {
                    "reflection": "Web Deep Reader retrieved page content. Formulating response.",
                    "is_complete": True,
                    "synthesis": f"Article Summary:\n{content[:1200]}"
                }

        # 4. Real-time Search intent
        needs_search = self._has_kw(p_lower, self.routing_rules.get("search", ["price","bitcoin","btc","weather","search","today","current","cost"]))
        if needs_search:
            if not has_opt:
                return {
                    "reflection": "User prompt contains conversational preamble. Routing first to Prompt Optimizer to isolate search intent.",
                    "is_complete": False,
                    "next_panel": "prompt_optimizer",
                    "action": "prompt_optimization",
                    "input_payload": {"prompt": entry.user_prompt, "target_panel": "search_panel"}
                }
            elif not has_search:
                opt_step = next((s for s in entry.steps if s.panel_id == "prompt_optimizer"), None)
                opt_q = entry.user_prompt
                if opt_step and isinstance(opt_step.output_data, dict):
                    opt_q = opt_step.output_data.get("optimized_query") or opt_q
                return {
                    "reflection": f"Prompt Optimizer produced distilled query '{opt_q}'. Routing to Search Panel.",
                    "is_complete": False,
                    "next_panel": "search_panel",
                    "action": "web_search",
                    "input_payload": {"query": opt_q}
                }
            else:
                search_step = next((s for s in entry.steps if s.panel_id == "search_panel"), None)
                ans = search_step.output_data.get("result", "") if search_step and isinstance(search_step.output_data, dict) else ""
                return {
                    "reflection": "Search panel completed data retrieval. Entry is complete.",
                    "is_complete": True,
                    "synthesis": ans
                }

        # 5. Terminal intent (explicit terminal/shell keywords or `run <cmd>` syntax)
        term_cmd_pat = r'\brun\s+(?:ls|pwd|cat|echo|grep|find|git|python|pip|df|du|free|top|uptime|whoami|uname|ps|curl|ollama|which|env|\./|/)'
        if re.search(term_cmd_pat, p_lower) or self._has_kw(p_lower, self.routing_rules.get("terminal", ["terminal","ollama","shell","command","ps"])):
            if not any(s.panel_id == "terminal" for s in entry.steps):
                return {
                    "reflection": "Detected terminal command request. Routing to Terminal Panel.",
                    "is_complete": False,
                    "next_panel": "terminal",
                    "action": "terminal_execute",
                    "input_payload": {"command": _extract_terminal_cmd(entry.user_prompt)}
                }
            else:
                t_step = next((s for s in entry.steps if s.panel_id == "terminal"), None)
                out = self._format_step_output(t_step)
                return {
                    "reflection": "Terminal panel completed. Formulating response.",
                    "is_complete": True,
                    "synthesis": f"Terminal output:\n{out}"
                }

        # 6. Check if a non-router worker panel (e.g. from LLM routing) already executed.
        # Soul is bookkeeping, not a worker: its state snapshot must never become
        # the final answer.
        worker_steps = [s for s in entry.steps if s.panel_id not in ("AutonomousRouter", "prompt_optimizer", "soul")]
        if worker_steps:
            last_worker = worker_steps[-1]
            return {
                "reflection": f"Panel '{last_worker.panel_id}' completed execution. Synthesizing final answer.",
                "is_complete": True,
                "synthesis": self._format_step_output(last_worker)
            }

        if not any(s.panel_id == "prompt_optimizer" for s in entry.steps):
            return {
                "reflection": "Routing through Prompt Optimizer as the first step of the pipeline.",
                "is_complete": False,
                "confident": False,
                "next_panel": "prompt_optimizer",
                "action": "prompt_optimization",
                "input_payload": {"prompt": entry.user_prompt, "target_panel": "search_panel"}
            }
        opt_step = next((s for s in entry.steps if s.panel_id == "prompt_optimizer"), None)
        opt_q = opt_step.output_data.get("optimized_query", entry.user_prompt) if opt_step and isinstance(opt_step.output_data, dict) else entry.user_prompt
        target = opt_step.output_data.get("target_panel", "search_panel") if opt_step and isinstance(opt_step.output_data, dict) else "search_panel"
        has_search = any(s.panel_id == "search_panel" for s in entry.steps)
        if target == "search_panel" and not has_search:
            return {
                "reflection": f"Prompt Optimizer produced distilled query '{opt_q}'. Routing to Search Panel.",
                "is_complete": False,
                "next_panel": "search_panel",
                "action": "web_search",
                "input_payload": {"query": opt_q}
            }
        # After search (or non-search target), synthesize from panel outputs & recalled memory
        if has_search:
            search_step = next((s for s in entry.steps if s.panel_id == "search_panel"), None)
            ans = self._format_step_output(search_step)
            if ans:
                return {"reflection": "Search completed. Formulating answer.", "is_complete": True, "synthesis": ans}
        fallback_ans = self._fallback_synthesis_from_memory(entry, opt_q)
        return {
            "reflection": "Prompt Optimizer completed. Synthesizing answer from recalled memory and context.",
            "is_complete": True,
            "synthesis": fallback_ans
        }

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
                return formatted
        for s in reversed(entry.steps):
            if isinstance(s.output_data, dict):
                if "result" in s.output_data and s.output_data["result"]:
                    return str(s.output_data["result"])
                if "optimized_query" in s.output_data:
                    return str(s.output_data["optimized_query"])
        return self._fallback_synthesis_from_memory(entry, entry.user_prompt)

    def _infer_tags(self, prompt: str) -> List[str]:
        tags = []
        p = prompt.lower()
        if "bitcoin" in p or "btc" in p or "crypto" in p:
            tags.extend(["crypto", "bitcoin", "pricing"])
        if "research" in p or "search" in p:
            tags.append("web-search")
        if "optimize" in p:
            tags.append("optimization")
        if not tags:
            tags.append("general")
        return tags

    def route(self, intent_description: str) -> Dict[str, Any]:
        """Legacy compatibility method."""
        entry = LibraryEntry(
            entry_id="legacy_run",
            user_prompt=intent_description,
            session_name="LegacySession"
        )
        res = self.coordinate_entry(entry)
        return {
            "status": "success",
            "results": {"data": res["final_answer"]},
            "summary": f"Completed via AutonomousRouter with {res['steps_count']} steps."
        }
