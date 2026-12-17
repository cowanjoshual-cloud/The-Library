#!/usr/bin/env python3
"""Scan library/entries/*.json and report entry statistics.

Counts total entries, total bytes, and groups by date prefix (YYYYMMDD).
Prints a summary table to stdout.
"""

import json
import os
import re
import sys
from collections import defaultdict
from pathlib import Path

ENTRIES_DIR = Path(__file__).resolve().parent.parent / "library" / "entries"
DATE_PATTERN = re.compile(r"entry_(\d{8})_")


def human_size(nbytes: int) -> str:
    """Return a human-readable size string."""
    for unit in ("B", "KB", "MB", "GB"):
        if nbytes < 1024:
            return f"{nbytes:.1f} {unit}"
        nbytes /= 1024
    return f"{nbytes:.1f} TB"


def main() -> None:
    if not ENTRIES_DIR.is_dir():
        print(f"ERROR: entries directory not found: {ENTRIES_DIR}", file=sys.stderr)
        sys.exit(1)

    json_files = sorted(ENTRIES_DIR.glob("*.json"))

    total_count = 0
    total_bytes = 0
    date_groups: dict[str, list[tuple[str, int]]] = defaultdict(list)
    errors: list[str] = []

    for fpath in json_files:
        try:
            size = fpath.stat().st_size
            match = DATE_PATTERN.search(fpath.name)
            date_prefix = match.group(1) if match else "UNKNOWN"
            # Format date as YYYY-MM-DD for readability
            if len(date_prefix) == 8:
                display_date = f"{date_prefix[:4]}-{date_prefix[4:6]}-{date_prefix[6:]}"
            else:
                display_date = date_prefix
            date_groups[display_date].append((fpath.name, size))
            total_count += 1
            total_bytes += size
        except OSError as e:
            errors.append(f"{fpath.name}: {e}")

    # Print summary table
    sep = "=" * 72
    print(sep)
    print("LIBRARY ENTRY STATISTICS")
    print(f"Directory: {ENTRIES_DIR}")
    print(sep)
    print()

    header = f"{'Date':<14} {'Entries':>8} {'Bytes':>12} {'Human Size':>12}"
    print(header)
    print("-" * 72)

    for date_key in sorted(date_groups.keys()):
        entries = date_groups[date_key]
        count = len(entries)
        bytes_sum = sum(sz for _, sz in entries)
        print(f"{date_key:<14} {count:>8} {bytes_sum:>12,} {human_size(bytes_sum):>12}")

    print("-" * 72)
    print(f"{'TOTAL':<14} {total_count:>8} {total_bytes:>12,} {human_size(total_bytes):>12}")
    print()

    if errors:
        print(f"Errors ({len(errors)}):")
        for err in errors:
            print(f"  - {err}")
        print()

    print(sep)
    print(f"Done. Scanned {total_count} JSON entries across {len(date_groups)} date(s).")


if __name__ == "__main__":
    main()
