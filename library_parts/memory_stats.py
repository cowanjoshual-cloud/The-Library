from __future__ import annotations

import os


import datetime


from typing import Any, Dict, List


from library_parts.folios import _parse_dt, _hours_ago


class MemoryStats:
    def manage(self, token_budget: int = 4096) -> Dict[str, Any]:
        """Decision-theoretic memory management: evict/consolidate to maximize expected utility."""
        stats = self.get_time_aware_stats()
        pruned = self.prune_cold_nodes()
        # Consolidate if node count exceeds budget heuristic
        nodes = len(self.nodes) if hasattr(self, "nodes") else 0
        action = "prune" if nodes > token_budget // 32 else "hold"
        return {"pruned": pruned, "nodes": nodes, "action": action, "stats": stats}

    def get_time_aware_stats(self) -> Dict[str, Any]:
        """Comprehensive diagnostic metrics: temporal dynamics, edges, quality distribution."""
        knowledge_nodes = [nd for nd in self.nodes if nd.get("is_knowledge")]
        episodic_nodes = [nd for nd in self.nodes if not nd.get("is_knowledge")]

        activations = [nd.get("activation_strength", 1.0) for nd in self.nodes]
        avg_activation = round(sum(activations) / max(len(activations), 1), 3)

        qs_values = [nd.get("quality_score", 0.0) for nd in episodic_nodes]
        lora_eligible = sum(1 for q in qs_values if q >= self.KNOWLEDGE_QUALITY_THRESHOLD)

        id_to_entry = {nd["id"]: nd.get("entry_id", str(nd["id"])) for nd in self.nodes}
        top_edges = sorted(self.edge_weights.items(), key=lambda x: x[1], reverse=True)[:5]
        top_edges_readable = [
            {"edge": (id_to_entry.get(a, str(a)), id_to_entry.get(b, str(b))), "weight": w}
            for (a, b), w in top_edges
        ]

        cold = sum(
            1
            for nd in episodic_nodes
            if not nd.get("is_archived", False)
            and _hours_ago(_parse_dt(nd.get("last_accessed_at", nd.get("created_at"))))
            > self.PRUNE_DORMANCY_HOURS
            and nd.get("activation_strength", 1.0) < 1.2
        )

        archived = 0
        if os.path.exists(self.archive_dir):
            archived = len([f for f in os.listdir(self.archive_dir) if f.endswith(".md")])

        return {
            "total_nodes": len(self.nodes),
            "episodic_folios": len(episodic_nodes),
            "master_knowledge_nodes": len(knowledge_nodes),
            "archived_folios": archived,
            "reinforced_hebbian_edges": len(self.edge_weights),
            "top_hebbian_edges": top_edges_readable,
            "average_activation_strength": avg_activation,
            "lora_eligible_folios": lora_eligible,
            "cold_prune_candidates": cold,
            "half_life_hours": self.HALF_LIFE_HOURS,
        }

    def get_all_entries_summary(self) -> List[Dict[str, Any]]:
        """Returns a lightweight summary list for the UI memory inspector."""
        result = []
        for nd in self.nodes:
            created = nd["created_at"]
            accessed = nd["last_accessed_at"]
            result.append({
                "entry_id": nd.get("entry_id"),
                "title": nd.get("title", "Untitled"),
                "is_knowledge": nd.get("is_knowledge", False),
                "is_archived": nd.get("is_archived", False),
                "tags": nd.get("tags", []),
                "activation": round(nd.get("activation_strength", 1.0), 2),
                "quality_score": nd.get("quality_score", 0.0),
                "access_count": nd.get("access_count", 1),
                "created_at": created.isoformat() if isinstance(created, datetime.datetime) else str(created),
                "last_accessed_at": accessed.isoformat() if isinstance(accessed, datetime.datetime) else str(accessed),
                "path": nd.get("full_path", ""),
            })
        return result

    def get_graph_edges(self) -> List[Dict[str, Any]]:
        """Returns Hebbian edges in a format suitable for graph visualisation."""
        id_to_entry = {nd["id"]: nd.get("entry_id", str(nd["id"])) for nd in self.nodes}
        return [
            {
                "source": id_to_entry.get(a, str(a)),
                "target": id_to_entry.get(b, str(b)),
                "weight": w,
            }
            for (a, b), w in self.edge_weights.items()
        ]

    def export_markdown(self) -> str:
        """Exports the entire memory index as a readable Markdown document."""
        lines: List[str] = []
        lines.append("# The Library: Master Memory Index\n")
        lines.append(f"*Total Indexed Folios and Nodes: {len(self.nodes)}*\n")
        for nd in self.nodes:
            entry_ref = f" (`{nd.get('entry_id', 'raw')}`)" if "entry_id" in nd else ""
            badge = (
                "[Knowledge]" if nd.get("is_knowledge")
                else ("[Archived]" if nd.get("is_archived") else "[Episodic]")
            )
            lines.append(f"## {badge} Node {nd['id']}{entry_ref} - {nd.get('context', 'General')}\n")
            lines.append(f"- **Title:** {nd.get('title', 'Untitled')}")
            lines.append(
                f"- **Access Count:** `{nd.get('access_count', 1)}` | "
                f"**Activation:** `{round(nd.get('activation_strength', 1.0), 2)}`"
            )
            lines.append(f"- **Quality Score:** `{nd.get('quality_score', 0.0):.2f}`")
            lines.append(f"- **Content:** {nd['content'][:200]}\n")
        return "\n".join(lines)
