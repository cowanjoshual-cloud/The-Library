#!/usr/bin/env python3
"""Scan library/entries/*.json for health issues.

Checks:
  - Required keys: id, created_at, domain
  - Bloated entries (>500 KB)
  - Orphaned .md files without a matching .json

Exit 0 if healthy, 1 if any issues found.
"""

import json
import sys
from pathlib import Path

ENTRIES_DIR = Path(__file__).resolve().parent.parent / "library" / "entries"
REQUIRED_KEYS = {"id", "created_at", "domain"}
BLOAT_THRESHOLD = 500 * 1024  # 500 KB


def main() -> int:
    issues: list[str] = []

    json_files = sorted(ENTRIES_DIR.glob("*.json"))
    md_files = sorted(ENTRIES_DIR.glob("*.md"))

    if not json_files and not md_files:
        print("No entries found in", ENTRIES_DIR)
        return 0

    # --- Check JSON entries ---
    json_stems: set[str] = set()
    for jf in json_files:
        stem = jf.stem  # e.g. entry_20261215_...
        json_stems.add(stem)
        size = jf.stat().st_size

        # Bloat check
        if size > BLOAT_THRESHOLD:
            issues.append(f"BLOATED: {jf.name} ({size:,} bytes > 500 KB)")

        # Required keys check
        try:
            data = json.loads(jf.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            issues.append(f"PARSE ERROR: {jf.name} — {exc}")
            continue

        if not isinstance(data, dict):
            issues.append(f"NOT AN OBJECT: {jf.name} — top-level is {type(data).__name__}")
            continue

        missing = REQUIRED_KEYS - set(data.keys())
        if missing:
            issues.append(f"MISSING KEYS: {jf.name} — {', '.join(sorted(missing))}")

    # --- Orphaned .md check ---
    for mf in md_files:
        stem = mf.stem
        if stem not in json_stems:
            issues.append(f"ORPHANED MD: {mf.name} (no matching .json)")

    # --- Report ---
    print("=" * 60)
    print("ENTRY HEALTH REPORT")
    print(f"Directory: {ENTRIES_DIR}")
    print(f"JSON entries: {len(json_files)}  |  MD files: {len(md_files)}")
    print("=" * 60)

    if issues:
        for issue in issues:
            print(f"  ⚠  {issue}")
        print(f"\n{len(issues)} issue(s) found.")
        return 1
    else:
        print("  ✓ All entries healthy — no issues found.")
        return 0


if __name__ == "__main__":
    sys.exit(main())
