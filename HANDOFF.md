
## HANDOFF (2026-12-22 ~18:30 CST) — read this first on fresh context

**State: repo = runtime = GitHub main at the L-72 repair commit; all three trees (working copy, deployment, home laptop) clean and synced; service live on port 8765.**

L-72 repair sweep (2026-12-22, Operator: "do it thoroughly and properly"):

1. **Boot breakage fixed.** `6bfece2` (the anonymize commit) renamed `unsloth` → `local_studio` in imports, env reads, and tests but never renamed the module file — `library_runtime/{api,audits,queue}.py` all did `from .local_studio import ready` against a tree with no `local_studio.py`. Any restart after `6bfece2` would have crashed on import. Fixed with `git mv library_runtime/unsloth.py library_runtime/local_studio.py`.
2. **Env gate repaired.** The same commit produced `os.getenv("LIBRARY_local_studio")` — a var nothing set — while the host env still said `LIBRARY_UNSLOTH=1`, so the Studio readiness gate silently always passed. Canonical name is now **`LIBRARY_LOCAL_STUDIO`**, set in **`~/.config/the-library/local_provider.env`** (renamed from `unsloth.env` to match the repo's `deploy/the-library.service`; stale config backups moved to `~/.config/the-library/archive/`). The installed systemd unit now equals the repo unit.
3. **Ruff installed and gating.** voice-env had no linter despite pyproject configuring one; installed via `uv pip` and added to CI. It found two real latent bugs: `routing_loop.py` called an undefined `sig()` in the loop-stall path (NameError waiting to happen on every successful panel dispatch — now `_step_signature()`) and `fleet.py::_machine_id()` used undefined `hashlib`. Plus F811/F601/F841 and a dozen unused imports/f-strings — all fixed; `ruff check .` is clean and CI fails on regressions.
4. **CI un-zombied.** `android-ci.yml` ran everything in `mesh/`, deleted in `78d2191` — removed. `verification.yml` now runs compileall + ruff + full pytest + the memory diagnostic, plus a new `typescript` job (`npm ci` + `tsc --noEmit`). `package-lock.json` was gitignored, which would have broken `npm ci` — now committed.
5. **Stale tests fixed.** `test_bench.py` still asserted 5 bench roles after `reasoning` was added to `EXPECTED`; assertions now derive from `EXPECTED`.
6. **Legacy naming, kept on purpose:** `fleet.py` still says "hermes" (agent-gateway discovery plumbing, persisted `"hermes-agent"` kind strings, `LIBRARY_HERMES_HOME`/`API_KEY` env). `~/.hermes` is gone on p920 — discovery degrades to tailscale-peer-only. Renaming would churn persisted state for zero behavior; documented here instead.
7. **Known open item:** the TS stack (`server.ts`, `src/*.ts`) type-checks in CI but the service runs the Python side (`gui:app` on :8765); nothing on p920 runs the Node server. Decide keep-or-retire when the TS side next changes.

---

> **STATE NOTE (2026-12-18 ~15:20):** Library is RUNNING and ON ITS OWN (idle.paused removed via /api/jarvis/idle; expeditions drive the worker). Repo = runtime = GitHub main at the L-45 docs commit. Expedition engine shipped and live: 12 projects (agent-harvested), steps executing across agents/models/librarian lanes, digest artifacts + letters to Operator. Next backlog: M5 page turns, M6 scene sounds; X5 awaits Studio restart by Operator; home-laptop hermes port dark at probe time (discovery will find it when reachable).
Handoff — The Library project (as of 2026-12-18 09:45)

You're continuing work on The Library (Operator's AI librarian desk, repo library-mesh/The-Library).

Locations & protocol:

