"""Concierge answers directly unless the user explicitly assigns Librarian work.

Split into focused modules on 2026-12-24 (second modularization pass, after
the server/ split): prompts (concierge_prompts), local-model lanes
(concierge_local), tool executors (concierge_tools), the Jarvis write-gated
lane (concierge_jarvis), conversation state (concierge_chat), and the shared
tool loop (concierge_loop). What stays here is the orchestration: request
triage, the status-command shortcuts, the two lane bodies, and job submit.

The names other modules import (respond, chat_log, direct_reply,
local_reply, _librarian_system, _local_chat) are re-exported below.
"""
import os
import re

from .concierge_chat import (HISTORY, LOCK, TURN_TEXT_CAP, _note_model_error,
                             _persist_turn, _remember, _trace, chat_log)
from .concierge_jarvis import (JARVIS_TOOL_SCHEMAS, _LISTING_CLAIM,
                               _jarvis_system, _jarvis_tool)
from .concierge_loop import run_chat_tool_loop
from .concierge_local import _local_chat, local_reply
from .concierge_prompts import (DEFLECTION, HANDOFF, _librarian_system,
                                direct_reply, request_mode)
from .concierge_tools import (TOOL_SCHEMAS, _grounded_fallback,
                              _librarian_tool)

__all__ = ["respond", "submit", "chat_log", "direct_reply", "local_reply",
           "request_mode", "_librarian_system", "_local_chat",
           "HANDOFF", "DEFLECTION", "TOOL_SCHEMAS", "JARVIS_TOOL_SCHEMAS"]


# Denial guard (Operator, 2026-12-19): the Librarian answered "no greek
# history folder exists" with zero tools run that turn — a denial backed by
# no search is a guess.
_DENIAL_CLAIM = re.compile(
    r"\b(no|not|never|doesn't|does not|didn't|did not|can'?t|cannot)\b"
    r"[^.\n]{0,60}\b(exist|found|there|"
    "anywhere|match|seen|located)\b|"
    r"\bdose?n'?t exist\b|"
    r"\bnothing (matches|found|exists)\b", re.I)

_LIBRARIAN_VERIFY_PROMPT = (
    "Before you claim something does not exist, run a "
    "tool (find_files, then list_dir on "
    "any near-miss folders) to verify. "
    "Then answer.")

_JARVIS_VERIFY_PROMPT = (
    "You described Library contents "
    "without calling a tool. Call "
    "list_dir or find_files NOW, then "
    "answer with the real names the "
    "tool returns.")


def _librarian_lane(desk, text, owner, key, force):
    """The Librarian answering in the office chat: synchronous, local
    model, its own history thread. Never an enqueue-and-echo.

    Real work goes to the library proper: triage through panels, models run
    the jobs, results come back for the librarian to verify (accept / reject /
    edit / send back with notes). Quick lookups it runs itself in the tool
    loop; bigger jobs go to panels."""
    text = text.strip()
    if not text:
        return {"final_answer": "What have you brought me?"}
    work, routed, _co = request_mode(text, force)
    if work:
        return submit(desk, text, owner, key)
    folio_id = None
    with LOCK:
        system = _librarian_system()
        # Native function calling (Operator, 2026-12-19): the model emits
        # structured tool_calls, the Library executes each and feeds the
        # observation back as a tool message. No markup parsing, no keyword
        # guessing, no raw calls leaking into the chat. A WORK line in the
        # final text still routes the job to the panels.
        messages = []
        prior_answer = ""
        for item in list(HISTORY["librarian"])[-8:]:
            s = str(item)
            if s.startswith("User: "):
                messages.append({"role": "user", "content": s[6:]})
            elif s.startswith("Librarian: "):
                messages.append({"role": "assistant", "content": s[11:]})
                prior_answer = s[11:]
        # Loop breaker (Operator, 2026-12-19): once the same assistant reply
        # repeats across the context window, the model reads it as "the
        # answer" and copies it verbatim to every new message — the same
        # paragraph answered "lol" a dozen turns running. Collapse
        # duplicates, keeping only the latest occurrence of each.
        last_seen: dict = {}
        for i, m in enumerate(messages):
            if m["role"] == "assistant":
                last_seen[m["content"].strip()] = i
        messages = [m for i, m in enumerate(messages)
                    if m["role"] != "assistant"
                    or last_seen.get(m["content"].strip()) == i]
        messages.append({"role": "user", "content": text})
        answer, tools_run, collected, route_work = run_chat_tool_loop(
            desk, system, messages, TOOL_SCHEMAS,
            lambda name, args: _librarian_tool(desk, name, args),
            suspicious=lambda a: bool(_DENIAL_CLAIM.search(a)),
            verify_prompt=_LIBRARIAN_VERIFY_PROMPT,
            reenter_after_verify=True,
            count_verify_rounds=True,
            prior_answer=prior_answer,
            nudge_context=text[:300])
        if route_work:
            return submit(desk, route_work, owner, key)
        degraded = not answer
        if degraded:
            _note_model_error(desk, "librarian chat degraded")
            answer = _grounded_fallback(desk, text, collected)
        HISTORY["librarian"].extend(("User: " + text[:TURN_TEXT_CAP],
                                     "Librarian: " + answer[:TURN_TEXT_CAP]))
        folio_id = _remember(desk, "librarian", text, answer, degraded=degraded)
        _persist_turn("librarian", text, answer, folio_id=folio_id)
    # Honesty rule: the trace must not claim a real answer when the
    # model never produced one — a fallback reported as "answered
    # directly (local model)" is the library lying to itself.
    if degraded:
        explanation = ("The local model did not answer; the fallback was "
                       "grounded in the Library's own records."
                       + (f" Tools already run: {', '.join(tools_run)}." if tools_run else ""))
    elif tools_run:
        explanation = ("The Librarian answered directly (local model) after "
                       "running: " + ", ".join(tools_run) + ".")
    else:
        explanation = "The Librarian answered directly in the office chat (local model)."
    return {"final_answer": answer,
            "folio_id": folio_id,
            "panel_trace": [_trace("librarian", "chat", explanation,
                                   {"answer": answer[:400],
                                    "degraded": degraded,
                                    "tools_run": tools_run}, {"input": text})]}


