"""memctrl_decay.py — Test the MemCtrl (arxiv 2612.16892) idea that
memory importance should factor in recency-weighted access frequency.

decay_score = access_count / (1 + days_since_creation)
"""

from dataclasses import dataclass, field
from datetime import datetime, timedelta


@dataclass
class MemoryEntry:
    content: str
    created_at: datetime
    access_count: int = 0

    def decay_score(self, now: datetime | None = None) -> float:
        """score = access_count / (1 + days_since_creation)"""
        if now is None:
            now = datetime.now()
        days_since_creation = (now - self.created_at).total_seconds() / 86400.0
        return self.access_count / (1.0 + days_since_creation)


def main():
    now = datetime(2026, 12, 13, 12, 0, 0)

    entries = [
        # Entry 1: brand new, high access
        MemoryEntry(
            content="User prefers Python over JavaScript",
            created_at=now - timedelta(hours=2),
            access_count=15,
        ),
        # Entry 2: 30 days old, moderate access
        MemoryEntry(
            content="Library project uses /home/josh/library_project",
            created_at=now - timedelta(days=30),
            access_count=12,
        ),
        # Entry 3: 90 days old, high access (heavily used)
        MemoryEntry(
            content="User name is Josh, host system is Ubuntu",
            created_at=now - timedelta(days=90),
            access_count=45,
        ),
        # Entry 4: 7 days old, low access
        MemoryEntry(
            content="MemCtrl paper discusses user control over memory",
            created_at=now - timedelta(days=7),
            access_count=3,
        ),
        # Entry 5: 180 days old, very high access (core identity)
        MemoryEntry(
            content="Identity: Librarian manages catalog and delegates tasks",
            created_at=now - timedelta(days=180),
            access_count=200,
        ),
    ]

    # Compute scores and rank
    scored = [(e, e.decay_score(now)) for e in entries]
    scored.sort(key=lambda x: x[1], reverse=True)

    print("=" * 70)
    print("MemCtrl Decay Score Ranking")
    print(f"  Formula: score = access_count / (1 + days_since_creation)")
    print(f"  Reference time: {now.isoformat()}")
    print("=" * 70)
    print()
    print(f"{'Rank':<6}{'Score':<12}{'Age(days)':<12}{'Accesses':<10}{'Content'}")
    print("-" * 70)

    for rank, (entry, score) in enumerate(scored, 1):
        age_days = (now - entry.created_at).total_seconds() / 86400.0
        print(f"{rank:<6}{score:<12.4f}{age_days:<12.1f}{entry.access_count:<10}{entry.content}")

    print()
    print("=" * 70)
    print("Observations:")
    print("  - High-access old entries (identity) still rank well due to volume")
    print("  - Fresh high-access entries dominate short-term")
    print("  - Old low-access entries decay toward zero")
    print("  - This matches MemCtrl's recency-weighted frequency model")
    print("=" * 70)


if __name__ == "__main__":
    main()
