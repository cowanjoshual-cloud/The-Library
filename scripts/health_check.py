#!/usr/bin/env python3
"""Library health check — verifies core files and directories, prints JSON report."""

import json
import os
import sqlite3
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent  # ~/library_project


def check_database():
    """Check document_rag.sqlite3 exists and is readable."""
    db_path = BASE / "document_rag.sqlite3"
    result = {"check": "document_rag.sqlite3", "path": str(db_path)}
    if not db_path.exists():
        result["status"] = "error"
        result["detail"] = "File not found"
        return result
    try:
        conn = sqlite3.connect(str(db_path))
        conn.execute("SELECT count(*) FROM sqlite_master")
        conn.close()
        result["status"] = "ok"
        result["detail"] = "Readable, valid SQLite database"
    except Exception as e:
        result["status"] = "error"
        result["detail"] = f"Not readable: {e}"
    return result


def check_folios():
    """Count folio files in library/folios/."""
    folios_dir = BASE / "library" / "folios"
    result = {"check": "library/folios", "path": str(folios_dir)}
    if not folios_dir.exists():
        result["status"] = "error"
        result["detail"] = "Directory not found"
        return result
    files = [f for f in os.listdir(folios_dir) if f.endswith(".md")]
    count = len(files)
    result["count"] = count
    result["status"] = "ok" if count > 0 else "warn"
    result["detail"] = f"{count} folio(s) found"
    return result


def check_entries():
    """Count entry files in library/entries/."""
    entries_dir = BASE / "library" / "entries"
    result = {"check": "library/entries", "path": str(entries_dir)}
    if not entries_dir.exists():
        result["status"] = "error"
        result["detail"] = "Directory not found"
        return result
    files = [f for f in os.listdir(entries_dir) if f.endswith(".md")]
    count = len(files)
    result["count"] = count
    result["status"] = "ok" if count > 0 else "warn"
    result["detail"] = f"{count} entry(ies) found"
    return result


def check_memory_ledger():
    """Check memory_ledger size."""
    ledger_path = BASE / "memory_ledger.jsonl"
    result = {"check": "memory_ledger", "path": str(ledger_path)}
    if not ledger_path.exists():
        # Try alternate locations
        alt = BASE / "library" / "memory_ledger.jsonl"
        if alt.exists():
            ledger_path = alt
            result["path"] = str(alt)
        else:
            result["status"] = "warn"
            result["detail"] = "File not found (checked root and library/)"
            return result
    size_bytes = ledger_path.stat().st_size
    result["size_bytes"] = size_bytes
    result["status"] = "ok" if size_bytes > 0 else "warn"
    result["detail"] = f"{size_bytes} bytes"
    return result


def main():
    checks = [
        check_database(),
        check_folios(),
        check_entries(),
        check_memory_ledger(),
    ]
    overall = "ok"
    for c in checks:
        if c["status"] == "error":
            overall = "error"
            break
        elif c["status"] == "warn" and overall != "error":
            overall = "warn"
    report = {"overall_status": overall, "checks": checks}
    print(json.dumps(report, indent=2))
    return 0 if overall == "ok" else 1


if __name__ == "__main__":
    sys.exit(main())