def _jarvis_lane(desk, text, owner, key, chat_only):
    """The Concierge front-desk lane: same real tools as the Librarian
    (Operator, 2026-12-21) minus the right to alter the Library or its code.
    Runs them directly in this turn and answers from the real results."""
    low = "" if chat_only else text.lower().rstrip("?.!")
    if low in ("model status", "panel models", "list models", "model assignments"):
        from .audits import summary
        answer = summary(desk)
        return {"final_answer": answer,
                "panel_trace": [_trace("audits", "summary",
                                       "Jarvis answered a model-status question from the audits summary.",
                                       {"answer": str(answer)[:400]}, {"input": text})]}
    if low in ("test models", "refresh models", "benchmark models", "refresh model catalog"):
        from .audits import refresh
        result = refresh(desk)
        return {**result,
                "panel_trace": [_trace("audits", "refresh",
                                       "Jarvis refreshed/benchmarked the model catalog on request.",
                                       {"result": str(result.get("final_answer", ""))[:400]}, {"input": text})]}
    if low in ("status", "work status", "what are you working on", "what is the librarian doing"):
        last = next((j for j in reversed(desk.jobs()) if j["owner"] == owner and j["result"]), None)
        report = str(last["result"]["final_answer"])[:700] if last else ""
        answer = f"{desk.phase}. {report}".strip()
        return {"final_answer": answer,
                "panel_trace": [_trace("desk", "status",
                                       "Jarvis reported the Desk phase and the owner's last completed job.",
                                       {"phase": desk.phase, "report": report[:400]}, {"input": text})]}
    if low in ("pause autonomy", "resume autonomy", "pause idle work", "resume idle work"):
        desk.pause(low.startswith("pause"))
        answer = ("Idle work paused after the current job." if low.startswith("pause")
                  else "Idle work resumed.")
        return {"final_answer": answer,
                "panel_trace": [_trace("desk", "pause" if low.startswith("pause") else "resume",
                                       "Jarvis toggled idle autonomy at the user's request.",
                                       {"answer": answer}, {"input": text})]}
    folio_id = None
    with LOCK:
        system = _jarvis_system()
        messages = []
        for item in list(HISTORY[owner])[-8:]:
            s = str(item)
            if s.startswith("User: "):
                messages.append({"role": "user", "content": s[6:]})
            elif s.startswith("Concierge: ") or s.startswith("Jarvis: "):
                messages.append({"role": "assistant", "content": s.split(": ", 1)[1]})
        messages.append({"role": "user", "content": text})
        answer, tools_run, collected, route_work = run_chat_tool_loop(
            desk, system, messages, JARVIS_TOOL_SCHEMAS,
            lambda name, args: _jarvis_tool(desk, name, args),
            suspicious=lambda a: bool(_LISTING_CLAIM.search(a)),
            verify_prompt=_JARVIS_VERIFY_PROMPT,
            verify_with_tools=True)
        if route_work:
            return submit(desk, route_work, owner, key)
        degraded = not answer
        if degraded:
            # Google Live / local model unreachable: honest fallback.
            _note_model_error(desk, "jarvis tool lane degraded")
            answer = _grounded_fallback(desk, text, collected)
        HISTORY[owner].extend(("User: " + text[:TURN_TEXT_CAP], "Concierge: " + answer[:TURN_TEXT_CAP]))
        folio_id = _remember(desk, owner, text, answer)
        _persist_turn(owner, text, answer, folio_id=folio_id)
    if tools_run:
        explanation = ("Concierge answered directly after running: "
                       + ", ".join(tools_run) + ".")
    else:
        explanation = "Concierge answered on the conversation lane (no tool dispatched)."
    return {"final_answer": answer,
            "folio_id": folio_id,
            "panel_trace": [_trace("jarvis", "chat", explanation,
                                   {"answer": answer[:400],
                                    "tools_run": tools_run}, {"input": text})]}


