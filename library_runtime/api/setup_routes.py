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

    @app.post("/api/setup/verify-key")
    def setup_verify_key(data: dict):
        """Check a provider key the visitor typed before it is saved."""
        try:
            from .. import setup as _setup
            return _setup.verify_key(str(data.get("provider") or ""), str(data.get("key") or ""))
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, 500)

    @app.post("/api/setup/run-model")
    def setup_run_model(data: dict):
        """Start a local inference server for a GGUF the deep scan found."""
        try:
            from .. import deep_scan
            return deep_scan.run_gguf(
                str(data.get("path") or ""),
                port=int(data.get("port") or 8080),
                model_alias=str(data.get("model") or ""))
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, 500)

    @app.post("/api/setup/deep-scan")
    def setup_deep_scan(data: dict):
        """Thorough local-LLM sweep: every well-known inference port on
        loopback + the host's own subnet, plus GGUF files on disk. Never
        blocks the wizard on failure — a bad scan returns an empty result."""
        try:
            from .. import deep_scan
            deep = bool(data.get("deep", True))
            return deep_scan.deep_scan(deep=deep)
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
