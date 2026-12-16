from __future__ import annotations

import os


import datetime
import shutil


from typing import Any, Dict, List, Tuple


from library_parts.folios import _parse_dt, _hours_ago


class GraphLinks:
    def _hebbian_reinforcement(self, activated_nodes: List[Dict[str, Any]], now: datetime.datetime):
        """
        Neurons that fire together, wire together.
        Strengthens every pair of co-activated nodes.
        """
        node_ids = [nd["id"] for nd in activated_nodes]

        for nd in activated_nodes:
            nd["access_count"] = nd.get("access_count", 1) + 1
            nd["last_accessed_at"] = now
            nd["activation_strength"] = round(
                min(nd.get("activation_strength", 1.0) + 0.05, self.MAX_ACTIVATION), 3
            )

        for i in range(len(node_ids)):
            for j in range(i + 1, len(node_ids)):
                pair: Tuple[int, int] = (
                    min(node_ids[i], node_ids[j]),
                    max(node_ids[i], node_ids[j]),
                )
                current = self.edge_weights.get(pair, self.EDGE_WEIGHT_INIT)
                self.edge_weights[pair] = round(min(current + 0.1, self.EDGE_WEIGHT_MAX), 2)
                # Keep the explicit adjacency list in sync so the UI, stats and
                # external readers see the same graph the traversal uses.
                self._add_link(node_ids[i], node_ids[j])

    def _add_link(self, a_id: int, b_id: int) -> None:
        """Add a bidirectional link, capped so hubs cannot grow unbounded."""
        if a_id == b_id:
            return
        for src, dst in ((a_id, b_id), (b_id, a_id)):
            if src >= len(self.nodes) or dst >= len(self.nodes):
                continue
            links = self.nodes[src].setdefault("links", [])
            if dst not in links:
                links.append(dst)
            if len(links) > self.MAX_LINKS_PER_NODE:
                del links[: len(links) - self.MAX_LINKS_PER_NODE]

    def prune_cold_nodes(
        self,
        dormancy_threshold_hours: float = None,
        dry_run: bool = False,
    ) -> Dict[str, Any]:
        """
        Moves cold episodic nodes to library/archive/. Archived folios remain
        indexed and searchable after restart. Knowledge nodes and already
        archived nodes are never moved again.
        """
        threshold_h = dormancy_threshold_hours or self.PRUNE_DORMANCY_HOURS
        pruned = []
        kept = []

        for nd in self.nodes:
            if nd.get("is_knowledge", False) or nd.get("is_archived", False):
                kept.append(nd)
                continue
            last_access = _parse_dt(nd.get("last_accessed_at", nd.get("created_at")))
            dormant_h = _hours_ago(last_access)
            activation = nd.get("activation_strength", 1.0)

            if dormant_h >= threshold_h and activation < 1.2:
                pruned.append(nd)
                if not dry_run:
                    self._archive_node(nd)
                    kept.append(nd)  # archived nodes stay searchable in this process
            else:
                kept.append(nd)

        if not dry_run and pruned:
            # Keep stable node IDs and legacy edges. Archiving is a storage
            # move, not deletion from the searchable memory graph.
            self.save_graph_state()

        return {
            "pruned_count": len(pruned),
            "kept_count": len(kept),
            "dry_run": dry_run,
            "pruned_entries": [nd.get("entry_id") for nd in pruned],
        }

    def _archive_node(self, nd: Dict[str, Any]):
        """Moves a cold folio to the archive directory."""
        src = nd.get("full_path", "")
        if src and os.path.exists(src):
            fname = os.path.basename(src)
            dst = os.path.join(self.archive_dir, fname)
            try:
                shutil.move(src, dst)
                nd["full_path"] = dst
                json_src = os.path.splitext(src)[0] + ".json"
                if os.path.exists(json_src):
                    json_dst = os.path.splitext(dst)[0] + ".json"
                    shutil.move(json_src, json_dst)
                nd["is_archived"] = True
                nd["context"] = "[ARCHIVED] " + nd.get("context", "")
            except Exception as e:
                print(f" [Memory] Warning archiving {src}: {e}")

    def link_nodes(self, entry_id_a: str, entry_id_b: str, weight: float = 1.0, save: bool = True):
        """Manually adds a legacy weighted edge between two known node IDs.

        Ordinary recall never uses these edges. Do not infer them from broad
        tags; future edge creation should include an explicit relation type and
        evidence source before it can influence retrieval.
        """
        idx_a = self._id_to_node_idx.get(entry_id_a)
        idx_b = self._id_to_node_idx.get(entry_id_b)
        if idx_a is None or idx_b is None:
            return
        pair: Tuple[int, int] = (min(idx_a, idx_b), max(idx_a, idx_b))
        self.edge_weights[pair] = round(
            min(self.edge_weights.get(pair, 0.0) + weight, self.EDGE_WEIGHT_MAX), 2
        )
        nd_a = self.nodes[idx_a]
        nd_b = self.nodes[idx_b]
        if idx_b not in nd_a.get("links", []):
            nd_a.setdefault("links", []).append(idx_b)
        if idx_a not in nd_b.get("links", []):
            nd_b.setdefault("links", []).append(idx_a)
        if save:
            self.save_graph_state()
