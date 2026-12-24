"""Small HTTP surface shared by the desktop, live UI and room bridge."""
import asyncio
import json
import os
import threading
from contextlib import asynccontextmanager
from typing import Any
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from . import voice, google_live
from .concierge import respond
from . import presence
from .letters import summary as letters_summary
from .letters import list_letters, load as load_letter, mark_read as mark_letter_read
from .letters import compose_group_reply
from .models import ROOT, assigned
from .queue import Desk
from .shelf_api import mount_shelves
from .theme import Theme


def create(lib):
    desk = Desk(lib)

    @asynccontextmanager
    async def lifetime(app):
        from .local_studio import ready
        _, desk.provider = await asyncio.to_thread(ready)
        desk.start()
        task = None
        from .mesh import bridge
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
    from .mesh import mount as _mesh_mount, current_hub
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
        from . import settings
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

    # -------- First-run setup wizard (desk/setup.js) ------------------------
    from . import setup as setup_mod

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

    # -------- Google Sign-In, Profile & Guarded Gmail APIs ----------------
    _GOOGLE_SCOPES = [
        "https://www.googleapis.com/auth/userinfo.profile",
        "https://www.googleapis.com/auth/userinfo.email",
        "https://www.googleapis.com/auth/gmail.modify",
        "https://www.googleapis.com/auth/calendar",
        "https://www.googleapis.com/auth/drive",
        "https://www.googleapis.com/auth/documents",
        "https://www.googleapis.com/auth/spreadsheets",
        "https://www.googleapis.com/auth/contacts.readonly",
    ]

    def _google_token(req: Request) -> str:
        auth = req.headers.get("authorization", "")
        if auth.lower().startswith("bearer "):
            return auth[7:].strip()
        return ""

    def _google_http(url: str, token: str, *, method: str = "GET", body: dict | None = None, timeout: float = 8.0) -> tuple[int, dict]:
        import urllib.error
        import urllib.request
        headers = {"Authorization": f"Bearer {token}"}
        raw = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            raw = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(url, data=raw, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                txt = resp.read().decode("utf-8", errors="replace")
                return resp.status, (json.loads(txt) if txt.strip() else {})
        except urllib.error.HTTPError as exc:
            txt = exc.read().decode("utf-8", errors="replace")
            try:
                err_json = json.loads(txt)
            except Exception:
                err_json = {"error": txt[:300] or f"HTTP {exc.code}"}
            return exc.code, err_json

    @app.get("/api/google/config")
    def google_config():
        from .credentials import secret
        fb = setup_mod.firebase_public_config()
        return {
            "configured": fb is not None,
            "firebaseConfig": fb,
            "scopes": _GOOGLE_SCOPES,
            "geminiConfigured": bool(str(secret("GEMINI_API_KEY") or "").strip()),
            "conciergeDefaultModel": "gemini-3.5-flash-lite",
        }

    @app.get("/api/google/profile")
    def google_profile(req: Request):
        token = _google_token(req)
        if not token:
            return JSONResponse({"error": "Google access token required"}, status_code=401)
        try:
            st, data = _google_http(
                "https://people.googleapis.com/v1/people/me?personFields=names,emailAddresses,photos",
                token,
            )
            if st == 401:
                return JSONResponse({"error": "Google access token expired or invalid"}, status_code=401)
            name, email, photo_url = "", "", ""
            if 200 <= st < 300:
                name = str(((data.get("names") or [{}])[0] or {}).get("displayName") or "").strip()
                email = str(((data.get("emailAddresses") or [{}])[0] or {}).get("value") or "").strip()
                photo_url = str(((data.get("photos") or [{}])[0] or {}).get("url") or "").strip()
            else:
                ust, udata = _google_http("https://www.googleapis.com/oauth2/v3/userinfo", token)
                if ust == 401:
                    return JSONResponse({"error": "Google access token expired or invalid"}, status_code=401)
                if 200 <= ust < 300:
                    name = str(udata.get("name") or "").strip()
                    email = str(udata.get("email") or "").strip()
                    photo_url = str(udata.get("picture") or "").strip()
                else:
                    return JSONResponse({"error": f"Failed to fetch Google profile ({ust})"}, status_code=502)

            saved = setup_mod.load()
            if name:
                saved["user_name"] = name
            if email:
                saved["user_email"] = email
            if photo_url:
                saved["google_photo_url"] = photo_url
            setup_mod.save(saved)
            return {
                "name": saved.get("user_name") or name,
                "email": saved.get("user_email") or email,
                "photoUrl": saved.get("google_photo_url") or photo_url,
            }
        except Exception as exc:
            return JSONResponse({"error": str(exc)}, status_code=502)

    @app.post("/api/google/signout")
    async def google_signout(req: Request):
        try:
            data = await req.json()
        except Exception:
            data = {}
        if not isinstance(data, dict):
            data = {}
        saved = setup_mod.load()
        saved["google_photo_url"] = ""
        saved["user_email"] = ""
        if data.get("clearUserName") is True:
            saved["user_name"] = ""
        setup_mod.save(saved)
        return {"ok": True}

    @app.get("/api/google/gmail/messages")
    def gmail_list(req: Request, q: str = "", maxResults: int = 15):
        import urllib.parse
        token = _google_token(req)
        if not token:
            return JSONResponse({"error": "Google sign-in required"}, status_code=401)
        params: dict[str, Any] = {"maxResults": max(1, min(30, int(maxResults or 15)))}
        if q.strip():
            params["q"] = q.strip()[:200]
        qs = urllib.parse.urlencode(params)
        st, list_data = _google_http(f"https://gmail.googleapis.com/gmail/v1/users/me/messages?{qs}", token)
        if st == 401:
            return JSONResponse({"error": "Google session expired — sign in again"}, status_code=401)
        if not (200 <= st < 300):
            return JSONResponse({"error": f"Gmail list failed ({st})"}, status_code=st)
        ids = [m.get("id") for m in (list_data.get("messages") or []) if isinstance(m, dict) and m.get("id")]
        messages = []
        for mid in ids:
            mst, md = _google_http(
                f"https://gmail.googleapis.com/gmail/v1/users/me/messages/{urllib.parse.quote(str(mid))}?format=metadata&metadataHeaders=Subject&metadataHeaders=From&metadataHeaders=To&metadataHeaders=Date",
                token,
            )
            if not (200 <= mst < 300):
                continue
            hdrs = {
                str(h.get("name", "")).lower(): str(h.get("value", ""))
                for h in ((md.get("payload") or {}).get("headers") or [])
                if isinstance(h, dict)
            }
            labels = md.get("labelIds") or []
            messages.append({
                "id": md.get("id", mid),
                "threadId": md.get("threadId", ""),
                "subject": hdrs.get("subject") or "(No subject)",
                "from": hdrs.get("from") or "Unknown",
                "to": hdrs.get("to") or "",
                "date": hdrs.get("date") or "",
                "snippet": md.get("snippet") or "",
                "unread": "UNREAD" in labels,
                "labels": labels,
            })
        return {"messages": messages, "resultSizeEstimate": list_data.get("resultSizeEstimate", len(messages))}

    @app.get("/api/google/gmail/messages/{message_id}")
    def gmail_get(message_id: str, req: Request):
        import base64
        import re as _re
        import urllib.parse
        token = _google_token(req)
        if not token:
            return JSONResponse({"error": "Google sign-in required"}, status_code=401)
        if not _re.match(r"^[a-zA-Z0-9_-]+$", message_id):
            return JSONResponse({"error": "Invalid message ID"}, status_code=400)
        st, md = _google_http(
            f"https://gmail.googleapis.com/gmail/v1/users/me/messages/{urllib.parse.quote(message_id)}?format=full",
            token,
        )
        if st == 401:
            return JSONResponse({"error": "Google session expired — sign in again"}, status_code=401)
        if not (200 <= st < 300):
            return JSONResponse({"error": f"Gmail read failed ({st})"}, status_code=st)
        payload = md.get("payload") or {}
        hdrs = {
            str(h.get("name", "")).lower(): str(h.get("value", ""))
            for h in (payload.get("headers") or [])
            if isinstance(h, dict)
        }

        def _extract_text(part: dict, html_mode: bool = False) -> str:
            mime = str(part.get("mimeType") or "").lower()
            raw_b64 = str((part.get("body") or {}).get("data") or "")
            if raw_b64 and ((not html_mode and mime == "text/plain") or (html_mode and mime == "text/html")):
                try:
                    padded = raw_b64 + "=" * (-len(raw_b64) % 4)
                    decoded = base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8", errors="replace")
                    if html_mode:
                        decoded = _re.sub(r"<[^>]+>", " ", decoded)
                    return decoded.strip()
                except Exception:
                    pass
            for sub in (part.get("parts") or []):
                if isinstance(sub, dict):
                    hit = _extract_text(sub, html_mode)
                    if hit:
                        return hit
            return ""

        body_text = _extract_text(payload, False) or _extract_text(payload, True) or str(md.get("snippet") or "")
        labels = md.get("labelIds") or []
        return {
            "id": md.get("id", message_id),
            "threadId": md.get("threadId", ""),
            "subject": hdrs.get("subject") or "(No subject)",
            "from": hdrs.get("from") or "Unknown",
            "to": hdrs.get("to") or "",
            "date": hdrs.get("date") or "",
            "snippet": md.get("snippet") or "",
            "body": body_text[:24000],
            "unread": "UNREAD" in labels,
            "labels": labels,
        }

    @app.post("/api/google/gmail/send")
    def gmail_send(data: dict, req: Request):
        import base64
        token = _google_token(req)
        if not token:
            return JSONResponse({"error": "Google sign-in required"}, status_code=401)
        if data.get("confirmed") is not True:
            return JSONResponse({"error": "Explicit confirmation (confirmed: true) required before sending."}, status_code=400)
        to = str(data.get("to") or "").replace("\r", "").replace("\n", "").strip()
        subject = str(data.get("subject") or "(No subject)").replace("\r", "").replace("\n", "").strip()
        body = str(data.get("body") or "").strip()
        if not to or not body:
            return JSONResponse({"error": "Recipient and body required"}, status_code=400)
        mime_lines = [f"To: {to}", f"Subject: {subject}", "Content-Type: text/plain; charset=utf-8", "", body]
        raw_msg = base64.urlsafe_b64encode("\r\n".join(mime_lines).encode("utf-8")).decode("ascii").rstrip("=")
        payload: dict[str, Any] = {"raw": raw_msg}
        if str(data.get("threadId") or "").strip():
            payload["threadId"] = str(data["threadId"]).strip()
        st, out = _google_http("https://gmail.googleapis.com/gmail/v1/users/me/messages/send", token, method="POST", body=payload)
        if st == 401:
            return JSONResponse({"error": "Google session expired — sign in again"}, status_code=401)
        if not (200 <= st < 300):
            return JSONResponse({"error": f"Gmail send failed ({st})"}, status_code=st)
        return {"ok": True, "message": out}

    @app.post("/api/google/gmail/modify")
    def gmail_modify(data: dict, req: Request):
        import re as _re
        import urllib.parse
        token = _google_token(req)
        if not token:
            return JSONResponse({"error": "Google sign-in required"}, status_code=401)
        if data.get("confirmed") is not True:
            return JSONResponse({"error": "Explicit confirmation (confirmed: true) required before modifying Gmail."}, status_code=400)
        mid = str(data.get("messageId") or "").strip()
        action = str(data.get("action") or "").strip()
        if not mid or not _re.match(r"^[a-zA-Z0-9_-]+$", mid):
            return JSONResponse({"error": "Valid messageId required"}, status_code=400)
        qmid = urllib.parse.quote(mid)
        if action == "archive":
            url, body = f"https://gmail.googleapis.com/gmail/v1/users/me/messages/{qmid}/modify", {"removeLabelIds": ["INBOX"]}
        elif action == "markRead":
            url, body = f"https://gmail.googleapis.com/gmail/v1/users/me/messages/{qmid}/modify", {"removeLabelIds": ["UNREAD"]}
        elif action == "markUnread":
            url, body = f"https://gmail.googleapis.com/gmail/v1/users/me/messages/{qmid}/modify", {"addLabelIds": ["UNREAD"]}
        elif action == "trash":
            url, body = f"https://gmail.googleapis.com/gmail/v1/users/me/messages/{qmid}/trash", {}
        else:
            return JSONResponse({"error": "Unsupported Gmail action"}, status_code=400)
        st, out = _google_http(url, token, method="POST", body=body)
        if st == 401:
            return JSONResponse({"error": "Google session expired — sign in again"}, status_code=401)
        if not (200 <= st < 300):
            return JSONResponse({"error": f"Gmail modify failed ({st})"}, status_code=st)
        return {"ok": True, "result": out}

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
        from . import concierge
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
        from . import concierge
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
    from . import council as council_mod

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
        from .audits import refresh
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

    # -------- The Librarian's heartbeat: state, interval, beat log ----------

    @app.get("/api/heartbeat")
    def heartbeat_status(limit: int = 20):
        return desk.heartbeat.status() | {"log": desk.heartbeat.recent(limit)}

    # -------- A3: presence lamp truth (state + why) --------------------------

    @app.get("/api/presence")
    def presence_status():
        return presence.snapshot(desk)

    # -------- A5: the Librarian's continuity file ----------------------------

    @app.get("/api/continuity")
    def continuity_status():
        return desk.heartbeat.continuity.summary()

    @app.post("/api/continuity/note")
    def continuity_note(data: dict):
        text = str(data.get("text") or "").strip()
        if not text:
            return JSONResponse({"error": "Empty note"}, 400)
        desk.heartbeat.continuity.note(text)
        return desk.heartbeat.continuity.summary()

    # -------- A6: the daily letter — one day-book digest per dawn -----------

    @app.get("/api/daily-letter")
    def daily_letter_status():
        from . import daily_letter
        return daily_letter.status(desk)

    @app.post("/api/daily-letter")
    def daily_letter_compose(data: dict):
        from . import daily_letter
        result = daily_letter.compose(desk, force=bool(data.get("force")))
        if "error" in result:
            return JSONResponse(result, 502)
        return result

    # -------- A9: the mailbox sweep — junk-mail janitor ----------------------

    @app.get("/api/mailbox-tidy")
    def mailbox_tidy_status():
        from . import mailbox_tidy
        return mailbox_tidy.status(desk)

    @app.post("/api/mailbox-tidy")
    def mailbox_tidy_run(data: dict):
        from . import mailbox_tidy
        result = mailbox_tidy.sweep(force=bool(data.get("force")))
        if result.get("skipped") == "too-few":
            return JSONResponse(result, 200)
        if "error" in result:
            return JSONResponse(result, 502)
        return result

    # -------- A7: nightly consolidation — the overnight pass -----------------

    # -------- RD-L3: route store + digests -----------------------------------

    @app.get("/api/routes")
    def route_status():
        from library_parts import route_store
        return route_store.digest_status()

    @app.post("/api/routes")
    def route_compile(data: dict):
        from library_parts import route_store
        result = route_store.compile_digests()
        if "error" in result:
            return JSONResponse(result, 502)
        return result

    @app.get("/api/consolidation")
    def consolidation_status():
        from . import consolidation
        return consolidation.status()

    @app.post("/api/consolidation")
    def consolidation_run(data: dict):
        from . import consolidation
        result = consolidation.run(desk, force=bool(data.get("force")))
        if "error" in result:
            return JSONResponse(result, 502)
        return result

    # -------- RD-L4: tiered memory — who owns what, visible to whom -------

    @app.get("/api/memory/tiers")
    def memory_tiers_status():
        memory = getattr(lib, "memory", None)
        tiers = getattr(memory, "tiers", None)
        if tiers is None:
            return JSONResponse({"error": "tiered memory not wired"}, status_code=502)
        return tiers.stats()

    @app.get("/api/memory/tiers/recall")
    def memory_tiers_recall(q: str, perspective: str = "library", k: int = 8):
        memory = getattr(lib, "memory", None)
        tiers = getattr(memory, "tiers", None)
        if tiers is None:
            return JSONResponse({"error": "tiered memory not wired"}, status_code=502)
        return {"query": q, "perspective": perspective, "results": tiers.recall(q, perspective=perspective, k=k)}

    # -------- Unified Hub endpoints (shared with server.ts / desk/hub.js) ----

    @app.post("/api/memory/adventure")
    def memory_adventure(data: dict):
        text = str(data.get("query") or data.get("input") or "").strip()
        if not text:
            return JSONResponse({"error": "query required"}, 400)
        persona = str(data.get("persona") or "concierge").strip().lower()
        try:
            if persona == "librarian":
                out = respond(desk, text, owner="librarian", direct=True)
            else:
                out = respond(desk, text, force=False)
            trace_steps = []
            for idx, step in enumerate(out.get("panel_trace") or [], start=1):
                if isinstance(step, dict):
                    trace_steps.append({
                        "stepIndex": idx,
                        "panel": step.get("panel") or step.get("origin") or "step",
                        "action": step.get("action") or step.get("explanation") or step.get("functioning") or "",
                    })
            return {
                **out,
                "trace": {"steps": trace_steps},
                "avgTokensPerHop": None,
            }
        except Exception as exc:
            return JSONResponse({"error": str(exc)}, 503)

    # -------- Unified Multi-Stream Atomic Session Engine --------------------
    from .multi_stream import MultiStreamEngine
    ms_engine = MultiStreamEngine(ROOT)

    @app.post("/api/memory/multistream")
    async def memory_multistream(req: Request):
        from fastapi.responses import StreamingResponse
        data = await req.json()
        text = str(data.get("query") or data.get("input") or "").strip()
        if not text:
            return JSONResponse({"error": "query required"}, 400)
        persona = "librarian" if str(data.get("persona") or "concierge").strip().lower() == "librarian" else "concierge"
        accept = req.headers.get("accept", "")
        wants_sse = str(req.query_params.get("stream") or "") == "1" or "text/event-stream" in accept
        max_waves = int(data.get("maxWaves") or 0)
        default_ckpt = 3 if wants_sse else 0
        raw_ckpt = data.get("checkpointEveryWaves")
        ckpt_waves = int(raw_ckpt) if raw_ckpt is not None else default_ckpt

        if wants_sse:
            def gen():
                import queue as _q
                events: _q.Queue = _q.Queue()
                active_id = {"id": None}

                def on_event(ev):
                    if ev.get("type") == "session_started":
                        active_id["id"] = ev.get("sessionId")
                    events.put((ev.get("type", "message"), ev))

                def runner():
                    try:
                        out = ms_engine.run_session(
                            desk,
                            text,
                            persona=persona,
                            max_waves=max_waves,
                            checkpoint_every_waves=ckpt_waves,
                            on_event=on_event,
                        )
                        events.put(("done", out))
                    except Exception as exc:
                        events.put(("error", {"error": str(exc)[:300]}))
                    finally:
                        events.put(("_end", None))

                threading.Thread(target=runner, daemon=True).start()
                try:
                    while True:
                        ev_name, payload = events.get()
                        if ev_name == "_end":
                            break
                        yield f"event: {ev_name}\ndata: {json.dumps(payload, default=str)}\n\n"
                finally:
                    if active_id["id"]:
                        ms_engine.stop_session(active_id["id"])

            return StreamingResponse(
                gen(),
                media_type="text/event-stream",
                headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
            )

        try:
            return await asyncio.to_thread(
                ms_engine.run_session,
                desk,
                text,
                persona,
                max_waves,
                ckpt_waves,
            )
        except Exception as exc:
            return JSONResponse({"error": str(exc)}, 500)

    @app.get("/api/memory/multistream/sessions")
    def memory_multistream_sessions(limit: int = 20):
        return {"sessions": ms_engine.list_sessions(limit)}

    @app.get("/api/memory/multistream/sessions/{session_id}")
    def memory_multistream_get(session_id: str):
        sess = ms_engine.get_session(session_id)
        if sess is None:
            return JSONResponse({"error": "Session not found"}, 404)
        return sess

    @app.post("/api/memory/multistream/sessions/{session_id}/stop")
    def memory_multistream_stop(session_id: str):
        res = ms_engine.stop_session(session_id)
        if res.get("status") == "not_found":
            return JSONResponse({"error": "Session not found"}, 404)
        return res

    @app.post("/api/memory/multistream/sessions/{session_id}/continue")
    def memory_multistream_continue(session_id: str):
        res = ms_engine.continue_session(session_id)
        if res.get("status") == "not_found":
            return JSONResponse({"error": "Session not found"}, 404)
        return res

    @app.get("/api/network/info")
    def network_info():
        import shutil
        import subprocess
        cli_ok = shutil.which("tailscale") is not None
        is_ts = False
        if cli_ok:
            try:
                proc = subprocess.run(
                    ["tailscale", "status", "--json"],
                    capture_output=True, text=True, timeout=2.5, check=False,
                )
                is_ts = proc.returncode == 0
            except Exception:
                is_ts = False
        return {"isTailscale": is_ts, "cliAvailable": cli_ok}

    # -------- A4: the verification loop — submitted work awaits a verdict ----

    @app.get("/api/verification")
    def verification_status():
        return desk.verification.summary()

    @app.post("/api/verification/submit")
    def verification_submit(data: dict):
        task = str(data.get("task") or "").strip()
        if not task:
            return JSONResponse({"error": "Empty task"}, 400)
        try:
            return desk.verification.submit(
                task, submitted_by=str(data.get("submitted_by") or "jarvis"),
                job_id=data.get("job_id"))
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, 400)

    @app.post("/api/verification/{vid}/decide")
    def verification_decide(vid: str, data: dict):
        verdict = str(data.get("verdict") or "").strip().lower()
        if verdict not in ("accepted", "rejected"):
            return JSONResponse({"error": "verdict must be 'accepted' or 'rejected'"}, 400)
        rec = desk.verification.get(vid)
        if rec is None:
            return JSONResponse({"error": "Unknown verification"}, 404)
        rationale = str(data.get("rationale") or "").strip()
        if not rationale:
            from .verification import weigh
            _, rationale = weigh(desk, rec)
        try:
            return desk.verification.decide(
                vid, verdict, rationale, desk=desk,
                decided_by=str(data.get("decided_by") or "librarian"))
        except (KeyError, ValueError) as exc:
            return JSONResponse({"error": str(exc)}, 404)

    # -------- GPU broker: exclusive media leases in front of Studio ----------

    @app.get("/api/gpu/broker")
    def gpu_status():
        return desk.broker.status()

    @app.post("/api/gpu/broker")
    def gpu_action(data: dict):
        broker = desk.broker
        action = str(data.get("action") or "status").strip().lower()
        if action == "acquire":
            return broker.acquire(str(data.get("holder") or ""),
                                  ttl=data.get("ttl"), model=data.get("model"),
                                  force=bool(data.get("force")))
        if action == "release":
            return broker.release(data.get("holder"))
        if action == "renew":
            return broker.renew(str(data.get("holder") or ""), ttl=data.get("ttl"))
        if action == "attest":
            return broker.attest(data.get("model"))
        return broker.status()

    # -------- The Letterbox: letters are folios, threads, grouped replies ----

    @app.get("/api/letters")
    def letters_list(include_archived: int = 0):
        try:
            return list_letters(include_archived=bool(include_archived))
        except Exception as exc:
            return JSONResponse({"error": str(exc)}, 500)

    @app.get("/api/letters/{letter_id}")
    def letters_one(letter_id: str):
        letter = load_letter(letter_id)
        if letter is None:
            return JSONResponse({"error": f"No letter {letter_id}"}, 404)
        return letter

    @app.post("/api/letters/read")
    def letters_read(data: dict):
        letter_id = str(data.get("letter_id") or data.get("id") or "")
        letter = mark_letter_read(letter_id)
        if "error" in letter:
            return JSONResponse(letter, 404)
        return letter

    @app.post("/api/letters/send")
    def letters_send(data: dict):
        from .letters import create, deliver
        body = str(data.get("body") or "").strip()
        if not body:
            return JSONResponse({"error": "A letter needs a body."}, 400)
        letter = create(
            sender=str(data.get("sender") or data.get("from") or "Operator"),
            to=str(data.get("to") or "Librarian"),
            body=body,
            subject=str(data.get("subject") or ""),
            thread_id=data.get("thread_id"),
            reply_to=data.get("reply_to"),
            letter_type=str(data.get("letter_type") or "note"),
            deliver_at=data.get("deliver_at"),
        )
        channels = data.get("channels")
        deliver(letter, channels=channels if isinstance(channels, list) else ["mesh"])
        return letter

    @app.post("/api/letters/reply")
    def letters_reply(data: dict):
        letter_ids = data.get("letter_ids")
        if isinstance(letter_ids, str):
            letter_ids = [letter_ids]
        result = compose_group_reply(lib, letter_ids=letter_ids,
                                     thread_id=data.get("thread_id"),
                                     manual=data.get("body") or data.get("reply"),
                                     group=bool(data.get("group")))
        if "error" in result:
            return JSONResponse(result, 502)
        return result

    @app.post("/api/letters/archive")
    def letters_archive(data: dict):
        from .letters import archive as archive_letters
        raw_ids = data.get("letter_ids") or ([data.get("letter_id")] if data.get("letter_id") else []) or ([data.get("id")] if data.get("id") else [])
        ids = [str(i) for i in (raw_ids if isinstance(raw_ids, list) else [raw_ids]) if i]
        if not ids:
            return JSONResponse({"error": "letter_id or letter_ids required"}, 400)
        return archive_letters(ids=ids)

    @app.post("/api/letters/restore")
    def letters_restore(data: dict):
        from .letters import restore as restore_letters
        raw_ids = data.get("letter_ids") or ([data.get("letter_id")] if data.get("letter_id") else []) or ([data.get("id")] if data.get("id") else [])
        ids = [str(i) for i in (raw_ids if isinstance(raw_ids, list) else [raw_ids]) if i]
        if not ids:
            return JSONResponse({"error": "letter_id or letter_ids required"}, 400)
        return restore_letters(ids=ids)

    @app.get("/api/journal/atlas")
    def journal_atlas():
        from . import setup as setup_mod
        from .letters import all_letters as _all_letters
        setup_snap = setup_mod.status_payload()
        letters_all = _all_letters()
        sessions = ms_engine.list_sessions(20)
        soul_state = None
        try:
            sp = ROOT / ".runtime" / "soul_state.json"
            if sp.exists():
                soul_state = json.loads(sp.read_text(encoding="utf-8"))
        except Exception:
            soul_state = None

        mem_nodes = []
        memory = getattr(lib, "memory", None)
        tiers = getattr(memory, "tiers", None)
        if tiers is not None and hasattr(tiers, "recall"):
            try:
                mem_nodes = tiers.recall("", perspective="library", k=24) or []
            except Exception:
                mem_nodes = []

        return {
            "memory": {
                "semantic": mem_nodes if isinstance(mem_nodes, list) else [],
                "episodic": [],
                "working": [],
            },
            "router": None,
            "providers": {
                "geminiConfigured": setup_snap.get("geminiConfigured", False),
                "customModelUrl": setup_snap.get("customModelUrl", ""),
                "librarianModel": setup_snap.get("librarianModel", ""),
                "keyStatus": setup_snap.get("keyStatus", {}),
                "discoveredModels": setup_snap.get("discoveredModels", []),
            },
            "sessions": sessions,
            "folios": [],
            "letters": {
                "total": len(letters_all),
                "unread": sum(1 for l in letters_all if l.get("status") == "unread"),
                "inbox": sum(1 for l in letters_all if l.get("status") != "archived"),
                "archived": sum(1 for l in letters_all if l.get("status") == "archived"),
            },
            "soulState": soul_state,
            "recentActivities": [],
        }

    return app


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
            import json as _json
            with open(os.path.join(ev_dir, f), encoding="utf-8") as fh:
                data = _json.load(fh)
            label = data.get("command") or data.get("path") or f
            out.append({"file": f, "label": str(label)[:140]})
        except Exception:
            out.append({"file": f, "label": f})
    return out
