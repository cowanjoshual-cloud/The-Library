"""One safe JSON file store for the Library's operator/state files.

Every store in the codebase that grew up independently does its own
tmp+replace dance (the good ones) or doesn't (the gui config writes —
a crash mid-write corrupts models.json while model_defaults is
re-reading it). JsonStore standardises it:

- atomic write (tmp file in the same dir + os.replace)
- a per-path process lock, so threads don't interleave read-modify-write
- corrupt files are quarantined (``<name>.corrupt.<stamp>.<pid>``) and
  the caller gets its default back, instead of every reader crashing
  on the same parse error forever (the jobs.py pattern, generalised)
"""
from __future__ import annotations

import copy
import json
import logging
import os
import threading
import time
from pathlib import Path
from typing import Any, Callable, Union

log = logging.getLogger(__name__)

_LOCKS: dict = {}
_LOCKS_GUARD = threading.Lock()


def _lock_for(path: Path) -> threading.RLock:
    # RLock: JsonStore.update() holds the lock across read-modify-write
    # and then calls atomic_write_json(), which takes the same lock.
    key = str(path.resolve())
    with _LOCKS_GUARD:
        return _LOCKS.setdefault(key, threading.RLock())


def atomic_write_json(path: Union[str, Path], data: Any) -> None:
    """Write JSON atomically (tmp + os.replace) under the per-path lock."""
    p = Path(path)
    with _lock_for(p):
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(p.suffix + f".tmp.{os.getpid()}.{threading.get_ident()}")
        try:
            with tmp.open("w", encoding="utf-8") as fh:
                json.dump(data, fh, indent=2)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, p)
        finally:
            try:
                if tmp.exists():
                    tmp.unlink()
            except OSError:
                pass


def read_json(path: Union[str, Path], default: Any = None) -> Any:
    """Read JSON; missing -> default copy. Corrupt -> quarantine + default."""
    p = Path(path)
    try:
        with p.open(encoding="utf-8") as fh:
            return json.load(fh)
    except FileNotFoundError:
        return copy.deepcopy(default)
    except ValueError as exc:
        stamp = time.strftime("%Y%m%d%H%M%S")
        quarantine = p.with_name(f"{p.name}.corrupt.{stamp}.{os.getpid()}")
        try:
            os.replace(p, quarantine)
            log.warning("quarantined corrupt JSON %s -> %s (%s)", p, quarantine, exc)
        except OSError:
            log.warning("corrupt JSON at %s (%s); could not quarantine", p, exc)
        return copy.deepcopy(default)


class JsonStore:
    """A single JSON document with atomic, locked read-modify-write."""

    def __init__(self, path: Union[str, Path]):
        self.path = Path(path)
        self._lock = _lock_for(self.path)

    def read(self, default: Any = None) -> Any:
        with self._lock:
            return read_json(self.path, default)

    def write(self, data: Any) -> None:
        atomic_write_json(self.path, data)

    def update(self, mutator: Callable[[Any], Any], default: Any = None) -> Any:
        """Locked read → mutator(current) → atomic write. Returns the new data."""
        with self._lock:
            current = read_json(self.path, default)
            new = mutator(current)
            atomic_write_json(self.path, new)
            return new
