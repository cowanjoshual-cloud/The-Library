"""Contextual retrieval headers: session anchors prepended before embedding.

Queue item 8b (Operator, 2026-12-13): LLM-generated 1-2 sentence anchors that
situate a chunk/folio/claim in its originating session/document, prepended
to the text *before embedding* (never to the evidence returned to the
model), so dense retrieval matches on session context, not just chunk words.

Rules that shape this module:
- The header is an embedding-side prefix only. Source text, folios, ledger
  records, and DocumentRAG rows are never mutated; the header rides along
  as a ``contextual_header`` annotation so Operator/Jarvis can see exactly what
  was embedded (transparency rule).
- Generation is cached by (kind, source id, text hash) in
  ``library/contextual_headers.json`` (or ``LIBRARY_CONTEXTUAL_HEADERS_FILE``).
  LLM generation is explicit — an injected ``generate_fn(prompt) -> str``
  (the Memory panel supplies one through the gateway) or a pre-fill pass —
  never a silent model call on the hot recall path. With no generator, or
  when the brain lane is down, a deterministic anchor is built from the
  item's own metadata (title/path/tags/claim_key/date/source_refs), which
  is a true session anchor albeit not LLM prose. Every failure degrades to
  the deterministic header, and ``LIBRARY_CONTEXTUAL_HEADERS=0`` disables
  the lane entirely (raw text embedded, exactly as before hybrid headers).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
from typing import Any, Callable, Dict, List, Optional

_MAX_HEADER_CHARS = 400
_REFUSALS = ("i cannot", "i can't", "as an ai", "i am unable", "i'm unable")


def enabled() -> bool:
    return os.environ.get("LIBRARY_CONTEXTUAL_HEADERS", "1").strip() != "0"


def _clean(value: Any, limit: int = 160) -> str:
    text = " ".join(str(value or "").split())
    return text[:limit].strip(" |#")


def _source_id(item: Dict[str, Any], kind: str) -> str:
    if kind == "claim":
        return str(item.get("id") or item.get("claim_key") or "")
    if kind == "document":
        return f"{item.get('path') or item.get('source') or ''}#{item.get('chunk_index', 0)}"
    return str(item.get("entry_id") or item.get("id") or item.get("title") or "")


def header_key(kind: str, item: Dict[str, Any], text: str) -> str:
    raw = f"{kind}|{_source_id(item, kind)}|{text}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def deterministic_header(item: Dict[str, Any], text: str, kind: str) -> str:
    """A 1-2 sentence session anchor built from the item's own metadata."""
    if kind == "claim":
        bits = []
        ctype = _clean(item.get("type") or "memory", 40)
        bits.append(f"curated {ctype} claim")
        if _clean(item.get("claim_key")):
            bits.append(f"in slot {_clean(item.get('claim_key'))}")
        if item.get("tags"):
            bits.append("tagged " + ", ".join(_clean(t, 40) for t in item["tags"][:5]))
        if item.get("source_refs"):
            bits.append("sourced from " + ", ".join(_clean(r, 60) for r in item["source_refs"][:3]))
        if _clean(item.get("updated_at"), 10):
            bits.append(f"updated {_clean(item.get('updated_at'), 10)}")
        return ("This is a " + ", ".join(bits) +
                ". Read it as a maintained fact about its project, with its source folios as provenance.\n")
    if kind == "document":
        title = _clean(item.get("title")) or "untitled document"
        path = _clean(item.get("path") or item.get("source"), 200)
        chunk = item.get("chunk_index", 0)
        where = f" ({path}, chunk {chunk})" if path else f" (chunk {chunk})"
        return (f"This chunk is from the document '{title}'{where}. "
                "Read it as part of that document, in its original context, not as a standalone statement.\n")
    # folio / generic session record
    title = _clean(item.get("title")) or "untitled session folio"
    bits = [f"session folio '{title}'"]
    if item.get("tags"):
        bits.append("tagged " + ", ".join(_clean(t, 40) for t in item["tags"][:5]))
    when = _clean(item.get("created_at"), 10)
    if when:
        bits.append(f"recorded {when}")
    return ("This passage comes from the " + ", ".join(bits) +
            ". It is evidence from that session, not a timeless general rule.\n")


def header_prompt(item: Dict[str, Any], text: str, kind: str) -> str:
    fallback = deterministic_header(item, text, kind).strip()
    return (
        "Write a 1-2 sentence contextual anchor for the passage below, to be prepended "
        "before embedding it for retrieval. Situate it in its source session/document: "
        "what it is, where it belongs, and how it should be read. Use only facts present "
        "in the metadata and passage; invent nothing. Output only the anchor, no quotes, "
        "no preamble.\n\n"
        f"Kind: {kind}\nMetadata: {json.dumps({k: item.get(k) for k in ('title', 'path', 'tags', 'type', 'claim_key', 'source_refs', 'created_at', 'updated_at', 'chunk_index') if item.get(k) not in (None, '', [])}, default=str)[:600]}\n"
        f"Fallback anchor: {fallback}\n\nPassage:\n{str(text)[:1200]}"
    )


