"""Small HTTP surface shared by the desktop, live UI and room bridge."""
import asyncio
import json
import os
import threading
from contextlib import asynccontextmanager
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
                (origin and origin != "http://" + host)):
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
        return {"phase": desk.phase, "provider": desk.provider, "running": desk.running, "mesh": desk.mesh,
                "open_access": lib.gateway.open_access,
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
