# Worker/health batch results

Base: e134fe7 (main). Worktree: lib-w-health, branch worker/health.

- scripts/health_check.py — exit 0. library/entries "directory not found" entries are worktree artifacts (runtime data lives at ~/library_project/library and is gitignored in worktrees), not product faults.
- tools/folio_health.py / tools/entry_health.py — run cleanly; "no entries found" same reason.
- tools/rag_health_report.py — exit 0. PRAGMA integrity_check ok. Documents: 1666, Chunks: 38183, orphan documents 0, orphan chunks 0, duplicate pairs 0.

Verdict: health tooling runs; live library index integrity verified (1666 docs / 38183 chunks, clean). No file changes (read-only batch).
