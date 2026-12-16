"""Sleep-time consolidation — a Librarian *option*, never an automatic rule.

Diffs completed session folios against the active claim_key slots in the
typed memory ledger. Where a newer folio establishes a new port, path, or
rule that differs from the value an active slotted claim carries (the stale
signal), this pass PROPOSES that claim's supersession as a *candidate*
record linked to the folio — narrow capture preserved: nothing is promoted,
superseded, or retracted here. The Librarian reviews candidates and either
discards them (retract) or confirms the supersession via
``MemoryLedger.confirm_supersede`` / the memory panel's
``memory_confirm_supersede`` action.

The diff is deterministic (no model call): assertions are sentences/lines
carrying an explicit port (``:8888`` / ``port 8888``), a filesystem path, or
a rule marker (must/never/always/defaults to/is now/changed to/...), they must
share topic tokens with the claim (its content, tags, or claim_key segments),
the folio must be newer than the claim's last update, and the asserted
port/path values must actually differ from the claim's. Identical values are
not stale evidence. This never infers claims from ordinary turns beyond
quoting the folio sentence that carries the new value, with the folio as its
only source reference.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional

_STOP = {
    "the", "and", "for", "with", "now", "uses", "use", "using", "used", "via",
    "http", "https", "this", "that", "from", "into", "are", "was", "were",
    "has", "have", "had", "not", "but", "all", "can", "its", "it", "on", "in",
    "of", "to", "a", "an", "is", "be", "by", "or",
}
_PORT_RE = re.compile(r"(?::(\d{2,5})(?!\d)|\bport\s+(\d{2,5})\b)", re.IGNORECASE)
_PATH_RE = re.compile(r"(?:~?/(?:[\w.\-]+/)+[\w.\-]+|[A-Za-z]:\\(?:[\w.\-]+\\)+[\w.\-]+)")
_RULE_RE = re.compile(
    r"\b(must|never|always|defaults?\s+to|is\s+now|changed\s+to|no\s+longer|now\s+runs)\b",
    re.IGNORECASE,
)


def _parse_dt(value: Any) -> Optional[datetime]:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).strip().replace(" ", "T", 1).replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _tokens(text: str) -> set:
    return {
        token for token in re.findall(r"[a-z0-9_]{3,}", (text or "").casefold())
        if token not in _STOP
    }


def _claim_key_tokens(claim_key: str) -> set:
    return {part for part in re.split(r"[^a-z0-9]+", (claim_key or "").casefold()) if len(part) >= 3}


def _ports(text: str) -> set:
    return {m.group(1) or m.group(2) for m in _PORT_RE.finditer(text or "")}


def _paths(text: str) -> set:
    return {m.group(0).casefold() for m in _PATH_RE.finditer(text or "")}


def _assertions(text: str) -> List[str]:
    parts = re.split(r"(?<=[.!?])\s+|\n+", text or "")
    out: List[str] = []
    for part in parts:
        sentence = " ".join(part.strip().strip("-*> ").split())
        if 25 <= len(sentence) <= 400:
            out.append(sentence)
    return out


def _folio_id(folio: Dict[str, Any]) -> str:
    raw = str(folio.get("entry_id") or folio.get("id") or "").strip()
    return raw if raw.startswith("folio:") else f"folio:{raw}"


def _folio_text(folio: Dict[str, Any]) -> str:
    return str(
        folio.get("content") or folio.get("text")
        or ((folio.get("synthesis") or "") + " " + (folio.get("user_prompt") or ""))
    )


def run_sleep_consolidation(ledger, folios: Iterable[Dict[str, Any]],
                            dry_run: bool = False, limit: int = 20,
                            since: Any = None) -> Dict[str, Any]:
    """Propose (never promote) supersessions for stale claim_key slots.

    ``folios`` are completed-folio dicts with entry_id/id, content/text (or
    synthesis+user_prompt), and created_at/completed_at. Returns a report
    whose ``proposals`` name the candidate (unless dry_run), the claim it
    supersedes, and the folio evidence sentence.
    """
    folio_list = [f for f in (folios or []) if _folio_text(f).strip()]
    since_dt = _parse_dt(since)
    active_slotted = [r for r in ledger.list(status="active") if r.get("claim_key")]
    existing = {
        (r["content"].casefold(), r.get("claim_key"))
        for r in ledger.list(status="candidate")
    }

    def folio_time(folio: Dict[str, Any]) -> Optional[datetime]:
        return _parse_dt(folio.get("created_at") or folio.get("completed_at") or folio.get("timestamp"))

    folio_list.sort(key=lambda f: folio_time(f) or datetime.min.replace(tzinfo=timezone.utc), reverse=True)

    proposals: List[Dict[str, Any]] = []
    for claim in active_slotted:
        if len(proposals) >= max(0, int(limit)):
            break
        claim_time = _parse_dt(claim.get("updated_at") or claim.get("confirmed_at") or claim.get("created_at"))
        topic = (
            _tokens(claim.get("content", ""))
            | _tokens(" ".join(claim.get("tags") or []))
            | _claim_key_tokens(claim.get("claim_key", ""))
        )
        claim_ports, claim_paths = _ports(claim["content"]), _paths(claim["content"])
        best = None  # (score, folio, assertion, kind, ftime)
        for folio in folio_list:
            ftime = folio_time(folio)
            if since_dt and ftime and ftime < since_dt:
                continue
            if claim_time and ftime and ftime <= claim_time:
                continue  # not newer evidence than the claim's last update
            for assertion in _assertions(_folio_text(folio)):
                ports, paths = _ports(assertion), _paths(assertion)
                rule = bool(_RULE_RE.search(assertion))
                if not ports and not paths and not rule:
                    continue
                if ports or paths:
                    if not ((ports - claim_ports) or (paths - claim_paths)):
                        continue  # same values — corroboration, not staleness
                    kind = "port" if ports - claim_ports else "path"
                else:
                    if assertion.casefold() in claim["content"].casefold():
                        continue
                    kind = "rule"
                overlap = len(_tokens(assertion) & topic)
                if overlap < 2:
                    continue
                if (assertion.casefold(), claim.get("claim_key")) in existing:
                    continue
                if best is None or overlap > best[0]:
                    best = (overlap, folio, assertion, kind, ftime)
        if not best:
            continue
        _, folio, assertion, kind, ftime = best
        proposal: Dict[str, Any] = {
            "supersedes": claim["id"],
            "claim_key": claim.get("claim_key"),
            "stale_content": claim["content"],
            "assertion": assertion,
            "folio_id": _folio_id(folio),
            "reason": (
                f"Newer folio establishes a different {kind} value than active "
                f"claim_key '{claim.get('claim_key')}' carries."
            ),
            "dry_run": bool(dry_run),
        }
        if not dry_run:
            record = ledger.propose(
                assertion,
                kind=claim["type"],
                source_refs=[_folio_id(folio)],
                confidence=0.65,
                valid_from=ftime.isoformat() if ftime else None,
                tags=list(dict.fromkeys([*(claim.get("tags") or []), "sleep-consolidation"])),
                claim_key=claim.get("claim_key"),
                supersedes=claim["id"],
            )
            proposal["candidate_id"] = record["id"]
            proposal["candidate_status"] = record["status"]
        proposals.append(proposal)

    return {
        "status": "success",
        "dry_run": bool(dry_run),
        "active_slotted_claims": len(active_slotted),
        "folios_scanned": len(folio_list),
        "proposed": len(proposals),
        "proposals": proposals,
    }
