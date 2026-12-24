"""Concierge/Librarian chat, change requests, council room, and the
concierge control surface (model refresh, idle pause, status).

Split out of the api.py monolith on 2026-12-24. Route bodies are verbatim
from the former create(); `lib`/`desk` come from the Ctx aliases below.
"""
import json
import os
import threading
from fastapi import Request
from fastapi.responses import JSONResponse

from .. import google_live, presence, voice
from ..concierge import respond
from ..letters import summary as letters_summary
from ..models import assigned
from ..theme import Theme


def mount(app, ctx):
    lib = ctx.lib
    desk = ctx.desk
    from .. import setup as setup_mod

    @app.post("/api/concierge")
    @app.post("/api/jarvis")
    def message(data: dict):
        text = str(data.get("input") or "").strip()
        if not text:
            return JSONResponse({"error": "Empty request"}, 400)
        try:
            if str(data.get("who") or "").lower() == "librarian":
                # Her own chat thread: she answers directly, synchronously.
                return respond(desk, text, owner="librarian", direct=True)
            return respond(desk, text, force=data.get("work") is True)
        except Exception as exc:
            return JSONResponse({"error": str(exc)}, 503)

    @app.get("/api/concierge/models")
    @app.get("/api/jarvis/models")
    def catalog():
        return lib.catalog.snapshot()

    @app.get("/api/change-requests")
    def change_requests_list():
        items = desk.verification.summary().get("items", [])
        return {"changeRequests": list(reversed(items))}

    @app.post("/api/change-requests")
    def change_requests_create(data: dict):
        title = str(data.get("title") or "").strip()
        task = str(data.get("task") or data.get("details") or title).strip()
        if not task:
            return JSONResponse({"error": "title or task required"}, status_code=400)
        try:
            rec = desk.verification.submit(task, submitted_by=str(data.get("submitted_by") or "concierge"))
            return JSONResponse({"ok": True, "changeRequest": rec}, status_code=201)
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)

    @app.post("/api/change-requests/{cid}/decide")
    def change_requests_decide(cid: str, data: dict):
        action = str(data.get("action") or "").strip().lower()
        if action not in ("approve", "reject"):
            return JSONResponse({"error": "action must be approve or reject"}, status_code=400)
        verdict = "accepted" if action == "approve" else "rejected"
        rationale = str(data.get("reason") or ("Approved by Operator" if action == "approve" else "Rejected by Operator"))
        try:
            rec = desk.verification.decide(cid, verdict, rationale, desk=desk, decided_by="librarian")
            return {"ok": True, "changeRequest": rec}
        except (KeyError, ValueError) as exc:
            return JSONResponse({"error": str(exc)}, status_code=404)

    @app.get("/api/concierge/chat")
    @app.get("/api/jarvis/chat")
    def jarvis_chat_get():
        from .. import concierge
        return {
            "history": concierge.chat_log("jarvis"),
            "router": None,
            "pendingVerifications": desk.verification.summary().get("items", []),
        }

    @app.post("/api/concierge/chat")
    @app.post("/api/jarvis/chat")
    def jarvis_chat_post(data: dict):
        text = str(data.get("input") or "").strip()
        if not text:
            return JSONResponse({"error": "Empty request"}, 400)
        try:
            return respond(desk, text, force=data.get("work") is True)
        except Exception as exc:
            return JSONResponse({"error": str(exc)}, 503)

    @app.get("/api/librarian/chat")
    def librarian_chat_get():
        from .. import concierge
        lib = getattr(desk, "lib", None)
        model = (getattr(desk, "librarian_model", "")
                 or getattr(lib, "chat_model", "") or "")
        return {
            "model": model,
            "customModelUrl": "",
            "history": concierge.chat_log("librarian"),
            "verifications": desk.verification.summary().get("items", []),
        }

    @app.post("/api/librarian/chat")
    def librarian_chat_post(data: dict):
        text = str(data.get("input") or "").strip()
        if not text:
            return JSONResponse({"error": "Empty request"}, 400)
        try:
            return respond(desk, text, owner="librarian", direct=True)
        except Exception as exc:
            return JSONResponse({"error": str(exc)}, 503)

    # -------- L5 council room (REDESIGN_2026-12-19) ------------------------
    from .. import council as council_mod

    @app.get("/api/council")
    def council_state():
        return {
            "enabled": council_mod.enabled(),
            "members": council_mod.DEFAULT_MEMBERS,
            "seatable": council_mod.seatable_panels(getattr(desk, "lib", None)),
            "rounds": council_mod.default_rounds(),
            "history": council_mod.history(),
        }

    @app.post("/api/council/message")
    async def council_message(req: Request):
        from fastapi.responses import StreamingResponse
        data = await req.json()
        text = str(data.get("input") or "").strip()
        members = data.get("members") or None
        rounds = data.get("rounds")
        if not text:
            return JSONResponse({"error": "Empty request"}, status_code=400)
        if not council_mod.enabled():
            return JSONResponse({"error": "Council room disabled (LIBRARY_COUNCIL=0)"}, status_code=400)
        if isinstance(rounds, str) and rounds.strip().isdigit():
            rounds = int(rounds)

        def gen():
            import queue as _q
            events: _q.Queue = _q.Queue()
            yield ("event: status\ndata: " + json.dumps(
                {"stage": "convened", "members": [council_mod._label(m) for m in (members or council_mod.DEFAULT_MEMBERS)]}) + "\n\n")

            def on_reply(rec):
                events.put(rec)

            def run():
                try:
                    result = council_mod.convene(desk, text, members=members,
                                                rounds=rounds, on_reply=on_reply)
                    events.put({"_final": result})
                except Exception as exc:
                    events.put({"_final": {"error": str(exc)[:300]}})

            threading.Thread(target=run, daemon=True).start()
            final = None
            while final is None:
                item = events.get()
                if "_final" in item:
                    final = item.pop("_final")
                    break
                yield "event: reply\ndata: " + json.dumps(item, default=str) + "\n\n"
            yield "event: done\ndata: " + json.dumps(final, default=str) + "\n\n"

        return StreamingResponse(gen(), media_type="text/event-stream")

    @app.post("/api/concierge/models")
    @app.post("/api/jarvis/models")
    def refresh():
        from ..audits import refresh
        return refresh(desk)

    @app.post("/api/concierge/idle")
    @app.post("/api/jarvis/idle")
    def idle(data: dict):
        desk.pause(bool(data["paused"]))
        return {"paused": desk.pause_file.exists()}

    @app.get("/api/concierge/status")
    @app.get("/api/jarvis/status")
    def status():
        jobs = desk.jobs()
        setup_snap = setup_mod.load()
        return {"phase": desk.phase, "provider": desk.provider, "running": desk.running, "mesh": desk.mesh,
                "open_access": lib.gateway.open_access,
                "userName": setup_snap.get("user_name") or "",
                "userEmail": setup_snap.get("user_email") or "",
                "concierge": assigned("jarvis"),
                "jarvis": assigned("jarvis"),
                "google": google_live.LAST, "librarian": assigned("librarian"),
                "worker": bool(desk.thread and desk.thread.is_alive()),
                "idle": desk.interval > 0 and not desk.pause_file.exists(),
                "interval": desk.interval, "next_idle": desk.next_idle,
                "queue": sum(j["status"] == "queued" for j in jobs),
                "jobs": jobs[-30:], "appearance": Theme(lib).read(),
                "evidence": _recent_evidence(lib),
                "letters": letters_summary(),
                "voice": voice.brief(),
                "gpu": desk.broker.brief(),
                "memory": lib.document_rag.status(),
                "heartbeat": desk.heartbeat.status(),
                "presence": presence.snapshot(desk),
                "verification": {k: v for k, v in desk.verification.summary().items()
                                 if k != "items"}}

def _recent_evidence(lib, limit=8):
    """Newest persisted evidence rows, for the live thinking display."""
    ev_dir = os.path.join(str(getattr(lib, "base_dir", "") or "."), "library", "evidence")
    try:
        files = sorted((f for f in os.listdir(ev_dir) if f.endswith(".json")),
                       key=lambda f: os.path.getmtime(os.path.join(ev_dir, f)), reverse=True)
    except OSError:
        return []
    out = []
    for f in files[:limit]:
        try:
            with open(os.path.join(ev_dir, f), encoding="utf-8") as fh:
                data = json.load(fh)
            label = data.get("command") or data.get("path") or f
            out.append({"file": f, "label": str(label)[:140]})
        except Exception:
            out.append({"file": f, "label": f})
    return out
