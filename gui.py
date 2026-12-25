from library_runtime.model_defaults import compatible_base_url, default_model, list_models
"""Professional web GUI for The Library agent.

Run:  python3 gui.py   -> http://localhost:8765
"""
import asyncio
import json
import os
import time
from pathlib import Path

from fastapi import Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, StreamingResponse

from main import TheLibrary

BASE = str(Path(__file__).resolve().parent)
from library_runtime.api import create
from library_runtime.local_config import config_path
from library_runtime.json_store import JsonStore
lib = TheLibrary()
import logging as _logging
_log = _logging.getLogger(__name__)


def _models_store() -> JsonStore:
    return JsonStore(config_path("models.json", write=True))


def _effective_models() -> dict:
    """Operator models.json as effective today (override wins over the
    repo-seeded config). Used to seed atomic writes so the first write
    to the override location carries the full document, not just the
    one key being changed."""
    data = JsonStore(config_path("models.json")).read(default={})
    return data if isinstance(data, dict) else {}


def _load_chat_model():
    return _effective_models().get("chat_model")

def _save_chat_model(m):
    def _set(data):
        if not isinstance(data, dict):
            data = {}
        data["chat_model"] = m
        return data
    try:
        _models_store().update(_set, default=_effective_models())
    except Exception:
        _log.exception("failed to persist chat model %r", m)


app = create(lib)
def _panels() -> list:
    return lib.list_panels()


def _entries() -> list:
    d = lib.memory.entries_dir
    return sorted((f.replace(".md", "") for f in os.listdir(d) if f.endswith(".md")), reverse=True)


# ------------------------------------------------------------------ routes
_NO_STORE = {"Cache-Control": "no-store, no-cache, must-revalidate"}


def _page(name):
    """Serve a desk HTML page with no-store headers and mtime-versioned asset
    references, so a laptop browser can never show a stale layout again
    (Operator, 2026-12-21: repeated 'nothing changed' complaints traced to cached
    assets and cached HTML)."""
    text = (Path(BASE) / "desk" / name).read_text(encoding="utf-8")
    desk = Path(BASE) / "desk"
    import re
    for asset in ("reading-room.css", "reading-room.js", "setup.css", "setup.js",
                  "google-auth.js", "google-setup.js", "portal.css", "portal.js",
                  "journal-atlas.js", "live.js", "voice.js", "pcm.js"):
        f = desk / asset
        if f.exists() and f"/{asset}" in text:
            text = re.sub(
                rf"/{re.escape(asset)}(?:\?v=[^\"'\s>]*)?",
                f"/{asset}?v={int(f.stat().st_mtime)}",
                text,
            )
    return HTMLResponse(text, headers=_NO_STORE)


@app.get("/", response_class=HTMLResponse)
def index():
    """Serve The Library's streamlined Reading Room as the default root."""
    return _page("reading-room.html")


@app.get("/hub")
def hub():
    """Legacy route redirected to Reading Room."""
    return RedirectResponse("/", status_code=302)


@app.get("/hall")
def hall():
    """Legacy route redirected to Reading Room."""
    return RedirectResponse("/", status_code=302)


@app.get("/classic")
def classic():
    """Legacy route redirected to Reading Room."""
    return RedirectResponse("/", status_code=302)


@app.get("/reading-room", response_class=HTMLResponse)
def reading_room():
    """The reading room: letters, Concierge and the Librarian in one room."""
    return _page("reading-room.html")


@app.get("/workshop")
def workshop():
    """Legacy route redirected to Reading Room."""
    return RedirectResponse("/", status_code=302)


@app.get("/api/health")
def health():
    return {"status": "ok", "panels": len(_panels()), "entries": len(_entries())}


@app.get("/status")
def status_page():
    """Legacy route redirected to Reading Room."""
    return RedirectResponse("/", status_code=302)


@app.get("/api/status")
async def api_status(force: int = 0):
    """Aggregated probes: the-library.service, world_model_api :8000,
    Studio :8888, GPU memory (nvidia-smi), tailscale peers. Each probe is
    bounded and degrades honestly; results cached ~10s (LIBRARY_STATUS_TTL_S)."""
    from library_runtime.status_probes import collect
    return await asyncio.to_thread(collect, bool(force))


@app.get("/api/panels")
def api_panels():
    return _panels()


