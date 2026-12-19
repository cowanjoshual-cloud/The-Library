#!/usr/bin/env python3
"""Post-boot fleet probe — The Library step (2026-12-19).

Hits /health on the local fleet services after boot and logs the result to
the fleet status board (<LIBRARY_HOME>/library/fleet_status.json):

  - the-library GUI   http://127.0.0.1:8765  (/api/health, fallback /health)
  - world_model_api   http://127.0.0.1:8000  (/health)

Deliberately standalone (stdlib only): the probe must still run — and still
report honestly — when the library package or its venv is broken, because
"the library did not come up" is exactly one of the states this probe exists
to record. Wired post-boot by infra/systemd/the-library-postboot-probe.service
(plus the-library.service.d/postboot-probe.conf drop-in); also runnable by
hand at any time.

Board format (atomic write, last 20 snapshots kept):
  {"at": epoch, "host": ..., "trigger": "postboot"|"manual",
   "services": [{name, url, state, status_code, latency_ms, attempts,
                 waited_s, detail, error}],
   "history": [snapshot, ...]}

Exit status is 0 once the probe has run: the board is the record of what is
up and what is down; the unit's job is to run, not to keep the fleet alive.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import socket
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

SERVICES = [
    {
        "name": "the-library-gui",
        "urls": ["http://127.0.0.1:8765/api/health",
                 "http://127.0.0.1:8765/health"],
        "wait_s": 90.0,
        "interval_s": 5.0,
        "note": "health can be empty for ~15-20s after restart (memory restore)",
    },
    {
        "name": "world-model-api",
        "urls": ["http://127.0.0.1:8000/health"],
        "wait_s": 20.0,
        "interval_s": 5.0,
        "note": "ant-e-api.service; a down world model is recorded honestly, "
                "never started by the probe",
    },
]

BOARD_NAME = "fleet_status.json"
HISTORY_KEEP = 20


def http_get(url: str, timeout: float = 5.0):
    """One GET. Returns (status_code, body_snippet, latency_ms); raises on
    connection-level failure so the caller can tell 'down' from 'serving
    errors'."""
    started = time.time()
    req = urllib.request.Request(url, headers={"User-Agent": "library-postboot-probe"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        body = resp.read(400).decode("utf-8", "replace")
        return resp.status, body.strip()[:200], int((time.time() - started) * 1000)


def probe_service(spec: dict) -> dict:
    """Probe one service, retrying until its wait window closes.

    state: ok          — a URL answered 2xx
           degraded    — the server answered but not 2xx for the whole window
           unreachable — no HTTP answer at all for the whole window
    The last attempt's evidence is kept either way."""
    started = time.time()
    deadline = started + float(spec["wait_s"])
    last = None
    attempts = 0
    errors: list = []
    while True:
        attempts += 1
        errors = []
        for url in spec["urls"]:
            try:
                status, body, latency_ms = http_get(url)
                last = {"url": url, "status_code": status, "detail": body,
                        "latency_ms": latency_ms, "error": None}
                if 200 <= status < 300:
                    return _result(spec, last, attempts, errors, started)
            except urllib.error.HTTPError as e:
                # Server is up but answered with an error status.
                last = {"url": url, "status_code": e.code, "detail": "",
                        "latency_ms": None, "error": f"HTTP {e.code}"}
            except (urllib.error.URLError, socket.timeout, ConnectionError, OSError) as e:
                errors.append(f"{url}: {getattr(e, 'reason', e)}")
        if time.time() >= deadline:
            break
        time.sleep(float(spec["interval_s"]))
    if last is not None and last.get("status_code") is not None:
        last["state"] = "degraded"
    else:
        last = {"url": spec["urls"][0], "status_code": None, "detail": "",
                "latency_ms": None, "error": "; ".join(errors) or "no answer"}
        last["state"] = "unreachable"
    return _result(spec, last, attempts, errors, started)


def _result(spec: dict, last: dict, attempts: int, errors: list, started: float) -> dict:
    return {
        "name": spec["name"],
        "url": last["url"],
        "state": last.get("state") or ("ok" if 200 <= (last.get("status_code") or 0) < 300 else "unreachable"),
        "status_code": last["status_code"],
        "latency_ms": last["latency_ms"],
        "attempts": attempts,
        "waited_s": round(time.time() - started, 1),
        "detail": last["detail"],
        "error": last["error"] or ("; ".join(errors) if errors else None),
    }


def atomic_write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".fleet_status.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as fh:
            json.dump(data, fh, indent=2)
            fh.write("\n")
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def load_board(path: Path) -> dict:
    try:
        with open(path) as fh:
            board = json.load(fh)
        if isinstance(board, dict) and isinstance(board.get("services"), list):
            return board
    except (OSError, ValueError):
        pass
    return {"services": [], "history": []}


def run(root: Path, trigger: str) -> dict:
    services = [probe_service(spec) for spec in SERVICES]
    snapshot = {
        "at": time.time(),
        "host": platform.node() or socket.gethostname(),
        "trigger": trigger,
        "services": services,
    }
    board_path = root / "library" / BOARD_NAME
    board = load_board(board_path)
    board.update(snapshot)
    history = list(board.get("history") or [])
    history.append({k: snapshot[k] for k in ("at", "trigger", "services")})
    board["history"] = history[-HISTORY_KEEP:]
    atomic_write_json(board_path, board)
    board["board_path"] = str(board_path)
    return board


def main() -> int:
    ap = argparse.ArgumentParser(description="Post-boot fleet health probe -> fleet status board")
    ap.add_argument("--root", default=os.getenv("LIBRARY_HOME") or str(Path.home() / "library_project"),
                    help="library home (LIBRARY_HOME); board lives at <root>/library/fleet_status.json")
    ap.add_argument("--trigger", default="manual", choices=["postboot", "manual"],
                    help="what fired the probe (the systemd unit passes 'postboot')")
    args = ap.parse_args()
    board = run(Path(args.root).expanduser(), args.trigger)
    summary = {s["name"]: s["state"] for s in board["services"]}
    print(json.dumps({"board": board["board_path"], "trigger": board["trigger"],
                      "services": summary, "detail": board["services"]}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
