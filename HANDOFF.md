Handoff — The Library project (as of 2026-12-17 ~20:20)

You're continuing work on The Library (Josh's AI librarian desk, repo cowanjoshual-cloud/The-Library).

Locations & protocol:

Repo: /home/josh/The-Library (git, main only). Runtime the service runs: /home/josh/library_project. Service: systemctl --user restart the-library.service, port 8765. Deploy: edit in repo -> commit -> push -> sync runtime (git fetch && git reset --hard origin/main) -> restart -> verify. Keep GitHub to main only; no loose ends. Read first: EVOLUTION.md (standing brief, operating rules, backlog, log). Work the top unchecked item. Verify with live behavior, not just tests (suite was deleted at Josh's direction; 3-test cap if re-added).

Shipped this session (repo+runtime at 546208f, service verified live):

F4 — confirmed & marked shipped. 7f4b108 moved the Jarvis chat drawer wiring above the WebGL throw (TDZ-safe: hovered/tooltip/voiceState/voiceSwitches declared above; goToPreset/openFolio/gallery-refresh guarded on renderer) so the drawer + "filed as folio" indicator work in gallery-fallback mode. Browser-proof headless: drawer opens from masthead, persisted history renders with folio indicators, live reply files a folio (#895f448b -> entry on conversations shelf), Escape closes, reload persists 6 bubbles + 3 indicators, 0 non-WebGL errors. 8247cae fixed a boot crash-loop Josh's 7131cce introduced (dropped panel_id/name from ModelCheckPanel super().__init__) — panels back to 25. EVOLUTION.md marked + logged (7ba880a).

F5 — global search shipped & marked (3923493 + c4f973d log). GET /api/search?q= fans out to all nine shelves in parallel (ThreadPoolExecutor, 10 matches/shelf, each tagged with shelf id+label); "/" opens the "Search the Stacks" card; results render as shelf-tagged book pages in the reading area, clicking one opens that volume. state hoisted above the WebGL throw + shelf metadata seeded in gallery mode -> reading area and openFolio (F4 folio indicators) work without WebGL (no more /reading-room redirect). Headless-proof: 11 matches for "mailbox" across 3 shelves, folio page renders (157k chars), chat indicator opens the book on "/", 0 non-WebGL errors. /api/search live-checked (400 without q).

F6 — workshop inside the library, frontend shipped (546208f). Backend CRUD already existed (POST/PATCH/DELETE /api/panels; hot_panels persists new panels to disk and reloads at boot). Frontend: masthead "Panel Rooms" button + rooms-list overlay; the panel room gains a workshop strip — Save Inscription (PATCH), Add a Panel (POST "Open the Door"), Close This Room (DELETE with door-swing animation; core panels protected by PanelRegistry.is_core_panel). All wiring above the WebGL throw. Verified: curl POST/PATCH/DELETE all work; f6_persist_check survived a full service restart. Browser: rooms list opens, a room opens from it, UI edit + UI add landed server-side (both test panels confirmed in /api/panels). NOT browser-proven: delete-via-UI + room-closing assertion (test-script bug — see gotchas).

Loose ends (first candidates for the next run):

EVOLUTION.md not updated for F6 — backlog item still unchecked, no log line. Mark + log after browser confirmation.
F6 delete-via-UI browser proof: the verify script clicked #openPanelRoomsBtn while the #panelRoom overlay covered it (expected overlay stacking). Correct path: press Escape or click #prBack (Return to Balcony) first, then reopen Panel Rooms -> room -> Close This Room. Finish /tmp/l35_verify.py or rewrite step 5.
Two test panels left on the live service awaiting cleanup: f6_persist_check, f6_ui_added (DELETE /api/panels/{id}, or leave as harmless test data).
X5 — Studio /v1 lane stall (environmental). Library side shipped: local_reply capped (LIBRARY_LOCAL_REPLY_TIMEOUT_S=60, attempts=1 — 13ae0af) so a stalled Studio degrades honestly in ~2min instead of hanging up to 4x300s. Studio's own agent session monopolises the single llama slot (81k-token context); llama-server itself healthy (tasks ~6s, 153 t/s). Retest the Librarian's real answer once Studio's session is idle or Josh restarts Studio.

Remaining backlog: F7 day-book pulse digest, M3–M6.

Gotchas:

Service takes ~14–16s to boot (slow /v1/models at startup). sleep 16 after restart before curling; curls at 3s race it.
journalctl ... | grep -c traceback exits 1 when count is 0 — that's success, not failure.
Headless Chrome on this host has no WebGL under any flag. Verify UI with Playwright driving /usr/bin/google-chrome (--no-sandbox --disable-dev-shm-usage --disable-gpu); DOM-only checks pass; wiring above the WebGL throw is headless-testable. Playwright bundled Chromium not installed — must pass executable_path="/usr/bin/google-chrome".
world.js is an ES module — top-level functions are NOT on window; page.evaluate can't call refreshPanelRoomsList etc. Use UI clicks (page.click) or expose via window if a test needs it.
Overlays stack: opening #panelRoom from the #panelRooms list closes #panelRooms; a masthead button click is intercepted by any open .overlay.on. Escape or the room's back button first.
The browser panel tool (browser_navigate) only opens public sites — it can't reach 127.0.0.1:8765. Use Playwright headless for local verification.
The venv (/home/josh/.local/share/the-library/voice-env/bin/python) has no fastapi/uvicorn at top level for direct imports; to test shelf_api, stub a fake fastapi module (APIRouter/FastAPI/Query/responses.JSONResponse) then import. The service itself runs uvicorn fine (it has fastapi).
Josh's parallel commits can land between your fetches — 7131cce (his panel_model_check fix) dropped panel_id/name and crash-looped the service; fixed forward in 8247cae. After git reset --hard, re-run the boot smoke test (import + /api/health) before trusting a pull.
Pure-DOM UI above the WebGL throw is headless-testable; below-the-throw wiring is not. BOOK_PALETTES (line ~50) and state are above the throw; new UI follows the same pattern.
/api/letters list includes body (no second fetch). Mailroom shelf counts letters; conversations shelf keys by entry_id. The mailbox->Librarian wake path auto-files a grouped reply ~40s after a new letter.
Test data left behind (harmless): F3 roundtrip letters, chat_history.json test exchanges, f6_persist_check + f6_ui_added panels.
Env (LIBRARY_MODEL_AUDIT=1, LIBRARY_DESK=1, LIBRARY_IDLE_SECONDS=180) from ~/.config/the-library/unsloth.env via systemd EnvironmentFile.

Verify after any change: /api/health ok; /desk/world.js -> 200; journalctl --user -u the-library.service shows 0 tracebacks since restart; real chat POST answers and files a folio; GitHub has only main; runtime git log matches repo.

Josh's preferences: short replies; every claim backed by a tool call or citation; admit mistakes plainly; commit+push after each task.
