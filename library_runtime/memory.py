"""
memory.py — The Library's persistent evidence and memory store
===============================================================
Raw folios preserve interaction history; retrieval and curated claims are
separate layers over that evidence.

Architecture:
  - Every interaction is checkpointed to a Markdown folio and JSON sidecar
  - Folios are nodes in a weighted graph with Hebbian edge reinforcement
  - Query-led lexical ranking; recency is a small tie-break, not a substitute for relevance
  - Legacy association graph is persisted but not used by ordinary recall
  - Pruning moves cold folios to searchable archive storage
  - Lightweight lexical recall using TF-IDF style token weighting (no GPU required)
"""

from __future__ import annotations

import os
import threading
from typing import Any, Dict, List, Optional, Tuple

from library_runtime.memory_ledger import MemoryLedger
from library_parts.folios import LibraryEntry, _serialized_memory_method
from library_parts.tfidf import _TfIdfIndex

from library_parts.graph_storage import GraphStorage
from library_parts.graph_writes import GraphWrites
from library_parts.recall import Recall
from library_parts.graph_links import GraphLinks
from library_parts.graph_evidence import GraphEvidence
from library_parts.memory_stats import MemoryStats
from library_parts.memory_tiers import TieredMemory

class TheLibraryMemory(GraphStorage, GraphWrites, Recall, GraphLinks, GraphEvidence, MemoryStats):
    """Persistent folio index with optional legacy graph exploration.

    Markdown and JSON folios remain the evidence record. A lightweight lexical
    index retrieves relevant episodes; a separate typed ledger stores curated
    claims. The persisted association graph is legacy and never ranks ordinary
    recall. Cold episodes may move to archive storage but remain searchable.

    Storage layout:
      library/
        entries/          <- active Markdown folios and JSON sidecars
        knowledge/        <- compiled, source-linked articles
        archive/          <- cold folios and JSON sidecars, still searchable
        graph_state.json  <- node metadata and legacy association edges
        memory_records.jsonl <- typed-claim lifecycle events
        memory_tiers.jsonl   <- RD-L4 tiered ownership index (library /
                                librarian / concierge); untagged records
                                read as library tier
    """

    # Recency tie-break half-life for episode search. This does not expire
    # durable records or make old evidence unavailable.
    HALF_LIFE_HOURS: float = 48.0

    # Activation cap (to prevent runaway reinforcement)
    MAX_ACTIVATION: float = 8.0

    # Hebbian edge weight bounds
    EDGE_WEIGHT_INIT: float = 0.5
    EDGE_WEIGHT_MAX: float = 4.0

    # Graph traversal: only follow co-activated edges at least this strong,
    # and cap fan-out so one seed cannot flood the context with neighbours.
    GRAPH_EDGE_MIN_WEIGHT: float = 1.0
    GRAPH_MAX_FANOUT: int = 5
    MAX_LINKS_PER_NODE: int = 12

    # Quality threshold for LoRA promotion eligibility
    KNOWLEDGE_QUALITY_THRESHOLD: float = 0.5

    # Hours dormant before pruning eligibility
    PRUNE_DORMANCY_HOURS: float = 720.0  # 30 days

    def __init__(
        self,
        storage_dir: Optional[str] = None,
        half_life_hours: float = 48.0,
    ):
        self.lock = threading.RLock()
        default_home = os.environ.get("LIBRARY_HOME") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        self.storage_dir = os.path.abspath(storage_dir or os.path.join(default_home, "library"))
        self.entries_dir = os.path.join(self.storage_dir, "entries")
        self.knowledge_dir = os.path.join(self.storage_dir, "knowledge")
        self.archive_dir = os.path.join(self.storage_dir, "archive")
        self.graph_state_path = os.path.join(self.storage_dir, "graph_state.json")
        self.ledger = MemoryLedger(os.path.join(self.storage_dir, "memory_records.jsonl"))
        # RD-L4: tiered ownership overlay (library / librarian / concierge) —
        # a sidecar index over the ledger; recall(perspective=...) is the
        # context feed for the orchestrator's atomic calls.
        self.tiers = TieredMemory(self.ledger, self.storage_dir)

        self.HALF_LIFE_HOURS = half_life_hours

        for d in (self.entries_dir, self.knowledge_dir, self.archive_dir):
            os.makedirs(d, exist_ok=True)

        # Episodic, knowledge, and archived source nodes
        self.nodes: List[Dict[str, Any]] = []

        # Legacy weighted adjacency: (min_id, max_id) -> weight
        self.edge_weights: Dict[Tuple[int, int], float] = {}

        # Fast lookup: entry_id -> index in self.nodes
        self._id_to_node_idx: Dict[str, int] = {}

        # TF-IDF lexical index
        self._tfidf = _TfIdfIndex()

        # Live LibraryEntry objects (in-progress and recently completed)
        self.entries: Dict[str, LibraryEntry] = {}

        # Load persisted state first, then scan filesystem for new files
        self._load_graph_state()
        self._sync_filesystem()










    @_serialized_memory_method
    def _load_existing_entries(self):
        """Alias kept for Librarian compatibility: re-syncs filesystem."""
        self.nodes = []
        self.edge_weights = {}
        self._id_to_node_idx = {}
        self._tfidf = _TfIdfIndex()
        self._load_graph_state()
        self._sync_filesystem()


# Backwards compatibility alias
NeuralWeb = TheLibraryMemory
