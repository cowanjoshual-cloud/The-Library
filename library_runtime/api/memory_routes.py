"""Tiered memory, the unified adventure endpoint, the multi-stream session
engine endpoints, and the journal atlas.

Split out of the api.py monolith on 2026-12-24; bodies verbatim. The
multi-stream engine is created once by api.create and carried on the ctx.
"""
import asyncio
import json
import threading
from fastapi import Request
from fastapi.responses import JSONResponse

from ..concierge import respond
from ..models import ROOT


def mount(app, ctx):
    lib = ctx.lib
    desk = ctx.desk
    ms_engine = ctx.ms_engine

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
    # (ms_engine is created once by api.create and carried on the ctx; the
    # former per-create() construction moved there on 2026-12-24.)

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


    @app.get("/api/journal/atlas")
    def journal_atlas():
        from .. import setup as setup_mod
        from ..letters import all_letters as _all_letters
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
