"""Shelves compiler — the human-readable face of the library's memory.

BUILD-LIST L-01 (design: REDESIGN-20261214.md §8). The Librarian groups
interactions by TIME and by TASK into summaries that mediate retrieval;
raw transcripts stay, summaries sit between them and the reader/brain.

Sources (all real data on this box, none of it fixtures):
- ``library/activity/*.jsonl``  — per-panel trace records
- ``library/jobs.json``         — durable jobs (the task spine)
- ``library/letters/*.json``    — the mailroom
- ``library/memory_records.jsonl`` — the typed memory ledger
- ``library/entries/*.md``      — folio records

Output (markdown under ``library/shelves/``):
- ``days/YYYY-MM-DD.md``   — Day Books: one page per day, the time spine
- ``dossiers/<slug>.md``   — task dossiers, cross-linked both ways with
                             the day pages they span
- ``index.md``             — the shelf index

Every rendered line cites its source record (``↪ library/...`` with a
``#L<line>`` / ``#<job-id>`` fragment where applicable), and
``resolve_citations()`` verifies those citations resolve.

Deterministic contract (L-04's overnight pass depends on it): no
wall-clock timestamps anywhere in the output — same records in, same
bytes out. Stale pages from deleted records are pruned on compile.

Usage: ``python3 -m library_runtime.shelves [--root DIR]``
"""
from __future__ import annotations

import argparse
import datetime as dt
import glob
import json
import os
import re
from dataclasses import dataclass, field

SHELVES_DIR = os.path.join("library", "shelves")
DAYS_DIRNAME = "days"
DOSSIERS_DIRNAME = "dossiers"

# --------------------------------------------------------------------------
# citations
# --------------------------------------------------------------------------

# ``↪ library/jobs.json#54f115f320ef`` / ``↪ library/activity/soul.jsonl#L2529``
# The lookahead keeps the lazy path from stopping at one character when the
# ``#fragment`` group is absent.
_CITE_RE = re.compile(r"↪ (library/[\w./-]+?)(?:#L(\d+)|#([0-9a-f]{6,}))?(?![\w./#-])")


def resolve_citations(root: str, text: str) -> list[str]:
    """Every ``↪ library/...`` citation in *text* must resolve.

    Returns a list of human-readable problems (empty = all good).
    """
    problems: list[str] = []
    jobs_cache = None
    for m in _CITE_RE.finditer(text):
        path, lineno, job_id = m.group(1), m.group(2), m.group(3)
        full = os.path.join(root, path)
        if not os.path.isfile(full):
            problems.append(f"missing file: {path}")
            continue
        if lineno:
            with open(full, "r", encoding="utf-8", errors="replace") as fh:
                n = sum(1 for _ in fh)
            if int(lineno) > n:
                problems.append(f"{path}#L{lineno} out of range ({n} lines)")
        elif job_id:
            if jobs_cache is None:
                jobs_cache = _load_jobs(root)
            if job_id not in jobs_cache:
                problems.append(f"unknown job id: {job_id} in {path}")
    return problems


# --------------------------------------------------------------------------
# records
# --------------------------------------------------------------------------


@dataclass
class Rec:
    """One source record, normalized for rendering."""

    day: str            # YYYY-MM-DD (local)
    time: str           # HH:MM:SS or ""
    kind: str           # activity | job | letter | memory | entry
    citation: str       # e.g. library/activity/soul.jsonl#L2529
    sort: str = ""      # day + time ordering key
    panel: str = ""
    fields: dict = field(default_factory=dict)

    def __post_init__(self):
        if not self.sort:
            self.sort = f"{self.day} {self.time}"


def _load_jobs(root: str) -> dict:
    path = os.path.join(root, "library", "jobs.json")
    if not os.path.isfile(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh).get("jobs", {})
    except (json.JSONDecodeError, OSError):
        return {}


def _local_day(ts: float) -> tuple[str, str]:
    d = dt.datetime.fromtimestamp(ts)
    return d.strftime("%Y-%m-%d"), d.strftime("%H:%M:%S")


def collect_activity(root: str) -> list[Rec]:
    recs: list[Rec] = []
    for path in sorted(glob.glob(os.path.join(root, "library", "activity", "*.jsonl"))):
        name = os.path.basename(path)
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            for lineno, line in enumerate(fh, 1):
                line = line.strip()
                if not line:
                    continue
                try:
                    r = json.loads(line)
                except json.JSONDecodeError:
                    continue
                ts = str(r.get("ts", ""))
                day, time_ = ts[:10], ts[11:19]
                if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
                    continue
                recs.append(Rec(
                    day=day, time=time_, kind="activity",
                    citation=f"library/activity/{name}#L{lineno}",
                    panel=str(r.get("panel", name[:-6])),
                    fields={
                        "caller": r.get("caller"),
                        "status": r.get("status"),
                        "duration_ms": r.get("duration_ms"),
                    },
                ))
    return recs


