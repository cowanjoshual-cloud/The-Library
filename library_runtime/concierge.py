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
HISTORY = defaultdict(lambda: deque(maxlen=4))
LOCK = threading.RLock()


def respond(desk, text, owner="jarvis", key=None, force=False, emit=None):
    text = text.strip()
    low = text.lower().rstrip("?.!")
    if low in ("model status", "panel models", "list models", "model assignments"):
        from .audits import summary
        return {"final_answer": summary(desk)}
    if low in ("test models", "refresh models", "benchmark models", "refresh model catalog"):
        from .audits import refresh
        return refresh(desk)
    if low in ("status", "work status", "what are you working on", "what is the librarian doing"):
        last = next((j for j in reversed(desk.jobs()) if j["owner"] == owner and j["result"]), None)
        report = str(last["result"]["final_answer"])[:700] if last else ""
        return {"final_answer": f"{desk.phase}. {report}".strip()}
    if low in ("pause autonomy", "resume autonomy", "pause idle work", "resume idle work"):
        desk.pause(low.startswith("pause"))
        return {"final_answer": "Idle work paused after the current job." if low.startswith("pause")
                else "Idle work resumed."}
    chat_only = low.startswith("/chat ")
    if chat_only or low.startswith("/work "):
        force = low.startswith("/work ")
        text = text[6:].strip()
    if not chat_only and (force or WORK.search(text) or re.search(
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
    return {"final_answer": answer}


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
    return {"job": job["id"], "final_answer": message}
