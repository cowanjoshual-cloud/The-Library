# Library Annex

**One Library, many desks.** Install this once on a box (the Home laptop,
the GreenHouse laptop, …) and that box becomes a location-aware desk in
front of the main Library running on primary-node: same Librarian, same shared
memory — but the Librarian knows which box you're sitting at, and each
desk keeps a fast local cache ("quickload pack") of its own recent life.

> **Status: proposal + working prototype, for the Librarian to review.**
> This is a separate repo. It does **not** modify The Library in any way.
> [`DESIGN.md`](DESIGN.md) is the full spec, including the exact main-side
> changes that are the Librarian's to approve or reject (§6). Until the
> Librarian integrates those, the annex works against the main library's
> existing API (`/api/health`, `/api/panels`, `/api/chat`).

## The rules (Operator, 2026-12-14)

1. primary-node down ⇒ annexes down. Fine — no offline mode.
2. Nothing is private to an annex. Everything syncs to main, always.
3. Location awareness = every entry stamped with its origin box.
4. Per-box speed = local cache/quickload, main is source of truth.
5. Reconcile overnight (per-box summaries on main) + on demand (`sync`).

## Quickstart — Linux

```bash
./install_linux.sh                 # installs to ~/.local/bin/library-annex
library-annex init --name Home --main-url http://127.0.0.1:8765
library-annex health
library-annex chat "hello"
```

## Quickstart — Windows (Home / GreenHouse): one click

Double-click **`setup.cmd`**. It runs `install_windows.ps1`, which:

- copies the annex to `%LOCALAPPDATA%\LibraryAnnex`,
- pairs this box (identity named after the computer),
- creates desktop + Start-menu shortcuts ("Library Annex"),
- launches the annex REPL.

To complete pairing, edit `%USERPROFILE%\.library-annex\config.json` and
set `main_url` to the main library's tailnet address (until the Librarian
ships the tailnet bind + pairing flow — DESIGN.md §6). Then just use the
shortcut.

Optional single-file `LibraryAnnex.exe` (no Python needed on the box):
run `build_windows_exe.ps1` on a Windows machine with Python +
`pip install pyinstaller`.

## Commands

| Command | What it does |
|---|---|
| `init --name Home --main-url URL [--token T]` | pair this box as a desk |
| `health` | check main is up; refresh quickload |
| `panels` | list main's panels |
| `chat "…"` / `chat` | one exchange / interactive REPL |
| `note "…"` | journal a note from this box (queued) |
| `journal` | recent entries **from this box** |
| `quickload` | print this box's hotload pack |
| `sync` | on-demand reconciliation: replay queued entries to main, refresh pack |

If main is unreachable, entries queue locally and the annex says so
plainly — nothing pretends to have synced.

## Tests

```bash
python3 -m unittest discover -s tests -v
```

## Smoke test against a live main library (done 2026-12-14 on primary-node)

With the-library.service running on `127.0.0.1:8765`:

```bash
export LIBRARY_ANNEX_HOME=/tmp/annex-smoke
python3 annex.py init --name Home --main-url http://127.0.0.1:8765
python3 annex.py health      # {"status":"ok","panels":23,"entries":337}
python3 annex.py panels      # lists main's panels
python3 annex.py chat "hi, who are you?"
python3 annex.py journal     # stamped Home entries
python3 annex.py quickload
```

## Repo layout

- `DESIGN.md` — the spec (start here if you're the Librarian)
- `annex.py` — the client (Python stdlib only)
- `tests/test_annex.py` — unit tests (fake transport, no network)
- `install_linux.sh`, `install_windows.ps1`, `setup.cmd`, `annex.cmd`,
  `build_windows_exe.ps1` — one-click install/launcher assets

## Relationship to The Library

The annex talks to the main library exactly like the existing web GUI
does. Integrating annex support (tailnet bind, pairing tokens, origin
stamping in main entries, per-box overnight summaries) is a main-library
decision — see DESIGN.md §6 for the checklist. Nothing in this repo
requires main-side changes to run as a client.
