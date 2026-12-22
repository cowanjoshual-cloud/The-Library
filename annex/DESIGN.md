# Library Annex — Design Spec (Proposal for the Librarian)

Status: **PROPOSAL / PROTOTYPE — for Librarian review.**
This repository is separate from The Library. Nothing here has been merged
into The Library, and nothing here changes The Library. The Librarian
decides whether/how to integrate any of this into the main library. If the
Librarian says no, this repo still stands on its own as a client of the
main library's existing HTTP API.

Authored by primary-node-Hermes at Operator's direction, 2026-12-14.
Operator is the dreamer/product owner here, not the coder: treat the *intent*
sections (Experience, Principles) as authoritative and the *implementation*
sections as a concrete proposal to react to.

---

## 1. The dream, in one sentence

*Install once per box; then every box is a location-aware desk in the same
library, with a fast local cache of that desk's recent life.*

## 2. User experience (what a human actually does)

### Main Library (primary-node) — one-click install
1. Double-click the installer / run `install.sh`.
2. A desktop shortcut appears; the service auto-starts on login.
3. First run opens the UI. The library is usable immediately.
4. Optional first-run step: "Download the Librarian's brain" with a
   progress bar (a 35B Q8 model is ~20 GB — it is not part of the silent
   one click; the library runs, degraded concierge-only, before it lands).

### Annex (Home, GreenHouse, any other device) — one-click install
1. Double-click `setup.cmd` (Windows) or run `./install_linux.sh`.
2. The installer copies the app, creates an identity for this box
   ("this annex is **Home**"), creates desktop/Start-menu shortcuts, and
   launches the annex.
3. The annex connects to the main library in the background (tailnet
   address + per-device pairing token). No SSH windows, no ports, no
   `ssh -L` rituals.
4. Operator is in — talking to the *same* Librarian, with the *same* shared
   memory — but the Librarian knows he is sitting at Home, and the annex
   quickloaded Home's recent context so opening is instant.

## 3. Principles (Operator's decisions, 2026-12-14)

1. **primary-node down ⇒ annexes down. Fine.** No offline mode is required.
   The annex shows "can't reach the Library" and retries quietly
   (e.g. GreenHouse WiFi drops). This deletes offline sync/conflict
   resolution — deliberately.
2. **No private annex memory. Everything syncs to main, always,
   forever.** There is no per-device secret notebook. The main library
   is the single source of truth for memory/history.
3. **Location awareness is a label, not a partition.** Every memory,
   conversation and job is stamped with its origin box
   (`device_id`, device name, timestamp, via). Recall can foreground
   "last time *from this box*" while still searching all shared memory.
   Example: Operator on the Home laptop chatting via Telegram is a
   Home-stamped conversation in the shared memory.
4. **Per-box speed comes from a cache, not a separate truth.** Each
   annex keeps a local quickload pack (recent entries from its box,
   open threads, the per-box summary, health/panel cache) so startup
   and context assembly are fast. The cache is refreshed on connect;
   on any disagreement, **main wins**.
5. **Reconciliation is overnight + on-demand.**
   - *Overnight (on main):* sleep-time consolidation produces a short
     per-box summary ("Home Desk", "GreenHouse Desk", …). Annexes
     quickload from the summary first, deep memory second.
   - *On demand:* Operator (or the Librarian) says "sync this desk" —
     the annex pushes anything queued locally and pulls a fresh pack.
6. **The Librarian makes the rules; the library provides mechanisms.**
   (Existing Library design principle.) The annex is a mechanism:
   identity, stamping, cache, sync. Judgment about what a box's
   context means stays with the Librarian.

## 4. Architecture

