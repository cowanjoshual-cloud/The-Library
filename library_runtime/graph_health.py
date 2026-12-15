"""Graph health diagnostics for the library knowledge graph.

Provides ``check_graph_health(graph_path)`` which loads a graph_state.json
file and returns a dict of health metrics:

- **node_count**: total number of nodes
- **edge_count**: total number of edges
- **orphan_ratio**: fraction of nodes with no edges (neither in/out)
- **avg_degree**: average degree across all nodes
- **tag_coverage**: fraction of nodes with at least one tag
- **stale_ratio**: fraction of nodes not accessed in 30+ days
"""

from __future__ import annotations

import json
import datetime
from typing import Any, Dict, List, Set


def _parse_iso(ts: str | None) -> datetime.datetime | None:
    """Parse an ISO-8601 timestamp string, returning None on failure."""
    if not ts:
        return None
    try:
        return datetime.datetime.fromisoformat(ts)
    except (ValueError, TypeError):
        return None


def check_graph_health(graph_path: str) -> Dict[str, Any]:
    """Load *graph_path* (a graph_state.json file) and compute health metrics.

    Parameters
    ----------
    graph_path : str
        Path to a JSON file containing ``nodes`` and ``edges`` lists.

    Returns
    -------
    dict
        Health metrics with keys: node_count, edge_count, orphan_ratio,
        avg_degree, tag_coverage, stale_ratio.
    """
    with open(graph_path, "r", encoding="utf-8") as fh:
        data = json.load(fh)

    nodes: List[Dict[str, Any]] = data.get("nodes", [])
    edges: List[Dict[str, Any]] = data.get("edges", [])

    node_count = len(nodes)
    edge_count = len(edges)

    # --- degree computation ---
    # Build a set of node ids that appear in at least one edge
    connected_ids: Set[Any] = set()
    degree_map: Dict[Any, int] = {}

    for edge in edges:
        src = edge.get("source")
        tgt = edge.get("target")
        if src is not None:
            connected_ids.add(src)
            degree_map[src] = degree_map.get(src, 0) + 1
        if tgt is not None:
            connected_ids.add(tgt)
            degree_map[tgt] = degree_map.get(tgt, 0) + 1

    # --- orphan ratio ---
    if node_count == 0:
        orphan_ratio = 0.0
    else:
        # A node is orphaned if its id (or entry_id) never appears in edges
        orphan_count = 0
        for node in nodes:
            node_id = node.get("id")
            entry_id = node.get("entry_id")
            # Check both id and entry_id against connected set
            if node_id not in connected_ids and entry_id not in connected_ids:
                orphan_count += 1
        orphan_ratio = orphan_count / node_count

    # --- average degree ---
    if node_count == 0:
        avg_degree = 0.0
    else:
        total_degree = sum(degree_map.values())
        avg_degree = total_degree / node_count

    # --- tag coverage ---
    if node_count == 0:
        tag_coverage = 0.0
    else:
        tagged = sum(
            1 for node in nodes
            if node.get("tags") and len(node["tags"]) > 0
        )
        tag_coverage = tagged / node_count

    # --- stale ratio (not accessed in 30+ days) ---
    if node_count == 0:
        stale_ratio = 0.0
    else:
        cutoff = datetime.datetime.now() - datetime.timedelta(days=30)
        stale_count = 0
        for node in nodes:
            last_accessed = _parse_iso(node.get("last_accessed_at"))
            if last_accessed is None:
                # No access timestamp at all — treat as stale
                stale_count += 1
            elif last_accessed < cutoff:
                stale_count += 1
        stale_ratio = stale_count / node_count

    return {
        "node_count": node_count,
        "edge_count": edge_count,
        "orphan_ratio": round(orphan_ratio, 4),
        "avg_degree": round(avg_degree, 4),
        "tag_coverage": round(tag_coverage, 4),
        "stale_ratio": round(stale_ratio, 4),
    }
