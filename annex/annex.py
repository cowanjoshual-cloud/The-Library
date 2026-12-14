#!/usr/bin/env python3
"""Library Annex — a thin, location-aware desk in front of the main Library.

One library, many desks: the annex runs no brain and no panels. It knows
which box it is ("this annex is Home"), stamps everything it journals with
that identity, keeps a fast per-box quickload cache, and talks to the main
library over its existing HTTP API (/api/health, /api/panels, /api/chat).

Python standard library only — nothing to pip install.

Main-side integration (tailnet bind, pairing tokens, origin stamping,
per-box summaries) is intentionally NOT here: see DESIGN.md section 6.
This client already sends annex metadata (headers + JSON field) so the
Librarian can ingest it when/if they choose.

Usage:
  annex.py init [--name Home] [--main-url http://127.0.0.1:8765] [--token T]
  annex.py health
  annex.py panels
  annex.py chat "hello"          # one exchange
  annex.py chat                   # interactive REPL (the desktop shortcut)
  annex.py note "something to sync later"
  annex.py journal [--limit 20]   # recent entries from THIS box
  annex.py quickload              # build/print this box's hotload pack
  annex.py sync                   # on-demand reconciliation with main
"""
import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path

APP = "library-annex"
DEFAULT_MAIN_URL = "http://127.0.0.1:8765"


# --------------------------------------------------------------------------
# Paths / config / journal (the annex's local cache — never the source of truth)
# --------------------------------------------------------------------------
def annex_home() -> Path:
    env = os.environ.get("LIBRARY_ANNEX_HOME")
    if env:
        return Path(env).expanduser()
    return Path.home() / ".library-annex"


def config_path() -> Path:
    return annex_home() / "config.json"


def journal_path() -> Path:
    return annex_home() / "journal.jsonl"


def quickload_path() -> Path:
    return annex_home() / "quickload.json"


def load_config() -> dict:
    p = config_path()
    if not p.exists():
        raise SystemExit(
            "No annex config yet. Run:  annex.py init --name <ThisBox> --main-url <MainLibraryURL>"
        )
    return json.loads(p.read_text(encoding="utf-8"))


def save_config(cfg: dict) -> None:
    annex_home().mkdir(parents=True, exist_ok=True)
    config_path().write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def append_journal(entry: dict, cfg: dict, home: Path | None = None) -> dict:
    """Append one stamped entry to this box's local journal."""
    full = {
        "entry_id": str(uuid.uuid4()),
        "ts": now_iso(),
        "device_id": cfg["device_id"],
        "device_name": cfg["device_name"],
        "via": "library-annex",
        **entry,
    }
    p = (home / "journal.jsonl") if home else journal_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8") as f:
        f.write(json.dumps(full, ensure_ascii=False) + "\n")
    return full


def read_journal(home: Path | None = None) -> list[dict]:
    p = (home / "journal.jsonl") if home else journal_path()
    if not p.exists():
        return []
    out = []
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            out.append(json.loads(line))
    return out


def mark_synced(entry_ids: set[str], home: Path | None = None) -> None:
    """Rewrite the local journal flagging entries as synced (local cache only)."""
    entries = read_journal(home)
    for e in entries:
        if e.get("entry_id") in entry_ids:
            e["synced"] = True
    p = (home / "journal.jsonl") if home else journal_path()
    p.write_text(
        "".join(json.dumps(e, ensure_ascii=False) + "\n" for e in entries),
        encoding="utf-8",
    )


def queued_entries(cfg: dict, home: Path | None = None) -> list[dict]:
    return [
        e
        for e in read_journal(home)
        if e.get("device_id") == cfg["device_id"] and e.get("synced") is False
    ]


def recent_from_box(cfg: dict, limit: int = 10, home: Path | None = None) -> list[dict]:
    mine = [e for e in read_journal(home) if e.get("device_id") == cfg["device_id"]]
    return mine[-limit:]


