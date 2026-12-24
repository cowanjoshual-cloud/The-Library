# The Library on its host

Jarvis is the point of contact. The Librarian is the decision maker. Each specialist can have its own model. The Library includes the machine, code, folios, knowledge, sources and working memory.

## Follow a request

1. A desktop send, microphone transcript or direct private-room message reaches library_runtime/concierge.py. Jarvis answers chat directly. Assign Work, /work, or an explicit request to ask the Librarian creates a job. /chat always stays with Jarvis.
2. library_runtime/queue.py writes the job to library_runtime/jobs.py before dispatch. It prioritizes people ahead of pending initiatives. One main worker owns the Librarian. Voice, chat and status stay available separately.
3. main.py opens the folio. library_runtime/context.py writes before retrieval, rewrites Soul location and loads compact active claims, prior episodes and source excerpts. Each model request is fresh.
4. library_runtime/director.py asks the Librarian to assign, retry, independently verify, accept or report a blocker. library_runtime/specialists.py defines coding, research, systems, archivist and reviewer. library_runtime/tools.py executes and records their concrete work. Evidence returns to the Librarian before acceptance. Review is a model judgment, not proof of correctness.
5. The accepted folio enters memory. Failed work stays available for inspection. The desktop shows reports and the private room returns a reply tied to the original request. The room shares its transcript with its members.
6. library_runtime/idle.py supplies starting points for autonomous work, using recent pages and previous results. The Librarian selects how to pursue them. Pause idle work stops new initiatives after the active job. A service restart preserves queued jobs and marks interrupted work for inspection before replay.

## Find a component

| Edit | Start here |
| --- | --- |
| Voice and quick replies | desk/voice.js, desk/pcm.js, library_runtime/voice.py, library_runtime/concierge.py |
| Concierge/Librarian chat lanes | library_runtime/concierge.py (orchestration) + concierge_prompts.py, concierge_local.py, concierge_tools.py, concierge_jarvis.py, concierge_chat.py, concierge_loop.py |
| HTTP routes | library_runtime/api/__init__.py (app, middleware, mounts) + api/chat.py, api/setup_routes.py, api/google_routes.py, api/system_routes.py, api/memory_routes.py, api/letters_routes.py |
| Desktop, styling and updates | desk/reading-room.html, desk/reading-room.css, desk/reading-room.js, library_runtime/theme.py |
| Private room, peer work | library_runtime/mesh.py, mesh/public/assets/aistudio/library_appearance.py |
| Model selection | library_runtime/models.py, library_runtime/model_defaults.py, library_parts/completion.py |
| Host and web tools | library_runtime/gateway.py, library_parts/host_tools.py, file_tools.py, web_tools.py |
| Optional isolated calculation | library_runtime/trial_child.py and isolation.py |
| New runtime panel | library_runtime/plugins.py, live_panels/<id>.py, panels.py |
| Built-in panel | library_parts/panel_<name>.py |
| Durable data | library_runtime/memory.py, library_parts/folios.py, graph_storage.py, graph_writes.py |
| Search and learning | library_runtime/document_rag.py, library_runtime/memory_ledger.py, library_parts/recall.py, graph_evidence.py, tfidf.py |
| Compilation, archive and datasets | librarian.py, library_parts/panel_consolidation.py, articles.py, graph_links.py, dataset.py, training.py |
| Letters and the mailbox | library_runtime/letters.py, library_parts/panel_letters.py, desk/reading-room.js |
| Compatibility router | library_runtime/router_dynamic.py, library_parts/routing_*.py and synthesis.py |

## Model management

Jarvis uses Google Live. The Librarian uses the configured local_studio Qwen4. The specialist team is dynamic. Provider configuration belongs outside this repository.

| Responsibility | Module in library_runtime |
|---|---|
| Google audio, local transcription and report playback | google_live.py, voice.py |
| API credentials, fixed endpoints, HTTP errors | credentials.py, provider_http.py |
| Discovery, price checks and peer status | catalog_sources.py, discovery.py |
| Persistent measurements and audit lifecycle | catalog.py, audits.py |
| Screening and model selection by Qwen | bench.py, assignments.py |
| Public subtask, local execution and fallback | panel_work.py, specialists.py |
| Direct evaluation and reproducible regression cases | evaluation.py (in-process self-retrieval check) |
| GPU arbitration, leases, attestation | gpu_broker.py |

