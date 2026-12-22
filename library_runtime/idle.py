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
import glob
import json
import logging
import os
import re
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

    # F9 (Operator, 2026-12-18): the librarian is not supposed to have rules. No
    # fixed topic rotation — she gets the library's real weak spots and Operator's
    # recent concerns and chooses what to genuinely improve. The floor is a
    # Operator Brief she can leave on disk; outcome-based backoff (in the queue)
    # keeps a nothing-useful run from spinning.
    material = _real_material(lib)
    if not material:
        return ""

    root = root_for(lib)
    weaknesses = collect_weaknesses(lib, root)
    msgs = _operator_messages(root)[-3:]
    operator_s = "; ".join('"' + " ".join(t.split())[:80] + '"' for _, t in msgs) \
        if msgs else "none recorded today"

    return (f"Idle initiative {date.today()}. The library's weak spots right now:\n{weaknesses}\n"
            f"Operator's recent concerns: {operator_s}\n"
            f"Choose the most important weak spot you can genuinely improve and verify today. "
            f"Leave your work on disk. Your floor deliverable is a Operator Brief summarizing what you "
            f"found or fixed — file it under library/idle_artifacts/. If you only explored, you "
            f"produced nothing.")


# --------------------------------------------------------------------------
# F8 (2026-12-18): idle jobs must leave a TANGIBLE ARTIFACT on disk.
#
# Diagnosis (Operator: "is it just programmed for bullshit busy work?"): the 2026-12-18
# idle jobs were model-driven exploration — 61 steps of re-reading EVOLUTION.md,
# 4 failed / 3 "done" jobs that re-ran the same evaluation or found one paper.
# Nothing was written, nothing was committed, nothing was researched onto disk.
# F8 gives every idle run an artifact contract: a deterministic producer writes
# a real file under library/idle_artifacts/ (research note with a real arXiv
# abstract, measure report with real metrics, consolidation result, operator
# notes extracted from real folios, knowledge audit, gap list). A job is only
# COMPLETED when its artifact exists; otherwise its folio is MOVED to the traces
# shelf for real (not merely logged).
# --------------------------------------------------------------------------

ARTIFACT_DIRNAME = "idle_artifacts"
TRACES_DIRNAME = "traces"

# Directories newest_touch() skips when looking for model-written code changes.
_TOUCH_SKIP = {".git", "node_modules", "__pycache__", ".pytest_cache", "sessions",
               "library", "loras", "trials", "evals"}


def topic_kind(text) -> str:
    """Which idle topic a task text belongs to (drives the artifact contract)."""
    t = str(text)
    if "brief" in t.lower():
        return "brief"
    if "agent memory paper" in t:
        return "research"
    if "archivist evaluate" in t:
        return "measure"
    if "Review memory organization" in t:
        return "organize"
    if "Extract any durable" in t:
        return "operator-notes"
    if "Name the gaps" in t:
        return "gaps"
    if "Audit the newest knowledge" in t:
        return "audit"
    if "Choose one useful new project" in t:
        return "project"
    return "generic"


def root_for(lib) -> str:
    """Project root inferred from the library storage directory."""
    sd = getattr(getattr(lib, "memory", None), "storage_dir", None)
    if sd:
        return os.path.dirname(os.path.abspath(str(sd)))
    return os.getcwd()


def _norm(s) -> str:
    return re.sub(r"\s+", " ", str(s)).strip()


_BRIEF_VOLATILE = re.compile(r"^(# Operator Brief|Today so far:)", re.I)


def _brief_key(text: str) -> str:
    """F9 dedup (2026-12-18): the normalized SUBSTANCE of a brief.

    Whole-file comparison never matched because the "Today so far" tally line
    changes every run — four briefs with identical content landed 09:08-09:27
    on 2026-12-18. Volatile lines (title/date, daily tally) are excluded; what
    counts is weak spots, Operator's concerns, and the recommended action."""
    keep = [ln.strip() for ln in str(text).splitlines()
            if ln.strip() and not _BRIEF_VOLATILE.match(ln.strip())]
    return _norm(" ".join(keep))


# No-delta rotation (2026-12-19): when the last idle run targeted a weak spot
# and the measured metrics did not move, that spot is annotated and the choice
# rotates. Observed live: "Retrieval eval" was chosen and "fixed" every hour for
# 10+ hours with source_at_1 frozen at 15-16 — the loop could not escape.
_DELTA_ANNOTATIONS = [
    ("retrieval eval", re.compile(r"retrieval eval", re.I)),
    ("stale knowledge", re.compile(r"stalest knowledge doc", re.I)),
    ("idle failure", re.compile(r"recent idle failure", re.I)),
]