# --------------------------------------------------------------------------
# Transport to the main library (existing API; SSE for chat)
# --------------------------------------------------------------------------
def _default_transport(method: str, url: str, headers: dict, body: bytes | None,
                       timeout: float) -> tuple[int, str]:
    req = urllib.request.Request(url, data=body, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")


def annex_headers(cfg: dict) -> dict:
    h = {
        "X-Library-Annex-Device": cfg["device_id"],
        "X-Library-Annex-Name": cfg["device_name"],
        "Content-Type": "application/json",
    }
    if cfg.get("token"):
        h["Authorization"] = f"Bearer {cfg['token']}"
    return h


def parse_sse_result(text: str):
    """Return the parsed `data:` payload of the last SSE `result` event."""
    result = None
    event = None
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("event:"):
            event = line[6:].strip()
        elif line.startswith("data:") and event == "result":
            try:
                result = json.loads(line[5:].strip())
            except json.JSONDecodeError:
                pass
            event = None
    return result


def extract_answer(res) -> str:
    """Best-effort answer text from a chat result payload."""
    if res is None:
        return "(no result from main library)"
    if isinstance(res, str):
        return res
    if isinstance(res, dict):
        for key in ("final_answer", "answer", "output", "response", "text", "result"):
            v = res.get(key)
            if isinstance(v, str) and v.strip():
                return v
        err = res.get("error")
        if err:
            return f"(main library error: {err})"
        return json.dumps(res, ensure_ascii=False)[:1000]
    return str(res)


def health(cfg: dict, transport=_default_transport, timeout: float = 10) -> dict:
    status, text = transport(
        "GET", cfg["main_url"].rstrip("/") + "/api/health", annex_headers(cfg), None, timeout
    )
    if status != 200:
        raise ConnectionError(f"main /api/health returned HTTP {status}: {text[:200]}")
    return json.loads(text)


def panels(cfg: dict, transport=_default_transport, timeout: float = 10) -> list:
    status, text = transport(
        "GET", cfg["main_url"].rstrip("/") + "/api/panels", annex_headers(cfg), None, timeout
    )
    if status != 200:
        raise ConnectionError(f"main /api/panels returned HTTP {status}: {text[:200]}")
    data = json.loads(text)
    return data if isinstance(data, list) else data.get("panels", [])


def chat_once(cfg: dict, prompt: str, transport=_default_transport,
              timeout: float = 180) -> tuple[str, object]:
    """One chat exchange with main. Returns (answer_text, raw_result)."""
    payload = {
        "input": prompt,
        # Sent for future main-side ingestion (DESIGN.md section 6.3);
        # the current main API ignores unknown fields.
        "annex": {
            "device_id": cfg["device_id"],
            "device_name": cfg["device_name"],
            "via": "library-annex",
            "ts": now_iso(),
        },
    }
    status, text = transport(
        "POST",
        cfg["main_url"].rstrip("/") + "/api/chat",
        annex_headers(cfg),
        json.dumps(payload).encode("utf-8"),
        timeout,
    )
    if status != 200:
        raise ConnectionError(f"main /api/chat returned HTTP {status}: {text[:200]}")
    res = parse_sse_result(text)
    return extract_answer(res), res


# --------------------------------------------------------------------------
# Quickload pack (per-box cache; main is the source of truth)
# --------------------------------------------------------------------------
def build_quickload(cfg: dict, health_data: dict | None = None,
                    home: Path | None = None) -> dict:
    pack = {
        "device_id": cfg["device_id"],
        "device_name": cfg["device_name"],
        "main_url": cfg["main_url"],
        "built_at": now_iso(),
        "main_health": health_data,
        "queued_count": len(queued_entries(cfg, home)),
        "recent_from_this_box": [
            {"ts": e["ts"], "role": e.get("role"), "text": e.get("text", "")[:300]}
            for e in recent_from_box(cfg, limit=10, home=home)
        ],
    }
    p = (home / "quickload.json") if home else quickload_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(pack, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return pack


# --------------------------------------------------------------------------
# Commands
# --------------------------------------------------------------------------
def _default_box_name() -> str:
    if hasattr(os, "uname"):
        return os.uname().nodename
    return os.environ.get("COMPUTERNAME", "Annex")


def cmd_init(args) -> int:
    if config_path().exists() and not args.force:
        cfg = load_config()
        print(f"Already initialized: this annex is '{cfg['device_name']}' "
              f"({cfg['device_id']}) -> {cfg['main_url']}")
        print("Use --force to re-pair as a different box.")
        return 0
    cfg = {
        "device_id": str(uuid.uuid4()),
        "device_name": args.name or _default_box_name(),
        "main_url": (args.main_url or DEFAULT_MAIN_URL).rstrip("/"),
        "token": args.token or "",
        "created_at": now_iso(),
    }
    save_config(cfg)
    append_journal({"role": "system", "text": f"Annex paired as '{cfg['device_name']}'",
                    "synced": True}, cfg)
    print(f"Paired. This annex is '{cfg['device_name']}' ({cfg['device_id']})")
    print(f"Main library: {cfg['main_url']}")
    print("Next: annex.py health   then   annex.py chat \"hello\"")
    return 0


def cmd_health(args) -> int:
    cfg = load_config()
    try:
        h = health(cfg)
    except Exception as e:
        print(f"Cannot reach the main library at {cfg['main_url']}: {e}")
        print("The annex has nothing to do while main is down (by design). "
              "It will retry on the next sync.")
        return 1
    build_quickload(cfg, h)
    print(f"Main library OK from '{cfg['device_name']}': {json.dumps(h)}")
    return 0


def cmd_panels(args) -> int:
    cfg = load_config()
    try:
        ps = panels(cfg)
    except Exception as e:
        print(f"Cannot reach the main library: {e}")
        return 1
    ids = [p.get("id") or p.get("name") or str(p)[:40] if isinstance(p, dict) else str(p)
           for p in ps]
    print(f"{len(ids)} panels on main:")
    for i in ids:
        print(f"  - {i}")
    return 0


def _chat_and_journal(cfg: dict, prompt: str) -> bool:
    """Send one exchange; journal user+assistant stamped. False if unreachable."""
    try:
        answer, _raw = chat_once(cfg, prompt)
    except Exception as e:
        append_journal({"role": "user", "text": prompt, "synced": False}, cfg)
        print(f"[offline — queued locally, will sync on 'annex.py sync'] {e}")
        return False
    append_journal({"role": "user", "text": prompt, "synced": True}, cfg)
    append_journal({"role": "assistant", "text": answer, "synced": True}, cfg)
    print(answer)
    return True


def cmd_chat(args) -> int:
    cfg = load_config()
    if args.prompt:
        ok = _chat_and_journal(cfg, args.prompt)
        return 0 if ok else 1
    print(f"Library Annex — desk '{cfg['device_name']}' | main: {cfg['main_url']}")
    print("Type your message. 'exit' to quit, 'sync' to reconcile now.")
    while True:
        try:
            line = input(f"[{cfg['device_name']}] > ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if not line:
            continue
        if line.lower() in ("exit", "quit"):
            return 0
        if line.lower() == "sync":
            cmd_sync(args)
            continue
        _chat_and_journal(cfg, line)


def cmd_note(args) -> int:
    cfg = load_config()
    e = append_journal({"role": "note", "text": args.text, "synced": False}, cfg)
    print(f"Noted from '{cfg['device_name']}' (queued; run 'sync' to send to main). id={e['entry_id']}")
    return 0


def cmd_journal(args) -> int:
    cfg = load_config()
    entries = recent_from_box(cfg, limit=args.limit)
    if not entries:
        print(f"No journal entries from '{cfg['device_name']}' yet.")
        return 0
    for e in entries:
        sync_flag = "synced" if e.get("synced") else "QUEUED"
        print(f"{e['ts']}  [{e.get('role')}] ({sync_flag}) {e.get('text', '')}")
    return 0


def cmd_quickload(args) -> int:
    cfg = load_config()
    try:
        h = health(cfg)
    except Exception:
        h = None
    pack = build_quickload(cfg, h)
    print(json.dumps(pack, indent=2, ensure_ascii=False))
    return 0


def cmd_sync(args) -> int:
    """On-demand reconciliation: refresh pack, replay queued entries to main."""
    cfg = load_config()
    try:
        h = health(cfg)
    except Exception as e:
        print(f"Sync skipped — main unreachable at {cfg['main_url']}: {e}")
        return 1
    build_quickload(cfg, h)
    print(f"Connected to main: {json.dumps(h)}")
    queued = queued_entries(cfg)
    if not queued:
        print("Nothing queued. Quickload pack refreshed.")
        return 0
    sent = set()
    for e in queued:
        label = "Note" if e.get("role") == "note" else "Message"
        prompt = e.get("text", "")
        if e.get("role") == "note":
            prompt = f"[Annex note from {cfg['device_name']}] {prompt}"
        try:
            answer, _raw = chat_once(cfg, prompt)
        except Exception as exc:
            print(f"  still queued ({e['entry_id'][:8]}): {exc}")
            continue
        append_journal({"role": "assistant", "text": answer, "synced": True,
                        "in_reply_to": e["entry_id"]}, cfg)
        sent.add(e["entry_id"])
        print(f"  synced {label} {e['entry_id'][:8]}")
    if sent:
        mark_synced(sent)
    remaining = len(queued_entries(cfg))
    build_quickload(cfg, h)
    print(f"Sync done: {len(sent)} sent, {remaining} still queued.")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="library-annex",
                                 description="Location-aware annex desk for the main Library.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("init", help="pair this box as an annex desk")
    p.add_argument("--name", default="", help="box name, e.g. Home")
    p.add_argument("--main-url", default=DEFAULT_MAIN_URL)
    p.add_argument("--token", default="", help="pairing token from main (future)")
    p.add_argument("--force", action="store_true")
    sub.add_parser("health", help="check the main library")
    sub.add_parser("panels", help="list panels on the main library")

    p = sub.add_parser("chat", help="chat (one-shot, or REPL with no prompt)")
    p.add_argument("prompt", nargs="?", default="")
    p = sub.add_parser("note", help="journal a note from this box (queued until sync)")
    p.add_argument("text")
    p = sub.add_parser("journal", help="recent entries from this box")
    p.add_argument("--limit", type=int, default=20)
    sub.add_parser("quickload", help="build/print this box's hotload pack")
    sub.add_parser("sync", help="reconcile with main now (on-demand)")

    args = ap.parse_args(argv)
    handlers = {
        "init": cmd_init, "health": cmd_health, "panels": cmd_panels,
        "chat": cmd_chat, "note": cmd_note, "journal": cmd_journal,
        "quickload": cmd_quickload, "sync": cmd_sync,
    }
    return handlers[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