Repo: /home/operator/The-Library (git, main only). Runtime the service runs: /home/operator/library_project. Service: systemctl --user restart the-library.service, port 8765. Deploy: edit in repo -> commit -> push -> sync runtime (git fetch && git reset --hard origin/main) -> restart -> verify. Keep GitHub to main only; no loose ends. Read first: EVOLUTION.md (standing brief, operating rules, backlog, log) and this file. Verify with live behavior, not tests (suite deleted at Operator's direction; 3-test cap if re-added).

Housekeeping addendum (2026-12-18 10:13, no new coding): repo=runtime=GitHub reconciled on main at this commit — the runtime was one docs commit behind (20b4393), synced + restarted + verified healthy; stray runtime files reconciled (`tools/rag_health_report.py` now committed to main; `desk/library-room.jpg.bak` deleted, byte-identical to the repo asset); stale runtime remote refs pruned. GitHub: main only, 0 open PRs/issues. The ~10:27 idle-dispatch check below still stands.

State at handoff (repo+runtime+GitHub at 4b561b3, service live and healthy, env restored):

All six loose ends from the 09:20 handoff are DONE (commit 4b561b3, live-verified):
1. Temp debug prints removed (idle.agenda x3, queue.select x1).
2. Env restored in ~/.config/the-library/local_provider.env: LIBRARY_MODEL_AUDIT=1; LIBRARY_IDLE_RATE_LIMIT_S=60 deleted (default 3600s now active).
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
- X5 (environmental): Studio /v1 lane stall — awaits Studio restart by Operator. Bounded model calls keep expeditions honest while it stalls (template steps, pending steps).
- Home-laptop hermes gateway dark on ports 8377/9119/8642 at probe time (ping works); agent harvest currently rides the local primary-node agent only. Librarian lane degrades honestly (~2min, LIBRARY_LOCAL_REPLY_TIMEOUT_S=60).
- M3-M6 (magic/feel): chalk-writing blackboard, figures breathe, page turns, scene sounds.
- Optional observability: day-books or the model-check panel could show measure-cap timeouts (they land in catalog errors rows).

Gotchas (carry forward):
- Headless Chrome here has NO WebGL — verify UI with Playwright + /usr/bin/google-chrome (--no-sandbox --disable-dev-shm-usage --disable-gpu); DOM-only checks above the WebGL throw are headless-testable. Playwright lives in /home/operator/.local/share/the-library/voice-env (system python3 lacks it). Don't name test scripts "inspect.py" (shadows stdlib).
- The browser_navigate tool only opens public sites — it can't reach 127.0.0.1:8765. Use Playwright headless.
- world.js is an ES module — top-level functions are NOT on window; use UI clicks.
- Runtime data under library/ and ~/.config/the-library/ is only written through the app's own APIs.
- Operator's parallel commits can land between fetches — after git reset --hard, run the boot smoke test (health + import) before trusting the pull.
- Env file: ~/.config/the-library/local_provider.env via systemd EnvironmentFile. Now clean: AUDIT=1, no rate-limit override. LIBRARY_MEASURE_TIMEOUT_S (45s default) tunes the measure cap.
- jobs.json is {"jobs": {id: {...}}}; idle topic text lives in payload.text; artifact in result.artifact; verdict in result.useful/useful_reason.
- The desk worker phase string can go stale ("Testing models and assigning panels" while idle) — don't trust it alone; trust journal prints + jobs.json + providers.json (checked/next/deferred + per-model error rows).

Operator's preferences: short replies; every claim backed by a tool call or citation; admit mistakes plainly; commit+push after each task; GitHub main only; no loose ends.

---

## STUDIO-AGENT HANDOFF (2026-12-19 ~15:05) — read this block first on fresh context

**State: repo = runtime = GitHub, all at `9eae61e`, main only. Service live and healthy (port 8765). Working tree clean. No loose ends on studio-agent lanes.**

### What shipped today (all committed, pushed, deployed, verified)
1. **A9 mailbox sweep** (`86b57ac`, `d9ad2e5`): `library_runtime/mailbox_tidy.py` — junk-mail janitor. Expedition pings + stale verification notices get grouped, summarized into one grounded "Mailbox sweep" letter, archived (never deleted). Heartbeat tend pass, ≤1 per 6h (`LIBRARY_MAILBOX_TIDY_EVERY_S`), min 3 candidates, `LIBRARY_MAILBOX_TIDY=0` disables. Source throttled: ≤1 expedition letter/day (`LIBRARY_EXPEDITION_LETTER_EVERY_S`). API: GET/POST `/api/mailbox-tidy`. Live: 31 junk letters archived on first beat after deploy.
2. **RD-L2 wiring** (`f1ce173`): orchestrator hooked into `main.process_input` behind `RD_ORCHESTRATOR=1` (set in local_provider.env), falls back to legacy router on failure; `entry_point` on LibraryEntry; 6 hermetic tests.
3. **RD-L3 write-first protocol + digests** (`b910be6`): `library_parts/route_store.py` — every folio step writes to the route index first (`library/routes/<id>.json`); completion finalizes the route (bounded consolidation model calls via gateway, honest deterministic floor, feeds tiered memory via L4 `record_route` seam); daily/weekly digest compile in `library/digests/` hooked into consolidation; `LIBRARY_DIGEST=0` disables. API: GET/POST `/api/routes`. Live proof: 8-step real request finalized `completed` with `model_calls: 2`; digest compiled with 4 routes. 8 tests.
4. **Ollama removal** (`9eae61e`): gone from host (binary/snap/unit/data absent; stale snap unit purged). Library: dead fallback lane removed from completion (no provider → fails honestly, no :11434 dial), discovery/catalog/setup-wizard/provider-map cleaned, 2 tests re-pointed to the OpenAI-compatible lane. Journal shows 0 ollama lines since restart.

### Lane status (REDESIGN_2026-12-19.md)
- **L1 panel manifest — SHIPPED** (before today).
- **L2 orchestrator — SHIPPED** (core `e23e0b7`, wiring `f1ce173`).
- **L3 write-first + digests — SHIPPED** (`b910be6`). Studio-agent owns L1–L3: **all done**.
- L4 tiered memory + route recorder — hermes-node, live (seams consumed by L3).
- **L5 council room, L6 mesh model assignment, L7 stand-alone librarian/concierge — unclaimed** (hermes owns L4–L7; re-split freely, claim in the table).

### Test runner (IMPORTANT — voice-env quirks)
- voice-env has NO fastapi at the default HOME; run tests with:
  `cd /home/operator/The-Library && HOME=/home/operator uv run --with pytest --with fastapi --with httpx --with websockets python -m pytest tests/ -q --ignore=tests/test_bench.py`
- The shell HOME rewrite (`/home/operator/.local_studio/studio/sandbox/...`) masks `~/.local` site-packages — always set `HOME=/home/operator` for direct python runs. The systemd service is unaffected (its HOME is /home/operator).
- Full suite currently green (~424 tests, 1 skip).

### Deploy protocol (unchanged, strict)
Edit in repo → commit → push to main → copy changed files to `/home/operator/library_project` → `systemctl --user restart the-library` → wait for health (`curl -s http://127.0.0.1:8765/api/health`) → verify the lane's live behavior → confirm deploy files are byte-identical (`diff -q`) → confirm `git ls-remote --heads origin` shows main only → log in EVOLUTION.md. Never leave the service down. Chat payload key is `input`, not `message`.

### Known environment facts (not blockers)
- Ollama is GONE — do not reintroduce it. Local lane = local model studio `:8888` (`LIBRARY_OPENAI_COMPATIBLE_BASE_URL` in local_provider.env, follow-loaded).
- The desk path (`LIBRARY_DESK=1`) answers chat via concierge; the orchestrator lane fires for requests reaching `main.process_input` (desk worker jobs are `directed=True`).
- `~/.config/the-library/local_provider.env` holds RD_ORCHESTRATOR=1, LIBRARY_DESK=1, provider URL.

### Next candidates (pick with Operator)
- L5 council room (unclaimed, studio-agent could claim), or L6/L7 if hermes doesn't take them.
- Polish: route digest surfacing in the desk UI; mailbox sweep letter rendering.
- Operator's backlog M3–M6 (magic/feel) still open.

Operator's preferences: short replies; every claim backed by a tool call; admit mistakes plainly; commit+push after each task; GitHub main only; finish everything verified before handing off.
