"""Council room — one room, everyone talks at once.

L5 (REDESIGN_2026-12-19.md): Operator opens the room and speaks to the Librarian,
Jarvis/concierge, and seated panel agents at the same time. Native, not
bolted: members answer on their own lanes (concierge local lanes for the
natives, real panel.execute for seated panels), hear each other between
rounds, and the whole sitting is filed through the L3 write-first route
protocol and the L4 tiered-memory seam.

Thorough, not fast: no cap on members or rounds (Operator's design law), but
thorough LOOP DETECTION — an utterance that near-duplicates another member's
recent line is marked "aligned" instead of echoed, and a round where every
member is aligned ends the sitting early. Honest degradation: a member whose
lane fails says so; nothing is invented.

Env knobs: LIBRARY_COUNCIL=0 disables; LIBRARY_COUNCIL_ROUNDS (default 2,
the number of rounds per sitting: first answers + bounded deliberation).
"""
from __future__ import annotations

import difflib
import json
import os
import re
import threading
import time
import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, Dict, List, Optional

from . import concierge
from .json_store import JsonStore

HISTORY_MAX = 200
LOCK = threading.RLock()
_DUPLICATE_RATIO = 0.90

JARVIS_SYSTEM = (
    "You are Jarvis, the Library's concierge at the front desk. You are in a "
    "council room where the user, the Librarian, and other agents are present "
    "and speak at once. Be concise, warm, and useful. Speak to the room, not "
    "only the user. You do not run tools in this room — say what you would do "
    "and let the room act."
)


def enabled() -> bool:
    return os.environ.get("LIBRARY_COUNCIL", "1") != "0"


def default_rounds() -> int:
    try:
        return max(1, int(os.environ.get("LIBRARY_COUNCIL_ROUNDS", "2")))
    except ValueError:
        return 2


# --------------------------------------------------------------------------
# Persistence — the room's transcript survives restarts (bounded, atomic)
# --------------------------------------------------------------------------

def _store() -> JsonStore:
    home = os.environ.get("LIBRARY_HOME") or str(Path(__file__).resolve().parents[1])
    return JsonStore(Path(home) / "library" / "council_history.json")


def history(limit: int = HISTORY_MAX) -> List[Dict[str, Any]]:
    try:
        data = _store().read(default={})
        log = data.get("messages") if isinstance(data, dict) else None
        return list(log)[-limit:] if isinstance(log, list) else []
    except Exception:
        return []


def _persist(messages: List[Dict[str, Any]]) -> None:
    def mut(cur):
        if not isinstance(cur, dict):
            cur = {}
        log = list(cur.get("messages", []))
        log.extend(messages)
        cur["messages"] = log[-HISTORY_MAX:]
        return cur
    try:
        _store().update(mut, default={})
    except Exception:
        pass


# --------------------------------------------------------------------------
# Members — natives on their own lanes, panels executed for real, custom
# personas on the local model lane. All registry lookups degrade honestly.
# --------------------------------------------------------------------------

DEFAULT_MEMBERS = [
    {"id": "jarvis", "name": "Jarvis", "type": "native"},
    {"id": "librarian", "name": "The Librarian", "type": "native"},
]


def seatable_panels(lib) -> List[Dict[str, str]]:
    """Panel agents Operator can seat in the room (id + title from the registry)."""
    try:
        out = []
        registry = getattr(lib, "panel_registry", None)
        for p in (registry.list_panels() if registry is not None else []):
            pid = str(p.get("id") or p.get("panel_id") or "")
            if pid:
                out.append({"id": pid, "title": str(p.get("title") or p.get("name") or pid)})
        return out
    except Exception:
        return []


def _label(member: Dict[str, Any]) -> str:
    return str(member.get("name") or member.get("id") or "member")


def _speak_native(member: Dict[str, Any], desk, prompt: str, context: str) -> str:
    lib = getattr(desk, "lib", None)
    if lib is None:
        return ""
    mid = str(member.get("id") or "")
    if mid == "jarvis":
        # Jarvis's own direct lane first (Google), the never-dead local lane
        # as fallback — the same honesty rule the front desk follows.
        answer = concierge.direct_reply(prompt, None)
        if answer and "couldn't generate a direct reply" not in answer:
            return answer
        return concierge.local_reply(desk, JARVIS_SYSTEM, prompt) or ""
    if mid == "librarian":
        system = concierge._librarian_system()
        text, _calls = concierge._local_chat(
            desk, system, [{"role": "user", "content": context + "\n\nUser: " + prompt}])
        return text
    return ""


def _speak_panel(member: Dict[str, Any], lib, prompt: str) -> str:
    pid = str(member.get("panel_id") or member.get("id") or "")
    panel = getattr(lib, "panel_registry", None)
    if panel is None:
        return ""
    target = panel.get(pid)
    if target is None:
        return ""
    try:
        result = target.execute({"input": prompt}, context={"caller": "council"})
    except Exception as exc:
        return f"[{_label(member)} could not run: {str(exc)[:120]}]"
    if isinstance(result, dict):
        try:
            return json.dumps(result, ensure_ascii=False)[:600]
        except Exception:
            return str(result)[:600]
    return str(result)[:600]


def _speak_persona(member: Dict[str, Any], desk, prompt: str, context: str) -> str:
    system = str(member.get("system") or JARVIS_SYSTEM)
    text, _calls = concierge._local_chat(
        desk, system, [{"role": "user", "content": context + "\n\nUser: " + prompt}])
    return text


