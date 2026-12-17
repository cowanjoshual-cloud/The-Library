#!/usr/bin/env python3
"""Simulate the TASR stopping rule from arXiv:2606.13814v3.

TASR fires when:
  1. The normalized answer repeats the previous round's answer, AND
  2. The isotonically calibrated logit margin > 0.25.

We simulate three synthetic multi-round scenarios and report rounds_used vs total_rounds.
"""

import json
from dataclasses import dataclass, field
from typing import List, Tuple

MARGIN_THRESHOLD = 0.25


@dataclass
class Round:
    answer: str
    logit_margin: float


@dataclass
class Scenario:
    name: str
    rounds: List[Round]


def tasr_stop(rounds: List[Round]) -> int:
    """Return the number of rounds used before TASR fires (or len(rounds) if never)."""
    for i in range(1, len(rounds)):
        if rounds[i].answer == rounds[i - 1].answer and rounds[i].logit_margin > MARGIN_THRESHOLD:
            return i + 1  # 1-indexed: we stop after this round
    return len(rounds)


def main():
    scenarios = [
        Scenario(
            name="converge_early",
            rounds=[
                Round("paris", 0.10),
                Round("paris", 0.35),   # repeat + margin > 0.25 -> stop here
                Round("paris", 0.40),
                Round("paris", 0.45),
                Round("paris", 0.50),
            ],
        ),
        Scenario(
            name="oscillate",
            rounds=[
                Round("paris", 0.10),
                Round("london", 0.20),
                Round("paris", 0.30),
                Round("london", 0.40),
                Round("paris", 0.50),   # repeat of round 3 answer but margin > 0.25 -> stop
                Round("london", 0.60),
                Round("paris", 0.70),
            ],
        ),
        Scenario(
            name="never_converge",
            rounds=[
                Round("paris", 0.10),
                Round("london", 0.20),
                Round("berlin", 0.30),
                Round("tokyo", 0.40),
                Round("cairo", 0.50),
            ],
        ),
    ]

    print("=" * 60)
    print("TASR Stopping Rule Simulation (arXiv:2606.13814v3)")
    print(f"Threshold: answer repeats previous round AND margin > {MARGIN_THRESHOLD}")
    print("=" * 60)

    for sc in scenarios:
        used = tasr_stop(sc.rounds)
        total = len(sc.rounds)
        saved_pct = (1 - used / total) * 100 if total > 0 else 0
        print(f"\nScenario: {sc.name}")
        for i, r in enumerate(sc.rounds):
            marker = " <-- STOP" if i + 1 == used and used < total else ""
            print(f"  Round {i+1}: answer={r.answer!r}, margin={r.logit_margin:.2f}{marker}")
        print(f"  Result: rounds_used={used} / total_rounds={total} (saved {saved_pct:.0f}%)")

    print("\n" + "=" * 60)
    print("Summary")
    print("=" * 60)
    for sc in scenarios:
        used = tasr_stop(sc.rounds)
        total = len(sc.rounds)
        print(f"  {sc.name:20s}: {used}/{total} rounds")


if __name__ == "__main__":
    main()
