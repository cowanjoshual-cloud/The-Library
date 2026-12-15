"""A1 — The Librarian's self-modulating heartbeat.

The heartbeat is the Librarian's pulse. A background thread wakes on its own
interval, reads the *real* state of the library (running job, queue, phase,
panel activity, pending letters, pause file), chooses a state — idle, tending
or deep — and picks the next interval from it:

    idle    -> quick beat   (LIBRARY_HEARTBEAT_IDLE,   default 60s)
    tending -> steady beat  (LIBRARY_HEARTBEAT_TENDING, default 300s)
    deep    -> slow beat    (LIBRARY_HEARTBEAT_DEEP,   default 900s)

Deep work should not be interrupted by a fast pulse; an idle library should
check in often so the lamp, the log and the day-books stay alive.

Every beat is appended to ``heartbeat.jsonl`` under the library storage dir:
timestamp, state, previous state, chosen interval, why, and the signals that
produced them — so the modulation is inspectable after the fact. The latest
snapshot is served on ``/api/heartbeat`` and folded into ``/api/jarvis/status``
so the presence lamp can show *why* it glows the way it does.

The heartbeat never does heavy work itself: it observes, logs, and notes
transitions. Actual work stays in the Desk queue and the idle agenda.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

DEEP_RE = re.compile(r"deep|consolidat|compil|research|index|distill|synthes", re.I)
TENDING_RE = re.compile(r"tending|reply|letter|audit|maint|queue|dispatch|writing", re.I)

STATE_INTERVALS = {
    "idle": ("LIBRARY_HEARTBEAT_IDLE", 60.0),
    "tending": ("LIBRARY_HEARTBEAT_TENDING", 300.0),
    "deep": ("LIBRARY_HEARTBEAT_DEEP", 900.0),
}


def _env_interval(name: str, default: float) -> float:
    try:
        v = float(os.getenv(name, ""))
        if v > 0:
            return v
    except (TypeError, ValueError):
        pass
    return default


class Heartbeat:
    """Self-modulating pulse for the Librarian. Safe to start/stop once."""

    def __init__(self, desk, beat_path: Optional[str] = None):
        self.desk = desk
        base = Path(desk.lib.memory.storage_dir)
        self.beat_path = Path(beat_path) if beat_path else base / "heartbeat.jsonl"
        self.lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.state = "idle"
        self.prev_state = None
        self.interval = _env_interval(*STATE_INTERVALS["idle"])
        self.last_beat: Optional[Dict[str, Any]] = None
        self.beat_count = 0
        self.started_at = None
        self._transitions: List[Dict[str, Any]] = []

    # ------------------------------------------------------------------ state

    def signals(self) -> Dict[str, Any]:
        """Real signals from the desk, read without holding the desk lock."""
        desk = self.desk
        try:
            jobs = desk.jobs()
        except Exception:
            jobs = []
        from jobs import OPEN_STATUSES
        queued = sum(1 for j in jobs if j.get("status") in OPEN_STATUSES)
        running = desk.running
        phase = str(desk.phase or "")
        try:
            letters = 0
            from .letters import summary as letters_summary
            letters = int(letters_summary().get("pending", 0))
        except Exception:
            letters = 0
        try:
            paused = desk.pause_file.exists()
        except Exception:
            paused = False
        return {
            "running": bool(running),
            "running_job": running,
            "phase": phase,
            "queued": queued,
            "pending_letters": letters,
            "paused": paused,
            "worker_alive": bool(desk.thread and desk.thread.is_alive()),
        }

    def derive_state(self, sig: Dict[str, Any]) -> tuple:
        """(state, reason) from the signals. Deep beats slow; idle beats quick."""
        if sig.get("paused"):
            return "idle", "desk paused — the library is resting; a quick beat keeps the lamp honest"
        if sig.get("running"):
            phase = sig.get("phase") or ""
            if DEEP_RE.search(phase):
                return "deep", f"deep work in progress ({phase}) — slow the pulse so the work is not rushed"
            if TENDING_RE.search(phase) or (sig.get("queued") or 0) > 0:
                return "tending", f"tending the library ({phase or 'jobs in flight'}) — steady pulse"
            return "tending", "a job is running — steady pulse"
        if (sig.get("queued") or 0) > 0:
            return "tending", f"{sig['queued']} job(s) queued — steady pulse"
        if sig.get("pending_letters") > 0:
            return "tending", f"{sig['pending_letters']} letter(s) await a reply — steady pulse"
        return "idle", "the library is quiet — quick beat to keep the pulse honest"

    def choose_interval(self, state: str) -> float:
        return _env_interval(*STATE_INTERVALS.get(state, STATE_INTERVALS["idle"]))

    # -------------------------------------------------------------------- beat

    def beat(self) -> Dict[str, Any]:
        """One pulse: read signals, derive state, choose interval, log it."""
        sig = self.signals()
        state, reason = self.derive_state(sig)
        interval = self.choose_interval(state)
        now = time.time()
        with self.lock:
            self.prev_state = self.state
            self.state = state
            self.interval = interval
            self.beat_count += 1
            transition = self.prev_state is not None and self.prev_state != state
            if transition:
                self._transitions.append(
                    {"ts": now, "from": self.prev_state, "to": state, "beat": self.beat_count})
                self._transitions = self._transitions[-50:]
            record = {
                "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "epoch": round(now, 1),
                "beat": self.beat_count,
                "state": state,
                "prev_state": self.prev_state,
                "transition": transition,
                "interval_s": interval,
                "next_beat_in_s": round(interval, 1),
                "reason": reason,
                "signals": {k: v for k, v in sig.items() if k != "running_job"},
            }
            self.last_beat = record
        self._append(record)
        return record

    def _append(self, record: Dict[str, Any]) -> None:
        try:
            self.beat_path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.beat_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(record, ensure_ascii=False) + "\n")
        except Exception:
            pass  # the pulse must never die over a log write

    def recent(self, limit: int = 20) -> List[Dict[str, Any]]:
        if not self.beat_path.exists():
            return []
        try:
            lines = self.beat_path.read_text(encoding="utf-8").splitlines()[-limit:]
        except OSError:
            return []
        out = []
        for ln in lines:
            try:
                out.append(json.loads(ln))
            except ValueError:
                pass
        return list(reversed(out))

    # ----------------------------------------------------------------- status

    def status(self) -> Dict[str, Any]:
        with self.lock:
            last = dict(self.last_beat) if self.last_beat else None
            if last and last.get("epoch"):
                last["next_beat_in_s"] = round(
                    max(0.0, last["epoch"] + last.get("interval_s", 0) - time.time()), 1)
            return {
                "state": self.state,
                "prev_state": self.prev_state,
                "interval_s": self.interval,
                "beat_count": self.beat_count,
                "started_at": self.started_at,
                "running": self._thread is not None and self._thread.is_alive(),
                "last_beat": last,
                "transitions": list(self._transitions[-10:]),
                "recent": self.recent(5),
            }

    # ----------------------------------------------------------------- thread

    def start(self):
        with self.lock:
            if self._thread and self._thread.is_alive():
                return
            self._stop.clear()
            self.started_at = time.strftime("%Y-%m-%dT%H:%M:%S")
            self._thread = threading.Thread(
                target=self._loop, name="librarian-heartbeat", daemon=True)
            self._thread.start()

    def stop(self, timeout: float = 5.0):
        self._stop.set()
        thread = self._thread
        if thread and thread.is_alive():
            thread.join(timeout=timeout)
        with self.lock:
            self._thread = None

    def _loop(self):
        # First beat right away, then sleep the chosen interval between beats.
        while not self._stop.is_set():
            try:
                record = self.beat()
            except Exception:
                import traceback
                traceback.print_exc()
                record = None
            wait = record["interval_s"] if record else self.interval
            # Wake early on stop; sleep in slices so shutdown stays responsive.
            deadline = time.time() + wait
            while not self._stop.is_set() and time.time() < deadline:
                self._stop.wait(min(2.0, max(0.05, deadline - time.time())))

    # Convenience for the API: module-level getter set by Desk.
    def __repr__(self):  # pragma: no cover
        return f"<Heartbeat state={self.state} interval={self.interval}s beats={self.beat_count}>"