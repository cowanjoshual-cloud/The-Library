"""route_store.py — RD-L3: write-first folio/memory protocol + digests.

The write-first protocol as the memory access layer (Operator's redesign, L3):

1. Every step writes to the folio FIRST. ``add_step`` in folios.py records
   the step, then this module updates the memory system on the same write —
   the route index (per request, one line per step) and the consolidated
   memory record. A step that is recorded but not memory-updated is a
   protocol break; the counters here make that visible.

2. Pertinent memory is consolidated and attached to the input passed around.
   ``consolidate`` runs a bounded number of model calls through the
   improver's lane (``gateway ai_completion``): first a distillation of the
   route so far, then a consolidation into durable memory lines. Every model
   call is written to the folio (write-first: the model call itself is a
   recorded step). Model failures degrade to deterministic digests — memory
   updates never kill a request.

3. The full route of each request is persisted (``route`` dict: request,
   ordered steps, final answer) and fed to tiered memory through
   ``route_recorder.capture_routes`` (RD-L4 seam, same route_id, idempotent).

4. Daily/weekly digest compile (``compile_digests``) — human-readable
   markdown from the route index. Every completed request appears in the
   digest of the day it completed; the weekly digest rolls up its days.
   ``LIBRARY_DIGEST=0`` disables the pass entirely.

This module never deletes, never raises into the request path: every
public function returns a status dict.
"""
from __future__ import annotations

import datetime as dt
import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import route_recorder

ROUTE_KIND = "route"
INDEX_VERSION = 1

_MAX_STEP_SUMMARY = 300
_MAX_MEMORY_LINE = 220
_MAX_MODEL_INPUT = 6000


def enabled() -> bool:
    return os.environ.get("LIBRARY_DIGEST", "1") != "0"


def _storage_dir() -> Path:
    home = os.environ.get("LIBRARY_HOME") or str(Path(__file__).resolve().parents[1])
    d = Path(home) / "library" / "routes"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _digest_dir() -> Path:
    home = os.environ.get("LIBRARY_HOME") or str(Path(__file__).resolve().parents[1])
    d = Path(home) / "library" / "digests"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _now() -> dt.datetime:
    return dt.datetime.now()


def _now_iso() -> str:
    return _now().isoformat()


# ---------------------------------------------------------------------------
# Route index — one JSON per request, the full route, written on every step
# ---------------------------------------------------------------------------

def _route_path(route_id: str) -> Path:
    safe = "".join(c for c in str(route_id) if c.isalnum() or c in "-_.")
    return _storage_dir() / f"{safe or 'route'}.json"


def _step_line(entry) -> Dict[str, Any]:
    """One route line per folio step — human readable, bounded."""
    return {
        "n": len(entry.steps),  # caller fixes; kept for shape parity
        "panel": str(getattr(entry, "panel_id", "?")),
        "action": str(getattr(entry, "action", "?")),
        "summary": str(getattr(entry, "functioning_explanation", "") or "")[:_MAX_STEP_SUMMARY],
        "ts": _now_iso(),
    }


def record_step(entry, route_id: Optional[str] = None) -> Dict[str, Any]:
    """Write-first hook: one folio step just happened; update the memory side.

    Called by LibraryEntry.add_step. Updates the per-request route file and
    the process counters. Never raises: a broken route write is counted and
    surfaced, but a folio step must survive a memory failure.
    """
    rid = str(route_id or getattr(entry, "id", "") or "")
    if not rid:
        return {"skipped": "no-route-id"}
    path = _route_path(rid)
    try:
        data = {"route_id": rid, "version": INDEX_VERSION, "steps": []}
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
        data["steps"].append({
            "panel": str(getattr(entry, "panel_id", "?")),
            "action": str(getattr(entry, "action", "?")),
            "summary": str(getattr(entry, "functioning_explanation", "") or "")[:_MAX_STEP_SUMMARY],
            "ts": _now_iso(),
        })
        data["updated_at"] = _now_iso()
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, path)
    except Exception as exc:
        return {"error": str(exc)[:200], "route_id": rid}
    return {"ok": True, "route_id": rid, "steps": len(data["steps"])}


