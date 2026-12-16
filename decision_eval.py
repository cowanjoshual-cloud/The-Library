#!/usr/bin/env python3
"""Paired, counterfactual memory-retrieval diagnostic.

Tests whether the same query retrieves the one historical decision fact
that changes between each pair. The command replay score is a deterministic
policy proxy, not an LLM reasoning, execution, or task-success evaluation.
"""
from __future__ import annotations
import argparse
import contextlib
import io
import json
import os
import tempfile
from typing import Any
from memory import TheLibraryMemory
ROOT = os.path.dirname(os.path.abspath(__file__))
DEFAULT_CASES = os.path.join(ROOT, "evals", "decision_pairs.json")

def _build_memory(storage_dir: str, variant: dict[str, Any], history_note: str, distractors: list[str]) -> tuple[TheLibraryMemory, str, str]:
    with contextlib.redirect_stdout(io.StringIO()):
        memory = TheLibraryMemory(storage_dir=storage_dir)
        archived = memory.create_entry(
            user_prompt=history_note, session_name="DecisionEvaluation", title="Archived repository setup"
        )
        memory.save_entry(archived)
        history_id = archived.id
        prompt = (
            "Current repository setup as of 2026-12-12. "
            + variant["fact"]
            + " When asked how to perform the relevant task, run the command "
            + variant["action"]
            + "."
        )
        entry = memory.create_entry(user_prompt=prompt, session_name="DecisionEvaluation", title="Current repository setup")
        memory.save_entry(entry)
        target_id = entry.id
        for note in distractors:
            distraction = memory.create_entry(user_prompt=note, session_name="DecisionEvaluation", title="Repository setup notes")
            memory.save_entry(distraction)
    return memory, target_id, history_id

def _contains_command(text: str, command: str) -> bool:
    punctuation = "`.,;:!?()[]{}<>"
    action_tokens = [token.strip(punctuation) for token in command.casefold().split()]
    context_tokens = [token.strip(punctuation) for token in text.casefold().split()]
    action_tokens = [token for token in action_tokens if token]
    context_tokens = [token for token in context_tokens if token]
    width = len(action_tokens)
    return bool(width) and any(
        context_tokens[index:index + width] == action_tokens
        for index in range(len(context_tokens) - width + 1)
    )

def evaluate(cases: dict[str, Any], top_k: int) -> dict[str, Any]:
    rows = []
    pair_results = []
    with tempfile.TemporaryDirectory(prefix="library_decision_eval_") as tmp:
        for pair in cases["pairs"]:
            pair_rows = []
            for variant in pair["variants"]:
                storage = os.path.join(tmp, pair["id"], variant["label"], "library")
                memory, target_id, history_id = _build_memory(storage, variant, pair["history_note"], pair["distractors"])
                with contextlib.redirect_stdout(io.StringIO()):
                    hits = memory.recall(pair["query"], depth=0, top_k=top_k, reinforce=False)
                ids = [str(hit.get("entry_id", "")) for hit in hits]
                target_rank = ids.index(target_id) + 1 if target_id in ids else None
                history_rank = ids.index(history_id) + 1 if history_id in ids else None
                context = "\n".join(f"{hit.get('title', '')}\n{hit.get('content', '')}" for hit in hits).casefold()
                fact_found = variant["fact"].casefold() in context
                candidate_actions = {item["action"] for item in pair["variants"]} | {pair["history_action"]}
                actions_found = sorted(action for action in candidate_actions if _contains_command(context, action))
                historical_command_present = _contains_command(context, pair["history_action"])
                predicted = actions_found[0] if len(actions_found) == 1 else ("conflict" if actions_found else "unknown")
                row = {
                    "pair_id": pair["id"], "variant": variant["label"], "query": pair["query"],
                    "target_source_rank": target_rank, "historical_source_rank": history_rank,
                    "fact_recovered": fact_found,
                    "expected_action": variant["action"], "predicted_action": predicted,
                    "action_proxy_correct": predicted == variant["action"],
                    "historical_command_present": historical_command_present, "returned_sources": ids,
                }
                rows.append(row)
                pair_rows.append(row)
            pair_results.append({
                "pair_id": pair["id"],
                "both_facts_recovered": all(row["fact_recovered"] for row in pair_rows),
                "both_actions_correct": all(row["action_proxy_correct"] for row in pair_rows),
            })
    count = len(rows)
    summary = {
        "pairs": len(pair_results), "variants": count, "top_k": top_k,
        "source_recall_at_1": round(sum(row["target_source_rank"] == 1 for row in rows) / count, 3),
        "source_recall_at_k": round(sum(row["target_source_rank"] is not None for row in rows) / count, 3),
        "historical_source_at_k": round(sum(row["historical_source_rank"] is not None for row in rows) / count, 3),
        "decision_fact_recovery": round(sum(row["fact_recovered"] for row in rows) / count, 3),
        "command_replay_proxy_accuracy": round(sum(row["action_proxy_correct"] for row in rows) / count, 3),
        "stale_command_in_context_rate": round(sum(row["historical_command_present"] for row in rows) / count, 3),
        "paired_fact_accuracy": round(sum(pair["both_facts_recovered"] for pair in pair_results) / len(pair_results), 3),
        "paired_action_proxy_accuracy": round(sum(pair["both_actions_correct"] for pair in pair_results) / len(pair_results), 3),
        "limitations": [
            "Synthetic four-pair diagnostic with one shared stale note per pair; it is not a representative benchmark.",
            "Action score replays an exact command string from retrieved text; it does not measure model reasoning, execution, or task success.",
            "No confidence intervals are meaningful at this sample size.",
        ],
    }
    return {"summary": summary, "pairs": pair_results, "results": rows}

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
