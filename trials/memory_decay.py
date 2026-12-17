#!/usr/bin/env python3
"""Exponential decay scoring for memory entries.

score = relevance * exp(-decay_rate * hours_since_access)

Tests with 3 mock entries at different ages (1h, 24h, 168h) using decay_rate=0.01.
Verifies that older entries rank lower than newer ones.
"""

import math
from dataclasses import dataclass


def compute_score(relevance: float, hours_since_access: float, decay_rate: float) -> float:
    """Compute decayed relevance score."""
    return relevance * math.exp(-decay_rate * hours_since_access)


@dataclass
class MemoryEntry:
    name: str
    relevance: float
    hours_since_access: float


def main():
    decay_rate = 0.01

    entries = [
        MemoryEntry("recent_note", relevance=1.0, hours_since_access=1),
        MemoryEntry("daily_log", relevance=1.0, hours_since_access=24),
        MemoryEntry("weekly_summary", relevance=1.0, hours_since_access=168),
    ]

    print(f"Exponential Decay Scoring (decay_rate={decay_rate})")
    print("=" * 55)
    print(f"{'Entry':<20} {'Age(h)':<10} {'Relevance':<12} {'Score':<12}")
    print("-" * 55)

    scores = []
    for entry in entries:
        score = compute_score(entry.relevance, entry.hours_since_access, decay_rate)
        scores.append((entry.name, score))
        print(f"{entry.name:<20} {entry.hours_since_access:<10.0f} {entry.relevance:<12.2f} {score:<12.6f}")

    # Verify ranking: older entries should have lower scores
    sorted_by_age = sorted(entries, key=lambda e: e.hours_since_access)
    print("\nRanking verification (newest -> oldest):")
    for i, entry in enumerate(sorted_by_age):
        score = compute_score(entry.relevance, entry.hours_since_access, decay_rate)
        print(f"  Rank {i+1}: {entry.name} (score={score:.6f})")

    # Assert monotonic decrease with age
    assert scores[0][1] > scores[1][1] > scores[2][1], \
        "FAIL: Scores do not decrease monotonically with age!"

    print("\n✓ PASS: Older entries rank lower. Monotonic decay confirmed.")
    print(f"  recent_note (1h)   -> {scores[0][1]:.6f}")
    print(f"  daily_log (24h)    -> {scores[1][1]:.6f} ({scores[1][1]/scores[0][1]*100:.1f}% of recent)")
    print(f"  weekly_summary(168h)-> {scores[2][1]:.6f} ({scores[2][1]/scores[0][1]*100:.1f}% of recent)")


if __name__ == "__main__":
    main()
