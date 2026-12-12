"""Job ledger — tracks work farmed out to fleet members through the mesh.

The Library's chat lane stays synchronous: Josh talks, the Librarian answers
from cheap memory recall. Anything that needs real work becomes a Job:
dispatched to an assigned fleet member through the mesh room, tracked here
until its result lands. Chat never blocks on work; work reports arrive as
events and get folded into later chat turns.

Lifecycle: queued -> dispatched -> working -> done | failed | expired.

Single-writer, file-backed (atomic replace via tmp+rename). The ledger is
state, not audit; gateway_audit.jsonl stays the audit trail.
"""

import json
import os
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

    def _load(self) -> None:
        try:
            with open(self.path, encoding="utf-8") as fh:
                data = json.load(fh)
            self._jobs = data.get("jobs", {}) if isinstance(data, dict) else {}
        except (FileNotFoundError, json.JSONDecodeError, ValueError):
            self._jobs = {}

    def _save(self) -> None:
        parent = os.path.dirname(self.path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump({"jobs": self._jobs}, fh, indent=1)
        os.replace(tmp, self.path)

    # -- reads ---------------------------------------------------------------

    def get(self, job_id: str) -> Optional[Dict[str, Any]]:
        job = self._jobs.get(job_id)
        return dict(job) if job is not None else None

    def list(self, status: Optional[str] = None,
             owner: Optional[str] = None) -> List[Dict[str, Any]]:
        out = []
        for job in self._jobs.values():
            if status is not None and job["status"] != status:
                continue
            if owner is not None and job["owner"] != owner:
                continue
            out.append(dict(job))
        out.sort(key=lambda j: j["created"])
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
            "payload": payload,
            "status": QUEUED,
            "created": now,
            "updated": now,
            "deadline": now + deadline_s,
            "result": None,
            "attempts": 0,
        }
        self._jobs[jid] = job
        self._save()
        return dict(job)

    def _transition(self, job_id: str, status: str,
                    result: Any = None) -> Dict[str, Any]:
        job = self._jobs.get(job_id)
        if job is None:
            raise KeyError(job_id)
        job["status"] = status
        job["updated"] = time.time()
        if result is not None:
            job["result"] = result
        self._save()
        return dict(job)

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
        """Sweep: open jobs past their deadline become expired. Returns ids."""
        now = now if now is not None else time.time()
        expired = []
        for job in self._jobs.values():
            if job["status"] in (DISPATCHED, WORKING) and job["deadline"] < now:
                job["status"] = EXPIRED
                job["updated"] = now
                expired.append(job["id"])
        if expired:
            self._save()
        return expired