"""A7 — Nightly consolidation: what the library did while Operator slept.

A scheduled pass the heartbeat tend run triggers on the first beat at or
after ``LIBRARY_CONSOLIDATION_HOUR`` (default 23, local — one hour after
the daily letter composes at 22):

1. **Shelves compiler refresh** — ``compile_shelves()`` finally gets a
   service-side trigger (flagged in A4: it had only ever been called by
   tests). Day-books, dossiers and the index are rebuilt from the day's
   real records, and stale pages are pruned.
2. **Dossier stitching** — the rebuild stitches every occurrence of a
   task family into one dossier across days; the report names the
   multi-day dossiers so the stitching is visible, not implicit.
3. **Stale-entry sweep** — the typed memory ledger is swept for candidate
   records left unconfirmed for ``LIBRARY_CONSOLIDATION_STALE_DAYS``
   (default 7) days. They await the Librarian's judgment and are listed
   by id, claim_key and age — the sweep reports, it never deletes.
4. **Ledger rollup** — one observation per night summarizing the ledger
   (totals by status, active slotted claims, the current pulse claim),
   filed under claim_key ``consolidation.rollup`` and superseding the
   previous rollup — exactly one active rollup always tells the library's
   current ledger state, the same discipline as the pulse-state claim.

The night's report is written to ``library/consolidation/<day>.md`` (the
archive) and filed as its own folio in ``library/entries/`` so it lands
on the day-books, the conversations shelf and the reading area — Operator
can read what the library did while he slept.

Scheduling (``tend``, called by the heartbeat every beat): run on the
first beat at or after the consolidation hour when no report exists for
today — one per night unless ``force``. ``LIBRARY_CONSOLIDATION=0``
disables the whole tend pass. A failed pass never kills the pulse.

The API: ``GET /api/consolidation`` (status), ``POST /api/consolidation``
(``{"force": true}`` runs now, bypassing the hour and the one-per-night
rule — the operator's hand on the scale).
"""
from __future__ import annotations

import datetime as dt
import json
import os
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import shelves as _shelves

ROLLUP_CLAIM_KEY = "consolidation.rollup"
ROLLUP_TAGS = ["consolidation", "rollup"]
REPORT_DIRNAME = "consolidation"
STATE_FILENAME = "state.json"
STALE_EXCERPT = 120


# --------------------------------------------------------------------- helpers

def _now() -> dt.datetime:
    return dt.datetime.now()


def _today() -> str:
    return _now().strftime("%Y-%m-%d")


def _root() -> Path:
    home = os.environ.get("LIBRARY_HOME")
    return Path(home) if home else Path(__file__).resolve().parent.parent


def _env_int(name: str, default: int) -> int:
    from . import settings
    return settings.env_int(name, default)


def consolidation_hour() -> int:
    """Local hour from which the nightly pass may run (default 23)."""
    return max(0, min(23, _env_int("LIBRARY_CONSOLIDATION_HOUR", 23)))


def stale_days() -> int:
    """A candidate record older than this many days is listed as stale."""
    return max(1, _env_int("LIBRARY_CONSOLIDATION_STALE_DAYS", 7))


def enabled() -> bool:
    return os.environ.get("LIBRARY_CONSOLIDATION", "1") != "0"


def report_dir(root: Optional[Path] = None) -> Path:
    return (root or _root()) / "library" / REPORT_DIRNAME


def report_path(day: str, root: Optional[Path] = None) -> Path:
    return report_dir(root) / f"{day}.md"


def state_path(root: Optional[Path] = None) -> Path:
    return report_dir(root) / STATE_FILENAME


def _load_state(root: Optional[Path] = None) -> Dict[str, Any]:
    try:
        return json.loads(state_path(root).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def _save_state(state: Dict[str, Any], root: Optional[Path] = None) -> None:
    path = state_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2,
                              default=str), encoding="utf-8")
    os.replace(tmp, path)


def _excerpt(text: str, limit: int = STALE_EXCERPT) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _weekday(day: str) -> str:
    d = dt.date.fromisoformat(day)
    return f"{d.strftime('%A, %B')} {d.day}, {d.year}"


# -------------------------------------------------------------------- ledger

def _ledger(desk, lib=None) -> Any:
    """The typed memory ledger on the Desk's lib, or None when absent.

    Same shape as the heartbeat's: ``lib.memory.ledger`` first, flat
    ``lib.ledger`` as a fallback for fakes and future facades.
    """
    if lib is None:
        lib = getattr(desk, "lib", None)
    if lib is None:
        return None
    try:
        return lib.memory.ledger
    except AttributeError:
        pass
    try:
        return lib.ledger
    except AttributeError:
        return None


