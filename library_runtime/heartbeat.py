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

A2/A8 — the pulse writes itself into the typed memory ledger
(``memory_records.jsonl``), so the library's own state becomes real memory:

* a **state transition** files a *pulse-state* claim (claim_key
  ``heartbeat.pulse_state``); the previous active claim is superseded, so
  exactly one active claim always tells the library's current pulse;
* every ``LIBRARY_HEARTBEAT_MEM_EVERY`` beats (default 20) a **pulse note**
  is filed as an observation.

Both are evidence-linked to the beat's line in ``heartbeat.jsonl`` and show up
on the LEDGER shelf and in the day-books. A ledger failure never kills the
pulse.

The heartbeat never does heavy work itself: it observes, logs, and notes
transitions. Actual work stays in the Desk queue and the idle agenda.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from .continuity import Continuity
from .lane_probe import probe as lane_probe

# Phase-name classification. "Testing models and assigning panels" (the
# catalog audit phase, 91 beats today) matched NEITHER regex, so the pulse
# derived "idle" while the Librarian was demonstrably working — the biggest
# single source of the 33 flapping transitions on 2026-12-17. Every phase the
# Desk actually sets must classify; anything unmatched falls back to tending
# rather than being silently read as quiet.
DEEP_RE = re.compile(r"deep|consolidat|compil|research|index|distill|synthes", re.I)
TENDING_RE = re.compile(r"tending|reply|letter|audit|maint|queue|dispatch|writing|testing|assign|panel|review|plan|tend", re.I)

STATE_INTERVALS = {
    "idle": ("LIBRARY_HEARTBEAT_IDLE", 60.0),
    "tending": ("LIBRARY_HEARTBEAT_TENDING", 300.0),
    "deep": ("LIBRARY_HEARTBEAT_DEEP", 900.0),
}

# A2: the claim_key of the library's "current pulse state" claim. Transition
# writes supersede whatever active claim wears this key, keeping exactly one.
PULSE_CLAIM_KEY = "heartbeat.pulse_state"
PULSE_TAGS = ["heartbeat", "pulse-state"]
NOTE_TAGS = ["heartbeat", "pulse-note"]


def _env_interval(name: str, default: float) -> float:
    from . import settings
    v = settings.env_float(name, default)
    return v if v > 0 else default


def _env_int(name: str, default: int) -> int:
    from . import settings
    v = settings.env_int(name, default)
    return v if v > 0 else default


