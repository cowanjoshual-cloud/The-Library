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
from datetime import date, datetime
import logging
import os
import time

log = logging.getLogger(__name__)

# A11: Rate limit — minimum seconds between successful idle folios
_IDLE_RATE_LIMIT_S = float(os.getenv("LIBRARY_IDLE_RATE_LIMIT_S", "3600"))  # 1 hour

# Failure memory (2026-12-17): a topic that keeps failing must cool down instead
# of being re-picked every interval. agenda() used to retry the SAME topic on
# failure forever — jobs.json on 2026-12-17 held 55 idle jobs, 38 failed, and
# the same three tasks re-queued 5-7x each ("Look for a new agent memory paper"
# x7, "Review memory organization" x6). After _TOPIC_FAIL_LIMIT failures a topic
# is suppressed for _TOPIC_BACKOFF_BASE_S, doubling per further failure, capped.
_TOPIC_BACKOFF_BASE_S = float(os.getenv("LIBRARY_IDLE_TOPIC_BACKOFF_S", "7200"))
_TOPIC_BACKOFF_CAP_S = float(os.getenv("LIBRARY_IDLE_TOPIC_BACKOFF_CAP_S", "43200"))
_TOPIC_FAIL_LIMIT = max(1, int(os.getenv("LIBRARY_IDLE_TOPIC_FAIL_LIMIT", "2")))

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


def _node_epoch(node):
    """Epoch of a memory node. Nodes carry `created_at` (ISO string), never
    `timestamp` — reading `timestamp` alone returned 0 for every node and so
    silently disabled the A11 rate limit (found 2026-12-17: 113 entries filed
    in one day, ~52 of them idle initiative)."""
    ts = node.get("timestamp")
    if isinstance(ts, (int, float)):
        return float(ts)
    created = node.get("created_at")
    if isinstance(created, str) and created:
        try:
            return datetime.fromisoformat(created).timestamp()
        except ValueError:
            return 0.0
    return 0.0


def _job_epoch(job):
    for key in ("updated", "created"):
        value = job.get(key)
        if isinstance(value, (int, float)):
            return float(value)
    return 0.0


def _last_idle_folio_time(lib):
    """Return epoch of most recent idle folio node, or 0 if none."""
    try:
        nodes = lib.memory.nodes
    except AttributeError:
        return 0.0
    latest = 0.0
    for n in nodes:
        if "Idle initiative" in str(n.get("content", "")):
            latest = max(latest, _node_epoch(n))
    return latest


def _last_idle_activity(lib, previous):
    """Newest idle folio OR idle job outcome — whichever is later.

    Job outcomes are the reliable signal (the memory graph only holds folios
    that were filed), so a failed job also starts the rate-limit clock: a task
    that just failed must not be retried minutes later."""
    latest = _last_idle_folio_time(lib)
    for job in previous or []:
        latest = max(latest, _job_epoch(job))
    return latest


def _topic_index(text):
    head = str(text)[:220]
    for i, (topic_text, _concrete) in enumerate(CONCRETE_TOPICS):
        if topic_text[:40] in head:
            return i
    return None


def _topic_stats(idle_history):
    """Per-topic attempt/failure counts and last-seen epochs."""
    stats = [{"attempts": 0, "failures": 0, "last_attempt": 0.0,
              "last_failure": 0.0} for _ in CONCRETE_TOPICS]
    for job in idle_history or []:
        idx = _topic_index((job.get("payload") or {}).get("text", ""))
        if idx is None:
            continue
        stat = stats[idx]
        stat["attempts"] += 1
        stamp = _job_epoch(job)
        stat["last_attempt"] = max(stat["last_attempt"], stamp)
        if job.get("status") == "failed":
            stat["failures"] += 1
            stat["last_failure"] = max(stat["last_failure"], stamp)
    return stats


def _cooling_until(stat):
    """Epoch a failed topic stays suppressed, or 0 when it is eligible."""
    if stat["failures"] < _TOPIC_FAIL_LIMIT:
        return 0.0
    over = stat["failures"] - _TOPIC_FAIL_LIMIT + 1
    return stat["last_failure"] + min(_TOPIC_BACKOFF_CAP_S,
                                      _TOPIC_BACKOFF_BASE_S * (2 ** (over - 1)))


def agenda(lib, previous):
    """Build the next idle task, or "" when there is no real material.

    Returns "" when:
    - ledger holds only idle/consolidation noise (no real material)
    - rate limit not met (last idle folio < LIBRARY_IDLE_RATE_LIMIT_S ago)
    - no previous idle jobs to gauge quality (first run after fresh gate)

    This makes queue.select stay silent instead of manufacturing housekeeping.
    """
    # A11: Rate limit — silence if an idle folio or idle job outcome is too recent
    last_idle = _last_idle_activity(lib, previous)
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

    # Failure memory + least-recently-attempted selection. Never-attempted
    # topics lead (every topic gets tried once first); a topic that just ran,
    # or just failed, sorts last — so the same task cannot repeat back to back.
    # Topics past _TOPIC_FAIL_LIMIT failures are suppressed until they cool down.
    now = time.time()
    stats = _topic_stats(idle_history)
    eligible = [i for i, stat in enumerate(stats) if now >= _cooling_until(stat)]
    if not eligible:
        log.info("idle initiative: all topics cooling down after failures — staying silent")
        return ""
    topic_idx = min(eligible, key=lambda i: stats[i]["last_attempt"])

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