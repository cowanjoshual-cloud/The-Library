Handoff — The Library project (as of 2026-12-18 09:20)

You're continuing work on The Library (Josh's AI librarian desk, repo cowanjoshual-cloud/The-Library).

Locations & protocol:

Repo: /home/josh/The-Library (git, main only). Runtime the service runs: /home/josh/library_project. Service: systemctl --user restart the-library.service, port 8765. Deploy: edit in repo -> commit -> push -> sync runtime (git fetch && git reset --hard origin/main) -> restart -> verify. Keep GitHub to main only; no loose ends. Read first: EVOLUTION.md (standing brief, operating rules, backlog, log) and this file. Verify with live behavior, not tests (suite deleted at Josh's direction; 3-test cap if re-added).

State at handoff (repo+runtime at 851485e, service live and healthy):

Shipped 2026-12-18 (all committed+pushed, all live-verified):
- F7 (52675aa): day-books narrate the pulse. `library_runtime/shelves.py` gains `pulse_periods()` + a `## Pulse` section per day page (window, state, job count, beat range, cited to library/heartbeat.jsonl#L<line>). Verified via POST /api/consolidation {"force":true}.
- F8 (29ff0c1, c60eceb, 5b5dc10): idle jobs leave a tangible artifact or get demoted for real. Artifact FIRST (written before the brain loop — proven: measure artifact 4s after job start, research artifact same second). Hard cap: idle brain loop runs in a daemon thread joined for at most 5 min (proven: 08:39 job finalized done at exactly 5.0 min despite stalled lane). Producers in `library_runtime/idle.py`: research (real arXiv note), measure (real eval metrics), organize, operator-notes, audit, gaps, brief. No artifact -> job fails -> folio MOVED to library/traces/ (old gate only logged).
- F9 (9ad3c5f, Josh: "too strict / librarian isnt supposed to have rules / artifact-to-make-artifact is bullshit"): agenda() is discretionary — no fixed topic rotation; it hands the librarian the library's real weak spots (latest eval metrics, stalest knowledge doc, recent idle failures) + Josh's recent concerns, and lets her choose. Floor artifact = Josh Brief (real readable page: today's tally, weak spots, Josh's questions, recommended action) with a dedup gate. Soft acceptance: nothing-useful run = learning (useful:False logged), demote only after 2 consecutive nothing-useful runs, next_idle backs off an extra interval. is_useful() rejects thin/exploration-only output. Proven live: 09:08:23 agenda dispatched (material=68), brief-20261218_090823.md written same second, job finalized done.

ROOT CAUSE FOUND for "doing nothing" (needs the real fix, currently worked around):
`select()` printed exactly once after boot, then the worker went silent for 4+ min — it was stuck inside the startup catalog audit. `audits.wanted()` fires every loop (LIBRARY_MODEL_AUDIT=1), `catalog.audit()` calls `measure(row)` with NO timeout, and when Studio stalls (X5: Studio holds requests 300s+) it hangs and starves the worker so idle never runs. Workaround live now: LIBRARY_MODEL_AUDIT=0 in ~/.config/the-library/unsloth.env. Real fix candidates: cap measure() per model (~45s), and/or yield between audit batches so idle jobs can run; then re-enable audit.

Loose ends (first candidates, in priority order):

1. Remove temporary debug prints: 3 in `library_runtime/idle.py` agenda() ("[idle] agenda ..." print lines) and 1 in `library_runtime/queue.py` select() ("[idle] select: ..."). Commits f398a75 + 851485e added them.
2. Restore env in ~/.config/the-library/unsloth.env: LIBRARY_MODEL_AUDIT=0 -> 1 (after the audit-starves-worker fix), and DELETE LIBRARY_IDLE_RATE_LIMIT_S=60 (test override; default 3600). Restart after.
3. The audit fix above (cap measure()/yield between batches) — the biggest remaining "doing nothing" cause.
4. Brief dedup is weak: two briefs landed 5 min apart (09:08, 09:13) because the job-tally line changes each run. Consider dedup on substantive sections, or brief-on-material-change only.
5. Minor: done-via-artifact jobs show useful:None (only the nothing-useful branch sets result["useful"]). Set useful:True for observability.
6. Verify the 09:13 idle job finalized (was "working" at 09:18, cap fires ~09:18:19) and that brief-20261218_091319.md is in the job result.

Verification commands (run after any change):
- systemctl --user restart the-library.service; sleep 16 (slow boot, /v1/models at startup)
- curl -s http://127.0.0.1:8765/api/health  -> {"status":"ok",...}
- curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8765/desk/world.js -> 200
- curl -s http://127.0.0.1:8765/ | grep -c 'The Library' -> >=1
- journalctl --user -u the-library.service --since '<restart time>' | grep -ci traceback -> 0 (grep -c exits 1 at 0 — that's success)
- chat round-trip: curl -s -N -X POST http://127.0.0.1:8765/api/chat -H 'Content-Type: application/json' -d '{"input":"..."}' -> event-stream with final_answer + folio_id (payload key is "input", NOT "message")
- idle artifacts: ls library/idle_artifacts/ ; day pages: library/shelves/days/*.md have "## Pulse"

Gotchas (carry forward):
- Headless Chrome here has NO WebGL — verify UI with Playwright + /usr/bin/google-chrome (--no-sandbox --disable-dev-shm-usage --disable-gpu); DOM-only checks above the WebGL throw are headless-testable. Playwright lives in /home/josh/.local/share/the-library/voice-env (system python3 lacks it). Don't name test scripts "inspect.py" (shadows stdlib).
- The browser_navigate tool only opens public sites — it can't reach 127.0.0.1:8765. Use Playwright headless.
- world.js is an ES module — top-level functions are NOT on window; use UI clicks.
- Runtime data under library/ and ~/.config/the-library/ is only written through the app's own APIs.
- Josh's parallel commits can land between fetches — after git reset --hard, run the boot smoke test (health + import) before trusting the pull.
- Env file: ~/.config/the-library/unsloth.env via systemd EnvironmentFile. Current test overrides: LIBRARY_MODEL_AUDIT=0, LIBRARY_IDLE_RATE_LIMIT_S=60.
- jobs.json is {"jobs": {id: {...}}}; idle topic text lives in payload.text; artifact in result.artifact.
- The desk worker phase string can go stale ("Testing models and assigning panels") while idle — don't trust it alone; trust journal prints + jobs.json.

Josh's preferences: short replies; every claim backed by a tool call or citation; admit mistakes plainly; commit+push after each task; GitHub main only; no loose ends.
