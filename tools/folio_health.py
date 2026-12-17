#!/usr/bin/env python3
"""folio_health.py – scan library/entries/*.md and report structural health.

Checks:
  1. Title extraction from the first markdown heading (# …).
  2. Presence of required metadata fields: Domain, Compiled Date.
  3. Reports missing / malformed folios.
  4. Prints a summary table.
"""
import re
import sys
from pathlib import Path

ENTRIES_DIR = Path(__file__).resolve().parent.parent / "library" / "entries"
REQUIRED_FIELDS = ["Domain", "Compiled Date"]


def extract_title(text: str) -> str | None:
    """Return the text of the first markdown H1 heading, or None."""
    m = re.search(r'^#\s+(.+)$', text, re.MULTILINE)
    return m.group(1).strip() if m else None


def check_required_fields(text: str) -> list[str]:
    """Return a list of missing required field names."""
    missing = []
    for field in REQUIRED_FIELDS:
        # Look for the field name anywhere (table row, bold key, etc.)
        if not re.search(rf'\b{re.escape(field)}\b', text):
            missing.append(field)
    return missing


def main() -> None:
    md_files = sorted(ENTRIES_DIR.glob("*.md"))
    if not md_files:
        print(f"No .md files found in {ENTRIES_DIR}")
        sys.exit(0)

    # Header
    col_file = 52
    col_title = 40
    col_status = 30
    header = (
        f"{'File':<{col_file}}"
        f"{'Title':<{col_title}}"
        f"{'Status':<{col_status}}"
        f"Missing Fields"
    )
    sep = "-" * len(header)
    print(sep)
    print(header)
    print(sep)

    ok_count = 0
    warn_count = 0
    err_count = 0

    for fp in md_files:
        try:
            text = fp.read_text(encoding="utf-8", errors="replace")
        except Exception as exc:
            print(f"{fp.name:<{col_file}}{'(read error)':<{col_title}}{'ERROR':<{col_status}}{exc}")
            err_count += 1
            continue

        title = extract_title(text)
        missing = check_required_fields(text)

        # Truncate long names/titles for display
        disp_file = fp.name if len(fp.name) <= col_file else fp.name[:col_file - 3] + "..."
        disp_title = (title or "(no heading)")
        if len(disp_title) > col_title:
            disp_title = disp_title[:col_title - 3] + "..."

        if title is None and missing:
            status = "ERROR"
            err_count += 1
        elif missing:
            status = "WARN"
            warn_count += 1
        else:
            status = "OK"
            ok_count += 1

        missing_str = ", ".join(missing) if missing else "-"
        print(f"{disp_file:<{col_file}}{disp_title:<{col_title}}{status:<{col_status}}{missing_str}")

    # Summary
    total = len(md_files)
    print(sep)
    print(f"Total: {total}  |  OK: {ok_count}  |  WARN: {warn_count}  |  ERROR: {err_count}")


if __name__ == "__main__":
    main()
