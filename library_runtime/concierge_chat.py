"""Concierge conversation state: the live prompt-context window, the
persisted drawer log, and the ledger memory of every exchange.

Split out of concierge.py on 2026-12-24. HISTORY/LOCK are process-wide;
the drawer log (library/chat_history.json) survives restarts and is
restored into HISTORY at import time.
"""
import os
import threading
import time
from collections import defaultdict, deque
from pathlib import Path


# Live prompt-context window. 4 records (2 exchanges) meant the Librarian
# forgot anything older than two turns and confabulated the gap — Operator's
# "it forgets what it said almost immediately" complaint, 2026-12-19.
# 24 records = 12 exchanges, and a 1200-char cap keeps real sentences
# intact instead of cutting messages mid-word at 400 chars.
HISTORY_MAX_MESSAGES = int(os.environ.get("LIBRARY_CHAT_HISTORY_MAX", "24"))
TURN_TEXT_CAP = 1200
HISTORY = defaultdict(lambda: deque(maxlen=HISTORY_MAX_MESSAGES))
LOCK = threading.RLock()


# F4 — the chat drawer persists. Every exchange is stored per target
# (jarvis / librarian) in library/chat_history.json so the conversation
# survives a reload and a restart. The ledger folio filed by _remember is
# the durable record; this log is the readable drawer history the desk
# re-renders, and it carries the folio id so the desk can show where each
# answer was filed.
CHAT_MAX_MESSAGES = 60


def _chat_store():
    from .json_store import JsonStore
    home = os.environ.get("LIBRARY_HOME") or str(Path(__file__).resolve().parents[1])
    return JsonStore(Path(home) / "library" / "chat_history.json")


def chat_log(owner):
    """The persisted drawer history for one target (list of readable records)."""
    try:
        data = _chat_store().read(default={})
    except Exception:
        return []
    log = data.get(owner) if isinstance(data, dict) else None
    return list(log) if isinstance(log, list) else []


def _persist_turn(owner, question, answer, folio_id=None):
    """Store one exchange in the per-target drawer log (atomic, bounded).

    Best effort: the ledger folio is the durable record, so a drawer-log
    failure never loses or breaks the answer.
    """
    ts = time.strftime("%Y-%m-%dT%H:%M:%S")
    records = [
        {"role": "user", "sender": None, "text": question[:TURN_TEXT_CAP], "ts": ts},
        {"role": "assistant",
         "sender": "Concierge" if owner == "jarvis" else "Librarian",
         "text": answer[:TURN_TEXT_CAP], "folio_id": folio_id, "ts": ts},
    ]
    try:
        def mut(cur):
            if not isinstance(cur, dict):
                cur = {}
            log = list(cur.get(owner, []))
            log.extend(records)
            cur[owner] = log[-CHAT_MAX_MESSAGES:]
            return cur
        _chat_store().update(mut, default={})
    except Exception:
        pass


def load_chat_history():
    """Restore the prompt-context deque from the persisted drawer log at
    startup, so Jarvis and the Librarian continue the conversation they show."""
    for owner in ("jarvis", "librarian"):
        log = chat_log(owner)
        if not log:
            continue
        lines = []
        for rec in log[-HISTORY_MAX_MESSAGES:]:
            text = str(rec.get("text", ""))[:TURN_TEXT_CAP]
            if rec.get("role") == "user":
                lines.append("User: " + text)
            else:
                sender = rec.get("sender") or ("Concierge" if owner == "jarvis" else "Librarian")
                lines.append(f"{sender}: " + text)
        if lines:
            with LOCK:
                HISTORY[owner].extend(lines)


try:
    load_chat_history()
except Exception:
    pass

def _trace(panel, action, explanation, output, inputs=None):
    """One panel_trace row, same shape as the legacy lane's (main.py).

    Transparency rule (Operator): every lane — concierge included — reports
    which panel acted and what it produced. Both `functioning` (legacy
    panel_trace key) and `functioning_explanation` (LibraryStep key) are
    emitted so either consumer renders it.
    """
    return {"panel": panel, "action": action,
            "functioning": explanation, "functioning_explanation": explanation,
            "input_data": inputs or {}, "output_data": output}


def _note_model_error(desk, reason):
    """R2 error trigger: a degraded answer wakes the Librarian's model
    check, so the Library re-checks which models are actually available
    within ~2 minutes instead of waiting for the daily floor. Never fatal."""
    try:
        catalog = getattr(getattr(desk, "lib", None), "catalog", None)
        if catalog is not None:
            catalog.note_error(reason)
    except Exception:
        pass


def _remember(desk, owner, question, answer, degraded=False):
    """File a real conversation into the ledger as a folio.

    A conversation that is never written is a conversation that never
    happened — the ledger is the library's only memory.
    Best effort: a ledger failure must never lose or break the answer.
    """
    try:
        lib = getattr(desk, "lib", None)
        memory = getattr(lib, "memory", None)
        if memory is None or not hasattr(memory, "create_entry"):
            return None
        entry = memory.create_entry(
            user_prompt=question[:2000],
            session_id=f"{owner}-chat",
            session_name="Conversation",
            title=f"Conversation with the operator ({owner}): {question.strip()[:60]}",
        )
        entry.add_step(
            panel_id=owner,
            action="chat",
            input_data={"question": question[:2000]},
            functioning_explanation=(
                "The local model did not answer after two tries; the "
                "fallback was recorded as degraded."
                if degraded else
                f"{owner.capitalize()} answered the conversation directly."
            ),
            output_data={"answer": answer[:4000]},
        )
        entry.complete(answer[:4000], tags=[f"{owner}-conversation"])
        if degraded:
            entry.status = "degraded"
        memory.save_entry(entry)
        return entry.id
    except Exception:
        return None

