"""Small HTTP surface shared by the desktop, live UI and room bridge."""
import asyncio
import os
from contextlib import asynccontextmanager
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from . import voice, google_live
from .concierge import respond
from .models import ROOT, assigned
from .queue import Desk
from .theme import Theme


def create(lib):
    desk = Desk(lib)

    @asynccontextmanager
    async def lifetime(app):
        from .unsloth import ready
        _, desk.provider = await asyncio.to_thread(ready)
        desk.start()
        task = None
        if os.getenv("LIBRARY_MESH_URL"):
            from .mesh import bridge
            task = asyncio.create_task(bridge(desk))
        try:
            yield
        finally:
            if task:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
            with desk.cv:
                desk.stopping = True
                desk.cv.notify_all()
            await asyncio.to_thread(desk.thread.join, 20)

    app = FastAPI(title="The Library", lifespan=lifetime)
    app.state.desk = desk
    app.mount("/desk", StaticFiles(directory=ROOT / "desk"), name="desk")
    voice.mount(app, desk)

    @app.middleware("http")
    async def local_client(request: Request, call_next):
        host = request.headers.get("host", "")
        origin = request.headers.get("origin")
        if (host.split(":")[0] not in {"localhost", "127.0.0.1", "testserver"} or
                (origin and origin != "http://" + host)):
            return JSONResponse({"error": "Open the local Library desktop."}, 403)
        return await call_next(request)

    @app.post("/api/jarvis")
    def message(data: dict):
        text = str(data.get("input") or "").strip()
        if not text:
            return JSONResponse({"error": "Empty request"}, 400)
        try:
            return respond(desk, text, force=bool(data.get("work")))
        except Exception as exc:
            return JSONResponse({"error": str(exc)}, 503)

    @app.get("/api/jarvis/models")
    def catalog():
        return lib.catalog.snapshot()

    @app.post("/api/jarvis/models")
    def refresh():
        from .audits import refresh
        return refresh(desk)

    @app.post("/api/jarvis/idle")
    def idle(data: dict):
        desk.pause(bool(data["paused"]))
        return {"paused": desk.pause_file.exists()}

    @app.get("/api/jarvis/status")
    def status():
        jobs = desk.jobs()
        return {"phase": desk.phase, "provider": desk.provider, "running": desk.running, "mesh": desk.mesh,
                "open_access": lib.gateway.open_access, "jarvis": assigned("jarvis"),
                "google": google_live.LAST, "librarian": assigned("librarian"),
                "worker": bool(desk.thread and desk.thread.is_alive()),
                "idle": desk.interval > 0 and not desk.pause_file.exists(),
                "interval": desk.interval, "next_idle": desk.next_idle,
                "queue": sum(j["status"] == "queued" for j in jobs),
                "jobs": jobs[-30:], "appearance": Theme(lib).read(),
                "memory": lib.document_rag.status()}

    return app
