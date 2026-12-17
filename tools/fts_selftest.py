#!/usr/bin/env python3
"""FTS5 self-test for document_rag.sqlite3.

Opens the RAG database, runs a single FTS5 MATCH query against the
chunks_fts index, prints matched row count and query time in ms,
and exits nonzero on any failure.
"""
import os
import sqlite3
import sys
import time

DB_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "library",
    "document_rag.sqlite3",
)

TEST_QUERY = "system OR architecture OR memory"


def main():
    if not os.path.isfile(DB_PATH):
        print(f"FAIL: database not found at {DB_PATH}", file=sys.stderr)
        return 1

    try:
        conn = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
        cur = conn.cursor()

        # Verify FTS table exists
        cur.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='chunks_fts';"
        )
        if cur.fetchone() is None:
            print("FAIL: chunks_fts table not found", file=sys.stderr)
            return 1

        # Run FTS5 MATCH query and time it
        t0 = time.perf_counter()
        cur.execute(
            "SELECT rowid, rank FROM chunks_fts WHERE chunks_fts MATCH ? ORDER BY rank LIMIT 20;",
            (TEST_QUERY,),
        )
        rows = cur.fetchall()
        elapsed_ms = (time.perf_counter() - t0) * 1000

        print(f"FTS5 self-test PASSED")
        print(f"  Query:   {TEST_QUERY}")
        print(f"  Matches: {len(rows)}")
        print(f"  Time:    {elapsed_ms:.2f} ms")

        conn.close()
        return 0

    except Exception as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
