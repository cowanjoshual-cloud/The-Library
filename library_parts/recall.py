from __future__ import annotations


import math

import datetime


from typing import Any, Dict, List, Optional, Set, Tuple


from library_parts.folios import _serialized_memory_method, _parse_dt, _hours_ago
from library_parts.tfidf import _TfIdfIndex


class Recall:
    @staticmethod
    def _deduplicate(results: List[Dict[str, Any]], limit: int) -> List[Dict[str, Any]]:
        """Remove repeated node IDs without collapsing distinct episodes.

        Similar titles and repeated template excerpts can describe different
        dates, outcomes, or project states, so text similarity is not identity.
        """
        kept: List[Dict[str, Any]] = []
        seen = set()
        for node in results:
            key = node.get("entry_id", node.get("id"))
            if key in seen:
                continue
            seen.add(key)
            kept.append(node)
            if len(kept) >= limit:
                break
        return kept

    def _weighted_adjacency(self) -> Dict[int, List[Tuple[int, float]]]:
        """id -> [(neighbour_id, weight)] for edges above the traversal threshold."""
        adjacency: Dict[int, List[Tuple[int, float]]] = {}
        for (a, b), w in self.edge_weights.items():
            if w < self.GRAPH_EDGE_MIN_WEIGHT:
                continue
            adjacency.setdefault(a, []).append((b, w))
            adjacency.setdefault(b, []).append((a, w))
        for neighbours in adjacency.values():
            neighbours.sort(key=lambda x: x[1], reverse=True)
        return adjacency

    @_serialized_memory_method
    def recall(
        self,
        query: str,
        depth: int = 0,
        top_k: int = 5,
        min_score: float = 0.01,
        reinforce: bool = False,
        dedupe: bool = True,
        exclude_entry_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """
        Time-aware episodic recall. Ordinary calls are read-only and do not
        follow legacy associative edges. Set depth > 0 to explicitly explore
        the graph, and reinforce=True only for deliberate learning experiments.

        Ranking is query-led: TF-IDF term evidence and token coverage dominate;
        exact phrase and title coverage add modest signals. A tiny recency
        tie-break applies generally and a larger one applies to temporal queries.
        Usage frequency and activation never raise unrelated records. Graph
        traversal and reinforcement are explicit opt-ins; the default path is
        read-only and does not scan the legacy adjacency map.

        Returns node dicts annotated with `recall_score`.
        """
        now = datetime.datetime.now()
        q_lower = query.lower()

        temporal_keywords = {
            "earlier", "recently", "today", "just", "before", "past",
            "history", "trend", "yesterday", "last time", "most recent",
            "latest", "current", "right now",
        }
        is_temporal = any(keyword in q_lower for keyword in temporal_keywords)

        query_tokens = _TfIdfIndex._tokenize(query)

        scored: List[Tuple[float, Dict[str, Any]]] = []
        score_map: Dict[int, float] = {}

        from .relevance import retired_sources, prefer_named_subject
        retired = retired_sources(self.ledger, query)
        for nd in self.nodes:
            doc_id = nd.get("entry_id", f"raw_{nd['id']}")
            if doc_id in retired or (exclude_entry_id is not None and doc_id == exclude_entry_id):
                continue
            created_dt = _parse_dt(nd["created_at"])
            elapsed_h = _hours_ago(created_dt)

            # Query match is the primary signal. Recency, past access count,
            # activation, and quality must not make unrelated records outrank
            # evidence that actually matches this request.
            semantic = self._tfidf.score(doc_id, query_tokens) / max(len(query_tokens), 1)
            indexed_tokens = self._tfidf.tokens(doc_id) | set(_TfIdfIndex._tokenize(
                " ".join([nd.get("title", ""), " ".join(nd.get("tags", []))])
            ))
            keyword_hits = sum(1 for token in query_tokens if token in indexed_tokens)
            coverage = keyword_hits / max(len(query_tokens), 1)
            title_tokens = _TfIdfIndex._tokenize(nd.get("title", ""))
            title_coverage = (
                sum(1 for token in query_tokens if token in title_tokens) / max(len(query_tokens), 1)
            )
            phrase_match = bool(query.strip()) and query.casefold().strip() in (
                (nd.get("title", "") + " " + nd.get("content", "")).casefold()
            )
            # Exact title / entry-id lookup: short conversational folios are
            # often retrieved by their exact title or a fragment of their
            # entry_id, neither of which TF-IDF body scoring rewards enough.
            def _norm(s):
                return " ".join(str(s).lower().replace("_", " ").split()).strip()
            exact_title_bonus = 2.0 if query.strip() and _norm(query) == _norm(nd.get("title", "")) else 0.0
            id_tokens = set(_TfIdfIndex._tokenize(str(doc_id).replace("_", " ")))
            id_bonus = 0.5 * (len(set(query_tokens) & id_tokens) / max(len(query_tokens), 1)) \
                if query_tokens and id_tokens else 0.0

            if keyword_hits == 0 and not is_temporal:
                continue
            if query_tokens and coverage < 0.2 and not is_temporal:
                continue

            # Tiny recency tie-break; only explicit time-oriented queries get
            # a meaningful recency signal. Durable facts do not expire merely
            # because they have not been recalled recently.
            recency_tiebreak = math.exp(-elapsed_h / self.HALF_LIFE_HOURS) * 0.05
            temporal_bonus = 0.75 if is_temporal and elapsed_h < 72.0 else 0.0
            exact_phrase_bonus = 1.0 if phrase_match else 0.0
            final_score = (
                semantic * 3.0
                + coverage * 1.5
                + title_coverage * 0.5
                + exact_phrase_bonus
                + exact_title_bonus
                + id_bonus
                + recency_tiebreak
                + temporal_bonus
            )

            if final_score >= min_score:
                scored.append((final_score, nd))
                score_map[nd["id"]] = final_score

        scored.sort(key=lambda x: x[0], reverse=True)
        if not depth:
            scored = prefer_named_subject(query, scored, self._tfidf)
            # Hybrid rerank (item 8b): TF-IDF coverage guards above already
            # admitted this pool; dense embeddings only reorder inside it
            # (lexical-weighted RRF). Copies are annotated, never live nodes.
            # embed_fn injectable via ``self._hybrid_embed_fn`` for tests;
            # None resolves the env singleton (lexical order when down).
            from library_runtime.hybrid_retrieval import rerank_hybrid
            pool = [dict(item[1]) for item in scored[:max(top_k, min(top_k * 6, 50))]]
            if len(pool) > 1:
                texts = [" ".join([n.get("title", ""), " ".join(n.get("tags", [])),
                                   n.get("content", "")]) for n in pool]
                # Contextual headers (item 8b): embed anchor+text on COPIES.
                from library_runtime.contextual_headers import embed_texts_with_headers, headers_for, store_for
                _hdrs = headers_for(pool, texts, "folio",
                                    store=store_for(getattr(self, "storage_dir", "")),
                                    generate_fn=getattr(self, "_contextual_header_fn", None))
                texts = embed_texts_with_headers(texts, _hdrs)
                seeds = rerank_hybrid(query, pool, texts,
                                      embed_fn=getattr(self, "_hybrid_embed_fn", None))[:top_k]
            else:
                seeds = pool
        else:
            seeds = [item[1] for item in scored[:top_k]]

        # BFS traversal over weighted legacy edges is an explicit exploration
        # mode. The production path is direct retrieval. Avoid scanning the legacy
        # 47k-edge graph at all unless the caller explicitly requests traversal.
        adjacency = self._weighted_adjacency() if depth > 0 else {}

        results: List[Dict[str, Any]] = []
        visited: Set[int] = set()
        if exclude_entry_id in self._id_to_node_idx:
            visited.add(self._id_to_node_idx[exclude_entry_id])
        queue = list(seeds)
        current_depth = depth

        while queue and current_depth >= 0:
            next_queue: List[Dict[str, Any]] = []
            for node in queue:
                nid = node["id"]
                if nid in visited:
                    continue
                visited.add(nid)
                node_copy = dict(node)
                node_copy["recall_score"] = round(score_map.get(nid, 0.0), 3)
                # Live nodes carry datetime timestamps; serialize the copies so
                # recalled context survives JSON (SSE results, folio context).
                for _ts_key in ("created_at", "last_accessed_at"):
                    _ts_val = node_copy.get(_ts_key)
                    if isinstance(_ts_val, datetime.datetime):
                        node_copy[_ts_key] = _ts_val.isoformat()
                results.append(node_copy)
                for other_id, _w in adjacency.get(nid, [])[: self.GRAPH_MAX_FANOUT]:
                    if other_id < len(self.nodes) and other_id not in visited:
                        next_queue.append(self.nodes[other_id])
            queue = next_queue
            current_depth -= 1

        # Reinforce only evidence actually returned to the caller.
        limit = top_k + depth
        results = self._deduplicate(results, limit) if dedupe else results[:limit]
        if reinforce and results:
            live_nodes = [self.nodes[r["id"]] for r in results if r["id"] < len(self.nodes)]
            self._hebbian_reinforcement(live_nodes, now)
            self.save_graph_state()

        return results
