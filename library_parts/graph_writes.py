from __future__ import annotations


import uuid


import re
import datetime


from typing import Any, Dict, List, Optional


from library_parts.folios import LibraryEntry, _serialized_memory_method


class GraphWrites:
    @_serialized_memory_method
    def create_entry(
        self,
        user_prompt: str,
        session_id: str = "default",
        session_name: str = "MainSession",
        title: Optional[str] = None,
    ) -> LibraryEntry:
        """Instantiates a new open LibraryEntry."""
        now = datetime.datetime.now()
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

    @_serialized_memory_method
    def save_entry(self, entry: LibraryEntry) -> str:
        """
        Persists the folio as Markdown, then registers or updates the neural node.
        Always saves graph state to disk after mutation.
        """
        path = entry.save(self.entries_dir)
        now = datetime.datetime.now()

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