def collect_jobs(root: str) -> list[Rec]:
    recs: list[Rec] = []
    jobs = _load_jobs(root)
    for job_id, j in jobs.items():
        day, time_ = _local_day(float(j.get("created", 0)))
        result = j.get("result") or {}
        text = (j.get("payload") or {}).get("text") or ""
        recs.append(Rec(
            day=day, time=time_, kind="job",
            citation=f"library/jobs.json#{job_id}",
            panel=str(j.get("panel", "")),
            fields={
                "id": job_id,
                "owner": j.get("owner", ""),
                "status": j.get("status", ""),
                "steps": (result or {}).get("steps_count"),
                "text": text,
                "final_answer": result.get("final_answer") or "",
                "entry_id": result.get("entry_id") or "",
            },
        ))
    return recs


def collect_letters(root: str) -> list[Rec]:
    recs: list[Rec] = []
    for path in sorted(glob.glob(os.path.join(root, "library", "letters", "*.json"))):
        name = os.path.basename(path)
        try:
            with open(path, "r", encoding="utf-8") as fh:
                L = json.load(fh)
        except (json.JSONDecodeError, OSError):
            continue
        created = str(L.get("created_at", ""))
        day, time_ = created[:10], created[11:19]
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
            continue
        recs.append(Rec(
            day=day, time=time_, kind="letter",
            citation=f"library/letters/{name}",
            fields={
                "id": L.get("id", name[:-5]),
                "letter_type": L.get("letter_type", ""),
                "from": L.get("from", ""),
                "to": L.get("to", ""),
                "subject": L.get("subject", ""),
                "status": L.get("status", ""),
                "thread_id": L.get("thread_id", ""),
            },
        ))
    return recs


def collect_memory(root: str) -> list[Rec]:
    recs: list[Rec] = []
    path = os.path.join(root, "library", "memory_records.jsonl")
    if not os.path.isfile(path):
        return recs
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        for lineno, line in enumerate(fh, 1):
            line = line.strip()
            if not line:
                continue
            try:
                r = json.loads(line)
            except json.JSONDecodeError:
                continue
            at = str(r.get("at", ""))
            try:
                aware = dt.datetime.fromisoformat(at)
                local = aware.astimezone() if aware.tzinfo else aware
            except ValueError:
                continue
            rec = r.get("record") or {}
            recs.append(Rec(
                day=local.strftime("%Y-%m-%d"),
                time=local.strftime("%H:%M:%S"),
                kind="memory",
                citation=f"library/memory_records.jsonl#L{lineno}",
                fields={
                    "op": r.get("op", ""),
                    "claim_key": rec.get("claim_key", ""),
                    "content": rec.get("content", ""),
                    "memory_id": r.get("memory_id", ""),
                },
            ))
    return recs


def collect_entries(root: str) -> list[Rec]:
    recs: list[Rec] = []
    pat = re.compile(r"^entry_(\d{4})(\d{2})(\d{2})_(\d{2})(\d{2})(\d{2})_(.*)\.(md|json)$")
    dir_ = os.path.join(root, "library", "entries")
    if not os.path.isdir(dir_):
        return recs
    for name in sorted(os.listdir(dir_)):
        m = pat.match(name)
        if not m:
            continue
        y, mo, d, hh, mm, ss, slug, ext = m.groups()
        title, status = slug.replace("_", " "), ""
        path = os.path.join(dir_, name)
        try:
            if ext == "json":
                with open(path, "r", encoding="utf-8", errors="replace") as fh:
                    L = json.load(fh)
                title = L.get("title") or title
                status = L.get("status") or ""
            else:
                with open(path, "r", encoding="utf-8", errors="replace") as fh:
                    for line in fh:
                        if line.startswith("# "):
                            title = line[2:].strip()
                            break
        except (json.JSONDecodeError, OSError):
            pass
        recs.append(Rec(
            day=f"{y}-{mo}-{d}", time=f"{hh}:{mm}:{ss}", kind="entry",
            citation=f"library/entries/{name}",
            fields={"id": name[: -len(ext) - 1], "slug": slug, "title": title,
                    "status": status, "ext": ext},
        ))
    return recs


# --------------------------------------------------------------------------
# task dossiers (deterministic grouping of durable jobs)
# --------------------------------------------------------------------------