Use the Model catalog button in the sidebar. The desktop view lives in desk/catalog.js and desk/catalog.css. Say “model status” or “refresh models” in a direct Jarvis conversation. An evaluation runs against completed folios and records the actual measured counts. Failed or unfinished runs stay in the journal for inspection.

## GPU broker

The arbiter in front of local model studio (`library_runtime/gpu_broker.py`, panel `gpu`, routes `GET/POST /api/gpu/broker`). The Librarian brain holds a resident profile (`brain-q8-me`, the configured `LIBRARY_LIBRARIAN_MODEL` + `LIBRARY_QUANT`); media panels (image/video/audio generation) take **exclusive leases** — evict-is-routable: a lease evicts the resident brain, and release routes back to it.

- **Queue pause, not expiry.** The Desk worker checks the broker before every dispatch. While a lease is active the queue pauses: open job deadlines extend by the granted pause time (`JobStore.extend_deadlines`, broker `pause_grant()`), so a long generation never expires a 3600s job. Paused ≠ failed. The idle agenda stays quiet too.
- **Identity attestation** on every model load (acquire with a model attests it): quant, context length, chat-template sha256, per-shard GGUF sha256 from the HF cache (newest snapshot only, mmproj excluded; background thread, cached by size+mtime), resident-since. State persists to `library/gpu_broker.json`.
- **Knobs:** `LIBRARY_GPU_BROKER=0` disables the pause signal · `LIBRARY_GPU_LEASE_TTL` (default 3600) · `LIBRARY_GPU_BRAIN_PROFILE` (default `brain-q8-me`). Studio is the source of truth for what is loaded — the broker never starts or stops a model, it arbitrates and records.
- The broker never blocks on Studio: every probe degrades to `unreachable`, and state survives a dead provider.

## Voice — the made voice

The Librarian's own voice (`library_runtime/voice.py`, panel `voice`, route `POST /api/jarvis/speech`): Kokoro-82M `af_heart`+`am_adam` 50/50 blend at speed 0.9 (voice-lab/VOICE.md), served by audio.cpp `kokoro_tts` on CPU at 127.0.0.1:8199 — GPU memory stays free for inference, so no GPU lease is taken. The library spawns/reuses that server (`~/.local/share/audio.cpp/audiocpp_server`, GGUF in `~/.local/share/the-library/kokoro/`, CUDA13 libs via `LD_LIBRARY_PATH`); enumerated lists are stretched with commas before synthesis. Piper Ryan is the never-fail fallback (recorded in the voice brief on `/api/jarvis/status`). Knobs: `LIBRARY_VOICE_BACKEND=piper|kokoro` · `LIBRARY_KOKORO_SPEED` · `LIBRARY_KOKORO_PORT` · `LIBRARY_KOKORO_THREADS`.

## One source tree

The Library lives on main. The root contains Jarvis, the Librarian, panels, memory and the desktop. The mesh directory contains the Android project, phone hub, browser room, bridges and Firestore tests. Run Gradle and npm from mesh. Both workflows live in .github/workflows. Android application IDs, service identifiers, state paths and existing download URLs stay stable so prior installations can upgrade in place.

- [Room and app setup](mesh/README.md)
- [Room server, Windows bridges and phone installation](mesh/public/assets/aistudio/README_2dab3089.md)
- [ChatGPT Work bridge](mesh/docs/CHATGPT_WORK.md)
- [Mesh architecture](mesh/docs/ARCHITECTURE.md)

Edit tracked files here. Treat installed bridge scripts, deploy directories, APKs and local runtime data as deployment outputs. Keep keys and per-host settings outside Git.

### Repo hygiene — only present code lives on main

Main holds presently working code and nothing else. The Librarian reads and
edits this tree, and a stale file on main is a wrong answer waiting to happen:
the Librarian edits `panels_v2.py` believing it edits the library, or trusts a
docstring that describes the previous generation.

- **Versions replace, never accumulate.** A new `panels_v2.py` or
  `library_runtime/router_dynamic.py`-style successor lands in the SAME commit that deletes
  its predecessor. No `_v2`/`_v3` files, no old router beside the new one.
  (Pruned 2026-12-13: panels_v2.py, panels_v3.py, router.py,
  model_discovery.py, lora_training_pipeline.py, dev_runner.py, smoke_test.py,
  test_suite.py, trials/, todo.json, TheLibrary.spec — all dead or superseded.)
- **Merged branches die.** A `proposal/*` branch merged into main is deleted
  on merge. `master`-style second lineages get reconciled into main or removed.
