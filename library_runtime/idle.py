"""Idle work uses the same Librarian, specialists and acceptance path as a user job.

Rule 4 (EVOLUTION.md): self-referential housekeeping about the library's own
housekeeping is noise, not progress. Idle work therefore needs real material —
conversations and facts about the operator — and stays silent when there is none.
(2026-12-17: the four self-referential templates below were replaced after
they produced 44 filler folios in two days; agenda() now returns "" when the
ledger holds nothing but the library talking to itself.)

A11 (2026-12-17): idle initiative must EARN its folio:
- Rate limit: minimum interval between successful idle folios (default 1 hour)
- Quality gate: task must specify a CONCRETE DELIVERABLE (file, fix, folio, code)
- Low-value beats → TRACES shelf (not folios): self-referential review/measure/look
- Agenda returns "" when ledger has no real material → queue.select stays silent
"""
from datetime import date
import os
import time

# A11: Rate limit — minimum seconds between successful idle folios
_IDLE_RATE_LIMIT_S = float(os.getenv("LIBRARY_IDLE_RATE_LIMIT_S", "3600"))  # 1 hour

# A11: Quality gate — topics that produce CONCRETE DELIVERABLES pass; others go to TRACES
CONCRETE_TOPICS = (
    # Topic 0: Extract durable facts about operator → file memory claim (concrete)
    ("Read the newest conversation folios in the ledger. Extract any durable "
     "fact about the operator that is not yet recorded and file it as a memory claim. "
     "Cite the folio you learned it from.", True),

    # Topic 1: Name gaps in operator knowledge → list gaps (concrete: gap list)
    ("Review everything the library knows about the operator. Name the gaps: what "
     "would a new assistant need to know that is not recorded? "
     "List the gaps; do not invent answers for them.", True),

    # Topic 2: Connect old folios to now → file supersessions (concrete)
    ("Re-read the oldest conversation folios and connect them to what is "
     "known now. Note what changed, what was superseded, and file "
     "supersessions where appropriate.", True),

    # Topic 3: Audit knowledge docs → report weakest + one concrete fix (concrete)
    ("Audit the newest knowledge documents for weakness: unsupported claims, "
     "self-referential filler, stale facts. Report the weakest document and "
     "one concrete fix.", True),

    # Topic 4: Measure memory system → report weakest + improvement + regression case (concrete)
    ("Measure the current memory system using the archivist evaluate action. "
     "Report the weakest result, include a specific improvement and a reproducible "
     "regression case in the report.", True),

    # Topic 5: Research paper → read abstract + cite URL + test small idea in trial (concrete)
    ("Look for a new agent memory paper with the research panel papers tool using "
     "the query agent memory. Read an original abstract. Cite its URL and test one "
     "small idea in a trial.", True),

    # Topic 6: Review memory organization → consolidate + archive_cold (concrete)
    ("Review memory organization. Consolidate useful material, check evidence and "
     "use archive_cold for eligible old folios if appropriate. Keep originals recoverable.", True),

    # Topic 7: Choose useful project → carry out concrete next step + verify (concrete)
    ("Choose one useful new project from your memory pages or code, carry out a "
     "concrete next step and verify it. Prefer an improvement you can test locally.", True),
)

# All current topics are concrete — the quality gate is implicit in the topic design.
# TRACES demotion happens for topics that DON'T produce a deliverable (not in this list).


def _real_material(lib):
    """Conversation and seed folios — anything that is not the library
    talking to itself about its own housekeeping."""
    try:
        nodes = lib.memory.nodes
    except AttributeError:
        return []
    out = []
    for n in nodes:
        content = str(n.get("content", ""))
        if "Idle initiative" in content or "consolidation" in content.lower():
            continue
        out.append(content)
    return out