def _utc_iso(epoch: float) -> str:
    return dt.datetime.fromtimestamp(epoch, dt.timezone.utc).isoformat()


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
        # X4 hysteresis (2026-12-17): a raw state change used to file a pulse
        # claim on the very first differing beat. 33 transitions across 905
        # beats on 2026-12-17 left 43 pulse_state claims — 17% of the ledger —
        # most of them one-beat flaps. A candidate state must now be seen on
        # N consecutive beats (default 3) before it becomes the library's
        # pulse; the first beat of a run records the change as pending.
        self.pending_state: Optional[str] = None
        self.pending_count = 0
        self.confirm_beats = max(1, _env_int("LIBRARY_HEARTBEAT_CONFIRM_BEATS", 3))
        self.interval = _env_interval(*STATE_INTERVALS["idle"])
        self.last_beat: Optional[Dict[str, Any]] = None
        self.beat_count = 0
        self.started_at = None
        self._transitions: List[Dict[str, Any]] = []
        # A2: every mem_every beats, file a pulse note on the memory ledger;
        # state transitions always file (and supersede) a pulse-state claim.
        self.mem_every = _env_int("LIBRARY_HEARTBEAT_MEM_EVERY", 20)
        self.memory_writes: List[Dict[str, Any]] = []
        # Thread supervisor: beat() failures are caught in _loop, counted
        # here, and surfaced via status() — a dead pulse must be visible
        # (presence/API), not just a traceback on the service's stderr.
        self.loop_errors: List[Dict[str, Any]] = []
        self.consecutive_errors = 0
        # A4: verdicts the tend pass filed (recent ones, for /api/heartbeat).
        self.verifications_tended: List[Dict[str, Any]] = []
        # A5: the Librarian's session memory — read/written every beat so the
        # librarian persists across beats and restarts.
        self.continuity = Continuity(str(base / "continuity.json"),
                                     shelves_root=str(base.parent))
        # Line number of the last beat appended — source refs for ledger claims.
        self._beat_lineno = self._count_lines()

    # ------------------------------------------------------------------ state

    def signals(self) -> Dict[str, Any]:
        """Real signals from the desk, read without holding the desk lock."""
        desk = self.desk
        try:
            jobs = desk.jobs()
        except Exception:
            jobs = []
        from library_runtime.jobs import OPEN_STATUSES
        queued = sum(1 for j in jobs if j.get("status") in OPEN_STATUSES)
        running = desk.running
        phase = str(desk.phase or "")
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
        return {
            "running": bool(running),
            "running_job": running,
            "phase": phase,
            "queued": queued,
            "pending_letters": letters,
            "pending_verifications": self._pending_verifications(),
            "paused": paused,
            "worker_alive": bool(desk.thread and desk.thread.is_alive()),
        }

    def _pending_verifications(self) -> int:
        vq = getattr(self.desk, "verification", None)
        if vq is None:
            return 0
        try:
            return int(vq.pending_count())
        except Exception:
            return 0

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
        if (sig.get("pending_verifications") or 0) > 0:
            n = sig["pending_verifications"]
            return "tending", (f"{n} task(s) await the Librarian's verdict — "
                               f"steady pulse")
        if sig.get("pending_letters") > 0:
            return "tending", f"{sig['pending_letters']} letter(s) await a reply — steady pulse"
        return "idle", "the library is quiet — quick beat to keep the pulse honest"

    def choose_interval(self, state: str) -> float:
        return _env_interval(*STATE_INTERVALS.get(state, STATE_INTERVALS["idle"]))

    # -------------------------------------------------------------------- beat

    def beat(self) -> Dict[str, Any]:
        """One pulse: read signals, derive state, choose interval, log it.

        X4 hysteresis: the derived (observed) state must persist on
        ``confirm_beats`` consecutive beats before it is *committed* — the state
        the pulse declares, files a claim for, and modulates its interval by.
        A single differing beat is tracked as pending and never files a
        transition claim (33 transitions / 43 pulse claims on 2026-12-17 were
        mostly one-beat flaps). ``self.state`` stays committed until confirmed;
        the beat log still records the raw observation under ``state`` and the
        committed state under ``committed_state`` so both stay inspectable.
        """
        sig = self.signals()
        observed, reason = self.derive_state(sig)
        now = time.time()
        with self.lock:
            self.beat_count += 1
            # Candidate tracking: a new observed state restarts the count.
            if observed == self.pending_state:
                self.pending_count += 1
            else:
                self.pending_state = observed
                self.pending_count = 1
            confirmed = self.pending_count >= self.confirm_beats
            prev_committed = self.state
            transition = (prev_committed is not None
                          and observed != prev_committed
                          and confirmed)
            if transition:
                # Commit the declared state and restart candidacy from it.
                self.state = observed
                self.pending_state = observed
                self.pending_count = 0
                self._transitions.append(
                    {"ts": now, "from": prev_committed, "to": observed,
                     "beat": self.beat_count})
                self._transitions = self._transitions[-50:]
            # The pulse rate follows the committed state, so it does not flap.
            interval = self.choose_interval(self.state)
            self.prev_state = prev_committed
            self.interval = interval
            record = {
                "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "epoch": round(now, 1),
                "beat": self.beat_count,
                "state": observed,
                "committed_state": self.state,
                "prev_state": prev_committed,
                "transition": transition,
                "pending_state": (self.pending_state
                                  if (not confirmed and self.pending_state != self.state)
                                  else None),
                "pending_beats": self.pending_count if not confirmed else 0,
                "confirm_beats": self.confirm_beats,
                "interval_s": interval,
                "next_beat_in_s": round(interval, 1),
                "reason": reason,
                "signals": {k: v for k, v in sig.items() if k != "running_job"},
            }
            self.last_beat = record
        # Probe every lane each beat, in parallel and bounded. A dark lane is
        # honest pulse data (ok: false + error) — never a stalled beat.
        try:
            record["lanes"] = lane_probe.probe_and_summary()
        except Exception:  # pragma: no cover — probe swallows its own errors
            record["lanes"] = {}
        self._append(record)
        self._remember(record)
        # A4: the tend pass — weigh the verification queue against real job
        # evidence. Letters and ledger entries are the verdict's echo.
        self._tend_verifications()
        # A5: end-of-beat continuity update — the librarian writes down what
        # it was doing, which loops are open, and (sometimes) a note.
        self._tend_continuity(record, sig)
        # A6: dawn delivery of due letters + the daily letter once the
        # compose hour has passed. Never fatal — a letter must not kill
        # the pulse.
        self._tend_daily_letter()
        # A9: the mailbox sweep — junk mail (expedition pings, stale
        # verification notices) gets grouped, summarized and archived.
        # Never fatal — the janitor must not kill the pulse either.
        self._tend_mailbox()
        # A7: the nightly consolidation pass once its hour has passed.
        # Never fatal — the pass must not kill the pulse either.
        self._tend_consolidation()
        # A11: the drift watchdog — runtime/repo/GitHub sync is checked every
        # beat; the safe case (runtime behind, clean) heals itself, and a
        # detached restart follows only when code changed and no job is
        # working. Never fatal — the watchdog must not kill the pulse either.
        self._tend_drift()
        return record

    def _tend_drift(self) -> None:
        from . import deploy_drift
        try:
            deploy_drift.tend(self.desk)
        except Exception:
            pass

    def _tend_mailbox(self) -> None:
        from . import mailbox_tidy
        try:
            mailbox_tidy.tend(self.desk)
        except Exception:
            pass

    def _tend_consolidation(self) -> None:
        from . import consolidation
        try:
            consolidation.tend(self.desk)
        except Exception:
            pass

    def _tend_daily_letter(self) -> None:
        from . import daily_letter
        try:
            daily_letter.tend(self.desk)
        except Exception:
            pass

    def _tend_continuity(self, record: Dict[str, Any], sig: Dict[str, Any]) -> None:
        """A5: update the continuity file at the end of a beat. Never fatal —
        a failed continuity write must not stall the pulse."""
        cont = getattr(self, "continuity", None)
        if cont is None:
            return
        try:
            cont.touch(record, sig=sig, phase=str(sig.get("phase") or ""),
                       desk=self.desk)
        except Exception:
            pass

    def _tend_verifications(self) -> List[Dict[str, Any]]:
        """A4: review pending verifications once per beat (never fatal)."""
        vq = getattr(self.desk, "verification", None)
        if vq is None:
            return []
        try:
            decided = vq.review_pending(self.desk)
        except Exception:
            return []
        if decided:
            with self.lock:
                for rec in decided:
                    self.verifications_tended.append(
                        {"at": rec.get("decided_at"), "id": rec["id"],
                         "verdict": rec["verdict"], "task": rec.get("task", "")})
                if len(self.verifications_tended) > 20:
                    del self.verifications_tended[:-20]
        return decided

    def _count_lines(self) -> int:
        try:
            with open(self.beat_path, "r", encoding="utf-8") as f:
                return sum(1 for _ in f)
        except OSError:
            return 0

    def _append(self, record: Dict[str, Any]) -> None:
        try:
            self.beat_path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.beat_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(record, ensure_ascii=False) + "\n")
            self._beat_lineno += 1
        except Exception:
            pass  # the pulse must never die over a log write

    # ------------------------------------------------------- memory (A2/A8)

    def _ledger(self):
        """The typed memory ledger on the Desk's lib, or None when absent.

        The Desk's lib is the TheLibrary facade; its memory (TheLibraryMemory)
        carries the ledger. A flat ``lib.ledger`` is accepted as a fallback so
        test fakes and future facades both work.
        """
        try:
            return self.desk.lib.memory.ledger
        except AttributeError:
            pass
        try:
            return self.desk.lib.ledger
        except AttributeError:
            return None

    def _active_pulse_claim(self, ledger) -> Optional[str]:
        try:
            for rec in ledger.list(status="active"):
                if rec.get("claim_key") == PULSE_CLAIM_KEY:
                    return rec["id"]
        except Exception:
            pass
        return None

    def _remember(self, record: Dict[str, Any]) -> None:
        """File the beat's meaning on the typed memory ledger.

        A state transition supersedes the previous pulse-state claim (exactly
        one active claim always tells the library's current pulse); every
        ``mem_every`` beats a pulse note is filed as an observation — except
        while idle, which is gated so the library never narrates its own
        resting (Operator, 2026-12-17). Both are evidence-linked to the beat's
        line in ``heartbeat.jsonl``. A ledger failure is swallowed — the
        pulse must never die over a memory write.
        """
        try:
            # Never-accessed gate: the pulse may log beats, but it must not
            # write itself into memory before the user has ever used the
            # Library (fresh-install state stays empty).
            if hasattr(self.desk, "user_accessed") and not self.desk.user_accessed():
                return
            ledger = self._ledger()
            if ledger is None:
                return
            ref = f"library/heartbeat.jsonl#L{self._beat_lineno}"
            valid_from = _utc_iso(record["epoch"])
            write = None
            if record.get("transition"):
                content = (
                    f"The Librarian's pulse turned from {record['prev_state']} to "
                    f"{record['state']} — {record['reason']} "
                    f"Next beat in {round(record['interval_s'])}s."
                )
                target = self._active_pulse_claim(ledger)
                if target:
                    rec = ledger.supersede(
                        target, content, kind="project_state", source_refs=[ref],
                        confidence=0.9, valid_from=valid_from, tags=PULSE_TAGS,
                        claim_key=PULSE_CLAIM_KEY)
                    write = {"kind": "transition", "memory_id": rec["id"],
                             "superseded": target}
                else:
                    rec = ledger.propose(
                        content, kind="project_state", source_refs=[ref],
                        confidence=0.9, valid_from=valid_from, tags=PULSE_TAGS,
                        claim_key=PULSE_CLAIM_KEY)
                    ledger.confirm(rec["id"])
                    write = {"kind": "transition", "memory_id": rec["id"],
                             "superseded": None}
            # Operator, 2026-12-17: an idle pulse note is the library narrating
            # its own resting — skip it. Transitions and notes for real
            # activity (tending/deep) still file.
            elif (self.beat_count and self.beat_count % self.mem_every == 0
                  and record["state"] != "idle"):
                sig = record.get("signals") or {}
                content = (
                    f"Pulse note #{record['beat']}: the library is {record['state']} "
                    f"— {record['reason']} "
                    f"Queue: {sig.get('queued', 0)} job(s); "
                    f"{sig.get('pending_letters', 0)} letter(s) await a reply. "
                    f"Next beat in {round(record['interval_s'])}s."
                )
                rec = ledger.propose(
                    content, kind="project_state", source_refs=[ref],
                    confidence=0.9, valid_from=valid_from, tags=NOTE_TAGS)
                ledger.confirm(rec["id"])
                write = {"kind": "note", "memory_id": rec["id"], "superseded": None}
            if write:
                write.update({"at": record["ts"], "beat": record["beat"],
                              "state": record["state"], "content": content})
                with self.lock:
                    self.memory_writes.append(write)
                    self.memory_writes = self.memory_writes[-12:]
        except Exception:
            import logging
            logging.getLogger(__name__).debug(
                "heartbeat memory write failed (pulse continues)", exc_info=True)
            # a failed memory write must never stall the pulse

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
                "pending_state": (self.pending_state
                                  if (self.pending_count < self.confirm_beats
                                      and self.pending_state != self.state)
                                  else None),
                "confirm_beats": self.confirm_beats,
                "interval_s": self.interval,
                "beat_count": self.beat_count,
                "started_at": self.started_at,
                "running": self._thread is not None and self._thread.is_alive(),
                "last_beat": last,
                "transitions": list(self._transitions[-10:]),
                "recent": self.recent(5),
                "mem_every": self.mem_every,
                "memory_writes": list(self.memory_writes),
                "loop_errors": list(self.loop_errors),
                "consecutive_errors": self.consecutive_errors,
                "verifications": list(self.verifications_tended[-5:]),
                "lanes": lane_probe.summary(),
                "continuity": (self.continuity.summary()
                               if getattr(self, "continuity", None) else None),
            }

    # ----------------------------------------------------------------- thread

    def start(self):
        with self.lock:
            if self._thread and self._thread.is_alive():
                return
            self._stop.clear()
            self.started_at = time.strftime("%Y-%m-%dT%H:%M:%S")
            # A10: on (re)start, read the last active pulse-state claim from the
            # ledger so a state change across the restart is recorded as a transition.
            self._restore_prev_state_from_ledger()
            self._thread = threading.Thread(
                target=self._loop, name="librarian-heartbeat", daemon=True)
            self._thread.start()

    def _restore_prev_state_from_ledger(self):
        """A10: restore prev_state from the ledger's last active pulse claim.

        If the library restarts while the pulse was in a different state,
        the first beat will record the transition instead of silently
        adopting the new state with prev_state=None.
        """
        try:
            if hasattr(self.desk, "user_accessed") and not self.desk.user_accessed():
                return
            ledger = self._ledger()
            if ledger is None:
                return
            active_claim = self._active_pulse_claim(ledger)
            if not active_claim:
                return
            rec = ledger.get(active_claim)
            if not rec:
                return
            content = str(rec.get("content", ""))
            # Extract the state from the pulse claim content.
            # Format: "The Librarian's pulse turned from X to Y — ..."
            import re
            m = re.search(r"pulse turned from \w+ to (\w+)", content)
            if m:
                last_pulse_state = m.group(1)
                # If we're starting in a different state, record the transition.
                derived_state, _ = self.derive_state(self.signals())
                if last_pulse_state != derived_state:
                    self.prev_state = last_pulse_state
                    self.state = derived_state
                    # Don't increment beat_count or log yet — the first beat()
                    # call will do that with this prev_state already set.
        except Exception:
            # Never fail the pulse over a restart-state read.
            pass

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
                with self.lock:
                    self.consecutive_errors = 0
            except Exception as exc:
                import logging
                logging.getLogger(__name__).exception("heartbeat beat failed")
                record = None
                with self.lock:
                    self.consecutive_errors += 1
                    self.loop_errors.append({
                        "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
                        "error": str(exc)[:300],
                        "consecutive": self.consecutive_errors,
                    })
                    self.loop_errors = self.loop_errors[-20:]
            wait = record["interval_s"] if record else self.interval
            # Wake early on stop; sleep in slices so shutdown stays responsive.
            deadline = time.time() + wait
            while not self._stop.is_set() and time.time() < deadline:
                self._stop.wait(min(2.0, max(0.05, deadline - time.time())))

    # Convenience for the API: module-level getter set by Desk.
    def __repr__(self):  # pragma: no cover
        return f"<Heartbeat state={self.state} interval={self.interval}s beats={self.beat_count}>"