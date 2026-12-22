"""
route_recorder.py — RD-L4: file completed request routes into tiered memory.

Every completed folio IS the full route of one request — its steps in order,
plus the final synthesis. This sweep turns each completed folio into route
records in the tier index (one human-readable digest plus one record per
step, all tagged with the folio id as route_id), so request routes feed the
tiered memory system: "the folio gets stored as the full route of that
request, then broken down into human-readable folios and compiled
(daily/weekly)" — Operator's redesign brief, 2026-12-19.

Idempotent: a folio whose route_id is already in the tier index is skipped,
so the nightly consolidation pass, forced runs, and direct orchestrator
calls all coexist without double-filing.

Wiring:
  * ``consolidation.run()`` calls ``capture_routes()`` on every nightly /
    beat-tend / forced pass (the-library.service).
  * The orchestrator (L2) may call this directly at completion, or call
    ``TieredMemory.record_route()`` with the live route dict — both land in
    the same tier index under the same route_id, so a folio captured live
    is never re-filed by the sweep.
"""

from __future__ import annotations

import json
import os
from typing import Any, Dict, List, Optional


def _entry_route(entry: Dict[str, Any], folio_ref: str) -> Optional[Dict[str, Any]]:
    """Build a route dict from a completed entry sidecar; None if not one."""
    if entry.get("status") != "completed":
        return None
    route_id = str(entry.get("id") or "").strip()
    if not route_id:
        return None
    steps = entry.get("steps") or []
    return {
        "route_id": route_id,
        "request": str(entry.get("user_prompt") or entry.get("title") or "")[:500],
        "steps": [
            {
                "panel": s.get("panel_id", "?"),
                "action": s.get("action", "?"),
                "summary": str(s.get("functioning_explanation") or "")[:300],
            }
            for s in steps
            if isinstance(s, dict)
        ],
        "final_answer": str(entry.get("synthesis") or "")[:500],
        "folio_ref": folio_ref,
    }


def capture_routes(memory: Any, limit: Optional[int] = None) -> Dict[str, Any]:
    """Sweep completed folios into tiered memory. Idempotent per folio.

    ``memory`` is the TheLibraryMemory facade (needs ``.tiers`` and the
    ``.entries_dir`` / ``.archive_dir`` attributes). One bad folio never
    stops the sweep; the return value summarizes what happened.
    """
    tiers = getattr(memory, "tiers", None)
    if tiers is None:
        return {"error": "memory has no tiers overlay"}

    recorded = {
        ev.get("route_id")
        for ev in tiers.index.all().values()
        if ev.get("route_id")
    }

    paths: List[tuple] = []
    for attr in ("entries_dir", "archive_dir"):
        d = getattr(memory, attr, None)
        if d and os.path.isdir(d):
            for name in sorted(os.listdir(d)):
                if name.endswith(".json"):
                    paths.append((os.path.join(d, name),
                                  f"library/{os.path.basename(d)}/{name}"))

    scanned = filed = skipped = 0
    route_ids: List[str] = []
    seen = set()
    for path, ref in paths:
        try:
            with open(path, "r", encoding="utf-8") as handle:
                entry = json.load(handle)
        except (OSError, json.JSONDecodeError, UnicodeDecodeError):
            continue
        if not isinstance(entry, dict):
            continue
        rid = str(entry.get("id") or "").strip()
        if not rid or rid in seen:
            continue
        seen.add(rid)
        scanned += 1
        if rid in recorded:
            skipped += 1
            continue
        route = _entry_route(entry, folio_ref=ref)
        if route is None:
            continue  # in_progress / failed folios are not routes yet
        try:
            tiers.record_route(route, tier="library")
            filed += 1
            route_ids.append(rid)
        except Exception:
            continue  # one bad folio never stops the sweep
        if limit and filed >= int(limit):
            break

    return {
        "scanned": scanned,
        "filed": filed,
        "skipped_existing": skipped,
        "new_route_ids": route_ids[:20],
    }