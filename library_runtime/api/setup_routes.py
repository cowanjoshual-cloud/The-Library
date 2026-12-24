"""First-run setup wizard routes (desk/setup.js).

Split out of the api.py monolith on 2026-12-24; bodies verbatim.
"""
from fastapi.responses import JSONResponse

from .. import setup as setup_mod


def mount(app, ctx):
    lib = ctx.lib

    @app.get("/api/setup/status")
    def setup_status():
        return setup_mod.status_payload()

    @app.post("/api/setup/discover")
    def setup_discover(data: dict):
        try:
            return setup_mod.discover(data)
        except Exception as exc:
            return JSONResponse({"error": str(exc)}, 500)

    @app.post("/api/setup/complete")
    def setup_complete(data: dict):
        try:
            out = setup_mod.complete(data)
            model = str(data.get("librarianModel") or "").strip()
            if model:
                lib.chat_model = model
            return out
        except Exception as exc:
            return JSONResponse({"error": str(exc)}, 500)

    @app.post("/api/setup/verify-gemini")
    def setup_verify_gemini():
        try:
            out = setup_mod.verify_gemini()
            return JSONResponse(out, status_code=200 if out.get("ok") else 400)
        except Exception as exc:
            return JSONResponse({"ok": False, "verified": False, "message": str(exc)}, status_code=500)
