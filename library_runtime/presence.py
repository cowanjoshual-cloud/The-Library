"""A3 — Presence lamp truth.

The lamp on the second floor (and the big lamp in the office) used to guess
its state client-side from a couple of status fields. A3 makes the lamp *truth*:
one server-side derivation that reads the library's real signals and says both
**what** the lamp is and **why**:

* the Librarian's heartbeat state (A1) — idle / tending / deep, with its own
  reason line;
* panel activity from ``library/activity/_state.json`` — panels currently
  running, and panels that ran within the recent window ("soul ran 4m ago");
* open letters awaiting a reply;
* jobs running / queued, the desk phase, the pause file.

The result is a small snapshot served on ``/api/presence`` and folded into
``/api/jarvis/status`` as ``presence``:

    {
      "state": "idle" | "managing" | "deep",
      "label": "At the desk — ready for a quick chat",
      "reason": "primary why-line",
      "reasons": ["every contributing why-line, strongest first"],
      "panels": {"active": [...], "recent": [{"panel", "mins_ago"}, ...]},
      "signals": {...},
      "heartbeat": {"state", "interval_s", "next_beat_in_s", "beat_count"},
      "derived_at": "2026-12-15T01:25:00",
    }

Rules (strongest wins):

1. desk paused            -> idle      ("the library is resting")
2. job running, deep phase -> deep
3. job running / queued    -> managing
4. heartbeat state          -> its state (tending/deep)
5. tasks await a verdict    -> managing
6. a panel is running       -> managing
7. letters await a reply    -> managing
8. otherwise                -> idle

A panel that merely ran recently never *forces* managing on its own — but when
the rest is quiet it lifts the lamp from idle to managing, and it always
appears in the reasons so the tooltip can say "soul ran 4m ago".

Every read is defensive: a missing activity file, a broken timestamp or a
heartbeat that hasn't beaten yet degrades gracefully — the lamp never lies by
crashing.
"""
from __future__ import annotations

import datetime as dt
import re
import time
from typing import Any, Dict, List, Optional, Tuple

# A panel that ran within this many minutes counts as "recently tended".
RECENT_WINDOW_MIN = 30

STATE_LABELS = {
    "idle": "At the desk — ready for a quick chat",
    "managing": "Tending the library — pausable, come chat soon",
    "deep": "Deep work — it will take a while to step away",
}

DEEP_RE = re.compile(r"deep|consolidat|compil|research|index|distill|synthes", re.I)
TENDING_RE = re.compile(r"tending|reply|letter|audit|maint|queue|dispatch|writing", re.I)


def _minutes_ago(ts: str) -> Optional[float]:
    """Minutes since a ``%Y-%m-%dT%H:%M:%S`` local timestamp; None if broken."""
    try:
        when = dt.datetime.strptime(str(ts), "%Y-%m-%dT%H:%M:%S")
    except (ValueError, TypeError):
        return None
    delta = (dt.datetime.now() - when).total_seconds() / 60.0
    return max(0.0, round(delta, 1)) if delta >= 0 else None


def _when_label(mins: float) -> str:
    if mins < 1:
        return "just now"
    if mins < 60:
        return f"{int(round(mins))}m ago"
    hours = mins / 60.0
    if hours < 48:
        return f"{int(round(hours))}h ago"
    return f"{int(round(hours / 24))}d ago"


def panel_truth() -> Tuple[List[str], List[Dict[str, Any]]]:
    """(panels running now, panels that ran recently) from the activity state.

    Reads ``library/activity/_state.json`` through the activity module; any
    failure degrades to (``[]``, ``[]``) — the lamp simply says less.
    """
    active: List[str] = []
    recent: List[Dict[str, Any]] = []
    try:
        from library_runtime import activity
        state = activity.get_state() or {}
    except Exception:
        return active, recent
    if not isinstance(state, dict):
        return active, recent
    for pid, st in state.items():
        if not isinstance(st, dict) or pid.startswith("_"):
            continue
        status = str(st.get("status") or "")
        if status == "running":
            active.append(pid)
        mins = _minutes_ago(st.get("updated") or "")
        if mins is not None and mins <= RECENT_WINDOW_MIN:
            recent.append({"panel": pid, "mins_ago": mins, "status": status})
    recent.sort(key=lambda r: r["mins_ago"])
    return active, recent


