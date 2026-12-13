"""Jarvis handles conversation. Work leaves this thread immediately."""
import re
import threading
from collections import defaultdict, deque
from .models import ask, assigned

WORK = re.compile(
    r"\b(?:please\s+)?(?:research|search|browse|fetch|download|look up|look into|investigate|"
    r"verify|audit|check|edit|change|create|build|test|run|execute|organize|remember|save|"
    r"read|open|write|install|update|delete|fix|increase|decrease|rename|resize|turn|"
    r"make|find|show|list|inspect|modify|compare|measure|delegate|ask the librarian)\b|https?://",
    re.I)
HISTORY = defaultdict(lambda: deque(maxlen=4))
LOCK = threading.Lock()


def respond(desk, text, owner="jarvis", key=None, force=False):
    text = text.strip()
    low = text.lower().rstrip("?.!")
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
    if low in ("hi", "hello", "hey", "hello jarvis", "hey jarvis", "are you there"):
        return {"final_answer": "I'm here. What would you like to do?"}
    with LOCK:
        prior = "\n".join(HISTORY[owner])
    prompt = ("You are Jarvis, the Library concierge. Reply briefly to casual chat or simple questions. "
              "For actual work, live facts, memory, or any action reply only WORK. Never claim you "
              "performed work.\n" + prior + "\nUser: " + text + "\nJarvis:")
    answer = ask(desk.lib, assigned("jarvis"), prompt, 130, structured=False)
    if not chat_only and answer.upper().startswith("WORK"):
        return submit(desk, text, owner, key)
    with LOCK:
        HISTORY[owner].extend(("User: " + text[:400], "Jarvis: " + answer[:400]))
    return {"final_answer": answer}


def submit(desk, text, owner, key):
    job = desk.enqueue(text, owner, key=key)
    return {"job": job["id"], "final_answer": "I’ve sent that to the Librarian. We can keep talking."}