_STOP = frozenset("""
the a an of your my our to in for and or from with that this it its is are
was were be been on at by as job retry refiled via please new one current
using what when where which how why who whom does do did not no nor
""".split())

_PREFIX_RES = (
    re.compile(r"^idle initiative \d{4}-\d{2}-\d{2}\.?\s*", re.I),
    re.compile(r"^for the librarian from [^\s\-–—:]+\s*(?:\(via [^)]*\))?\s*[-–—:]?\s*", re.I),
    re.compile(r"^[-–—:]?\s*(?:re-?filed|re-?try(?:\s+of\s+job\s+[0-9a-f]+)?"
               r"|a3\s+retry|b3\s+retry|d2\s+retry|priority\s+fix)\b[\s,:–—-]*", re.I),
)
_JOBREF_RE = re.compile(r"\bjob [0-9a-f]{6,}\b.*$", re.I | re.S)
_TAIL_RE = re.compile(r"[,]?\s*\(?(?:refiled|re-?filed)\)?\s*$", re.I)


def normalize_task_text(text: str) -> str:
    """Strip the filing ceremony so the same task keys across retries."""
    t = " ".join(str(text).split())
    for rx in _PREFIX_RES:
        t = rx.sub("", t, count=1).strip()
    t = _JOBREF_RE.sub("", t).strip()
    t = _TAIL_RE.sub("", t).strip()
    t = re.sub(r"^of\s+", "", t).strip()   # "D2 RETRY of mailbox-wake …" leftover
    t = t.strip("(),:;-–— ").strip()
    return t


def task_signature(text: str) -> str:
    """Deterministic task key: first sentence of the cleaned text."""
    t = normalize_task_text(text)
    first = re.split(r"(?<=\.)\s+", t)[0].strip()
    if len(first) < 20 and t:
        first = t
    sig = first[:160].strip()
    return sig


def _slugify(text: str, cap: int = 64) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    if len(slug) > cap:
        slug = slug[:cap].rsplit("-", 1)[0]
    return slug or "task"


def _sig_tokens(sig: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]{3,}", sig.lower()) if w not in _STOP}


@dataclass
class Dossier:
    slug: str
    title: str
    family: str                 # idle initiative | jarvis job | <owner>
    sig: str
    tokens: set
    occurrences: list = field(default_factory=list)   # Rec, sorted by day/time

    @property
    def days(self) -> list[str]:
        return sorted({o.day for o in self.occurrences})

    @property
    def statuses(self) -> dict:
        out: dict = {}
        for o in self.occurrences:
            out[o.fields["status"]] = out.get(o.fields["status"], 0) + 1
        return out


def build_dossiers(job_recs: list[Rec]) -> list[Dossier]:
    """Group jobs into task dossiers.

    Two passes, both deterministic:
    1. exact signature match (same normalized task text -> same dossier);
    2. merge pass — a dossier whose significant-token set is a subset of
       another's (with >= 2 shared tokens) folds into the larger one
       (e.g. "annex review" into "Review the Library Annex proposal").
    """
    clusters: dict[str, Dossier] = {}
    for rec in sorted(job_recs, key=lambda r: (r.sort, r.fields.get("id", ""))):
        text = rec.fields.get("text") or ""
        sig = task_signature(text)
        slug = _slugify(sig[:60]) or f"job-{rec.fields['id'][:8]}"
        base = slug
        n = 2
        while slug in clusters:
            slug = f"{base}-{n}"
            n += 1
        owner = rec.fields.get("owner", "")
        d = clusters.get(slug)
        if d is None:
            d = Dossier(slug=slug,
                        title=(sig[:90].rstrip(" ,;:-–—") or f"Job {rec.fields['id'][:8]}"),
                        family="idle initiative" if owner == "idle" else f"{owner or 'library'} job",
                        sig=sig, tokens=_sig_tokens(sig))
            clusters[slug] = d
        d.occurrences.append(rec)

    # merge pass: subset-with-2-shared-tokens folds into the superset
    order = sorted(clusters, key=lambda s: (len(clusters[s].tokens), s))
    merged = True
    while merged:
        merged = False
        for slug in order:
            if slug not in clusters:
                continue
            c = clusters[slug]
            if not c.tokens:
                continue
            for target in order:
                if target == slug or target not in clusters:
                    continue
                t = clusters[target]
                shared = c.tokens & t.tokens
                if len(shared) >= 2 and c.tokens <= t.tokens:
                    t.occurrences.extend(c.occurrences)
                    t.occurrences.sort(key=lambda r: (r.sort, r.fields.get("id", "")))
                    t.tokens |= c.tokens
                    del clusters[slug]
                    merged = True
                    break
            if merged:
                break
    return sorted(clusters.values(), key=lambda d: (d.occurrences[0].sort, d.slug))


