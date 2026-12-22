"""A4 — the task verification loop.

Jarvis submits work → it lands in the verification queue → the Librarian
accepts or rejects it with a rationale letter to Operator. The verdict is visible
in the office (the letter in the mailbox) and on the shelves (day pages and
task dossiers carry the verdict).

The queue is a small JSON store (``library/verification.json``), the same
shape of contract as the JobStore: atomic saves, one reader, append-or-update
records. A record moves ``pending → accepted|rejected`` exactly once; the
decision writes two things:

* a **rationale letter** — Librarian → Operator, ``letter_type="verification"``
  — delivered through the letterbox (mesh side channel included, best-effort);
* a **decision record** on the typed memory ledger (claim key
  ``verification.<id>``), evidence-linked to the queue file — so the verdict
  survives on the LEDGER shelf and in day books.

The review itself is deterministic: the heartbeat tend pass weighs each
pending record against its linked job's real evidence —

* job ``done`` with a non-empty answer → **accepted** (the work produced a
  result worth keeping);
* job ``done`` with no answer → **rejected** (it finished but left nothing
  to verify);
* job ``failed`` / ``expired`` → **rejected** (the failure is the rationale);
* job still open, or no linked job → stays pending for a later beat, or for
  a manual decision through ``POST /api/verification/{id}/decide``.

A failed letter or ledger write never kills the verdict — the queue record
is the source of truth; the letter and the ledger entry are its echo.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import threading
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import letters

_VERDICTS = ("accepted", "rejected")

# Jobs.py lives at the repo root (the desk imports it top-level).
try:  # pragma: no cover - import shape depends on sys.path
    from jobs import OPEN_STATUSES as _OPEN
except ImportError:  # pragma: no cover
    _OPEN = ("queued", "dispatched", "working")

_OPEN_STATUSES = set(_OPEN)


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name) or default)
    except (TypeError, ValueError):
        return default


def _now() -> str:
    return dt.datetime.now().strftime("%Y-%m-%dT%H:%M:%S")


def _excerpt(text: str, limit: int = 220) -> str:
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _root() -> Path:
    home = os.environ.get("LIBRARY_HOME")
    if home:
        return Path(home)
    return Path(__file__).resolve().parent.parent


def verification_path(root: Optional[str] = None) -> Path:
    base = Path(root) if root else _root()
    return base / "library" / "verification.json"


def _ledger_of(desk) -> Optional[Any]:
    """The typed memory ledger behind a desk (facade first, flat fallback)."""
    lib = getattr(desk, "lib", None)
    if lib is None:
        return None
    memory = getattr(lib, "memory", None)
    ledger = getattr(memory, "ledger", None) if memory is not None else None
    if ledger is None:
        ledger = getattr(lib, "ledger", None)
    return ledger


def weigh(desk, record: Dict[str, Any]) -> tuple:
    """(verdict | None, rationale) from the linked job's real evidence.

    ``None`` verdict means "not weighable yet" — the job is still open or
    there is no linked job; the record stays pending.
    """
    job_id = str(record.get("job_id") or "")
    job = None
    if job_id and desk is not None:
        store = getattr(desk, "store", None)
        if store is not None:
            try:
                job = store.get(job_id)
            except Exception:
                job = None
    if job is None:
        return None, ""
    status = str(job.get("status") or "")
    raw = job.get("result")
    if isinstance(raw, dict):
        answer = str(raw.get("final_answer") or raw.get("error") or "").strip()
    else:
        answer = str(raw or "").strip()
    steps = len(job.get("steps") or [])
    if status == "done":
        if answer:
            return "accepted", (
                f"Job {job_id} completed ({steps} step{'s' if steps != 1 else ''}) "
                f"and left a result: “{_excerpt(answer, 180)}”"
            )
        return "rejected", (
            f"Job {job_id} completed but left no answer — there is nothing "
            f"to verify ({steps} step{'s' if steps != 1 else ''} traced)."
        )
    if status == "failed":
        return "rejected", (
            f"Job {job_id} failed: {_excerpt(answer or 'no reason recorded', 180)}"
        )
    if status == "expired":
        return "rejected", f"Job {job_id} expired before completing — the work never landed."
    # queued / dispatched / working (or an unknown future status): wait.
    return None, ""


class VerificationQueue:
    """The verification queue: submitted work awaiting the Librarian's verdict."""

    def __init__(self, path: Optional[str] = None):
        self.path = Path(path) if path else verification_path()
        self._lock = threading.RLock()
        self._records: Dict[str, Dict[str, Any]] = {}
        self._load()

    # ------------------------------------------------------------------ store

    def _load(self) -> None:
        if not self.path.is_file():
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return
        records = data.get("records") if isinstance(data, dict) else None
        if isinstance(records, dict):
            self._records = records

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        payload = {"version": 1, "updated_at": _now(), "records": self._records}
        tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False),
                       encoding="utf-8")
        os.replace(tmp, self.path)

    # --------------------------------------------------------------- records

    def submit(self, task: str, submitted_by: str = "jarvis",
               job_id: Optional[str] = None) -> Dict[str, Any]:
        """File submitted work for verification. Dedupes by job id / task."""
        task = str(task or "").strip()
        if not task:
            raise ValueError("A verification needs a task description.")
        with self._lock:
            if job_id:
                for rec in self._records.values():
                    if rec.get("job_id") == job_id and rec.get("status") == "pending":
                        return rec
            for rec in self._records.values():
                if (not job_id and rec.get("status") == "pending"
                        and rec.get("task") == task):
                    return rec
            rid = "ver_%s_%s" % (dt.datetime.now().strftime("%Y%m%d_%H%M%S"),
                                 uuid.uuid4().hex[:6])
            rec = {
                "id": rid,
                "task": task,
                "submitted_by": str(submitted_by or "jarvis"),
                "job_id": str(job_id or "") or None,
                "status": "pending",
                "submitted_at": _now(),
                "decided_at": None,
                "verdict": None,
                "rationale": "",
                "letter_id": None,
                "memory_id": None,
            }
            self._records[rid] = rec
            self._save()
            return dict(rec)

    def get(self, ver_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            rec = self._records.get(ver_id)
            return dict(rec) if rec else None

    def pending(self) -> List[Dict[str, Any]]:
        with self._lock:
            return [dict(r) for r in self._records.values()
                    if r.get("status") == "pending"]

    def pending_count(self) -> int:
        with self._lock:
            return sum(1 for r in self._records.values()
                       if r.get("status") == "pending")

    def all(self) -> List[Dict[str, Any]]:
        with self._lock:
            out = [dict(r) for r in self._records.values()]
        out.sort(key=lambda r: str(r.get("submitted_at") or ""), reverse=True)
        return out

    def summary(self) -> Dict[str, Any]:
        with self._lock:
            items = self.all()
        counts = {"pending": 0, "accepted": 0, "rejected": 0}
        for r in items:
            if r.get("status") in counts:
                counts[r["status"]] += 1
        return {"total": len(items), **counts, "items": items[:50]}

    # -------------------------------------------------------------- deciding

    def decide(self, ver_id: str, verdict: str, rationale: str = "",
               desk=None, decided_by: str = "librarian") -> Dict[str, Any]:
        """Accept or reject a record: queue first, then letter + ledger echo."""
        verdict = str(verdict or "").strip().lower()
        if verdict not in _VERDICTS:
            raise ValueError(f"Verdict must be one of: {', '.join(_VERDICTS)}.")
        with self._lock:
            rec = self._records.get(ver_id)
            if rec is None:
                raise KeyError(f"Unknown verification {ver_id}.")
            if rec.get("status") != "pending":
                return dict(rec)  # already decided — idempotent
            rec["status"] = verdict
            rec["verdict"] = verdict
            rec["rationale"] = str(rationale or "").strip()
            rec["decided_at"] = _now()
            rec["decided_by"] = decided_by
            snapshot = dict(rec)
            self._save()

        rec["letter_id"] = self._write_letter(snapshot)
        rec["memory_id"] = self._write_ledger(snapshot, desk)
        with self._lock:
            live = self._records.get(ver_id)
            if live is not None:
                live["letter_id"] = rec["letter_id"]
                live["memory_id"] = rec["memory_id"]
                self._save()
            return dict(live or rec)

    # ---------------------------------------------------------------- echoes

    def _write_letter(self, rec: Dict[str, Any]) -> Optional[str]:
        """The rationale letter to Operator — best-effort, like every delivery."""
        try:
            verdict = rec["verdict"].upper()
            subject = f"Verification: {verdict} — {_excerpt(rec['task'], 60)}"
            body = (
                f"The Librarian has weighed the work and returned its verdict.\n\n"
                f"**Task:** {rec['task']}\n"
                f"**Submitted by:** {rec.get('submitted_by', 'jarvis')}"
                f" · {rec.get('submitted_at', '')}\n"
                + (f"**Job:** {rec['job_id']}\n" if rec.get("job_id") else "")
                + f"**Verdict:** {verdict}\n\n"
                f"**Rationale:** {rec.get('rationale') or '—'}\n\n"
                f"The folio is filed on the shelves; the verdict stands on the "
                f"ledger. — The Librarian"
            )
            letter = letters.create(
                sender="Librarian", to="Operator", body=body, subject=subject,
                letter_type="verification")
            try:
                letters.deliver(letter)
            except Exception:
                pass
            return letter.get("id")
        except Exception:
            return None

    def _write_ledger(self, rec: Dict[str, Any], desk) -> Optional[str]:
        """File the decision on the typed memory ledger. Never fatal."""
        try:
            ledger = _ledger_of(desk) if desk is not None else None
            if ledger is None:
                return None
            verdict = rec["verdict"].upper()
            content = (
                f"Verification {rec['id']}: “{_excerpt(rec['task'], 120)}” — "
                f"{verdict} by the Librarian. "
                f"{_excerpt(rec.get('rationale') or '', 200)}"
            )
            ref = "library/verification.json"
            claim_key = f"verification.{rec['id']}"
            proposed = ledger.propose(
                content, kind="decision", source_refs=[ref], confidence=0.95,
                valid_from=_now(), tags=["verification", rec["verdict"]],
                claim_key=claim_key)
            ledger.confirm(proposed["id"])
            return proposed["id"]
        except Exception:
            return None

    # ----------------------------------------------------------------- review

    def review_pending(self, desk, limit: Optional[int] = None) -> List[Dict[str, Any]]:
        """The Librarian's tend pass: weigh every pending record once.

        Returns the records decided on this pass (open/no-job records stay
        pending for a later beat or a manual decision).
        """
        if limit is None:
            limit = _env_int("LIBRARY_VERIFICATION_PER_BEAT", 3)
        decided: List[Dict[str, Any]] = []
        for rec in self.pending():  # oldest first (dict insertion order)
            if len(decided) >= limit:
                break
            verdict, rationale = weigh(desk, rec)
            if verdict is None:
                continue
            try:
                decided.append(self.decide(rec["id"], verdict, rationale, desk=desk))
            except (KeyError, ValueError):
                continue
        return decided


def get_queue(desk) -> Optional[VerificationQueue]:
    """The desk's verification queue, if it has one (fakes may not)."""
    return getattr(desk, "verification", None)