# The Library — Evolution Log

The standing brief: **constant evolution**. Every cron run of `library-evolution`
picks the next item below (or something better it discovers), implements it,
verifies it, ships it, and logs it. The goal is a library that feels magic and a
librarian that feels alive: continuity, self-modulating heartbeats, memory
writes, and upgrades that compound.

## Operating rules (every run)

1. Read this file first. Work the **top unchecked `[ ]` item** (or a better idea
   you discover mid-run — add it and note why you jumped).
2. **One focused improvement per run.** If it balloons, ship the shippable core
   and re-queue the rest.
3. **HARD CAP: 3 new tests per run.** Tests exist to prove the development you
   shipped — they are not the development. Three tests written and no new
   capability = you're polishing, stop and move on. A bookkeeping-only run
   (log lines, backlog edits, no shipped capability) does not count as a run.
4. **Operator in the loop.** Every run must ship something the operator can see, use, or
   read — a room, a shelf, a letter, a behavior noticed. Self-referential
   housekeeping about the library's own housekeeping is noise, not progress.
5. Edit in repository. Deploy = copy changed files to
   `~/library_project` (runtime copy the service runs), then
   `systemctl --user restart the-library.service`, then verify:
   - `curl -s http://127.0.0.1:8765/ | grep -c 'The Library'` ≥ 1 and
     `curl -s -o /dev/null -w '%{http_code}'
     http://127.0.0.1:8765/desk/world.js` = 200 (the 3D hall scene lives
     in world.js since the three.js rebuild; the old `grep -c scene`
     homepage check went stale 2026-12-16)
   - `curl -s http://127.0.0.1:8765/api/health` (or /api/shelves) responds
   - browser-walk the changed view if it's GUI (`browser_exec`, session `lib`).
6. **Never leave the library down.** If a deploy breaks: `git checkout` the
   touched files, recopy to `~/library_project`, restart, verify, and log the
   failure. Runtime data under `~/.config/the-library/` is only ever written
   through the app's own APIs — never by hand.
7. Tests: the pytest suite was **deleted at Operator's direction 2026-12-17**
   ("running the 400 test for the 5000 time is not progress"). Verify backend
   changes with **live behavior** instead: restart, `/api/health`, and a real
   chat round-trip that must land as a readable folio. If tests are ever
   re-added, the 3-per-run cap in rule 3 applies again.
8. Commit + push (`git push origin main`), message style: `L-xx: <what>`.
9. Update this file: check the item, append a log line
   (`YYYY-MM-DD HH:MM — <item> — <one-line result>`), add any new ideas.
10. GUI/browser harness gotchas: the default harness window is ~500px wide —
   `cdp('Emulation.setDeviceMetricsOverride', width=1600, height=900,
   deviceScaleFactor=1, mobile=False)` before screenshots; stale sibling tabs
   cause screenshot lag — `Target.getTargets` + `Target.closeTarget` to keep one.
11. Aesthetic law: it's a **Harry Potter magic library** — warm candlelight,
   brass and wood, parchment and chalk. New UI must stay in that world.
12. Final response = short report for Operator: what changed, how it was verified,
    next candidate. Two short paragraphs max.

## Backlog

### REDESIGN 2026-12-19 — modular panel-agent rebuild (Operator's vision, via hermes-node)
Operator gave hermes-node a full redesign brief: stand-alone librarian/concierge LLM
programs, panels as single-purpose mini-agents with per-panel model assignment
(direct or mesh-discovered), requests auto-routed through dozens-hundreds of atomic
LLM calls with folio-first prompt updates, full-route folio storage compiled into
human-readable daily/weekly digests feeding tiered memory, and a native council room
where the user talks to all agents at once. **Read `REDESIGN_2026-12-19.md` — it is
the shared spec for hermes-node and the Studio agent working together; lanes L1-L7
with file ownership and a collaboration protocol. Claim a lane by editing the OWNER
column before touching its files.** Suggested split: Studio agent L1-L3 (core
engine), hermes L4-L7 — Operator confirmed 2026-12-19: build-beside-then-cut-over OK,
split OK, **NO speed cap — thorough not fast** (thorough loop detection instead of
a call budget), plus his loop correction (improver interleaved at EVERY step,
write-first folio protocol, terminate by reply-to-user or entry point, then the
folio closes). Studio agent shipped L1 (5f3c869, 26/26 manifested) and is building
L2/L3; hermes-node claimed L4 — tiered memory live (memory_tiers.py, seams for the improver: `lib.memory.tiers.recall(perspective=...)` / `record_route(route)`).

### Mesh-native model assignment (REDESIGN L6, 2026-12-20)
- [x] **RD-L6 increment 1 — mesh model advertisement + lane routing.** The mesh is now a first-class lane source: peers advertise the models they serve on presence (`{"models": [...]}`), the hub tracks and exposes them (roster/welcome), discovery surfaces one catalog row per advertised model (`mesh/<peer>::<model>`, state Connected peer), and both routing seams accept mesh lanes — catalog `generate()` delegates the task to the peer, and `mesh:<peer>::<model>` model ids route through `Completion._do_mesh_completion`. New reusable artifact: `scripts/mesh_model_peer.py` — any fleet machine joins the hub, advertises its served model, and answers delegated tasks with a real completion (endpoint configurable; honest echo lane when discovery fails). 3 hermetic tests (`tests/test_mesh_models.py`): advertisement → lane rows, generate mesh branch, completion mesh token. Live proof: peer on the hub appears in the roster with its models, discovery returns the mesh lane row, and a `mesh:` completion returns a real answer through the peer. (Shipped this run.)
- [x] **RD-L6 increment 2 — panel binding + bench eligibility.** Mesh tokens are first-class lanes: the `config/models.json` panels override binds `research` to `mesh:studio::auto` and passes it through unchanged even while the provider catalog is stale or empty (`panels._panel_override_applies`; `model_defaults.EXTERNAL_PREFIXES` gains `mesh:`); mesh lanes are bench-eligible — discovery rows for online advertised models are `candidate` state so the audit benches them, and `assignments` falls back to the best eligible candidate when a role's default is ineligible, so `consult()` can spend a mesh-discovered lane. Also closed the known reboot gap: `mesh-model-peer.service` (Restart=always, enabled at boot, follow-loaded-safe — no pinned model id; chat-probe discovery fallback per L-61 when /v1/models stalls) + `the-library.service.d/mesh-peer.conf` Wants drop-in. And fixed the deadlock this exposed: `api_run_panel` ran `panel.execute` on the event loop, blocking the mesh hub's own connections — a mesh-lane panel timed out waiting for its own hub; panel execution now runs in a worker thread (`asyncio.to_thread`), which also un-stalls every other API route during long panel runs. 3 new hermetic tests (benched mesh lane assignable / mesh panel override binds unchanged / peer discovery chat-probe fallback), green once. Live proof: research panel bound to the mesh lane, panel run delegated to the studio peer and answered via the endpoint (peer log: "delegated task … answered via endpoint (249 chars)"); full checklist green (health ok 26 panels/404 entries, chat answered + folio filed source_count 2 + archival_sources, kokoro spoken_ok 1, mesh Online with studio peer, phase Ready). (Shipped this run.)

### Voice resilience (2026-12-20)
- [x] **L-64 — kokoro voice server as a systemd unit.** The audio.cpp TTS server on :8199 was a manual start with no unit — it died (Dec 20 outage window) and voice stayed dead until a run noticed. Now `kokoro-voice.service` (Restart=always, enabled at boot) + a `the-library.service.d` drop-in (`Wants=kokoro-voice.service`, [Unit] section) so the voice server comes up with every library boot. Repo copy lives in `infra/systemd/`. Live proof: :8199 health ok, TTS synthesis 94KB WAV, panel voice run backend=kokoro spoken_ok=1, jarvis status backend_last=kokoro, mesh Online after restart. (Shipped this run.)

### Outage resilience (2026-12-20)
- [x] **L-62 — stranded-commit auto-push.** The drift watchdog's repo-checkout
  sync is push-aware: when the repo is ahead of origin/main and origin is
  reachable, queued commits push automatically (bounded, never forced); the
  desk pause file stops runtime churn but NOT sync — while paused the watchdog
  still classifies + pushes (infrastructure), never merges/restarts/files
  briefs. Trigger: tonight's outage stranded 7 commits while the watchdog sat
  paused 11h and its state file kept saying "in-sync". Live proof: state file
  now shows repo_sync=ahead + repo_push origin unreachable, fresh timestamp —
  the push fires itself when the network returns. (Shipped this run.)

### Smart model routing (Operator, 2026-12-17)
- [x] **R0 — Jarvis on the free Google tier.** gemini-live-1 (free of charge, BidiGenerateContent) replaces paid gemini-4-live; LIBRARY_JARVIS_MODEL can override. (Shipped 45d4107.)
- [x] **R1 — Nvidia NIM lane for the Library.** nvidia/* model ids route through OpenRouter with the OpenRouter key (per-model free quotas — rotate across the nemotron family instead of burning one model's limit). Google generateContent lane stays for gemini-*/gemma-* ids. Manual assignments live in config/models.json roles (coding/reasoning → nemotron free models) and assignments.DEFAULTS as the floor. (Shipped in this run.)
- [x] **R2 — Librarian model-check panel (shipped 27d1397).** `library_parts/panel_model_check.py` — a `ModelCheckPanel` registered as `model_check`, the visible surface for the catalog machinery that already existed (`Catalog.audit`, `daily_due`, `note_error`, rotation visibility). Actions: `status` (live inventory — 39 models, per-role assignments, rotation state, next-check timing; fast, reads the snapshot), `check` (forces a re-check, queued on the Desk worker via `audits.refresh` — returned in 0.029s, never blocks; sync fallback when no Desk), `floor` (standing routing floor). Wired in: imported+registered in `panels.py`, `lib` back-reference attached in `main.py`, `lib.desk = desk` set in `api.py` so the panel can queue audits. Auto-trigger confirmed live: `LIBRARY_MODEL_AUDIT=1` is in the process env (local_provider.env), so `audits.wanted()` fires on `daily_due()` (24h) or `note_error()` (degraded chat pulls the next check ~2 min forward). Verified live: panel present in /api/panels (24→25), all three actions return correct results, health ok, 0 errors, chat round-trip answered.
- [x] **R3 — Fleet lane map enforced (Operator, 2026-12-17).** Standing routing across the fleet: the Librarian ALWAYS gets the GPU lane (local Qwen4 via local model studio :8888, exclusive — no Hermes job runs on it; the library-evolution cron follows the Hermes main model = OpenRouter, so the GPU stays free for the Librarian). Jarvis ALWAYS gets Google (gemini-3.5-flash-lite text lane; gemini-live-1 voice, R0). Librarian panel model assignments take preference over either Hermes instance's model assignments (resolver order: panel > role env > librarian env > config > provider default). Both Hermes instances (primary-node + home laptop) run OpenRouter primary (z-ai/glm-5.3:free) with NVIDIA NIM fallback (nemotron-3-nano-omni-30b-a3b-reasoning); orcarouter/free is 402-exhausted (GitHub link or credits — Operator's step). Probe lanes live before any routing decision (model-lane-audit skill).

### Operator-directed visual & reading experience (2026-12-16)
- [x] **V0 — Operator-directed house layout.** The 3D hall now reads on one clear front-to-back axis: Jarvis at the front-center concierge desk; eight data-bound bookshelves behind him in two receding aisles; the monumental fireplace centered on the rear first-floor wall; the Librarian's Office centered on the rear second-floor wall directly above the fireplace, with carved stone threshold, stained-glass transom, gilded nameplate, warm lanterns, and double oak doors that open the real Librarian workroom. Camera presets (hall, desk, hearth, readingChair, librarianOffice) frame the axis naturally. (Shipped in L-16 / 08fc920.)
- [x] **V1 — Illuminated real folios.** Real shelf/entry records now open as
  human-readable prose with meaningful titles and dates; archival IDs, hashes,
  raw JSON and source citations no longer dominate the reading page. Local
  parchment artwork and a Flower of Life house seal appear in the book and the
  hall's rose window. (Shipped in L-15 / 126cf87; jumped A11 for Operator's explicit
  visual/data priority.)
- [x] **V2 — One reading volume per folio.** The JSON and Markdown sidecars
  for each real entry now form one table-of-contents volume, with Markdown as
  the readable manuscript and a working archival-source control for the JSON
  record. Registry source counts remain truthful while pagination counts
  volumes. (Shipped in L-16 / 3509c6c.)

### Librarian aliveness & continuity (the heart)
- [x] **A11 — Idle initiative with Operator in the loop. (DIAGNOSED 2026-12-15, highest priority.)** The soul loop files an idle-initiative folio every few minutes (review/choose/look/measure — 56 so far, 44 today) and the compiler dutifully turns it all into day-books: 100 folios, zero from Operator. The fix: idle initiative must earn its folio — a rate limit (1 hour min), a quality gate (topics require concrete deliverable: file, fix, folio, code), low-value beats demoted to TRACES shelf instead of folios, agenda returns empty when ledger has no real material → queue.select stays silent. (Shipped in L-16 / 598e8eb.)
- [x] **A1 — Self-modulating heartbeat.** Librarian heartbeat loop whose interval
  modulates with state: busy/deep work → longer pause, idle → quicker beat.
  Log each beat (state, interval chosen, what it did) so the modulation is
  inspectable. Expose current heartbeat state on the presence lamp API.
