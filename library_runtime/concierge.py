"""Jarvis answers directly unless the user explicitly assigns Librarian work."""
import os
import re
import threading
import time
from collections import defaultdict, deque
from pathlib import Path
from .google_live import chat
from .settings import local_reply_timeout_s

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


def local_reply(desk, system, prompt, num_predict=500):
    """Answer from the Library's own local model (Unsloth Studio lane).

    This is the never-dead fallback: Jarvis and the Librarian must answer
    even when the Google Live lane is unreachable. Returns '' on any
    failure so callers can surface an honest error instead of silence.
    """
    lib = getattr(desk, "lib", None)
    if lib is None:
        return ""
    try:
        gateway = getattr(lib, "gateway", None)
        execute = getattr(gateway, "execute", None) if gateway is not None else None
        params = {
            "prompt": system + "\n\n" + prompt,
            "num_predict": num_predict, "temperature": 0.4,
            # The never-dies fallback lane must fail fast and degrade honestly
            # when Studio's /v1 stalls (observed 2026-12-17: Studio held
            # requests 300s+ and answered 499 while its own agent session
            # monopolised the single llama slot; llama-server itself healthy).
            "timeout_s": local_reply_timeout_s(), "attempts": 1,
        }
        if execute is not None:
            result = execute("library_core", "ai_completion", params)
        else:
            fn = getattr(lib, "_do_ai_completion", None) or getattr(gateway, "_do_ai_completion", None)
            if not fn:
                return ""
            result = fn(params)
    except Exception:
        return ""
    if isinstance(result, dict) and result.get("response"):
        return str(result["response"]).strip()
    return ""


def _librarian_system():
    from pathlib import Path
    from .clock import now_line
    base = ("You are the Librarian of The Library — keeper of memory, director "
            "of the panels, verifier of work. You are speaking directly with "
            "Josh in your office. Answer him yourself, plainly and shortly. "
            "Never claim you sent the question elsewhere; you are the one "
            "being asked. If he assigns work, say what you will do with it.")
    try:
        soul = (Path(__file__).resolve().parents[1] / "LIBRARIAN_SOUL.md").read_text(
            encoding="utf-8").strip()
    except OSError:
        soul = ""
    return base + "\n\n## Clock\n" + now_line() + ("\n\n## Your identity\n" + soul if soul else "")


HISTORY = defaultdict(lambda: deque(maxlen=4))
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
        {"role": "user", "sender": None, "text": question[:400], "ts": ts},
        {"role": "assistant",
         "sender": "Jarvis" if owner == "jarvis" else "Librarian",
         "text": answer[:400], "folio_id": folio_id, "ts": ts},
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
        for rec in log[-4:]:
            text = str(rec.get("text", ""))[:400]
            if rec.get("role") == "user":
                lines.append("User: " + text)
            else:
                sender = rec.get("sender") or ("Jarvis" if owner == "jarvis" else "Librarian")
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

    Transparency rule (Josh): every lane — concierge included — reports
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


def respond(desk, text, owner="jarvis", key=None, force=False, emit=None, direct=False):
    if text and text.strip() and hasattr(desk, "note_access"):
        desk.note_access()
    if direct:
        # The Librarian answering in her own office chat: synchronous, local
        # model, her own history thread. Never an enqueue-and-echo.
        text = text.strip()
        if not text:
            return {"final_answer": "What have you brought me?"}
        folio_id = None
        with LOCK:
            prior = "\n".join(HISTORY["librarian"])
            prompt = (prior + "\n" if prior else "") + "User: " + text
            system = _librarian_system()
            answer = local_reply(desk, system, prompt)
            if not answer:
                # Studio is often briefly busy (model swap, background
                # download); one retry before degrading so a momentary
                # hiccup never decides she is unreachable.
                time.sleep(1.0)
                answer = local_reply(desk, system, prompt)
            degraded = not answer
            if degraded:
                _note_model_error(desk, "librarian chat degraded")
                answer = ("I couldn't reach my model just now, so I can't "
                          "answer this moment — try me again shortly.")
            HISTORY["librarian"].extend(("User: " + text[:400],
                                         "Librarian: " + answer[:400]))
            folio_id = _remember(desk, "librarian", text, answer, degraded=degraded)
            _persist_turn("librarian", text, answer, folio_id=folio_id)
        # Honesty rule: the trace must not claim a real answer when the
        # model never produced one — a fallback reported as "answered
        # directly (local model)" is the library lying to itself.
        explanation = ("The local model did not answer after two tries; the "
                       "Librarian's fallback was recorded as degraded."
                       if degraded else
                       "The Librarian answered directly in her office chat (local model).")
        return {"final_answer": answer,
                "folio_id": folio_id,
                "panel_trace": [_trace("librarian", "chat", explanation,
                                       {"answer": answer[:400],
                                        "degraded": degraded}, {"input": text})]}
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
    folio_id = None
    with LOCK:
        prior = "\n".join(HISTORY[owner])
        try:
            answer = direct_reply(prior + "\nUser: " + text, emit)
        except Exception:
            answer = ""
        if not answer or answer.startswith("I couldn't generate"):
            # Google Live unreachable (dead key/quota/connection): Jarvis
            # still answers, from the Library's own local model.
            _note_model_error(desk, "jarvis voice lane unreachable")
            from .google_live import system_instruction
            local = local_reply(desk, system_instruction(),
                                (prior + "\n" if prior else "") + "User: " + text)
            if local:
                answer = local
            elif not answer:
                answer = ("I couldn't reach my voice lane or my local model "
                          "just now — try me again shortly.")
        HISTORY[owner].extend(("User: " + text[:400], "Jarvis: " + answer[:400]))
        folio_id = _remember(desk, owner, text, answer)
        _persist_turn(owner, text, answer, folio_id=folio_id)
    return {"final_answer": answer,
            "folio_id": folio_id,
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
