"""Refresh before new idle initiatives, yielding between tests when user work arrives."""
import os
import time
from .local_studio import ready


def wanted(desk):
    # Never-accessed gate: no autonomous model audits (provider traffic)
    # until the user has actually used the Library once.
    accessed = desk.user_accessed() if hasattr(desk, "user_accessed") else True
    if not accessed:
        return False
    if desk.refresh_requested:
        return True
    if os.getenv("LIBRARY_MODEL_AUDIT") != "1" or desk.interval <= 0:
        return False
    catalog = desk.lib.catalog
    # R2 (Operator, 2026-12-17): the model check fires at least once daily even
    # while idle work is paused, and library errors pull it sooner via
    # Catalog.note_error(). The catalog's own `next` floor keeps a failing
    # provider from spinning the worker between attempts.
    if catalog.daily_due():
        return True
    return not desk.pause_file.exists() and catalog.due()


def run(desk):
    catalog = desk.lib.catalog
    desk.phase = "Testing models and assigning panels"
    desk.refresh_requested = False

    def pending():
        if desk.stopping:
            return True
        if any(j["status"] == "queued" and j["owner"] != "idle" for j in desk.jobs()):
            return True
        # Yield between audit batches when an idle dispatch is due (X5 root
        # cause, 2026-12-18): the audit must never starve idle initiative. A
        # yield here defers the audit ~2 min (catalog sets next=+120) so the
        # worker picks the idle job up on its next loop instead.
        return (desk.interval > 0 and not desk.pause_file.exists()
                and desk.user_accessed() and time.time() >= desk.next_idle)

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
