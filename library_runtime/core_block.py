"""Tier-1 core block: slot-addressable always-in-context state (<800 tokens).

Queue item 8b (Operator, 2026-12-13): a structured, always-in-context block with
``claim_key`` slots, updated in place. Soul identity + the working-state
snapshot + the compact request context (``Notebook.enter``) already fill this
lane; this module makes that lane *slot-addressable* — every piece of state
has a stable name a panel/model can point at, and the slotted ledger claims
(active, currently valid, one per ``claim_key``) ride along every turn instead
of depending on query-led recall finding them.

Rules that shape this module:
- Budget is hard. Default cap 800 tokens, estimated conservatively at
  ~3 chars/token (typical English is ~4), so the rendered block never exceeds
  the cap under either estimate. ``LIBRARY_TIER1_MAX_TOKENS`` can lower the
  cap; values above 800 are clamped to 800 — the <800-token contract is not
  negotiable. ``LIBRARY_TIER1=0`` disables the lane (empty text, brief says
  so) and every consumer falls back to the pre-Tier-1 prompt shape.
- Only *active, currently valid* claims with an explicit ``claim_key`` become
  slots. Unslotted claims and candidates stay in the recall lane — Tier-1 is
  the curated always-on subset, never an auto-promotion path (narrow capture
  is preserved; slot membership is decided by confirming a slotted claim).
- Overflow is reported, never silent: slots that do not fit are listed under
  ``omitted_slots`` (and in the rendered text) so the Librarian can see what
  the block could not hold and reach it via recall.
- Updated in place: ``refresh_core_block`` rebuilds deterministically from
  the ledger + current working state and atomically rewrites
  ``library/core_block.json``. The Soul panel refreshes it at every
  transition; the Memory panel's ``core_block`` action refreshes on demand.
- Building the block never calls a model and never fails a step: any error
  degrades to the identity/working slots only (and ultimately to an empty
  text when disabled).
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import math
import os
import threading
from typing import Any, Dict, Iterable, List, Optional

MAX_TOKENS_HARD_CAP = 800
_CHARS_PER_TOKEN = 3  # conservative estimate: guarantees the token cap holds
_IDENTITY_CHARS = 200
_CLAIM_CONTENT_CHARS = 220
_NEXT_NEED_CHARS = 160
_LAST_STEP_CHARS = 140
_LOCK = threading.Lock()


def enabled() -> bool:
    return os.environ.get("LIBRARY_TIER1", "1").strip() != "0"


def max_tokens() -> int:
    raw = os.environ.get("LIBRARY_TIER1_MAX_TOKENS", "").strip()
    try:
        value = int(raw) if raw else MAX_TOKENS_HARD_CAP
    except ValueError:
        value = MAX_TOKENS_HARD_CAP
    return max(50, min(value, MAX_TOKENS_HARD_CAP))


def estimate_tokens(text: str) -> int:
    if not text:
        return 0
    return int(math.ceil(len(text) / _CHARS_PER_TOKEN))


def _clean(value: Any, limit: int) -> str:
    text = " ".join(str(value or "").split())
    if len(text) > limit:
        text = text[: max(0, limit - 1)].rstrip() + "…"
    return text


def _parse_time(value: Any):
    try:
        from library_runtime.memory_ledger import _parse_time as _ledger_parse
        return _ledger_parse(str(value))
    except Exception:
        try:
            parsed = dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except ValueError:
            return None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt.timezone.utc)
        return parsed.astimezone(dt.timezone.utc)


def _currently_valid(record: Dict[str, Any], now) -> bool:
    start = _parse_time(record.get("valid_from")) if record.get("valid_from") else None
    end = _parse_time(record.get("valid_until")) if record.get("valid_until") else None
    if start is not None and start > now:
        return False
    if end is not None and end <= now:
        return False
    return True


def slotted_records(records: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """One currently-valid active record per claim_key, latest update wins."""
    now = dt.datetime.now(dt.timezone.utc)
    by_key: Dict[str, Dict[str, Any]] = {}
    for record in records or []:
        if not isinstance(record, dict):
            continue
        key = str(record.get("claim_key") or "").strip().casefold()
        if not key or record.get("status") != "active":
            continue
        if not _currently_valid(record, now):
            continue
        current = by_key.get(key)
        if current is None or str(record.get("updated_at", "")) > str(current.get("updated_at", "")):
            by_key[key] = record
    return [by_key[key] for key in sorted(by_key)]


def build_core_block(records: Iterable[Dict[str, Any]],
                     working_state: Optional[Dict[str, Any]] = None,
                     identity: str = "") -> Dict[str, Any]:
    """Pure builder: ledger records + working state -> budgeted slot block."""
    working_state = working_state or {}
    budget_chars = max_tokens() * _CHARS_PER_TOKEN
    header = "TIER-1 CORE BLOCK (always-in-context, slot-addressable)"

    lines: List[str] = [header]
    slots: Dict[str, Dict[str, Any]] = {}

    def _add(name: str, rendered: str, slot: Dict[str, Any]) -> bool:
        # +1 for the joining newline; never let the rendered text pass budget.
        cost = len(rendered) + 1
        used = sum(len(line) + 1 for line in lines)
        if used + cost > budget_chars:
            return False
        lines.append(rendered)
        slots[name] = slot
        return True

    identity_text = _clean(identity, _IDENTITY_CHARS)
    if identity_text:
        _add("identity", f"[identity] {identity_text}",
             {"value": identity_text, "kind": "identity"})

    working_bits = []
    location = _clean(working_state.get("location"), 60)
    phase = _clean(working_state.get("phase"), 60)
    if location:
        working_bits.append(f"location={location}")
    if phase:
        working_bits.append(f"phase={phase}")
    if working_bits:
        _add("working.location", "[working.location] " + " | ".join(working_bits),
             {"value": " | ".join(working_bits), "kind": "working"})

    next_need = _clean(working_state.get("next_need"), _NEXT_NEED_CHARS)
    if next_need:
        _add("working.next_need", f"[working.next_need] {next_need}",
             {"value": next_need, "kind": "working"})

    last_step = working_state.get("last_step")
    if isinstance(last_step, dict) and (last_step.get("panel") or last_step.get("action")):
        result = _clean(last_step.get("result"), _LAST_STEP_CHARS)
        label = f"{last_step.get('panel') or ''}:{last_step.get('action') or ''}".strip(":")
        value = f"{label} {result}".strip()
        _add("working.last_step", f"[working.last_step] {value}",
             {"value": value, "kind": "working"})

    omitted: List[str] = []
    for record in slotted_records(records):
        key = str(record["claim_key"]).strip().casefold()
        content = _clean(record.get("content"), _CLAIM_CONTENT_CHARS)
        if not content:
            continue
        claim_id = str(record.get("id") or "")
        stamp = _clean(record.get("updated_at"), 10)
        rendered = f"[slot:{key}] {content} (claim {claim_id[:8]}, {record.get('type') or 'fact'}" \
                   + (f", updated {stamp}" if stamp else "") + ")"
        slot = {
            "value": content,
            "kind": "claim",
            "claim_id": claim_id,
            "claim_key": key,
            "type": record.get("type"),
            "updated_at": record.get("updated_at"),
            "source_refs": list(record.get("source_refs") or []),
        }
        if _add(key, rendered, slot):
            continue
        omitted.append(key)

    if omitted:
        note = "[omitted: " + ", ".join(omitted) + " — recall lane]"
        used = sum(len(line) + 1 for line in lines)
        if used + len(note) + 1 <= budget_chars:
            lines.append(note)
        # If even the note does not fit, the block dict still reports it.

    text = "\n".join(lines)
    return {
        "version": 1,
        "enabled": enabled(),
        "updated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "max_tokens": max_tokens(),
        "token_estimate": estimate_tokens(text),
        "char_budget": budget_chars,
        "slots": slots,
        "slot_names": sorted(slots),
        "omitted_slots": omitted,
        "text": text if enabled() else "",
        "text_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
    }


def core_block_path(storage_dir: str = "") -> str:
    env = os.environ.get("LIBRARY_TIER1_FILE", "").strip()
    if env:
        return os.path.abspath(os.path.expanduser(env))
    if storage_dir:
        return os.path.join(os.path.abspath(storage_dir), "core_block.json")
    return os.path.expanduser("~/.local/share/the-library/core_block.json")


def refresh_core_block(storage_dir: str = "",
                       records: Iterable[Dict[str, Any]] = (),
                       working_state: Optional[Dict[str, Any]] = None,
                       identity: str = "") -> Dict[str, Any]:
    """Rebuild the block and rewrite its JSON in place (atomic)."""
    block = build_core_block(records, working_state, identity)
    if not enabled():
        return block
    path = core_block_path(storage_dir)
    payload = {k: v for k, v in block.items() if k != "text"}
    payload["text"] = block["text"]
    with _LOCK:
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            tmp = f"{path}.{os.getpid()}.tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, ensure_ascii=False, indent=2, default=str)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, path)
        except OSError:
            pass  # persisted block is a snapshot; recall must never break on it
    block["path"] = path
    return block


def load_core_block(storage_dir: str = "") -> Optional[Dict[str, Any]]:
    path = core_block_path(storage_dir)
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def status_brief(storage_dir: str = "") -> Dict[str, Any]:
    path = core_block_path(storage_dir)
    brief: Dict[str, Any] = {
        "tier1_core_block": enabled(),
        "tier1_max_tokens": max_tokens(),
        "tier1_core_block_file": path,
    }
    persisted = load_core_block(storage_dir)
    if persisted:
        brief.update({
            "tier1_tokens": persisted.get("token_estimate"),
            "tier1_slots": persisted.get("slot_names") or sorted((persisted.get("slots") or {}).keys()),
            "tier1_omitted_slots": persisted.get("omitted_slots") or [],
            "tier1_updated_at": persisted.get("updated_at"),
        })
    else:
        brief.update({"tier1_tokens": None, "tier1_slots": [], "tier1_omitted_slots": []})
    return brief