def _signals(desk) -> Dict[str, Any]:
    """Real signals from the desk — heartbeat's own view when available."""
    hb = getattr(desk, "heartbeat", None)
    if hb is not None:
        try:
            return hb.signals()
        except Exception:
            pass
    # Fallback: read the desk directly (same shape as Heartbeat.signals).
    try:
        from library_runtime.jobs import OPEN_STATUSES
        queued = sum(1 for j in desk.jobs() if j.get("status") in OPEN_STATUSES)
    except Exception:
        queued = 0
    try:
        phase = str(desk.phase or "")
    except Exception:
        phase = ""
    try:
        letters = 0
        from .letters import summary as letters_summary
        _ls = letters_summary()
        letters = int(_ls.get("pending", _ls.get("unread", 0)))
    except Exception:
        letters = 0
    try:
        paused = desk.pause_file.exists()
    except Exception:
        paused = False
    try:
        vq = getattr(desk, "verification", None)
        verifs = int(vq.pending_count()) if vq is not None else 0
    except Exception:
        verifs = 0
    return {
        "running": bool(getattr(desk, "running", False)),
        "phase": phase,
        "queued": queued,
        "pending_verifications": verifs,
        "pending_letters": letters,
        "paused": paused,
    }


def snapshot(desk) -> Dict[str, Any]:
    """The library's presence truth right now: state + why + signals."""
    sig = _signals(desk)
    active, recent = panel_truth()

    # Heartbeat truth (A1), when the heartbeat has beaten at least once.
    hb_state: Optional[str] = None
    hb_info: Dict[str, Any] = {}
    hb = getattr(desk, "heartbeat", None)
    if hb is not None:
        try:
            st = hb.status()
            hb_state = st.get("state")
            last = st.get("last_beat") or {}
            hb_info = {
                "state": hb_state,
                "interval_s": st.get("interval_s"),
                "beat_count": st.get("beat_count"),
                "next_beat_in_s": last.get("next_beat_in_s"),
                "reason": last.get("reason"),
                "consecutive_errors": st.get("consecutive_errors", 0),
            }
        except Exception:
            hb_info = {}

    reasons: List[str] = []
    state = "idle"

    if sig.get("paused"):
        state = "idle"
        reasons.append("desk paused — the library is resting")
    else:
        phase = sig.get("phase") or ""
        if sig.get("running"):
            if DEEP_RE.search(phase):
                state = "deep"
                reasons.append(f"deep work in progress ({phase})")
            else:
                state = "managing"
                reasons.append(f"a job is running ({phase or 'unnamed phase'})")
        elif hb_state in ("deep", "tending"):
            # The heartbeat already weighed every signal — trust its pulse.
            # The heartbeat says idle/tending/deep; the lamp says idle/
            # managing/deep — "tending" is the lamp's "managing".
            state = "managing" if hb_state == "tending" else "deep"
            if hb_info.get("reason"):
                reasons.append(str(hb_info["reason"]))
            else:
                reasons.append(f"the Librarian's pulse says {hb_state}")
        elif (sig.get("queued") or 0) > 0:
            state = "managing"
            reasons.append(f"{sig['queued']} job(s) queued")
        elif (sig.get("pending_verifications") or 0) > 0:
            state = "managing"
            n = sig["pending_verifications"]
            reasons.append(f"{n} task{'s' if n != 1 else ''} await a verdict")
        elif (sig.get("pending_letters") or 0) > 0:
            state = "managing"
            n = sig["pending_letters"]
            reasons.append(f"{n} letter{'s' if n != 1 else ''} await a reply")

    # Panel truth: running panels always speak; recent panels lift a quiet lamp.
    for pid in active:
        reasons.append(f"the {pid} panel is running")
    if active and state == "idle":
        state = "managing"
    elif state == "idle" and recent:
        top = recent[0]
        reasons.append(
            f"{top['panel']} ran {_when_label(top['mins_ago'])}"
            + (f" ({len(recent)} panels tended recently)" if len(recent) > 1 else ""))
        state = "managing"
    elif recent and state != "idle":
        top = recent[0]
        reasons.append(f"{top['panel']} ran {_when_label(top['mins_ago'])}")

    # A panel that errored recently is worth saying even under a busier lamp.
    for r in recent:
        if r.get("status") == "error":
            reasons.append(f"the {r['panel']} panel last errored {_when_label(r['mins_ago'])}")
            break

    # A failing pulse is the most important why-line of all: the lamp
    # must never look calm while the heartbeat thread is erroring.
    consec = hb_info.get("consecutive_errors") or 0
    if consec:
        reasons.insert(0, f"the Librarian's pulse is failing ({consec} beat(s) in a row)")

    if not reasons:
        reasons.append("the library is quiet — the librarian is at the desk")

    return {
        "state": state,
        "label": STATE_LABELS.get(state, STATE_LABELS["idle"]),
        "reason": reasons[0],
        "reasons": reasons,
        "panels": {"active": active, "recent": recent},
        "signals": {k: v for k, v in sig.items() if k != "running_job"},
        "heartbeat": hb_info,
        "derived_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }