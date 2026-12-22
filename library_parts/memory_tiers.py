"""
memory_tiers.py — Tiered memory layer (Redesign Lane L4, 2026-12-19).

Operator's design (REDESIGN_2026-12-19.md): memory is tiered across the library
and its two agent programs —

  * library    — shared house memory: everyone sees it (panels, both agents,
                 the user, the council room)
  * librarian  — the Librarian's work memory: hers + the library tier
  * concierge  — the Concierge's user-service memory: his + the library tier

Every panel gets pertinent memory and context stays low via atomic calls:
``recall(query, perspective=...)`` returns the compact records visible to
that perspective, ranked by the ledger's own relevance search — never a full
dump. Memory is selective and inherits the ledger's evidence lifecycle
(propose -> confirm -> supersede -> retract); the tier layer never copies
content, it only records *ownership*.

Untagged ledger records (all pre-L4 history) read as ``library`` tier so
nothing goes dark on upgrade.

Storage: ``library/memory_tiers.jsonl`` — append-only events with a
rebuildable projection (same pattern as the ledger itself).
"""

from __future__ import annotations

import datetime
import json
import os
import threading
from typing import Any, Dict, List, Optional, Set

TIERS = ("library", "librarian", "concierge")
DEFAULT_TIER = "library"


def _now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def _clean_tier(tier: Optional[str]) -> str:
    tier = str(tier or DEFAULT_TIER).strip().lower()
    if tier not in TIERS:
        raise ValueError(
            f"Unknown memory tier: {tier!r} (expected one of {', '.join(TIERS)})"
        )
    return tier


