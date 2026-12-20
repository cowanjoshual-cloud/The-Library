# Worker/evals batch results

Base: e134fe7 (main). Worktree: lib-w-evals, branch worker/evals.

- python evals/agentic_memory_eval.py — exit 0. Completed: retrieval_ms 2.368, false_retrieval false, no crashes or repetition loops.
- python evals/gold_eval.py — exit 0. 3 cases (workshop-meeting, workshop-sensor, workshop-supplies); dry_injected_coverage_mean 0.0 across all; judge means null (no judge wired yet); 0 hallucinations, 0 judge errors.

Verdict: both evals execute cleanly against live code; baseline coverage is 0.0, expected pre-judge wiring. No file changes (read-only batch).