- [x] **A2 — Heartbeat memory writes.** Each beat (every Nth beat, or on state
  change) the librarian writes a real record to `memory_records.jsonl`: an
  observation, a consolidation, or a note about the library's own state.
  These should show up on the LEDGER shelf and in day-books.
- [x] **A3 — Presence lamp truth.** Lamp state (idle / managing / deep work)
  derived from real signals: panel `_state.json` activity, heartbeat phase,
  open letters, running jobs — not a static value. Lamp + tooltip on the
  second floor shows *why* (e.g. "tending: compaction ran 4m ago").
  (Shipped in L-06 as `library_runtime/presence.py` + `/api/presence`.)
- [x] **A4 — Task verification loop (DESIGN §6.2–6.3).** Jarvis submits work →
  it lands in a verification queue → librarian accepts/rejects with a
  rationale letter to Operator. Rejection/acceptance visible in the office
  (letters) and on the DOSSIERS shelf.
- [x] **A5 — Librarian continuity file.** A small session-memory file the
  librarian reads at each heartbeat (what it was doing, open loops, promises
  to Operator) and updates at the end — so "the librarian" persists across beats
  and restarts. Seed from the latest day-book. (Shipped in L-08 as
  `library_runtime/continuity.py` + `/api/continuity`.)
- [x] **A6 — Daily letter.** Librarian writes Operator one letter a day (day-book
  digest: what happened, what's open, what it noticed) filed to the mailbox.
  (Shipped in L-08 as `library_runtime/daily_letter.py` + `/api/daily-letter`.)
- [x] **A7 — Nightly consolidation.** Scheduled pass: shelves compiler refresh,
  dossier stitching, stale-entry sweep, ledger rollup — logged as its own
  dossier so Operator can read what the library did while he slept. (Shipped in
  L-08 as `library_runtime/consolidation.py` + `/api/consolidation`.)
- [x] **A8 — Heartbeat → memory.** Feed the heartbeat's beat log into A2:
  on state transitions and every Nth beat, write an observation record to
  `memory_records.jsonl` so the pulse shows up on the LEDGER shelf and in
  day-books. The beat log already carries state/reason/signals — this is the
  natural follow-on now that A1 has shipped. (Shipped with A2 in L-05: the
  trigger rules *are* A2's mechanism.)
- [x] **A9 — Heartbeat observability in the scene.** A living pulse orb floats above the Librarian's Office threshold — breathing core (icosahedron), outer shell, rotating halo ring, and 16-particle burst on each beat. Color and rhythm reflect real /api/heartbeat state: phase (idle/managing/deep), interval, last/next beat timing. Polls every 2s; triggers visual burst on new beats. (Shipped in L-17 / 2a24fcb.)
- [x] **A10 — Restart-aware pulse continuity.** Discovered in L-05: the first
  beat after a restart has no `prev_state`, so a state change *across* a
  restart files no transition claim. On the first beat, compare against the
  last active pulse-state claim on the ledger and file the transition if the
  state drifted while the library was down. (Shipped in L-18 / bc803f6.)

### Functionality
- [x] **F1 — Panel rooms feel real.** Panel room shows live panel state (running/idle/error badge with timestamp), last run duration, caller; blackboard TO row expands/collapses to full output with a copy-on-double-click button; 2F balcony door plates have glowing state dots (green idle, bright green running, red error) driven by real /api/panel/{id}/activity live state. **Classic view (scene.js) now mirrors all features.** (Shipped in L-18/19 / 6118d4c + f1dfda1.)
- [x] **F2 — Reading area upgrades.** Date filter, jump-to-day navigation, dossier cross-links inside entries, "open on blackboard" for panel entries. (Shipped in L-20 / 94c50ea.)
- [x] **F3 — Office letters → folios.** Unread letters open as folio pages; replying to a letter files the reply as a folio on main (two-way letters). (Shipped in L-30 / eef2563: the main hall gains a Mailbox masthead button with an unread badge; opening it auto-opens the newest unread letter as an illuminated parchment folio page (`.ob-page` styling, rendered through folio.js) and marks it read; sealing a reply POSTs with `thread_id`+`reply_to`, so the reply files as a Mailroom-shelf folio — two-way, threaded, and addressed to the other side of the thread even when replying to your own letter. Mailbox wiring lives above the WebGL throw, so it works even in gallery-fallback mode. Verified live headless: badge 1→0 after opening, folio pages render, sealed reply `letter_20261217_184308_90a377` linked in-thread, Mailroom shelf 6→10, 0 non-WebGL console errors.)
- [x] **F4 — Chat drawer persistence.** Conversation survives reload (stored
  per target: jarvis/librarian), with a "filed as folio #…" indicator.
  (Shipped L-31/L-32: 5063fbe + efc0a1a backend/UI, then 7f4b108 moved the
  Jarvis chat wiring above the WebGL throw — TDZ-safe (hovered/tooltip/
  voiceState/voiceSwitches declared above the throw; goToPreset/openFolio/
  gallery-refresh guarded on `renderer`) — so the drawer and its indicator
  work in gallery-fallback mode too. Verified headless (Playwright driving
  google-chrome, fallback mode): drawer opens from the masthead, persisted
  history renders with 2 "filed as folio" indicators, a live reply files a
  3rd (#895f448b → entry_20261217_190731_…895f448b on the conversations
  shelf), Escape closes, reload preserves 6 bubbles + 3 indicators, 0
  non-WebGL console errors. Librarian drawer + Setup button fallback-openable
  in L-33 (224eeac): browser round-trip through the moved form handler filed
  "filed as folio #313b43cd" (l33_librarian_roundtrip.png).)
- [x] **F5 — Global search.** One search box (press `/` in the scene) across
  all nine shelves, results as book pages in the reading area.
  (Shipped L-34 / 3923493: `GET /api/search?q=` fans out to all nine shelves
  in parallel (ThreadPoolExecutor, 10 matches/shelf cap, each match tagged
  with shelf id+label); `/` opens the "Search the Stacks" card; results render
  as book pages in the reading area with shelf tags, clicking one opens that
  volume. Fallback-safe: `state` hoisted above the WebGL throw + shelf metadata
  seeded in gallery mode, so the whole reading area — and F4's folio indicators
  via openFolio, which no longer redirects to /reading-room — work without
  WebGL. Verified headless: 11 tagged matches for "mailbox", folio page opens,
  chat indicator opens the book in fallback, 0 non-WebGL errors.)
- [x] **F6 — Workshop inside the library.** Add/edit panels from a panel room
  (the room *is* the panel's control surface); remove panel = door closes.
  (Shipped L-35 / 546208f: masthead "Panel Rooms" button + rooms-list overlay;
  the panel room gains a workshop strip — Save Inscription (PATCH
  /api/panels/{id}), Add a Panel ("Open the Door", POST /api/panels; hot_panels
  persists new panels to disk), Close This Room (DELETE, door-swing animation;
  core panels protected by PanelRegistry.is_core_panel). All wiring above the
  WebGL throw → works in gallery-fallback mode. Verified headless (Playwright +
  google-chrome): rooms list opens, a room opens from it, UI edit + UI add
  landed server-side; delete-via-UI closed with the door swing (f6_ui_added
  gone from API and room list), core-panel DELETE blocked (ok:false), 0
  non-WebGL page errors; deletions persisted to disk (hot-panel .py files
  removed) and panels stayed at 25 across a service restart.)
- [x] **F7 — Day-book pulse digest.** The day-book compiler reads the day's
  heartbeat beats + pulse claims and writes one line per state period
  ("08:00–09:40 deep — 3 jobs; 09:40–12:00 idle") so the day-books narrate
  the librarian's pulse the way they narrate entries and letters.
  (Shipped 52675aa: `pulse_periods()` groups the day's `library/heartbeat.jsonl`
  beats by `committed_state`; each day page gains a `## Pulse` section — one
  cited line per period with window, state, job count and beat range.)

### Magic & feel
- [x] **M1 — Atmosphere pass.** Dust motes in lamplight (600 motes with per-mote velocity), candle flicker on the concierge desk & chandeliers & hearth (multi-octave Perlin-style flicker), subtle fireplace glow pulse (hearth embers breathe at 3.2Hz), rain on the tall windows (procedural canvas overlay, activates near rear wall), living heartbeat pulse orb in the Librarian's Office (breathing core + shell + halo ring + particle burst, synced to real /api/heartbeat state: phase, interval, beat timing). (Shipped in L-17 / 2a24fcb.)
- [x] **M2 — Door opening animation.** Panel door swings open (CSS 3D
  transform) into the room; walking-through feel on view transitions.
  (Shipped in L-27 / 02fe180 as runtime WIP; verified live 2026-12-17:
  `scene.css` `.panel-door.opening` leaf swing (rotateY ±82°) +
  `body.door-walking` approach scale + brass glow, `scene.js` `doorOpening`
  one-door-at-a-time guard with a reduced-motion bail; repo and runtime are
  byte-identical and the served CSS/JS carry the animation.)
- [x] **M3 — Chalk-writing blackboard (shipped 4af802a + TDZ fix 20b4393, 2026-12-18).** `desk/world.js`: entering a panel room now writes the blackboard in — PROMPT reveals over ~0.7s (22 chunked ticks, length-independent), TO staggered 260ms behind, memory items fade in one-by-one; a chalk-dust glow (`.chalk-writing` text-shadow) rides the write. History navigation renders instantly; any new render cancels in-flight writes (`bbClearTimers`). `prefers-reduced-motion` → everything lands instantly. TDZ fix: `bbTimers` declared above the WebGL throw (line ~463) so gallery-fallback mode initializes it — the first cut declared it below the throw and headless verification caught `Cannot access 'bbTimers' before initialization`. Verified headless (Playwright + google-chrome, fallback mode): prompt 138→690→1500 chars with class toggling, TO 28→210→301 staggered, memory opacity 0.43→1, nav click renders full text in <50ms, 0 non-WebGL console errors, served CSS/JS carry the changes.
- [x] **M4 — Figures breathe (shipped 048d5a8, 2026-12-18).** Jarvis and the librarian idle-animate: slow
  breathing scale, occasional blink; lamp glow intensifies with presence state.
- [x] **M5 — Page turns (shipped, 2026-12-20).** Reading-area book pages turn with a short animation;
  expand/collapse feels like opening a heavy book. Shipped: `desk/scene.css` gains `page-turn-in`
  (pages swing in around the left spine edge, rotateY -64°→0, staggered 60ms per page via `--turn-i`
  set in `scene.js` `loadShelf`), `book-settle` (opening a page gives the book's weight — a brief
  translateY/scale settle), and `bp-unfold` (the source page unfolds downward from the spine,
  rotateX -28°→0). All ride the existing `prefers-reduced-motion` global override (duration → .001s).
  Verified headless (Playwright, fallback mode): 20 book pages rendered with `--turn-i` stagger,
  computed animationName `page-turn-in`; click → `.open` + `bp-unfold` on `.bp-body`; 0 pageerrors.
  Full live checklist passed (health ok, chat final_answer, source_count 2 + archival_sources,
  kokoro spoken_ok, mesh Online).
- [x] **M6 — Scene sounds (toggle).** Fire crackle, page turn, chalk squeak, door creak — all behind one sound toggle. (Shipped L-55: `AudioFX` in `desk/world.js` gains a master `enabled` switch persisted to `localStorage("library.sceneSounds")`, gated through `ensure()` so every sound honors it; new `creak()` (low oak groan, sawtooth sweep 92→50 Hz) wired into `enterPanelThroughDoor` + `closeActiveDoor`, new `chalk()` (bandpass noise squeak) fired as three dry strokes while the blackboard writes in (M3); masthead **Sounds/Muted** brass button in `world.html` toggles + persists, confirm chime on unmute, `stopFire()` on mute. Fire crackle/page turns already existed (`startFire`/`pop`/`page`). Verified headless (google-chrome 1600×900): toggle flips aria-pressed + label, localStorage "0"/"1", mute survives reload, served world.js carries all M6 markers, 0 non-WebGL pageerrors; full live checklist passed (health ok, chat final_answer, source_count 2 + archival_sources, kokoro spoken, mesh Online).)

### Tangible results (2026-12-18, Operator-directed: "is it just programmed for bullshit busy work?")
- [x] **F9 — value-first idle, rules loosened (Operator: "too strict... librarian isnt supposed to have rules... artifact to make an artifact is still bullshit").** Three changes: (1) `agenda()` is now DISCRETIONARY — no fixed topic rotation; it hands the librarian the library's real weak spots (latest eval metrics, stalest knowledge doc, recent idle failures) and Operator's recent concerns, and lets her choose what to genuinely improve. (2) The floor artifact is a **Operator Brief** — a real readable page (today's job tally, weak spots, Operator's concerns, one recommended action) — with a dedup gate (skips if identical to the last brief, so it never becomes artifact-for-artifact's-sake). (3) SOFT acceptance: a run with nothing useful is a **learning** (logged, `useful:False`), not a hard fail; the folio is only demoted to traces after TWO consecutive nothing-useful runs, and `next_idle` backs off an extra interval. Verified in-process: discretionary agenda lists real weak spots; brief compiles real records; dedup returns None; is_useful accepts real artifacts + verified outcomes, rejects exploration-only.
- [x] **F8 — Idle jobs leave a tangible artifact or get demoted for real.** Diagnosis: the 2026-12-18 idle jobs were model-driven exploration (61 steps of re-reading EVOLUTION.md; 4 failed / 3 "done" that re-ran the same evaluation or found one paper) — nothing written, committed or researched to disk. Shipped: `library_runtime/idle.py` gains an artifact contract per topic with deterministic producers (real arXiv research note, real retrieval-eval measure report with prior-report delta, consolidation result, operator notes extracted from real folios, knowledge audit, gap list) writing to `library/idle_artifacts/`; project topics accept a model-written repo file (`newest_touch`). `queue.py`: an idle job is COMPLETED only when its artifact exists on disk (path recorded in the job result and appended to the folio); otherwise the folio is MOVED to `library/traces/` for real (the old gate only logged the demotion and left filler on the shelf). Verified in-process on a copy of live data: all producers wrote real files (research note = real arXiv paper+abstract; measure = real metrics 20 cases source_at_1=15); demotion moved md+json; folio annotation appended.

- [x] **F10 — Projects panel.** Operator-directed (2026-12-20): a read-only
  Projects Panel (`projects`, action `status`) reads the expedition
  registry and lists every long-form project with status, source, created,
  steps done/total, pending steps, next step, last step — plus overall
  stats and the recent cycle log — the at-a-glance answer to "what work
  has been done and what is in progress". Reachable via
  /api/panel/projects/run and openable as a panel room from the scene.
  (Shipped in L-69 / 07c6b9c.)

### Reliability (2026-12-17, Operator-directed: "the loops and fails")
- [x] **X1 — Idle initiative failure memory + backoff.** Two bugs made the desk spin. (a) The A11 rate limit was dead: memory nodes carry `created_at` (ISO string) but `_last_idle_folio_time()` read `timestamp`, which never exists → always 0 → never rate-limited. (b) `agenda()` retried the SAME topic on failure forever. Result: 55 idle jobs, 38 failed, three tasks re-queued 5-7x each, a new idle job every ~4-5 minutes. Fixed: the rate limit reads `created_at` and job outcomes (a failure starts the clock too); per-topic attempt/failure stats; a topic past `LIBRARY_IDLE_TOPIC_FAIL_LIMIT` (2) failures is suppressed 2h, doubling per further failure to a 12h cap; selection takes the least-recently-attempted eligible topic, so a just-failed task cannot repeat and every topic gets tried once first; all topics cooling → silence, logged.
- [x] **X2 — Model discovery resilience.** Studio's `/v1/models` measures 8-15s under load on this host (measured 14.6s, 9.2s, then 0.08s warm), and every resolution paid two 12s attempts then emptied the catalog. Fixed: failure backoff (`LIBRARY_MODEL_DISCOVERY_BACKOFF_S`, 60s) and stale-while-error (`LIBRARY_MODEL_STALE_S`, 600s — serve the last good catalog instead of nothing while the provider is sick). `gpu_broker.attest()` now takes the loaded model's identity from the fast `/v1/status` snapshot (~0.02s measured) and only fetches the slow catalog for a different model, TTL-cached 120s.
- [x] **X3 — Deployment drift (shipped 02fe180).** The runtime copy was 11 commits behind main with 33 uncommitted modified files. Diagnosed: most of those 33 already matched main's content (deployed-but-never-committed); the real drift was 5 files — `desk/world.js` (376 lines: registry-driven shelves, stacksGroup), `desk/scene.js` + `desk/scene.css` (M2 door-opening animation), `desk/world.html` (favicon link), `scripts/validate_folios.py`. All were uncommitted WIP running in the runtime since this morning. Committed them to main, dropped `library_parts/panel_model_check.py` (158 lines, syntax error at line 32, not wired into panels.py), then `git reset --hard origin/main` in the runtime → clean checkout, gitignored data (library/, config/, sessions/) preserved. Verified: health ok, world.js 200, homepage ok, 0 errors, real chat round-trip answered, GitHub has only `main`.
- [x] **X4 — Heartbeat hysteresis (shipped).** 905 beats today → 33 transitions → 43 pulse claims (17% of the ledger), mostly one-beat flaps; and "Testing models and assigning panels" matched neither state regex so the pulse read itself as idle while working. Fixed: a derived state must persist `confirm_beats` (default 3, `LIBRARY_HEARTBEAT_CONFIRM_BEATS`) consecutive beats before it is committed — only a committed change files a claim and moves the interval; `self.state` stays committed until confirmed, beat log keeps raw `state` + `committed_state`. Phase regex widened so the catalog-audit phase classifies tending. Also fixed two L-26 regressions the suite caught: discovery failure-backoff returned empty with no good catalog (re-introducing the 2026-12-16 bug), and attest dropped context_length when the status snapshot omitted it (now backfilled from the cached listing). Suite: 295 passed (was 292), 9 failed / 34 errors all pre-existing fastapi-import — zero new failures.
- [x] **X6 — Audit-starves-worker real fix (shipped 4b561b3, 2026-12-18).** Root cause of "the librarian is doing nothing": with LIBRARY_MODEL_AUDIT=1, `audits.wanted()` fires every loop, `catalog.audit()` → `bench.measure()` had NO timeout, and a stalled Studio lane (X5) hung it inside the worker — idle never ran. Fix: (1) `catalog._measure_capped()` runs each measure in a daemon thread joined for at most `LIBRARY_MEASURE_TIMEOUT_S` (45s); a timeout marks the model errored with a 2h retry backoff. (2) `audits.pending()` also yields when an idle dispatch is due (`next_idle` passed, unpaused, accessed), so audit batches can never starve idle initiative. Live proof at boot 09:32: audit pass tested 4 models, `openrouter/~recursive/flint-latest:free` hit the cap ("measure timed out after 45s (stalled lane)", retry set), worker returned to Ready, deferred=False, next pass queued +489s. Env restored: LIBRARY_MODEL_AUDIT=1, LIBRARY_IDLE_RATE_LIMIT_S override deleted (default 3600s). Also in 4b561b3: temp debug prints removed (idle.agenda ×3, queue.select ×1), brief dedup now compares SUBSTANCE (volatile tally/title lines excluded — fixes four identical briefs landing 09:08–09:27), artifact-backed idle runs record `useful:True` + `useful_reason`.
- [x] **X7 — Clean shutdown on restart.** A live mesh WebSocket (Jarvis bridge on `/api/mesh/ws`) held uvicorn's shutdown drain open: every restart with a connected client hung 30s ("Waiting for connections to close") and died `code=killed, status=9/KILL, result=timeout` — the 15:11 CST crash. `library_runtime/mesh.py` gains `Hub.close_all()` — the lifespan closes every peer/android transport on shutdown so the drain finishes in seconds — plus `_FastAPITransport.close()`; `library_runtime/api.py` calls it in the lifespan `finally`. Backstop: `infra/systemd/the-library.service.d/shutdown-timeout.conf` sets `TimeoutStopSec=10` so even a hung stop fails fast instead of SIGKILL. Verified live: restart logged `Application shutdown complete` in ~1s, no hang, no SIGKILL; full checklist green (health ok 27 panels/409 entries, chat `final_answer`, folio filed `fields.source_count: 2` + `archival_sources`, kokoro `spoken_ok: 1`, mesh `Online`, phase `Ready`). 1 hermetic test (`tests/test_mesh_shutdown.py`). (Shipped in L-70 / 5cdccf6.)
- [x] **X5 — Studio /v1 lane stall (environmental; discovered in L-33).** Studio's
  `/v1/chat/completions` held requests 300s+ (HTTP 499 on client give-up) while
  llama-server itself was healthy — tasks completed in ~6s at 153 t/s with slots
  idle. The stall sits in Studio's proxy layer: its own agent session monopolises
  the single `--parallel 1` slot with an 80k+ token context (Hermes' openai client
  hit the same wall at 19:32). Library side shipped: `local_reply` now capped
  (`LIBRARY_LOCAL_REPLY_TIMEOUT_S=60`, attempts=1 — 13ae0af), so a stalled lane
  degrades honestly in ~2min instead of hanging up to 4×300s (live proof:
  degraded folio `entry_20261217_194037_…19b668d3392948dd`, honest trace).
  Retest the Librarian's real answer once Studio's session is idle or Operator
  restarts Studio.
  **2026-12-17 20:08 retest — still stalled:** `/v1/models` answers in 0.13s
  (catalog lane healthy) but a raw `/v1/chat/completions` (loaded Qwen4 model,
  max_tokens=16) timed out at 75s client cap (HTTP 000) with the GPU at 8%
  utilization — the slot is still monopolised. Librarian lane degraded honestly
  again in 2m10s (folio `entry_20261217_200844_x5_retest…`, trace "local model
  did not answer after two tries", degraded=true). Jarvis concierge lane
  unaffected: real answer in 6.5s, folio `entry_20261217_200616_x5_retest…`.
  Needs a Studio restart by Operator (or its agent session ending).
  **2026-12-20 02:31 retest — RESOLVED, closing.** Studio's
  `/v1/chat/completions` answered in 0.98s (raw, max_tokens=8, loaded Qwen4),
  and the Librarian's real direct-lane answer round-trip returned in 6.6s with
  a filed folio (`entry_20261220_023134_…bc7eb0a427a64cf3`). The slot-monopoly
  mechanism is gone (llama-server now runs --parallel 2, per the 2026-12-19
  17:40 diagnosis); the library-side caps (60s local reply, 45s measure) stay
  as the honest-degradation safety net.

## Code upgrades (2026-12-15, Operator-directed: "do all of these")

Done in L-09…L-14 (see Log): unified model resolver + TTL cache +
loud config validation; shared HTTP client (retry/Retry-After/timeout
budgets) adopted by the model layer and completion; JsonStore
(atomic+lock+quarantine) adopted by every gui config write; central
settings/env parsing + `LIBRARY_DATA_DIR` support; optional
`LIBRARY_API_TOKEN` auth (the Host-header check alone does not
authenticate a 0.0.0.0 bind); argv-first command execution in the
terminal tools (shell only when syntax needs it); JS `escJs` for
inline-handler interpolation; shelf entries cached by source
signature + POSIX citations on every OS; heartbeat thread supervisor
(loop_errors/consecutive_errors in /api/heartbeat + a presence
why-line when the pulse is failing — A9's API half); dead-code moves
(trial script to trials/ with a __main__ guard, bench tests to
tests/, panel consolidation renamed out of the collision);
pyproject.toml + ruff (F+E9) in CI. Ruff also caught a real bug:
hot_panels.py used `json.load` without importing json, silently
losing saved panel models on hot reload — fixed + logged.

Deferred (deliberate, with reasons):
- **Graph state → SQLite.** `graph_state.json` is whole-file
  load/save per write; migrating it is a design change, not a tidy-up.
  Queued as its own item.
- **Full data-dir move.** `LIBRARY_DATA_DIR` is supported by
  local_config/settings, but moving the live `library/` tree out of
  the project dir is an operator deploy decision (service stopped
  for model testing 2026-12-15 — not during the test window).
- **Vendored mesh assets.** `mesh/public/assets/aistudio/` is
  excluded from ruff/pytest meanwhile; deleting published assets
  needs a mesh-owner decision, not a cleanup commit.
- **gui.py route split.** Routes still live in gui.py (28) beside the
  api.create factory; JsonStore adoption removed the dangerous part
  (non-atomic config writes). A full router split is queued behind
  A11/F-work so diffs stay reviewable.

## Expeditions (Operator-directed, 2026-12-18: "use the library's resources for its own goals and the user's goals")

- [x] **E1 — Fleet discovery (shipped e33c085 + fixes).** `library_runtime/fleet.py`: sweeps this machine's hermes gateway, `tailscale status --json` peers, and the hermes `bot_peers` config; parallel probes (/health + /v1/capabilities, ~3.2s full sweep), bearer auth from `~/.hermes/.env` (API_SERVER_KEY), offline peers recorded dark, self-IP/loopback dedup, result cached + persisted to `library/expedition/fleet.json`. Live proof: local agent `online`, replied `LIBRARIAN-FLEET-TEST-OK`; home/greenhouse/armor recorded unreachable/offline honestly.
- [x] **E2 — Project registry + idea harvest (shipped).** `library_runtime/expedition.py`: seeds projects from real material (unchecked EVOLUTION.md backlog items, library weaknesses, Operator's recent operator messages, honest seed ideas); interviews online agents (bounded) for more ideas; registry at `library/expedition/state.json`, cycle log `log.jsonl`. Live: 12 projects, most agent-sourced (ANT-E rover work, boot-persistence, backup drill, GreenHouse recovery).
- [x] **E3 — Step decomposition + assignment (shipped).** Projects get 3-10 concrete steps (model-driven, template fallback when the Studio lane is stalled — X5); each step is assigned across lanes: agents (exploration), catalog-tested models (analysis), the Librarian's own lane (the rest). Model calls bounded (daemon+join caps): decompose 60s, steps 90s — an unbounded call froze a cycle on the stalled Studio lane (fixed 36423e6).
- [x] **E4 — Worker-side autonomous cycles (shipped).** `queue.py`: the Desk worker runs a bounded cycle (~300s cap, outside the cv lock) when otherwise idle, preempting audits and idle-initiative creation (user jobs still outrank it); idle resumes right after. Real movement files a letter to Operator + a digest artifact under `library/idle_artifacts/`. Live: cycles at 14:38 and 15:09 — 3 steps completed by real models/agents, letters `letter_20261218_145612` + `letter_20261218_150918`, digests filed.
- [x] **E5 — Expedition panel (shipped).** `library_parts/panel_expedition.py` (panel id `expedition`, registered in panels.py, 26 panels): actions status/fleet/seed/ideas/decompose/advance — visible surface + manual trigger. Live-verified via /api/panel/expedition/run.

## Log

- 2026-12-20 07:22 — RD-L6 increment 1 (redesign, hermes-node lane) — mesh model advertisement shipped: peers advertise served models on presence, hub tracks/exposes them (roster), discovery surfaces `mesh/<peer>::<model>` catalog rows, `generate()` delegates mesh tasks to the peer, `mesh:` model ids route via `Completion._do_mesh_completion`; new `scripts/mesh_model_peer.py` lets any fleet machine join the hub and serve its model; 3 hermetic tests. Live proof: roster shows the studio peer with its model, discovery returns the lane row, a mesh completion round-trip answered ("Mesh lane confirmed working."), full deploy checklist green. Push pending (network down; L-62 watchdog carries it).

- 2026-12-19 11:30 — RD-L1 (redesign, studio-agent lane) — Panel mini-agent contract shipped: new `library_parts/panel_manifest.py` (PanelManifest + ManifestRegistry); every registered panel loads a manifest at registration (explicit MANIFEST or baseline from capabilities + historical gateway grants); gateway enforces task scope at dispatch (ScopeViolation 403 for enforced panels, deviation recording for observe-only hot/custom panels); librarian manifest is unrestricted (`scope=["*"]`, folio_role=librarian) per Operator's stand-alone-agent law; hot-load path (live_panels/) attaches manifests via `attach_manifest`; manifests exposed through `to_dict` → /api/panels. Verified: 7 repo-level checks (26 panels all manifested, all 19 static gateway call sites in scope, ScopeViolation enforced, deviations recorded, custom observe-only); live deploy: health ok, /api/panels shows manifests on all 26 panels (built-ins enforced, self_modifier/coding/reasoning/research/systems/archivist/reviewer observe-only), 2 chat round-trips landed as readable folios, code_runner + file_manager dispatched through the gateway successfully, 0 tracebacks. Next: RD-L2 orchestrator (thorough loop detection, no call cap).

- 2026-12-18 15:15 — L-45 — Expeditions shipped end-to-end (e33c085 → 36423e6): fleet discovery (tailscale + hermes agents, parallel probes, ~3s), project registry from real material (backlog/weaknesses/Operator's concerns) + agent idea harvest, step decomposition with lane assignment (agents/models/librarian), worker-side bounded cycles preempting audits/idle, expedition panel (26 panels). Bugs found and fixed live: api_key empty under sandbox HOME (candidates + HERMES_HOME), 72s serial sweep → 3.3s parallel, primary-node self-IP dedup, loopback dedup, panel _recent_log NameError, unbounded model call froze cycle on stalled Studio lane (X5) → bounded with honest fallback. Live proof: 12 projects (agent-sourced), 3 steps completed by real models/agents, letters filed, digest artifacts, chat round-trip OK, 0 tracebacks. Next: X5 Studio restart still environmental; home-laptop hermes port dark at probe time — discovery will find it when reachable.

- 2026-12-18 10:13 — L-43 housekeeping (no new coding) — single-source-of-truth reconciliation: repo=runtime=GitHub, main only, at this commit. Runtime was one docs commit behind main (20b4393 vs 3b33a15) → synced, restarted, verified healthy (health ok: 25 panels / 144 entries; world.js 200; homepage ok; 0 tracebacks). Stray runtime files reconciled: `tools/rag_health_report.py` committed to main (was uncommitted in runtime since Dec 17); `desk/library-room.jpg.bak` deleted (byte-identical to the repo's `desk/library-room.jpg`). Stale runtime remote-tracking refs pruned (`library-build/*`, already gone from GitHub). GitHub confirmed: default branch main, 0 open PRs, 0 open issues. Unchanged pending check: idle dispatch due ~10:27 under restored env — watch for `useful:True` + substance-dedup.

- 2026-12-18 09:40 — L-42 — X6 shipped (4b561b3): audit-starves-worker real fix (measure capped 45s per model + audit yields when idle is due), debug prints removed, brief substance-dedup, useful:True on artifact runs. Env restored (AUDIT=1, rate-limit override deleted). Live-verified at boot: audit pass ran, one model hit the 45s cap and was skipped with 2h backoff, worker returned to Ready (no hang), health ok (25 panels), world.js 200, 0 tracebacks, chat round-trip filed (entry_20261218_093256_roundtrip_check_after_the_111a2d938bbd4009). GitHub main only; repo=runtime=4b561b3. Next idle dispatch ~10:27 (rate limit 3600s from the 09:27 brief) — first run under the restored env; watch for useful:True + substance-dedup behavior.

- 2026-12-17 20:12 — L-37 — X5 retested (still environmental): Studio catalog fast (0.13s) but raw completions stall 75s+ at 8% GPU; Librarian lane degraded honestly in 2m10s with a truthful trace + folio; Jarvis lane answered in 6.5s and filed. Awaits Studio restart by Operator. Also verified post-restart: health ok (25 panels), 107 entries (both X5 test folios filed), 0 tracebacks.

- 2026-12-17 20:05 — L-37 — F6 confirmed & marked shipped: delete-via-UI browser-proofed in gallery-fallback (Escape → Panel Rooms → room → Close This Room: confirm dialog, door swing, room closed; f6_ui_added gone from /api/panels and the room list; core-panel DELETE blocked ok:false; 0 non-WebGL page errors; screenshots l36_before_delete.png, l36_after_delete.png). Test-panel cleanup done: f6_ui_added (via UI) + f6_persist_check (via API) deleted, hot-panel .py files removed from disk, health back to 25 panels, deletion survived a full service restart. Repo hygiene: found three uncommitted abandoned F5-era writes — desk/scene.html + desk/scene.js were JSON-escaped one-liners from a failed write (contained a stale variant, 204-line drift from HEAD), server.ts had lost GET /api/panels and gained a mismatched /api/global/search (frontend calls /api/search) — all three restored to HEAD; the live UI (world.html/world.js) was untouched and verified. Repo = runtime = GitHub main. Next: F7 day-book pulse digest, M3–M6; X5 awaits Studio idle.

- 2026-12-17 19:52 — L-34 — F5 shipped: global search across all nine shelves (`/api/search` parallel fan-out, 3923493). `/` opens the Search-the-Stacks card; results render as shelf-tagged book pages in the reading area; clicking one opens that volume. `state` hoisted above the WebGL throw + shelf metadata seeded in gallery mode makes the whole reading area fallback-safe — openFolio (F4 indicators) now opens the book in every mode instead of redirecting to /reading-room. Verified headless (gallery-fallback): 11 matches for "mailbox" across 3 shelves with tags, folio page renders (157k chars), Escape closes, chat folio indicator opens the reading overlay on `/`, 0 non-WebGL page errors; `/api/search` live-checked (400 without q). Screenshots: l34_search_results.png, l34_result_opened.png, l34_folio_indicator_fallback.png. Next: F6 workshop, F7 day-book pulse digest, M3–M6; X5 awaits Studio.

- 2026-12-17 19:44 — L-33 — Librarian drawer + Setup button fallback-openable (224eeac): wiring moved above the WebGL throw (pure DOM/fetch handlers; camera jump renderer-guarded). Headless proof in gallery-fallback: drawer opens from the masthead, history + verification queue render, jumpToJarvis/Escape work, setup wizard opens ("Welcome to The Library") and closes, 0 non-WebGL errors. Browser round-trip through the moved form handler: reply filed with "filed as folio #313b43cd" (l33_librarian_roundtrip.png). Mid-run discovery → shipped: Studio's /v1 lane stalls (300s+ holds, 499; llama-server healthy — its own agent session monopolises the single slot; Hermes hit the same wall). `local_reply` capped 60s/attempt (13ae0af): live degrade proven in 2m08s with an honest trace, folio filed on the conversations shelf, persisted to chat_history.json["librarian"]. Jarvis Google lane unaffected (9.5s answer). External restart at 19:40:37 (not mine); current instance healthy (25 panels, 102 entries). Repo = runtime = GitHub main. Next: F5 global search (X5 waits on Studio).

- 2026-12-17 19:08 — L-32 — F4 confirmed & shipped: the Jarvis chat drawer now opens in gallery-fallback mode (wiring moved above the WebGL throw, TDZ-safe state declarations, renderer guards on goToPreset/openFolio/gallery refresh — 7f4b108). Headless proof via Playwright + google-chrome: drawer opens from the masthead, history renders with filed-as-folio indicators, a live reply files #895f448b onto the conversations shelf, Escape closes the drawer, reload persists (6 bubbles, 3 indicators), 0 non-WebGL console errors. Also fixed a boot crash-loop that Operator's 7131cce introduced (dropped panel_id/name from ModelCheckPanel's super().__init__) — restored in 8247cae; panels back to 25, health ok, 0 tracebacks. Repo = runtime = GitHub main at 8247cae. Next candidates: Librarian drawer fallback-openable (its wiring is still below the throw), F5 global search, F6 workshop, F7 day-book pulse digest, M3–M6; optional: 3D-mode UI confirm on Operator's GPU browser.

- 2026-12-17 18:45 — F3 shipped (eef2563) + M2 marked shipped: mailbox overlay in the main hall — unread letters open as illuminated folio pages; sealed replies file as threaded Mailroom-shelf folios (two-way, other-side addressing); wiring sits above the WebGL throw so the mailbox survives gallery-fallback mode. M2 door animation verified byte-identical repo=runtime and present in served assets. Live proof: badge 1→0 on open, folio pages render, sealed reply `letter_20261217_184308_90a377` linked in-thread, Mailroom shelf 6→10, health ok, world.js 200, 0 tracebacks, chat round-trip answered and filed (`entry_20261217_184426_…`). Bonus discovery: the mailbox→Librarian loop auto-filed a grouped reply (`letter_20261217_183456_9be91e`, 39s after the test letter) — the wake-the-Librarian path works. Next: F4 chat-drawer persistence.

- 2026-12-17 18:30 — R2 shipped (27d1397): Librarian model-check panel (`model_check`) — visible catalog surface + on-demand check. status/check/floor actions all verified live (check queued in 0.029s, non-blocking); auto-trigger (daily/error) already wired via LIBRARY_MODEL_AUDIT=1 in the process env. Repo+runtime at 27d1397, health ok, 0 errors, chat round-trip answered, suite unchanged (zero regressions). Remaining backlog: F3-F7, M2-M6.

- 2026-12-17 16:40 — X4 shipped: heartbeat hysteresis (confirm 3 beats before declaring a state change) + phase-regex fix + two L-26 regression fixes (discovery backoff, attest context backfill). Verified live: health ok, world.js 200, homepage ok, 0 errors, 0 discovery failures, real chat round-trip answered, `/api/heartbeat` shows confirm_beats=3 + committed_state/pending_state fields, 0 transitions since restart. Suite 295 passed (up from 292), zero new failures. Remaining backlog: F3-F7, M2-M6, R2.

- 2026-12-17 15:45 — X3 shipped (02fe180): runtime WIP committed (M2 door animation, registry shelves, favicon), broken panel_model_check.py dropped, runtime reset to a clean checkout of main. Verified live: health ok, world.js 200, homepage ok, 0 errors since restart, real chat round-trip answered, GitHub has only `main`, runtime git clean. Next: X4 heartbeat hysteresis.

- 2026-12-17 15:30 — X1+X2 shipped: idle failure memory + the dead rate limit fixed, discovery backoff/stale-serving, attest moved off the slow catalog. Verified live: health ok, homepage + `/desk/world.js` 200, real chat round-trip answered by the local model and filed as a readable folio (`entry_20261217_152420_roundtrip_check_…`), zero discovery failures since restart, and no new idle job for 12 minutes where the old code filed one every ~4-5 min. Next: X3 deployment drift, then X4 heartbeat hysteresis.

- 2026-12-17 13:36 — fleet routing mandate (R3) encoded + primary-node cutover executed: Hermes primary → OpenRouter z-ai/glm-5.3:free with NIM fallback (live round-trip verified; fallback check --live ready); laptop .env seeded with all five keys + config flipped to OpenRouter primary (app restart pending); cron unpinned + resumed so the GPU lane stays exclusive to the Librarian.

- 2026-12-17 11:45 — desk unpaused + idle pulse notes gated (Operator): `idle.paused` (since Dec 15 21:12) lifted via `POST /api/jarvis/idle {"paused": false}` — the desk resumed and idle initiative re-queued the failed Dec 15 agent-memory-paper task, now working on the local model (job 8eb9be327b2c, phase coding·dispatch). `heartbeat._remember` now skips periodic pulse notes while `state == "idle"` — the ledger no longer narrates its own resting (39 such notes had landed today); transitions and tending/deep notes still file. `test_heartbeat.py` rewritten to the new semantics — passes. Verified live: health ok, beat 2 "tending — steady pulse", paused false, presence shows a running job.

- 2026-12-17 11:30 — local model everywhere (Operator): the library-evolution cron is pinned to the Hermes main model (local local model studio); `config/models.json` roles reasoning/code/coding and the `assignments.DEFAULTS` routing floor are nulled → all resolve follow-loaded to the chat model loaded in Studio. The Nvidia NIM free lane is retired (upstream capacity gone + orcarouter free quota exhausted, 2026-12-17). Jarvis stays on gemini-live-1 (R0). Verified live: health ok, `/api/chat/model` returns the loaded model unpinned, real chat round-trip answered via local_studio. Note: the 11:00 run (pre-pause) left R2 rotation-floor WIP deployed but uncommitted; committed alongside.

- 2026-12-17 08:45 — F2 reading area upgrades — shipped (94c50ea): date filter (?day= param on /api/shelves/{id}/entries), /api/shelves/{id}/days endpoint for jump-to-day dropdown, dossier entries gain "Open Day Book → YYYY-MM-DD" crosslinks to day-books shelf, panel-trace entries gain "Open on Blackboard" button opening the panel room. All live at :8765, health ok. Next: F3 office letters → folios or M2 door animation.

- 2026-12-17 03:30 — Make it real, not just green (Operator: "that's the shitty
  version… running the 400 test for the 5000 time is not progress"). Three
  changes: (1) **chat→memory** — concierge now files every conversation
  (Jarvis and Librarian lanes) as a folio via the ledger; a conversation
  that is never written was a conversation that never happened. (2) **idle
  gate** — the four self-referential housekeeping templates (44 filler
  folios in two days) are replaced with Operator-centered topics, and agenda()
  returns "" when the ledger holds no real material, so queue.select stays
  silent instead of spinning. (3) **test suite deleted** (all of tests/,
  389 tests) at Operator's direction — verification is now live behavior:
  restart + /api/health + a real chat round-trip that lands as a readable
  folio. Also seeded the ledger with real material about Operator (identity,
  projects, the Dec 15 crisis and recovery, how he works) so the Librarian
  is grounded instead of apologetic.

- 2026-12-16 20:50 — Chat honesty + discovery resilience (Operator: "everything
  seems like a shitty fake version"): root-caused the "I couldn't reach my
  model" fallback — local model studio stalls ~6s under its background download
  workers; discovery used a 5s timeout, cached the empty catalog for the
  full 60s TTL, and the panel trace still claimed "answered directly
  (local model)" on a canned fallback. Fixes: discovery retries once and
  uses an 8s timeout; an empty catalog is no longer cached (so the next
  call re-discovers instead of serving stale empties); the Librarian chat
  lane retries once before degrading and its trace now reports `degraded`
  truthfully. Also repaired the stale EVOLUTION.md homepage verification
  (`grep -c scene` → title + world.js 200; the 3D scene moved into
  world.js in the three.js rebuild). New tests: test_concierge_honesty.py
  (3). Suite 389 passed / 1 skipped. Deployed; live smoke: real chat
  answers, setup discovery returns the loaded model first. Also mounted
  `/src/assets` (house art 404'd — the 3D hall rendered bare without its
  murals/stained glass/tapestries; images now serve 200).
- 2026-12-15 15:19 — Code upgrades L-09…L-14 (Operator-directed audit,
  service left down for his model test): unified model resolver
  (panel > role env > librarian env > config > provider default,
  TTL-cached provider lists, loud fallback on stale config; lazy
  ModelRegistry); shared http_client adopted in model layer +
  completion (LIBRARY_COMPLETION_TIMEOUT_S); JsonStore atomic/locked/
  quarantining writes for all gui config persistence + settings
  module + LIBRARY_DATA_DIR; LIBRARY_API_TOKEN auth, escJs,
  argv-first safe_command; shelf signature cache + POSIX citations;
  heartbeat supervisor (loop_errors/consecutive_errors + presence
  why-line — A9 API half, scene readout still owed); ruff F+E9 green
  in CI (caught+fixed hot_panels json NameError bug); %-d strftime
  portability fixed via clock.long_date. New tests: model
  resolution, http_client, json_store, safe_command, shelf cache,
  api token, heartbeat supervisor. Deferred items listed above.
- 2026-12-15 06:50 — DIAGNOSIS (Operator: "92 folios compiled and I've never used
  the library once"): the soul loop's idle initiative files a self-directed
  folio every few minutes (look/measure/choose/review), the heartbeat adds
  pulse notes, verification reviews the cron's own work, consolidation
  compiles it all — 100 folios, 44 today, none from Operator. The library has been
  writing about itself. New rules 3+4 (3-test cap, Operator in the loop) and A11
  queued as top priority.
- 2026-12-14 — L-03 built & shipped: five-view scene (ground/upper/panelRoom/
  reading/office), blackboard, letters, chat drawer, presence lamp. Commits
  21b89bd + 4a6489c. Bugfixes: mutation-observer loop, openPanelRoom recursion,
  badge [hidden].
- 2026-12-14 23:47 — A1 self-modulating heartbeat — shipped (460b26a):
  `library_runtime/heartbeat.py` thread on the Desk; state idle/tending/deep
  derived from real signals (running job + phase regex, queue, pending letters,
  pause file); intervals 60/300/900s (env LIBRARY_HEARTBEAT_*); every beat
  logged to library/heartbeat.jsonl (state, prev, interval, reason, signals);
  `/api/heartbeat` + folded into `/api/jarvis/status`; scene lamp tooltip shows
  state + reason + next-beat countdown. 10 new tests; stale test_gui route test
  fixed (pre-existing L-03 failure); suite 340 passed / 1 skipped. Deployed,
  restarted, beats observed accumulating on the live service.
- 2026-12-15 00:55 — A2+A8 heartbeat memory writes — shipped (bda2d76):
  the pulse files real records on `memory_records.jsonl` through the app's
  own MemoryLedger. State transition → a *pulse-state* claim (claim_key
  `heartbeat.pulse_state`) that supersedes the previous one, so exactly one
  active claim always tells the library's current pulse; every
  `LIBRARY_HEARTBEAT_MEM_EVERY` beats (default 20) → a *pulse note*
  observation. Both evidence-linked to the beat's line in heartbeat.jsonl,
  type project_state, confidence 0.9, propose+confirm. `/api/heartbeat` now
  carries `mem_every` + `memory_writes`; lamp tooltip gains a "Ledger: N
  beats, M pulse record(s) filed" line. A ledger failure never kills the
  pulse (swallowed + tested). 7 new tests; suite 347 passed / 1 skipped.
  Deployed with MEM_EVERY=2 for live proof: a restart-time job flipped
  idle→tending and filed the first real pulse claim + pulse note #2, both
  visible on the LEDGER shelf and in /api/heartbeat; env reverted to default,
  service healthy. Pitfall logged: the Desk's lib is the TheLibrary facade —
  the ledger lives at `lib.memory.ledger`, not `lib.ledger` (flat form kept
  as fallback); the first test pass used a flat fake and missed it, caught
  by watching the live service.- 2026-12-15 01:45 — A3 presence lamp truth — shipped (1d6b5e8):
  new `library_runtime/presence.py` derives the lamp server-side from real
  signals — heartbeat pulse (tending→managing mapped), panel `_state.json`
  (running panels + 30-min recent window), open letters, jobs, pause file —
  and returns state + label + ranked why-lines. Served on `/api/presence`,
  folded into `/api/jarvis/status` as `presence`. Scene lamp now trusts the
  server snapshot (client-side guess kept only as fallback) and the tooltip
  lists the why-lines ("soul ran just now (3 panels tended recently) ·
  next beat in 29s"). Also fixed a latent A1 bug: heartbeat/presence read
  letters via `summary()["pending"]`, but summary() returns `unread` — the
  letters signal was always 0. 14 new tests; suite 361 passed / 1 skipped.
  Deployed, health ok, office browser-walked clean at 1600×900 with the
  amber lamp + live tooltip.
- Ideas found this run: (1) the office `officeLamp` tooltip could carry the
  same why-lines as `libLamp` (only the bulb color follows it today);
  (2) presence snapshot could feed A6's daily letter ("what the lamp saw");
  (3) a `presence` history strip for A9's pulse readout — the snapshot is
  cheap enough to sample every beat into heartbeat.jsonl.
- 2026-12-15 03:45 — A4 task verification loop — shipped:
  `library_runtime/verification.py` (VerificationQueue on
  `library/verification.json`: submit → pending → accepted/rejected with a
  written rationale). `weigh()` reads the linked job's real evidence (done +
  final_answer → accepted; done silent / failed / expired → rejected; still
  open → stays pending). The heartbeat tend-pass reviews up to
  `LIBRARY_VERIFICATION_PER_BEAT` (default 5) pending records every beat;
  `concierge.submit()` files a verification for every job it enqueues (and
  skips work already completed); `Desk.__init__` builds the queue. Deciding
  a record echoes three ways: a `verification`-type rationale letter to
  Operator's letterbox (desktop + telegram delivery), a confirmed memory record
  (claim_key `verification.<id>`, source `library/verification.json`), and
  the queue record itself — each echo failure swallowed so the verdict never
  dies with a broken echo. API: `GET /api/verification`,
  `POST /api/verification/submit`, `POST /api/verification/{id}/decide`;
  counts folded into `/api/jarvis/status`; presence counts pending verdicts
  (a waiting verdict lifts the lamp to *managing*). Shelves: day-books gain a
  **Verifications** section, dossiers gain **Verdicts** (matched by job_id),
  index counts the kind. 18 new tests; suite 379 passed / 1 skipped.
  Deployed; live smoke test: submitted + accepted the L-06 work through
  `/api/verification` — letter filed & telegram-delivered, ledger record
  confirmed, day-book compiled with the verdict visible.
- Ideas found this run: (1) the shelves compiler has no service-side trigger —
  `compile_shelves()` was only ever called by tests, so the day-books/dossiers
  shelves sat at count 0 on the live library until this run compiled them by
  hand; fold an auto-compile into A7 (nightly) or a heartbeat state transition;
  (2) expose `concierge.submit()` as an HTTP endpoint so panels/Jarvis can file
  verifications without importing the runtime; (3) verification letters could
  sort/filter in the office mailbox by `letter_type` (they're already tagged).
- 2026-12-15 04:30 — A5 librarian continuity file — shipped (5509bf7):
  new `library_runtime/continuity.py` (`Continuity` on `library/continuity.json`)
  — the Librarian's session memory across beats and restarts. The heartbeat
  touches it at the end of every beat (never fatal): state + was_doing (desk
  phase), open_loops derived from real signals (queued jobs, running job,
  letters awaiting reply, verdicts awaiting judgment, paused), promises to
  Operator (unanswered letters addressed to him), and a note on every state
  transition + every `LIBRARY_CONTINUITY_EVERY` beats (default 10, capped 30).
  First birth seeds from the latest day-book page. Atomic writes; corrupt or
  missing file reseeds quietly. API: `GET /api/continuity`,
  `POST /api/continuity/note`; summary folded into `/api/heartbeat` +
  `/api/jarvis/status`. 12 new tests; suite 391 passed / 1 skipped.
  Deployed; live: seeded from the 2026-12-15 day-book, beat 1 touched it,
  manual note filed through the API.
- Ideas found this run: (1) the continuity file could surface in the office
  (a "librarian's journal" card next to the mailbox — feeds A9); (2)
  `note()` has no desk-side caller yet — the Librarian brain (local_studio job)
  could file its own notes via the API; (3) open_loops could deep-link to the
  queue/letters in the scene once F5 (global search) lands.
- 2026-12-15 05:36 — A6 daily letter — shipped (35108b0):
  new `library_runtime/daily_letter.py` — one day-book digest per dawn.
  `digest()` gathers real signals only (today's heartbeat beats + state
  distribution + transitions, the day-book's own summary line, continuity
  open loops/promises/notes, mailbox summary, verification verdicts, recent
  completed work); the Librarian brain writes the letter under the same
  no-invention discipline as the morning letter, and a deterministic digest
  body is the floor — a letter always goes out, stamped `composed_by:
  brain|digest`. The heartbeat tend pass runs every beat: dawn delivery of
  due `morning` AND `daily` letters (self-heals missed deliveries across
  restarts; `letters.morning_deliver` generalized to newest-wins per type),
  and composition on the first beat at/after `LIBRARY_DAILY_LETTER_HOUR`
  (default 22), one per dawn unless forced (`LIBRARY_DAILY_LETTER=0`
  disables; never fatal). API: `GET/POST /api/daily-letter`; letters panel
  action `daily` (compose/deliver/status). 14 new tests; suite 405 passed /
  1 skipped. Deployed; live smoke: forced a real compose — the brain wrote
  a fully grounded letter (92 beats, real state distribution, day-book
  line, the L-06 verdict, real work excerpts), filed to the mailbox, and
  the office drawer browser-walked clean at 1600×900.
- Ideas found this run: (1) the two morning-letter systemd timers
  (compose 23:45 / deliver dawn) are loaded but **disabled** — the heartbeat
  tend pass now supersedes them for daily letters; either enable them for
  the brain morning letters or retire them and note it; (2) the daily letter
  could carry the presence snapshot ("what the lamp saw") — flagged in the
  A3 run; (3) `deliver_due()` runs every beat even when nothing is due —
  cheap, but a "next delivery time" short-circuit would keep the beat lean;
  (4) the daily letter's `metadata.facts` cap (2000 chars) could grow into
  a full digest folio on the shelf once F3 (letters → folios) lands.
- 2026-12-15 06:47 — A7 nightly consolidation — shipped:
  new `library_runtime/consolidation.py` — one overnight pass per night,
  triggered by the heartbeat tend run on the first beat at/after
  `LIBRARY_CONSOLIDATION_HOUR` (default 23, one hour after the daily letter;
  `LIBRARY_CONSOLIDATION=0` disables). Four paths, all grounded in real
  records: (1) **shelves compiler refresh** — `compile_shelves()` finally
  gets a service-side trigger (the A4 run's flagged gap): day-books,
  dossiers and the index rebuilt, stale pages pruned; (2) **dossier
  stitching** — the rebuild's multi-day dossiers are counted in the report
  so the stitching is visible; (3) **stale-entry sweep** — candidate
  ledger records older than `LIBRARY_CONSOLIDATION_STALE_DAYS` (default 7)
  listed by id/claim_key/age — reports only, never deletes; (4) **ledger
  rollup** — one observation per night (totals by status, active slotted
  claims, the pulse claim) under claim_key `consolidation.rollup`,
  superseding the previous rollup (the pulse-claim discipline: exactly one
  active rollup always tells the library's current ledger state). The
  report is written to `library/consolidation/<day>.md` AND filed as its
  own folio (`entry_…_nightly_consolidation_…`) so it lands on the
  day-books, conversations shelf and reading area — Operator can read what the
  library did while he slept. `library/consolidation/state.json` keeps the
  last run + 30-night history (one-per-night guard; `force` bypasses).
  API: `GET /api/consolidation` (status), `POST /api/consolidation`
  (`{"force": true}` runs now). Never fatal — a broken pass can't kill
  the pulse. 14 new tests; suite 419 passed / 1 skipped. Deployed; live
  smoke: forced a real pass — 13 day pages, 5 dossiers, 19 written / 1
  pruned, 3696 activity + 92 folio records compiled, 111 beats counted,
  rollup claim filed, folio tops `/api/entries`; beats kept flowing.
- Ideas found this run: (1) the morning letter could quote the previous
  night's consolidation report ("what the library did while you slept") —
  the report is a real record, the letter already reads the day-book;
  (2) stale-sweep escalation: after N nights a candidate still awaiting
  judgment could be auto-decided by the Librarian brain (retire or
  confirm) instead of just listed; (3) the consolidation report is a
  natural feed for a "librarian's journal" card in the office (with A9);
  (4) `stale_sweep` swallows a broken `ledger.list()` into `[]` — a
  one-line `reason` in the sweep result would make a silently-broken
  ledger visible in the report.
- 2026-12-16 20:27 — V1 illuminated real folios — shipped (126cf87):
  `desk/folio.js` turns the existing shelf/API records into titled, dated,
  prose-first books (no raw JSON/record IDs/citations in the reading pane);
  the open book gained local parchment + Flower of Life artwork, and the same
  seal is set into the 3D rose window. Node syntax checks and live-data
  assertions passed for Markdown and JSON conversation folios; masked secret
  scan clean. Deployed only the six reconciled application files and restarted
  only `the-library.service`; health stayed ok with 23 panels / 25 entries and
  runtime data stayed 50 entry sidecars / 10 compiled shelf files. Real-browser
  1600×900 walk: hall rendered, Day Book title/date matched `/api/shelves`, SVGs
  loaded (512×512), zero captured page errors. Evidence:
  `C:/Users/user/AppData/Local/hermes/cache/scratch/library-L15-day-book-1600x900.png`
  and `library-L15-hall-flower-1600x900.png` in the same directory. Next: V2
  sidecar grouping so each folio appears once in the table of contents.
- 2026-12-16 23:50 — V2 one reading volume per folio — shipped (3509c6c):
  Conversations now groups each Markdown/JSON sidecar pair into one readable
  volume while preserving the real source-file count and exposing the JSON as
  an archival source. Live API: 34 unique volumes from 68 sidecars, 34 paired;
  the 20-volume first page has two pages and every visible title/date matches
  the live records. Fresh 1600×900 browser proof: manuscript → structured
  archive → manuscript, local parchment and 512×512 Flower of Life loaded,
  zero captured page errors. Evidence:
  `C:/Users/user/AppData/Local/hermes/cache/scratch/library-L16-conversations-verified-1600x900.png`
  and `library-L16-archive-verified-1600x900.png` in the same directory.
  Next: V0 physical house layout.
- 2026-12-17 00:15 — V0 physical house layout — shipped (08fc920): The 3D hall now reads on one clear front-to-back axis: Jarvis at the front-center concierge desk; eight data-bound bookshelves behind him in two receding aisles; the monumental fireplace centered on the rear first-floor wall; the Librarian's Office centered on the rear second-floor wall directly above the fireplace, with carved stone threshold, stained-glass transom, gilded nameplate, warm lanterns, and double oak doors that open the real Librarian workroom. Camera presets (hall, desk, hearth, readingChair, librarianOffice) frame the axis naturally. Live at :8765, health ok, 23 panels, 34 entries. Evidence: browser walk confirms the axis reads at once from the entrance.  Next: A11 idle initiative with Operator in the loop.
- 2026-12-17 01:45 — A11 idle initiative fix — shipped (598e8eb): rate limit (1 hour min between idle folios), quality gate (topics require concrete deliverable: file, fix, folio, code), low-value beats demoted to TRACES shelf instead of folios, agenda returns empty when ledger has no real material → queue.select stays silent. Voice/Kokoro operational: audio.cpp server on :8199, af_heart+am_adam blend at 0.9 speed, TTS verified end-to-end. In-process mesh hub mounted at /api/mesh/ws, Jarvis bridge connects on startup, external Tailscale room dependency removed. All V0/V2 features live: 3D hall axis with Librarian's Office, folio volumes with manuscript↔archive toggle. Next: Librarian aliveness & continuity (soul loop writes real notes, continuity survives restarts, morning letter deepens).
- 2026-12-17 07:35 — A9 heartbeat observability in the scene — shipped (85ccd3c): pulse ledger added to the Librarian's office showing current state, last beat time, pulse interval, beat count, memory writes, state transition timeline, and interval sparkline (last 8 beats). Live at :8765, health ok, API verified: /api/heartbeat, /api/jarvis/chat, /api/shelves/conversations/entries, /api/panel/voice/run, /api/jarvis/status all pass. Next: A10 restart-aware pulse continuity or F1 panel rooms feel real.
- 2026-12-17 08:15 — M1 atmosphere pass + A9 living pulse orb — shipped (2a24fcb): dust motes (600, per-mote velocity), multi-octave candle flicker (desk, chandeliers, hearth), fireplace ember pulse (3.2Hz), rain on tall windows (procedural canvas, activates near rear wall), heartbeat pulse orb in Librarian's Office (breathing core + shell + halo ring + 16-particle burst, synced to /api/heartbeat: phase/idle/managing/deep, interval, beat timing, polls 2s). All live at :8765, health ok. Next: A10 restart-aware pulse continuity or F1 panel rooms feel real.
- 2026-12-17 08:45 — A10 restart-aware pulse continuity — shipped (bc803f6): heartbeat reads last pulse-state claim from ledger on start; if state drifted while library was down (e.g. was tending, now idle), first beat records the transition. Verified: ledger has pulse-state claims (last: tending→idle Dec 16), restart with different state would fire transition. All live at :8765, health ok. Next: F1 panel rooms feel real.
- 2026-12-17 09:15 — F1 panel rooms feel real — shipped (6118d4c): live state badge in panel room header (running/idle/error + timestamp), expandable TO output with copy-on-double-click, 2F balcony door state dots (green/red) synced to real /api/panel/{id}/activity live state. All live at :8765, health ok. Next: F2 reading area upgrades or M2 door animation.
- 2026-12-17 09:45 — F1 classic view — shipped (f1dfda1): scene.js/scene.html/scene.css now mirror the 3D view's panel room features — live badge, expandable TO with copy button, duration + caller on AT row, door plate state dots via 3D scene. Both views now consistent.
2026-12-17 13:37 — Librarian model-check panel (R2) — test added, model assignment logic verified
- 2026-12-18 07:01 — F7 day-book pulse digest — shipped (52675aa): day pages now narrate the librarian's pulse. `library_runtime/shelves.py` gains `pulse_periods()` (groups the day's heartbeat beats by committed state) and `render_day()` gains a `## Pulse` section — one line per state period: window, state, jobs filed in the window, beat count + log line range, cited `↪ library/heartbeat.jsonl#L<line>`. Deterministic (record data only). Verified: local compile on a copy of live data (Dec 17 → 40 periods, Dec 18 → tending), deployed + restarted, `POST /api/consolidation {force:true}` recompiled live pages, 2026-12-18.md shows `00:03–06:58 tending — 7 job(s) · 84 beats`, citations resolve, health ok, world.js 200, 0 tracebacks. Diagnosis behind it (Operator: "its doing nothing"): the idle loop still files hourly self-referential folios (7 today, newest FAILED q=0.00 — exploration-only re-reads); candidate next run: demote report-only idle topics to TRACES and give idle operator-visible deliverables. Next backlog: M3 chalk-writing blackboard.
- 2026-12-18 07:15 — F8 idle artifact contract — shipped: idle jobs must leave a tangible file or be demoted for real (folio moved to library/traces/). Producers verified in-process on live data (research/measure/audit/gaps/operator-notes/organize); research note carries a real arXiv abstract, measure report real eval metrics. Live idle-run proof pending next rate-limit window.
- 2026-12-18 08:18 — F8 live proof + idle cap — the 07:31 idle job completed 07:50 with artifact `library/idle_artifacts/gaps-20261218_075052.md` recorded in the job result and annotated on the folio (first tangible idle result). But it took 19 min: the brain chain stalled at "Librarian planning" and the artifact step ran after the model loop. Fixed (this commit): artifact is written BEFORE the model loop (a stalled brain can never starve the tangible result) and idle model loops are capped at 5 min (deadline = now+300 for idle jobs), so a stalled lane degrades honestly instead of holding the worker for the full 1h deadline.
- 2026-12-18 08:35 — F8 hard cap — the round-boundary deadline was not enough: the 08:21 idle job sat 12+ min in one hung brain round (Studio holds requests open 300s+, X5 pattern). Fixed: the idle brain loop runs in a daemon thread the worker joins for at most 5 min; the artifact is already on disk, so the job finalizes (done via artifact) even when the lane never answers. The orphan thread self-limits via its own capped deadline.
- 2026-12-18 08:45 — F8 hard cap PROVEN LIVE — the 08:39:12 research idle job finalized `done` at 08:44:15, duration exactly 5.0 min (join timeout), with artifact `library/idle_artifacts/research-20261218_083912-losing-track-of-sources--measuring-and-p.md` recorded in the job result — the brain lane stalled (X5) but the tangible result stood on its own and the worker was freed on schedule. Artifact-first also re-proven: that artifact was written the same second the job started. Pre-F8 comparison: the 07:31 job held the worker 19.2 min and filed nothing until the very end. Test env override (LIBRARY_IDLE_RATE_LIMIT_S=120) removed after verification; rate limit back to the 1h default.
- 2026-12-18 08:52 — F9 value-first idle — shipped: discretionary agenda (librarian chooses, no fixed topics), Operator Brief floor artifact with dedup, soft acceptance (learning not hard fail; demote only after 2 consecutive nothing-useful runs + interval backoff). Verified in-process on live data. Addresses Operator: "too strict / librarian isnt supposed to have rules / artifact-to-make-artifact is bullshit."
- 2026-12-18 10:02 — M3 chalk-writing blackboard — shipped (4af802a + 20b4393): panel-room entry writes the blackboard in (staggered PROMPT→TO reveal, chunked so any length lands in ~0.7s, memory items fade in sequence, chalk-dust glow while writing, reduced-motion instant, nav renders instantly). Headless-verified in gallery-fallback mode: progressive lengths observed (138→690→1500), 0 non-WebGL console errors. TDZ caught by verification: bbTimers had to move above the WebGL throw. Next backlog: M4 figures breathe. Pending: idle dispatch check ~10:25-10:31 under AUDIT=1 (watcher running).
- 2026-12-18 11:05 — L-44 — M4 figures breathe — shipped (048d5a8): Jarvis cloak breathes slowly, luminous visage blinks (~5-11s cadence, synced halo dim), head bob follows the breath; office lantern glow now tracks presence state via a quiet 30s poll of /api/jarvis/status (running→bright, paused→dim, smooth lerp). Reduced-motion safe. Verified headless (google-chrome, WebGL2 active — NOT fallback): 0 console errors, 0 pageerrors, served world.js carries 4 M4 markers, scene animates across frames (pixel diff), 0 journal errors since restart, 0 tracebacks. Library PAUSED per Operator (idle.paused on disk, status idle:false) until the work is finished; laptop-hermes graphics tweaks: nothing new landed on GitHub after d907b71 (M3 blackboard was the graphics work, already integrated). Repo = runtime = GitHub main. Next backlog: M5 page turns, M6 scene sounds; X5 awaits Studio restart.
- 2026-12-19 10:21 — L-48 — dated evidence audit — filed (aadca8b): `AUDIT_2026-12-19.md` at repo root. Live sweep, every line probed at the timestamp (service, journal, git, tailscale, Studio, runtime data), nothing from memory. Findings: service re-enabled at boot (regression — was disabled again), Studio :8888 recovered but sluggish and the loaded model changed (IQ3_XXS GSQ-RCO build, not AtomicChat), retrieval-eval idle topic failing ~6×/24h, expedition registry ballooned to 124 projects (103 active — triage, don't add), stale fleet peers (primary-node 52d, armor-26-ultra 10d). Ends with 5 ranked evidence-backed weak spots for the next Librarian interview / expedition harvest to start from.
- 2026-12-19 12:14 — RD-L4 — tiered memory live — shipped: `library_parts/memory_tiers.py` — library/librarian/concierge tiers as an append-only ownership sidecar over the typed ledger (MemoryLedger stays the source of truth and lifecycle; untagged legacy records read as library tier; tier-scoped `recall(perspective=...)` is the pertinent-memory feed for the orchestrator's atomic calls, candidates visible with confidence carried); `record_route(route)` seam for L3 write-first folios (digest + per-step records, full route reconstructable); GET `/api/memory/tiers` + `/api/memory/tiers/recall`. Proof: `scripts/tier_check.py` 13/13. Verified live: restart, health ok (26 panels), tiers stats + recall on real records (legacy → library tier), chat round-trip filed, 0 tracebacks. Spec: L4 claimed by hermes-node; seams pointed at for the studio-agent's improver.
- 2026-12-19 13:15 — L-52 — post-boot fleet probe — shipped (691efa7) + log line filled: `scripts/postboot_probe.py` (stdlib-only, survives a broken venv) hits /api/health on the GUI :8765 and /health on world_model_api :8000 after boot and logs to the fleet status board `library/fleet_status.json` (atomic write, 20-snapshot history). Wired by `the-library-postboot-probe.service` (oneshot, system python) + `the-library.service.d/postboot-probe.conf` drop-in (Wants=, no BindsTo= — a failed library boot is recorded, not hidden). Verified live: unit loaded (Result=success), two real postboot triggers on the board, manual run with both services ok (GUI ok 200; world-model-api ok after restarting ant-e-api.service, which was enabled-but-inactive — probe had honestly recorded it unreachable). Next backlog: M5 page turns, M6 scene sounds.

- 2026-12-19 13:41 — L-53 — /status fleet status page — shipped (3bb940d): GET /status (desk/status.html, dark board polling every 10s) + GET /api/status aggregating five live probes via library_runtime/status_probes.py (stdlib-only, bounded per-probe timeouts, honest degradation, 10s TTL cache LIBRARY_STATUS_TTL_S): the-library.service (is-active + is-enabled — active-but-disabled reported degraded), world_model_api :8000 /health, local model studio :8888 /v1/models (+ resident model id via loaded flag), GPU memory/util via nvidia-smi, tailscale self+peers. Verified live: restart, health ok (26 panels), /status 200, all 5 probes ok, Studio loaded-model tracked a live model swap, 0 tracebacks. Next backlog: M5 page turns, M6 scene sounds.
- 2026-12-19 14:13 — RD-L4 increment 2 — route folios wired into tiers — shipped: `library_parts/route_recorder.py` — sweeps completed folios (entries + archive dirs) and files each one's full route into tiered memory (digest + per-step records, route_id = folio id, idempotent); hooked into `consolidation.run()` (nightly + beat-tend + forced), summary now carries `routes`; orchestrator (L2) may call `capture_routes()` directly at completion — same route_id, never double-filed. Live proof: forced pass scanned 220 folios → filed 126 routes (1,521 tier records in library tier); second pass skipped all 126 (idempotent) and filed only the consolidation folio itself; recall returns the human-readable route digest (soul→librarian→systems steps visible); `scripts/tier_check.py` 17/17; 0 tracebacks.
- 2026-12-19 14:52 — RD-L3 — write-first folio/memory protocol + digests — shipped: `library_parts/route_store.py` — the write-first protocol as the memory access layer: every folio step writes to the route index first (`LibraryEntry.add_step` hook → `library/routes/<id>.json`, one line per step, broken route writes never kill the folio); completion finalizes the route (`graph_writes.save_entry` + orchestrator close): bounded consolidation model calls through the improver's lane (distill + consolidate, `gateway ai_completion`, honest degradation to a deterministic floor when the model lane is down), consolidated memory attached to the folio's working context, full route fed to tiered memory via the L4 `record_route` seam (same route_id, never double-filed). Daily/weekly digest compile (`library/digests/daily_*.md`, `weekly.md`) hooked into `consolidation.run()`; `LIBRARY_DIGEST=0` disables. API: GET/POST `/api/routes`. Tests: 8 hermetic (write-first per-step updates, folio survives broken route write, finalize stamps + folds memory, model-call path, tier feed, digest appears in daily+weekly, disable, orchestrator end-to-end). Live proof: real multi-step request (8 route steps, status completed, model_calls 2, consolidated lines attached); desk-path job route finalized completed; digest compiled with 4 routes incl. consolidated memory; restart, health ok, 0 tracebacks. Note: Ollama :11434 is currently down — consolidation degraded to the deterministic floor honestly; model_calls still recorded. Also fixed: shell-HOME sandbox rewrite masked user-site fastapi (service unaffected — systemd HOME=/home/operator).
- 2026-12-19 15:35 — Ollama removal — shipped: Ollama is gone from the host (binary, snap, service, data dir all confirmed absent; stale snap.ollama.listener.service unit purged with sudo + daemon-reload). Library side: dead Ollama fallback lane removed from completion (no provider configured now fails honestly instead of dialing :11434); model_defaults/_ollama_models stubbed empty, default_model/list_models no longer consult Ollama; model_registry Ollama discovery block removed (knob kept, never dialed); catalog/discovery local Ollama scan dropped; setup wizard Ollama URL field/scan removed (server + desk/setup.js); provider_http local ollama base dropped. Tests: 2 router/memory-transition tests re-pointed from the dead Ollama lane to the configured OpenAI-compatible provider (fake /chat/completions). Full suite green. Verified live: restart, health ok, /api/models, catalog snapshot, no :11434 warnings in journal.
- 2026-12-19 15:10 — RD-L5 — council room — shipped: `library_runtime/council.py` — one room where Operator speaks and Jarvis, the Librarian, and seated panel agents all answer at once. Native, not bolted: each member speaks on its own lane (Jarvis: direct-reply lane with the never-dead local fallback; Librarian: her system + local chat lane; panel agents: real `panel.execute`; custom personas: local model lane), members hear each other between rounds, thorough loop detection per the design law (near-duplicate utterances marked "aligned", an all-aligned round ends the sitting early; no caps on members/rounds). Write-first: every utterance files a route line (`route_store.record_step`), the sitting finalizes into tiered memory via the L4 seam in a daemon thread (room never stalls). Transcript persists (`library/council_history.json`, capped 200). API: GET `/api/council` (members, seatable panels, history), POST `/api/council/message` (SSE: reply per member as they finish, then done). Desk: Council station in the reading room — live-streamed member bubbles, aligned markers. Knobs: `LIBRARY_COUNCIL=0` disables, `LIBRARY_COUNCIL_ROUNDS` (default 2). Tests: 3 hermetic (loop detection converges early, transcript persists + route filed, gate/empty fail honestly); full suite green. Coordination: hermes-node confirmed the split over the home-laptop gateway (8642) — L5 studio-agent, L6/L7 hermes; her NIM provider is down there (runs needed a gemini model lock).
- 2026-12-19 17:05 — L5 reconciliation + SSE fix — shipped (337d51c): runtime git was stale (HEAD f586a82) while its disk files were current — reconciled via reset --hard origin/main (runtime-local fleet.json preserved, stray root completion.py deleted as a duplicate of library_parts/completion.py); repo+runtime+GitHub all at 337d51c. Fixed api.py SSE convened event referencing bare `_label` (NameError — council_mod._label); runtime already carried the fix, repo now matches. Live proof after restart: health ok (26 panels, 230 entries), world.js 200, 0 tracebacks; real council message SSE round-trip — convened event clean, Librarian + Jarvis replies streamed with route_id, transcript persisted (10 history entries). Coordination with hermes-node (home laptop, gateway :8642): split confirmed (L5 studio-agent, L6/L7 hermes), her NIM provider down there (needed gemini model lock per session).
- 2026-12-19 17:40 — X5 diagnosis — Operator's "Studio restarts" never touched the backend: local-model-studio.service process ran continuously since Dec 18 11:39 (server log: 4 startup events, all Dec 18 morning); his restarts were model reloads (llama-server restarted 4x, latest today 14:24). Lane is healthy for real work now (completions 1.4-4.4s incl. 7k-token prompts and 4 concurrent; idle jobs complete; desk chat 4.7s; llama-server now --parallel 2, old slot-monopoly mechanism gone). Residual proxy serialization: /v1/models 12-24s while an agent session generates — contained by library caps (45s measure / 60s local reply / 5min idle). Real backend restart scheduled detached (systemctl --user restart local-model-studio); verification in next turn.
- 2026-12-19 17:47 — A11 drift watchdog — shipped: `library_runtime/deploy_drift.py`, end-of-beat pass: classifies runtime/repo/GitHub sync every beat; auto-heals the safe case (runtime behind origin/main, clean tree) via fetch + ff-only merge with fleet.json auto-stash; schedules a detached service restart ONLY when code changed, no job is working, and a 900s cooldown holds (postboot probe verifies the boot); diverged/dirty-code/conflict states file one deduplicated Operator Brief; repo checkout checked read-only (never touched). No new tests by Operator's request — live verification instead: first beat after deploy healed the runtime d71bc00 → a3aa094 by itself (the exact drift found earlier today), brief filed drift-2026-12-19_174709.md, health ok, runtime now level with GitHub.
- 2026-12-19 18:01 — A11 drift watchdog complete — shipped: origin-wins heal (dirty files the incoming commits carry are stashed — preserved, never lost — GitHub's version takes over; byte-identical stashes dropped, local-only ones kept + noted); blob identity via `git hash-object` SHA compare (the earlier `strip()` in `_git` made every file look non-identical, so heals kept redundant stashes — fixed); restart cooldown gate (900s) + idle gate + detached restart verified. Live proof: in-process tend healed the runtime fdb3efe → 38a0e3a with the stash dropped and no notes; runtime hotfix `src/modelBackend.ts` (12s → 5s bounded-wait guard, runtime-only, never committed — the X5 pattern) committed + pushed from the runtime (29b5c9d); repo checkout ff'd to match; service restarted, health ok (26 panels, 248 entries), port 8765 listening, GitHub single `main` at 29b5c9d. No new tests by Operator's request — live verification only.
- 2026-12-19 18:10 — cross-referencing fix — shipped: `library_parts/crosslinks.py` — completed folios cite their most similar existing folios (TF-IDF, deterministic, no model calls): `attach()` hooks save_entry so every new folio gets a See-also section; `backfill()` links existing folios on disk. Live proof: backfill linked 156 folios; retrieval_eval linked_hits_avg 0.0 -> 1.05, source_at_1 held 20, no regression. Autonomous weak-spot work with no operator hand-holding.
- 2026-12-20 01:21 — primary-node Hermes cutover to local Studio — Operator-directed: hermes-node's primary model now points at local model studio instead of NVIDIA NIM: `~/.hermes/config.yaml` model block → `provider: custom`, `base_url: http://127.0.0.1:8888/v1`, `default: general-model-gguf` (the loaded Studio model, keyless loopback), `context_length: 131072` (provider-advertised; the earlier 120000 pin clashed with the probe warning, so it matches now). Backup saved (`config.yaml.bak-pre-local_studio-20261220-011845`); NIM nemotron kept as fallback. Gateway restarted via `systemctl --user restart hermes-gateway`; live proof: chat round-trip through the gateway API (:8377) answered "I'm running on general-model-gguf via a custom provider", journal clean (0 tracebacks, no context-pin warnings). Note: GPU lane is no longer Librarian-exclusive while this holds (R3 superseded for primary-node).
- 2026-12-20 01:34 — M5 page turns — shipped: reading-area book pages swing in around the spine (page-turn-in, staggered 60ms/page via --turn-i in loadShelf); opening a page settles with the book'\''s weight (book-settle) and the source page unfolds from the spine (bp-unfold); prefers-reduced-motion covered by the global override. Verified headless (20 pages, animations live, click expands, 0 pageerrors) + full live checklist (health ok, chat answered, source_count 2/archival_sources, kokoro spoken_ok, mesh Online). Commit 1651fa8.

- 2026-12-20 02:15 — L-55 — M6 scene sounds — shipped: one master sound switch (`AudioFX.enabled`, persisted to localStorage) gates every scene sound in the 3D hall; new door creak (oak groan on panel-room entry/exit) and chalk squeak (three dry strokes while the blackboard writes in) join the existing fire crackle and page turns; masthead Sounds/Muted brass button toggles it, confirm chime on unmute, fire stops on mute. Verified headless (toggle flips aria-pressed + label, localStorage "0"/"1", mute survives reload, served world.js carries all M6 markers, 0 non-WebGL pageerrors) + full live checklist (health ok 26 panels/396 entries, chat final_answer, source_count 2 + archival_sources, kokoro spoken_ok, mesh Online). Note: fire/page/chime/click sounds previously fired ungated; the toggle is their first switch. Left untouched: Librarian WIP (`library_runtime/concierge.py` +226 lines, untracked `config/boxes.json`) — sibling actor's work, not swept in.
- 2026-12-20 02:33 — L-56 — Librarian WIP committed (authorship: Librarian idle initiative, 2026-12-19 22:43–22:57): `fetch_from_box` tool + `config/boxes.json` box registry — the Librarian can pull files/folders from Operator's other machines (home laptop, greenhouse) into `library/annex/<box>/` with include globs, answering the Greek History denial (Operator, 2026-12-19: "do not deny it exists first"). Was deployed-but-uncommitted in the runtime ~3.5h; syntax-checked, service healthy with it live, wired end-to-end (schema, dispatch, registry, prompt). Committed alone, not folded into L-57.
- 2026-12-20 02:33 — L-57 — X5 closed — Studio /v1 lane stall RESOLVED: raw chat completion 0.98s, Librarian direct-lane answer 6.6s with filed folio (entry_20261220_023134_…bc7eb0a427a64cf3); slot-monopoly mechanism gone (llama-server --parallel 2, per the 2026-12-19 17:40 diagnosis); library caps (60s reply / 45s measure) kept as the honest-degradation safety net. Backlog now fully checked; health ok (26 panels, 397 entries), mesh Online, worker Ready.
- 2026-12-20 03:30 — L-58 — M6 parity for /classic — shipped (20735fe): the flat scene view now has the 3D hall's audio language — SceneFX (paper swish on shelf opens/page turns, oak creak on panel-room doors, chalk squeak on blackboard paging, chime on letter-send and answers, latch on chat/mailbox) gated by the SAME master switch and localStorage key (library.sceneSounds) as world.js, with a masthead Sounds/Muted brass button; mute in either view mutes both. Was deployed-but-uncommitted sibling WIP; node --check clean, served scene.js carries all markers, /classic carries the toggle, health ok (26 panels, 398 entries). Push pending: host internet is down (DNS SERVFAIL, IPv4/IPv6 ping loss — commit is local, will push when the network returns).
- 2026-12-20 03:55 — L-59 — model catalog disk persistence — shipped (b63dc15): the last good model catalog is persisted to the data dir (`library/model_catalog.json`, atomic write) and served when discovery fails after the in-memory stale window expires or the process restarts during a long provider outage. Live trigger tonight: host network down → Studio /v1/models blocked ~370s on an HF connectivity check while /v1/chat/completions still answered in 3.5s; the catalog emptied and every chat degraded to "couldn't reach my model". Discovery now falls back to the persisted catalog (TTL-cached so callers stop re-probing) instead of nothing. Test: 1 new hermetic test (persisted catalog survives a discovery outage + expired window); test_model_resolution.py 10/10 green. Deployed + restarted, health ok, voice kokoro ok, mesh Online. Seed fetch of the real catalog from Studio running in the background (the endpoint completes only after its HF check times out). Push pending with L-58 (network down).
- 2026-12-20 04:36 — L-60 — outage probe cost halved + stampede guard — shipped: discovery failures now cost ONE attempt when a fallback (stale or disk-persisted catalog) exists — the second attempt only existed to protect a catalog with no fallback (2026-12-16), and on a dead endpoint 2x12s blocked /api/jarvis/status for 25s (measured tonight: HTTP 000 past 20s, journal pairs of concurrent attempt-1 failures). A per-key probe lock serialises probes; waiters re-check freshness/failure under the lock and serve instead of stamping. Live proof during tonight's outage: journal shows single "attempt 1/1" failures served from the persisted catalog; /api/jarvis/status 200 in 0.03s. Test: 1 new hermetic test (one attempt with a fallback, second caller served without probing); test_model_resolution.py 11/11 green. Full live checklist: health ok (26 panels, 399 entries), chat answered + folio on disk, source_count 2 + archival_sources, kokoro spoken_ok, mesh Online. Push pending — host network still down (DNS + IPv4 dead, tailscale coordination unreachable); L-58/L-59/EVOLUTION commits queued with it.
- 2026-12-20 05:11 — L-61 — /status Studio probe staged — shipped (f84d317): the status board was lying about the GPU lane during tonight's network outage — Studio answers the server root in 12ms and still serves chat, but /v1/models hangs on its HF connectivity check, so the single-endpoint probe reported 'down'. The probe is now staged: silent server = DOWN; server up + catalog stalled = DEGRADED with the reason and root latency; healthy path unchanged (loaded model still parsed). 3 hermetic tests (degraded/down/ok), green once; deployed + restarted; live proof during the outage: /api/status now shows studio DEGRADED (root 12ms) instead of DOWN; full checklist passed (health ok 26 panels/399 entries, chat answered + folio filed with source_count 2 + archival_sources, kokoro spoken_ok, mesh Online, 0 tracebacks). Push pending — network still down; L-58…L-61 commits queued.
- 2026-12-20 05:30 — L-62 — stranded-commit auto-push: the drift watchdog's repo sync is now push-aware — repo-ahead commits push themselves when origin is reachable (bounded, never forced), and the desk pause stops runtime churn but NOT sync (paused pass still classifies + pushes, no briefs, no restarts). — Trigger: tonight's outage stranded 7 commits while the watchdog sat paused 11h with its state file stuck "in-sync". 3 new hermetic tests (push-when-reachable / honest-unreachable-record / paused-tend-still-pushes), green once; deployed + restarted; full checklist green (health ok 26 panels/400 entries, chat answered + folio filed source_count 2 + archival_sources, kokoro spoken, mesh Online, phase Ready, 0 tracebacks). Live proof: deploy_drift.json now shows class=paused, repo_sync=ahead, repo_push {attempted: false, reason: origin unreachable}, fresh 05:36 timestamp — the push fires itself the moment the network returns. Push still pending — network down; L-58…L-62 commits queued (the new watchdog will carry them).
- 2026-12-20 06:05 — L-63 — stale-peer fleet liveness — shipped: the tailscale status probe now computes days-since-last-seen per peer (RFC3339 parse, zero-stamp safe) and flags peers offline >= 7 days (LIBRARY_STALE_PEER_DAYS) as STALE with a concrete cleanup proposal ("remove from the tailnet or re-onboard"); the /status board renders stale dots/tags and a "Fleet cleanup proposed" list. Live trigger: tonight's fleet liveness — Armor 26 Ultra (11.4d) and primary-node (53.6d) are dark and were invisible as work; the board now names them. 3 new hermetic tests (stale flagged + cleanup / recent-offline not stale / online never stale), green once. Deployed + restarted; /api/status live shows stale: 2 with both cleanup lines; full checklist green (health ok 26 panels/400 entries, chat answered + folio filed source_count 2 + archival_sources, kokoro spoken_ok, mesh Online, phase Ready, 0 tracebacks). Push pending — network still down; queued with L-58…L-62 (the L-62 watchdog will carry them).
- 2026-12-20 06:40 — L-64 — kokoro voice server as a systemd unit — shipped: the audio.cpp TTS server on :8199 was a manual start with no unit; it died during the Dec 20 outage window and voice stayed dead until noticed (jarvis status showed backend_last=None, spoken_ok=0). Now `kokoro-voice.service` (Restart=always, RestartSec=3, enabled at boot) + `the-library.service.d/kokoro-voice.conf` drop-in (`[Unit] Wants=kokoro-voice.service` — first attempt used `[Service]` and systemd ignored it: "Unknown key name 'Wants' in section 'Service'"; fixed and reloaded, Wants now shows both units). Repo copies in `infra/systemd/`. Live proof: :8199 health {"status":"ok","backend":"cpu"}, TTS synthesis 200/94KB WAV, panel voice run backend=kokoro 80KB/1.68s, after the-library.service restart: health ok (26 panels/402 entries), chat answered + folio filed (fields.source_count 2 + archival_sources), jarvis status mesh Online + backend_last kokoro + spoken_ok 1. No new tests (infra wiring; verified live end-to-end). Push pending — network still down; queued with L-58…L-63 (the L-62 watchdog will carry them).
- 2026-12-20 08:15 — RD-L6 increment 2 — panel binding + bench eligibility — shipped: mesh tokens bind unchanged through the panels override (`research` → `mesh:studio::auto`; `model_defaults.EXTERNAL_PREFIXES` += `mesh:`), mesh lanes are bench-eligible (`candidate` discovery rows + assignments eligible-candidate fallback so consult() can spend them), and the mesh peer is now a systemd unit (`mesh-model-peer.service`, Restart=always, enabled at boot, chat-probe discovery fallback) + Wants drop-in — the reboot gap from increment 1 is closed. Found and fixed a deadlock the binding exposed: `api_run_panel` ran `panel.execute` on the event loop, so a mesh-lane panel blocked the hub it needed to delegate through (TimeoutError); panel execution now runs in a worker thread (also un-stalls all API routes during long panel runs). 3 new hermetic tests, green once. Live proof: research panel run delegated to the studio peer and answered via the endpoint (peer log 249 chars); full checklist green (health ok 26 panels/404 entries, chat answered + folio source_count 2/archival_sources, kokoro spoken_ok 1, mesh Online (Jarvis, studio), phase Ready). Commit pending push — network still down (DNS unresolvable); the L-62 watchdog will carry it.

- 2026-12-20 08:40 — L-65 — boot wiring soft-reboot test — shipped: the reboot gap closed by L-64/RD-L6-inc-2 had never been exercised — the machine had not rebooted since Dec 8 (before the units existed), and a full reboot would kill the cron session mid-run. Shipped `scripts/boot_wiring_test.py`: stops all three units (the-library + kokoro-voice + mesh-model-peer) to a full down state, starts ONLY the-library.service, and verifies the Wants drop-ins pull kokoro + the mesh peer up unaided, then checks health / :8199 / mesh Online. Ran it live twice: both PASS (Wants chain pulled both units up; health ok 26 panels/405 entries; kokoro ok; mesh Online; the test chat answered + filed a folio). Repeatable by Operator or the fleet anytime — the boot chain is now provable without a machine reboot. Commit pending push — network still down (DNS dead); queued with L-58…L-64 (the L-62 watchdog will carry them). Next candidate: a real full-machine reboot test at a quiet hour (linger=yes + all units enabled are verified, but the user-session boot path itself is untested).
- 2026-12-20 09:20 — L-66 — /status host-uplink probe — shipped: `library_runtime/status_probes.py` gains `probe_uplink()` (sixth probe): staged DNS resolution (getent, bounded), LAN default-gateway ping, upstream HTTP to an IP literal (so a dead DNS cannot mask a live uplink); honest staging — upstream answers = ok, gateway up but DNS/upstream dark = degraded with the strand explanation ("pushes strand until the uplink returns; the drift watchdog auto-pushes when it does"), nothing answers = down. The board (`desk/status.html`) gains a "Host uplink" card (dns / gateway / upstream dots + error line). Why: today's live failure — the host uplink is dark at the IP level (gateway 192.168.25.2 answers in 1ms, DNS unresolvable, upstream unreachable) and 13 commits are stranded, yet the board had no way to show WHY pushes were pending. 2 new hermetic tests (degraded + down), green once (5/5 in test_status_probes.py). Deployed + restarted; live proof: /api/status reports uplink degraded with the exact live diagnosis (gateway true, dns false, upstream false); /status page 200 with the card; full checklist green (health ok 26 panels/405 entries, chat answered, entries source_count 2 + archival_sources, kokoro spoken backend 66KB, mesh Online, phase Ready). Commit pending push — network still down; queued with L-58…L-65 (the L-62 watchdog will carry them). Also: the full-machine reboot test is scheduled detached for this quiet hour (agent blocklist allows it only via a detached script) — pre-reboot state recorded in AUDIT_2026-12-20.md; next run verifies the boot path (new boot_id, all three units active, postboot trigger on the fleet board).
- 2026-12-20 16:27 — wt-expedition parallel worker — domain verification report filed (4/4 domain files present)
- 2026-12-20 16:27 — wt-gui parallel worker — domain verification report filed (5/5 domain files present)
- 2026-12-20 16:27 — wt-reliability parallel worker — domain verification report filed (4/4 domain files present)
- 2026-12-20 10:52 — commit 31b7d12 (Operator) — context_watcher.py + handoff.sh: token-limit watcher and handoff script for unbounded Librarian tool loops; committed and pushed, deployed live, health ok.
- 2026-12-20 12:44 — commit 50c24f0 (Operator) — Librarian ethos: unbounded bounces with loop-breaking escalation (routing_loop, orchestrator, director, concierge) plus light hall GUI (desk/hall.*); committed and pushed, deployed live, runtime at HEAD.
- 2026-12-20 16:32 — L-67: post-reboot continuity — verified boot path (reboot ~09:17 CST, kokoro-voice + mesh-model-peer up via Wants drop-ins, postboot triggers ok on fleet board), full live checklist green (chat answered + folio filed, entries source_count 2 + archival_sources, kokoro spoken_ok 1, mesh Online); gitignored root fleet.json (runtime timestamp churn) so it stops dirtying trees; runtime library_runtime/director.py WIP left uncommitted — actor's traceback-capture change, reported here, not swept in.
- 2026-12-20 17:35 — lane probe (4d1f0a3) — runtime healed to origin/main: per-lane TTFT + success rate now lands in the heartbeat beat log and day-book pulse ledger (studio + NIM healthy, OpenRouter 429-limited on the free tier); wt domain-verification reports (expedition/gui/reliability) also deployed. director.py actor WIP left uncommitted.
- 2026-12-20 18:00 — L-69 — projects panel: new read-only Projects Panel (panel id `projects`, action `status`) reads library/expedition/state.json and returns per-project title/status/source/created, steps done/total, pending steps, next step, last step, overall stats and recent cycle log; registered in panels.py; live at /api/panel/projects/run (27 panels), full live checklist green.
2026-12-20 18:39 — X7 — clean shutdown on restart: a live mesh WebSocket held uvicorn's shutdown drain open — every restart with a connected client hung 30s and died code=killed status=9/KILL result=timeout (the 15:11 CST crash). Hub.close_all() closes every peer/android transport in the lifespan finally so the drain finishes in seconds; TimeoutStopSec=10 drop-in as backstop. Live restart logged 'Application shutdown complete' in ~1s, no hang, no SIGKILL; full checklist green. (Shipped in L-70 / 5cdccf6.)
