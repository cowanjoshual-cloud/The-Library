"""Refresh before new idle initiatives, yielding between tests when user work arrives."""
import os
import time
from .unsloth import ready


def wanted(desk):
    # Never-accessed gate: no autonomous model audits (provider traffic)
    # until the user has actually used the Library once.
    accessed = desk.user_accessed() if hasattr(desk, "user_accessed") else True
    return (accessed and (desk.refresh_requested or (os.getenv("LIBRARY_MODEL_AUDIT") == "1" and desk.interval > 0
            and not desk.pause_file.exists() and desk.lib.catalog.due())))


def run(desk):
    catalog = desk.lib.catalog
    desk.phase = "Testing models and assigning panels"
    desk.refresh_requested = False

    def pending():
        return desk.stopping or any(j["status"] == "queued" and j["owner"] != "idle" for j in desk.jobs())

    try:
        available, desk.provider = ready()
        if available:
            catalog.audit(interrupted=pending)
        else:
            catalog.data["next"] = int(time.time()) + 60
    except Exception as exc:
        with catalog.lock:
            catalog.data["errors"]["audit"] = type(exc).__name__
            catalog.data["next"] = int(time.time()) + 300
    finally:
        desk.phase = "Ready"


def summary(desk):
    data = desk.lib.catalog.snapshot()
    chosen = ", ".join(role + " → " + name for role, name in data["assignments"].items())
    tested = sum(bool(r.get("tested")) for r in data["models"].values())
    return f"{tested} models tested. " + (chosen or "Panels are using the local model.")


def refresh(desk):
    with desk.cv:
        desk.refresh_requested = True
        desk.cv.notify_all()
    return {"final_answer": "The Librarian will refresh the catalog and test eligible models between jobs."}