def _weakness_delta(root: str, prev_text: str) -> dict:
    """Compare the CURRENT measure/stale signal against the last idle run's.

    Returns {label: "improved"|"unchanged"|"unknown"}. "unknown" means the
    previous run's text did not carry a comparable signal for that label."""
    out = {}
    cur = collect_weaknesses_lines(root)
    prev = [ln for ln in str(prev_text or "").splitlines() if ln.strip()]
    for label, pattern in _DELTA_ANNOTATIONS:
        cur_match = next((ln for ln in cur if pattern.search(ln)), None)
        prev_match = next((ln for ln in prev if pattern.search(ln)), None)
        if cur_match is None:
            continue
        if prev_match is None:
            out[label] = "unknown"
            continue
        nums_cur = re.findall(r"[a-z_]+=(\d+)", cur_match)
        nums_prev = re.findall(r"[a-z_]+=(\d+)", prev_match)
        if nums_cur and nums_prev and nums_cur == nums_prev:
            out[label] = "unchanged"
        elif nums_cur and nums_prev:
            out[label] = "improved"
        else:
            out[label] = "unknown"
    return out


def collect_weaknesses_lines(root: str) -> list:
    """The raw weak-spot lines (shared by collect_weaknesses and the delta)."""
    lines: list[str] = []
    adir = os.path.join(root, "library", ARTIFACT_DIRNAME)
    if os.path.isdir(adir):
        measures = sorted(glob.glob(os.path.join(adir, "measure-*.md")))
        if measures:
            try:
                txt = open(measures[-1], encoding="utf-8", errors="replace").read()
                m = re.search(r"\{.*\}", txt, re.S)
                if m:
                    d = json.loads(m.group(0))
                    lines.append(
                        f"Retrieval eval (latest): {d.get('cases', '?')} cases, "
                        f"source_at_1={d.get('source_at_1', '?')}, "
                        f"source_at_k={d.get('source_at_k', '?')}, "
                        f"ambiguous={d.get('ambiguous_sources', '?')}")
            except (json.JSONDecodeError, OSError):
                pass
    kdir = os.path.join(root, "library", "knowledge")
    if os.path.isdir(kdir):
        docs = [(n, os.path.getmtime(os.path.join(kdir, n)))
                for n in os.listdir(kdir) if n.endswith(".md")]
        if docs:
            stale = min(docs, key=lambda x: x[1])
            lines.append(f"Stalest knowledge doc: {stale[0]} "
                         f"(last touched {datetime.fromtimestamp(stale[1]).strftime('%Y-%m-%d')})")
    try:
        jpath = os.path.join(root, "library", "jobs.json")
        if os.path.isfile(jpath):
            jobs = json.load(open(jpath, encoding="utf-8")).get("jobs", {})
            failed = sorted([j for j in jobs.values()
                             if j.get("owner") == "idle" and j.get("status") == "failed"],
                            key=lambda j: j.get("created", 0))
            for j in failed[-2:]:
                lines.append("Recent idle failure: "
                             + " ".join(str(j.get("payload", {}).get("text", "")).split())[:80])
    except Exception:
        pass
    return lines


def collect_weaknesses(lib, root: str, previous_idle_text: str = "") -> str:
    """F9: real weak-spot signal the librarian can choose to improve.

    Reads the latest measure artifact's metrics, the stalest knowledge doc,
    and recent idle failures — actual records, not boilerplate. When the last
    idle run targeted a spot and nothing moved, the line is annotated and the
    choice rotates (2026-12-19).
    """
    lines = collect_weaknesses_lines(root)
    if previous_idle_text.strip():
        delta = _weakness_delta(root, previous_idle_text)
        for label, verdict in delta.items():
            if verdict != "unchanged":
                continue
            for i, ln in enumerate(lines):
                for _lab, pattern in _DELTA_ANNOTATIONS:
                    if _lab == label and pattern.search(ln):
                        lines[i] = ln + (" [CHOSEN LAST RUN — NO MEASURED "
                                         "DELTA; PICK A DIFFERENT SPOT OR A REAL "
                                         "FIX THIS TIME]")
    return "\n".join(lines) if lines else "nothing measured weak yet"


