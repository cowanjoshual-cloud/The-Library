"""Hybrid dense+lexical retrieval: embeddings ON TOP of the lexical lanes.

Design rule (queue item 8b, Operator 2026-12-13): lexical stays primary for
exact filenames, flags, and ports — dense embeddings only *rerank* the
candidate pool the lexical lane already admitted. Hybrid search therefore
never invents matches out of nothing: an item must pass the existing
lexical guards (ledger token overlap + number guard, DocumentRAG
minimum-match, folio TF-IDF coverage) before embeddings can promote it.

Fusion is Reciprocal Rank Fusion with a lexical bias:
``score = 2.0/(10+lexical_rank) + 1.0/(10+dense_rank)`` so a lexical
exact-hit (port, path, flag) cannot be buried by a merely topical dense
match, while a semantically-right paraphrase from deeper in the pool can
cross the top-k boundary ahead of a keyword-sharing distractor. (Standard
RRF k=60 would make dense cosmetic at these pool sizes ≤50.)

The dense lane is pluggable via ``LIBRARY_EMBEDDING_BACKEND``:
- ``http`` (default): an OpenAI-compatible ``/embeddings`` endpoint —
  ``LIBRARY_EMBEDDING_BASE_URL`` (default: ``LIBRARY_OPENAI_COMPATIBLE_BASE_URL``),
  ``LIBRARY_EMBEDDING_MODEL`` (default: discovered from ``/models`` — an id
  containing embed/bge/nomic/e5/mxbai/minilm; none found ⇒ dense disabled),
  ``LIBRARY_EMBEDDING_API_KEY`` (default: ``LIBRARY_OPENAI_COMPATIBLE_API_KEY``).
- ``fastembed``: in-process ONNX (``fastembed`` package), model from
  ``LIBRARY_EMBEDDING_MODEL`` (default ``BAAI/bge-small-en-v1.5``, 384-dim,
  CPU). Chosen on primary-node because Ollama's embedding runner is broken there
  (llama-server dies with "MoE cache requires a MoE model" on BERT
  embedders) and Studio was down; no server process to babysit — the
  library loads it itself, like the Kokoro voice server. Model files cache
  under ``LIBRARY_EMBEDDING_CACHE`` (default ``~/.local/share/the-library/fastembed``).

``LIBRARY_EMBEDDING_TIMEOUT`` bounds HTTP requests (default 8s);
``LIBRARY_HYBRID=0`` disables the lane outright.

Every failure (endpoint down, model missing, timeout, malformed payload)
degrades to the pre-hybrid lexical order, unchanged. A negative probe is
cached briefly so a dead endpoint is not retried on every call. Embeddings
are memoised by (model, text hash) in a small LRU — DocumentRAG chunks and
folio texts repeat across queries.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import threading
import time
import urllib.error
import urllib.request
from collections import OrderedDict
from typing import Any, Callable, Dict, List, Optional, Sequence

RRF_K = 10
LEXICAL_WEIGHT = 2.0
DENSE_WEIGHT = 1.0
# Pure RRF still lets a dense-favoured #2 overtake the lexical #1 when #1's
# dense rank is poor (2/(10+1) + 1/(10+5) < 2/(10+2) + 1/(10+1)) — the exact
# filename/port/title hit the module promises to protect gets buried. The
# anchor pins lexical #1 at fused rank 1 when it is at least half as
# semantically relevant as the best dense hit: clearly relevant exact hits
# stay first; only a lexical #1 the embeddings actively reject (near-zero
# dense score, e.g. a keyword stuffer) can be demoted by a strong semantic
# match. Proposal from Mercury, 2026-12-14 — validate on the gold eval
# (source@1) before adopting as permanent.
LEXICAL_ANCHOR_FRACTION = 0.5
_EMBED_TEXT_CHARS = 2000
_CACHE_MAX = 512
_NEG_TTL = 60.0

EmbedFn = Callable[[List[str]], Optional[List[List[float]]]]


def _getenv(*names: str) -> str:
    for name in names:
        value = os.environ.get(name, "").strip()
        if value:
            return value
    return ""


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


def _embedish(model_id: str) -> bool:
    mid = model_id.casefold()
    return any(tag in mid for tag in ("embed", "bge", "nomic", "e5-", "mxbai", "minilm", "snowflake", "jina"))


class EmbeddingClient:
    """OpenAI-compatible embeddings client with probe caching + memoisation."""

    def __init__(self, base_url: str = "", model: str = "", api_key: str = "",
                 timeout: Optional[float] = None, backend: str = ""):
        self.backend = (backend or os.environ.get("LIBRARY_EMBEDDING_BACKEND", "http")).strip().lower()
        self.base_url = (base_url or _getenv(
            "LIBRARY_EMBEDDING_BASE_URL", "LIBRARY_OPENAI_COMPATIBLE_BASE_URL")).rstrip("/")
        self._configured_model = model or _getenv("LIBRARY_EMBEDDING_MODEL")
        if self.backend == "fastembed" and not self._configured_model:
            self._configured_model = "BAAI/bge-small-en-v1.5"
        self._model: Optional[str] = self._configured_model or None
        self._fe_model = None  # lazy fastembed TextEmbedding instance
        self.api_key = api_key or _getenv(
            "LIBRARY_EMBEDDING_API_KEY", "LIBRARY_OPENAI_COMPATIBLE_API_KEY")
        try:
            self.timeout = float(timeout if timeout is not None
                                   else os.environ.get("LIBRARY_EMBEDDING_TIMEOUT", "8"))
        except ValueError:
            self.timeout = 8.0
        self._lock = threading.Lock()
        self._neg_until = 0.0
        self._cache: "OrderedDict[str, List[float]]" = OrderedDict()
        self.last_error = ""

    # -- transport ---------------------------------------------------------
    def _request(self, path: str, payload: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
        if not self.base_url:
            return None
        url = self.base_url + path
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        data = json.dumps(payload).encode() if payload is not None else None
        req = urllib.request.Request(url, data=data, headers=headers,
                                     method="POST" if payload is not None else "GET")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return json.loads(resp.read().decode("utf-8", "replace"))
        except (urllib.error.URLError, OSError, ValueError) as exc:
            self.last_error = f"{type(exc).__name__}: {exc}"
            return None

    def _discover_model(self) -> Optional[str]:
        raw = self._request("/models")
        if not raw:
            return None
        for entry in raw.get("data", []) or []:
            mid = str(entry.get("id", ""))
            if mid and _embedish(mid):
                return mid
        return None

    def available_model(self) -> Optional[str]:
        """Resolved embedding model id, or None when the lane is unusable.

        A failed probe (endpoint down / no embedding model listed) is
        negatively cached for _NEG_TTL so hot paths degrade quietly.
        """
        if os.environ.get("LIBRARY_HYBRID", "1").strip() == "0":
            return None
        if self.backend == "fastembed":
            with self._lock:
                if time.monotonic() < self._neg_until:
                    return None
            return self._configured_model or None
        if self._model:
            return self._model
        with self._lock:
            if time.monotonic() < self._neg_until:
                return None
        model = self._discover_model()
        with self._lock:
            if model:
                self._model = model
            else:
                self._neg_until = time.monotonic() + _NEG_TTL
        return model

    def _cache_key(self, model: str, text: str) -> str:
        return model + ":" + hashlib.sha256(text.encode("utf-8")).hexdigest()

    def embed(self, texts: List[str]) -> Optional[List[List[float]]]:
        """Embed texts (batch, with per-text fallback). None ⇒ lane down."""
        if not texts:
            return []
        model = self.available_model()
        if not model:
            return None
        cleaned = [str(t or "")[:_EMBED_TEXT_CHARS] for t in texts]
        results: List[Optional[List[float]]] = [None] * len(cleaned)
        missing: List[int] = []
        with self._lock:
            for i, text in enumerate(cleaned):
                hit = self._cache.get(self._cache_key(model, text))
                if hit is not None:
                    self._cache.move_to_end(self._cache_key(model, text))
                    results[i] = hit
                else:
                    missing.append(i)
        if missing:
            if self.backend == "fastembed":
                vectors = self._embed_fastembed([cleaned[i] for i in missing])
            else:
                vectors = self._embed_batch(model, [cleaned[i] for i in missing])
            if vectors is None:
                with self._lock:
                    self._neg_until = time.monotonic() + _NEG_TTL
                return None
            with self._lock:
                for idx, vec in zip(missing, vectors):
                    results[idx] = vec
                    key = self._cache_key(model, cleaned[idx])
                    self._cache[key] = vec
                    while len(self._cache) > _CACHE_MAX:
                        self._cache.popitem(last=False)
        return [vec if vec is not None else [] for vec in results]

    def _embed_fastembed(self, texts: List[str]) -> Optional[List[List[float]]]:
        """In-process ONNX embedding (lazy single-flight load, serialized)."""
        try:
            with self._lock:
                if self._fe_model is None:
                    from fastembed import TextEmbedding  # type: ignore[import-not-found]  # optional dep, lazy
                    cache_dir = _getenv("LIBRARY_EMBEDDING_CACHE") or os.path.expanduser(
                        "~/.local/share/the-library/fastembed")
                    os.makedirs(cache_dir, exist_ok=True)
                    self._fe_model = TextEmbedding(
                        model_name=self._configured_model, cache_dir=cache_dir)
                model = self._fe_model
            with self._lock:
                return [[float(x) for x in vec] for vec in model.embed(texts)]
        except Exception as exc:  # import error, model download failure, …
            self.last_error = f"fastembed {type(exc).__name__}: {exc}"
            return None

    def _embed_batch(self, model: str, texts: List[str]) -> Optional[List[List[float]]]:
        raw = self._request("/embeddings", {"model": model, "input": texts})
        vectors = self._parse_embeddings(raw, len(texts))
        if vectors is not None:
            return vectors
        # Some servers (older Ollama compat) only accept a single string.
        if len(texts) > 1:
            out: List[List[float]] = []
            for text in texts:
                one = self._parse_embeddings(
                    self._request("/embeddings", {"model": model, "input": text}), 1)
                if one is None:
                    return None
                out.append(one[0])
            return out
        return None

    @staticmethod
    def _parse_embeddings(raw: Optional[Dict[str, Any]], expected: int) -> Optional[List[List[float]]]:
        if not raw:
            return None
        data = raw.get("data")
        if not isinstance(data, list) or len(data) != expected:
            return None
        vectors: List[List[float]] = []
        for entry in data:
            emb = entry.get("embedding") if isinstance(entry, dict) else None
            if not isinstance(emb, list) or not emb:
                return None
            try:
                vectors.append([float(x) for x in emb])
            except (TypeError, ValueError):
                return None
        return vectors

    def status(self) -> Dict[str, Any]:
        model = self._configured_model or self._model
        enabled = os.environ.get("LIBRARY_HYBRID", "1").strip() != "0"
        return {
            "hybrid": enabled,
            "embedding_backend": self.backend,
            "embedding_base_url": self.base_url or None,
            "embedding_model": model,
            "embedding_model_source": ("env" if self._configured_model else
                                       ("discovered" if model else "unresolved")),
            "embedding_cached": len(self._cache),
            "embedding_last_error": self.last_error or None,
        }


_client: Optional[EmbeddingClient] = None
_client_lock = threading.Lock()


def get_embedder() -> EmbeddingClient:
    global _client
    with _client_lock:
        if _client is None:
            _client = EmbeddingClient()
        return _client


def reset_embedder() -> None:
    """Test/ops hook: drop the singleton so env changes take effect."""
    global _client
    with _client_lock:
        _client = None


def status_brief() -> Dict[str, Any]:
    try:
        return get_embedder().status()
    except Exception:  # pragma: no cover - status must never break a lane
        return {"hybrid": False, "embedding_model": None}


def rerank_hybrid(query: str, items: List[Dict[str, Any]], texts: List[str],
                  embed_fn: Optional[EmbedFn] = None) -> List[Dict[str, Any]]:
    """RRF-rerank ``items`` (already in lexical order) by dense similarity.

    ``texts[i]`` is the embeddable text for ``items[i]``. Annotates each
    item dict in place with ``lexical_rank``, ``dense_score`` and
    ``hybrid_score`` and returns the items in fused order. When no embedder
    is reachable the input order is returned untouched (lexical degraded
    mode) — callers slice after this call either way.
    """
    if len(items) <= 1 or len(texts) != len(items):
        return items
    fn: EmbedFn = embed_fn or get_embedder().embed
    try:
        vectors = fn([query] + list(texts))
    except Exception:
        vectors = None
    if not vectors or len(vectors) != len(items) + 1:
        return items
    qvec = vectors[0]
    dense_scores = [cosine(qvec, vec) for vec in vectors[1:]]
    dense_order = sorted(range(len(items)), key=lambda i: dense_scores[i], reverse=True)
    dense_rank = {idx: rank + 1 for rank, idx in enumerate(dense_order)}
    for i, item in enumerate(items):
        lexical_rank = i + 1
        item["lexical_rank"] = lexical_rank
        item["dense_score"] = round(dense_scores[i], 4)
        item["hybrid_score"] = round(
            LEXICAL_WEIGHT / (RRF_K + lexical_rank) + DENSE_WEIGHT / (RRF_K + dense_rank[i]), 6)
    fused = sorted(items, key=lambda it: it["hybrid_score"], reverse=True)
    anchor = items[0]
    if anchor is not fused[0]:
        best_dense = max(dense_scores)
        if best_dense > 0 and dense_scores[0] >= LEXICAL_ANCHOR_FRACTION * best_dense:
            anchor["lexical_anchor"] = True
            fused.remove(anchor)
            fused.insert(0, anchor)
    return fused