# --------------------------------------------------------------------------
# rendering helpers
# --------------------------------------------------------------------------


def _excerpt(text: str, cap: int = 160) -> str:
    t = " ".join(str(text).split())
    if len(t) <= cap:
        return t
    return t[:cap].rsplit(" ", 1)[0] + "…"


def _fence(text: str) -> str:
    run = max((len(m) for m in re.findall(r"`+", text)), default=0)
    return "`" * max(3, run + 1)


def _job_line(rec: Rec, entry_rel: str | None = None) -> str:
    f = rec.fields
    status = f.get("status") or "—"
    steps = f.get("steps")
    steps_s = f" · {steps} steps" if steps is not None else ""
    answer = _excerpt(f.get("final_answer") or "", 140)
    tail = f' — "{answer}"' if answer else ""
    folio = f" · folio [{f['entry_id'][:24]}…]({entry_rel})" if entry_rel else ""
    return (f"- {rec.time[:5]} · `{f['id']}` · {f.get('owner', '')} · "
            f"**{status}**{steps_s}{folio}{tail or ' —'} ↪ {rec.citation}")


def _folio_link(rec: Rec, root: str) -> str | None:
    """Relative link from a shelves page to a job's folio, if the file exists."""
    eid = rec.fields.get("entry_id")
    if not eid:
        return None
    for ext in ("md", "json"):
        if os.path.isfile(os.path.join(root, "library", "entries", f"{eid}.{ext}")):
            return f"../../entries/{eid}.{ext}"
    return None


def _dossier_for(rec: Rec, dossiers: list[Dossier]) -> Dossier | None:
    for d in dossiers:
        if any(o is rec for o in d.occurrences):
            return d
    return None


def _weekday(day: str) -> str:
    d = dt.date.fromisoformat(day)
    return f"{d.strftime('%A, %B')} {d.day}, {d.year}"


def collect_verification(root: str) -> list[Rec]:
    """A4 — decided verifications from ``library/verification.json``.

    One record per accepted/rejected verdict, dated by its decision. Pending
    records have no day yet — they surface on the queue API until decided.
    """
    recs: list[Rec] = []
    path = os.path.join(root, "library", "verification.json")
    if not os.path.isfile(path):
        return recs
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, json.JSONDecodeError):
        return recs
    for rec in (data.get("records") or {}).values():
        if not isinstance(rec, dict):
            continue
        if rec.get("status") not in ("accepted", "rejected"):
            continue
        decided = str(rec.get("decided_at") or "")
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}", decided):
            continue
        day, clock = decided[:10], decided[11:19]
        verdict = str(rec["status"]).upper()
        task = " ".join(str(rec.get("task") or "").split())
        rationale = " ".join(str(rec.get("rationale") or "").split())
        recs.append(Rec(
            day=day, time=clock, kind="verification",
            citation="library/verification.json",
            fields={"id": rec.get("id"), "verdict": verdict, "task": task,
                    "rationale": rationale, "job_id": rec.get("job_id") or "",
                    "submitted_by": rec.get("submitted_by") or "",
                    "decided_at": decided, "decided_by": rec.get("decided_by") or "",
                    "letter_id": rec.get("letter_id") or "",
                    "memory_id": rec.get("memory_id") or ""},
        ))
    return recs


# --------------------------------------------------------------------------
# pulse (F7)
# --------------------------------------------------------------------------


def pulse_periods(root: str, day: str) -> list[dict]:
    """F7 — group one day's heartbeat beats into per-state periods.

    Reads ``library/heartbeat.jsonl`` (the beat log the pulse thread appends).
    Consecutive beats sharing a ``committed_state`` form one period. Each
    period carries start/end clock times, the state, beat count and the
    1-based line numbers of its first/last beat so day pages can cite the
    beat log the same way other sections cite their sources.

    Deterministic: record data only, no wall clock.
    """
    path = os.path.join(root, "library", "heartbeat.jsonl")
    if not os.path.isfile(path):
        return []
    beats: list[tuple] = []
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            for lineno, line in enumerate(fh, start=1):
                line = line.strip()
                if not line:
                    continue
                try:
                    b = json.loads(line)
                except json.JSONDecodeError:
                    continue
                ts = str(b.get("ts") or "")
                if not ts.startswith(day):
                    continue
                state = str(b.get("committed_state") or b.get("state") or "unknown")
                beats.append((ts[11:19], state, lineno, b.get("beat")))
    except OSError:
        return []
    beats.sort(key=lambda x: x[0])
    periods: list[dict] = []
    for ts, state, lineno, beat in beats:
        if periods and periods[-1]["state"] == state:
            p = periods[-1]
            p["end"] = ts
            p["beats"] += 1
            p["last_line"] = lineno
        else:
            periods.append({"start": ts, "end": ts, "state": state,
                            "beats": 1, "first_line": lineno, "last_line": lineno})
    return periods