def _produce_brief(root: str, lib) -> str | None:
    """F9 floor artifact: a Operator Brief — real, readable, useful.

    Compiles today's job tally, the latest weak-spot signal, and Operator's recent
    concerns into one page he can actually read, plus one recommended action.
    Skips writing when the brief would be identical to the last one (no new
    material) so it never becomes artifact-for-artifact's-sake.
    """
    today = date.today().isoformat()
    done = failed = 0
    notable: list[str] = []
    try:
        jpath = os.path.join(root, "library", "jobs.json")
        if os.path.isfile(jpath):
            jobs = json.load(open(jpath, encoding="utf-8")).get("jobs", {})
            for j in jobs.values():
                c = j.get("created", 0)
                try:
                    if datetime.fromtimestamp(c).strftime("%Y-%m-%d") != today:
                        continue
                except (ValueError, OSError):
                    continue
                if j.get("status") == "done":
                    done += 1
                elif j.get("status") == "failed":
                    failed += 1
                if j.get("status") == "done":
                    fa = " ".join(str((j.get("result") or {}).get("final_answer", "")).split())[:160]
                    if fa:
                        notable.append(fa)
    except Exception:
        pass
    weaknesses = collect_weaknesses(lib, root)
    msgs = _operator_messages(root)[-3:]
    operator_s = "\n".join(f"- \"{' '.join(t.split())[:120]}\"" for _, t in msgs) \
        if msgs else "(none recorded today)"
    # No-delta rotation note for the brief too (Operator reads it).
    try:
        jpath_b = os.path.join(root, "library", "jobs.json")
        _jobs = json.load(open(jpath_b, encoding="utf-8")).get("jobs", {})
        _last_idle = sorted((j for j in _jobs.values() if j.get("owner") == "idle"),
                            key=lambda j: j.get("updated", 0))[-1]
        _prev = str((_last_idle.get("payload") or {}).get("text", ""))
        _delta = _weakness_delta(root, _prev)
        if any(v == "unchanged" for v in _delta.values()):
            weaknesses += "\n(note: last run's target showed no measured movement)"
    except Exception:
        pass
    first_weak = weaknesses.splitlines()[0] if weaknesses != "nothing measured weak yet" \
        else "Keep tending; no weak spot measured yet."
    body = (f"# Operator Brief — {today}\n\n"
            f"Today so far: {done} job(s) done, {failed} failed.\n\n"
            f"## Weak spots\n\n{weaknesses}\n\n"
            f"## What Operator recently cared about\n\n{operator_s}\n\n"
            f"## Recommended next action\n\n{first_weak}\n")
    if notable:
        body += "\n## Notable finished work\n\n" + "\n".join(f"- {n}" for n in notable[:3]) + "\n"
    adir = os.path.join(root, "library", ARTIFACT_DIRNAME)
    if os.path.isdir(adir):
        briefs = sorted(glob.glob(os.path.join(adir, "brief-*.md")))
        if briefs:
            try:
                prev = open(briefs[-1], encoding="utf-8", errors="replace").read()
            except OSError:
                prev = ""
            if _brief_key(prev) and _brief_key(prev) == _brief_key(body):
                return None  # nothing new — don't file a duplicate
    return _write_artifact(root, f"brief-{_stamp()}.md", body)


def is_useful(result, art, root: str):
    """F9: is this idle run's output actually useful?

    An artifact counts only if it has real content (>=300 chars and real data).
    Otherwise a verified outcome in the answer counts. Returns (useful, reason).
    """
    if art:
        full = os.path.join(root, art)
        if os.path.isfile(full):
            try:
                txt = open(full, encoding="utf-8", errors="replace").read()
            except OSError:
                txt = ""
            if len(txt) >= 300 and re.search(r"\d|/|\"|:", txt):
                return True, f"artifact {art}"
            return False, "artifact too thin"
    fa = str(result.get("final_answer", ""))
    if re.search(r"exit_code.*0|verified|fixed|improved|delta|source_at_1", fa, re.I):
        return True, "verified outcome in answer"
    return False, "no concrete deliverable"


def _write_artifact(root: str, name: str, body: str) -> str:
    d = os.path.join(root, "library", ARTIFACT_DIRNAME)
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, name)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(body)
    return os.path.relpath(path, root)


def _stamp() -> str:
    return datetime.now().strftime("%Y%m%d_%H%M%S")


