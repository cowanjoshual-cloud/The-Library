"""Job ledger — tracks work farmed out to fleet members through the mesh.

The Library's chat lane stays synchronous: Operator talks, the Librarian answers
from cheap memory recall. Anything that needs real work becomes a Job:
dispatched to an assigned fleet member through the mesh room, tracked here
until its result lands. Chat never blocks on work; work reports arrive as
events and get folded into later chat turns.

Lifecycle: queued -> dispatched -> working -> done | failed | expired.

Single-writer, file-backed (atomic replace via unique tmp + fsync + rename).
A corrupt ledger is quarantined (``jobs.json.corrupt.<ts>``), never silently
emptied. Terminal jobs are pruned by retention (count + age) so the file
stays bounded on an always-on host. The ledger is state, not audit;
gateway_audit.jsonl stays the audit trail. Single-instance enforcement per
library directory lives in ``main.TheLibrary`` (instance lock), not here, so
readers/tests may open additional JobStore views of the same file.
"""

import copy
import json
import os
import tempfile
import time
import uuid
from typing import Any, Dict, List, Optional

QUEUED = "queued"
DISPATCHED = "dispatched"
WORKING = "working"
DONE = "done"
FAILED = "failed"
EXPIRED = "expired"

OPEN_STATUSES = (QUEUED, DISPATCHED, WORKING)
TERMINAL_STATUSES = (DONE, FAILED, EXPIRED)

# Allowed transitions. Terminal states never reopen; a retry is a new job
# (or a new attempt created explicitly by the Desk idempotency path).
_TRANSITIONS = {
    QUEUED: {DISPATCHED, DONE, FAILED, EXPIRED},
    DISPATCHED: {WORKING, DONE, FAILED, EXPIRED},
    WORKING: {DONE, FAILED, EXPIRED},
    DONE: set(),
    FAILED: set(),
    EXPIRED: set(),
}


def default_store() -> "JobStore":
    """Job ledger at $LIBRARY_HOME/library/jobs.json (repo root when unset)."""
    base = os.path.abspath(
        os.environ.get("LIBRARY_HOME") or os.path.dirname(os.path.abspath(__file__))
    )
    return JobStore(os.path.join(base, "library", "jobs.json"))