# --------------------------------------------------------------------------
# lane probe (F7b: lane health narrated in the day-book pulse ledger)
# --------------------------------------------------------------------------

def lane_day_summary(root: str, day: str) -> list[dict]:
    """Aggregate per-lane probe results from one day's heartbeat beats.

    Reads ``library/heartbeat.jsonl`` beats for ``day`` and rolls each
    lane up into samples / ok count / latest model / latest ttft /
    latest error. Pure file reading — no network, deterministic output,
    same records in, same bytes out.
    """
    path = os.path.join(root, "library", "heartbeat.jsonl")
    if not os.path.isfile(path):
        return []
    lanes: dict[str, dict] = {}
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    b = json.loads(line)
                except json.JSONDecodeError:
                    continue
                ts = str(b.get("ts") or "")
                if not ts.startswith(day):
                    continue
                for lid, info in (b.get("lanes") or {}).items():
                    if not isinstance(info, dict):
                        continue
                    slot = lanes.setdefault(
                        lid,
                        {"label": info.get("label", lid), "model": info.get("model", "?"),
                         "samples": 0, "ok": 0, "ttfts": [], "error": None},
                    )
                    slot["samples"] += 1
                    if info.get("ok"):
                        slot["ok"] += 1
                    if info.get("ttft_ms") is not None:
                        slot["ttfts"].append(int(info["ttft_ms"]))
                    if not info.get("ok") and info.get("error"):
                        slot["error"] = str(info["error"])
                    model = str(info.get("model") or "")
                    if model and model != "?":
                        slot["model"] = model
    except OSError:
        return []
    out: list[dict] = []
    for lid, slot in lanes.items():
        ttfts = slot["ttfts"]
        ttft_s = f"~{sum(ttfts) // len(ttfts)}ms" if ttfts else "—"
        rate = (slot["ok"] / slot["samples"]) if slot["samples"] else 0.0
        err = f" · last error: {slot['error']}" if slot["error"] else ""
        out.append({"lane": lid, "label": slot["label"], "model": slot["model"],
                    "samples": slot["samples"], "ok": slot["ok"],
                    "rate": rate, "ttft": ttft_s, "error": err})
    out.sort(key=lambda r: r["lane"])
    return out


# --------------------------------------------------------------------------
# page renderers
# --------------------------------------------------------------------------


