#!/usr/bin/env python3
"""Morning letter cron for The Library's Letterbox.

`compose` — asks the Librarian (through the panel's brain chain) to write the
morning letter. It carries a `deliver_at` of the coming dawn and waits there.
`deliver` — sends out every morning letter whose dawn has arrived.

Both talk to the running GUI over the panel route, so composition uses the
same brain chain, model policy, and activity logging as any other turn.

Timers (systemd user units, deploy/):
  morning-letter-compose.timer  — 23:45 nightly
  morning-letter-deliver.timer  — 05:10 at dawn
"""
from __future__ import annotations

import json
import os
import sys
import urllib.request

BASE = os.environ.get("LIBRARY_DESK_URL", "http://127.0.0.1:8765")


def run_panel(body: dict, timeout: int = 300) -> dict:
    request = urllib.request.Request(
        BASE + "/api/panel/letters/run",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
        method="POST")
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode())


def main() -> int:
    mode = sys.argv[1] if len(sys.argv) > 1 else "status"
    if mode == "compose":
        result = run_panel({"action": "morning", "mode": "compose"})
    elif mode == "deliver":
        result = run_panel({"action": "morning", "mode": "deliver"}, timeout=180)
    else:
        result = run_panel({"action": "morning", "mode": "status"}, timeout=60)
    print(json.dumps(result, indent=2)[:4000])
    return 0 if result.get("status") != "error" else 1


if __name__ == "__main__":
    raise SystemExit(main())