#!/usr/bin/env bash
# -------------------------------------------------
# Handoff script –‑ run this to start a fresh session
# and continue the conversation after context exhaustion.
# -------------------------------------------------

# 1️⃣  Get the latest session ID (CLI)
LATEST_SESSION_ID=$(hermes sessions list --source cli --limit 1 | grep -oP '([0-9_]+_[a-f0-9]+)$')

# 2️⃣  Start a new Hermes session (CLI) –‑ this will give us a fresh session ID
NEW_SESSION_ID=$(hermes chat -q " " | grep -oP 'Session ID:\\s*\\K[0-9_]+_[a-f0-9]+')

# 3️⃣  Inject a continuation prompt (replace the text below as needed)
hermes -c "$NEW_SESSION_ID" chat -q "CONTINUE_FROM_HERE: you have reached the context limit. Please carry on in this fresh session."

echo "Handoff complete. Run the script again or execute ./handoff.sh to continue."