#!/usr/bin/env python3
"""Scan library/entries/*.json, add "domain":"general" to entries missing the domain key.

Writes back in-place. Prints before/after counts of entries missing the domain key.
"""

import json
import sys
from pathlib import Path

ENTRIES_DIR = Path(__file__).resolve().parent.parent / "library" / "entries"
DEFAULT_DOMAIN = "general"


def main():
    json_files = sorted(ENTRIES_DIR.glob("*.json"))
    if not json_files:
        print(f"No JSON files found in {ENTRIES_DIR}")
        sys.exit(1)

    # Count before
    missing_before = 0
    for f in json_files:
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError) as e:
            print(f"  SKIP {f.name}: {e}")
            continue
        if "domain" not in data:
            missing_before += 1

    print(f"BEFORE: {missing_before} entries missing 'domain' key (out of {len(json_files)} total)")

    # Fix
    fixed = 0
    for f in json_files:
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError) as e:
            print(f"  SKIP {f.name}: {e}")
            continue
        if "domain" not in data:
            # Insert domain near the top for readability
            new_data = {"domain": DEFAULT_DOMAIN}
            new_data.update(data)
            f.write_text(json.dumps(new_data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            fixed += 1
            print(f"  FIXED: {f.name} -> domain='{DEFAULT_DOMAIN}'")

    # Count after
    missing_after = 0
    for f in json_files:
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        if "domain" not in data:
            missing_after += 1

    print(f"AFTER:  {missing_after} entries missing 'domain' key")
    print(f"Fixed {fixed} entries.")

    if missing_after == 0:
        print("SUCCESS: All entries now have a domain key.")
    else:
        print(f"WARNING: {missing_after} entries still missing domain.")
        sys.exit(1)


if __name__ == "__main__":
    main()
