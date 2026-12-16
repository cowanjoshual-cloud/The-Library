"""
Lazy-construction memory prototype inspired by arXiv 2612.21580.

Core idea: instead of eagerly constructing (summarizing/tagging) memories
on write, store raw entries and construct only the top-k hits on retrieval.
"""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass, field
from typing import Callable, Optional


@dataclass
class RawEntry:
    """A memory entry stored in its raw, unconstructed form."""
    entry_id: str
    text: str
    embedding: list[float]
    constructed: bool = False
    summary: Optional[str] = None
    tags: list[str] = field(default_factory=list)


@dataclass
class ConstructedEntry:
    """A raw entry after just-in-time construction."""
    entry_id: str
    text: str
    summary: str
    tags: list[str]
    score: float


def _cosine_similarity(a: list[float], b: list[float]) -> float:
    """Cosine similarity between two vectors."""
    dot = sum(x * y for x, y in zip(a, b))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(x * x for x in b))
    if norm_a == 0 or norm_b == 0:
        return 0.0
    return dot / (norm_a * norm_b)


def _make_id(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:12]


class LazyMemoryStore:
    """
    A memory store that defers construction until retrieval.

    - `store(text, embedding)` inserts a raw entry (no LLM call).
    - `retrieve(query_embedding, top_k)` finds top-k by cosine similarity,
      then constructs (summarizes + tags) only those hits.
    - A `constructor` callable receives (text) -> (summary, tags).
    """

    def __init__(self, constructor: Callable[[str], tuple[str, list[str]]]):
        self._entries: dict[str, RawEntry] = {}
        self._constructor = constructor
        self._construction_count: int = 0

    @property
    def size(self) -> int:
        return len(self._entries)

    @property
    def construction_count(self) -> int:
        """Total number of JIT constructions performed."""
        return self._construction_count

    def store(self, text: str, embedding: list[float]) -> str:
        """Store a raw entry. Returns the entry_id."""
        entry_id = _make_id(text)
        self._entries[entry_id] = RawEntry(
            entry_id=entry_id,
            text=text,
            embedding=embedding,
            constructed=False,
        )
        return entry_id

    def _construct(self, entry: RawEntry, score: float) -> ConstructedEntry:
        """Construct a single entry on demand."""
        summary, tags = self._constructor(entry.text)
        entry.constructed = True
        entry.summary = summary
        entry.tags = tags
        self._construction_count += 1
        return ConstructedEntry(
            entry_id=entry.entry_id,
            text=entry.text,
            summary=summary,
            tags=tags,
            score=score,
        )

    def retrieve(
        self, query_embedding: list[float], top_k: int = 3
    ) -> list[ConstructedEntry]:
        """
        Retrieve top-k entries by cosine similarity, constructing
        only those hits just-in-time.
        """
        if not self._entries:
            return []

        scored: list[tuple[float, RawEntry]] = []
        for entry in self._entries.values():
            sim = _cosine_similarity(query_embedding, entry.embedding)
            scored.append((sim, entry))

        scored.sort(key=lambda t: t[0], reverse=True)
        top = scored[:top_k]

        results: list[ConstructedEntry] = []
        for score, entry in top:
            results.append(self._construct(entry, score))
        return results

    def get_raw(self, entry_id: str) -> Optional[RawEntry]:
        """Retrieve a raw entry by id (no construction)."""
        return self._entries.get(entry_id)

    def is_constructed(self, entry_id: str) -> bool:
        """Check whether an entry has been constructed."""
        entry = self._entries.get(entry_id)
        return entry.constructed if entry else False
