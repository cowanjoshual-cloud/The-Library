"""The Library request orchestrator (REDESIGN L2, 2026-12-19).

Operator's loop shape (his correction, verbatim intent):

    user input (write folio)
      -> prompt improver (write folio)
      -> prompt improver (write folio)
      -> router (write folio)
      -> prompt improver (write folio)
      -> panel X (write folio)
      -> prompt improver (write folio)
      -> router (write folio)
      -> prompt improver (write folio)
      -> panel Y (write folio)
      -> ... rinse and repeat
    until the reply goes back to the user OR the entry point (if the request
    was a letter or similar, it returns there), then the folio closes.

"Write to folio" is the WRITE-FIRST PROTOCOL (L3 consumes it): every step
writes to the folio first via the checkpoint, which refreshes the memory
system, and the pertinent memory is attached to the input being passed
around. The improver consolidates pertinent memory with its own atomic LLM
calls (memory injection + panel instruction) on every pass.

Design law (Operator, 2026-12-19): thorough, not fast. NO budget on steps or
LLM calls. Robust loop detection instead: a step whose panel+action+payload
matches an earlier step is a repeat (stall); an oscillation between the same
set of panels is a circle. Three consecutive stalls, or four consecutive
circles, end the request with a full-route folio. No restrictions on
actions; context stays low because every step is an atomic call that carries
only consolidated pertinent memory.

Runs beside the old bounce loop (`RoutingLoop.coordinate_entry`); enabled by
`RD_ORCHESTRATOR=1` for GUI/CLI requests. Letters entry points route to the
letters panel so the reply returns to the letter thread.
"""

import hashlib
import os
from typing import Any, Dict, List, Optional

from library_runtime.memory import LibraryEntry
from library_parts import route_store

# Steps that shape the request rather than fulfilling it.
_ORCHESTRATOR_CONTROL_STEPS = ("prompt_optimizer", "AutonomousRouter", "soul",
                               "orchestrator", "router")

# Panels the improver runs for (they take payloads; self-modifier is exempt
# like in the old loop — its structured action payloads must not be rewritten).
_ORCHESTRATOR_SKIP_IMPROVER = {"prompt_optimizer", "self_modifier"}


