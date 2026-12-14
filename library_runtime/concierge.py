"""Jarvis handles conversation. Work leaves this thread immediately."""
import re
import threading
from collections import defaultdict, deque
from .google_live import chat

WORK = re.compile(
    r"\b(?:please\s+)?(?:research|search|browse|fetch|download|look up|look into|investigate|"
    r"verify|audit|check|edit|change|create|build|test|run|execute|organize|remember|save|"
    r"read|open|write|install|update|delete|fix|increase|decrease|rename|resize|turn|"
    r"make|find|show|list|inspect|modify|compare|measure|delegate|ask the librarian|copilot|chatgpt)\b|https?://",
    re.I)
# Questions about the system itself are conversation, not work: transparency is
# a rule, so an inner-workings question must reach Jarvis even when it trips a
# WORK keyword ("what panels do you use" contains no action, but "memory" alone
# would otherwise sweep it into the Librarian queue).
INNER = re.compile(
    r"\b(?:inner[\s-]?workings"
    r"|how\s+(?:do|does)\s+(?:you|the\s+library|this\s+library|it)\s+work"
    r"|what\s+panels"
    r"|who\s+are\s+you|what\s+are\s+you\b"
    r"|what\s+model\s+(?:are|is|backs|runs)\s+you"
    r"|how\s+(?:are|is)\s+you\s+(?:built|made|put\s+together|set\s+up)"
    r"|your\s+(?:architecture|soul|inner)"
    r"|how\s+does\s+your\s+(?:memory|code|design|architecture)\s+work"
    r"|what\s+(?:is|are)\s+the\s+library\b"
    r"|tell\s+me\s+about\s+yourself|explain\s+yourself)\b",
    re.I)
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
    text = text.strip()
    low = text.lower().rstrip("?.!")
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
    chat_only = low.startswith("/chat ")
    if chat_only or low.startswith("/work "):
        force = low.startswith("/work ")
        text = text[6:].strip()
    if not chat_only and not INNER.search(text) and (force or WORK.search(text) or re.search(
            r"\b(?:today|current|latest|yesterday|my files|memory|papers|codebase|on my|bigger|smaller|color|colou?r|again)\b", low)):
        return submit(desk, text, owner, key)
    # Hold the lock across read+answer+append so concurrent chat requests
    # cannot snapshot the same history and append out of order.
    with LOCK:
        prior = "\n".join(HISTORY[owner])
        answer = chat(prior + "\nUser: " + text, emit)
        if not chat_only and answer.strip(" .!").upper() == "WORK":
            return submit(desk, text, owner, key)
        HISTORY[owner].extend(("User: " + text[:400], "Jarvis: " + answer[:400]))
    return {"final_answer": answer,
            "panel_trace": [_trace("jarvis", "chat",
                                   "Jarvis answered on the conversation lane (no panel dispatched).",
                                   {"answer": answer[:400]}, {"input": text})]}


def submit(desk, text, owner, key):
    job = desk.enqueue(text, owner, key=key)
    if job.get("status") == "done":
        message = "That work already completed. I've kept the earlier result."
    elif job.get("retry_of"):
        message = ("That earlier attempt ended without completing, so I've "
                   "sent it to the Librarian again. We can keep talking.")
    else:
        message = "I’ve sent that to the Librarian. We can keep talking."
    marker = f"[job {job['id']}]"
    with LOCK:
        if marker not in " ".join(HISTORY[owner]):
            HISTORY[owner].extend(("User: " + text[:400], "Jarvis: " + marker + " " + message))
    return {"job": job["id"], "final_answer": message,
            "panel_trace": [
                _trace("jarvis", "route_work",
                       "Jarvis classified this as work and handed it to the Librarian's Desk queue.",
                       {"answer": message[:400]}, {"input": text}),
                _trace("librarian", "enqueue_job",
                       "The Desk enqueued the job for the Librarian; it runs async and reports back.",
                       {"job": job["id"], "status": job.get("status"),
                        "retry_of": job.get("retry_of") or None}, {"input": text})]}
