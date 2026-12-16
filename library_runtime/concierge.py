"""Jarvis answers directly unless the user explicitly assigns Librarian work."""
import re
import threading
from collections import defaultdict, deque
from .google_live import chat

HANDOFF = re.compile(
    r"^(?:(?:can|could|would|will) you\s+)?(?:please\s+)?"
    r"(?:(?:ask|tell|get) (?:the )?librarian to|"
    r"(?:send|give|assign|hand) (?:this|it|the task) to (?:the )?librarian)"
    r"(?:\s+|[:,]\s*)", re.I)
DEFLECTION = re.compile(
    r"^(?:sorry[, ]+)?(?:the )?librarian (?:(?:isn['’]t|is not) "
    r"(?:currently )?available|is (?:currently )?(?:unavailable|offline|away))\b|"
    r"^(?:sorry[, ]+)?(?:i['’]ll|i will|let me) "
    r"(?:ask|tell|notify|inform|forward(?: .{1,60} to)|pass(?: .{1,60} to)) "
    r"(?:the )?librarian\b", re.I)


def request_mode(text, force):
    mode, _, rest = text.partition(" ")
    if mode.lower() == "/chat":
        return False, rest.strip(), True
    if mode.lower() == "/work":
        return True, rest.strip(), False
    match = HANDOFF.match(text)
    if match and text[match.end():].strip():
        return True, text[match.end():].strip(), False
    return force is True, text, False


def direct_reply(prompt, emit):
    # Do not play a model's old routing response before checking its transcript.
    for suffix in ("", "\nAnswer directly as Jarvis. No handoff has been requested."):
        audio = []
        answer = chat(prompt + suffix, audio.append if emit else None).strip()
        if answer and answer.upper().strip(" .!") != "WORK" and not DEFLECTION.search(answer):
            if emit:
                for packet in audio:
                    emit(packet)
            return answer
    return "I couldn't generate a direct reply. I haven't sent anything to the Librarian."


HISTORY = defaultdict(lambda: deque(maxlen=4))
LOCK = threading.RLock()


def _trace(panel, action, explanation, output, inputs=None):
    """One panel_trace row, same shape as the legacy lane's (main.py).

    Transparency rule (Josh): every lane — concierge included — reports
    which panel acted and what it produced. Both `functioning` (legacy
    panel_trace key) and `functioning_explanation` (LibraryStep key) are
    emitted so either consumer renders it.
    """
    return {"panel": panel, "action": action,
            "functioning": explanation, "functioning_explanation": explanation,
            "input_data": inputs or {}, "output_data": output}


def respond(desk, text, owner="jarvis", key=None, force=False, emit=None):
    if text and text.strip() and hasattr(desk, "note_access"):
        desk.note_access()
    work, text, chat_only = request_mode(text.strip(), force)
    if not text:
        return {"final_answer": "What should the Librarian work on?" if work
                else "What would you like to talk about?"}
    if work:
        return submit(desk, text, owner, key)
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
    # Hold the lock across read+answer+append so concurrent chat requests
    # cannot snapshot the same history and append out of order.
    with LOCK:
        prior = "\n".join(HISTORY[owner])
        answer = direct_reply(prior + "\nUser: " + text, emit)
        HISTORY[owner].extend(("User: " + text[:400], "Jarvis: " + answer[:400]))
    return {"final_answer": answer,
            "panel_trace": [_trace("jarvis", "chat",
                                   "Jarvis answered on the conversation lane (no panel dispatched).",
                                   {"answer": answer[:400]}, {"input": text})]}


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
    if job.get("status") == "done":
        message = "That work already completed. I've kept the earlier result."
    elif job.get("retry_of"):
        message = ("That earlier attempt ended without completing, so I've "
                   "sent it to the Librarian again. We can keep talking.")
    else:
        message = "I’ve sent that to the Librarian. We can keep talking."
    return {"job": job["id"], "final_answer": message,
            "panel_trace": [
                _trace("jarvis", "route_work",
                       "The user explicitly assigned a task to the Librarian.",
                       {"answer": message[:400]}, {"input": text}),
                _trace("librarian", "enqueue_job",
                       "The Desk enqueued the job for the Librarian; it runs async and reports back.",
                       {"job": job["id"], "status": job.get("status"),
                        "retry_of": job.get("retry_of") or None}, {"input": text})]}
