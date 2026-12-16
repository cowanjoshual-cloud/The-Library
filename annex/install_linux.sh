#!/usr/bin/env bash
# Library Annex — Linux one-click-ish installer.
# Installs annex.py as ~/.local/bin/library-annex, pairs this box if needed.
set -euo pipefail
cd "$(dirname "$0")"

DEST="$HOME/.local/bin"
mkdir -p "$DEST"
cp annex.py "$DEST/library-annex"
chmod +x "$DEST/library-annex"
echo '{"main_url_note": "edit ~/.library-annex/config.json main_url to the main library tailnet address"}' >/dev/null

if [ ! -f "$HOME/.library-annex/config.json" ]; then
  BOX_NAME="${LIBRARY_ANNEX_NAME:-$(hostname)}"
  MAIN_URL="${LIBRARY_MAIN_URL:-http://127.0.0.1:8765}"
  "$DEST/library-annex" init --name "$BOX_NAME" --main-url "$MAIN_URL" || true
fi

echo
echo "Library Annex installed: $DEST/library-annex"
echo "Try:  library-annex health   |   library-annex chat \"hello\""
echo "If the main library is on another box, set its address in:"
echo "  ~/.library-annex/config.json   (\"main_url\")"
command -v library-annex >/dev/null 2>&1 || echo "Note: ~/.local/bin may not be on PATH yet — open a new terminal."