def respond(desk, text, owner="jarvis", key=None, force=False, emit=None, direct=False):
    if text and text.strip() and hasattr(desk, "note_access"):
        desk.note_access()
    if direct:
        return _librarian_lane(desk, text, owner, key, force)
    work, text, chat_only = request_mode(text.strip(), force)
    if not text:
        return {"final_answer": "What should the Librarian work on?" if work
                else "What would you like to talk about?"}
    if work:
        return submit(desk, text, owner, key)
    return _jarvis_lane(desk, text, owner, key, chat_only)



def submit(desk, text, owner, key):
    job = desk.enqueue(text, owner, key=key)
    # A4: work Jarvis assigns to the Librarian lands in the verification
    # queue; the heartbeat tend pass weighs it against the job's evidence.
    vq = getattr(desk, "verification", None)
    if vq is not None and job.get("status") != "done":
        try:
            vq.submit(text, submitted_by=owner or "jarvis", job_id=job["id"])
        except Exception:
            pass  # a verification filing failure must never lose the job
    pre_status = job.get("status")
    # Office chat waits (bounded) for the REAL result instead of echoing the
    # canned "I've sent that to the Librarian" filler (Operator, 2026-12-18: the
    # filler hid both the verified answer and silent job failures).
    progress = []
    live = getattr(desk, "wait_job_live", None) if owner == "librarian" else None
    if owner == "librarian" and pre_status in ("queued", "dispatched", "working"):
        try:
            wait_s = float(os.environ.get("LIBRARY_LIBRARIAN_CHAT_WAIT_S", "180"))
        except ValueError:
            wait_s = 180.0
        if live:
            try:
                job, live_info = live(job["id"], timeout=wait_s) or (job, {})
                if isinstance(live_info, dict):
                    progress = [str(live_info.get("phase") or "")]
                    progress += [str(e) for e in (live_info.get("evidence") or [])]
                else:
                    progress = [str(live_info)]
            except Exception:
                job = getattr(desk, "wait_job", lambda *_a, **_k: None)(job["id"], timeout=wait_s) or job
        else:
            waiter = getattr(desk, "wait_job", None)
            if waiter:
                try:
                    job = waiter(job["id"], timeout=wait_s) or job
                except Exception:
                    pass
    status = job.get("status")
    result = job.get("result") or {}
    if isinstance(result.get("evidence_files"), list):
        progress = [str(e) for e in result["evidence_files"]] + progress
    folio_id = None
    if status == "done" and pre_status == "done":
        message = "That work already completed. I've kept the earlier result."
    elif status == "done":
        answer = str(result.get("final_answer") or "").strip()
        message = answer or "The work completed, but produced no text — check the folio."
    elif status == "failed":
        message = ("That work did not complete: "
                   + str(result.get("final_answer") or "unknown failure"))
    elif job.get("retry_of"):
        message = ("That earlier attempt ended without completing, so I've "
                   "sent it to the Librarian again. We can keep talking.")
    elif status == "expired":
        message = "That work expired before it ran — resubmit it if you still want it."
    else:
        message = ("That work is still running ("
                   + str(getattr(desk, "phase", "") or status) + ") — "
                   "the result will be filed as a folio when it lands.")
    if owner == "librarian":
        # The exchange is part of the conversation: file it like any other
        # turn so its drawer history and the ledger both carry it.
        degraded = status != "done"
        if degraded:
            _note_model_error(desk, "librarian work job " + str(status))
        folio_id = _remember(desk, "librarian", text, message, degraded=degraded)
        _persist_turn("librarian", text, message, folio_id=folio_id)
        with LOCK:
            HISTORY["librarian"].extend(("User: " + text[:TURN_TEXT_CAP],
                                         "Librarian: " + message[:TURN_TEXT_CAP]))
    who = "librarian" if owner == "librarian" else "jarvis"
    return {"job": job["id"], "final_answer": message, "folio_id": folio_id,
            "progress": progress,
            "panel_trace": [
                _trace(who, "route_work",
                       "The work was submitted to the Librarian's queue"
                       + (" and the chat waited for its real outcome." if owner == "librarian"
                          else "."),
                       {"answer": message[:400], "status": status}, {"input": text}),
                _trace("librarian", "enqueue_job",
                       "The Desk enqueued the job for the Librarian; "
                       + ("the outcome above is the job's own result."
                          if owner == "librarian" else "it runs async and reports back."),
                       {"job": job["id"], "status": status,
                        "retry_of": job.get("retry_of") or None}, {"input": text})]}
