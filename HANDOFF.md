
> **STATE NOTE (2026-12-18 ~15:20):** Library is RUNNING and ON ITS OWN (idle.paused removed via /api/jarvis/idle; expeditions drive the worker). Repo = runtime = GitHub main at the L-45 docs commit. Expedition engine shipped and live: 12 projects (agent-harvested), steps executing across agents/models/librarian lanes, digest artifacts + letters to Josh. Next backlog: M5 page turns, M6 scene sounds; X5 awaits Studio restart by Josh; home-laptop hermes port dark at probe time (discovery will find it when reachable).
Handoff — The Library project (as of 2026-12-18 09:45)

You're continuing work on The Library (Josh's AI librarian desk, repo cowanjoshual-cloud/The-Library).

Locations & protocol:

Repo: /home/josh/The-Library (git, main only). Runtime the service runs: /home/josh/library_project. Service: systemctl --user restart the-library.service, port 8765. Deploy: edit in repo -> commit -> push -> sync runtime (git fetch && git reset --hard origin/main) -> restart -> verify. Keep GitHub to main only; no loose ends. Read first: EVOLUTION.md (standing brief, operating rules, backlog, log) and this file. Verify with live behavior, not tests (suite deleted at Josh's direction; 3-test cap if re-added).

Housekeeping addendum (2026-12-18 10:13, no new coding): repo=runtime=GitHub reconciled on main at this commit — the runtime was one docs commit behind (20b4393), synced + restarted + verified healthy; stray runtime files reconciled (`tools/rag_health_report.py` now committed to main; `desk/library-room.jpg.bak` deleted, byte-identical to the repo asset); stale runtime remote refs pruned. GitHub: main only, 0 open PRs/issues. The ~10:27 idle-dispatch check below still stands.

State at handoff (repo+runtime+GitHub at 4b561b3, service live and healthy, env restored):

All six loose ends from the 09:20 handoff are DONE (commit 4b561b3, live-verified):
1. Temp debug prints removed (idle.agenda x3, queue.select x1).
2. Env restored in ~/.config/the-library/unsloth.env: LIBRARY_MODEL_AUDIT=1; LIBRARY_IDLE_RATE_LIMIT_S=60 deleted (default 3600s now active).
3. Audit-starves-worker real fix (X6): `catalog._measure_capped()` runs each measure in a daemon thread joined for max LIBRARY_MEASURE_TIMEOUT_S (45s); timeout -> model errored + 2h retry backoff. `audits.pending()` also yields when an idle dispatch is due (next_idle passed, unpaused, accessed) -> audit defers ~2min instead of starving idle. LIVE PROOF at boot 09:32: audit pass tested 4 models; openrouter/~recursive/flint-latest:free hit the 45s cap ("measure timed out after 45s (stalled lane)", retry set); worker back to Ready, deferred=False, next pass +489s. Previously this path hung the worker 300s+/model (X5 stall).
4. Brief dedup fixed: `_brief_key()` compares SUBSTANCE only (title/date + "Today so far" tally lines excluded) — the old whole-file compare never matched because the tally changes every run (four identical briefs landed 09:08-09:27). In-process verified: same substance -> skip, changed substance -> write.
5. Artifact-backed idle runs now record `useful:True` + `useful_reason` in the job result (queue.py; only nothing-useful runs set it before).
6. The 09:13 job verified: done, artifact brief-20261218_091319.md in result. (Also 09:08/09:17/09:27 briefs all done — the dedup bug's fingerprints.)

Verification commands (run after any change):
- systemctl --user restart the-library.service; sleep 16 (slow boot, /v1/models at startup)
- curl -s http://127.0.0.1:8765/api/health  -> {"status":"ok",...}
- curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8765/desk/world.js -> 200
- curl -s http://127.0.0.1:8765/ | grep -c 'The Library' -> >=1
- journalctl --user -u the-library.service --since '<restart time>' | grep -ci traceback -> 0 (grep -c exits 1 at 0 — that's success)
- chat round-trip: curl -s -N -X POST http://127.0.0.1:8765/api/chat -H 'Content-Type: application/json' -d '{"input":"..."}' -> event-stream with final_answer + folio_id (payload key is "input", NOT "message")
- idle artifacts: ls library/idle_artifacts/ ; day pages: library/shelves/days/*.md have "## Pulse"

Immediate next check (time-sensitive): the next idle dispatch is due ~10:27 (3600s rate limit from the 09:27 brief job). When it runs, verify under the restored env (AUDIT=1): the idle job dispatches and completes despite audit passes, its result shows useful:True + artifact, and no duplicate brief is filed when substance is unchanged. Audit passes now run in bounded windows (4 models max per pass, 45s cap each, yield when idle is due); remaining ~11 candidate models get tested across passes (~8min apart) — that is expected, not starvation.

Expeditions (L-45, 2026-12-18): `library_runtime/fleet.py` + `library_runtime/expedition.py` + `library_parts/panel_expedition.py` + queue driver. Worker runs bounded cycles when idle (preempt audits/idle-creation, user jobs outrank). State: `library/expedition/state.json`, log `log.jsonl`, digests in `library/idle_artifacts/expedition-*.md`. Panel actions: status/fleet/seed/ideas/decompose/advance via POST /api/panel/expedition/run. Knobs: LIBRARY_EXPEDITION_INTERVAL_S (1800), LIBRARY_EXPEDITION_CYCLE_CAP_S (300), LIBRARY_EXPEDITION_DECOMPOSE_TIMEOUT_S (60), LIBRARY_FLEET_TTL_S (300), LIBRARY_HERMES_HOME/API_KEY.

Remaining backlog / loose ends:
- X5 (environmental): Studio /v1 lane stall — awaits Studio restart by Josh. Bounded model calls keep expeditions honest while it stalls (template steps, pending steps).
- Home-laptop hermes gateway dark on ports 8377/9119/8642 at probe time (ping works); agent harvest currently rides the local p920 agent only. Librarian lane degrades honestly (~2min, LIBRARY_LOCAL_REPLY_TIMEOUT_S=60).
- M3-M6 (magic/feel): chalk-writing blackboard, figures breathe, page turns, scene sounds.
- Optional observability: day-books or the model-check panel could show measure-cap timeouts (they land in catalog errors rows).

Gotchas (carry forward):
- Headless Chrome here has NO WebGL — verify UI with Playwright + /usr/bin/google-chrome (--no-sandbox --disable-dev-shm-usage --disable-gpu); DOM-only checks above the WebGL throw are headless-testable. Playwright lives in /home/josh/.local/share/the-library/voice-env (system python3 lacks it). Don't name test scripts "inspect.py" (shadows stdlib).
- The browser_navigate tool only opens public sites — it can't reach 127.0.0.1:8765. Use Playwright headless.
- world.js is an ES module — top-level functions are NOT on window; use UI clicks.
- Runtime data under library/ and ~/.config/the-library/ is only written through the app's own APIs.
- Josh's parallel commits can land between fetches — after git reset --hard, run the boot smoke test (health + import) before trusting the pull.
- Env file: ~/.config/the-library/unsloth.env via systemd EnvironmentFile. Now clean: AUDIT=1, no rate-limit override. LIBRARY_MEASURE_TIMEOUT_S (45s default) tunes the measure cap.
- jobs.json is {"jobs": {id: {...}}}; idle topic text lives in payload.text; artifact in result.artifact; verdict in result.useful/useful_reason.
- The desk worker phase string can go stale ("Testing models and assigning panels" while idle) — don't trust it alone; trust journal prints + jobs.json + providers.json (checked/next/deferred + per-model error rows).

Josh's preferences: short replies; every claim backed by a tool call or citation; admit mistakes plainly; commit+push after each task; GitHub main only; no loose ends.
