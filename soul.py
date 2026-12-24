"""Dynamic identity and working-location panel for The Library."""
from __future__ import annotations

import datetime
import hashlib
import json
import os
import re
import threading
from typing import Any, Dict

from library_runtime.panels import BasePanel


class SoulPanel(BasePanel):
    """Reload stable identity and write per-step working state."""

    def __init__(self, base_dir, memory, document_rag=None):
        super().__init__(
            panel_id="soul",
            name="Soul and Working Context",
            description="Reloads identity and self-editing guidance and records the current room and next need.",
            capabilities=["identity_load", "working_state", "self_knowledge"],
        )
        self.base_dir = os.path.abspath(base_dir)
        self.memory = memory
        self.document_rag = document_rag
        self.state_dir = os.path.join(memory.storage_dir, "soul")
        self.history_dir = os.path.join(self.state_dir, "entries")
        self.core_path = os.path.join(self.base_dir, "LIBRARIAN_SOUL.md")
        self.guide_path = os.path.join(self.base_dir, "LIBRARIAN_SELF_GUIDE.md")
        self._lock = threading.RLock()
        # Identity/guide pinned per entry at first sight: a coding panel
        # editing LIBRARIAN_SOUL.md mid-job must not change who the
        # Librarian is halfway through that same job. Reloads happen on the
        # next entry.
        self._pinned: Dict[str, Any] = {}
        os.makedirs(self.history_dir, exist_ok=True)

    @staticmethod
    def _read(path, fallback):
        try:
            with open(path, "r", encoding="utf-8") as fh:
                return fh.read().strip()
        except OSError:
            return fallback

    @staticmethod
    def _guide_excerpt(guide, query, location):
        terms = {w for w in re.findall(r"[\w]{4,}", (str(query) + " " + str(location)).lower())}
        sections = [part.strip() for part in re.split(r"\n\s*\n", guide) if part.strip()]
        ranked = sorted(
            sections,
            key=lambda part: sum(1 for word in terms if word in part.lower()),
            reverse=True,
        )
        return "\n\n".join(ranked[:2])[:900]

    @staticmethod
    def _atomic_json(path, data):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = f"{path}.{os.getpid()}.{hashlib.sha256(os.urandom(8)).hexdigest()[:8]}.tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2, default=str)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)

    def execute(self, input_data, context=None):
        data = input_data or {}
        entry_id = str(data.get("entry_id") or "idle")
        location = str(data.get("location") or data.get("panel_id") or "router")
        phase = str(data.get("phase") or "working")
        next_need = str(data.get("next_need") or data.get("query") or "")
        memory_refs = data.get("memory_refs") or []
        last_step = data.get("last_step")
        identity = self._read(
            self.core_path,
            "I am The Library: an open, self-modifying agent whose memory and documents are part of how I think.",
        )
        guide = self._read(
            self.guide_path,
            "Use self_modifier to inspect, change, verify, and record source changes.",
        )
        with self._lock:
            pinned = self._pinned.get(entry_id)
            if pinned is None:
                if len(self._pinned) > 128:
                    self._pinned.clear()
                self._pinned[entry_id] = (identity, guide)
                identity, guide = self._pinned[entry_id]
            else:
                identity, guide = pinned
        excerpt = self._guide_excerpt(guide, next_need, location)
        compact_identity = " ".join(identity.split())[:300]
        compact_last = last_step
        if isinstance(last_step, dict):
            compact_last = {
                "panel": last_step.get("panel_id"),
                "action": last_step.get("action"),
                "result": str(last_step.get("output_data", ""))[:350],
            }
        state = {
            "entry_id": entry_id,
            "location": location,
            "phase": phase,
            "next_need": next_need,
            "memory_refs": memory_refs[:8],
            "last_step": compact_last,
            "identity_sha256": hashlib.sha256(identity.encode("utf-8")).hexdigest(),
            "self_guide_sha256": hashlib.sha256(guide.encode("utf-8")).hexdigest(),
            "guide_excerpt": excerpt,
            "updated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        }
        soul_context = (
            f"IDENTITY: {compact_identity}\n"
            f"LOCATION: {location} | PHASE: {phase}\n"
            f"NEXT NEED: {next_need[:500] if next_need else '(not selected)'}\n"
            f"LAST STEP: {json.dumps(compact_last, ensure_ascii=False, default=str)[:450] if compact_last else '(none)'}\n"
            f"MEMORY REFERENCES: {json.dumps(memory_refs[:8], ensure_ascii=False, default=str)[:300]}\n"
            f"SELF-EDITING CONTEXT: {excerpt}"
        )
        # Tier-1 core block (item 8b): slot-addressable always-in-context
        # state, refreshed in place at every transition. Best-effort — a
        # failure here must never fail the step (recall lane still serves).
        core_block = None
        try:
            from library_runtime.core_block import refresh_core_block
            ledger = getattr(self.memory, "ledger", None)
            records = ledger.list() if ledger is not None else []
            core_block = refresh_core_block(
                getattr(self.memory, "storage_dir", "") or "",
                records,
                {"location": location, "phase": phase,
                 "next_need": next_need, "last_step": compact_last},
                compact_identity,
            )
            if core_block.get("text"):
                soul_context += "\n" + core_block["text"]
        except Exception:
            core_block = None
        # Per-entry current state is authoritative (concurrent entries do
        # not clobber each other); soul/current.json remains as the familiar
        # last-writer snapshot for operators/tests.
        entry_hash = hashlib.sha256(entry_id.encode("utf-8")).hexdigest()
        current_path = os.path.join(self.state_dir, "current.json")
        entry_current_path = os.path.join(self.history_dir, entry_hash + ".current.json")
        history_path = os.path.join(self.history_dir, entry_hash + ".jsonl")
        with self._lock:
            self._atomic_json(entry_current_path, state)
            self._atomic_json(current_path, state)
            with open(history_path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(state, ensure_ascii=False, default=str) + "\n")
                fh.flush()
                os.fsync(fh.fileno())
        return {
            "origin": self.id,
            "status": "success",
            "data": {
                "identity": identity,
                "self_guide": guide,
                "guide_excerpt": excerpt,
                "state": state,
                "state_path": current_path,
                "soul_context": soul_context,
                "core_block": core_block,
            },
            "functioning": f"Reloaded identity and self-editing guide; moved to {location} for entry {entry_id}.",
        }
