from __future__ import annotations

import os

import json

import re
import datetime


from typing import Any, Dict, List, Tuple


from library_parts.folios import _serialized_memory_method, _now_iso, _parse_dt


class GraphStorage:
    @staticmethod
    def _legacy_graph_enabled() -> bool:
        """Legacy Hebbian edges are not used by ordinary recall.

        Persisting tens of thousands of edges on every save is pure write
        amplification, so edge load/save is off unless LIBRARY_LEGACY_GRAPH=1.
        In-memory edges (depth>0 exploration, tests) are unaffected.
        """
        return os.environ.get("LIBRARY_LEGACY_GRAPH") == "1"

    @staticmethod
    def _indexed_text(title: str, tags, doc_id: str, text: str) -> str:
        """Weight title/tags/entry-id above body so short folios whose
        whole substance is a one-line prompt still retrieve by title."""
        tag_text = " ".join(tags or [])
        id_text = " ".join(re.split(r"[^a-z0-9]+", (doc_id or "").lower()))
        return f"{title} {title} {title} {tag_text} {tag_text} {id_text} {text}"
    def _load_graph_state(self):
        """
        Loads persisted Hebbian weights and node metadata from graph_state.json.
        This is what gives the agent continuous memory across restarts.
        """
        if not os.path.exists(self.graph_state_path):
            return
        try:
            with open(self.graph_state_path, "r", encoding="utf-8") as f:
                state = json.load(f)

            for nd in state.get("nodes", []):
                nd["created_at"] = _parse_dt(nd.get("created_at"))
                nd["last_accessed_at"] = _parse_dt(nd.get("last_accessed_at"))
                self.nodes.append(nd)
                self._id_to_node_idx[nd["entry_id"]] = nd["id"]

            if self._legacy_graph_enabled():
                for edge in state.get("edges", []):
                    pair: Tuple[int, int] = (int(edge[0]), int(edge[1]))
                    self.edge_weights[pair] = float(edge[2])
            elif state.get("edges"):
                print(f" [Memory] Ignoring {len(state['edges'])} legacy edges "
                      f"(LIBRARY_LEGACY_GRAPH=1 to restore them).")

            print(f" [Memory] Restored graph state: {len(self.nodes)} nodes, {len(self.edge_weights)} Hebbian edges.")
        except Exception as e:
            print(f" [Memory] Warning: Could not load graph state: {e}. Starting fresh.")
            self.nodes = []
            self.edge_weights = {}
            self._id_to_node_idx = {}

    @_serialized_memory_method
    def save_graph_state(self):
        """
        Persists the Hebbian weight matrix and node metadata to disk.
        Uses atomic write (.tmp then os.replace) to prevent corruption.
        """
        serialisable_nodes = []
        for nd in self.nodes:
            nd_copy = dict(nd)
            if isinstance(nd_copy.get("created_at"), datetime.datetime):
                nd_copy["created_at"] = nd_copy["created_at"].isoformat()
            if isinstance(nd_copy.get("last_accessed_at"), datetime.datetime):
                nd_copy["last_accessed_at"] = nd_copy["last_accessed_at"].isoformat()
            serialisable_nodes.append(nd_copy)

        state = {
            "saved_at": _now_iso(),
            "nodes": serialisable_nodes,
            "edges": ([[a, b, w] for (a, b), w in self.edge_weights.items()]
                      if self._legacy_graph_enabled() else []),
        }
        tmp = None
        try:
            import tempfile
            parent_dir = os.path.dirname(self.graph_state_path)
            os.makedirs(parent_dir, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=parent_dir, prefix=".graph_state_", suffix=".tmp", delete=False
            ) as f:
                tmp = f.name
                json.dump(state, f, indent=2, default=str)
            os.replace(tmp, self.graph_state_path)
        except Exception:
            if tmp and os.path.exists(tmp):
                try:
                    os.remove(tmp)
                except Exception:
                    pass
            raise

    @_serialized_memory_method
    def _sync_filesystem(self):
        """
        Scans entries/, knowledge/, and archive/ for Markdown files not yet indexed
        (e.g. files written by a previous session that crashed before saving state).
        """
        known_ids = {nd["entry_id"] for nd in self.nodes}
        now = datetime.datetime.now()

        for subdir, is_knowledge, is_archived in (
            (self.entries_dir, False, False),
            (self.knowledge_dir, True, False),
            (self.archive_dir, False, True),
        ):
            if not os.path.exists(subdir):
                continue
            for fname in sorted(os.listdir(subdir)):
                if not fname.endswith(".md"):
                    continue
                doc_id = fname[:-3]
                if doc_id in known_ids:
                    # Ensure TF-IDF is indexed for restored nodes
                    node_idx = self._id_to_node_idx.get(doc_id)
                    if node_idx is not None and node_idx < len(self.nodes):
                        node = self.nodes[node_idx]
                        node["is_archived"] = is_archived
                        source_path = node.get("full_path")
                        try:
                            with open(source_path, "r", encoding="utf-8") as source:
                                indexed_text = source.read()
                        except (OSError, TypeError):
                            indexed_text = node.get("content", "")
                        self._tfidf.index(doc_id, self._indexed_text(
                            node.get("title", ""), node.get("tags", []), doc_id, indexed_text))
                    continue
                path = os.path.join(subdir, fname)
                self._index_file(path, doc_id, is_knowledge=is_knowledge, now=now,
                                 is_archived=is_archived)

    def _index_file(
        self,
        path: str,
        doc_id: str,
        is_knowledge: bool,
        now: datetime.datetime,
        is_archived: bool = False,
    ):
        """Parses a markdown document and registers it as a neural node."""
        try:
            with open(path, "r", encoding="utf-8") as f:
                text = f.read()
        except Exception as e:
            print(f" [Memory] Warning indexing {path}: {e}")
            return

        if not is_knowledge and any(f"| **Status** | `{status}` |" in text.splitlines()[:10] for status in ("FAILED", "IN PROGRESS")):
            return  # Keep interrupted folios on disk for recovery only.

        node_id = len(self.nodes)
        mtime = datetime.datetime.fromtimestamp(os.path.getmtime(path))

        # Extract tags
        tags: List[str] = []
        tags_match = re.search(r"\|\s*\*\*Tags\*\*\s*\|\s*(.*?)\s*\|", text)
        if tags_match:
            raw = tags_match.group(1)
            tags = [t.strip(" `") for t in raw.split(",") if t.strip(" `") and t.strip(" `") != "*None*"]

        # Extract title
        title_match = re.search(
            r"#\s*(?:Library Folio:|Master Knowledge Folio:)?\s*(.*?)\n", text
        )
        title = title_match.group(1).strip() if title_match else doc_id

        # Extract quality score if present
        qs_match = re.search(r"\*\*Quality Score\*\*\s*\|\s*`([\d.]+)`", text)
        quality_score = float(qs_match.group(1)) if qs_match else (0.8 if is_knowledge else 0.4)

        # Snippet leads with the actual prompt/first heading content, not
        # the metadata table that happens to occupy the first 500 chars.
        prompt_match = re.search(r"\*\*User Input:\*\*\s*\n>?\s*(.*)", text, re.S)
        prompt_text = ""
        if prompt_match:
            prompt_text = prompt_match.group(1).split("*The Library opened")[0].strip().lstrip(">").strip()
        snippet = (f"{title}\n{prompt_text}\n{text[:500]}" if prompt_text else text[:500])[:900]

        node: Dict[str, Any] = {
            "id": node_id,
            "entry_id": doc_id,
            "title": title,
            "created_at": mtime,
            "last_accessed_at": mtime,
            "access_count": 1,
            "activation_strength": 1.5 if is_knowledge else 1.0,
            "is_knowledge": is_knowledge,
            "is_archived": is_archived,
            "tags": tags,
            "content": snippet,
            "full_path": path,
            "context": (
                "Master Knowledge Node" if is_knowledge
                else ("[ARCHIVED] Episodic Folio" if is_archived else "Episodic Folio")
            ),
            "links": [],
            "quality_score": quality_score,
        }
        self.nodes.append(node)
        self._id_to_node_idx[doc_id] = node_id
        self._tfidf.index(doc_id, self._indexed_text(title, tags, doc_id, text))
