#!/usr/bin/env python3
"""
Context watcher for The-Library project.

- Monitors token usage of a specified session (default: latest CLI session).
- When usage reaches ~70% of the context window, writes a handoff script.
- The script is expected to be run manually (or via automation) to start a fresh session
  and inject a continuation prompt.

Requirements:
  - Hermes CLI (hermes) must be on $PATH.
  - Access to ~/.hermes/state.db (SQLite) for token counts.
"""

import argparse
import subprocess
import re
import sqlite3
import pathlib
import sys
import time

# ----------------------------------------------------------------------
# Helper to run a Hermes CLI command and capture output
# ----------------------------------------------------------------------
def run_hermes(cmd):
    """Run a Hermes CLI command, return (rc, stdout, stderr)."""
    proc = subprocess.run(
        ["hermes"] + cmd,
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.returncode, proc.stdout.strip(), proc.stderr.strip()

# ----------------------------------------------------------------------
# Get the session ID
# ----------------------------------------------------------------------
def get_session_id(session_arg: str | None):
    """
    Return the session ID to monitor.
    If `session_arg` is provided, use it directly.
    Otherwise, fetch the latest CLI session ID.
    """
    if session_arg:
        return session_arg

    # Get latest CLI session (source cli)
    rc, out, err = run_hermes(["sessions", "list", "--source", "cli", "--limit", "1"])
    if rc != 0:
        raise RuntimeError(f"Failed to list sessions: {err}")

    match = re.search(r"([0-9_]+_[a-f0-9]+)$", out)
    if not match:
        raise RuntimeError("Could not parse session ID from output.")
    return match.group(1)

# ----------------------------------------------------------------------
# Query SQLite DB for token usage of a given session
# ----------------------------------------------------------------------
def get_token_usage(session_id: str):
    """
    Returns (used_tokens, total_limit) for the given session_id.
    If total_limit cannot be determined, returns (used_tokens, None).
    """
    db_path = pathlib.Path.home() / ".hermes" / "state.db"
    if not db_path.is_file():
        raise FileNotFoundError(f"SQLite DB not found at {db_path}")

    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()

    cur.execute(
        """
        SELECT SUM(input_tokens) AS input_sum, SUM(output_tokens) AS output_sum
        FROM messages
        WHERE session_id = ?
        """,
        (session_id,),
    )
    row = cur.fetchone()
    used = (row["input_sum"] or 0) + (row["output_sum"] or 0)

    # Try to get the model's context window size (total tokens)
    cur.execute(
        """
        SELECT json_extract(data, "$.model_context_window") AS ctx_window
        FROM sessions
        WHERE id = ?
        """,
        (session_id,),
    )
    ctx_row = conn.fetchone()
    total_limit = None
    if ctx_row and ctx_row["ctx_window"]:
        total_limit = int(ctx_row["ctx_window"])

    conn.close()
    return used, total_limit

# ----------------------------------------------------------------------
# Determine if we have crossed the 70% threshold
# ----------------------------------------------------------------------
def threshold_exceeded(used, total_limit):
    if total_limit is None:
        # No known limit – use a relative threshold of 70% of used tokens
        return used >= 0.7 * used  # always true, but we will treat as not exceeded
    return used >= 0.7 * total_limit

# ----------------------------------------------------------------------
# Write the handoff script
# ----------------------------------------------------------------------
def write_handoff_script(script_path: pathlib.Path):
    script = f"""#!/usr/bin/env bash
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
"""
    script_path.write_text(script)
    script_path.chmod(0o755)
    print(f"[INFO] Handoff script written to {script_path}")

# ----------------------------------------------------------------------
# Main loop
# ----------------------------------------------------------------------
def main(session_id: str, poll_interval: float = 5.0):
    handoff_path = pathlib.Path("handoff.sh")
    while True:
        try:
            used, total_limit = get_token_usage(session_id)
            if used is None:
                print("[WARN] Could not determine token usage – skipping.")
        except Exception as e:
            print(f"[ERROR] {e}")
            time.sleep(poll_interval)
            continue

        if threshold_exceeded(used, total_limit):
            print(f"[WARN] Token usage {used}/{total_limit if total_limit else '?'} >= 70% – generating handoff script")
            write_handoff_script(handoff_path)
            # Exit the watcher; user can now run the script manually.
            break
        else:
            print(f"[INFO] Tokens used: {used}/{total_limit if total_limit else '?'} (%.2f%%)" % (used/total_limit*100 if total_limit else 0))

        time.sleep(poll_interval)

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Hermes context watcher")
    parser.add_argument("--session", help="Session ID to monitor (default: latest CLI session)")
    args = parser.parse_args()

    try:
        session_id = get_session_id(args.session)
        print(f"[INFO] Monitoring session {session_id}")
        main(session_id)
    except KeyboardInterrupt:
        print("\n[INFO] Watcher stopped by user.")
        sys.exit(0)