def render_day(day: str, recs: list[Rec], dossiers: list[Dossier], root: str) -> str:
    by_kind = {"activity": [], "job": [], "letter": [], "memory": [], "entry": [],
               "verification": []}
    for r in recs:
        by_kind.setdefault(r.kind, []).append(r)
    for v in by_kind.values():
        v.sort(key=lambda r: (r.sort, r.citation))

    jobs = by_kind["job"]
    letters = by_kind["letter"]
    memory = by_kind["memory"]
    entries = by_kind["entry"]
    activity = by_kind["activity"]

    out: list[str] = [f"# Day Book — {_weekday(day)}", ""]
    out.append(
        f"Records on this day: activity {len(activity)} · jobs {len(jobs)} · "
        f"letters {len(letters)} · verifications {len(by_kind['verification'])} · "
        f"memory events {len(memory)} · folios {len(entries)}."
    )
    out.append("")
    out.append("Compiled by `library_runtime/shelves.py` — every line cites its source record.")
    out.append("")

    # -- pulse (F7: the day-books narrate the librarian's pulse) -----------
    periods = pulse_periods(root, day)
    if periods:
        out.append("## Pulse")
        out.append("")
        out.append("The librarian's heartbeat for this day — one line per state period,")
        out.append("narrated from the beat log. Jobs counted inside each period's window.")
        out.append("")
        for p in periods:
            n_jobs = sum(1 for r in jobs
                         if p["start"][:5] <= r.time[:5] <= p["end"][:5])
            job_s = f"{n_jobs} job(s)" if n_jobs else "no jobs"
            beat_s = (f"{p['beats']} beat(s), beats "
                      f"{p['first_line']}–{p['last_line']} of the log")
            out.append(f"- {p['start'][:5]}–{p['end'][:5]} **{p['state']}** — {job_s} · "
                       f"{beat_s} ↪ library/heartbeat.jsonl#L{p['first_line']}")
        out.append("")

        # -- lane probe ------------------------------------------------------
        lanes = lane_day_summary(root, day)
        if lanes:
            out.append("Lane probe this day — per lane, from the heartbeat beat log:")
            out.append("")
            for r in lanes:
                out.append(
                    f"- {r['label']} ({r['model']}) — {r['ok']}/{r['samples']} beat(s) ok · "
                    f"rate {r['rate']:.0%} · ttft {r['ttft']}{r['error']} "
                    f"↪ library/heartbeat.jsonl")
            out.append("")

    # -- tasks -------------------------------------------------------------
    task_recs = [r for r in jobs]
    if task_recs:
        out.append("## Tasks")
        out.append("")
        seen: list[Dossier] = []
        for r in task_recs:
            d = _dossier_for(r, dossiers)
            if d and d not in seen:
                seen.append(d)
        for d in sorted(seen, key=lambda d: min(o.sort for o in d.occurrences if o.day == day)):
            day_recs = [o for o in d.occurrences if o.day == day]
            out.append(f"### [{d.title}](../{DOSSIERS_DIRNAME}/{d.slug}.md)")
            out.append("")
            for r in day_recs:
                out.append(_job_line(r, _folio_link(r, root)))
            out.append("")

    # -- panel activity ----------------------------------------------------
    if activity:
        out.append("## Panel activity")
        out.append("")
        panels: dict[str, list[Rec]] = {}
        for r in activity:
            panels.setdefault(r.panel, []).append(r)
        for panel in sorted(panels, key=lambda p: (-len(panels[p]), p)):
            rs = panels[panel]
            ok = sum(1 for r in rs if r.fields.get("status") == "success")
            err = sum(1 for r in rs if r.fields.get("status") == "error")
            times = sorted(r.time for r in rs if r.time)
            rng = f"{times[0][:5]}–{times[-1][:5]}" if times else "—"
            cite = rs[0].citation.split("#")[0]
            callers = sorted({str(r.fields.get("caller")) for r in rs if r.fields.get("caller")})
            caller_s = f" · callers: {', '.join(callers)}" if callers else ""
            out.append(f"- **{panel}** — {len(rs)} records · ok {ok} / err {err}{caller_s} · "
                       f"{rng} ↪ {cite}")
            for r in sorted(rs, key=lambda r: (r.sort, r.citation))[-2:]:
                dur = r.fields.get("duration_ms")
                dur_s = f" · {dur}ms" if dur is not None else ""
                out.append(f"  - {r.time[:5]} · {r.fields.get('caller') or '—'} · "
                           f"{r.fields.get('status') or '—'}{dur_s} ↪ {r.citation}")
        out.append("")

    # -- mailroom ----------------------------------------------------------
    if letters:
        out.append("## Mailroom")
        out.append("")
        for r in letters:
            f = r.fields
            out.append(f"- {r.time[:5]} · `{f['id']}` · {f.get('from', '?')} → {f.get('to', '?')} · "
                       f"\"{_excerpt(f.get('subject', ''), 60)}\" · {f.get('status', '')} ↪ {r.citation}")
        out.append("")

    # -- verifications (A4: the Librarian's verdicts) ------------------------
    verifications = by_kind["verification"]
    if verifications:
        out.append("## Verifications")
        out.append("")
        for r in verifications:
            f = r.fields
            job = f" · job `{f['job_id']}`" if f.get("job_id") else ""
            out.append(f"- {r.time[:5]} · `{f['id']}` · **{f['verdict']}** — "
                       f"“{_excerpt(f.get('task') or '', 120)}”{job} — "
                       f"{_excerpt(f.get('rationale') or '—', 200)} ↪ {r.citation}")
        out.append("")

    # -- memory ledger -----------------------------------------------------
    if memory:
        out.append("## Memory ledger")
        out.append("")
        for r in memory:
            f = r.fields
            if f.get("claim_key"):
                body = f"`{f['claim_key']}`"
                if f.get("content"):
                    body += f" — \"{_excerpt(f['content'], 80)}\""
                out.append(f"- {r.time[:5]} · {f['op']} · {body} ↪ {r.citation}")
            else:
                out.append(f"- {r.time[:5]} · {f['op']} · memory `{f.get('memory_id', '?')[:16]}…` ↪ {r.citation}")
        out.append("")

    # -- folios ------------------------------------------------------------
    if entries:
        out.append("## Folios")
        out.append("")
        for r in entries:
            f = r.fields
            st = f" · {f['status']}" if f.get("status") else ""
            out.append(f"- {r.time[:5]} · [{f['title'][:80]}](../../entries/{f['id']}.{f['ext']})"
                       f"{st} ↪ {r.citation}")
        out.append("")

    return "\n".join(out).rstrip() + "\n"