def sanitize_header(raw: Any, fallback: str) -> Optional[str]:
    """Validate an LLM header; None ⇒ caller falls back to deterministic."""
    if not isinstance(raw, str) or not raw.strip():
        return None
    text = raw.strip().strip("`").strip()
    if text.startswith('"') and text.endswith('"') and len(text) > 1:
        text = text[1:-1].strip()
    text = " ".join(text.split())
    low = text.casefold()
    if any(refusal in low for refusal in _REFUSALS):
        return None
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", text) if s.strip()]
    if len(sentences) > 2:
        text = " ".join(sentences[:2])
    if len(text) < 20 or len(text) > _MAX_HEADER_CHARS:
        return None
    if not text.endswith((".", "!", "?")):
        text += "."
    return text + "\n"


class ContextualHeaderStore:
    """JSON cache: header_key -> {header, origin, kind, source_id}."""

    def __init__(self, path: str = ""):
        self.path = os.path.abspath(path) if path else ""
        self._lock = threading.Lock()
        self._data: Dict[str, Dict[str, Any]] = {}
        self._loaded = False

    def _load(self) -> None:
        if self._loaded:
            return
        self._loaded = True
        if self.path and os.path.isfile(self.path):
            try:
                with open(self.path, encoding="utf-8") as fh:
                    raw = json.load(fh)
                if isinstance(raw, dict):
                    self._data = {k: v for k, v in raw.items()
                                  if isinstance(v, dict) and isinstance(v.get("header"), str)}
            except (OSError, ValueError):
                self._data = {}

    def get(self, key: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            self._load()
            hit = self._data.get(key)
            return dict(hit) if hit else None

    def put(self, key: str, header: str, origin: str, kind: str, source_id: str) -> None:
        with self._lock:
            self._load()
            self._data[key] = {"header": header, "origin": origin,
                               "kind": kind, "source_id": source_id}
            if not self.path:
                return
            try:
                os.makedirs(os.path.dirname(self.path), exist_ok=True)
                tmp = self.path + ".tmp"
                with open(tmp, "w", encoding="utf-8") as fh:
                    json.dump(self._data, fh, ensure_ascii=False, sort_keys=True)
                    fh.flush()
                    os.fsync(fh.fileno())
                os.replace(tmp, self.path)
            except OSError:
                pass  # cache is an optimisation; recall must never break on it

    def __len__(self) -> int:
        with self._lock:
            self._load()
            return len(self._data)


_stores: Dict[str, ContextualHeaderStore] = {}
_stores_lock = threading.Lock()


def store_for(storage_dir: str = "") -> ContextualHeaderStore:
    path = os.environ.get("LIBRARY_CONTEXTUAL_HEADERS_FILE", "").strip()
    if not path and storage_dir:
        path = os.path.join(storage_dir, "contextual_headers.json")
    if not path:
        path = os.path.expanduser("~/.local/share/the-library/contextual_headers.json")
    path = os.path.abspath(path)
    with _stores_lock:
        if path not in _stores:
            _stores[path] = ContextualHeaderStore(path)
        return _stores[path]


def headers_for(items: List[Dict[str, Any]], texts: List[str], kind: str,
                store: Optional[ContextualHeaderStore] = None,
                generate_fn: Optional[Callable[[str], Any]] = None) -> List[str]:
    """Aligned headers for ``items``: cache -> LLM (if injected) -> deterministic.

    Annotates dict items in place with ``contextual_header`` /
    ``contextual_header_origin`` (transparency: exactly what was embedded).
    Callers pass copies where live nodes must stay clean (folio recall does).
    """
    if not items or len(texts) != len(items):
        return [""] * len(items)
    if not enabled():
        return [""] * len(items)
    headers: List[str] = []
    for item, text in zip(items, texts):
        safe_item = item if isinstance(item, dict) else {}
        key = header_key(kind, safe_item, str(text))
        header, origin = "", "deterministic"
        cached = store.get(key) if store is not None else None
        if cached and cached.get("header"):
            header, origin = str(cached["header"]), str(cached.get("origin") or "cached")
        else:
            if generate_fn is not None:
                try:
                    llm = sanitize_header(generate_fn(header_prompt(safe_item, str(text), kind)),
                                          deterministic_header(safe_item, str(text), kind))
                except Exception:
                    llm = None
                if llm:
                    header, origin = llm, "llm"
            if not header:
                header = deterministic_header(safe_item, str(text), kind)
            if store is not None:
                store.put(key, header, origin, kind, _source_id(safe_item, kind))
        headers.append(header)
        if isinstance(item, dict):
            item["contextual_header"] = header.strip()
            item["contextual_header_origin"] = origin
    return headers


def embed_texts_with_headers(texts: List[str], headers: List[str]) -> List[str]:
    return [f"{h}{t}" if h else t for h, t in zip(headers, texts)]


def status_brief(storage_dir: str = "") -> Dict[str, Any]:
    store = store_for(storage_dir)
    return {
        "contextual_headers": enabled(),
        "contextual_headers_file": store.path or None,
        "contextual_headers_cached": len(store),
        "contextual_headers_llm": "explicit generate_fn / Memory panel pre-fill only; "
                                  "hot path uses cache + deterministic anchors",
    }