def _produce_research(root: str) -> str | None:
    """Real arXiv search: newest agent-memory paper, abstract filed to disk."""
    from .tools import papers
    data = papers("agent memory")
    hits = data.get("results") or []
    if not hits:
        return None
    h = hits[0]
    title = " ".join(str(h.get("title", "")).split())[:120] or "untitled"
    slug = "".join(c if c.isalnum() else "-" for c in title.lower())[:40].strip("-")
    body = (f"# Research note — {title}\n\n"
            f"- Source: {h.get('id', '?')}\n- Published: {h.get('published', '?')}\n"
            f"- Filed by idle initiative ({_stamp()})\n\n## Abstract (verbatim from arXiv)\n\n"
            f"{h.get('summary', '')}\n")
    return _write_artifact(root, f"research-{_stamp()}-{slug}.md", body)


def _produce_measure(root: str, lib) -> str | None:
    """Real retrieval-eval run: metrics + weakest sources + reproduce command."""
    from .evaluation import evaluate
    res = evaluate(lib)
    if res.get("error"):
        return None
    adir = os.path.join(root, "library", ARTIFACT_DIRNAME)
    prior = ""
    if os.path.isdir(adir):
        olds = sorted(glob.glob(os.path.join(adir, "measure-*.md")))
        if olds:
            with open(olds[-1], "r", encoding="utf-8", errors="replace") as fh:
                prior = fh.read()[:400]
    body = (f"# Measure report ({_stamp()})\n\n```json\n"
            f"{json.dumps(res.get('summary', {}), indent=1)[:1200]}\n```\n\n"
            f"## Weakest sources\n\n"
            + "\n".join(f"- {w.get('source')} · rank {w.get('rank')} · \"{w.get('query','')[:80]}\""
                         for w in res.get("weakest", []))
            + f"\n\n## Reproduce\n\n`{res.get('reproduce', 'retrieval_eval.py')}`\n")
    if prior:
        body += "\n## Previous report (head)\n\n" + prior + "\n"
    return _write_artifact(root, f"measure-{_stamp()}.md", body)


def _produce_organize(root: str, lib) -> str | None:
    """Real consolidation pass: knowledge articles compiled, result filed."""
    res = lib.consolidate_memory()
    if not isinstance(res, dict) or res.get("error"):
        return None
    body = (f"# Organization pass ({_stamp()})\n\n"
            f"Consolidation result:\n\n```json\n{json.dumps(res, indent=1)[:1500]}\n```\n")
    return _write_artifact(root, f"organize-{_stamp()}.md", body)


def _operator_messages(root: str, day: str | None = None) -> list[tuple[str, str]]:
    """Real operator messages lifted from conversation folios (non-idle)."""
    edir = os.path.join(root, "library", "entries")
    out: list[tuple[str, str]] = []
    if not os.path.isdir(edir):
        return out
    day = day or date.today().isoformat()
    for name in sorted(os.listdir(edir)):
        if not name.endswith(".md") or (day not in name and day.replace("-", "") not in name):
            continue
        try:
            with open(os.path.join(edir, name), "r", encoding="utf-8", errors="replace") as fh:
                lines = fh.read().splitlines()
        except OSError:
            continue
        grab = False
        for ln in lines:
            if "**User Input:**" in ln:
                grab = True
                continue
            if grab and ln.startswith("> "):
                text = ln[2:].strip()
                if text and "Idle initiative" not in text:
                    out.append((name, text))
            elif grab and not ln.startswith("> ") and ln.strip():
                grab = False
    return out


def _produce_operator_notes(root: str) -> str | None:
    msgs = _operator_messages(root)
    if not msgs:
        return None
    body = (f"# Operator notes ({_stamp()})\n\nReal operator messages extracted from today's "
            f"conversation folios — raw material for memory claims:\n\n")
    for eid, text in msgs:
        body += f"- `{eid}` — \"{' '.join(text.split())[:200]}\"\n"
    return _write_artifact(root, f"operator-notes-{_stamp()}.md", body)


def _produce_audit(root: str) -> str | None:
    """Real audit of knowledge docs: sizes/ages, weakest + stalest, concrete fix."""
    kdir = os.path.join(root, "library", "knowledge")
    if not os.path.isdir(kdir):
        return None
    docs = []
    for name in sorted(os.listdir(kdir)):
        if not name.endswith(".md"):
            continue
        full = os.path.join(kdir, name)
        docs.append((name, os.path.getsize(full), os.path.getmtime(full)))
    if not docs:
        return None
    weakest = min(docs, key=lambda d: d[1])
    stalest = min(docs, key=lambda d: d[2])
    body = (f"# Knowledge audit ({_stamp()})\n\n{len(docs)} knowledge documents on disk.\n\n"
            f"## Weakest (smallest)\n\n- `{weakest[0]}` — {weakest[1]} bytes\n"
            f"- Concrete fix: add a dated summary header and cite its sources.\n\n"
            f"## Stalest (oldest mtime)\n\n- `{stalest[0]}` — "
            f"{datetime.fromtimestamp(stalest[2]).strftime('%Y-%m-%d')}\n"
            f"- Concrete fix: re-verify its claims against current folios.\n")
    return _write_artifact(root, f"audit-{_stamp()}.md", body)