- **Dev tools earn their place.** A script stays only if it is wired in
  (deploy, tests, a documented workflow) — not because it once worked.
- **The audit is one command.** Reachability from the entry points
  (launch_library.py, deploy/, tests/) plus textual references; anything
  unreachable and unreferenced is pruned or documented as intentional
  (live_panels/* is loaded by path through library_runtime/hot_panels.py, and
  library_runtime/trial_child.py is launched as a subprocess — both look
  "dead" to an import graph and are alive).

## Live changes

For a live visual change, coding stages a validated set of fields. The Librarian checks the proposal. Acceptance publishes library/appearance.json atomically. The browser follows changes while open, and the private room forwards supported fields to Android. Android scales text within its theme limits. The ordinary file and code tools remain available for larger edits.

For a live Python panel, provide a build(registry, gateway, memory, panel_id) factory. Use the hotload action or panel editor. The new instance must build before replacing an existing one. Keep model assignments in the "panels" section of config/models.json (the single model-config source of truth). Use focused tests, verify the actual UI or output, and update this map. A change to an imported core module can require a service restart.

## Operating the host

Use the desktop launcher or http://127.0.0.1:8765 on the Library machine. The Reading Room opens at / for Jarvis, task handoffs, and the Journal. Use /workshop for panels, model settings, idle-work controls, and diagnostics. The primary-node service reads its local provider settings from ~/.config/the-library/. The Librarian uses local model studio's stable /v1 address. Studio owns loading, GPU configuration and worker ports. The queue waits when the requested model or quantization is unavailable. Jarvis uses Google Gemini 4 Live through library_runtime/google_live.py. Only chat turns and short recent chat history go to that endpoint. Desktop speech uses Vosk for streaming recognition, native Google audio for chat and the made Kokoro voice (audio.cpp, Piper fallback) for local reports. Android uses its device speech services.

Host processes inherit the ordinary operating system account. They can change real data. The trial tool instead starts a disposable Linux child with a minimal system-call allowlist, no filesystem opens or network access, and preloaded math libraries. This is intended for small pure calculations. Do not treat the ordinary code runner as isolated. Keep incoming control private. Internet access is outbound and independent of the room.

To test without changing personal memory, use a separate source checkout and LIBRARY_HOME. Disable initiatives with LIBRARY_IDLE_SECONDS=0, omit the mesh environment, and run python3 -m pytest -q tests. Check the active index with DocumentRAG.status and a source query. Never clear personal folios to reset a test.

### Optional Camofox page reader

The local Research panel can read an approved HTTPS page through an existing
[Camofox service](https://github.com/jo-inc/camofox-browser/blob/master/openapi.json)
when rendering is useful. Adoption is optional: the panel is not registered
unless both settings are valid in the Library process environment:

```sh
LIBRARY_CAMOFOX_URL=http://127.0.0.1:9377
LIBRARY_CAMOFOX_ALLOWED_ORIGINS=https://example.com,https://docs.example.com
```

Use exact origins for sites you are authorized to automate and a service bound
only to loopback. If that service requires a bearer access key, set
`LIBRARY_CAMOFOX_ACCESS_KEY` in the Library's private environment, never in Git
or prompt input. The adapter does not start or configure the service. It uses
a fresh session for each read and cleans up only that session, including after
a failed read. If cleanup fails, the result warns; the server's configured idle
expiry is the fallback. It does not import cookies, adopt Hermes tabs, automate
sign-in or submit forms. An offline service produces an error, not a fallback
or claimed success.

This is an additional read tool, not a change to the host-access settings.
The origin checks limit the URL supplied to the browser and the evidence the
adapter will return. Browser redirects and subresource requests still happen in
the service, so this is not network isolation. The bounded snapshot is untrusted
evidence and can be recorded in local activity and folios. Do not supply
credential-bearing URLs. Review any service telemetry separately before enabling.

Run `python -m pytest -q tests/test_camofox_reader.py` against the fake service
before adoption. An optional live smoke test needs the existing service already
running and an authorized test page: ask the Library to read it through
`camofox_reader`, then verify the summary and that the temporary session closed.
### Blue/Green core upgrades

The Librarian can inspect source freely. For a core edit it must use the
`blue_green` panel instead of rewriting or reloading the serving checkout.
This workflow does not change open-host filesystem, shell, account, or network
access. It is not enforcement against somebody using a raw terminal, Python,
or direct filesystem access to change system state.

1. Send `blue_green {action:"rehearse",changes:[{path,old,new}]}` (replace a
   unique exact string), or supply `{path,content}` for an entire source file.
   Up to sixteen bounded edits are tested together. The original Blue checkout
   must match its tracked Git commit exactly, or be a verified retained release.
2. Green boots the actual ASGI app and runs the baseline regression tests in a
   disposable Linux bubblewrap namespace with no external network, real home,
   provider credentials, production folios, or production index. Changed tests
   also get their own run. Only the isolated candidate and read-only system and
   Python dependency trees are mounted. Python runtime and test dependencies
   must already be installed. A missing tool, blocked user/network namespace,
   failed boot, or failing test produces no approval receipt and no unsandboxed
   fallback. A passing result is bound to the tested source, current baseline
   and selection; receipts are single-use, in-memory, and expire after 30
   minutes.
3. Review the result. Deliberately send `{action:"promote",receipt}` to keep the
   tested candidate in a separate release and select it for the next supported
   launch. This never edits or reloads the serving source, restarts a service,
   pushes to GitHub, or switches an in-flight request. `{action:"status"}`
   reports the running source and next-launch selection.
4. Decide separately whether and when to restart. `launch_library.py` validates
   the selected release before starting it with the same persistent Library
   data and live operator settings. The standalone launcher and **repository
   unit template** use it; a previously installed unit that still directly
   invokes Uvicorn will ignore the selection until its operator adopts the
   updated launcher. Do not make that deployment change automatically.
5. `{action:"rollback"}` selects the previous source for the next launch.
   If the app cannot start, run `python launch_library.py --rollback-release`
   from stable Blue with the same `LIBRARY_HOME`. This does not restore mutated
   runtime data or reverse schema migrations. Keep a backup before adopting a
   release that changes persistent data.

Host prerequisite on Ubuntu 24.04-style systems: with
`kernel.apparmor_restrict_unprivileged_userns=1`, unprivileged bwrap transitions
into the kernel's `unprivileged_userns` profile and loses `CAP_NET_ADMIN`, so
Green fails closed at loopback setup. Install the vendor `bwrap-userns-restrict`
profile (from the `apparmor-profiles` package,
`/usr/share/apparmor/extra-profiles/`) into `/etc/apparmor.d/` and load it with
`sudo apparmor_parser -r`. It lets bwrap build its namespaces while sandbox
children get no capabilities. Do not disable the global restriction instead.

Green releases are runtime data under `library/.blue-green/`, not a second Git
repository. Inactive release trees are excluded from normal document indexing.
Mutable custom panels and model/routing preferences use separate Library data
directories. Only tracked baseline source is copied to Green; local overlays and
provider accounts are intentionally not part of rehearsal.

### The Letterbox

Letters are folios. Each one is a JSON snapshot plus a readable Markdown
rendering in `library/letters/`, with a `thread_id` for sessions and `reply_to`
links back to the letters it answers. A letter is never deleted: unread or read
letters older than `LIBRARY_LETTERS_ARCHIVE_DAYS` (default 21) sink to
`archived` and stay on disk forever — disuse deepens the archive, nothing
removes it.

The library provides the mechanism; the Librarian makes the rules. N letters
can draw one reply linked to any or all of them (`letter_ids`, `thread_id`, or
everything unread), and whether and how letters group is the Librarian's
judgment each time, not a library rule. The desk reads the store directly and
answers inside the thread; the only delivery side channel is a post to a peer
on the Library's own built-in mesh hub (`LIBRARY_LETTERS_MESH_TARGETS`,
comma-separated). Each attempt is
stamped on the letter under `delivered`; a failed channel is recorded, never
fatal — the folio itself is the durable delivery.

The morning letter: `deploy/morning_letter.py compose` (systemd timer, 23:45
nightly) asks the Librarian, through the panel's brain chain, to write it. Its
content is entirely the Librarian's choice. The letter carries a `deliver_at`
of the coming dawn and waits there until the deliver timer (05:10) sends it.
Delivery is idempotent — a letter goes out once.

Operator knobs, all in the Library process environment:
`LIBRARY_LETTERS_MESH_TARGETS` (room targets per letter; empty disables the
mesh channel), `LIBRARY_LETTERS_TELEGRAM=0` (disable the ping),
`LIBRARY_LETTERS_ARCHIVE_DAYS` (aging threshold; 0 disables aging).
