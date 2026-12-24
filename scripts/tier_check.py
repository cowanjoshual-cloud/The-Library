#!/usr/bin/env python3
"""RD-L4 proof: tiered memory — writes land in the right tier, recall is
tier-scoped (agent sees own + library, never the other agent), legacy
untagged records stay visible everywhere, the L3 route seam files readable
digests, and the ledger lifecycle (retract) still governs recall.

Run:  ~/.local/share/the-library/voice-env/bin/python scripts/tier_check.py
Exit 0 = all checks pass.
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from library_runtime.memory_ledger import MemoryLedger  # noqa: E402
from library_parts.memory_tiers import TieredMemory  # noqa: E402

passed = 0
failed = 0


def check(name, cond):
    global passed, failed
    print(("PASS  " if cond else "FAIL  ") + name)
    if cond:
        passed += 1
    else:
        failed += 1


def ids(rows):
    return {r["memory_id"] for r in rows}


def main():
    tmp = tempfile.mkdtemp(prefix="tier_check_")
    ledger = MemoryLedger(os.path.join(tmp, "memory_records.jsonl"))
    tiers = TieredMemory(ledger, tmp)

    # 1. writes land in the right tier
    lib_rec = tiers.file("The greenhouse timer runs at dawn.", "library",
                         ["folio:greenhouse"])
    lb_rec = tiers.file("Librarian prefers evidence-backed decisions.",
                        "librarian", ["folio:librarian-1"], owner="librarian")
    co_rec = tiers.file("Operator wants short replies.", "concierge",
                        ["chat:2026-12-19"], owner="concierge")
    check("file() lands 3 records in the ledger", ledger.event_count >= 3)
    check("index counts 1 per tier",
          tiers.index.counts() == {"library": 1, "librarian": 1, "concierge": 1})

    # 2. recall is tier-scoped
    q = "greenhouse evidence replies"
    lib_view = ids(tiers.recall(q, perspective="library", k=10))
    lb_view = ids(tiers.recall(q, perspective="librarian", k=10))
    co_view = ids(tiers.recall(q, perspective="concierge", k=10))
    check("library perspective sees all three tiers",
          {lib_rec["id"], lb_rec["id"], co_rec["id"]} <= lib_view)
    check("librarian sees own + library, never concierge",
          {lib_rec["id"], lb_rec["id"]} <= lb_view and co_rec["id"] not in lb_view)
    check("concierge sees own + library, never librarian",
          {lib_rec["id"], co_rec["id"]} <= co_view and lb_rec["id"] not in co_view)

    # 3. legacy untagged record reads as library tier everywhere
    legacy = ledger.propose("Legacy claim from before tiers existed.",
                            source_refs=["folio:old"], confidence=0.8)
    legacy_lb = [r for r in tiers.recall("Legacy claim before tiers",
                                         perspective="librarian", k=10)
                 if r["memory_id"] == legacy["id"]]
    check("legacy record visible to librarian", bool(legacy_lb))
    check("legacy record reads as library tier",
          legacy_lb and legacy_lb[0]["tier"] == "library")

    # 4. route seam (L3 will call record_route with the real orchestrator route)
    route = {
        "route_id": "route-test-001",
        "request": "Summarize the greenhouse status.",
        "steps": [
            {"panel": "search", "action": "find",
             "summary": "Found greenhouse logs on shelf 3."},
            {"panel": "prompt_optimizer", "action": "refine",
             "summary": "Tightened the summary prompt."},
            {"panel": "records", "action": "file",
             "summary": "Filed the digest folio."},
        ],
        "final_answer": "Greenhouse is on schedule; soil moisture nominal.",
    }
    digest = tiers.record_route(route, tier="library")
    check("route digest filed", bool(digest.get("id")))
    route_hits = [r for r in tiers.recall("greenhouse route digest step",
                                          perspective="library", k=20)
                  if r["route_id"] == "route-test-001"]
    check("route records retrievable via recall (digest + steps)",
          len(route_hits) >= 2)
    check("route digest is a project_state record",
          any(r["type"] == "project_state" for r in route_hits))

    # 5. lifecycle inheritance: a retracted record leaves recall
    trans_rec = tiers.file("Transient claim to retract.", "library",
                           ["folio:transient"], confidence=0.9)
    ledger.retract(trans_rec["id"], "proof")
    check("retracted record leaves recall",
          trans_rec["id"] not in ids(tiers.recall("Transient claim retract",
                                                  perspective="library", k=10)))

    # 6. evidence contract: no source refs, no claim
    try:
        tiers.file("No evidence here.", "library", [])
        check("file() without source refs is refused", False)
    except ValueError:
        check("file() without source refs is refused", True)

    # 7. stats
    st = tiers.stats()
    check("stats: tagged + route counts sane",
          st["tagged"] >= 8 and st["routes"] == 1 and st["untagged_read_as"] == "library")

    # 8. route recorder: completed folio -> tiered route, idempotent
    import json as _json
    from library_parts import route_recorder
    entries_dir = os.path.join(tmp, "entries")
    os.makedirs(entries_dir, exist_ok=True)
    folio = {
        "id": "entry_proof_001", "status": "completed",
        "user_prompt": "What is the greenhouse status?",
        "steps": [{"panel_id": "search", "action": "find",
                   "functioning_explanation": "Found greenhouse logs."}],
        "synthesis": "Greenhouse nominal.",
    }
    with open(os.path.join(entries_dir, "entry_proof_001.json"), "w") as fh:
        _json.dump(folio, fh)
    with open(os.path.join(entries_dir, "entry_proof_002.json"), "w") as fh:
        _json.dump(dict(folio, id="entry_proof_002", status="failed"), fh)

    class FakeMemory:
        pass
    fm = FakeMemory()
    fm.tiers = tiers
    fm.entries_dir = entries_dir
    fm.archive_dir = None

    res1 = route_recorder.capture_routes(fm)
    check("recorder files the completed folio's route",
          res1["filed"] == 1 and "entry_proof_001" in res1["new_route_ids"])
    check("recorder skips failed folios",
          all(r != "entry_proof_002" for r in res1["new_route_ids"]))
    res2 = route_recorder.capture_routes(fm)
    check("recorder is idempotent (second pass files nothing new)",
          res2["filed"] == 0 and res2["skipped_existing"] >= 1)
    rt_hits = [r for r in tiers.recall("greenhouse status route",
                                       perspective="library", k=20)
               if r["route_id"] == "entry_proof_001"]
    check("recorded route retrievable via recall", len(rt_hits) >= 1)

    print(f"\n{passed} passed, {failed} failed  (scratch: {tmp})")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())