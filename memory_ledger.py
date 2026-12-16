"""Evidence-backed, append-only long-term memory records.

The folio archive remains the source record. This ledger stores curated,
typed claims as reversible events with links back to those source records.
"""
from __future__ import annotations

import copy
import datetime as dt
import json
import os
import re
import threading
import uuid
from typing import Any, Dict, Iterable, List, Optional

_MEMORY_TYPES = {"fact", "preference", "project_state", "decision", "goal", "procedure"}


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat()



def _parse_time(value: str) -> dt.datetime:
    parsed = dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    return parsed.astimezone(dt.timezone.utc)


def _tokens(text: str) -> List[str]:
    return list(dict.fromkeys(re.findall(r"[\w]{2,}", (text or "").casefold())))


def _validity_intervals_overlap(left: Dict[str, Any], right: Dict[str, Any]) -> bool:
    """Return whether two claim validity intervals overlap in UTC."""
    earliest = dt.datetime.min.replace(tzinfo=dt.timezone.utc)
    latest = dt.datetime.max.replace(tzinfo=dt.timezone.utc)
    left_start = _parse_time(left["valid_from"]) if left.get("valid_from") else earliest
    right_start = _parse_time(right["valid_from"]) if right.get("valid_from") else earliest
    left_end = _parse_time(left["valid_until"]) if left.get("valid_until") else latest
    right_end = _parse_time(right["valid_until"]) if right.get("valid_until") else latest
    return max(left_start, right_start) < min(left_end, right_end)


