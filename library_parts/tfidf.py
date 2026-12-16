from __future__ import annotations


import math
import re


from collections import Counter
from typing import Dict, List, Set


class _TfIdfIndex:
    """
    Tiny in-memory TF-IDF index for lexical recall without embeddings.
    Lightweight enough to run on the CPU alongside GPU inference.
    """

    # Common English stopwords to ignore
    _STOP: Set[str] = {
        "the", "and", "for", "are", "was", "this", "that", "with", "from",
        "have", "has", "had", "but", "what", "how", "its", "you",
        "your", "they", "their", "which", "when", "will", "been", "were",
        "into", "than", "then", "also", "each", "just", "can", "all",
        "any", "more", "some", "our", "about", "there", "would",
    }

    def __init__(self):
        # doc_id -> {token: tf}
        self._tf: Dict[str, Dict[str, float]] = {}
        # token -> doc count
        self._df: Counter = Counter()
        self._n_docs: int = 0

    @staticmethod
    def _tokenize(text: str) -> List[str]:
        normalized = (text or "").lower().replace("’", "'")
        normalized = re.sub(
            r"\b(can|could|do|does|did|is|are|was|were|should|would|must|will)n['`]t\b",
            r"\1 not", normalized,
        )
        tokens = re.findall(r"\b[a-z][a-z0-9]{1,}\b|\b\d+\b", normalized)
        return [t for t in tokens if t not in _TfIdfIndex._STOP]

    def index(self, doc_id: str, text: str):
        # Re-indexing a saved node must replace its old statistics, not count
        # the same document again on every application restart.
        self.remove(doc_id)
        tokens = self._tokenize(text)
        if not tokens:
            return
        tf_raw = Counter(tokens)
        total = sum(tf_raw.values())
        self._tf[doc_id] = {t: c / total for t, c in tf_raw.items()}
        for t in set(tokens):
            self._df[t] += 1
        self._n_docs += 1

    def remove(self, doc_id: str):
        if doc_id not in self._tf:
            return
        for t in self._tf[doc_id]:
            self._df[t] = max(self._df[t] - 1, 0)
        del self._tf[doc_id]
        self._n_docs = max(self._n_docs - 1, 0)

    def tokens(self, doc_id: str) -> Set[str]:
        """Return the indexed vocabulary for the full document, not its excerpt."""
        return set(self._tf.get(doc_id, {}))

    def score(self, doc_id: str, query_tokens: List[str]) -> float:
        if doc_id not in self._tf:
            return 0.0
        tf_map = self._tf[doc_id]
        n = max(self._n_docs, 1)
        total = 0.0
        for t in query_tokens:
            tf = tf_map.get(t, 0.0)
            df = self._df.get(t, 0)
            idf = math.log((n + 1) / (df + 1)) + 1.0  # smoothed IDF
            total += tf * idf
        return total


# ---------------------------------------------------------------------------
# TheLibraryMemory — the neural memory web
# ---------------------------------------------------------------------------
