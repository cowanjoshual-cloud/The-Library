from __future__ import annotations


import uuid


import re
import datetime


from typing import Any, Dict, List, Optional


from library_parts.folios import LibraryEntry, _serialized_memory_method
from library_parts.tfidf import _TfIdfIndex


def _folio_identity_key(text) -> str:
    """Identity of an interaction for duplicate folding: normalized words.

    The " -> " synthesis separator is stripped so a saved node's body
    ("title: prompt -> synthesis") compares equal to a fresh entry's body
    ("title: prompt") when the synthesis is empty."""
    words = " ".join(str(text or "").lower().split())
    return re.sub(r"\s*->\s*", " ", words).strip()


class GraphWrites:
    @_serialized_memory_method
    def create_entry(
        self,
        user_prompt: str,
        session_id: str = "default",
        session_name: str = "MainSession",
        title: Optional[str] = None,
    ) -> LibraryEntry:
        """Instantiates a new open LibraryEntry.

        Identity fold (2026-12-19, Operator: "sick of all the testing" / duplicate
        flood): a repeat of the SAME interaction on the SAME day folds into
        the existing folio as a checkpoint step instead of spawning a sibling
        duplicate. Measured live 2026-12-18/19: 124 of 208 folio files were
        identical-title duplicates (15 identical idle folios in one day, 10
        identical "test" conversations) — recall could not tell siblings apart
        and recency picked the wrong one. Same-day, same-prompt repeats are
        checkpoints of one episode, not distinct episodes.
        """
        now = datetime.datetime.now()
        if user_prompt.strip():
            fold = self._find_foldable_entry(user_prompt, title, now)
            if fold is not None:
                return fold
        ts = now.strftime("%Y%m%d_%H%M%S")
        slug_words = re.sub(r"[^a-zA-Z0-9\s]", "", user_prompt.lower()).split()[:4]
        slug = "_".join(slug_words) if slug_words else "entry"
        entry_id = f"entry_{ts}_{slug[:80]}_{uuid.uuid4().hex[:16]}"
        entry = LibraryEntry(
            entry_id=entry_id,
            user_prompt=user_prompt,
            session_id=session_id,
            session_name=session_name,
            title=title,
        )
        self.entries[entry_id] = entry
        return entry

    def _find_foldable_entry(self, user_prompt: str, title: Optional[str],
                             now: datetime.datetime) -> Optional[LibraryEntry]:
        """Same-day duplicate of this prompt -> the existing folio, or None.

        Only an EXACT prompt match on the same local date folds; distinct
        episodes always get their own folio. Returns None (no fold) when the
        existing entry cannot be reloaded from its JSON sidecar."""
        import os
        key = _folio_identity_key(user_prompt)
        day = now.strftime("%Y%m%d")
        candidates = []
        for cand in self.entries.values():
            if _folio_identity_key(cand.user_prompt) != key:
                continue
            if str(cand.created_at or "").replace("T", "")[:10].replace("-", "") != day:
                continue
            candidates.append(cand)
        if not candidates:
            # The live dict may be behind disk (restarts); scan sidecars once.
            for name in sorted(os.listdir(self.entries_dir)) if os.path.isdir(self.entries_dir) else []:
                if not name.endswith(".json") or not name.startswith(f"entry_{now.strftime('%Y%m%d')}_"):
                    continue
                try:
                    import json as _json
                    with open(os.path.join(self.entries_dir, name), encoding="utf-8") as fh:
                        data = _json.load(fh)
                except (OSError, ValueError):
                    continue
                if _folio_identity_key(data.get("user_prompt", "")) != key:
                    continue
                cand = LibraryEntry.from_dict(data)
                self.entries[cand.id] = cand
                candidates.append(cand)
        if not candidates:
            return None
        # Newest first: fold into the most recent episode of the same identity.
        candidates.sort(key=lambda c: str(c.created_at or ""), reverse=True)
        return candidates[0]

    @_serialized_memory_method
    def save_entry(self, entry: LibraryEntry) -> str:
        """
        Persists the folio as Markdown, then registers or updates the neural node.
        Always saves graph state to disk after mutation.
        """
        path = entry.save(self.entries_dir)
        # Cross-referencing (2026-12-19 weak spot, linked_hits_avg=0.05): a
        # completed folio cites its most similar existing folios, so recall
        # (similarity-led) surfaces exactly what the folio links to. Never
        # fatal — a broken cross-link pass must not lose the folio.
        try:
            from library_parts import crosslinks
            crosslinks.attach(self, entry, path)
        except Exception:
            pass
        now = datetime.datetime.now()

        # Node-level dedupe FIRST (2026-12-19): a folio whose title AND body
        # duplicate an existing node is a repeat of one episode — fold it into
        # the twin and keep the twin's identity (created_at, recall history).
        # Must run before the append branch, or the new node matches itself.
        # Live 2026-12-19: 43 of 139 nodes were siblings recall could not tell
        # apart; this stops new ones.
        dup_idx = self._find_duplicate_node(entry)
        if dup_idx is not None:
            nd = self.nodes[dup_idx]
            nd["content"] = f"{entry.title}: {entry.user_prompt} -> {entry.synthesis or ''}"[:500]
            nd["full_path"] = path
            nd["tags"] = list(dict.fromkeys((nd.get("tags") or []) + (entry.tags or [])))
            nd["quality_score"] = max(nd.get("quality_score") or 0.0,
                                      entry.quality_score or 0.0)
            self.entries.setdefault(entry.id, entry)
            self._tfidf.remove(entry.id)
            self._tfidf.index(entry.id, entry.to_markdown())
            self.save_graph_state()
            return path

        # RD-L3 write-first protocol: every completed folio finalizes its
        # route — consolidate pertinent memory (bounded model calls, the
        # improver's lane) and feed the full route to tiered memory. Never
        # fatal: a broken route finalize must not lose the folio.
        if entry.status == "completed":
            try:
                from library_parts import route_store
                gateway = getattr(self, "gateway", None)
                model = getattr(self, "model_name", None)
                tiers = getattr(self, "tiers", None)
                route_store.finalize_route(entry, gateway=gateway, model=model, tiers=tiers)
            except Exception:
                pass

        existing_idx = self._id_to_node_idx.get(entry.id)
        if existing_idx is not None and existing_idx < len(self.nodes):
            nd = self.nodes[existing_idx]
            nd["content"] = f"{entry.title}: {entry.user_prompt} -> {entry.synthesis or ''}"[:500]
            # Checkpoint writes are not retrievals.
            nd["full_path"] = path
            nd["tags"] = entry.tags
            nd["quality_score"] = entry.quality_score
        else:
            node_id = len(self.nodes)
            nd = {
                "id": node_id,
                "entry_id": entry.id,
                "title": entry.title,
                "created_at": now,
                "last_accessed_at": now,
                "access_count": 1,
                "activation_strength": 1.0,
                "is_knowledge": False,
                "tags": entry.tags,
                "content": f"{entry.title}: {entry.user_prompt} -> {entry.synthesis or ''}"[:500],
                "context": f"Session: {entry.session_name}",
                "links": [],
                "full_path": path,
                "quality_score": entry.quality_score,
            }
            self.nodes.append(nd)
            self._id_to_node_idx[entry.id] = node_id

        # Re-index for TF-IDF with full text
        self._tfidf.remove(entry.id)
        # Index the exact persisted representation so startup and live
        # indexing see the same prompts, outputs, tool results, and citations.
        self._tfidf.index(entry.id, entry.to_markdown())

        self.save_graph_state()
        return path

    def compact_duplicate_nodes(self) -> int:
        """Collapse existing sibling duplicates into their twins. Returns count.

        Nodes sharing (title, body-prefix) are repeats of one episode; the
        earliest-created one keeps its identity (recall history, created_at)
        and the others are removed. TF-IDF is re-indexed for the survivors.
        Measured live 2026-12-19: 43 of 139 nodes were duplicates."""
        families: Dict[tuple, List[int]] = {}
        for idx, nd in enumerate(self.nodes):
            key = (_folio_identity_key(nd.get("title", "")),
                   _folio_identity_key(nd.get("content", ""))[:300])
            families.setdefault(key, []).append(idx)
        removed = 0
        drop = set()
        for _key, idxs in families.items():
            if len(idxs) < 2:
                continue
            keeper = min(idxs, key=lambda i: str(self.nodes[i].get("created_at", "")))
            for idx in idxs:
                if idx != keeper:
                    drop.add(idx)
        if not drop:
            return 0
        kept = [nd for i, nd in enumerate(self.nodes) if i not in drop]
        self.nodes = kept
        self._id_to_node_idx = {}
        self._tfidf = _TfIdfIndex()
        for nd in kept:
            self._id_to_node_idx[nd.get("entry_id")] = len(self._id_to_node_idx)
            text = " ".join([str(nd.get("title", "")), str(nd.get("content", ""))])
            self._tfidf.index(nd.get("entry_id", f"raw_{nd['id']}"), text)
        for i, nd in enumerate(kept):
            nd["id"] = i
        self.save_graph_state()
        return len(drop)

    def _find_duplicate_node(self, entry: LibraryEntry) -> Optional[int]:
        """Index of an existing node whose title+body match this entry, else None.

        Node content is "title: prompt -> synthesis"; both sides are compared
        in the same shape so a plain repeat matches a saved episode."""
        new_key = (_folio_identity_key(entry.title),
                   _folio_identity_key(f"{entry.title}: {entry.user_prompt}")[:300])
        for idx, nd in enumerate(self.nodes):
            if nd.get("entry_id") == entry.id:
                continue
            old_key = (_folio_identity_key(nd.get("title", "")),
                       _folio_identity_key(nd.get("content", ""))[:300])
            if old_key == new_key:
                return idx
        return None

    @_serialized_memory_method
    def add_entry(self, content: str, context: str, links: Optional[List[int]] = None) -> int:
        """Legacy compatibility: adds a raw node without a Markdown folio."""
        node_id = len(self.nodes)
        now = datetime.datetime.now()
        doc_id = f"raw_{node_id}"
        nd: Dict[str, Any] = {
            "id": node_id,
            "entry_id": doc_id,
            "created_at": now,
            "last_accessed_at": now,
            "access_count": 1,
            "activation_strength": 1.0,
            "is_knowledge": False,
            "tags": [],
            "content": content[:500],
            "context": context,
            "links": links or [],
            "quality_score": 0.3,
        }
        self.nodes.append(nd)
        self._id_to_node_idx[doc_id] = node_id
        self._tfidf.index(doc_id, content)
        return node_id