class MemoryLedger:
    """Curated memories with provenance and explicit, auditable lifecycles.

    Events are appended to JSONL; records are a rebuildable projection. No
    operation deletes history. Retraction and supersession affect retrieval,
    while the original event and its evidence links remain inspectable.
    """

    def __init__(self, path: str):
        self.path = os.path.abspath(path)
        self._lock = threading.RLock()
        self._events: List[Dict[str, Any]] = []
        self._records: Dict[str, Dict[str, Any]] = {}
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        self._load()

    def _load(self) -> None:
        if not os.path.isfile(self.path):
            return
        with open(self.path, "r", encoding="utf-8") as fh:
            for line_no, line in enumerate(fh, 1):
                if not line.strip():
                    continue
                try:
                    event = json.loads(line)
                    self._apply(event)
                    self._events.append(event)
                except (json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
                    raise ValueError(f"Invalid memory ledger event at {self.path}:{line_no}: {exc}") from exc

    def _append(self, event: Dict[str, Any]) -> Dict[str, Any]:
        event = {"event_id": uuid.uuid4().hex, "at": _now(), **event}
        with self._lock:
            with open(self.path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(event, ensure_ascii=False, sort_keys=True, default=str) + "\n")
                fh.flush()
                os.fsync(fh.fileno())
            self._apply(event)
            self._events.append(event)
            return copy.deepcopy(self._records.get(event.get("memory_id") or event.get("record", {}).get("id", ""), {}))

    def _apply(self, event: Dict[str, Any]) -> None:
        op = event["op"]
        if op == "propose":
            record = dict(event["record"])
            record.update(status="candidate", created_at=event["at"], updated_at=event["at"])
            self._records[record["id"]] = record
        elif op == "confirm":
            record = self._records[event["memory_id"]]
            record.update(status="active", confirmed_at=event["at"], updated_at=event["at"])
            for field in ("needs_review_by", "needs_review_reason", "needs_review_at"):
                record.pop(field, None)
        elif op == "supersede":
            old = self._records[event["memory_id"]]
            replacement = event["replacement"]
            effective_at = _parse_time(replacement.get("valid_from") or event["at"])
            old_until = old.get("valid_until")
            if not old_until or effective_at < _parse_time(old_until):
                old_until = effective_at.isoformat()
            old.update(status="superseded", superseded_by=replacement["id"],
                       superseded_at=event["at"], valid_until=old_until, updated_at=event["at"])
            replacement = dict(event["replacement"])
            replacement.update(status="active", created_at=event["at"], confirmed_at=event["at"], updated_at=event["at"])
            self._records[replacement["id"]] = replacement
            self._invalidate_dependents(event, event["memory_id"])
        elif op == "retract":
            record = self._records[event["memory_id"]]
            record.update(status="retracted", retraction_reason=event.get("reason", ""), updated_at=event["at"])
            self._invalidate_dependents(event, event["memory_id"])
        elif op == "feedback":
            record = self._records[event["memory_id"]]
            utility = record.setdefault("utility", {"helpful": 0, "unhelpful": 0, "count": 0, "score": 0.5})
            key = "helpful" if event["helpful"] else "unhelpful"
            utility[key] += 1
            utility["count"] += 1
            # Beta(1,1) smoothing prevents one early rating from dominating.
            utility["score"] = round((utility["helpful"] + 1) / (utility["count"] + 2), 4)
            utility["last_feedback_at"] = event["at"]
            record.setdefault("feedback_events", []).append({
                "at": event["at"], "helpful": event["helpful"],
                "source_ref": event["source_ref"], "note": event.get("note", ""),
            })
            record["updated_at"] = event["at"]
        else:
            raise ValueError(f"Unknown memory event operation: {op}")

    def _dependent_ids(self, memory_id: str) -> List[str]:
        """Return direct and transitive dependents in source-before-derived order."""
        affected: List[str] = []
        seen = {memory_id}
        frontier = [memory_id]
        while frontier:
            source_id = frontier.pop(0)
            for record_id, record in self._records.items():
                if (record_id not in seen and record.get("status") in ("active", "needs_review")
                        and source_id in record.get("depends_on", [])):
                    seen.add(record_id)
                    affected.append(record_id)
                    frontier.append(record_id)
        return affected

    def _invalidate_dependents(self, event: Dict[str, Any], source_id: str) -> None:
        for dependent_id in event.get("invalidated_dependents", []):
            record = self._records.get(dependent_id)
            if not record:
                continue
            causes = [dependency_id for dependency_id in record.get("depends_on", [])
                      if dependency_id == source_id
                      or self._records.get(dependency_id, {}).get("status") == "needs_review"]
            if not causes:
                continue
            causes = list(dict.fromkeys(record.get("needs_review_by", []) + causes))
            record.update(
                status="needs_review",
                needs_review_by=causes,
                needs_review_reason="A source claim this memory depends on changed or was retracted.",
                needs_review_at=event["at"],
                updated_at=event["at"],
            )

    def _validate_dependencies(self, dependency_ids: Iterable[str]) -> List[str]:
        if isinstance(dependency_ids, str):
            dependency_ids = [dependency_ids]
        dependencies = list(dict.fromkeys(str(item).strip() for item in (dependency_ids or []) if str(item).strip()))
        for dependency_id in dependencies:
            dependency = self._records.get(dependency_id)
            if not dependency:
                raise ValueError(f"Unknown memory dependency: {dependency_id}")
            if dependency.get("status") not in ("active", "candidate"):
                raise ValueError(f"Memory dependency {dependency_id} is {dependency.get('status')} and cannot support a new claim.")
        return dependencies

    @staticmethod
    def _new_record(content: str, kind: str, source_refs: Iterable[str], confidence: float,
                    valid_from: Optional[str], valid_until: Optional[str], tags: Iterable[str],
                    claim_key: Optional[str] = None, depends_on: Optional[Iterable[str]] = None,
                    supersedes: Optional[str] = None) -> Dict[str, Any]:
        content = str(content or "").strip()
        kind = str(kind or "fact").strip().lower()
        refs = list(dict.fromkeys(str(ref).strip() for ref in (source_refs or []) if str(ref).strip()))
        if not content:
            raise ValueError("Memory content must not be empty.")
        if kind not in _MEMORY_TYPES:
            raise ValueError(f"Memory type must be one of: {', '.join(sorted(_MEMORY_TYPES))}.")
        if not refs:
            raise ValueError("At least one source reference is required for an evidence-backed memory.")
        confidence = float(confidence)
        if not 0.0 <= confidence <= 1.0:
            raise ValueError("Confidence must be between 0 and 1.")
        for label, value in (("valid_from", valid_from), ("valid_until", valid_until)):
            if value:
                try:
                    _parse_time(value)
                except (TypeError, ValueError) as exc:
                    raise ValueError(f"{label} must be an ISO-8601 timestamp or date.") from exc
        if valid_from and valid_until and _parse_time(valid_until) <= _parse_time(valid_from):
            raise ValueError("valid_until must be later than valid_from.")
        record = {
            "id": uuid.uuid4().hex,
            "content": content,
            "type": kind,
            "source_refs": refs,
            "confidence": confidence,
            "valid_from": valid_from,
            "valid_until": valid_until,
            "tags": list(dict.fromkeys(str(tag).strip() for tag in (tags or []) if str(tag).strip())),
            # Optional manually assigned slot; only claims explicitly sharing
            # this key are treated as conflicts.
            "claim_key": str(claim_key).strip().casefold() if claim_key else None,
            "depends_on": list(dict.fromkeys(str(item).strip() for item in (depends_on or []) if str(item).strip())),
        }
        if supersedes:
            # A candidate proposing to replace an existing claim (sleep-time
            # consolidation). Stored on the record so replay preserves it;
            # the target stays untouched until confirm_supersede.
            record["supersedes"] = str(supersedes)
        return record

    def propose(self, content: str, kind: str = "fact", source_refs: Optional[Iterable[str]] = None,
                confidence: float = 0.5, valid_from: Optional[str] = None,
                valid_until: Optional[str] = None, tags: Optional[Iterable[str]] = None,
                claim_key: Optional[str] = None, depends_on: Optional[Iterable[str]] = None,
                supersedes: Optional[str] = None) -> Dict[str, Any]:
        with self._lock:
            dependencies = self._validate_dependencies(depends_on or [])
            if supersedes:
                target = self._records.get(str(supersedes))
                if not target:
                    raise KeyError(f"Unknown memory id: {supersedes}")
                if target["status"] not in ("active", "needs_review"):
                    raise ValueError(
                        f"Cannot propose superseding a {target['status']} memory; "
                        "the target must be active or needs_review."
                    )
            record = self._new_record(content, kind, source_refs or [], confidence, valid_from,
                                      valid_until, tags or [], claim_key, dependencies,
                                      supersedes=str(supersedes) if supersedes else None)
            self._append({"op": "propose", "record": record})
        return self.get(record["id"])

    def confirm(self, memory_id: str) -> Dict[str, Any]:
        with self._lock:
            record = self._records.get(memory_id)
            if not record:
                raise KeyError(f"Unknown memory id: {memory_id}")
            if record["status"] == "active":
                return copy.deepcopy(record)
            if record["status"] not in ("candidate", "needs_review"):
                raise ValueError(f"Cannot confirm a {record['status']} memory.")
            dependency_blockers = [dependency_id for dependency_id in record.get("depends_on", [])
                                   if self._records.get(dependency_id, {}).get("status") != "active"]
            if dependency_blockers:
                raise ValueError("Cannot confirm this memory until its dependencies are active: "
                                 + ", ".join(dependency_blockers))
            claim_key = record.get("claim_key")
            if claim_key and any(
                other_id != memory_id and other.get("status") == "active"
                and other.get("claim_key") == claim_key
                and _validity_intervals_overlap(record, other)
                for other_id, other in self._records.items()
            ):
                raise ValueError(
                    f"Another active memory uses claim_key '{claim_key}'. "
                    "Review it and supersede it, or choose a different claim_key."
                )
            self._append({"op": "confirm", "memory_id": memory_id})
            return self.get(memory_id)

    def confirm_supersede(self, candidate_id: str) -> Dict[str, Any]:
        """Confirm a supersession *candidate* (sleep-time consolidation).

        The Librarian's explicit approval step: applies the proposed
        supersession to its target with the candidate's content/evidence,
        then retracts the candidate as consumed. Until this is called the
        target claim stays active and untouched. Returns the replacement.
        """
        with self._lock:
            candidate = self._records.get(candidate_id)
            if not candidate:
                raise KeyError(f"Unknown memory id: {candidate_id}")
            if candidate["status"] != "candidate":
                raise ValueError(
                    f"Cannot confirm supersession of a {candidate['status']} memory; "
                    "only a candidate proposing a supersession can be confirmed this way."
                )
            target_id = candidate.get("supersedes")
            if not target_id:
                raise ValueError(
                    "This candidate does not propose a supersession "
                    "(no supersedes target); use confirm or memory_supersede instead."
                )
            target = self._records.get(target_id)
            if not target or target["status"] not in ("active", "needs_review"):
                raise ValueError(
                    f"Supersession target {target_id} is no longer active or "
                    "needs_review; review the candidate instead of confirming it."
                )
            replacement = self.supersede(
                target_id, candidate["content"], kind=candidate["type"],
                source_refs=candidate["source_refs"], confidence=candidate["confidence"],
                valid_from=candidate.get("valid_from"), valid_until=candidate.get("valid_until"),
                tags=candidate.get("tags"), claim_key=candidate.get("claim_key"),
                depends_on=candidate.get("depends_on"),
            )
            self.retract(candidate_id, f"Confirmed as supersession of {target_id} by {replacement['id']}.")
            return replacement

    def supersede(self, memory_id: str, content: str, kind: Optional[str] = None,
                  source_refs: Optional[Iterable[str]] = None, confidence: float = 0.8,
                  valid_from: Optional[str] = None, valid_until: Optional[str] = None,
                  tags: Optional[Iterable[str]] = None, claim_key: Optional[str] = None,
                  depends_on: Optional[Iterable[str]] = None) -> Dict[str, Any]:
        with self._lock:
            old = self._records.get(memory_id)
            if not old:
                raise KeyError(f"Unknown memory id: {memory_id}")
            if old["status"] not in ("active", "needs_review"):
                raise ValueError("Only an active or needs-review memory can be superseded.")
            dependencies = self._validate_dependencies(
                old.get("depends_on", []) if depends_on is None else depends_on
            )
            invalidated_dependents = self._dependent_ids(memory_id)
            if set(dependencies).intersection(invalidated_dependents):
                raise ValueError("A replacement cannot depend on a claim that this update will invalidate.")
            replacement = self._new_record(content, kind or old["type"], source_refs or old["source_refs"],
                                           confidence, valid_from, valid_until, tags or old["tags"],
                                           claim_key or old.get("claim_key"), dependencies)
            replacement["supersedes"] = memory_id
            event = {"op": "supersede", "memory_id": memory_id, "replacement": replacement,
                     "invalidated_dependents": invalidated_dependents}
            self._append(event)
            return self.get(replacement["id"])

    def retract(self, memory_id: str, reason: str = "") -> Dict[str, Any]:
        with self._lock:
            record = self._records.get(memory_id)
            if not record:
                raise KeyError(f"Unknown memory id: {memory_id}")
            if record["status"] not in ("candidate", "active", "needs_review"):
                raise ValueError(f"Cannot retract a {record['status']} memory.")
            event = {"op": "retract", "memory_id": memory_id, "reason": str(reason)[:1000],
                     "invalidated_dependents": self._dependent_ids(memory_id)}
            self._append(event)
            return self.get(memory_id)

    def record_feedback(self, memory_id: str, helpful: bool, source_ref: str, note: str = "") -> Dict[str, Any]:
        if not isinstance(helpful, bool):
            raise ValueError("Feedback must be explicitly helpful or unhelpful.")
        source_ref = str(source_ref or "").strip()
        if not source_ref:
            raise ValueError("Feedback must link to the task or folio that used this memory.")
        with self._lock:
            record = self._records.get(memory_id)
            if not record:
                raise KeyError(f"Unknown memory id: {memory_id}")
            if record["status"] != "active":
                raise ValueError("Feedback can only be recorded for an active memory.")
            self._append({"op": "feedback", "memory_id": memory_id, "helpful": helpful,
                          "source_ref": source_ref, "note": str(note or "")[:1000]})
            return self.get(memory_id)

    def get(self, memory_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            record = self._records.get(memory_id)
            return copy.deepcopy(record) if record else None

    def list(self, status: Optional[str] = None, kind: Optional[str] = None) -> List[Dict[str, Any]]:
        with self._lock:
            records = copy.deepcopy([record for record in self._records.values()
                                     if (status is None or record["status"] == status)
                                     and (kind is None or record["type"] == kind)])
        return sorted(records, key=lambda item: (item.get("updated_at", ""), item["id"]), reverse=True)

    def search(self, query: str, top_k: int = 5, include_candidates: bool = False,
               as_of: Optional[str] = None, embed_fn=None) -> List[Dict[str, Any]]:
        # Hybrid rerank (item 8b): lexical guards above decide the candidate
        # pool; dense embeddings only rerank inside it (lexical-weighted RRF).
        # embed_fn is injectable for tests; None resolves the env singleton,
        # which degrades to the plain lexical order when no endpoint answers.
        query_tokens = _tokens(query)
        if not query_tokens:
            return []
        allowed = {"active", "candidate"} if include_candidates else {"active"}
        point = _parse_time(as_of or _now())
        results = []
        with self._lock:
            records = copy.deepcopy(list(self._records.values()))
        for record in records:
            historical = bool(as_of and record["status"] == "superseded")
            if record["status"] not in allowed and not historical:
                continue
            if record.get("valid_from") and _parse_time(record["valid_from"]) > point:
                continue
            if record.get("valid_until") and _parse_time(record["valid_until"]) <= point:
                continue
            text = " ".join([record["content"], record["type"], *record.get("tags", [])])
            haystack = set(_tokens(text))
            query_numbers = {token for token in query_tokens if any(char.isdigit() for char in token)}
            if as_of:
                # An explicit as_of parameter already supplies the temporal
                # constraint; a year mentioned in the question is not a value
                # that must also occur in the claim text.
                query_numbers = {token for token in query_numbers
                                 if not re.fullmatch(r"(?:19|20|21)\d{2}", token)}
            record_numbers = {token for token in haystack if any(char.isdigit() for char in token)}
            if query_numbers and not query_numbers.intersection(record_numbers):
                continue
            overlap = sum(1 for token in query_tokens if token in haystack)
            if not overlap:
                continue
            phrase_bonus = 0.25 if query.casefold().strip() in record["content"].casefold() else 0.0
            utility_score = record.get("utility", {}).get("score", 0.5)
            confidence_signal = (record.get("confidence", 0.5) - 0.5) * 0.1
            utility_signal = (utility_score - 0.5) * 0.1
            record["recall_score"] = round((overlap / len(query_tokens)) + phrase_bonus
                                            + confidence_signal + utility_signal, 4)
            if record.get("claim_key") and record.get("status") == "active":
                record["conflicts_with"] = sorted(
                    other["id"] for other in records
                    if other["id"] != record["id"]
                    and other.get("status") == "active"
                    and other.get("claim_key") == record["claim_key"]
                    and _validity_intervals_overlap(record, other)
                )
            results.append(record)
        results.sort(key=lambda item: (item["recall_score"], item.get("confidence", 0.0), item.get("updated_at", "")), reverse=True)
        limit = max(0, min(int(top_k), 100))
        pool = results[:max(limit, min(limit * 4, 100))]
        if len(pool) > 1:
            from library_runtime.hybrid_retrieval import rerank_hybrid
            texts = [" ".join([r["content"], r["type"], *r.get("tags", []),
                               r.get("claim_key") or ""]) for r in pool]
            # Contextual headers (item 8b): embed anchor+text, not raw text.
            from library_runtime.contextual_headers import embed_texts_with_headers, headers_for, store_for
            _hdrs = headers_for(pool, texts, "claim",
                                store=store_for(os.path.dirname(self.path)),
                                generate_fn=getattr(self, "_contextual_header_fn", None))
            texts = embed_texts_with_headers(texts, _hdrs)
            pool = rerank_hybrid(query, pool, texts, embed_fn=embed_fn)
        return pool[:limit]

    @property
    def event_count(self) -> int:
        return len(self._events)
