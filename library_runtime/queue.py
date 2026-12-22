"""One writer for jobs, one worker for the main model, independent chat and speech.

The worker loop is supervised: any unexpected exception in an iteration is
logged and the loop continues after a short backoff instead of dying silently
and stalling the queue forever. Job deadlines are swept here (queued jobs
past deadline expire rather than executing on stale instructions), and
terminal jobs are pruned by the store's retention policy.
"""
import json
import os
import threading
import time
import traceback
import uuid
from pathlib import Path
from jobs import (JobStore, QUEUED, WORKING, DISPATCHED, DONE, OPEN_STATUSES,
                  TERMINAL_STATUSES)
from . import gpu_broker
from .idle import (agenda, should_demote_to_traces, ensure_artifact, topic_kind,
                   newest_touch, demote_folio, note_artifact_in_folio, root_for, is_useful)
from .heartbeat import Heartbeat
from .verification import VerificationQueue
from . import audits
from .catalog import Catalog
from .models import assigned
from .specialists import register


def _env_float(name, default):
    try:
        return float(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default


class Desk:
    def __init__(self, lib):
        self.lib = lib
        register(lib)
        lib.catalog = Catalog(lib)
        self.refresh_requested = False
        base = Path(lib.memory.storage_dir)
        self.store = JobStore(str(base / "jobs.json"))
        self.pause_file = base / "idle.paused"
        # Fresh-install gate (Operator, 2026-12-15): a Library nobody has ever
        # accessed must not generate work or memory for itself. The marker
        # is touched on first real access (any GUI/API request except
        # /api/health, any chat/work submission — see note_access callers);
        # until then the idle agenda, mailbox auto-replies, model audits
        # and heartbeat ledger notes stay silent. Service/network probes
        # (health checks) deliberately do not count as access.
        self.access_file = base / "user_accessed"
        self.cv = threading.Condition()
        self.running = None
        self.phase = "Ready"
        self.stopping = False
        self.interval = _env_float("LIBRARY_IDLE_SECONDS", 300)
        self.next_idle = time.time() + self.interval
        # Expeditions (Operator, 2026-12-18): the Librarian's own goal engine runs
        # bounded cycles on the worker when it would otherwise be idle — fleet
        # sweep, agent interviews, project registry, step dispatch. Same pause
        # switch as idle work (idle.paused) and the same access gate.
        self.expedition_interval = _env_float("LIBRARY_EXPEDITION_INTERVAL_S", 1800)
        self.next_expedition = time.time() + 120
        self._idle_nothing_streak = 0  # F9: consecutive idle runs with nothing useful
        self.provider = "Starting"
        self._unavailable_since = None  # router-owned bounded wait (2026-12-17)
        self.mesh = "Off"
        self.thread = None
        self.broker = gpu_broker.get()
        # A4: submitted work awaits the Librarian's verdict here.
        self.verification = VerificationQueue(str(base / "verification.json"))
        self.heartbeat = Heartbeat(self)
        self._mailbox_attempts = {}  # head letter id -> last enqueue epoch

    def start(self):
        with self.cv:
            if self.thread and self.thread.is_alive():
                return
            # In-flight jobs at crash time have unknown outcomes: their last
            # tool may or may not have run. Fail them explicitly (never
            # silently replay) so a human/Librarian reviews the folio first.
            interrupted = [
                j["id"] for j in self.store.list()
                if j.get("panel") == "librarian"
                and j.get("status") in (WORKING, DISPATCHED)
            ]
            self.stopping = False
            self.thread = threading.Thread(name="librarian", target=self.loop, daemon=True)
            self.thread.start()
        try:
            self.heartbeat.start()
        except Exception:
            traceback.print_exc()
        for jid in interrupted:
            try:
                self.store.fail(jid, {
                    "final_answer": "Interrupted. Outcome unknown: check the folio "
                                    "and existing actions before retrying.",
                    "outcome": "unknown",
                })
            except Exception:
                traceback.print_exc()

    def user_accessed(self):
        return self.access_file.exists()

    def _expedition_due(self):
        """Expedition cycles are autonomous work: same switches as idle."""
        if self.interval <= 0 or self.pause_file.exists() or not self.user_accessed():
            return False
        return time.time() >= self.next_expedition

    def _run_expedition(self):
        """One bounded expedition cycle on the worker (daemon thread + join cap,
        the idle brain-loop pattern): a stalled lane can delay the narrative but
        never holds the worker. Real movement files a letter to Operator."""
        from . import expedition
        self.phase = "Expedition · fleet sweep and project work"
        try:
            root = root_for(self.lib)
            holder = {}

            def _run():
                try:
                    holder["res"] = expedition.cycle(self.lib, root)
                except Exception:
                    traceback.print_exc()
                    holder["res"] = {"error": "cycle failed"}

            t = threading.Thread(target=_run, daemon=True)
            t.start()
            t.join(expedition.CYCLE_CAP_S)
            summary = holder.get("res")
            if summary and expedition.significant(summary):
                state = expedition.load(root)
                moved = summary.get("moved") or {}
                letter = expedition.letter_body(root, state, summary)
                # A9 throttle: one expedition progress letter per day, not
                # one per cycle — the mailbox sweep archives the rest.
                from . import mailbox_tidy
                if mailbox_tidy.expedition_letter_due():
                    from .letters import create
                    create("Librarian", "Operator", letter,
                           subject=(f"Expedition: {moved.get('projects', 0)} projects, "
                                   f"{moved.get('steps_done', 0)} steps done"),
                           letter_type="note")
        except Exception:
            traceback.print_exc()
        finally:
            self.next_expedition = time.time() + self.expedition_interval
            self.phase = "Ready"

    def note_access(self):
        """First real access: from now on idle/audits/heartbeat memory may run."""
        try:
            self.access_file.touch(exist_ok=True)
        except OSError:
            pass

    def enqueue(self, text, owner="jarvis", model=None, key=None, *, mailbox_ids=None):
        if owner != "idle":
            self.note_access()
        payload = {"text": text, "model": model}
        if mailbox_ids:
            payload["mailbox_ids"] = list(mailbox_ids)
        with self.cv:
            if key:
                existing = self.store.get(key)
                if existing is not None:
                    if existing.get("status") in OPEN_STATUSES or existing.get("status") == DONE:
                        # Same delivery while active, or an already-completed
                        # delivery: return it unchanged (idempotent).
                        return existing
                    # Terminal failure/expiry: a retry with the same key is a
                    # NEW attempt linked to the original, never a silent
                    # return of the dead job as if freshly sent.
                    retry_id = f"{key}-r{int(existing.get('attempts', 0)) + 1}-{uuid.uuid4().hex[:6]}"
                    job = self.store.create(
                        "librarian", owner, payload,
                        job_id=retry_id)
                    job["retry_of"] = key
                    self.next_idle = time.time() + self.interval
                    self.cv.notify_all()
                    return job
            job = self.store.create("librarian", owner, payload, job_id=key)
            self.next_idle = time.time() + self.interval
            self.cv.notify_all()
            return job

    def wait_job_live(self, job_id, timeout=180.0):
        """wait_job plus the job's live phase and persisted evidence files.

        Office chat shows the thinking: the director updates self.phase per
        round and persists evidence under library/evidence/ — both are read
        here so the chat drawer can render them while the job runs.
        Returns (job, {phase, evidence}).
        """
        import os
        job = self.wait_job(job_id, timeout=timeout)
        base = str(getattr(self.lib, "base_dir", "") or ".")
        evidence = []
        if job:
            # Evidence files are named <entry_id>_<n>.json; find the job's
            # folio by its user prompt instead of guessing a name link.
            want = str((job.get("payload") or {}).get("text", ""))[:120]
            ent_dir = os.path.join(base, "library", "entries")
            ev_dir = os.path.join(base, "library", "evidence")
            try:
                import json as _json
                for name in os.listdir(ent_dir):
                    if not name.endswith(".json"):
                        continue
                    with open(os.path.join(ent_dir, name), encoding="utf-8") as fh:
                        if str(_json.load(fh).get("user_prompt", ""))[:120] != want:
                            continue
                    prefix = name[:-5]
                    evidence = sorted(f for f in os.listdir(ev_dir) if f.startswith(prefix + "_"))
                    break
            except Exception:
                pass
        return job, {"phase": self.phase, "evidence": evidence}

    def wait_job(self, job_id, timeout=180.0):
        """Bounded wait for one job to reach a terminal status.

        Office chat (concierge.submit) uses this to return the REAL result
        instead of a canned "sent to the librarian" echo. Waits on the same
        condition variable the worker notifies on completion; never blocks
        longer than timeout, and returns the current record when the wait
        ends open (the caller then reports honestly that it is still running).
        """
        deadline = time.time() + max(0.0, float(timeout))
        with self.cv:
            while True:
                job = self.store.get(job_id)
                if job is None or job.get("status") in TERMINAL_STATUSES:
                    return job
                if self.stopping or time.time() >= deadline:
                    return job
                self.cv.wait(2)

    def pause(self, paused):
        with self.cv:
            if paused:
                self.pause_file.touch()
            else:
                self.pause_file.unlink(missing_ok=True)
                self.next_idle = time.time()
            self.cv.notify_all()

    def jobs(self):
        with self.cv:
            return [j for j in self.store.list() if j.get("panel") == "librarian"]

    def _mailbox_reply_job(self, jobs):
        """Enqueue ONE grouped-reply job when letters wait on the Librarian.

        Operator patch 2026-12-14 (Operator: "it doesn't look like the librarian
        is ever responding to the letters"): letters.create() only saved the
        folio — nothing woke the Librarian, so Operator's letters sat unanswered
        indefinitely. Now, unanswered letters addressed to the Librarian
        (from someone else, unread or read, never replied to) enqueue one
        jarvis-owned job carrying trusted reply IDs for direct mailbox composition. Deduped three ways: a queued/working
        job carrying the same head-letter marker, and a 30-minute cooldown
        per head letter after a terminal attempt so a failing brain cannot
        spin the queue. Only called from select()'s autonomous branch, so
        idle.paused pauses replies too and user /work jobs keep priority.
        """
        from . import letters as _letters
        try:
            unanswered = [l for l in _letters.all_letters()
                          if l.get("to") == "Librarian"
                          and l.get("from") != "Librarian"
                          and l.get("status") in ("unread", "read")
                          and not l.get("replied_by")]
        except Exception:
            return None
        if not unanswered:
            return None
        first = unanswered[-1]  # oldest first
        head = first["id"]
        for job in jobs:
            payload = job.get("payload") or {}
            if job.get("status") in OPEN_STATUSES and (
                payload.get("mailbox_ids") or "[mailbox-reply:" in str(payload.get("text", ""))
            ):
                return None
        attempts = getattr(self, "_mailbox_attempts", None)
        if attempts is None:
            attempts = self._mailbox_attempts = {}
        if time.time() - attempts.get(head, 0.0) < 1800:
            return None
        ids = [l["id"] for l in unanswered
               if l.get("from") == first.get("from")
               and l.get("thread_id") == first.get("thread_id")]
        job = self.enqueue("Reply to pending mailbox letters", "jarvis", mailbox_ids=ids)
        attempts[head] = time.time()
        return job

    def select(self):
        jobs = self.jobs()
        pending = [j for j in jobs if j.get("status") == QUEUED
                   and float(j.get("deadline", 0)) > time.time()]
        for job in pending:
            if job.get("owner") != "idle":
                return job
        if self.interval > 0 and not self.pause_file.exists() and self.user_accessed():
            if pending:
                return pending[0]
            mailbox_job = self._mailbox_reply_job(jobs)
            if mailbox_job is not None:
                return mailbox_job
            if time.time() >= self.next_idle and not self._expedition_due():
                # An expedition cycle is due: let it run first; idle re-arms
                # immediately after (next_idle unchanged while suppressed).
                try:
                    text = agenda(self.lib, [j for j in jobs if j.get("owner") == "idle"])
                except Exception:
                    traceback.print_exc()
                    return None
                if not text or not str(text).strip():
                    # No real material in the ledger — silence beats filler
                    # (rule 4). Re-arm the interval instead of spinning.
                    self.next_idle = time.time() + self.interval
                    return None
                # A11: agenda() already enforces rate limit and quality gate.
                # If it returns non-empty, the idle initiative has earned its folio.
                return self.enqueue(text, "idle")

    def loop(self):
        while True:
            try:
                if not self._loop_once():
                    return
            except Exception:
                # Supervision: a dead worker must never stall the queue
                # silently. Log, back off briefly, keep going.
                traceback.print_exc()
                with self.cv:
                    if self.stopping:
                        return
                    self.phase = "Worker error (see journal)"
                    self.cv.wait(2)

    def _loop_once(self):
        """One supervised iteration. Returns False only when stopping."""
        with self.cv:
            if self.stopping:
                return False
            self.store.expire_overdue()
            if self.store.prune_terminal():
                self.store._save()
            # GPU broker: an exclusive media lease PAUSES the queue. Open job
            # deadlines extend by the granted pause time — paused ≠ failed —
            # and the idle agenda stays quiet until the lease ends.
            lease = self.broker.active_lease() if self.broker.enabled else None
            if lease:
                elapsed = self.broker.pause_grant()
                if elapsed > 0:
                    self.store.extend_deadlines(elapsed)
                self.phase = "GPU lease · " + str(lease.get("holder") or "?")
                self.cv.wait(2)
                return True
            job = self.select()
            # Expeditions (Operator, 2026-12-18): the goal engine preempts audits and
            # idle-initiative creation when due — user jobs still outrank it
            # (select returns them first), and idle resumes right after a cycle
            # because next_idle is untouched while suppressed. The cycle itself
            # runs OUTSIDE the lock (its join can take minutes; chat/enqueue
            # must never wait on it).
            exp_due = job is None and self._expedition_due()
            audit = (not job and not exp_due) and audits.wanted(self)
            if not job and not audit and not exp_due:
                self.cv.wait(2)
                return True
        if exp_due:
            self._run_expedition()
            return True
        if audit:
            audits.run(self)
            return True
        from .local_studio import ready
        try:
            available, provider = ready()
        except Exception as exc:  # ready() should not raise; belt and braces
            available, provider = False, f"Provider check failed: {type(exc).__name__}"
        with self.cv:
            self.provider = provider
            if self.stopping:
                return False
            if not available:
                # Router-owned bounded wait (converged lane map, 2026-12-17):
                # a transient Studio reload pauses at most 60s for on-demand
                # work and 120s for background (idle) work, then the queue
                # dispatches anyway and ask_brain's hardcoded chain evicts to
                # the cloud (LIBRARY_BRAIN_FAILOVER). Media leases are handled
                # above (wait + deadline extend); P0 voice never queues behind
                # Studio — it runs on the Google lane, not here.
                if self._unavailable_since is None:
                    self._unavailable_since = time.time()
                pending = self.select()
                if pending is None:
                    self.phase = provider
                    self.cv.wait(6)
                    return True
                bound = 120.0 if pending.get("owner") == "idle" else 60.0
                waited = time.time() - self._unavailable_since
                if waited < bound:
                    self.phase = "%s (bounded wait %ds)" % (provider, int(bound - waited))
                    self.cv.wait(6)
                    return True
                self.phase = "Studio down past bound — evicting via failover chain"
            else:
                self._unavailable_since = None
            job = self.select()
            if not job:
                return True
            self.running = jid = job["id"]
            self.store.dispatch(jid)
            self.store.mark_working(jid)
        try:
            payload = job.get("payload") or {}
            if payload.get("mailbox_ids"):
                from .letters import compose_group_reply
                self.phase = "Writing a mailbox reply"
                reply = compose_group_reply(self.lib, letter_ids=payload["mailbox_ids"],
                                            automatic=True)
                ok = "error" not in reply
                if ok:
                    result = {"final_answer": ("Reply saved in the Mailbox."
                                               if reply.get("count") else
                                               "No pending letters remained in this batch.")}
                else:
                    result = {"final_answer": reply["error"]}
            else:
                model = payload.get("model") or getattr(self.lib, "chat_model", None)
                is_idle = job.get("owner") == "idle"
                root = root_for(self.lib) if is_idle else None
                text = payload.get("text", "")
                art = None
                if is_idle:
                    # F8: artifact FIRST — a stalled brain lane must never
                    # starve the tangible result. Deterministic producers write
                    # it before the model loop even starts.
                    art = ensure_artifact(text, self.lib)
                # F8: idle model loop capped at 5 min — a stalled brain chain
                # (each hop burning 45s timeouts) degrades honestly instead of
                # holding the worker for up to the job's 1h deadline.
                deadline = float(job.get("deadline", 0)) or None
                if is_idle:
                    cap = time.time() + 300.0
                    deadline = cap if not deadline or deadline > cap else deadline
                    # HARD cap (F8): the brain loop runs in a daemon thread and
                    # the worker joins it for at most 5 min. The artifact is
                    # already on disk, so a stalled lane (Studio holds a request
                    # open 300s+, X5) can only delay the narrative — never the
                    # tangible result, and never the worker itself.
                    holder = {}

                    def _brain():
                        try:
                            holder["res"] = self.lib.process_input(
                                "idle", text, model=model or assigned("librarian"),
                                directed=True, deadline=deadline,
                                progress=lambda phase: setattr(self, "phase", phase))
                        except Exception as exc:  # noqa: BLE001
                            holder["res"] = {"status": "error",
                                             "final_answer": f"Work interrupted. {exc}"}

                    brain = threading.Thread(target=_brain, daemon=True)
                    brain.start()
                    brain.join(300.0)
                    res = holder.get("res") or {
                        "status": "capped",
                        "final_answer": ("Idle brain loop capped at 5 min (stalled lane); "
                                         "the tangible artifact stands on its own.")}
                else:
                    res = self.lib.process_input(job.get("owner", "jarvis"), text,
                                                 model=model or assigned("librarian"), directed=True,
                                                 progress=lambda phase: setattr(self, "phase", phase),
                                                 deadline=deadline)
                ok = res.get("status") == "success"
                result = {k: res[k] for k in ("entry_id", "final_answer", "steps_count") if k in res}
                if is_idle:
                    # F9: discretionary work — a model-written repo file counts too
                    if not art and topic_kind(text) == "project":
                        art = newest_touch(root, float(job.get("created", 0)))
                    useful, reason = is_useful(result, art, root)
                    if art and os.path.isfile(os.path.join(root, art)):
                        result["artifact"] = art
                        result["final_answer"] = (
                            (result.get("final_answer") or "")
                            + f"\nArtifact filed: {art}")
                        note_artifact_in_folio(root, str(result.get("entry_id") or ""), art)
                    if useful:
                        ok = True
                        # Observability: artifact-backed runs record the verdict
                        # too (previously only nothing-useful runs set useful).
                        result["useful"] = True
                        result["useful_reason"] = reason
                        self._idle_nothing_streak = 0
                    else:
                        # F9 soft acceptance: not useful → a learning, not a hard fail.
                        ok = True
                        result["useful"] = False
                        result["learning"] = reason
                        self._idle_nothing_streak += 1
                        if self._idle_nothing_streak >= 2 and result.get("entry_id"):
                            demote_folio(self.lib, str(result["entry_id"]),
                                         "F9: two consecutive runs with nothing useful")
                            self._idle_nothing_streak = 0
        except Exception as exc:
            traceback.print_exc()
            ok, result = False, {"final_answer": f"Work interrupted. {exc}",
                                 "outcome": "unknown"}
        with self.cv:
            try:
                (self.store.complete if ok else self.store.fail)(jid, result)
                # F8: real demotion — filler folios leave the conversations shelf.
                if job.get("owner") == "idle" and not ok and result.get("entry_id"):
                    demote_folio(self.lib, str(result["entry_id"]),
                                 "F8: idle job produced no tangible artifact")
            except Exception:
                traceback.print_exc()
            self.running, self.phase = None, "Ready"
            self.next_idle = time.time() + self.interval
            if job.get("owner") == "idle" and result.get("useful") is False:
                self.next_idle += self.interval  # F9: back off after a nothing-useful run
            self.cv.notify_all()
        return True

    def _log_traces_demotion(self, job_id: str, result: dict):
        """Legacy audit log (F8 demotions are logged by idle.demote_folio)."""
        try:
            base = Path(self.lib.memory.storage_dir)
            traces_log = base / "traces_demotions.jsonl"
            entry = {
                "job_id": job_id,
                "timestamp": time.time(),
                "reason": "A11 quality gate: no concrete deliverable produced",
                "result_preview": str(result.get("final_answer", ""))[:200]
            }
            with open(traces_log, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry) + "\n")
        except Exception:
            pass  # Non-fatal; audit trail only