class TierIndex:
    """Append-only memory_id -> ownership index over the MemoryLedger.

    Events: {"op": "tag", "memory_id", "tier", "owner", "route_id",
    "folio_ref", "note", "at"}. The projection keeps the latest tag per
    record, so reassignment (migration, supersession routing) is just
    another event — history stays in the file.
    """

    def __init__(self, path: str):
        self.path = path
        self._lock = threading.RLock()
        self._by_id: Dict[str, Dict[str, Any]] = {}
        self._load()

    def _load(self) -> None:
        if not os.path.exists(self.path):
            return
        with open(self.path, "r", encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    continue  # a corrupt tail line never bricks the index
                if event.get("op") == "tag" and event.get("memory_id"):
                    self._by_id[event["memory_id"]] = event

    def _append(self, event: Dict[str, Any]) -> None:
        parent = os.path.dirname(self.path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(self.path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(event, ensure_ascii=False) + "\n")

    def tag(
        self,
        memory_id: str,
        tier: str,
        owner: Optional[str] = None,
        route_id: Optional[str] = None,
        folio_ref: Optional[str] = None,
        note: str = "",
    ) -> Dict[str, Any]:
        memory_id = str(memory_id or "").strip()
        if not memory_id:
            raise ValueError("memory_id is required to tag a memory.")
        event = {
            "op": "tag",
            "memory_id": memory_id,
            "tier": _clean_tier(tier),
            "owner": str(owner).strip() if owner else None,
            "route_id": str(route_id).strip() if route_id else None,
            "folio_ref": str(folio_ref).strip() if folio_ref else None,
            "note": str(note or "")[:500],
            "at": _now_iso(),
        }
        with self._lock:
            self._append(event)
            self._by_id[memory_id] = event
        return dict(event)

    def get(self, memory_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            event = self._by_id.get(str(memory_id or "").strip())
            return dict(event) if event else None

    def all(self) -> Dict[str, Dict[str, Any]]:
        with self._lock:
            return {mid: dict(ev) for mid, ev in self._by_id.items()}

    def counts(self) -> Dict[str, int]:
        with self._lock:
            counts = {tier: 0 for tier in TIERS}
            for event in self._by_id.values():
                counts[event.get("tier", DEFAULT_TIER)] += 1
            return counts


class TieredMemory:
    """Tier overlay on the existing typed-claim ledger (L4).

    The ledger stays the single source of truth for claim content and
    lifecycle. This class files claims into tiers, records a completed
    request route (the L3 seam), and answers tier-scoped recall for the
    orchestrator's atomic calls (L2).
    """

    def __init__(self, ledger: Any, storage_dir: str):
        self.ledger = ledger
        self.storage_dir = storage_dir
        self.index = TierIndex(os.path.join(storage_dir, "memory_tiers.jsonl"))

    # -- visibility -------------------------------------------------------

    @staticmethod
    def visible_tiers(perspective: Optional[str]) -> Set[str]:
        """Tiers whose records a caller holding ``perspective`` may recall.

        library sees everything (house memory); an agent sees its own tier
        plus the library tier (the house can audit its agents), never the
        other agent's tier.
        """
        perspective = _clean_tier(perspective)
        if perspective == "library":
            return set(TIERS)
        return {perspective, DEFAULT_TIER}

    # -- writes -------------------------------------------------------------

    def file(
        self,
        content: str,
        tier: str,
        source_refs: List[str],
        kind: str = "fact",
        owner: Optional[str] = None,
        route_id: Optional[str] = None,
        folio_ref: Optional[str] = None,
        confidence: float = 0.5,
        tags: Optional[List[str]] = None,
        valid_from: Optional[str] = None,
        valid_until: Optional[str] = None,
    ) -> Dict[str, Any]:
        """File one evidence-backed claim into a tier (ledger propose + tag)."""
        refs = [str(r).strip() for r in (source_refs or []) if str(r).strip()]
        if not refs:
            raise ValueError(
                "Tiered memory is evidence-backed: at least one source "
                "reference (folio id, route id, chat id) is required."
            )
        record = self.ledger.propose(
            content,
            kind=kind,
            source_refs=refs,
            confidence=confidence,
            valid_from=valid_from,
            valid_until=valid_until,
            tags=list(tags or []) + ["tier:" + _clean_tier(tier)],
        )
        self.index.tag(
            record["id"], tier, owner=owner, route_id=route_id, folio_ref=folio_ref
        )
        return record

    def tag(self, memory_id: str, tier: str, **kwargs) -> Dict[str, Any]:
        """Tag an existing ledger record into a tier (no content change)."""
        return self.index.tag(memory_id, tier, **kwargs)

    def record_route(self, route: Dict[str, Any], tier: str = "library") -> Dict[str, Any]:
        """L3 seam: store a completed request route as tiered memory.

        ``route`` shape (produced by the orchestrator / route store, L2/L3)::

            {"route_id": ..., "request": ..., "steps": [{"panel": ...,
             "action": ..., "summary": ...}, ...], "final_answer": ...}

        Files one human-readable digest record plus one record per step, all
        tagged with the route_id so the full route stays reconstructable and
        the digests can compile into daily/weekly reading pages.
        """
        route_id = str(route.get("route_id") or "").strip()
        if not route_id:
            raise ValueError("route_id is required")
        steps = route.get("steps") or []
        request = str(route.get("request") or "").strip()
        final = str(route.get("final_answer") or "").strip()
        lines = [f"Route {route_id} — request: {request}"]
        for i, step in enumerate(steps, 1):
            lines.append(
                f"  {i}. [{step.get('panel', '?')}] {step.get('action', '?')}: "
                f"{str(step.get('summary') or step.get('output') or '')[:200]}"
            )
        lines.append(f"Reply: {final[:300]}")
        digest = self.file(
            "\n".join(lines),
            tier,
            source_refs=[route_id],
            kind="project_state",
            route_id=route_id,
            folio_ref=route.get("folio_ref"),
            tags=["route", "route-digest"],
            confidence=0.9,
        )
        for i, step in enumerate(steps, 1):
            self.file(
                f"Route {route_id} step {i}: panel={step.get('panel', '?')} "
                f"action={step.get('action', '?')} :: "
                f"{str(step.get('summary') or '')[:300]}",
                tier,
                source_refs=[route_id],
                kind="fact",
                route_id=route_id,
                tags=["route", "route-step"],
                confidence=0.9,
            )
        return digest

    def reassign(
        self, memory_id: str, tier: str, owner: Optional[str] = None, note: str = ""
    ) -> Dict[str, Any]:
        """Move an existing record to another tier (history kept in the index)."""
        return self.index.tag(memory_id, tier, owner=owner, note=note or "reassigned")

    # -- reads ---------------------------------------------------------------

    def recall(
        self,
        query: str,
        perspective: Optional[str] = "library",
        k: int = 8,
        kinds: Optional[List[str]] = None,
        include_candidates: bool = True,
    ) -> List[Dict[str, Any]]:
        """Compact, tier-visible records — the context feed for atomic calls.

        Ranked by the ledger's own relevance search; tier visibility filters
        the pool. Untagged (legacy) records read as library tier. Candidate
        claims are included by default — confidence and status ride along so
        the caller (panel, orchestrator) judges certainty, never hides it.
        """
        visible = self.visible_tiers(perspective)
        hits = self.ledger.search(
            query,
            top_k=max(int(k) * 4, 24),
            include_candidates=include_candidates,
        )
        out: List[Dict[str, Any]] = []
        for record in hits:
            entry = self.index.get(record.get("id", "")) or {}
            tier = entry.get("tier", DEFAULT_TIER)
            if tier not in visible:
                continue
            if kinds and record.get("type") not in kinds:
                continue
            out.append(
                {
                    "memory_id": record.get("id"),
                    "content": record.get("content"),
                    "type": record.get("type"),
                    "tier": tier,
                    "confidence": record.get("confidence"),
                    "status": record.get("status"),
                    "route_id": entry.get("route_id"),
                    "owner": entry.get("owner"),
                }
            )
            if len(out) >= int(k):
                break
        return out

    def stats(self) -> Dict[str, Any]:
        all_tags = self.index.all()
        routes = {
            ev.get("route_id") for ev in all_tags.values() if ev.get("route_id")
        }
        return {
            "tiers": self.index.counts(),
            "tagged": len(all_tags),
            "routes": len(routes),
            "untagged_read_as": DEFAULT_TIER,
            "index": self.index.path,
        }