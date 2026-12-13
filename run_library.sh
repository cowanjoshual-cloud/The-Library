#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
port="${LIBRARY_PORT:-8765}"
url="http://127.0.0.1:$port"
if ! curl -fsS "$url/api/health" >/dev/null 2>&1; then
  if systemctl --user cat the-library.service >/dev/null 2>&1; then
    systemctl --user start the-library.service
  else
    python3 -m uvicorn gui:app --host 127.0.0.1 --port "$port" &
    child=$!
    trap 'kill "$child" 2>/dev/null || true' EXIT
  fi
fi
for i in $(seq 1 100); do
  if curl -fsS "$url/api/health" >/dev/null 2>&1; then
    xdg-open "$url" >/dev/null 2>&1 || true
    if [[ -n "${child:-}" ]]; then wait "$child"; fi
    exit 0
  fi
  sleep .3
done
echo "Library service did not become ready" >&2
exit 1
