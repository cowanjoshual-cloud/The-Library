"""The Library's HTTP surface: app creation, middleware, static mounts,
and the route groups (chat, setup, google, system, memory, letters).

Split from the 1093-line api.py monolith on 2026-12-24, mirroring the
server/ split of server.ts: create() stays here (Desk, lifespan, auth and
host middleware, statics) and each route family lives in its own module,
mounted with (app, ctx). `from library_runtime.api import create` keeps
working for gui.py and any future consumer.
"""
import asyncio
from contextlib import asynccontextmanager
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from .. import voice
from ..models import ROOT
from ..queue import Desk
from ..shelf_api import mount_shelves


def create(lib):
    desk = Desk(lib)

    @asynccontextmanager
    async def lifetime(app):
        from ..local_studio import ready
        _, desk.provider = await asyncio.to_thread(ready)
        desk.start()
        task = None
        from ..mesh import bridge
        task = asyncio.create_task(bridge(desk))
        try:
            yield
        finally:
            if task:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
            hub = current_hub()
            if hub is not None:
                await hub.close_all()
            try:
                desk.heartbeat.stop()
            except Exception:
                pass
            with desk.cv:
                desk.stopping = True
                desk.cv.notify_all()
            await asyncio.to_thread(desk.thread.join, 20)

    app = FastAPI(title="The Library", lifespan=lifetime)
    app.state.desk = desk
    # Panels (e.g. the model-check panel) reach the Desk through the facade so
    # they can queue an async audit (refresh_requested) instead of blocking the
    # event loop with a synchronous probe. Set before any request can arrive.
    lib.desk = desk
    class NoCacheStaticFiles(StaticFiles):
        # Desk JS/CSS/HTML always fresh (Operator, 2026-12-20: after a fix landed on
        # the laptop the page looked identical — Chrome had cached the old files).
        def file_response(self, full_path, stat_result, scope, status_code=200):
            response = super().file_response(full_path, stat_result, scope, status_code)
            response.headers["Cache-Control"] = "no-cache"
            return response

    app.mount("/desk", NoCacheStaticFiles(directory=ROOT / "desk"), name="desk")
    # The hall's house art (murals, stained glass, tapestries) lives under
    # src/assets and is referenced by world.js at /src/assets/... — without
    # this mount every image 404s and the 3D hall renders bare (2026-12-16).
    app.mount("/src/assets", StaticFiles(directory=ROOT / "src" / "assets"),
              name="src-assets")

    @app.get("/favicon.ico", include_in_schema=False)
    def favicon():
        return FileResponse(ROOT / "desk" / "assets" / "flower-of-life.svg",
                            media_type="image/svg+xml")

    voice.mount(app, desk)
    from ..mesh import mount as _mesh_mount, current_hub
    _mesh_mount(app, desk)
    mount_shelves(app, str(ROOT))

    @app.get("/vendor/d3.min.js", include_in_schema=False)
    def vendor_d3():
        target = ROOT / "node_modules" / "d3" / "dist" / "d3.min.js"
        if target.is_file():
            return FileResponse(target, media_type="application/javascript")
        return JSONResponse({"error": "d3 not installed locally"}, status_code=404)

    @app.get("/vendor/firebase/firebase-app-compat.js", include_in_schema=False)
    def vendor_firebase_app():
        target = ROOT / "node_modules" / "firebase" / "firebase-app-compat.js"
        if target.is_file():
            return FileResponse(target, media_type="application/javascript")
        return JSONResponse({"error": "firebase not installed locally"}, status_code=404)

    @app.get("/vendor/firebase/firebase-auth-compat.js", include_in_schema=False)
    def vendor_firebase_auth():
        target = ROOT / "node_modules" / "firebase" / "firebase-auth-compat.js"
        if target.is_file():
            return FileResponse(target, media_type="application/javascript")
        return JSONResponse({"error": "firebase not installed locally"}, status_code=404)

    @app.middleware("http")
    async def local_client(request: Request, call_next):
        # Optional shared-secret token (LIBRARY_API_TOKEN). The Host-header
        # check below stops DNS-rebinding from a browser, but Host is
        # client-controlled: anything that can reach a 0.0.0.0 bind can
        # simply send "Host: localhost". When the operator sets a token,
        # /api routes (except health) additionally require it, so a
        # non-loopback bind is authenticated, not just polite.
        from .. import settings
        token = settings.api_token()
        path = request.url.path
        if token and path.startswith("/api/") and path != "/api/health":
            if request.headers.get("x-library-token", "") != token:
                return JSONResponse({"error": "library token required"}, status_code=401)
        host = request.headers.get("host", "")
        origin = request.headers.get("origin")
        # Loopback always; LIBRARY_ALLOWED_HOSTS adds operator-chosen names
        # (e.g. this host's Tailscale IP/name) so the GUI can be opened
        # from the operator's other machines without an SSH tunnel.
        allowed = {"localhost", "127.0.0.1", "testserver"} | settings.allowed_hosts()
        if (host.split(":")[0].lower().rstrip(".") not in allowed or
                (origin and origin not in ("http://" + host, "https://" + host))):
            return JSONResponse({"error": "Open the local Library desktop."}, 403)
        # First-access gate: only an actual submission counts (chat/work
        # POSTs, panel runs, letter writes) — page loads and status polls
        # from an already-open tab must NOT unlock autonomous idle work.
        path = request.url.path
        if request.method == "POST" and (
                path in ("/api/concierge", "/api/jarvis", "/api/chat",
                         "/api/concierge/chat", "/api/jarvis/chat",
                         "/api/librarian/chat", "/api/memory/adventure",
                         "/api/memory/multistream", "/api/council/message")
                or path.endswith("/run")
                or path.startswith("/api/letters")):
            note = getattr(getattr(request.app.state, "desk", None), "note_access", None)
            if note:
                try:
                    note()
                except Exception:
                    pass
        return await call_next(request)


    # -------- Route groups (split out 2026-12-24) ----------------------------
    from ..multi_stream import MultiStreamEngine

    class Ctx:
        """Everything the route groups need from create()'s scope."""

        def __init__(self, lib, desk, ms_engine):
            self.lib = lib
            self.desk = desk
            self.ms_engine = ms_engine

    ctx = Ctx(lib, desk, MultiStreamEngine(ROOT))

    from . import (chat, google_routes, letters_routes, memory_routes,
                   setup_routes, system_routes)
    for group in (chat, setup_routes, google_routes, system_routes,
                  memory_routes, letters_routes):
        group.mount(app, ctx)

    return app
