"""Collect free candidates and existing agent routes without treating a listener as an inference API."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from .catalog_sources import additional, google, routed, row, RATE
from .google_live import MODEL


def peers():
    from websockets.sync.client import connect
    from .mesh import hub_url
    with connect(hub_url(), max_size=8000000, open_timeout=5,
                 close_timeout=1, proxy=None) as ws:
        ws.send(json.dumps({"type": "presence", "name": "__discovery__"}))
        members = json.loads(ws.recv(timeout=6)).get("participants", [])
    rows = []
    for member in members:
        name = member["name"]
        if name in ("Jarvis", os.getenv("LIBRARY_MESH_NAME")):
            continue
        online = bool(member.get("online"))
        mode = "Connected peer" if online else "Offline peer"
        # RD-L6: a peer advertising models is a first-class lane source — one
        # catalog row per advertised model, routable through the mesh.
        offered = [str(m).strip() for m in (member.get("models") or [])
                   if str(m).strip()] if online else []
        if offered:
            for model_id in offered:
                # RD-L6 increment 2: an online advertised model is a benchable
                # candidate — "candidate" state lets the audit bench it and
                # assignments.eligible()/consult() assign it like any other
                # lane. (offered is only non-empty for online peers.)
                rows.append(row("mesh", f"{name}::{model_id}", "candidate",
                                f"Served by mesh peer {name}", "Library mesh hub"))
            continue
        note = "Agent plan and usage unknown"
        if name.lower().startswith("chatgpt"):
            note = "Inbox only, requires an active Work session"
        if name.lower().startswith("copilot"):
            note = "Copilot CLI agent, account allowance unverified"
        rows.append(row("mesh", name, mode, note, "Library mesh hub"))
    return rows


def scan():
    # Ollama removed 2026-12-19 (Operator): gone from the host, no local scan.
    loaders = {"google": google, "openrouter": lambda: routed("openrouter"),
               "nous": lambda: routed("nous"), "mesh": peers}
    for name in ("groq", "cerebras", "mistral", "ollama-cloud"):
        loaders[name] = lambda name=name: additional(name)
    rows = [row("google", MODEL, "Jarvis", "Free-tier Live model, 5 concurrent sessions free", RATE),
            row("local", os.getenv("LIBRARY_LIBRARIAN_MODEL", "gemini-4-hydrogen"), "Librarian", "Host", "Configured")]
    errors = {}
    with ThreadPoolExecutor(max_workers=7) as pool:
        pending = {k: pool.submit(fn) for k, fn in loaders.items()}
        for k, work in pending.items():
            try:
                rows.extend(work.result())
            except Exception as exc:
                errors[k] = type(exc).__name__
    return {r["provider"] + "/" + r["model"]: r for r in rows}, errors
