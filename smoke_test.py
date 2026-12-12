#!/usr/bin/env python3
"""Live smoke test for The Library.

Drives one request end-to-end through `TheLibrary.process_input` with the
model provider configured, and reports the folio, the routing/panel trace, and
the final answer. A repeatable "does the Library actually work" tool — run it
after any change to confirm the live loop still functions.

Usage:
    python3 smoke_test.py ["prompt"]

Provider config (set here via defaults, or export beforehand to override):
    LIBRARY_OPENAI_COMPATIBLE_BASE_URL   OpenAI-compatible /v1 base URL
    LIBRARY_OPENAI_COMPATIBLE_API_KEY    key (or read from LIBRARY_KEY_FILE)
    LIBRARY_OPENAI_COMPATIBLE_MODEL      model id / alias the provider serves
    LIBRARY_KEY_FILE                     file holding the api key (default below)
"""
import os
import sys
import json
import time

PROJ = os.path.dirname(os.path.abspath(__file__))
os.chdir(PROJ)
sys.path.insert(0, PROJ)

# --- Provider config: point the Library at the already-running Qwen4 server ---
os.environ.setdefault("LIBRARY_OPENAI_COMPATIBLE_BASE_URL", "http://127.0.0.1:18435/v1")
key_file = os.environ.get("LIBRARY_KEY_FILE", "/home/josh/.hermes/runtimes/llamacpp/.api_key")
if not os.environ.get("LIBRARY_OPENAI_COMPATIBLE_API_KEY") and os.path.exists(key_file):
    with open(key_file, "r", encoding="utf-8") as fh:
        os.environ["LIBRARY_OPENAI_COMPATIBLE_API_KEY"] = fh.read().strip()
os.environ.setdefault(
    "LIBRARY_OPENAI_COMPATIBLE_MODEL",
    "AtomicChat/Qwen4-35B-A3B-Uncensored-GGUF:Q8_0",
)

prompt = (
    sys.argv[1]
    if len(sys.argv) > 1
    else "What is the Library, and how does it remember things?"
)

key = os.environ.get("LIBRARY_OPENAI_COMPATIBLE_API_KEY", "")
print(f"[smoke] base_url = {os.environ['LIBRARY_OPENAI_COMPATIBLE_BASE_URL']}")
print(f"[smoke] model    = {os.environ['LIBRARY_OPENAI_COMPATIBLE_MODEL']}")
print(f"[smoke] api_key  = {'set (' + str(len(key)) + ' chars)' if key else 'MISSING'}")
print(f"[smoke] prompt   = {prompt!r}")
sys.stdout.flush()

from main import TheLibrary

t0 = time.time()
lib = TheLibrary(base_dir=PROJ)
panels = [p["id"] for p in lib.list_panels()]
print(f"[smoke] constructed in {time.time() - t0:.1f}s; panels = {panels}")
sys.stdout.flush()

t1 = time.time()
res = lib.process_input("SmokeSession", prompt)
dt = time.time() - t1

print("\n" + "=" * 70)
print(
    f"[smoke] STATUS={res.get('status')}  entry={res.get('entry_id')}  "
    f"elapsed={dt:.1f}s"
)
print(
    f"[smoke] steps={res.get('steps_count')}  "
    f"recalled_nodes={res.get('recalled_nodes_count')}"
)
print("[smoke] panel_trace:")
for st in res.get("panel_trace", []):
    out = st.get("output_data")
    out_str = out[:160] if isinstance(out, str) else json.dumps(out, default=str)[:160]
    print(f"   - [{st.get('panel')}] {st.get('action')}  ->  {out_str}")
print(f"[smoke] folio            : {res.get('markdown_path')}")
print(f"[smoke] memory_candidate : {res.get('memory_candidate')}")
if res.get("memory_capture_error"):
    print(f"[smoke] memory_capture_error: {res.get('memory_capture_error')}")
print("=" * 70)
print("[smoke] FINAL ANSWER:")
print(res.get("final_answer", "(empty)")[:2500])
sys.stdout.flush()
os._exit(0)  # skip background-librarian thread join on exit