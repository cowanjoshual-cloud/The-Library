"""One writer for jobs, one worker for the main model, independent chat and speech."""
import os
import threading
import time
from pathlib import Path
from jobs import JobStore, QUEUED, WORKING, DISPATCHED
from .idle import agenda
from . import audits
from .catalog import Catalog
from .models import assigned
from .specialists import register


class Desk:
    def __init__(self, lib):
        self.lib = lib
        register(lib)
        lib.catalog = Catalog(lib)
        self.refresh_requested = False
        base = Path(lib.memory.storage_dir)
        self.store = JobStore(str(base / "jobs.json"))
        self.pause_file = base / "idle.paused"
        self.cv = threading.Condition()
        self.running = None
        self.phase = "Ready"
        self.stopping = False
        self.interval = float(os.getenv("LIBRARY_IDLE_SECONDS", "300"))
        self.next_idle = time.time() + self.interval
        self.provider = "Starting"
        self.mesh = "Off"
        self.thread = None

    def start(self):
        with self.cv:
            if self.thread and self.thread.is_alive():
                return
            for j in self.store.list():
                if j["panel"] == "librarian" and j["status"] in (WORKING, DISPATCHED):
                    self.store.fail(j["id"], {"final_answer": "Interrupted. Check existing actions before retrying."})
            self.stopping = False
            self.thread = threading.Thread(name="librarian", target=self.loop, daemon=True)
            self.thread.start()

    def enqueue(self, text, owner="jarvis", model=None, key=None):
        with self.cv:
            if key and self.store.get(key):
                return self.store.get(key)
            job = self.store.create("librarian", owner, {"text": text, "model": model}, job_id=key)
            self.next_idle = time.time() + self.interval
            self.cv.notify_all()
            return job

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
            return [j for j in self.store.list() if j["panel"] == "librarian"]

    def select(self):
        jobs = self.jobs()
        pending = [j for j in jobs if j["status"] == QUEUED]
        for job in pending:
            if job["owner"] != "idle":
                return job
        if self.interval > 0 and not self.pause_file.exists():
            if pending:
                return pending[0]
            if time.time() >= self.next_idle:
                return self.enqueue(agenda(self.lib, [j for j in jobs if j["owner"] == "idle"]), "idle")

    def loop(self):
        while True:
            with self.cv:
                if self.stopping:
                    return
                job = self.select()
                audit = not job and audits.wanted(self)
                if not job and not audit:
                    self.cv.wait(2)
                    continue
            if audit:
                audits.run(self)
                continue
            from .unsloth import ready
            available, self.provider = ready()
            with self.cv:
                if self.stopping:
                    return
                if not available:
                    self.phase = self.provider
                    self.cv.wait(6)
                    continue
                job = self.select()
                if not job:
                    continue
                self.running = jid = job["id"]
                self.store.dispatch(jid)
                self.store.mark_working(jid)
            try:
                model = os.getenv("LIBRARY_LIBRARIAN_MODEL") or job["payload"].get("model") or getattr(self.lib, "chat_model", None)
                res = self.lib.process_input(job["owner"], job["payload"]["text"],
                                             model=model or assigned("librarian"), directed=True,
                                             progress=lambda phase: setattr(self, "phase", phase))
                ok = res.get("status") == "success"
                result = {k: res[k] for k in ("entry_id", "final_answer", "steps_count") if k in res}
            except Exception as exc:
                ok, result = False, {"final_answer": f"Work interrupted. {exc}"}
            with self.cv:
                (self.store.complete if ok else self.store.fail)(jid, result)
                self.running, self.phase = None, "Ready"
                self.next_idle = time.time() + self.interval
                self.cv.notify_all()
