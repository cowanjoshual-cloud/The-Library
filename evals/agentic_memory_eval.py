#!/usr/bin/env python3
"""Deterministic task-level diagnostics for The Library's memory channels.

This evaluates evidence retrieval, temporal state filtering, quarantine, and
injection coverage without calling an LLM. It does not measure answer quality
or downstream task success.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
from typing import Any

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from memory import TheLibraryMemory

DEFAULT_CASES = os.path.join(ROOT, "evals", "agentic_memory_cases.json")


def _build_case(memory: TheLibraryMemory, case: dict[str, Any], distractor_count: int) -> tuple[dict[str, str], dict[str, str]]:
    episode_ids: dict[str, str] = {}
    claim_ids: dict[str, str] = {}
    for episode in case.get("episodes", []):
        entry = memory.create_entry(
            (episode.get("prefix", "") * int(episode.get("prefix_repeat", 1))) + episode["prompt"],
            session_name="AgenticMemoryEvaluation", title=episode["title"]
        )
        entry.complete(synthesis=episode.get("synthesis", "Evaluation fixture."), tags=episode.get("tags", []))
        memory.save_entry(entry)
        episode_ids[episode["key"]] = entry.id

    for index in range(distractor_count):
        noise = memory.create_entry(
            f"Unrelated index-maintenance heartbeat batch {index + 1:02d} completed.",
            session_name="AgenticMemoryEvaluation", title=f"Index maintenance {index + 1:02d}"
        )
        noise.complete(synthesis="Unrelated evaluation distractor.")
        memory.save_entry(noise)

    ledger = memory.ledger
    for op in case.get("claim_ops", []):
        action = op["op"]
        if action == "propose":
            source_key = op.get("source_episode")
            source_refs = [f"folio:{episode_ids[source_key]}"] if source_key else ["folio:eval-fixture"]
            record = ledger.propose(
                op["content"], kind=op.get("type", "fact"), source_refs=source_refs,
                confidence=op.get("confidence", 0.8), valid_from=op.get("valid_from"),
                valid_until=op.get("valid_until"), tags=op.get("tags", []),
                claim_key=op.get("claim_key"),
                depends_on=[claim_ids[key] for key in op.get("depends_on", [])],
            )
            claim_ids[op["key"]] = record["id"]
            if op.get("confirm", True):
                ledger.confirm(record["id"])
        elif action == "supersede":
            old_id = claim_ids[op["target"]]
            source_key = op.get("source_episode")
            source_refs = [f"folio:{episode_ids[source_key]}"] if source_key else None
            record = ledger.supersede(
                old_id, op["content"], kind=op.get("type"), source_refs=source_refs,
                confidence=op.get("confidence", 0.9), valid_from=op.get("valid_from"),
                valid_until=op.get("valid_until"), tags=op.get("tags"),
                claim_key=op.get("claim_key"),
                depends_on=([claim_ids[key] for key in op.get("depends_on", [])]
                            if "depends_on" in op else None),
            )
            claim_ids[op["key"]] = record["id"]
        elif action == "retract":
            ledger.retract(claim_ids[op["target"]], op.get("reason", "evaluation fixture"))
        else:
            raise ValueError(f"Unknown claim operation: {action}")
    return episode_ids, claim_ids


def _keys(hits: list[dict[str, Any]], reverse: dict[str, str], id_field: str) -> list[str]:
    return [reverse[str(hit.get(id_field, ""))] for hit in hits if str(hit.get(id_field, "")) in reverse]


def _recall(expected: list[str], observed: list[str]) -> float | None:
    if not expected:
        return None
    return len(set(expected) & set(observed)) / len(set(expected))


def evaluate(cases: dict[str, Any], top_k: int = 5) -> dict[str, Any]:
    rows = []
    distractor_count = max(0, int(cases.get("distractor_count_per_case", 8)))
    with tempfile.TemporaryDirectory(prefix="library_agentic_eval_") as temp_root:
        for case in cases["cases"]:
            storage = os.path.join(temp_root, case["id"])
            memory = TheLibraryMemory(storage_dir=storage)
            episode_ids, claim_ids = _build_case(memory, case, distractor_count)
            reverse_episodes = {value: key for key, value in episode_ids.items()}
            reverse_claims = {value: key for key, value in claim_ids.items()}
            query = case["query"]
            retrieval_started = time.perf_counter()

            episode_hits = memory.recall(query, depth=0, top_k=top_k, reinforce=False)
            claim_hits = memory.ledger.search(query, top_k=top_k, as_of=case.get("as_of"))
            injected = memory.recall_for_injection(query, top_k=min(top_k, 2), max_snippet_len=180)
            episode_keys = _keys(episode_hits, reverse_episodes, "entry_id")
            claim_keys = _keys(claim_hits, reverse_claims, "id")
            injection_by_key = {
                reverse_episodes.get(str(hit.get("entry_id", "")), ""): str(hit.get("text", ""))
                for hit in injected
            }

            expected_episodes = case.get("expected_episode_keys", [])
            forbidden_episodes = case.get("forbidden_episode_keys", [])
            expected_claims = case.get("expected_claim_keys", [])
            forbidden_claims = case.get("forbidden_claim_keys", [])
            injection_expect = case.get("injection_text")
            expected_found = bool(injection_expect and any(
                injection_expect.casefold() in body.casefold() for body in injection_by_key.values()
            ))

            insertion_order = [episode["key"] for episode in case.get("episodes", [])]
            insertion_order.extend(f"__distractor_{index + 1:02d}" for index in range(distractor_count))
            recent_keys = insertion_order[-top_k:]
            candidate_keys = [op["key"] for op in case.get("claim_ops", [])
                              if op["op"] == "propose" and not op.get("confirm", True)]
            review_keys = [key for key, record_id in claim_ids.items()
                           if memory.ledger.get(record_id).get("status") == "needs_review"]
            row = {
                "case_id": case["id"],
                "category": case.get("category", "unspecified"),
                "query": query,
                "answerable": bool(case.get("answerable", True)),
                "expected_episode_keys": expected_episodes,
                "episode_keys_at_k": episode_keys,
                "episode_source_recall": _recall(expected_episodes, episode_keys),
                "forbidden_episode_exposure": sorted(set(forbidden_episodes) & set(episode_keys)),
                "expected_claim_keys": expected_claims,
                "claim_keys_at_k": claim_keys,
                "claim_source_recall": _recall(expected_claims, claim_keys),
                "forbidden_claim_exposure": sorted(set(forbidden_claims) & set(claim_keys)),
                "needs_review_claim_keys": review_keys,
                "candidate_withheld": all(key not in claim_keys for key in candidate_keys) if candidate_keys else None,
                "injection_expected_text": injection_expect,
                "injection_text_recovered": expected_found if injection_expect else None,
                "injection_characters": sum(len(str(hit.get("text", ""))) for hit in injected),
                "recent_k_episode_recall": _recall(expected_episodes, recent_keys),
                "recent_k_false_retrieval": bool(recent_keys) if not case.get("answerable", True) else False,
                "no_memory_episode_recall": 0.0 if expected_episodes else None,
                "retrieval_ms": round((time.perf_counter() - retrieval_started) * 1000, 3),
            }
            if not row["answerable"]:
                row["false_retrieval"] = bool(episode_keys or claim_keys)
            rows.append(row)

    episode_recall_rows = [r["episode_source_recall"] for r in rows if r["episode_source_recall"] is not None]
    claim_recall_rows = [r["claim_source_recall"] for r in rows if r["claim_source_recall"] is not None]
    paired = [r for r in rows if r["expected_episode_keys"] and r["expected_claim_keys"]]
    summary = {
        "cases": len(rows),
        "top_k": top_k,
        "episode_source_recall_at_k": round(sum(episode_recall_rows) / max(len(episode_recall_rows), 1), 3),
        "claim_source_recall_at_k": round(sum(claim_recall_rows) / max(len(claim_recall_rows), 1), 3),
        "any_forbidden_episode_exposure_rate": round(sum(bool(r["forbidden_episode_exposure"]) for r in rows) / max(len(rows), 1), 3),
        "any_forbidden_claim_exposure_rate": round(sum(bool(r["forbidden_claim_exposure"]) for r in rows) / max(len(rows), 1), 3),
        "candidate_quarantine_rate": round(sum(r["candidate_withheld"] for r in rows if r["candidate_withheld"] is not None) / max(sum(r["candidate_withheld"] is not None for r in rows), 1), 3),
        "needs_review_dependency_cases": sum(bool(r["needs_review_claim_keys"]) for r in rows),
        "unanswerable_false_retrievals": sum(bool(r.get("false_retrieval")) for r in rows),
        "most_recent_k_unanswerable_false_retrievals": sum(
            bool(r["recent_k_false_retrieval"]) for r in rows if not r["answerable"]
        ),
        "injection_text_recovery": {
            "checked": sum(r["injection_text_recovered"] is not None for r in rows),
            "recovered": sum(r["injection_text_recovered"] is True for r in rows),
            "missing": [r["case_id"] for r in rows if r["injection_text_recovered"] is False],
        },
        "episode_recall_baselines": {
            "no_memory": round(sum(0.0 for _ in episode_recall_rows) / max(len(episode_recall_rows), 1), 3),
            "most_recent_k": round(sum(r["recent_k_episode_recall"] or 0.0 for r in rows) / max(len(episode_recall_rows), 1), 3),
        },
        "paired_channel_cases": len(paired),
        "limitations": [
            "Synthetic, hand-labeled engineering diagnostic; it is not a public benchmark or user-task accuracy estimate.",
            "No language model is called. Retrieval evidence and injection coverage are scored; answer reasoning, tool choice, and task success are not.",
            "Small cases are designed to probe known lifecycle and integration boundaries, not estimate broad population performance.",
            "Retrieval latency covers the local query and source-snippet read only; it is a rough diagnostic.",
        ],
    }
    return {"summary": summary, "cases": rows}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", default=DEFAULT_CASES)
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument("--out")
    args = parser.parse_args()
    if args.top_k < 1:
        parser.error("--top-k must be at least 1")
    with open(args.cases, encoding="utf-8") as source:
        cases = json.load(source)
    payload = evaluate(cases, args.top_k)
    rendered = json.dumps(payload, indent=2, ensure_ascii=False)
    print(rendered)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as destination:
            destination.write(rendered + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
