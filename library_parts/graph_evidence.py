from __future__ import annotations

import os


import re
import datetime


from typing import Any, Dict, List, Optional


from library_parts.tfidf import _TfIdfIndex


class GraphEvidence:
    @staticmethod
    def _query_snippet(text: str, query: str, max_chars: int) -> str:
        """Extract a bounded passage around the best coverage of query terms."""
        limit = max(0, int(max_chars))
        clean = " ".join(str(text or "").split())
        if len(clean) <= limit:
            return clean
        if limit <= 2:
            return clean[:limit]
        query_terms = set(_TfIdfIndex._tokenize(query))
        spans = list(re.finditer(r"\b[a-z][a-z0-9]{1,}\b|\b\d+\b", clean.casefold()))
        if not query_terms or not spans:
            return clean[:limit]
        best = (-1, -len(clean))
        best_start = 0
        for match in spans:
            if match.group(0) not in query_terms:
                continue
            start = max(0, match.start() - limit // 3)
            window = clean[start:start + limit]
            coverage = len(query_terms.intersection(_TfIdfIndex._tokenize(window)))
            candidate = (coverage, -start)
            if candidate > best:
                best = candidate
                best_start = start
        end = min(len(clean), best_start + limit)
        snippet = clean[best_start:end]
        if best_start:
            snippet = "…" + snippet[1:]
        if end < len(clean):
            snippet = snippet[:-1] + "…"
        return snippet[:limit]

    def evidence_text(self, node: Dict[str, Any], query: str, max_chars: int = 180) -> str:
        """Read a source-backed, query-centered passage for a retrieved node."""
        text = node.get("content") or node.get("summary") or node.get("prompt") or ""
        source_path = node.get("full_path")
        if source_path and os.path.isfile(source_path):
            try:
                with open(source_path, "r", encoding="utf-8") as source:
                    text = source.read()
            except OSError:
                pass
        return self._query_snippet(text, query, max_chars)

    def recall_for_injection(self, query: str, top_k: int = 2, max_snippet_len: int = 180,
                             exclude_entry_id: Optional[str] = None) -> List[Dict[str, Any]]:
        """
        Retrieves compact, high-signal memory snippets specifically formatted
        for injection into the Prompt Optimizer without overwhelming context.
        """
        recalled = self.recall(query=query, top_k=top_k, depth=0, reinforce=False,
                               exclude_entry_id=exclude_entry_id)
        snippets = []
        for node in recalled:
            entry_id = node.get("entry_id") or node.get("id", "unknown")
            clean_text = self.evidence_text(node, query, max_snippet_len)
            created_at = node.get("created_at")
            if isinstance(created_at, datetime.datetime):
                created_at = created_at.isoformat()
            snippets.append({
                "entry_id": entry_id,
                "title": node.get("title", ""),
                "created_at": created_at,
                "text": clean_text,
                "relevance": round(float(node.get("recall_score", 0.0)), 2)
            })
        return snippets
