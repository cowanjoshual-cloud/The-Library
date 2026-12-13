"""
librarian.py — The Library: Background Librarian Engine
=========================================================
The Librarian is the agent's long-term memory curator. It runs in the
background (or on-demand) and does three things:

  1. CONSOLIDATION: Scans episodic folios, clusters them thematically,
     synthesizes permanent Master Knowledge Folios in library/knowledge/,
     and deliberately avoids inferring graph edges from broad tag clusters.

  2. LORA PIPELINE: Extracts high-quality (score >= threshold) interaction
     pairs and distills them into:
       - ChatML JSONL  (for trl/unsloth SFTTrainer)
       - Alpaca JSON   (for llama.cpp finetune / general use)
       - LoRA config JSON
       - Ollama Modelfile
       - A ready-to-run unsloth training script (train_lora.py)

  3. HEALTH METRICS: Reports on memory density, decay state, LoRA
     eligibility, and recommended maintenance actions.

Architecture note:
  The Librarian is intentionally CPU-bound and lightweight. It reads
  Markdown files and writes JSON/JSONL. It never loads a model itself;
  the heavy lifting stays in the panels where GPU VRAM is managed.
"""

from __future__ import annotations

from model_defaults import default_model
import os
import json
import re
import datetime
import math
import queue
import threading
from typing import Any, Dict, List, Optional, Tuple

from gateway import ToolGateway



from library_parts.consolidation import Consolidation
from library_parts.articles import Articles
from library_parts.dataset import Dataset
from library_parts.training import Training

