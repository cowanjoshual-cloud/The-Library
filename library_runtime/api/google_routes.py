"""Google Sign-In, profile, and guarded Gmail APIs.

Split out of the api.py monolith on 2026-12-24; bodies verbatim. All Gmail
mutations require an explicit confirmed:true from the caller.
"""
import json
from typing import Any

from fastapi import Request
from fastapi.responses import JSONResponse

from .. import setup as setup_mod


def mount(app, ctx):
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
        from ..credentials import secret
        fb = setup_mod.firebase_public_config()
        return {
            "configured": fb is not None,
            "firebaseConfig": fb,
            "scopes": _GOOGLE_SCOPES,
            "geminiConfigured": bool(str(secret("GEMINI_API_KEY") or "").strip()),
            "conciergeDefaultModel": "gemini-3.5-flash-lite",
        }

    @app.get("/api/google/authorize-help")
    def google_authorize_help():
        """Direct console links for the self-healing origin-authorization
        walkthrough: when a browser origin is not in the Firebase project's
        authorized domains (or the OAuth client's JavaScript origins), Google
        rejects sign-in. This hands the UI deep links so it can open the right
        pages for the user instead of dead-ending with an error."""
        fb = setup_mod.firebase_public_config()
        if not fb:
            return {"configured": False}
        project_id = str(fb.get("projectId") or "").strip()
        client_id = str(fb.get("oAuthClientId") or "").strip()
        return {
            "configured": True,
            "projectId": project_id,
            "firebaseConsoleUrl": f"https://console.firebase.google.com/project/{project_id}/authentication/settings",
            "gcpOAuthClientUrl": (
                f"https://console.cloud.google.com/apis/credentials/oauthclient/{client_id}?project={project_id}"
                if client_id else f"https://console.cloud.google.com/apis/credentials?project={project_id}"
            ),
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