def render_dossier(d: Dossier, root: str, related_entries: list[Rec],
                   verdicts: list[Rec] | None = None) -> str:
    out: list[str] = [f"# Dossier — {d.title}", ""]
    st = d.statuses
    st_s = " · ".join(f"{k} {v}" for k, v in sorted(st.items()))
    out.append(f"- Task family: {d.family}")
    out.append(f"- Occurrences: {len(d.occurrences)} job(s) · {d.days[0]} → {d.days[-1]}")
    out.append(f"- Statuses: {st_s}")
    day_links = " · ".join(f"[{day}](../{DAYS_DIRNAME}/{day}.md)" for day in d.days)
    out.append(f"- Days: {day_links}")
    out.append("")

    first = d.occurrences[0]
    out.append(f"## Task text (first filing, {first.day} {first.time[:5]})")
    out.append("")
    text = " ".join((first.fields.get("text") or "").split())
    if len(text) > 700:
        text = text[:700].rsplit(" ", 1)[0] + " […]"
    out.append("\n".join(f"> {ln}" for ln in text.splitlines() or [""]))
    out.append("")

    out.append("## Occurrences")
    out.append("")
    cur_day = None
    for rec in d.occurrences:
        if rec.day != cur_day:
            cur_day = rec.day
            out.append(f"### [{cur_day}](../{DAYS_DIRNAME}/{cur_day}.md)")
            out.append("")
        entry_rel = _folio_link(rec, root)
        out.append(_job_line(rec, entry_rel))
    out.append("")

    latest = d.occurrences[-1]
    answer = latest.fields.get("final_answer") or ""
    if answer:
        fence = _fence(answer)
        out.append(f"## Latest result — job `{latest.fields['id']}` ({latest.day})")
        out.append("")
        out.append(f"{fence}")
        out.append(answer.rstrip())
        out.append(fence)
        out.append("")

    # -- A4: the Librarian's verdicts on this task family --------------------
    if verdicts:
        out.append("## Verdicts")
        out.append("")
        for r in sorted(verdicts, key=lambda r: (r.sort, str(r.fields.get("id") or ""))):
            f = r.fields
            job = f" · job `{f['job_id']}`" if f.get("job_id") else ""
            out.append(f"- {r.day} {r.time[:5]} · `{f['id']}` · **{f['verdict']}**{job} — "
                       f"{_excerpt(f.get('rationale') or '—', 200)} ↪ {r.citation}")
        out.append("")

    if related_entries:
        out.append("## Related folios")
        out.append("")
        for r in related_entries[:10]:
            f = r.fields
            out.append(f"- [{f['title'][:80]}](../../entries/{f['id']}.{f['ext']}) ↪ {r.citation}")
        out.append("")

    return "\n".join(out).rstrip() + "\n"


def render_index(days: list[tuple[str, dict]], dossiers: list[Dossier],
                 counts: dict) -> str:
    out: list[str] = ["# The Shelves — index", ""]
    out.append("Compiled from the library's own records: activity traces, durable jobs, "
               "letters, the typed memory ledger, and folio entries.")
    out.append("")
    out.append("Regenerate with `python3 -m library_runtime.shelves`. Deterministic — "
               "same records in, same pages out.")
    out.append("")
    out.append(f"- Records compiled: activity {counts.get('activity', 0)} · "
               f"jobs {counts.get('job', 0)} · letters {counts.get('letter', 0)} · "
               f"verifications {counts.get('verification', 0)} · "
               f"memory events {counts.get('memory', 0)} · folios {counts.get('entry', 0)}")
    out.append(f"- Day pages: {len(days)} · Dossiers: {len(dossiers)}")
    out.append("")
    out.append("## Day Books")
    out.append("")
    for day, kinds in days:
        parts = [f"{kinds.get(k, 0)} {label}" for k, label in
                 (("job", "jobs"), ("letter", "letters"), ("verification", "verifications"),
                  ("memory", "memory events"), ("entry", "folios"),
                  ("activity", "activity")) if kinds.get(k)]
        out.append(f"- [{day}](days/{day}.md) — {' · '.join(parts) or '—'}")
    out.append("")
    out.append("## Dossiers")
    out.append("")
    for d in dossiers:
        st = d.statuses
        st_s = " · ".join(f"{k} {v}" for k, v in sorted(st.items()))
        out.append(f"- [{d.title}](dossiers/{d.slug}.md) — {len(d.occurrences)} job(s) · "
                   f"{d.days[0]} → {d.days[-1]} · {st_s}")
    out.append("")
    return "\n".join(out).rstrip() + "\n"