@app.post("/api/panels")
async def api_add_panel(req: Request):
    data = await req.json()
    pid = data.get("panel_id") or data.get("id")
    if not pid:
        return JSONResponse({"error": "panel_id required"}, status_code=400)
    name = data.get("name", pid)
    description = data.get("description", "")
    capabilities = data.get("capabilities", [])
    code = data.get("code")
    inst, err = lib.create_panel(pid, name=name, description=description, capabilities=capabilities, code=code)
    if inst:
        return {"ok": True, "panel_id": pid}
    return JSONResponse({"error": err or "Failed to create live panel"}, status_code=400)


@app.patch("/api/panels/{pid}")
async def api_modify_panel(pid: str, req: Request):
    data = await req.json()
    ok = lib.modify_panel(pid, **data)
    return {"ok": bool(ok)}


@app.delete("/api/panels/{pid}")
def api_remove_panel(pid: str):
    ok = lib.remove_panel(pid)
    return {"ok": bool(ok)}


@app.get("/api/records/flow")
def api_records_flow():
    rec = lib.panel_registry.get("records")
    if rec:
        return rec.execute({"action": "flow"}).get("data", {})
    return {}


@app.get("/api/records/detail/{eid}")
def api_records_detail(eid: str):
    rec = lib.panel_registry.get("records")
    if rec:
        return rec.execute({"action": "read", "folio_id": eid}).get("data", {})
    content = lib.read_entry(eid)
    return {"folio_id": eid, "content": content}


@app.get("/api/entries")
def api_entries():
    return _entries()


@app.get("/api/entry/{eid}")
def api_entry(eid: str):
    content = lib.read_entry(eid)
    if content is None:
        return JSONResponse({"error": "not found"}, status_code=404)
    return {"id": eid, "content": content}


@app.get("/api/memory")
def api_memory():
    try:
        return {"summary": lib.get_memory_summary(), "status": lib.get_memory_status()}
    except Exception as e:
        return {"error": str(e)}


@app.post("/api/chat")
async def api_chat(req: Request):
    data = await req.json()
    prompt = (data.get("input") or "").strip()
    model = data.get("model") or getattr(lib, "chat_model", None)
    if not prompt:
        return JSONResponse({"error": "empty input"}, status_code=400)

    def gen():
        yield "event: status\ndata: " + json.dumps({"stage": "opened", "message": "Opening folio..."}) + "\n\n"
        time.sleep(0.05)
        try:
            if os.getenv("LIBRARY_DESK") == "1":
                from library_runtime.concierge import respond
                res = respond(app.state.desk, prompt)
            else:
                res = lib.process_input("GUI_Session", prompt, model=model)
            yield "event: result\ndata: " + json.dumps(res, default=str) + "\n\n"
        except Exception as e:
            yield "event: error\ndata: " + json.dumps({"error": str(e)}) + "\n\n"

    return StreamingResponse(gen(), media_type="text/event-stream")


@app.get("/api/chat/model")
def api_chat_model_get():
    if os.getenv("LIBRARY_LIBRARIAN_MODEL"):
        return {"model": os.environ["LIBRARY_LIBRARIAN_MODEL"], "pinned": True}
    m = _load_chat_model() or getattr(lib, "chat_model", None) or default_model()
    if compatible_base_url() and (os.environ.get("LIBRARY_OPENAI_COMPATIBLE_MODEL") or m not in api_models()):
        m = default_model()
    lib.chat_model = m
    return {"model": m}

@app.post("/api/chat/model")
async def api_chat_model_set(req: Request):
    data = await req.json()
    m = data.get("model", getattr(lib, "chat_model", None) or default_model())
    if os.getenv("LIBRARY_LIBRARIAN_MODEL") and m != os.environ["LIBRARY_LIBRARIAN_MODEL"]:
        return JSONResponse({"error": "The Librarian is assigned to the local server."}, 400)
    pinned_model = os.environ.get("LIBRARY_OPENAI_COMPATIBLE_MODEL", "").strip()
    if compatible_base_url() and pinned_model and m != pinned_model:
        return JSONResponse({"error": "Model selection is pinned by LIBRARY_OPENAI_COMPATIBLE_MODEL."}, status_code=400)
    if compatible_base_url() and m not in api_models() and m != default_model():
        return JSONResponse({"error": "Model is not available from the configured provider."}, status_code=400)
    lib.chat_model = m
    _save_chat_model(m)
    return {"ok": True, "model": lib.chat_model}