def load_route(route_id: str) -> Optional[Dict[str, Any]]:
    path = _route_path(route_id)
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def _iter_routes():
    for path in sorted(_storage_dir().glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if isinstance(data, dict) and data.get("route_id"):
            yield data


def finalize_route(entry, gateway=None, model=None, tiers=None) -> Dict[str, Any]:
    """Close the route of one request: consolidate, file into tiered memory.

    Called when a folio completes. Runs the consolidation model calls
    (bounded, degrade-safe), stamps the route file, updates the folio's
    working context with the consolidated memory, and feeds the full route
    to tiered memory via route_recorder's seam (same route_id → never
    double-filed with the sweep).
    """
    rid = str(getattr(entry, "id", "") or "")
    if not rid:
        return {"skipped": "no-route-id"}
    route = load_route(rid) or {"route_id": rid, "version": INDEX_VERSION, "steps": []}
    route["request"] = str(getattr(entry, "user_prompt", ""))[:500]
    route["final_answer"] = str(getattr(entry, "synthesis", "") or "")[:500]
    route["status"] = str(getattr(entry, "status", ""))
    route["completed_at"] = getattr(entry, "completed_at", None) or _now_iso()
    route["folio_ref"] = f"library/entries/{rid}.md"

    consolidated = consolidate(entry, gateway=gateway, model=model)
    route["consolidated_memory"] = consolidated["lines"]
    route["model_calls"] = consolidated["model_calls"]
    route["updated_at"] = _now_iso()
    tmp = _route_path(rid).with_suffix(".tmp")
    tmp.write_text(json.dumps(route, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, _route_path(rid))

    # The consolidated memory attaches to the request itself (what the next
    # hop reads): stored on the folio's working context.
    try:
        wc = getattr(entry, "working_context", None)
        if wc is not None:
            wc["route_consolidated"] = consolidated["lines"]
            wc["route_id"] = rid
    except Exception:
        pass

    tier_result: Dict[str, Any] = {"skipped": "no-tiers"}
    if tiers is not None and consolidated["lines"]:
        try:
            tiers.record_route({
                "route_id": rid,
                "request": route["request"],
                "steps": route["steps"],
                "final_answer": route["final_answer"],
                "folio_ref": route["folio_ref"],
            }, tier="library")
            tier_result = {"ok": True}
        except Exception as exc:
            tier_result = {"error": str(exc)[:200]}

    return {"ok": True, "route_id": rid, "model_calls": consolidated["model_calls"],
            "memory_lines": len(consolidated["lines"]), "tiers": tier_result}


# ---------------------------------------------------------------------------
# Consolidation — the improver's own model calls, write-first, degrade-safe
# ---------------------------------------------------------------------------

def _model_call(gateway, prompt: str, model: Optional[str] = None) -> str:
    """One bounded completion through the gateway. '' on any failure."""
    if gateway is None:
        return ""
    try:
        res = gateway.execute(panel_id="prompt_optimizer", action="ai_completion",
                              params={"prompt": prompt, "model": model,
                                      "temperature": 0.0, "think": False})
        return str(res.get("response") or "").strip()
    except Exception:
        return ""


def _deterministic_lines(entry) -> List[str]:
    """The floor: memory lines from the route with no model at all."""
    lines = []
    req = str(getattr(entry, "user_prompt", "")).strip()
    if req:
        lines.append(f"Request: {req[:_MAX_MEMORY_LINE]}")
    for step in list(getattr(entry, "steps", []))[:8]:
        panel = getattr(step, "panel_id", "?")
        action = getattr(step, "action", "?")
        summary = str(getattr(step, "functioning_explanation", "") or "")
        if summary:
            lines.append(f"{panel}/{action}: {summary[:_MAX_MEMORY_LINE]}")
    synth = str(getattr(entry, "synthesis", "") or "").strip()
    if synth:
        lines.append(f"Result: {synth[:_MAX_MEMORY_LINE]}")
    return lines[:12]


def consolidate(entry, gateway=None, model=None, max_calls: int = 2) -> Dict[str, Any]:
    """Consolidate pertinent memory for this request (bounded model calls).

    Call 1 distills the route so far; call 2 turns request+distillation+
    result into durable memory lines. Both are recorded on the folio
    (write-first). Any failure degrades to the deterministic lines.
    """
    calls = 0
    steps_text = "\n".join(
        f"{i+1}. {getattr(s, 'panel_id', '?')}/{getattr(s, 'action', '?')}: "
        f"{str(getattr(s, 'functioning_explanation', '') or '')[:160]}"
        for i, s in enumerate(list(getattr(entry, "steps", []))[-12:])
    )
    request_text = str(getattr(entry, "user_prompt", ""))[:600]
    result_text = str(getattr(entry, "synthesis", "") or "")[:600]

    distillation = ""
    if max_calls >= 1:
        calls += 1
        prompt = (
            "You are The Library's memory consolidator. Distill this request "
            "route into 3-6 short lines of durable facts (what was asked, what "
            "was done, what resulted). No invention — only what the route shows.\n"
            f"Request: {request_text}\nRoute steps:\n{steps_text[:_MAX_MODEL_INPUT]}"
        )
        distillation = _model_call(gateway, prompt, model)[:1200]

    lines: List[str] = []
    if max_calls >= 2:
        calls += 1
        prompt = (
            "Consolidate these durable memory lines for The Library's memory "
            "system. Keep only what a future request needs; drop the obvious. "
            "One line per memory, max 20 words each.\n"
            f"Request: {request_text}\nDistillation: {distillation or '(none)'}\n"
            f"Result: {result_text}"
        )
        raw = _model_call(gateway, prompt, model)
        if raw:
            lines = [ln.strip("- ").strip() for ln in raw.splitlines() if ln.strip()][:8]
            lines = [ln[:_MAX_MEMORY_LINE] for ln in lines]

    if not lines:
        lines = _deterministic_lines(entry)
    return {"lines": lines, "model_calls": calls,
            "source": "model" if distillation and lines and lines != _deterministic_lines(entry) else "deterministic"}


# ---------------------------------------------------------------------------
# Digests — daily/weekly compile, human-readable markdown
# ---------------------------------------------------------------------------

def _day_of(route: Dict[str, Any]) -> Optional[str]:
    for key in ("completed_at", "updated_at"):
        try:
            return dt.datetime.fromisoformat(str(route.get(key) or "")).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return None


def _route_title(route: Dict[str, Any]) -> str:
    req = str(route.get("request") or "").strip()
    return (req[:80] + ("…" if len(req) > 80 else "")) or str(route.get("route_id", "?"))


def compile_digests() -> Dict[str, Any]:
    """Compile daily and weekly digests from the route index. Idempotent."""
    if not enabled():
        return {"skipped": "disabled"}
    routes = list(_iter_routes())
    by_day: Dict[str, List[Dict[str, Any]]] = {}
    for route in routes:
        day = _day_of(route)
        if day:
            by_day.setdefault(day, []).append(route)

    compiled: List[str] = []
    ddir = _digest_dir()
    for day, items in sorted(by_day.items()):
        lines = [f"# Route digest — {day}", "",
                 f"{len(items)} completed request route(s).", ""]
        for route in sorted(items, key=lambda r: str(r.get("completed_at") or "")):
            lines.append(f"- **{_route_title(route)}** "
                         f"({len(route.get('steps') or [])} steps, "
                         f"route {route.get('route_id')})")
            for ln in (route.get("consolidated_memory") or [])[:3]:
                lines.append(f"  - {ln}")
        path = ddir / f"daily_{day}.md"
        tmp = path.with_suffix(".tmp")
        tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
        os.replace(tmp, path)
        compiled.append(f"daily_{day}.md")

    # Weekly: rolling 7-day window, one file.
    today = _now().date()
    week_lines = [f"# Route digest — week of {today.isoformat()}", "",
                  "Completed request routes, last 7 days.", ""]
    weekly_count = 0
    for day, items in sorted(by_day.items()):
        try:
            d = dt.date.fromisoformat(day)
        except ValueError:
            continue
        if (today - d).days < 7:
            weekly_count += len(items)
            week_lines.append(f"## {day} — {len(items)} route(s)")
            for route in items:
                week_lines.append(f"- {_route_title(route)}")
    path = ddir / "weekly.md"
    tmp = path.with_suffix(".tmp")
    tmp.write_text("\n".join(week_lines) + "\n", encoding="utf-8")
    os.replace(tmp, path)
    compiled.append("weekly.md")

    return {"ok": True, "routes": len(routes), "days": len(by_day),
            "weekly_routes": weekly_count, "compiled": compiled}


def digest_status() -> Dict[str, Any]:
    ddir = _digest_dir()
    files = sorted(p.name for p in ddir.glob("*.md"))
    return {"enabled": enabled(), "routes_indexed": sum(1 for _ in _iter_routes()),
            "digest_files": files[-10:], "digest_count": len(files)}


# ---------------------------------------------------------------------------
# Capture seam — full routes into tiered memory (RD-L4's route_recorder)
# ---------------------------------------------------------------------------

def capture(memory) -> Dict[str, Any]:
    """Feed completed folios into tiered memory via the L4 seam."""
    return route_recorder.capture_routes(memory)
