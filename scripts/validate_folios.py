#!/usr/bin/env python3
"""Validate YAML frontmatter in folio .md files.

Scans all .md files in ~/library_project/library/folios/,
checks each has valid YAML frontmatter containing 'domain' and
'compiled_date' keys. Prints summary and exits 0 if all pass, 1 otherwise.
"""

import sys
import os
import re
from pathlib import Path

FOLIOS_DIR = Path(os.path.expanduser("~/library_project/library/folios"))
REQUIRED_KEYS = {"domain", "compiled_date"}
FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---", re.DOTALL)


def parse_frontmatter(text: str) -> dict | None:
    """Extract YAML frontmatter as a dict. Returns None if no valid frontmatter."""
    match = FRONTMATTER_RE.match(text)
    if not match:
        return None
    fm_text = match.group(1)
    result = {}
    for line in fm_text.splitlines():
        # Simple key: value parsing (no nested YAML needed for these folios)
        if ":" in line:
            key, _, val = line.partition(":")
            key = key.strip().lower()
            val = val.strip().strip('"').strip("'")
            if key and val:
                result[key] = val
    return result if result else None


def validate_file(path: Path) -> tuple[bool, str]:
    """Validate a single folio file. Returns (passed, reason)."""
    try:
        text = path.read_text(encoding="utf-8")
    except Exception as e:
        return False, f"read error: {e}"

    fm = parse_frontmatter(text)
    if fm is None:
        return False, "no valid YAML frontmatter found"

    missing = REQUIRED_KEYS - set(fm.keys())
    if missing:
        return False, f"missing keys: {', '.join(sorted(missing))}"

    return True, "ok"


def main() -> int:
    if not FOLIOS_DIR.is_dir():
        print(f"ERROR: directory not found: {FOLIOS_DIR}")
        return 1

    md_files = sorted(FOLIOS_DIR.glob("*.md"))
    if not md_files:
        print(f"No .md files found in {FOLIOS_DIR}")
        return 0

    passed = 0
    failed = 0
    failures: list[str] = []

    for f in md_files:
        ok, reason = validate_file(f)
        if ok:
            passed += 1
        else:
            failed += 1
            failures.append(f"{f.name}: {reason}")

    print(f"Validated {len(md_files)} folio files: {passed} passed, {failed} failed.")
    if failures:
        for line in failures:
            print(f"  FAIL: {line}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())