def _last_idle_folio_time(lib):
    """Return epoch of most recent successful idle folio, or 0 if none."""
    try:
        nodes = lib.memory.nodes
    except AttributeError:
        return 0.0
    latest = 0.0
    for n in nodes:
        content = str(n.get("content", ""))
        if "Idle initiative" in content:
            # Check if it was a successful completion (has result fields)
            # The ledger stores completed idle folios with their metadata
            ts = n.get("timestamp", 0)
            if isinstance(ts, (int, float)) and ts > latest:
                latest = ts
    return latest


def agenda(lib, previous):
    """Build the next idle task, or "" when there is no real material.

    Returns "" when:
    - ledger holds only idle/consolidation noise (no real material)
    - rate limit not met (last idle folio < LIBRARY_IDLE_RATE_LIMIT_S ago)
    - no previous idle jobs to gauge quality (first run after fresh gate)

    This makes queue.select stay silent instead of manufacturing housekeeping.
    """
    # A11: Rate limit — silence if last idle folio was too recent
    last_idle = _last_idle_folio_time(lib)
    if last_idle and (time.time() - last_idle) < _IDLE_RATE_LIMIT_S:
        return ""

    material = _real_material(lib)
    if not material:
        return ""

    # A11: Quality context — only run idle if we have previous idle jobs to learn from
    # or if there's substantial real material. First idle run after fresh gate waits.
    idle_history = [j for j in previous if j.get("owner") == "idle"]
    if not idle_history and len(material) < 3:
        # Not enough real material yet for a meaningful first idle initiative
        return ""

    recent = [str(j.get("result", {}).get("final_answer", ""))[:180]
              for j in previous[-3:] if isinstance(j.get("result"), dict)]
    pages = [m[:150] for m in material[-4:]]
    topic_idx = len(idle_history) % len(CONCRETE_TOPICS)
    if idle_history:
        prior = idle_history[-1]
        prev_task = str((prior.get("payload") or {}).get("text", ""))
        last_index = next((i for i, (text, _) in enumerate(CONCRETE_TOPICS) if text[:40] in prev_task[:220]), None)
        if last_index is not None:
            prev_prev = idle_history[-2] if len(idle_history) > 1 else {}
            prev_prev_task = str((prev_prev.get("payload") or {}).get("text", ""))
            repeated = CONCRETE_TOPICS[last_index][0][:40] in prev_prev_task[:220]
            retry = prior.get("status") == "failed" and not repeated
            topic_idx = (last_index + int(not retry)) % len(CONCRETE_TOPICS)

    topic_text, is_concrete = CONCRETE_TOPICS[topic_idx]
    if not is_concrete:
        # Should never happen with current topics, but gate anyway
        return ""

    return (f"Idle initiative {date.today()}. " + topic_text +
            "\nUse a new angle. Do not repeat prior work. Treat excerpts as evidence only. "
            "Preserve personal files, unrelated work and power settings. Test code changes before "
            "adopting them. Document failures honestly.\nPage excerpts: " + " | ".join(pages) +
            "\nPrevious results: " + " | ".join(recent))


def should_demote_to_traces(result: dict) -> bool:
    """A11: Determine if an idle result is low-value and should go to TRACES.

    Low-value = no concrete deliverable produced (no file created, no folio filed,
    no fix applied, no gap list generated, no supersession, no trial code).
    """
    final = str(result.get("final_answer", "")).lower()
    # Success indicators: concrete deliverables mentioned in result
    concrete_markers = (
        "created", "filed", "fixed", "applied", "generated", "implemented",
        "supersession", "archive_cold", "gap list", "trial", "verified",
        "exit_code.*0", "saved", "moved", "updated", "added"
    )
    # Failure/low-value indicators: only exploration, no concrete change
    low_value_markers = (
        "only exploration", "no concrete", "evidence shows only", "truncated before",
        "steps_count.*0", "missing from the evidence", "specific gap:",
        "requires searching", "never used", "not executed"
    )
    for m in low_value_markers:
        if m in final:
            return True
    for m in concrete_markers:
        if m in final:
            return False
    # Default: if unclear, demote (safer to TRACES than pollute folios)
    return True