class Orchestrator:
    """Mixin on DynamicRouter. One request = one full-route folio."""

    def orchestrator_enabled(self) -> bool:
        return os.environ.get("RD_ORCHESTRATOR", "0").strip().lower() in ("1", "true", "yes", "on")

    def resolve_entry_point(self, entry: LibraryEntry) -> Optional[str]:
        """Where the reply returns to: the user (chat) by default, or the
        entry point when the request originated from a letter/other thread."""
        source = (getattr(entry, "entry_point", None)
                  or entry.working_context.get("entry_point")
                  or entry.working_context.get("source"))
        if source in ("letter", "letters"):
            return "letters"
        return None

    def run_entry(self, entry: LibraryEntry, session_history: Optional[List[Dict[str, str]]] = None,
                  synthesis_model: Optional[str] = None, checkpoint=None,
                  progress=None) -> Dict[str, Any]:
        user_prompt = entry.user_prompt
        entry_point = self.resolve_entry_point(entry)
        history = session_history or []

        if checkpoint:
            try:
                checkpoint(entry, "orchestrator_open")
            except Exception:
                pass

        signatures: List[str] = []
        panel_sets: List[frozenset] = []
        consecutive_stalls = 0
        consecutive_circles = 0
        steps = 0
        final_answer = ""
        stall_note = ""

        print(f" [Orchestrator] Running entry '{entry.id}' "
              f"(entry_point={entry_point or 'user'}), write-first protocol.")

        def note(msg: str):
            entry.add_step(panel_id="orchestrator", action="note",
                           input_data={"message": msg},
                           functioning_explanation=msg, output_data={})

        def sig(panel_id: str, action: str, payload: Dict[str, Any]) -> str:
            blob = panel_id + "|" + str(action) + "|" + str(payload)
            return hashlib.md5(blob.encode()).hexdigest()[:12]

        # -- Step 1: user input lands on the folio -------------------------
        steps += 1
        entry.add_step(panel_id="orchestrator", action="receive_input",
                       input_data={"input": user_prompt, "entry_point": entry_point or "user"},
                       functioning_explanation="User input received; folio open (write-first).",
                       output_data={"status": "received"})
        if checkpoint:
            try:
                checkpoint(entry, "input_received")
            except Exception:
                pass

        # -- Opening improver passes (the shape starts with two) ------------
        improver = self.registry.get("prompt_optimizer") if self.registry.has_panel("prompt_optimizer") else None
        if improver:
            for pass_no in (1, 2):
                steps += 1
                opt_input = {
                    "prompt": user_prompt,
                    "history": history,
                    "inject_memory": True,
                    "recalled_context": entry.working_context.get("memory_context", []),
                    "target_panel": "search_panel",
                }
                try:
                    opt_result = improver.execute(opt_input, context={"entry_id": entry.id, "caller": "orchestrator"})
                except Exception as exc:
                    opt_result = {"data": {}, "functioning": f"Improver pass {pass_no} failed: {exc}"}
                opt_data = opt_result.get("data", {}) if isinstance(opt_result, dict) else {}
                entry.add_step(panel_id="prompt_optimizer", action=f"improve_pass_{pass_no}",
                               input_data=opt_input,
                               functioning_explanation=opt_result.get("functioning") or f"Improver pass {pass_no}.",
                               output_data=opt_data)
                if checkpoint:
                    try:
                        checkpoint(entry, f"improve_pass_{pass_no}")
                    except Exception:
                        pass

        available_panels = self.registry.list_panels()

        # -- Rinse and repeat ----------------------------------------------
        while True:
            steps += 1
            decision = self._reflect_and_decide(
                entry=entry, available_panels=available_panels,
                history=history, current_bounce=steps,
            )
            is_complete = bool(decision.get("is_complete", False))
            synthesis = decision.get("synthesis", "")
            next_panel_id = decision.get("next_panel")
            action = decision.get("action", "execute")
            payload = decision.get("input_payload")
            input_payload = dict(payload) if isinstance(payload, dict) else {}
            if next_panel_id == "memory" and action in ("answer", "recall", "search_documents"):
                input_payload.setdefault("action", action)

            entry.add_step(
                panel_id="AutonomousRouter", action="reflect_and_route",
                input_data={"step": steps, "completed_steps_count": len(entry.steps),
                            "entry_point": entry_point or "user"},
                functioning_explanation=f"Router reflection: {decision.get('reflection', '')}",
                output_data={"is_complete": is_complete, "selected_panel": next_panel_id,
                             "action": action, "input_payload": input_payload},
            )
            try:
                self.registry.routing_trace.append({"step": steps, "next_panel": next_panel_id,
                                                   "action": action, "is_complete": is_complete})
            except Exception:
                pass
            if checkpoint:
                try:
                    checkpoint(entry, "route_decision")
                except Exception:
                    pass

            if is_complete or synthesis:
                final_answer = synthesis if synthesis else self._extract_latest_result(entry)
                note(f"Router declared completion at step {steps}; closing folio.")
                break

            panel = self.registry.get(next_panel_id) if next_panel_id else None
            if panel is None:
                final_answer = self._extract_latest_result(entry)
                note(f"Router named no live panel at step {steps}; closing folio with the latest result.")
                break

            # Improver pass immediately before the panel (every hop gets one).
            if panel.id not in _ORCHESTRATOR_SKIP_IMPROVER and improver:
                steps += 1
                opt_input = {
                    "prompt": (input_payload.get("query") or input_payload.get("prompt")
                               or input_payload.get("code") or user_prompt),
                    "target_panel": panel.id,
                    "history": history,
                    "inject_memory": True,
                    "recalled_context": entry.working_context.get("memory_context", []),
                    "soul_context": input_payload.get("soul_context", ""),
                }
                try:
                    opt_result = improver.execute(opt_input, context={"entry_id": entry.id, "caller": "orchestrator"})
                except Exception as exc:
                    opt_result = {"data": {}, "functioning": f"Pre-panel improver failed: {exc}"}
                opt_data = opt_result.get("data", {}) if isinstance(opt_result, dict) else {}
                entry.add_step(panel_id="prompt_optimizer", action="improve_for_panel",
                               input_data=opt_input,
                               functioning_explanation=opt_result.get("functioning") or f"Improver pass for {panel.id}.",
                               output_data=opt_data)
                if isinstance(opt_data.get("optimized_payload"), dict):
                    merged = dict(opt_data["optimized_payload"])
                    for k, v in input_payload.items():
                        if v not in (None, ""):
                            merged.setdefault(k, v)
                    input_payload = merged
                if checkpoint:
                    try:
                        checkpoint(entry, f"improve_for_{panel.id}")
                    except Exception:
                        pass

            # Execute the panel (write-first: dispatch recorded before execution).
            steps += 1
            prepared_input = self._prepare_panel_input(panel.id, input_payload, entry, history)
            entry.add_step(panel_id="AutonomousRouter", action="panel_dispatch",
                           input_data={"panel": panel.id, "action": action, "prepared_input": prepared_input},
                           functioning_explanation=f"Dispatch context persisted before invoking {panel.id}.",
                           output_data={"status": "dispatching"})
            if checkpoint:
                try:
                    checkpoint(entry, "panel_dispatch")
                except Exception:
                    pass

            from library_runtime import activity
            activity.set_live(panel.id, "running")
            try:
                panel_result = panel.execute(prepared_input, context={"entry_id": entry.id, "caller": "orchestrator"})
            except Exception as exc:
                panel_result = {"status": "error", "data": {"error": str(exc)}}
            finally:
                activity.set_live(panel.id, "idle")

            functioning_note = (panel_result.get("functioning")
                                or f"Executed {panel.name} for action '{action}'.")
            entry.add_step(panel_id=panel.id, action=action,
                           input_data=prepared_input,
                           functioning_explanation=functioning_note,
                           output_data=panel_result.get("data", panel_result))
            if checkpoint:
                try:
                    checkpoint(entry, f"panel_{panel.id}")
                except Exception:
                    pass

            # Thorough loop detection (Operator: no budget, but never silently spin,
            # and never close the folio on a loop — break the loop by forcing a
            # radically different approach and keep going).
            # Progressive escalation counter: when the same panel+action keeps
            # repeating, nudge the router toward more radical panels.
            escalation = getattr(entry, "_orch_escalation", 0)
            s = sig(panel.id, action, prepared_input)
            repeat_count = signatures.count(s)
            signatures.append(s)
            panel_sets.append(frozenset(signatures[-6:]))
            if repeat_count >= 1:
                consecutive_stalls += 1
                consecutive_circles = 0
                escalation = min(3, consecutive_stalls)
                entry._orch_escalation = escalation
                stall_note = (f"Step repeated panel '{panel.id}' action '{action}' "
                              f"(same payload) — {consecutive_stalls} consecutive. "
                              f"Escalation level {escalation}.")
                note(stall_note)
                print(f" [Orchestrator] {stall_note}")
                # Force a radically different panel on the next hop instead of closing.
                radical = {
                    1: " try a direct action panel (terminal, web_reader, computer_use)",
                    2: " try the Code Runner or Self-Modifier panel to write and execute code",
                    3: " try fetch_from_box (Operator's other machines) or research the latest papers via web_reader",
                }.get(escalation, "")
                note(f"Loop break: panel '{panel.id}' is spinning — router must escalate{radical} on the next hop.")
            else:
                consecutive_stalls = 0
                if len(panel_sets) >= 4 and len(set(panel_sets[-4:])) == 1:
                    consecutive_circles += 1
                    escalation = min(3, consecutive_circles)
                    entry._orch_escalation = escalation
                    circle_note = (f"Loop break: four consecutive identical panel circles "
                                   f"(escalation {escalation}) — router must try a radically different panel next.")
                    note(circle_note)
                    print(f" [Orchestrator] {circle_note}")
                else:
                    consecutive_circles = 0

            if progress:
                try:
                    progress({"step": steps, "panel": panel.id})
                except Exception:
                    pass

        # -- Close the folio -------------------------------------------------
        from datetime import datetime as _dt
        entry.status = "completed"
        entry.completed_at = _dt.now().isoformat()
        entry.synthesis = final_answer
        entry.add_step(panel_id="orchestrator", action="close_folio",
                       input_data={"entry_point": entry_point or "user", "steps": steps,
                                   "final_answer_len": len(final_answer or "")},
                       functioning_explanation=(f"Folio closed after {steps} steps; reply returns to "
                                               f"{entry_point or 'the user'}."),
                       output_data={"status": "closed"})
        entry.save(self.memory.entries_dir)
        # RD-L3: the completed route is consolidated and fed to tiered memory.
        # The improver's own model calls run here; degrade-safe (never raises).
        try:
            gateway = getattr(self, "gateway", None)
            # The router's own model lane (role_model("router")) — the same
            # lane the improver calls run on.
            model = getattr(self, "model_name", None)
            tiers = getattr(getattr(self, "memory", None), "tiers", None)
            route_store.finalize_route(entry, gateway=gateway, model=model, tiers=tiers)
        except Exception:
            pass
        if checkpoint:
            try:
                checkpoint(entry, "folio_closed")
            except Exception:
                pass

        return {"final_answer": final_answer, "steps": steps,
                "entry_point": entry_point, "closed": True}