def _produce_gaps(root: str) -> str | None:
    """Deterministic gap list: folio days vs operator-notes coverage."""
    edir = os.path.join(root, "library", "entries")
    days = set()
    if os.path.isdir(edir):
        for name in os.listdir(edir):
            m = re.search(r"(\d{4})-?(\d{2})-?(\d{2})", name)
            if m:
                days.add("%s-%s-%s" % m.groups())
    covered = set()
    adir = os.path.join(root, "library", ARTIFACT_DIRNAME)
    if os.path.isdir(adir):
        for name in os.listdir(adir):
            m = re.search(r"(\d{4})-?(\d{2})-?(\d{2})", name)
            if m:
                covered.add("%s-%s-%s" % m.groups())
    gaps = sorted(days - covered)
    body = (f"# Gap list ({_stamp()})\n\nFolio days without an operator-notes artifact:\n\n"
            + ("\n".join(f"- {d}" for d in gaps) if gaps else "- none — every folio day covered\n")
            + "\nConcrete next step: file operator-notes for the earliest gap day.\n")
    return _write_artifact(root, f"gaps-{_stamp()}.md", body)


def newest_touch(root: str, since: float) -> str | None:
    """F8 acceptance signal for project topics: a repo file the model wrote."""
    best, best_mt = None, 0.0
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in _TOUCH_SKIP]
        for fn in filenames:
            if fn.endswith((".pyc", ".jpg", ".png")):
                continue
            full = os.path.join(dirpath, fn)
            try:
                mt = os.path.getmtime(full)
            except OSError:
                continue
            if mt >= since and mt > best_mt:
                best, best_mt = full, mt
    return os.path.relpath(best, root) if best else None


def ensure_artifact(text, lib) -> str | None:
    """F8: write this idle topic's tangible artifact, or return None.

    Deterministic producers only (network fetch, subprocess eval, file reads) —
    no model judgment required, so a run always leaves something real on disk.
    Project topics return None here; the caller checks for model-written files.
    """
    kind = topic_kind(text)
    root = root_for(lib)
    try:
        if kind == "brief":
            return _produce_brief(root, lib)
        if kind == "research":
            return _produce_research(root)
        if kind == "measure":
            return _produce_measure(root, lib)
        if kind == "organize":
            return _produce_organize(root, lib)
        if kind == "operator-notes":
            return _produce_operator_notes(root)
        if kind == "audit":
            return _produce_audit(root)
        if kind == "gaps":
            return _produce_gaps(root)
    except Exception:
        log.exception("idle artifact producer %s failed", kind)
    return None


def demote_folio(lib, entry_id: str, reason: str) -> list[str]:
    """F8: real demotion — move the folio off the conversations shelf.

    The old gate only LOGGED a demotion to traces_demotions.jsonl and left the
    folio on the shelf. Now the md/json move to library/traces/ so the shelf
    compiler and the reading area stop showing filler; the log keeps the reason.
    """
    sd = str(getattr(getattr(lib, "memory", None), "storage_dir", ""))
    entries = os.path.join(sd, "entries")
    traces = os.path.join(sd, TRACES_DIRNAME)
    os.makedirs(traces, exist_ok=True)
    moved = []
    for ext in (".md", ".json"):
        src = os.path.join(entries, entry_id + ext)
        if os.path.isfile(src):
            dst = os.path.join(traces, entry_id + ext)
            os.replace(src, dst)
            moved.append(dst)
    base = os.path.join(sd, "traces_demotions.jsonl")
    entry = {"entry_id": entry_id, "timestamp": time.time(), "reason": reason,
             "moved": moved}
    try:
        with open(base, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry) + "\n")
    except OSError:
        log.exception("traces demotion log write failed")
    return moved


def note_artifact_in_folio(root: str, entry_id: str, artifact: str) -> bool:
    """Append the artifact line to the folio so readers see what was produced."""
    path = os.path.join(root, "library", "entries", entry_id + ".md")
    if not os.path.isfile(path):
        return False
    try:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(f"\n\n## Tangible artifact (F8)\n\n- `{artifact}`\n")
        return True
    except OSError:
        return False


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