class TheLibrarian(Consolidation, Articles, Dataset, Training):
    """
    Background engine that transforms episodic memory folios into a
    time-aware, consolidated knowledge web and LoRA training datasets.
    """

    # Minimum quality score for a folio to enter the LoRA dataset
    LORA_QUALITY_THRESHOLD: float = 0.5

    # Minimum folios in a cluster to warrant a knowledge article
    MIN_CLUSTER_SIZE: int = 1

    def __init__(
        self,
        memory,
        gateway: Optional[ToolGateway] = None,
        base_dir: Optional[str] = None,
    ):
        self.memory = memory
        self.gateway = gateway or ToolGateway()
        # Data root follows LIBRARY_HOME when set (Green sandbox, separate home),
        # else the source root — same resolution as TheLibraryMemory.
        self.base_dir = base_dir or os.environ.get("LIBRARY_HOME") or os.path.dirname(os.path.abspath(__file__))
        self.knowledge_dir = os.path.join(self.base_dir, "library", "knowledge")
        self.loras_dir = os.path.join(self.base_dir, "loras")
        self.datasets_dir = os.path.join(self.loras_dir, "datasets")
        self.weights_dir = os.path.join(self.loras_dir, "weights")

        for d in (self.knowledge_dir, self.datasets_dir, self.weights_dir):
            os.makedirs(d, exist_ok=True)

        self._maintenance_queue = queue.Queue(maxsize=1)
        self._maintenance_thread = None
        self._maintenance_lock = threading.RLock()
        self._maintenance_stop = threading.Event()
        self._maintenance_status = {"state": "stopped", "last_error": None, "last_completed_at": None}

    def _set_maintenance_status(self, **updates):
        with self._maintenance_lock:
            self._maintenance_status.update(updates)

    def start_background(self, document_rag=None):
        """Start one coalescing maintenance worker and queue the initial refresh."""
        self._maintenance_stop.clear()
        with self._maintenance_lock:
            if self._maintenance_thread and self._maintenance_thread.is_alive():
                # Already running: still queue the requested refresh instead
                # of silently dropping it.
                self.schedule_maintenance(document_rag)
                return
            def worker():
                self._set_maintenance_status(state="idle")
                while not self._maintenance_stop.is_set():
                    try:
                        job = self._maintenance_queue.get(timeout=1)
                    except queue.Empty:
                        continue
                    try:
                        self._set_maintenance_status(state="indexing")
                        rag = job.get("document_rag")
                        extra = {}
                        if rag:
                            extra["index_result"] = rag.refresh()
                        self._set_maintenance_status(state="compiling", **extra)
                        compile_result = self.consolidate_memory()
                        self._set_maintenance_status(
                            compile_result=compile_result, last_error=None,
                            last_completed_at=datetime.datetime.now().isoformat())
                    except Exception:
                        import traceback
                        traceback.print_exc()
                        self._set_maintenance_status(last_error=traceback.format_exc()[-500:])
                    finally:
                        self._set_maintenance_status(state="idle")
                        self._maintenance_queue.task_done()
                self._set_maintenance_status(state="stopped")
            self._set_maintenance_status(state="starting")
            self._maintenance_thread = threading.Thread(target=worker, name="library-maintenance", daemon=True)
            self._maintenance_thread.start()
        self.schedule_maintenance(document_rag)

    def stop_background(self, timeout=5):
        """Signal the maintenance worker to stop and join it (bounded)."""
        self._maintenance_stop.set()
        thread = self._maintenance_thread
        if thread and thread.is_alive():
            thread.join(timeout=timeout)
        with self._maintenance_lock:
            if not thread or not thread.is_alive():
                self._maintenance_thread = None
                self._maintenance_status["state"] = "stopped"

    def schedule_maintenance(self, document_rag=None):
        """Queue background indexing and compilation; coalesce if work is already queued."""
        try:
            self._maintenance_queue.put_nowait({"document_rag": document_rag})
            return {"queued": True}
        except queue.Full:
            return {"queued": False, "coalesced": True}

    def background_status(self):
        with self._maintenance_lock:
            return dict(self._maintenance_status)

    # =========================================================================
    # 1. Thematic Knowledge Consolidation
    # =========================================================================


    # =========================================================================
    # 2. Memory-to-LoRA Training Pipeline
    # =========================================================================

    # =========================================================================
    # 3. Memory Health Metrics
    # =========================================================================

    def get_memory_status(self) -> Dict[str, Any]:
        """Returns comprehensive diagnostic metrics of the living memory web."""
        folios = self._load_all_folio_data()

        knowledge_files = (
            [f for f in os.listdir(self.knowledge_dir) if f.endswith(".md")]
            if os.path.exists(self.knowledge_dir) else []
        )
        dataset_files = (
            [f for f in os.listdir(self.datasets_dir) if f.endswith(".jsonl")]
            if os.path.exists(self.datasets_dir) else []
        )
        script_files = (
            [f for f in os.listdir(self.loras_dir) if f.startswith("train_lora_") and f.endswith(".py")]
            if os.path.exists(self.loras_dir) else []
        )

        # Tag distribution
        tag_counts: Dict[str, int] = {}
        for f in folios:
            for t in f.get("tags", []):
                tag_counts[t] = tag_counts.get(t, 0) + 1

        # Quality distribution
        lora_eligible = [f for f in folios if f.get("quality_score", 0.0) >= self.LORA_QUALITY_THRESHOLD]
        quality_scores = sorted([f.get("quality_score", 0.0) for f in folios], reverse=True)
        avg_quality = sum(quality_scores) / max(len(quality_scores), 1)

        # Neural web stats (from memory object)
        neural_stats = {}
        if hasattr(self.memory, "get_time_aware_stats"):
            neural_stats = self.memory.get_time_aware_stats()

        # Recommendations
        recommendations = []
        if len(lora_eligible) >= 10 and not dataset_files:
            recommendations.append(f"Run /lora to distill {len(lora_eligible)} eligible folios into a training dataset.")
        if neural_stats.get("cold_prune_candidates", 0) > 10:
            recommendations.append(f"Run /prune to archive {neural_stats['cold_prune_candidates']} cold nodes and keep the graph lightweight.")
        if len(folios) >= 20 and not knowledge_files:
            recommendations.append("Run /consolidate to synthesize accumulated experience into Master Knowledge Folios.")

        return {
            "total_interaction_folios": len(folios),
            "lora_eligible_folios": len(lora_eligible),
            "average_quality_score": round(avg_quality, 3),
            "consolidated_knowledge_articles": len(knowledge_files),
            "lora_datasets_prepared": len(dataset_files),
            "lora_training_scripts": len(script_files),
            "tag_distribution": tag_counts,
            "knowledge_articles": knowledge_files,
            "datasets": dataset_files,
            "training_scripts": script_files,
            "neural_web_stats": neural_stats,
            "recommendations": recommendations,
        }

    def run_prune(self, dry_run: bool = True) -> Dict[str, Any]:
        """Convenience wrapper: calls memory.prune_cold_nodes()."""
        if hasattr(self.memory, "prune_cold_nodes"):
            return self.memory.prune_cold_nodes(dry_run=dry_run)
        return {"error": "Memory does not support pruning."}
