"""
Deferred Construction Prototype — arXiv 2612.21580 "Build on Recall"

Core idea: Skip expensive LLM-based memory construction when a cached memory
already answers the query. Only construct (via LLM) on cache miss.

This module implements `should_construct_now(query, cached_memories)` which
returns False when a prior memory sufficiently answers the query (skip LLM),
or True otherwise (need to construct).
"""

from typing import List, Dict, Any


def _tokenize(text: str) -> set:
    """Simple whitespace tokenizer for overlap computation."""
    return set(text.lower().split())


def _overlap_ratio(query_tokens: set, memory_text: str) -> float:
    """Compute the fraction of query tokens found in the memory text."""
    if not query_tokens:
        return 0.0
    mem_tokens = _tokenize(memory_text)
    intersection = query_tokens & mem_tokens
    return len(intersection) / len(query_tokens)


def should_construct_now(
    query: str,
    cached_memories: List[Dict[str, Any]],
    threshold: float = 0.6
) -> bool:
    """
    Determine whether LLM construction is needed for the given query.

    Returns False if any cached memory already answers the query well enough
    (token overlap >= threshold), meaning we can skip expensive construction.
    Returns True if no cached memory suffices and construction is needed.

    Args:
        query: The user or system query string.
        cached_memories: List of dicts with at least a 'content' key containing
                         the stored memory text. Optional 'metadata' dict allowed.
        threshold: Minimum fraction of query tokens that must appear in a
                   cached memory to consider it a hit (default 0.6).

    Returns:
        bool: True if construction is needed, False if cache hit suffices.
    """
    if not cached_memories:
        return True

    query_tokens = _tokenize(query)
    if not query_tokens:
        return True

    for memory in cached_memories:
        content = memory.get("content", "")
        ratio = _overlap_ratio(query_tokens, content)
        if ratio >= threshold:
            return False  # Cache hit — skip construction

    return True  # No sufficient cache hit — construct now