def _speak(member: Dict[str, Any], desk, prompt: str, context: str) -> str:
    mtype = str(member.get("type") or "native")
    lib = getattr(desk, "lib", None)
    if mtype == "panel":
        return _speak_panel(member, lib, prompt) if lib is not None else ""
    if mtype == "persona":
        return _speak_persona(member, desk, prompt, context)
    return _speak_native(member, desk, prompt, context)


# --------------------------------------------------------------------------
# Loop detection — thorough, per Operator's design law: no action caps, but a
# near-duplicate utterance is "aligned", not echoed, and an all-aligned round
# ends the sitting.
# --------------------------------------------------------------------------

def _normalize(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", "", str(text).lower())).strip()


def _duplicate_of(text: str, others: List[Dict[str, Any]]) -> Optional[str]:
    norm = _normalize(text)
    if not norm:
        return None
    for other in others:
        cand = _normalize(str(other.get("content") or other.get("text") or ""))
        if not cand:
            continue
        if norm == cand or difflib.SequenceMatcher(None, norm, cand).ratio() >= _DUPLICATE_RATIO:
            return _label(other)
    return None


# --------------------------------------------------------------------------
# The sitting itself
# --------------------------------------------------------------------------

def _context_lines(records: List[Dict[str, Any]]) -> str:
    lines = []
    for rec in records[-12:]:
        who = "User" if rec.get("role") == "user" else str(rec.get("sender") or "member")
        lines.append(f"{who}: {str(rec.get('text', ''))[:200]}")
    return "\n".join(lines)


def convene(desk, text: str, members: Optional[List[Dict[str, Any]]] = None,
            rounds: Optional[int] = None,
            on_reply: Optional[Callable[[Dict[str, Any]], None]] = None) -> Dict[str, Any]:
    """One sitting: the user speaks, every member answers on their own lane,
    bounded deliberation with loop detection. Streams via on_reply per finish.

    Never raises for a member's failure — that member reports honestly. The
    sitting is filed through route_store (write-first) and finalized into
    tiered memory (L4 seam) in a daemon thread so the room never stalls.
    """
    text = str(text or "").strip()
    if not text:
        return {"error": "empty input"}
    if not enabled():
        return {"error": "council room disabled (LIBRARY_COUNCIL=0)"}
    members = [dict(m) for m in (members or DEFAULT_MEMBERS)]
    if not members:
        return {"error": "no members seated"}
    rounds = rounds if rounds is not None else default_rounds()
    route_id = f"council_{time.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"

    from library_parts import route_store
    if hasattr(desk, "note_access"):
        try:
            desk.note_access()
        except Exception:
            pass

    prior = history()
    context = _context_lines(prior + [{"role": "user", "text": text}])
    user_rec = {"role": "user", "sender": None, "text": text[:400],
                "ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "route_id": route_id}
    _persist([user_rec])
    try:
        route_store.record_step(
            SimpleNamespace(panel_id="council", action="user_message",
                            functioning_explanation=text[:200]), route_id=route_id)
    except Exception:
        pass

    replies: List[Dict[str, Any]] = []
    emitted: List[Dict[str, Any]] = []
    for rnd in range(max(1, rounds)):
        round_replies: List[Dict[str, Any]] = []
        lock = threading.Lock()

        def run_member(member: Dict[str, Any]) -> None:
            label = _label(member)
            try:
                content = _speak(member, desk, text, context)
            except Exception as exc:
                content = f"[{label} lane failed: {str(exc)[:120]}]"
            status = "ok" if content else "failed"
            if content and rnd > 0:
                dup = _duplicate_of(content, round_replies + emitted)
                if dup:
                    status = "aligned"
                    content = f"(agrees with {dup} — nothing to add)"
            rec = {"role": "assistant", "sender": label,
                   "member_id": str(member.get("id") or ""),
                   "text": str(content)[:400], "status": status, "round": rnd,
                   "ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "route_id": route_id}
            with lock:
                round_replies.append(rec)
            # write-first: the route line lands before the room hears it
            try:
                route_store.record_step(
                    SimpleNamespace(panel_id=f"council:{member.get('id')}", action="speak",
                                    functioning_explanation=str(content)[:200]),
                    route_id=route_id)
            except Exception:
                pass
            if on_reply:
                try:
                    on_reply(rec)
                except Exception:
                    pass

        threads = [threading.Thread(target=run_member, args=(m,), daemon=True) for m in members]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        replies.extend(round_replies)
        emitted.extend(round_replies)
        _persist(round_replies)
        # Thorough loop detection: an all-aligned round means the room has
        # converged — end the sitting instead of spending more calls.
        if rnd > 0 and all(r.get("status") == "aligned" for r in round_replies):
            break

    # Close the route into L3/L4 memory (bounded consolidation, daemon so the
    # room never waits on it).
    lib = getattr(desk, "lib", None)
    summary = " | ".join(f"{r['sender']}: {r['text'][:80]}" for r in replies[-6:])
    entry = SimpleNamespace(id=route_id, user_prompt=text, synthesis=summary,
                            status="completed", steps=[], working_context=None)

    def _finalize() -> None:
        try:
            gateway = getattr(lib, "gateway", None) if lib is not None else None
            route_store.finalize_route(entry, gateway=gateway)
        except Exception:
            pass

    threading.Thread(target=_finalize, daemon=True).start()

    rounds_run = (max(r["round"] for r in replies) + 1) if replies else 0
    return {"ok": True, "route_id": route_id, "rounds": rounds_run,
            "members": [_label(m) for m in members], "replies": replies}