def _capture_routes(desk, lib=None) -> Dict[str, Any]:
    """RD-L4: file completed folio routes into tiered memory (best effort).

    Never fatal — consolidation must not die over route capture. The
    orchestrator (L2) may also call ``route_recorder.capture_routes``
    directly at completion; the sweep is idempotent per folio either way.
    """
    if lib is None:
        lib = getattr(desk, "lib", None)
    if lib is None:
        return {"error": "no lib"}
    try:
        memory = lib.memory
    except AttributeError:
        return {"error": "no memory"}
    try:
        from library_parts import route_recorder
        return route_recorder.capture_routes(memory)
    except Exception as exc:
        return {"error": str(exc)[:200]}


def _parse_iso(value: Any) -> Optional[dt.datetime]:
    try:
        aware = dt.datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None
    return aware.replace(tzinfo=None) if aware.tzinfo else aware


def ledger_rollup(desk, lib=None) -> Dict[str, Any]:
    """Ledger totals by status + the active slotted/pulse claims."""
    ledger = _ledger(desk, lib)
    out: Dict[str, Any] = {"available": ledger is not None,
                           "by_status": {}, "slotted_active": 0,
                           "pulse_claim": "", "total": 0}
    if ledger is None:
        return out
    try:
        records = ledger.list()
    except Exception:
        return out
    for rec in records:
        status = str(rec.get("status") or "?")
        out["by_status"][status] = out["by_status"].get(status, 0) + 1
        if status == "active" and rec.get("claim_key"):
            out["slotted_active"] += 1
            if rec.get("claim_key") == "heartbeat.pulse_state":
                out["pulse_claim"] = _excerpt(rec.get("content", ""), 160)
    out["total"] = len(records)
    return out


def stale_sweep(desk, lib=None, days: Optional[int] = None) -> List[Dict[str, Any]]:
    """Candidate ledger records left unconfirmed longer than *days* days.

    Reports only — the sweep never deletes or retracts. Newest first.
    """
    ledger = _ledger(desk, lib)
    if ledger is None:
        return []
    days = stale_days() if days is None else days
    cutoff = _now() - dt.timedelta(days=days)
    out: List[Dict[str, Any]] = []
    try:
        candidates = ledger.list(status="candidate")
    except Exception:
        return []
    for rec in candidates:
        updated = _parse_iso(rec.get("updated_at") or rec.get("created_at"))
        if updated is None or updated > cutoff:
            continue
        out.append({
            "id": rec.get("id"),
            "claim_key": rec.get("claim_key") or "",
            "content": _excerpt(rec.get("content", ""), 200),
            "updated_at": rec.get("updated_at"),
            "age_days": (_now() - updated).days,
        })
    out.sort(key=lambda r: -(r["age_days"] or 0))
    return out


def _file_rollup(desk, lib, rollup: Dict[str, Any], day: str,
                 source_ref: str) -> Dict[str, Any]:
    """File the night's rollup as a superseding claim (pulse-claim pattern)."""
    ledger = _ledger(desk, lib)
    if ledger is None or not rollup.get("available"):
        return {"filed": False, "reason": "no ledger"}
    bs = rollup.get("by_status") or {}
    content = (
        f"Nightly consolidation rollup {day}: ledger — active "
        f"{bs.get('active', 0)}, candidate {bs.get('candidate', 0)}, "
        f"superseded {bs.get('superseded', 0)}, retracted "
        f"{bs.get('retracted', 0)} ({rollup.get('total', 0)} records); "
        f"{rollup.get('slotted_active', 0)} slotted claim(s) active."
        + (f" Pulse: {rollup['pulse_claim']}" if rollup.get("pulse_claim") else "")
    )
    valid_from = _now().isoformat()
    target = None
    try:
        for rec in ledger.list(status="active"):
            if rec.get("claim_key") == ROLLUP_CLAIM_KEY:
                target = rec["id"]
                break
    except Exception:
        target = None
    try:
        if target:
            rec = ledger.supersede(
                target, content, kind="project_state", source_refs=[source_ref],
                confidence=0.9, valid_from=valid_from, tags=ROLLUP_TAGS,
                claim_key=ROLLUP_CLAIM_KEY)
            return {"filed": True, "memory_id": rec["id"], "superseded": target}
        rec = ledger.propose(
            content, kind="project_state", source_refs=[source_ref],
            confidence=0.9, valid_from=valid_from, tags=ROLLUP_TAGS,
            claim_key=ROLLUP_CLAIM_KEY)
        ledger.confirm(rec["id"])
        return {"filed": True, "memory_id": rec["id"], "superseded": None}
    except Exception as exc:
        return {"filed": False, "reason": str(exc)[:200]}


# --------------------------------------------------------------------- report

