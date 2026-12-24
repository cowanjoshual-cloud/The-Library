"""Panel activity logging — every panel run is recorded to library/activity/<panel_id>.jsonl.

Every execution (from chat routing, direct GUI runs, or manual tests) appends one JSON
line so the GUI can show what each panel is doing and what it has done. Live state
(running / idle / last_error) is kept in library/activity/_state.json.
"""
import json
import os
import threading
import time

ACTIVITY_DIR = os.path.join(os.getenv("LIBRARY_HOME") or os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "library", "activity")
_lock = threading.Lock()


def log_run(panel_id: str, caller: str, input_data, output_data, duration_ms: int, status: str = "success"):
    os.makedirs(ACTIVITY_DIR, exist_ok=True)
    entry = {
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "panel": panel_id,
        "caller": caller,  # "chat", "gui", "router", ...
        "input": _trim(input_data, 1500),
        "output": _trim(output_data, 3000),
        "duration_ms": duration_ms,
        "status": status,
    }
    with _lock:
        with open(os.path.join(ACTIVITY_DIR, f"{panel_id}.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        _set_state(panel_id, status)
    return entry


def recent(panel_id: str, limit: int = 50):
    path = os.path.join(ACTIVITY_DIR, f"{panel_id}.jsonl")
    if not os.path.exists(path):
        return []
    with _lock:
        lines = open(path, encoding="utf-8").read().splitlines()
    out = []
    for ln in lines[-limit:]:
        try:
            out.append(json.loads(ln))
        except Exception:
            pass
    return list(reversed(out))


def get_state(panel_id: str = None):
    path = os.path.join(ACTIVITY_DIR, "_state.json")
    with _lock:
        state = {}
        if os.path.exists(path):
            try:
                with open(path, encoding="utf-8") as f:
                    state = json.load(f)
            except Exception:
                state = {}
    if panel_id:
        return state.get(panel_id, {"status": "idle"})
    return state


def set_live(panel_id: str, live: str):
    """Mark transient live state: 'running' etc. (not persisted to the run log)."""
    os.makedirs(ACTIVITY_DIR, exist_ok=True)
    with _lock:
        path = os.path.join(ACTIVITY_DIR, "_state.json")
        state = {}
        if os.path.exists(path):
            try:
                with open(path, encoding="utf-8") as f:
                    state = json.load(f)
            except Exception:
                state = {}
        st = state.setdefault(panel_id, {})
        st["status"] = live
        st["updated"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(state, f, indent=1)
        os.replace(tmp, path)


def _set_state(panel_id: str, status: str):
    """Persists panel status atomically to _state.json (caller should hold _lock)."""
    path = os.path.join(ACTIVITY_DIR, "_state.json")
    state = {}
    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as f:
                state = json.load(f)
        except Exception:
            state = {}
    st = state.setdefault(panel_id, {})
    st["status"] = status
    st["updated"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=1)
    os.replace(tmp, path)


def clear(panel_id: str) -> bool:
    """Clears the activity log for a specific panel. Returns True if cleared."""
    path = os.path.join(ACTIVITY_DIR, f"{panel_id}.jsonl")
    with _lock:
        if os.path.exists(path):
            os.remove(path)
            return True
    return False


def panel_ids() -> list:
    """Returns list of panel IDs that have recorded activity logs."""
    if not os.path.exists(ACTIVITY_DIR):
        return []
    return [
        f[:-6] for f in os.listdir(ACTIVITY_DIR)
        if f.endswith(".jsonl")
    ]


def _trim(obj, n):
    if isinstance(obj, str):
        return obj[:n]
    try:
        s = json.dumps(obj, ensure_ascii=False)
    except Exception:
        s = str(obj)
    return s[:n]
