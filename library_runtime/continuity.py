"""A5 — The Librarian's continuity file.

The heartbeat is the Librarian's pulse, but a pulse alone is not memory. This
module keeps a small session-memory file — ``library/continuity.json`` — that
the Librarian *reads at each beat* (what it was doing, which loops are open,
what it promised Operator) and *updates at the end of each beat*, so "the
librarian" persists across beats and across restarts.

The file carries:

* ``state`` / ``was_doing`` — the pulse state and the desk phase at the last
  beat, so a restarted Librarian picks up mid-thought instead of starting
  cold;
* ``open_loops`` — derived from real signals: queued jobs, letters awaiting a
  reply, verifications awaiting a verdict, a running job;
* ``promises`` — letters addressed to Operator that have not been answered (the
  Librarian's standing debts to its human);
* ``notes`` — an append-only journal of what the Librarian noticed, filed on
  state transitions and every ``CONTINUITY_EVERY`` beats (default 10), so the
  file narrates the day the way day-books do;
* ``seed`` — when the file is first born, a seed drawn from the latest
  day-book, so continuity begins with what actually happened.

Every write is atomic (tmp + replace). A corrupt or missing file reseeds
quietly; a continuity failure never kills the pulse.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional


def _env_int(name: str, default: int) -> int:
    try:
        v = int(float(os.getenv(name, "")))
        if v > 0:
            return v
    except (TypeError, ValueError):
        pass
    return default


def _now() -> str:
    return dt.datetime.now().strftime("%Y-%m-%dT%H:%M:%S")


def _excerpt(text: str, limit: int = 160) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


MAX_NOTES = 30


def continuity_path(root: Optional[str] = None) -> Path:
    """``<root>/library/continuity.json`` (root defaults to LIBRARY_HOME)."""
    if root:
        base = Path(root)
    else:
        home = os.environ.get("LIBRARY_HOME")
        base = Path(home) if home else Path(__file__).resolve().parent.parent
    return base / "library" / "continuity.json"


def latest_daybook(shelves_root: Optional[str] = None) -> Optional[Dict[str, str]]:
    """The newest day-book page under ``<root>/library/shelves/days``.

    Returns ``{"day": "2026-12-15", "text": "..."}`` or None. Used only to
    seed the continuity file when it is first born.
    """
    if shelves_root:
        base = Path(shelves_root)
    else:
        home = os.environ.get("LIBRARY_HOME")
        base = Path(home) if home else Path(__file__).resolve().parent.parent
    days_dir = base / "library" / "shelves" / "days"
    if not days_dir.is_dir():
        return None
    pages = sorted(p for p in days_dir.glob("*.md"))
    if not pages:
        return None
    page = pages[-1]
    try:
        text = page.read_text(encoding="utf-8")
    except OSError:
        return None
    day = page.stem
    # Seed line: the "Records on this day" summary, else the first line.
    seed = ""
    for line in text.splitlines():
        if line.startswith("Records on this day"):
            seed = line
            break
    if not seed:
        for line in text.splitlines():
            if line.strip():
                seed = line.lstrip("# ").strip()
                break
    return {"day": day, "text": seed}


class Continuity:
    """The Librarian's session memory across beats and restarts."""

    def __init__(self, path: Optional[str] = None,
                 shelves_root: Optional[str] = None):
        self.path = Path(path) if path else continuity_path()
        self.shelves_root = shelves_root
        self.lock = threading.RLock()
        self.note_every = _env_int("LIBRARY_CONTINUITY_EVERY", 10)
        self._data: Dict[str, Any] = self._load()

    # ------------------------------------------------------------------ store

    def _blank(self) -> Dict[str, Any]:
        return {"version": 1, "updated_at": None, "beat": 0, "state": None,
                "was_doing": "", "open_loops": [], "promises": [],
                "notes": [], "seed": None}

    def _load(self) -> Dict[str, Any]:
        if not self.path.is_file():
            return self._blank()
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return self._blank()
        if not isinstance(data, dict):
            return self._blank()
        blank = self._blank()
        blank.update({k: data[k] for k in blank if k in data})
        if not isinstance(blank.get("notes"), list):
            blank["notes"] = []
        if not isinstance(blank.get("open_loops"), list):
            blank["open_loops"] = []
        if not isinstance(blank.get("promises"), list):
            blank["promises"] = []
        return blank

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._data, indent=2, ensure_ascii=False),
                       encoding="utf-8")
        os.replace(tmp, self.path)

    # ------------------------------------------------------------------- read

    def read(self) -> Dict[str, Any]:
        with self.lock:
            return json.loads(json.dumps(self._data))  # deep copy

    def summary(self) -> Dict[str, Any]:
        d = self.read()
        notes = d.get("notes") or []
        return {
            "path": str(self.path),
            "updated_at": d.get("updated_at"),
            "beat": d.get("beat"),
            "state": d.get("state"),
            "was_doing": d.get("was_doing"),
            "open_loops": d.get("open_loops") or [],
            "promises": d.get("promises") or [],
            "note_count": len(notes),
            "recent_notes": notes[-5:],
            "seed": d.get("seed"),
        }

    # ------------------------------------------------------------------- seed

    def seed(self) -> Dict[str, Any]:
        """Born from the latest day-book when the file does not exist yet."""
        with self.lock:
            if self._data.get("updated_at"):
                return self._data  # already alive
            book = latest_daybook(self.shelves_root)
            if book:
                self._data["seed"] = book
                self._data["notes"] = [{
                    "at": _now(), "beat": 0,
                    "text": f"Continuity opens with the day-book of "
                            f"{book['day']}: {book['text']}",
                }]
            self._data["updated_at"] = _now()
            self._save()
            return self._data

    # ------------------------------------------------------------------- touch

    def touch(self, record: Dict[str, Any], sig: Optional[Dict[str, Any]] = None,
              phase: str = "", desk=None) -> Dict[str, Any]:
        """End-of-beat update: state, open loops, promises, and (sometimes)
        a note. Never raises — the pulse must not die over continuity."""
        sig = sig or {}
        record = record or {}
        try:
            with self.lock:
                if not self._data.get("updated_at"):
                    try:
                        self.seed()
                    except Exception:
                        pass  # a broken save target must not blank the beat
                beat = int(record.get("beat") or 0)
                state = str(record.get("state") or "")
                self._data["updated_at"] = _now()
                self._data["beat"] = beat
                self._data["state"] = state
                self._data["was_doing"] = _excerpt(phase or record.get("reason") or "")

                # -- open loops, derived from real signals --------------------
                loops: List[Dict[str, Any]] = []
                queued = int(sig.get("queued") or 0)
                if queued:
                    loops.append({"kind": "jobs", "count": queued,
                                  "text": f"{queued} job(s) in the queue"})
                if sig.get("running"):
                    loops.append({"kind": "running", "count": 1,
                                  "text": f"a job is running ({phase or 'in flight'})"})
                letters = int(sig.get("pending_letters") or 0)
                if letters:
                    loops.append({"kind": "letters", "count": letters,
                                  "text": f"{letters} letter(s) await a reply"})
                verdicts = int(sig.get("pending_verifications") or 0)
                if verdicts:
                    loops.append({"kind": "verifications", "count": verdicts,
                                  "text": f"{verdicts} task(s) await the Librarian's verdict"})
                if sig.get("paused"):
                    loops.append({"kind": "paused", "count": 1,
                                  "text": "the desk is paused — the library is resting"})
                self._data["open_loops"] = loops

                # -- promises to Operator: unanswered letters addressed to him ----
                self._data["promises"] = self._promises(desk)

                # -- a note on transitions and every note_every beats ---------
                prev_state = self._data.get("_last_state")
                notes = self._data.setdefault("notes", [])
                if beat and (state != prev_state or beat % self.note_every == 0):
                    notes.append({
                        "at": _now(), "beat": beat,
                        "text": _excerpt(
                            f"{state}: {record.get('reason') or phase or 'the beat is logged'}"),
                    })
                    self._data["notes"] = notes[-MAX_NOTES:]
                self._data["_last_state"] = state
                self._save()
                return self.read()
        except Exception:
            return self.read()

    def _promises(self, desk) -> List[Dict[str, Any]]:
        """Letters addressed to the operator that await a reply — the Librarian's
        standing debts. Best-effort: no desk or no letters is simply none."""
        try:
            import os
            from . import letters as _letters
            out = []
            target = os.getenv("LIBRARY_USER_NAME", "operator").lower()
            for letter in _letters.all_letters():
                to = str(letter.get("to") or "").lower()
                if to and target not in to and "operator" not in to:
                    continue
                if letter.get("status") in ("replied", "archived"):
                    continue
                if letter.get("replied_by"):
                    continue
                out.append({"kind": "letter", "id": letter.get("id"),
                            "text": _excerpt(letter.get("subject") or "a letter to the operator")})
            return out[:8]
        except Exception:
            return []

    # ------------------------------------------------------------------- note

    def note(self, text: str, beat: int = 0) -> Dict[str, Any]:
        """File a note by hand (the Librarian's own voice, or an operator's)."""
        text = _excerpt(str(text or "").strip())
        if not text:
            return self.read()
        with self.lock:
            if not self._data.get("updated_at"):
                self.seed()
            notes = self._data.setdefault("notes", [])
            notes.append({"at": _now(), "beat": beat, "text": text})
            self._data["notes"] = notes[-MAX_NOTES:]
            self._save()
            return self.read()