class JobStore:
    def __init__(self, path: str):
        self.path = path
        self._jobs: Dict[str, Dict[str, Any]] = {}
        self._load()

    # -- persistence ---------------------------------------------------------

    def _quarantine(self) -> None:
        try:
            stamp = time.strftime("%Y%m%d_%H%M%S")
            os.replace(self.path, f"{self.path}.corrupt.{stamp}.{os.getpid()}")
        except OSError:
            pass

    def _load(self) -> None:
        try:
            with open(self.path, encoding="utf-8") as fh:
                data = json.load(fh)
        except FileNotFoundError:
            self._jobs = {}
            return
        except (json.JSONDecodeError, ValueError, OSError):
            self._quarantine()
            self._jobs = {}
            return
        jobs = data.get("jobs", {}) if isinstance(data, dict) else None
        if not isinstance(jobs, dict):
            self._quarantine()
            self._jobs = {}
            return
        # Keep only well-formed rows; malformed rows are quarantined with the
        # file untouched (they stay on disk in the .corrupt copy only when the
        # whole file was unreadable). Here we simply drop rows missing the
        # fields every reader assumes, so one bad row cannot crash the Desk.
        self._jobs = {
            str(jid): job for jid, job in jobs.items()
            if isinstance(job, dict) and "status" in job and "created" in job
        }

    def _save(self) -> None:
        parent = os.path.dirname(self.path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".jobs_", suffix=".tmp",
                                    dir=parent or ".")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump({"jobs": self._jobs}, fh, indent=1)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, self.path)
        except BaseException:
            try:
                os.remove(tmp)
            except OSError:
                pass
            raise
        # fsync the directory so the rename itself survives power loss.
        try:
            dfd = os.open(parent or ".", os.O_RDONLY)
            try:
                os.fsync(dfd)
            finally:
                os.close(dfd)
        except OSError:
            pass

    # -- reads ---------------------------------------------------------------

    def get(self, job_id: str) -> Optional[Dict[str, Any]]:
        job = self._jobs.get(job_id)
        return copy.deepcopy(job) if job is not None else None

    def list(self, status: Optional[str] = None,
             owner: Optional[str] = None) -> List[Dict[str, Any]]:
        out = []
        for job in self._jobs.values():
            if status is not None and job.get("status") != status:
                continue
            if owner is not None and job.get("owner") != owner:
                continue
            out.append(copy.deepcopy(job))
        out.sort(key=lambda j: j.get("created", 0))
        return out

    # -- writes --------------------------------------------------------------

    def create(self, panel: str, owner: str, payload: Any,
               deadline_s: float = 3600.0,
               job_id: Optional[str] = None) -> Dict[str, Any]:
        """Register a new job. The transport dispatches; the ledger only tracks."""
        jid = job_id or uuid.uuid4().hex[:12]
        now = time.time()
        job = {
            "id": jid,
            "panel": panel,
            "owner": owner,
            "payload": copy.deepcopy(payload),
            "status": QUEUED,
            "created": now,
            "updated": now,
            "deadline": now + deadline_s,
            "result": None,
            "attempts": 0,
        }
        self._jobs[jid] = job
        self.prune_terminal()
        self._save()
        return copy.deepcopy(job)

    def _transition(self, job_id: str, status: str,
                    result: Any = None) -> Dict[str, Any]:
        job = self._jobs.get(job_id)
        if job is None:
            raise KeyError(job_id)
        current = job.get("status")
        allowed = _TRANSITIONS.get(current, set())
        if status != current and status not in allowed:
            raise ValueError(f"Illegal job transition {current} -> {status} for {job_id}")
        job["status"] = status
        job["updated"] = time.time()
        if result is not None:
            job["result"] = copy.deepcopy(result)
        self._save()
        return copy.deepcopy(job)

    def dispatch(self, job_id: str) -> Dict[str, Any]:
        """Mark handed to the transport. Bumps attempts (retries are visible)."""
        job = self._jobs.get(job_id)
        if job is None:
            raise KeyError(job_id)
        job["attempts"] = job.get("attempts", 0) + 1
        return self._transition(job_id, DISPATCHED)

    def mark_working(self, job_id: str) -> Dict[str, Any]:
        return self._transition(job_id, WORKING)

    def complete(self, job_id: str, result: Any) -> Dict[str, Any]:
        return self._transition(job_id, DONE, result)

    def fail(self, job_id: str, error: Any) -> Dict[str, Any]:
        return self._transition(job_id, FAILED, error)

    def expire_overdue(self, now: Optional[float] = None) -> List[str]:
        """Sweep: open jobs (including queued) past deadline become expired.

        A job queued for hours must not execute on a stale instruction.
        Returns expired ids.
        """
        now = now if now is not None else time.time()
        expired = []
        for job in self._jobs.values():
            if (job.get("status") in OPEN_STATUSES
                    and float(job.get("deadline", 0)) < now):
                job["status"] = EXPIRED
                job["updated"] = now
                expired.append(job["id"])
        if expired:
            self._save()
        return expired

    def extend_deadlines(self, seconds: float) -> int:
        """Push every open job's deadline forward by `seconds` (queue PAUSED,
        not expired — the GPU broker's lease signal). A job that would have
        died mid-pause keeps its instruction and its deadline headroom.
        Returns the number of jobs extended."""
        if seconds <= 0:
            return 0
        now = time.time()
        extended = 0
        for job in self._jobs.values():
            if job.get("status") in OPEN_STATUSES:
                job["deadline"] = float(job.get("deadline", 0)) + seconds
                job["updated"] = now
                extended += 1
        if extended:
            self._save()
        return extended

    def prune_terminal(self, max_keep: int = 1000,
                       max_age_s: float = 30 * 86400.0,
                       now: Optional[float] = None) -> int:
        """Drop terminal jobs beyond retention (newest max_keep, younger than
        max_age_s). Returns the number removed. Caller saves if it changed
        state afterwards; create() saves right after calling this."""
        now = now if now is not None else time.time()
        terminal = [j for j in self._jobs.values()
                    if j.get("status") in TERMINAL_STATUSES]
        terminal.sort(key=lambda j: j.get("updated", j.get("created", 0)),
                      reverse=True)
        survivors = set()
        for i, job in enumerate(terminal):
            age = now - float(job.get("updated", job.get("created", now)))
            if i < max_keep and age <= max_age_s:
                survivors.add(job["id"])
        removed = 0
        for job in terminal:
            if job["id"] not in survivors:
                del self._jobs[job["id"]]
                removed += 1
        return removed
