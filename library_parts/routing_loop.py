import hashlib
import json

from library_runtime.model_defaults import role_model
from typing import Any, Dict, List, Optional



from library_runtime.memory import LibraryEntry


def _step_signature(panel_id: str, action: str, payload: Dict[str, Any]) -> str:
    """Stable digest of a dispatched step, for loop/stall detection.

    Repaired 2026-12-22: the loop-detection block called a bare `sig(...)`
    that was never defined anywhere — every panel dispatch with a result
    would have raised NameError. Same digest shape as before: panel | action
    | canonical JSON of the input, truncated.
    """
    try:
        blob = json.dumps(payload, sort_keys=True, default=str)
    except (TypeError, ValueError):
        blob = repr(payload)
    return hashlib.sha1(f"{panel_id}|{action}|{blob}".encode("utf-8")).hexdigest()[:12]


class RoutingLoop:
    def coordinate_entry(
        self,
        entry: LibraryEntry,
        session_history: Optional[List[Dict[str, str]]] = None,
        max_bounces: Optional[int] = None,
        synthesis_model: Optional[str] = None,
        checkpoint=None
    ) -> Dict[str, Any]:
        """
        Coordinates the stateful bounce loop to fulfill and complete the LibraryEntry.
        At each bounce, the router reflects on the trajectory and decides the next step.

        Operator's rule (2026-12-14): an assigned job implies authority for whatever it
        takes — no permission stops. max_bounces=None means unbounded: the router
        keeps going until the entry is complete or genuine loop detection fires
        (three consecutive repeated steps, or four consecutive identical panel
        circles). A bounded cap can still be passed by callers that need one.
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
        # Progressive escalation ladder: when gentle panels fail repeatedly,
        # the router is nudged toward more radical approaches (shell, code,
        # self-modifier, cross-machine fetch) instead of giving up.
        escalation = 0
        failed_panels: Dict[str, int] = {}
        signatures: List[str] = []
        panel_sets: List[frozenset] = []
        consecutive_stalls = 0
        consecutive_circles = 0

        print(f" [AutonomousRouter] Coordinating entry '{entry.id}' using model '{self.model_name}'...\n"
              f"  max_bounces={'unbounded' if max_bounces is None else max_bounces} (no permission stops)")

        while True:
            if max_bounces is not None and current_bounce >= max_bounces:
                final_answer = self._extract_latest_result(entry)
                entry.add_step(
                    panel_id="AutonomousRouter", action="bounce_cap",
                    input_data={"message": f"Bounce cap {max_bounces} reached without completion"},
                    functioning_explanation=f"Bounce cap {max_bounces} reached without completion — closing folio.",
                    output_data={})
                break

            current_bounce += 1
            # The router is a room too: reload identity/location and checkpoint
            # its compact state before every fresh routing-model request.
            update_soul("router", user_prompt)
            print(f" [AutonomousRouter] Bounce {current_bounce}{'/' + str(max_bounces) if max_bounces is not None else ''}: Reflecting on entry state...")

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
                print(" [AutonomousRouter] Goal resolved. Finalizing entry synthesis.")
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
                from library_runtime import activity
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

            # ----------------------------------------------------------
            # Loop detection + progressive escalation (no permission stops).
            # Three consecutive repeated steps, or four consecutive identical
            # panel circles, end the request with a full-route folio.
            # Before that, escalation nudges the router toward more radical
            # panels (shell -> code -> self-modifier -> cross-machine fetch)
            # whenever a panel fails repeatedly.
            # ----------------------------------------------------------
            panel_executed = panel.id if 'panel' in locals() else None
            panel_ok = True
            try:
                if panel_result.get("status") == "error" or "error" in str(panel_result.get("data", "")).lower():
                    panel_ok = False
            except Exception:
                panel_ok = False
            if 'panel_result' not in locals() or not panel_ok:
                panel_ok = False
                failed_panels[next_panel_id or "unknown"] = failed_panels.get(next_panel_id or "unknown", 0) + 1
                escalation = min(3, failed_panels.get(next_panel_id or "unknown", 0))

            if panel_executed:
                s = _step_signature(panel_executed, action, prepared_input if 'prepared_input' in locals() else {})
                repeat_count = signatures.count(s)
                signatures.append(s)
                panel_sets.append(frozenset(signatures[-6:]))
                if repeat_count >= 1:
                    consecutive_stalls += 1
                    consecutive_circles = 0
                    if consecutive_stalls >= 3:
                        final_answer = self._extract_latest_result(entry)
                        entry.add_step(
                            panel_id="AutonomousRouter", action="loop_stall",
                            input_data={"panel": panel_executed, "action": action, "consecutive_stalls": consecutive_stalls},
                            functioning_explanation=("Loop detection: three consecutive repeated steps — closing folio."),
                            output_data={"status": "closed"})
                        break
                else:
                    consecutive_stalls = 0
                    if len(panel_sets) >= 4 and len(set(panel_sets[-4:])) == 1:
                        consecutive_circles += 1
                        if consecutive_circles >= 4:
                            final_answer = self._extract_latest_result(entry)
                            entry.add_step(
                                panel_id="AutonomousRouter", action="loop_circle",
                                input_data={"panel": panel_executed, "action": action, "consecutive_circles": consecutive_circles},
                                functioning_explanation=("Loop detection: four consecutive identical panel circles — closing folio."),
                                output_data={"status": "closed"})
                            break
                    else:
                        consecutive_circles = 0

            # Escalation hint: when a panel keeps failing, tell the router to
            # try more radical approaches on the next bounce.
            if escalation > 0 and panel_executed:
                radical = {
                    1: " try a more direct action panel (terminal, web_reader, computer_use)",
                    2: " try the Code Runner or Self-Modifier panel to write and execute code",
                    3: " try fetch_from_box (Operator's other machines) or mesh delegation",
                }.get(escalation, "")
                entry.add_step(
                    panel_id="AutonomousRouter", action="escalation_hint",
                    input_data={"panel": panel_executed, "escalation": escalation},
                    functioning_explanation=(f"Panel '{panel_executed}' has failed {failed_panels.get(panel_executed, 1)} time(s). "
                                             f"Router should escalate{radical}."),
                    output_data={"escalation": escalation})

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