def render_report(day: str, compile_result: Optional[Dict[str, Any]],
                  compile_error: str, rollup: Dict[str, Any],
                  stale: List[Dict[str, Any]], pulse: Dict[str, Any],
                  rollup_claim: Dict[str, Any]) -> str:
    out: List[str] = [f"# Nightly consolidation — {_weekday(day)}", ""]
    out.append("Compiled by `library_runtime/consolidation.py` — the library's "
               "own overnight pass, grounded in real records only.")
    out.append("")

    # -- shelves ------------------------------------------------------------
    out.append("## Shelves")
    out.append("")
    if compile_error:
        out.append(f"- Compile failed: {compile_error}")
    elif compile_result:
        counts = compile_result.get("counts") or {}
        out.append(
            f"- Day pages: {len(compile_result.get('days') or [])} · "
            f"Dossiers: {len(compile_result.get('dossiers') or [])} · "
            f"written: {len(compile_result.get('written') or [])} · "
            f"pruned: {len(compile_result.get('pruned') or [])}")
        out.append(
            f"- Records compiled: activity {counts.get('activity', 0)} · "
            f"jobs {counts.get('job', 0)} · letters {counts.get('letter', 0)} · "
            f"verifications {counts.get('verification', 0)} · "
            f"memory events {counts.get('memory', 0)} · "
            f"folios {counts.get('entry', 0)}")
        pruned = compile_result.get("pruned") or []
        if pruned:
            out.append("- Pruned stale pages: " + ", ".join(f"`{p}`" for p in pruned[:10]))
    else:
        out.append("- Not compiled.")
    out.append("")

    # -- pulse --------------------------------------------------------------
    out.append("## Pulse")
    out.append("")
    if pulse.get("beats"):
        states = " · ".join(f"{k} {v}" for k, v in sorted((pulse.get("states") or {}).items()))
        turns = (f" · pulse turned {', '.join(pulse['transitions'][-4:])}"
                 if pulse.get("transitions") else "")
        out.append(f"- {pulse['beats']} heartbeat beat(s) on {day} — {states}{turns}.")
    else:
        out.append(f"- No heartbeat beats recorded on {day}.")
    out.append("")

    # -- stale-entry sweep ---------------------------------------------------
    out.append("## Stale-entry sweep")
    out.append("")
    out.append(f"- Candidates older than {stale_days()} day(s) awaiting the "
               f"Librarian's judgment: {len(stale)}")
    for rec in stale[:10]:
        key = f" · `{rec['claim_key']}`" if rec.get("claim_key") else ""
        out.append(f"  - `{str(rec.get('id') or '?')[:16]}…`{key} — "
                   f"{_excerpt(rec.get('content') or '—', 100)} "
                   f"({rec.get('age_days', '?')}d)")
    out.append("")

    # -- ledger rollup ---------------------------------------------------------
    out.append("## Ledger rollup")
    out.append("")
    if rollup.get("available"):
        bs = rollup.get("by_status") or {}
        out.append(
            f"- {rollup.get('total', 0)} records — active {bs.get('active', 0)} · "
            f"candidate {bs.get('candidate', 0)} · superseded "
            f"{bs.get('superseded', 0)} · retracted {bs.get('retracted', 0)}")
        out.append(f"- Slotted claims active: {rollup.get('slotted_active', 0)}")
        if rollup.get("pulse_claim"):
            out.append(f"- Pulse claim: {_excerpt(rollup['pulse_claim'], 160)}")
        if rollup_claim.get("filed"):
            sup = (f" (superseded `{rollup_claim['superseded'][:8]}…`)"
                   if rollup_claim.get("superseded") else "")
            out.append(f"- Rollup claim filed: `{rollup_claim['memory_id']}`{sup}")
        else:
            out.append(f"- Rollup claim not filed: {rollup_claim.get('reason', '—')}")
    else:
        out.append("- No ledger attached to the desk.")
    out.append("")
    out.append("— the Librarian, overnight")
    return "\n".join(out).rstrip() + "\n"


def _file_folio(day: str, body: str, root: Path, lib=None) -> Optional[str]:
    """File the report as its own folio so it lands on the shelves."""
    try:
        from library_parts.folios import LibraryEntry
    except ImportError:
        return None
    entry_id = (f"entry_{dt.datetime.now().strftime('%Y%m%d_%H%M%S')}"
                f"_nightly_consolidation_{uuid.uuid4().hex[:8]}")
    try:
        entry = LibraryEntry(
            entry_id=entry_id,
            user_prompt=f"Nightly consolidation pass for {day} "
                        f"(scheduled by the heartbeat tend run).",
            session_id="consolidation",
            session_name="Nightly consolidation",
            title=f"Nightly consolidation — {day}",
        )
        entry.complete(synthesis=body, tags=["consolidation", "nightly"])
        entries_dir = None
        if lib is not None:
            try:
                entries_dir = lib.memory.entries_dir
            except AttributeError:
                entries_dir = None
        if not entries_dir:
            entries_dir = str(root / "library" / "entries")
        entry.save(entries_dir)
        return entry_id
    except Exception:
        return None