@app.post("/api/panel/{pid}/run")
async def api_run_panel(pid: str, req: Request):
    data = await req.json()
    panel = lib.panel_registry.get(pid)
    if not panel:
        return JSONResponse({"error": "unknown panel"}, status_code=404)
    # Build input payload based on panel and retain all custom fields
    payload = dict(data)
    inp = data.get("input", "")
    if isinstance(inp, str) and inp.strip().startswith("{") and "action" not in payload:
        try:
            parsed_inp = json.loads(inp)
            if isinstance(parsed_inp, dict):
                payload.update(parsed_inp)
        except Exception:
            pass
    model = data.get("model")
    if pid == "code_runner" and "code" not in payload:
        payload["code"] = inp
    elif pid == "file_manager":
        if "action" not in payload:
            payload["action"] = "list"
        if "path" not in payload:
            payload["path"] = inp or "."
    elif pid == "web_reader" and "url" not in payload:
        payload["url"] = inp
    elif pid == "search_panel" and "query" not in payload:
        payload["query"] = inp
    elif pid == "computer_use" and "action" not in payload:
        payload["action"] = inp or "system_info"
    elif pid == "prompt_optimizer" and "prompt" not in payload:
        payload["prompt"] = inp
        payload.setdefault("target_panel", "search_panel")
    elif pid == "terminal" and "command" not in payload:
        payload["command"] = inp
    elif pid == "memory" and "action" not in payload:
        payload["action"] = "recall" if inp else "status"
        if inp and "query" not in payload:
            payload["query"] = inp
    elif pid == "records" and "action" not in payload:
        payload["action"] = "read" if inp else "list"
        if inp and "folio_id" not in payload:
            payload["folio_id"] = inp
    elif pid == "librarian" and "action" not in payload:
        payload["action"] = inp if inp in ("consolidate", "prepare_lora", "status") else "consolidate"
    elif pid == "self_modifier" and "action" not in payload:
        payload["action"] = "list_source"
        if inp:
            payload["query"] = inp
    if model:
        payload["model"] = model
    import time as _t, activity
    activity.set_live(pid, "running")
    _ts = _t.time()
    try:
        # RD-L6 inc 2: panel.execute runs in a worker thread. Panels are
        # synchronous and can be long (mesh delegation, web fetches); running
        # them on the event loop blocks the mesh hub's own connections — a
        # mesh-lane panel then times out waiting for its own hub — and stalls
        # every other API route for the duration.
        return await asyncio.to_thread(panel.execute, payload, context={"caller": "gui"})
    except Exception as e:
        _dur = int((_t.time()-_ts)*1000)
        activity.log_run(pid, "gui", payload, str(e), _dur, "error")
        return JSONResponse({"error": str(e)}, status_code=500)
    finally:
        activity.set_live(pid, "idle")

@app.get("/api/activity/state")
def api_activity_state():
    from library_runtime import activity
    return activity.get_state()

@app.get("/api/fleet/status")
def api_fleet_status(force: bool = False):
    from library_runtime.status_probes import collect
    return collect(force=force)

@app.get("/api/activity/{pid}")
def api_activity_recent(pid: str, limit: int = 50):
    from library_runtime import activity
    return {"panel": pid, "runs": activity.recent(pid, limit=limit), "state": activity.get_state(pid)}

@app.get("/api/models")
def api_models():
    return list_models()

@app.get("/api/panel/{pid}/code")
def api_panel_code(pid: str):
    from library_runtime import hot_panels
    live = hot_panels.read_source(pid)
    if live is not None:
        return {"code": live, "live": True}
    from library_runtime.plugins import editable
    wrapped = editable(lib, pid)
    if wrapped:
        return {"code": wrapped, "live": False}
    panel_obj = lib.panel_registry.get(pid)
    p_name = getattr(panel_obj, "name", pid)
    p_desc = getattr(panel_obj, "description", "")
    p_caps = getattr(panel_obj, "capabilities", [])
    return {"code": hot_panels.template(pid, p_name, p_desc, p_caps), "live": False}

