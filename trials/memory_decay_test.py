#!/usr/bin/env python3
"""Exponential decay scoring for agent memory entries.

score = relevance * exp(-lambda * age_days)

Tests with 5 synthetic memories of varying ages and relevance,
prints ranked results, and verifies higher-relevance/recent items rank first.
"""

import math
from datetime import datetime, timedelta

LAMBDA = 0.1  # decay rate per day
NOW = datetime(2026, 12, 15, 20, 49, 0)


def score_memory(relevance: float, age_days: float, lam: float = LAMBDA) -> float:
    """Compute decayed relevance score."""
    return relevance * math.exp(-lam * age_days)


def main():
    # 5 synthetic memories with varying ages and relevance
    memories = [
        {"id": "mem_1", "label": "High relevance, very recent (1 day)", "relevance": 0.95, "age_days": 1},
        {"id": "mem_2", "label": "Medium relevance, moderate age (30 days)", "relevance": 0.70, "age_days": 30},
        {"id": "mem_3", "label": "High relevance, old (90 days)", "relevance": 0.90, "age_days": 90},
        {"id": "mem_4", "label": "Low relevance, very recent (2 days)", "relevance": 0.30, "age_days": 2},
        {"id": "mem_5", "label": "Medium relevance, old (180 days)", "relevance": 0.60, "age_days": 180},
    ]

    # Score each memory
    for m in memories:
        m["score"] = score_memory(m["relevance"], m["age_days"])

    # Sort by score descending
    ranked = sorted(memories, key=lambda m: m["score"], reverse=True)

    print("=" * 70)
    print("Exponential Decay Scoring for Agent Memory")
    print(f"  lambda = {LAMBDA}, formula: score = relevance * exp(-lambda * age_days)")
    print("=" * 70)
    print()
    print(f"{'Rank':<6} {'ID':<8} {'Relevance':<12} {'Age(days)':<12} {'Score':<10} {'Label'}")
    print("-" * 70)
    for i, m in enumerate(ranked, 1):
        print(f"{i:<6} {m['id']:<8} {m['relevance']:<12.2f} {m['age_days']:<12} {m['score']:<10.4f} {m['label']}")

    # Verification: check that mem_1 (high relevance, recent) ranks first
    print()
    print("Verification:")
    top = ranked[0]
    assert top["id"] == "mem_1", f"Expected mem_1 to rank first, got {top['id']}"
    print(f"  PASS: Highest-ranked memory is {top['id']} (relevance={top['relevance']}, age={top['age_days']}d)")

    # Verify that a high-relevance old item scores lower than a medium-relevance recent item
    mem3_score = next(m["score"] for m in memories if m["id"] == "mem_3")  # high rel, 90d
    mem2_score = next(m["score"] for m in memories if m["id"] == "mem_2")  # med rel, 30d
    assert mem2_score > mem3_score, f"Expected mem_2 ({mem2_score:.4f}) > mem_3 ({mem3_score:.4f})"
    print(f"  PASS: Medium-relevance recent (mem_2, score={mem2_score:.4f}) outranks high-relevance old (mem_3, score={mem3_score:.4f})")

    # Verify monotonic decay: same relevance, increasing age => decreasing score
    for rel in [0.5, 0.8]:
        scores = [score_memory(rel, d) for d in [1, 10, 50, 100, 365]]
        assert all(scores[i] > scores[i+1] for i in range(len(scores)-1)), f"Non-monotonic decay at rel={rel}"
    print("  PASS: Decay is monotonically decreasing with age for fixed relevance")

    print()
    print("All checks passed.")


if __name__ == "__main__":
    main()
