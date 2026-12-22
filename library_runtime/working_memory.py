"""The Librarian's working memory: one small, bounded notes file per job.

Operator's design law (2026-12-20): the Librarian must have a *working* memory —
a small state it reads and updates every round — instead of re-sending the
whole world (30k bloated prompts) or re-deriving orientation from the full
evidence trail each round. This module keeps one file per entry job under
``library/working_memory/<entry_id>.json``:

  * ``goal``   — the job this memory serves (first line, trimmed)
  * ``notes``  — append-only bounded notes (max ``MAX_NOTES``, each trimmed
    to ``NOTE_CHARS``); the director files one line per completed round:
    panel/tool/outcome/key result
  * ``status`` — ``open`` until the job is accepted, then ``done``/``blocked``

The director embeds ``digest()`` (default cap 600 chars) in decision prompts
instead of full evidence re-sends. Everything is atomic (tmp + replace) and
best-effort: a corrupt or missing file reads as empty, a write failure never
raises into the job. ``open_job`` prunes open files older than ``STALE_DAYS``
so abandoned jobs cannot accumulate. ``list_open`` exposes the open set for
the memory panel and the status board.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

MAX_NOTES = 8
NOTE_CHARS = 200
DIGEST_DEFAULT = 600
STALE_DAYS = 14
_LOCK = threading.Lock()


def _root(root: Optional[str] = None) -> Path:
    if root:
        return Path(root)
    home = os.environ.get("LIBRARY_HOME")
    return Path(home) if home else Path.cwd()


def wm_dir(root: Optional[str] = None) -> Path:
    return _root(root) / "library" / "working_memory"


def _path(entry_id: str, root: Optional[str] = None) -> Path:
    return wm_dir(root) / f"{entry_id}.json"


def _atomic_write(path: Path, data: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def load(entry_id: str, root: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """The stored memory or None (missing/corrupt reads as empty, never raises)."""
    try:
        path = _path(entry_id, root)
        if not path.exists():
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def open_job(entry_id: str, goal: str, root: Optional[str] = None) -> Dict[str, Any]:
    """Start (or reset) the working memory for a job and prune stale open files."""
    now = dt.datetime.now().isoformat(timespec="seconds")
    data = {"entry_id": entry_id, "goal": str(goal or "")[:300], "status": "open",
            "notes": [], "opened_at": now, "updated_at": now}
    try:
        with _LOCK:
            _prune_stale(root)
            _atomic_write(_path(entry_id, root), data)
    except OSError:
        pass  # best-effort: a job must never die because its scratchpad did not write
    return data


def _prune_stale(root: Optional[str] = None) -> None:
    cutoff = time.time() - STALE_DAYS * 86400
    try:
        for path in wm_dir(root).glob("*.json"):
            try:
                if path.stat().st_mtime < cutoff:
                    # Anything untouched for STALE_DAYS is pruned: stale open
                    # jobs are abandoned (the job either reopens or is gone),
                    # and stale closed records no longer need the scratchpad.
                    path.unlink()
            except OSError:
                pass
    except OSError:
        pass


def note(entry_id: str, text: str, root: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Append one bounded note (FIFO at MAX_NOTES). Returns the updated memory."""
    try:
        with _LOCK:
            data = load(entry_id, root) or {
                "entry_id": entry_id, "goal": "", "status": "open", "notes": []}
            notes = list(data.get("notes") or [])
            notes.append({"ts": dt.datetime.now().isoformat(timespec="seconds"),
                          "text": " ".join(str(text or "").split())[:NOTE_CHARS]})
            data["notes"] = notes[-MAX_NOTES:]
            data["updated_at"] = dt.datetime.now().isoformat(timespec="seconds")
            _atomic_write(_path(entry_id, root), data)
            return data
    except OSError:
        return None


def close(entry_id: str, status: str = "done", root: Optional[str] = None) -> None:
    try:
        with _LOCK:
            data = load(entry_id, root)
            if data is None:
                return
            data["status"] = status if status in ("done", "blocked") else "done"
            data["updated_at"] = dt.datetime.now().isoformat(timespec="seconds")
            _atomic_write(_path(entry_id, root), data)
    except OSError:
        pass


def digest(entry_id: str, limit: int = DIGEST_DEFAULT, root: Optional[str] = None) -> str:
    """Compact prompt-safe text: goal, status, and the bounded notes, newest last."""
    data = load(entry_id, root)
    if not data:
        return ""
    lines = [f"goal: {' '.join(str(data.get('goal') or '').split())[:120]}",
             f"status: {data.get('status', 'open')}"]
    for n in (data.get("notes") or [])[-MAX_NOTES:]:
        text = " ".join(str((n or {}).get("text") or "").split())[:110]
        if text:
            lines.append("- " + text)
    text = "\n".join(lines)
    return text if len(text) <= limit else text[: limit - 1] + "…"


def list_open(root: Optional[str] = None) -> List[Dict[str, Any]]:
    """Open working memories, newest first (observability for the memory panel)."""
    out: List[Dict[str, Any]] = []
    try:
        for path in wm_dir(root).glob("*.json"):
            data = load(path.stem, root)
            if data and data.get("status") == "open":
                out.append({"entry_id": path.stem,
                            "goal": str(data.get("goal") or "")[:160],
                            "note_count": len(data.get("notes") or []),
                            "updated_at": data.get("updated_at", "")})
    except OSError:
        pass
    out.sort(key=lambda d: str(d.get("updated_at", "")), reverse=True)
    return out
