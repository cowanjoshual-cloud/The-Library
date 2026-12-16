"""Measure a reproducible sample of real folios without reinforcing the test queries."""
import json
import subprocess
import sys
from .models import ROOT


def evaluate(lib):
    run = subprocess.run([sys.executable, "retrieval_eval.py", "--storage", lib.memory.storage_dir],
                         capture_output=True, text=True, timeout=120, cwd=ROOT)
    if run.returncode:
        return {"error": run.stderr[-500:] or "Retrieval evaluation failed", "exit_code": run.returncode}
    payload = json.loads(run.stdout)
    weakest = sorted(payload["results"], key=lambda r: r["source_rank"] or 999, reverse=True)[:2]
    return {"summary": payload["summary"], "weakest": [
        {"source": r["source"], "rank": r["source_rank"], "query": r["query"]} for r in weakest],
            "reproduce": "python3 retrieval_eval.py --limit 20 --top-k 5"}