@app.post("/api/panel/{pid}/code")
async def api_panel_code_save(pid: str, req: Request):
    data = await req.json()
    code = data.get("code", "")
    apply = bool(data.get("apply", True))
    if not code:
        return JSONResponse({"error": "code required"}, status_code=400)
    try:
        compile(code, "<live>", "exec")
    except SyntaxError as e:
        return JSONResponse({"error": f"SyntaxError at line {e.lineno}: {e.msg}"}, status_code=400)
    from library_runtime.blue_green import CORE_UPGRADE
    if lib.panel_registry.is_core_panel(pid):
        return JSONResponse({"error": CORE_UPGRADE}, status_code=409)
    from library_runtime.plugins import install
    return install(lib, pid, code, apply=apply)

@app.get("/api/panel/{pid}/model")
def api_panel_model_get(pid: str):
    panel = lib.panel_registry.get(pid)
    if not panel:
        return JSONResponse({"error": "unknown panel"}, status_code=404)
    return {"model": getattr(panel, "model_name", None)}

@app.post("/api/panel/{pid}/model")
async def api_panel_model_set(pid: str, req: Request):
    data = await req.json()
    panel = lib.panel_registry.get(pid)
    if not panel:
        return JSONResponse({"error": "unknown panel"}, status_code=404)
    model = data.get("model")
    if model:
        panel.modify(model_name=model)
        def _set_panel(data):
            if not isinstance(data, dict):
                data = {}
            saved = data.get("panels") if isinstance(data.get("panels"), dict) else {}
            saved[pid] = model
            data["panels"] = saved
            return data
        try:
            _models_store().update(_set_panel, default=_effective_models())
        except Exception:
            _log.exception("failed to persist model for panel %r", pid)
    return {"ok": True, "model": getattr(panel, "model_name", None)}
@app.get("/api/panel/{pid}/activity")
def api_panel_activity(pid: str, limit: int = 50):
    from library_runtime import activity
    return {"events": activity.recent(pid, limit), "live": activity.get_state(pid)}


@app.post("/api/routing_rules")
async def api_routing_rules_set(req: Request):
    data = await req.json()
    rules = data.get("rules") if isinstance(data, dict) and isinstance(data.get("rules"), dict) else data
    if not isinstance(rules, dict):
        return JSONResponse({"error": "rules must be a JSON object"}, status_code=400)
    try:
        target = config_path("routing_rules.json", write=True)
        # Preserve other top-level sections (e.g. "difficulty" read by the
        # Node lane's smart router); only the "rules" mapping is replaced.
        existing = JsonStore(target).read(default=None)
        payload = dict(existing) if isinstance(existing, dict) else {}
        payload["rules"] = rules
        JsonStore(target).write(payload)
        lib.router.rules_path = target
        lib.router.reload_routing_rules()
        return {"ok": True, "rules": lib.router.routing_rules}
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=500)


@app.get("/api/routing_rules")
def api_routing_rules_get():
    p = config_path("routing_rules.json")
    if not os.path.exists(p):
        return {"rules": {}}
    # Quarantine-on-corrupt read: a torn routing file self-heals to the
    # repo-seeded config on the next read instead of 500ing forever.
    data = JsonStore(p).read(default=None)
    if data is None:
        return JSONResponse({"error": "routing_rules.json was corrupt and has been quarantined"}, status_code=500)
    return data


@app.post("/api/panel/{pid}/test_model")
async def api_panel_test_model(pid: str, req: Request):
    data = await req.json()
    model = data.get("model")
    prompt = data.get("input") or data.get("prompt") or ""
    if not model:
        return JSONResponse({"error": "model required"}, status_code=400)
    import time as _t
    t0 = _t.time()
    result = lib.gateway.execute("library_core", "ai_completion", {
        "model": model, "prompt": f"Panel {pid} test: {prompt}",
        "temperature": 0.2, "num_predict": 200,
    })
    if "error" in result:
        return JSONResponse({"error": result["error"]}, status_code=500)
    return {"ok": True, "model": model, "response": result.get("response", ""),
            "elapsed_ms": int((_t.time() - t0) * 1000)}


if __name__ == "__main__":
    import threading, time, webbrowser
    gui_host = os.environ.get("LIBRARY_GUI_HOST", "127.0.0.1")
    if gui_host not in ("127.0.0.1", "localhost", "::1"):
        print(f"[Library] WARNING: GUI bound to {gui_host}. The panel API has no auth; "
              f"use a reverse proxy with login or keep it on localhost.")
    def _open():
        time.sleep(2)
        webbrowser.open("http://127.0.0.1:8765")
    threading.Thread(target=_open, daemon=True).start()
    import uvicorn
    uvicorn.run(app, host=gui_host, port=8765)