# ------------------------------------------------------------------------ run

def run(desk, lib=None, force: bool = False) -> Dict[str, Any]:
    """One nightly consolidation pass. Idempotent per day unless forced."""
    if lib is None:
        lib = getattr(desk, "lib", None)
    root = _root()
    day = _today()
    if not force:
        last = _load_state(root).get("last_run") or {}
        if last.get("day") == day:
            return {"skipped": "already-run", "day": day,
                    "report": last.get("report")}

    # Facts first — every number in the report comes from a real record.
    beat_path = None
    hb = getattr(desk, "heartbeat", None)
    if hb is not None:
        beat_path = getattr(hb, "beat_path", None)
    try:
        from . import daily_letter
        pulse = daily_letter.beat_stats(beat_path, day=day)
    except Exception:
        pulse = {"day": day, "beats": 0, "states": {}, "transitions": []}
    rollup = ledger_rollup(desk, lib)
    stale = stale_sweep(desk, lib)

    # RD-L4: route capture — every completed folio's full route lands in
    # tiered memory (idempotent per folio; the orchestrator may also call
    # route_recorder.capture_routes directly at completion — same route_id,
    # never double-filed).
    routes = _capture_routes(desk, lib)

    # RD-L3: daily/weekly digest compile from the route index — human-readable
    # markdown of every completed request route. Never fatal to the pass.
    digests: Dict[str, Any] = {"skipped": "error"}
    try:
        from library_parts import route_store
        digests = route_store.compile_digests()
    except Exception as exc:
        digests = {"error": str(exc)[:200]}

    # 1+2: shelves compiler refresh (and the dossier stitching it performs).
    compile_result, compile_error = None, ""
    try:
        compile_result = _shelves.compile_shelves(str(root))
    except Exception as exc:
        compile_error = str(exc)[:300]

    # 4: the rollup claim, superseding the previous night's — filed with the
    # report itself as its source reference.
    rel_report = f"library/{REPORT_DIRNAME}/{day}.md"
    rollup_claim = _file_rollup(desk, lib, rollup, day, rel_report)

    # Render once, then archive + folio.
    body = render_report(day, compile_result, compile_error, rollup,
                         stale, pulse, rollup_claim)
    rdir = report_dir(root)
    rdir.mkdir(parents=True, exist_ok=True)
    path = rdir / f"{day}.md"
    tmp = path.with_suffix(".md.tmp")
    tmp.write_text(body, encoding="utf-8")
    os.replace(tmp, path)
    folio_id = _file_folio(day, body, root, lib)

    summary = {
        "day": day,
        "at": _now().isoformat(),
        "report": rel_report,
        "folio": folio_id,
        "compile_error": compile_error,
        "shelves": ({
            "days": len(compile_result.get("days") or []),
            "dossiers": len(compile_result.get("dossiers") or []),
            "written": len(compile_result.get("written") or []),
            "pruned": len(compile_result.get("pruned") or []),
        } if compile_result else None),
        "stale": len(stale),
        "rollup": {"total": rollup.get("total", 0),
                   "filed": bool(rollup_claim.get("filed")),
                   "memory_id": rollup_claim.get("memory_id")},
        "pulse_beats": pulse.get("beats", 0),
        "routes": routes,
        "digests": digests,
    }
    state = _load_state(root)
    state["last_run"] = summary
    state["history"] = (state.get("history") or [])[-30:] + [summary]
    _save_state(state, root)
    return {"day": day, "report": rel_report, "folio": folio_id,
            "summary": summary}


# ------------------------------------------------------------------ tend/status

def tend(desk) -> Dict[str, Any]:
    """End-of-beat tend pass: run the nightly pass once the hour has passed.

    Never fatal — the pulse must not die over consolidation.
    """
    if not enabled():
        return {"skipped": "disabled"}
    try:
        if _now().hour >= consolidation_hour():
            return run(desk)
    except Exception as exc:
        return {"error": str(exc)[:200]}
    return {"skipped": "before-hour"}


def last_run() -> Optional[Dict[str, Any]]:
    """The most recent pass summary, from the state file."""
    return _load_state().get("last_run")


def status() -> Dict[str, Any]:
    """Cheap read for the API: the schedule + the latest pass."""
    now = _now()
    last = last_run()
    ran_today = bool(last and last.get("day") == _today())
    return {
        "enabled": enabled(),
        "hour": consolidation_hour(),
        "stale_days": stale_days(),
        "ran_today": ran_today,
        "next": (_today() if not ran_today and now.hour < consolidation_hour()
                 else (now + dt.timedelta(days=1)).strftime("%Y-%m-%d")),
        "last": last,
    }