```
┌──────────────────────────── primary-node (Main Library) ────────────────────────────┐
│ the-library.service  :8765  (proposed: tailnet bind + pairing-token auth)   │
│   ├─ Librarian + brain (:8888)      ├─ panels / jobs / desk (Jarvis)        │
│   ├─ shared memory & knowledge      ├─ entries stamped with origin box      │
│   └─ overnight per-box consolidation (sleep-time pass)                      │
└──────────────▲──────────────────────────────────▲───────────────────────────┘
               │ token-auth HTTPS-ish (tailnet)   │
        ┌──────┴───────┐                    ┌─────┴────────┐
        │ Annex: Home  │                    │ Annex: GH    │
        │ UI + cache   │                    │ UI + cache   │
        └──────────────┘                    └──────────────┘
```

- The annex is a **thin, location-aware client**: local UI/CLI, local
  journal + quickload cache, connection manager. It runs no brain and
  no panels of its own.
- Every request carries annex metadata (`device_id`, device name) —
  as headers today (`X-Library-Annex-Device/-Name`) and as a JSON
  `annex` field on chat requests, ready for main-side ingestion.

## 5. What this prototype proves (built, not aspirational)

`annex.py` (Python standard library only — nothing to pip-install):

- `init` — creates this box's identity (`device_id` UUID + name) in
  `~/.library-annex/config.json`.
- `health` / `panels` — read the main library's existing
  `GET /api/health` and `GET /api/panels`.
- `chat "…"` — `POST /api/chat` (the existing SSE endpoint); parses the
  `result` event; journals the exchange locally, stamped with this box.
- *(no prompt)* `chat` — interactive REPL (what the Windows shortcut opens).
- `note "…"` — journals a local note, queued (`synced: false`) until sent.
- `journal` — shows recent entries **from this box** (location-aware recall
  over the local cache).
- `quickload` — prints/builds this box's hotload pack: identity, last
  activity from this box, queued count, cached main health.
- `sync` — on-demand reconciliation: re-checks main, replays queued
  journal entries through the chat API, refreshes the quickload cache.
- If main is unreachable, chat/note entries are queued locally and the
  annex says so plainly. Nothing pretends to have synced.

Verified against the live primary-node library (see README "Smoke test").

## 6. Integration checklist — FOR THE LIBRARIAN (main-side, not done here)

Deliberately *not* implemented in this repo; each item is a main-library
change only the Librarian may make:

1. **Tailnet bind:** serve `:8765` on the tailnet interface (or keep
   loopback + a managed tunnel shipped by the annex installer).
2. **Pairing-token auth:** issue/revoke a token per annex at pairing;
   require it on annex-originated requests. Loopback/localhost stays
   keyless for the primary-node's own desk.
3. **Origin stamping:** ingest the annex metadata already sent by this
   client and stamp main-side entries/conversations with
   `device_id`/box name.
4. **Per-box quickload (main side):** serve a box-scoped context pack
   (recent-from-this-box + per-box summary) so the annex/Librarian
   hotload is one call, not a journal scan.
5. **Overnight consolidation:** per-box summary pages, produced by the
   existing sleep-time/idle pass pattern.
6. **Optional ingest endpoint** (`POST /api/annex/sync`) so queued
   notes can sync without a model turn each.

## 7. Per-box summary sketch (overnight output)

```markdown
# Home Desk — last consolidated 2026-12-14 03:00
- Open thread: ANT-E wiring harness, waiting on connector order
- Last session (Home): library annex spec agreed; main bind TBD
- Recurring context: Operator works from Home most weekdays
```

## 8. Non-goals (v1)

- Offline operation / local brain / local panels on annexes.
- Private or encrypted-on-annex memory (contradicts principle 2).
- Replacing the existing Jarvis desk UI; the annex reuses main's UI/API.
- Public-internet exposure of the main library. Tailnet/LAN only.

## 9. Phasing

1. **This repo:** spec + working thin client + Linux/Windows one-click
   installers (scripts; optional PyInstaller `.exe` build on Windows).
2. **Librarian review:** accept / amend / reject.
3. **If accepted:** main-side checklist (§6), then Home becomes the
   first real annex (replacing its hand-rolled SSH-tunnel setup),
   GreenHouse second.
4. **Later:** signed Windows installer, Android annex, GUI shell polish.