# --------------------------------------------------------------------------
# compile
# --------------------------------------------------------------------------


def compile_shelves(root: str = ".") -> dict:
    """Compile every source under *root* into ``library/shelves/``.

    Deterministic and idempotent: no wall-clock anywhere, stable ordering,
    stale pages pruned. Returns a report dict.
    """
    activity = collect_activity(root)
    jobs = collect_jobs(root)
    letters = collect_letters(root)
    memory = collect_memory(root)
    entries = collect_entries(root)
    verifications = collect_verification(root)
    all_recs = activity + jobs + letters + memory + entries + verifications

    dossiers = build_dossiers(jobs)

    # A4: verdicts hang off the dossier of the job they verified.
    vmap: dict[str, list[Rec]] = {}
    for r in verifications:
        jid = str(r.fields.get("job_id") or "")
        if jid:
            vmap.setdefault(jid, []).append(r)

    by_day: dict[str, list[Rec]] = {}
    for r in all_recs:
        by_day.setdefault(r.day, []).append(r)

    shelves = os.path.join(root, SHELVES_DIR)
    days_dir = os.path.join(shelves, DAYS_DIRNAME)
    dossiers_dir = os.path.join(shelves, DOSSIERS_DIRNAME)
    os.makedirs(days_dir, exist_ok=True)
    os.makedirs(dossiers_dir, exist_ok=True)

    written: list[str] = []

    # day pages
    day_summaries: list[tuple[str, dict]] = []
    for day in sorted(by_day):
        recs = by_day[day]
        kinds: dict = {}
        for r in recs:
            kinds[r.kind] = kinds.get(r.kind, 0) + 1
        day_summaries.append((day, kinds))
        path = os.path.join(days_dir, f"{day}.md")
        text = render_day(day, recs, dossiers, root)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
        written.append(os.path.relpath(path, root))

    # dossiers (+ related folios by token overlap)
    entry_tok = [(r, _sig_tokens(re.sub(r"[_-]+", " ", r.fields.get("slug", ""))))
                 for r in entries]
    entry_tok = [(r, t) for r, t in entry_tok if t]
    for d in dossiers:
        related = [r for r, toks in entry_tok if len(toks & d.tokens) >= 2]
        related.sort(key=lambda r: (r.sort, r.citation))
        verdicts = [r for o in d.occurrences for r in vmap.get(str(o.fields.get("id")), [])]
        path = os.path.join(dossiers_dir, f"{d.slug}.md")
        text = render_dossier(d, root, related, verdicts=verdicts)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
        written.append(os.path.relpath(path, root))

    # index
    counts: dict = {}
    for r in all_recs:
        counts[r.kind] = counts.get(r.kind, 0) + 1
    index_path = os.path.join(shelves, "index.md")
    with open(index_path, "w", encoding="utf-8") as fh:
        fh.write(render_index(day_summaries, dossiers, counts))
    written.append(os.path.relpath(index_path, root))

    # prune stale pages (a day/dossier whose records are all gone)
    expected_days = {f"{day}.md" for day, _ in day_summaries}
    expected_dossiers = {f"{d.slug}.md" for d in dossiers}
    pruned: list[str] = []
    for d_, expected in ((days_dir, expected_days), (dossiers_dir, expected_dossiers)):
        if not os.path.isdir(d_):
            continue
        for name in sorted(os.listdir(d_)):
            if name.endswith(".md") and name not in expected:
                os.remove(os.path.join(d_, name))
                pruned.append(os.path.relpath(os.path.join(d_, name), root))

    return {
        "root": root,
        "days": [day for day, _ in day_summaries],
        "dossiers": [d.slug for d in dossiers],
        "counts": counts,
        "written": written,
        "pruned": pruned,
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Compile the library shelves (L-01).")
    ap.add_argument("--root", default=".", help="library root (contains library/)")
    args = ap.parse_args(argv)
    report = compile_shelves(args.root)
    print(f"days: {len(report['days'])} · dossiers: {len(report['dossiers'])} · "
          f"written: {len(report['written'])} · pruned: {len(report['pruned'])}")
    for kind, n in sorted(report["counts"].items()):
        print(f"  {kind}: {n}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())