"""Shelf + magic-book API — BUILD-LIST L-02.

The HTTP face of the compiled shelves (L-01): a registry of the nine
shelves, per-shelf paginated entries, search, and source-fetch — the
magic book's file-manager backend. Every entry carries its source
citation; every fetched page is a real file on this box (real data
only, same contract as ``library_runtime/shelves.py``).

Shelves (design: REDESIGN-20261214.md §8, taxonomy per L-01):
============  ==============================================  =========================
Shelf         Source                                          Entry kind
============  ==============================================  =========================
day-books     ``library/shelves/days/*.md``                   one page per day
dossiers      ``library/shelves/dossiers/*.md``               one page per task
conversations ``library/entries/*`` (folios)                  one per session record
mailroom      ``library/letters/*.json``                      one per letter
projects      ``library/jobs.json`` grouped into families     one per task family
study         ``library/knowledge/*.md``                      one per knowledge page
ledger        ``library/memory_records.jsonl``                one per memory event
traces        ``library/activity/*.jsonl``                    one per panel trace file
librarian     ``library/soul/**`` + the two soul documents    identity + versions
============  ==============================================  =========================

Endpoints (mounted by ``library_runtime.api.create``)::

    GET /api/shelves                              registry + counts + index.md
    GET /api/shelves/{shelf_id}                   one shelf + preview
    GET /api/shelves/{shelf_id}/entries           paginated entries, newest first
    GET /api/shelves/{shelf_id}/search?q=         metadata + file-content search
    GET /api/shelves/{shelf_id}/source?path=&line=  fetch one source file

Source-fetch is path-guarded: the resolved path must stay under the root
AND inside one of that shelf's registered sources (no ``..`` escapes, no
cross-shelf reads). ``.json`` parses, ``.jsonl`` supports ``line=N``
(1-based) for single-record fetches, text caps at ``TEXT_CAP`` chars.

Entries are cached per shelf keyed by a signature of their source
files (size + mtime), so repeat reads don't re-parse the whole tree
but any write is picked up immediately. Ordering is the record
day/time spine (no wall-clock), deterministic for L-04's contract.
"""
from __future__ import annotations

import json
import os
import re
import threading
from dataclasses import dataclass

from fastapi import APIRouter, FastAPI, Query
from fastapi.responses import JSONResponse

from . import shelves as _shelves

TEXT_CAP = 1_000_000          # max chars returned by a source fetch
JSONL_PREVIEW_CAP = 200       # max lines listed for a whole .jsonl fetch
SEARCH_FILE_CAP = 4_000_000   # bytes: largest source file search will scan
SEARCH_JML_LINE_CAP = 50_000  # lines: max per .jsonl file search will scan
SEARCH_MATCHES_CAP = 500      # matches collected before pagination
EXCERPT_RADIUS = 90


# --------------------------------------------------------------------------
# shelf registry
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class ShelfDef:
    id: str
    label: str
    description: str
    sources: tuple          # relative prefixes this shelf owns (fetch whitelist)
    builder: str            # name of the ``_entries_<builder>`` function


SHELF_DEFS: tuple[ShelfDef, ...] = (
    ShelfDef("day-books", "Day Books",
             "One page per day — the time spine. Tasks, panel activity, "
             "letters, memory events and folios, every line cited.",
             ("library/shelves/days",), "day_books"),
    ShelfDef("dossiers", "Dossiers",
             "One page per task: every occurrence cited, day pages linked "
             "both ways, latest result on the last page.",
             ("library/shelves/dossiers",), "dossiers"),
    ShelfDef("conversations", "Conversations",
             "Session folios — one illuminated volume per conversation, newest first.",
             ("library/entries",), "conversations"),
    ShelfDef("mailroom", "Mailroom",
             "Letters in and out: notes, morning letters, replies, threads.",
             ("library/letters",), "mailroom"),
    ShelfDef("projects", "Projects",
             "Durable jobs grouped into task families — the standing "
             "threads of work, with statuses and span.",
             ("library/jobs.json", "library/shelves/dossiers"), "projects"),
    ShelfDef("study", "Study",
             "Knowledge pages compiled from folios by domain.",
             ("library/knowledge",), "study"),
    ShelfDef("ledger", "Ledger",
             "The typed memory ledger — every memory event, oldest to "
             "newest on the spine, cited by line.",
             ("library/memory_records.jsonl",), "ledger"),
    ShelfDef("traces", "Traces",
             "Panel activity traces, one book per panel. Fetch a line for "
             "a single run record.",
             ("library/activity",), "traces"),
    ShelfDef("librarian", "Librarian's Own Shelf",
             "The Librarian's identity: the soul documents, the current "
             "state, and every versioned soul entry.",
             ("library/soul", "LIBRARIAN_SOUL.md", "LIBRARIAN_SELF_GUIDE.md"),
             "librarian"),
)

SHELF_BY_ID = {d.id: d for d in SHELF_DEFS}


def _entry(eid: str, title: str, kind: str, *, day: str = "", time: str = "",
           status: str = "", summary: str = "", citation: str = "",
           path: str = "", line: int | None = None, **fields) -> dict:
    e = {"id": eid, "title": title, "kind": kind, "day": day, "time": time,
         "status": status, "summary": summary, "citation": citation or path,
         "source": {"path": path, "line": line}, "fields": fields}
    return e


def _read_text(path: str) -> str:
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        return fh.read()


def _first_lines(path: str, n: int) -> list[str]:
    out: list[str] = []
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            out.append(line.rstrip("\n"))
            if len(out) >= n:
                break
    return out


def _excerpt(text: str, cap: int = 160) -> str:
    t = " ".join(str(text).split())
    return t if len(t) <= cap else t[:cap].rsplit(" ", 1)[0] + "…"


def _rel_posix(path: str, root: str) -> str:
    """Relative path with forward slashes on every platform — citations
    are a wire format, not OS paths (Windows relpath gave backslashes)."""
    return os.path.relpath(path, root).replace(os.sep, "/")


# --------------------------------------------------------------------------
# entry builders — one per shelf, newest first, deterministic ordering
# --------------------------------------------------------------------------


def _entries_day_books(root: str) -> list[dict]:
    d = os.path.join(root, _shelves.SHELVES_DIR, _shelves.DAYS_DIRNAME)
    out = []
    for name in sorted(os.listdir(d)) if os.path.isdir(d) else []:
        if not name.endswith(".md"):
            continue
        day = name[:-3]
        path = os.path.join(d, name)
        rel = _rel_posix(path, root)
        lines = _first_lines(path, 4)
        title = lines[0][2:].strip() if lines and lines[0].startswith("# ") else f"Day Book — {day}"
        counts = next((ln for ln in lines if ln.startswith("Records on this day:")), "")
        counts = counts.replace("Records on this day:", "").strip()
        out.append(_entry(day, title, "day", day=day, summary=counts,
                          path=rel))
    out.sort(key=lambda e: e["day"], reverse=True)
    return out


_DOSSIER_FAMILY_RE = re.compile(r"^- Task family: (.*)$")
_DOSSIER_OCC_RE = re.compile(r"^- Occurrences: (\d+) job\(s\) · (\S+) → (\S+)$")
_DOSSIER_STATUS_RE = re.compile(r"^- Statuses: (.*)$")


def _entries_dossiers(root: str) -> list[dict]:
    d = os.path.join(root, _shelves.SHELVES_DIR, _shelves.DOSSIERS_DIRNAME)
    out = []
    for name in sorted(os.listdir(d)) if os.path.isdir(d) else []:
        if not name.endswith(".md"):
            continue
        slug = name[:-3]
        path = os.path.join(d, name)
        rel = _rel_posix(path, root)
        lines = _first_lines(path, 8)
        title = lines[0][2:].strip() if lines and lines[0].startswith("# ") else slug
        family, occ, first_day, last_day, statuses = "", "", "", "", ""
        for ln in lines:
            m = _DOSSIER_FAMILY_RE.match(ln)
            if m:
                family = m.group(1).strip()
            m = _DOSSIER_OCC_RE.match(ln)
            if m:
                occ, first_day, last_day = m.group(1), m.group(2), m.group(3)
            m = _DOSSIER_STATUS_RE.match(ln)
            if m:
                statuses = m.group(1).strip()
        summary = " · ".join(x for x in (
            f"{occ} job(s)" if occ else "", family, statuses,
            f"{first_day} → {last_day}" if first_day else "") if x)
        out.append(_entry(slug, title, "dossier", day=last_day,
                          summary=summary, path=rel, family=family))
    out.sort(key=lambda e: (e["day"], e["id"]), reverse=True)
    return out


def _entries_conversations(root: str) -> list[dict]:
    """One volume per entry id, not one book per Markdown/JSON sidecar.

    Markdown is the reading copy when both exist. The structured sidecar stays
    available through ``fields.archival_sources``; ``source_count`` lets the
    shelf registry keep reporting the real number of files on the shelf.
    """
    grouped: dict[str, list] = {}
    for rec in _shelves.collect_entries(root):
        grouped.setdefault(rec.fields["id"], []).append(rec)

    out = []
    for eid, records in grouped.items():
        records.sort(key=lambda r: (r.fields.get("ext") != "md", r.citation))
        primary = records[0]
        f = primary.fields
        archives = [{
            "path": r.citation.split("#")[0],
            "citation": r.citation,
            "format": r.fields.get("ext", ""),
            "label": "Structured record" if r.fields.get("ext") == "json" else "Manuscript",
        } for r in records[1:]]
        status = f.get("status", "") or next(
            (r.fields.get("status", "") for r in records[1:] if r.fields.get("status")), "")
        out.append(_entry(eid, f.get("title") or eid, "folio",
                          day=primary.day, time=primary.time, status=status,
                          summary=f.get("title", ""), citation=primary.citation,
                          path=primary.citation.split("#")[0], slug=f.get("slug", ""),
                          archival_sources=archives, source_count=len(records)))
    out.sort(key=lambda e: (e["day"], e["time"], e["id"]), reverse=True)
    return out


def _entries_mailroom(root: str) -> list[dict]:
    out = []
    for r in _shelves.collect_letters(root):
        f = r.fields
        subject = f.get("subject") or ""
        out.append(_entry(
            f["id"], subject or "(no subject)", "letter", day=r.day, time=r.time,
            status=f.get("status", ""),
            summary=" · ".join(x for x in (
                f"{f.get('from', '?')} → {f.get('to', '?')}",
                f.get("letter_type", ""), subject) if x),
            citation=r.citation, path=r.citation.split("#")[0],
            thread_id=f.get("thread_id", "")))
    out.sort(key=lambda e: (e["day"], e["time"], e["id"]), reverse=True)
    return out


def _entries_projects(root: str) -> list[dict]:
    job_recs = _shelves.collect_jobs(root)
    dossiers = _shelves.build_dossiers(job_recs)
    fams: dict[str, dict] = {}
    for d in dossiers:
        fam = fams.setdefault(d.family, {"dossiers": [], "jobs": 0,
                                         "statuses": {}, "days": []})
        fam["dossiers"].append(d.slug)
        fam["jobs"] += len(d.occurrences)
        for o in d.occurrences:
            st = o.fields.get("status") or "?"
            fam["statuses"][st] = fam["statuses"].get(st, 0) + 1
            fam["days"].append(o.day)
    out = []
    for family in sorted(fams, key=lambda f: (max(fams[f]["days"]), f), reverse=True):
        fam = fams[family]
        first, last = min(fam["days"]), max(fam["days"])
        st_s = " · ".join(f"{k} {v}" for k, v in sorted(fam["statuses"].items()))
        out.append(_entry(
            f"project-{_shelves._slugify(family)}", family, "project",
            day=last,
            summary=f"{len(fam['dossiers'])} dossiers · {fam['jobs']} jobs · "
                    f"{first} → {last} · {st_s}",
            path="library/jobs.json",
            dossiers=sorted(fam["dossiers"]), job_count=fam["jobs"],
            statuses=fam["statuses"], first_day=first))
    return out


def _entries_study(root: str) -> list[dict]:
    d = os.path.join(root, "library", "knowledge")
    out = []
    for name in sorted(os.listdir(d)) if os.path.isdir(d) else []:
        path = os.path.join(d, name)
        rel = _rel_posix(path, root)
        if name.endswith(".md"):
            lines = _first_lines(path, 12)
            title = next((ln[2:].strip() for ln in lines if ln.startswith("# ")),
                         name[:-3])
            body = [ln for ln in lines[1:] if ln.strip() and not ln.startswith("#")]
            summary = _excerpt(" ".join(body), 200)
            out.append(_entry(name[:-3], title, "knowledge", summary=summary,
                              path=rel))
        elif name == "working_outline.json":
            out.append(_entry("working_outline", "Working outline (L2)",
                              "knowledge", summary="Compiled working-memory outline.",
                              path=rel))
    out.sort(key=lambda e: e["title"].lower())
    return out


def _entries_ledger(root: str) -> list[dict]:
    out = []
    for r in _shelves.collect_memory(root):
        f = r.fields
        claim = f.get("claim_key") or ""
        title = f"{f.get('op', '?')}" + (f" — `{claim}`" if claim else "")
        out.append(_entry(
            f.get("memory_id") or r.citation, _excerpt(title, 100), "memory-event",
            day=r.day, time=r.time,
            summary=_excerpt(f.get("content") or claim, 200),
            citation=r.citation, path=r.citation.split("#")[0],
            line=int(r.citation.rsplit("#L", 1)[1]) if "#L" in r.citation else None,
            op=f.get("op", ""), claim_key=claim))
    out.sort(key=lambda e: (e["day"], e["time"]), reverse=True)
    return out


def _entries_traces(root: str) -> list[dict]:
    d = os.path.join(root, "library", "activity")
    out = []
    if not os.path.isdir(d):
        return out
    for name in sorted(os.listdir(d)):
        if not name.endswith(".jsonl"):
            continue
        path = os.path.join(d, name)
        rel = _rel_posix(path, root)
        n = 0
        last: dict = {}
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                n += 1
                if line.strip():
                    try:
                        last = json.loads(line)
                    except json.JSONDecodeError:
                        last = {}
        if n == 0:
            continue
        ts = str(last.get("ts", ""))
        day, time_ = ts[:10], ts[11:19]
        panel = name[:-6]
        summary = f"{n} records"
        if ts:
            summary += f" · last {day} {time_[:5]} · {last.get('status', '?')}"
        out.append(_entry(panel, panel, "panel-trace", day=day, time=time_,
                          status=str(last.get("status", "")), summary=summary,
                          citation=f"{rel}#L{n}", path=rel, line=n,
                          records=n))
    out.sort(key=lambda e: (e["day"], e["time"], e["id"]), reverse=True)
    return out


def _soul_day_time(iso: str) -> tuple[str, str]:
    m = re.match(r"(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2}:\d{2})", str(iso))
    return (m.group(1), m.group(2)) if m else ("", "")


def _entries_librarian(root: str) -> list[dict]:
    out = []
    for rel, label in (("LIBRARIAN_SOUL.md", "Librarian soul"),
                       ("LIBRARIAN_SELF_GUIDE.md", "Librarian self guide")):
        path = os.path.join(root, rel)
        if os.path.isfile(path):
            lines = _first_lines(path, 4)
            title = next((ln[2:].strip() for ln in lines if ln.startswith("# ")), label)
            out.append(_entry(rel, title, "soul-doc", summary=label, path=rel))
    cur = os.path.join(root, "library", "soul", "current.json")
    if os.path.isfile(cur):
        try:
            L = json.loads(_read_text(cur))
        except (json.JSONDecodeError, OSError):
            L = {}
        day, time_ = _soul_day_time(L.get("updated_at", ""))
        out.append(_entry("current", "Current identity state", "soul-state",
                          day=day, time=time_,
                          status=str(L.get("phase", "")),
                          summary=_excerpt(L.get("last_step") or L.get("phase") or "", 160),
                          path="library/soul/current.json",
                          identity_sha256=str(L.get("identity_sha256", ""))[:16]))
    ed = os.path.join(root, "library", "soul", "entries")
    if os.path.isdir(ed):
        for name in sorted(os.listdir(ed)):
            if not name.endswith(".current.json"):
                continue
            path = os.path.join(ed, name)
            rel = _rel_posix(path, root)
            try:
                L = json.loads(_read_text(path))
            except (json.JSONDecodeError, OSError):
                continue
            eid = str(L.get("entry_id") or name)
            day, time_ = _soul_day_time(L.get("updated_at", ""))
            out.append(_entry(
                eid, f"Soul entry {eid[:12]}", "soul-entry", day=day, time=time_,
                status=str(L.get("phase", "")),
                summary=_excerpt(L.get("last_step") or L.get("phase") or "", 160),
                path=rel, location=str(L.get("location", ""))))
    out.sort(key=lambda e: (e["day"], e["time"], e["id"]), reverse=True)
    return out


_BUILDERS = {
    "day_books": _entries_day_books,
    "dossiers": _entries_dossiers,
    "conversations": _entries_conversations,
    "mailroom": _entries_mailroom,
    "projects": _entries_projects,
    "study": _entries_study,
    "ledger": _entries_ledger,
    "traces": _entries_traces,
    "librarian": _entries_librarian,
}


_ENTRIES_CACHE: dict = {}
_ENTRIES_CACHE_LOCK = threading.Lock()


def _shelf_signature(root: str, shelf: ShelfDef) -> tuple:
    """(relpath, size, mtime_ns) for every file under the shelf's sources.

    Stat-only: walking the tree is cheap compared to re-parsing every
    folio, and any content write changes size and/or mtime_ns, so the
    cache can never serve a stale entry list across a write.
    """
    parts: list = []
    for prefix in shelf.sources:
        p = os.path.join(root, prefix)
        if os.path.isfile(p):
            try:
                st = os.stat(p)
                parts.append((prefix, st.st_size, st.st_mtime_ns))
            except OSError:
                parts.append((prefix, None, None))
        elif os.path.isdir(p):
            for dirpath, dirnames, filenames in os.walk(p):
                dirnames.sort()
                for name in sorted(filenames):
                    fp = os.path.join(dirpath, name)
                    try:
                        st = os.stat(fp)
                    except OSError:
                        continue
                    parts.append((_rel_posix(fp, root), st.st_size, st.st_mtime_ns))
        else:
            parts.append((prefix, None, None))
    return tuple(parts)


def shelf_entries(root: str, shelf_id: str) -> list[dict]:
    """All entries of one shelf, newest first.

    Cached by source signature (see ``_shelf_signature``); returns
    per-entry copies so callers can't mutate the cached list.
    """
    d = SHELF_BY_ID.get(shelf_id)
    if d is None:
        raise KeyError(shelf_id)
    sig = _shelf_signature(root, d)
    key = (os.path.realpath(root), shelf_id)
    with _ENTRIES_CACHE_LOCK:
        hit = _ENTRIES_CACHE.get(key)
        if hit is not None and hit[0] == sig:
            return [dict(e) for e in hit[1]]
    entries = _BUILDERS[d.builder](root)
    with _ENTRIES_CACHE_LOCK:
        _ENTRIES_CACHE[key] = (sig, entries)
    return [dict(e) for e in entries]


# --------------------------------------------------------------------------
# search
# --------------------------------------------------------------------------


def _window(text: str, pos: int) -> str:
    lo = max(0, pos - EXCERPT_RADIUS)
    hi = min(len(text), pos + EXCERPT_RADIUS + len("…"))
    pre = "…" if lo > 0 else ""
    suf = "…" if hi < len(text) else ""
    return pre + " ".join(text[lo:hi].split()) + suf


_SCAN_CACHE: dict = {}  # (path, size, mtime_ns) -> lowered content lines
_SCAN_CACHE_LOCK = threading.Lock()
_SCAN_CACHE_MAX_FILES = 32


def _scan_file(path: str, q: str) -> tuple[int | None, str]:
    """First match in a source file -> (line number or None, excerpt).

    Lowered content is cached per file, keyed on path+size+mtime_ns. The
    ledger shelf cites memory_records.jsonl once per memory record, so an
    uncached search re-read the whole file for every entry: one query
    scanned ~3.4 GB, saturated the GIL and held the chat lock for minutes
    (observed 2026-12-19: a stuck search wedged every later message and
    the Librarian appeared not to respond). An append or edit changes
    size/mtime, so the next search rescans. Excerpts are taken from the
    lowered text; callers pass an already-lowered query.
    """
    try:
        size = os.path.getsize(path)
    except OSError:
        return None, ""
    if size > SEARCH_FILE_CAP:
        return None, ""
    try:
        st = os.stat(path)
    except OSError:
        return None, ""
    jsonl = path.endswith(".jsonl")
    key = (path, st.st_size, st.st_mtime_ns)
    with _SCAN_CACHE_LOCK:
        data = _SCAN_CACHE.get(key)
        if data is None:
            data = []
            try:
                if jsonl:
                    with open(path, "r", encoding="utf-8", errors="replace") as fh:
                        for line in fh:
                            if len(data) >= SEARCH_JML_LINE_CAP:
                                break
                            data.append(line.rstrip("\n").lower())
                else:
                    with open(path, "r", encoding="utf-8", errors="replace") as fh:
                        data.append(fh.read().lower())
            except OSError:
                return None, ""
            _SCAN_CACHE[key] = data
            while len(_SCAN_CACHE) > _SCAN_CACHE_MAX_FILES:
                _SCAN_CACHE.pop(next(iter(_SCAN_CACHE)))
    if jsonl:
        for lineno, line in enumerate(data, 1):
            pos = line.find(q)
            if pos >= 0:
                return lineno, _window(line, pos)
        return None, ""
    pos = data[0].find(q)
    if pos < 0:
        return None, ""
    return None, _window(data[0], pos)


def search_shelf(root: str, shelf_id: str, query: str,
                 page: int = 1, limit: int = 25) -> dict:
    q = query.strip().lower()
    entries = shelf_entries(root, shelf_id)
    matches: list[dict] = []
    for e in entries:
        if len(matches) >= SEARCH_MATCHES_CAP:
            break
        hay = " ".join([e["title"], e["summary"], e["citation"],
                        json.dumps(e["fields"], default=str)]).lower()
        line, excerpt = None, ""
        src = e["source"]["path"]
        citation = e["citation"]
        sources = [(src, citation)] + [
            (a.get("path", ""), a.get("citation", a.get("path", "")))
            for a in e.get("fields", {}).get("archival_sources", [])]
        for source_path, source_citation in sources:
            if not source_path:
                continue
            line, excerpt = _scan_file(os.path.join(root, source_path), q)
            if excerpt:
                src, citation = source_path, source_citation
                break
        if q in hay or excerpt:
            m = dict(e)
            m["excerpt"] = excerpt
            m["match_citation"] = f"{src}#L{line}" if line and src else citation
            matches.append(m)
    total = len(matches)
    pages = max(1, -(-total // limit))
    start = (page - 1) * limit
    return {"shelf": shelf_id, "query": query, "total": total, "page": page,
            "pages": pages, "limit": limit, "matches": matches[start:start + limit]}


GLOBAL_SEARCH_PER_SHELF = 10


def search_all(root: str, query: str, per_shelf: int = GLOBAL_SEARCH_PER_SHELF) -> dict:
    """F5 — one query across every shelf, fanned out in parallel.

    Each shelf contributes up to ``per_shelf`` matches (tagged with its id
    and label so the reading area can open the volume in the right place).
    """
    from concurrent.futures import ThreadPoolExecutor

    def run(d: ShelfDef) -> dict:
        try:
            r = search_shelf(root, d.id, query, page=1, limit=per_shelf)
        except Exception:
            return {"shelf": d.id, "shelf_name": d.label, "total": 0, "matches": []}
        matches = [dict(m, shelf=d.id, shelf_name=d.label) for m in r.get("matches", [])]
        return {"shelf": d.id, "shelf_name": d.label, "total": r.get("total", 0),
                "matches": matches}

    with ThreadPoolExecutor(max_workers=len(SHELF_DEFS)) as ex:
        results = list(ex.map(run, SHELF_DEFS))
    return {
        "query": query,
        "total": sum(r["total"] for r in results),
        "results": results,
    }


# --------------------------------------------------------------------------
# source fetch (the magic book's file manager)
# --------------------------------------------------------------------------


def _source_allowed(root: str, shelf: ShelfDef, rel: str) -> bool:
    rel_n = os.path.normpath(rel)
    for prefix in shelf.sources:
        prefix_n = os.path.normpath(prefix)
        if rel_n == prefix_n or rel_n.startswith(prefix_n + os.sep):
            full = os.path.realpath(os.path.join(root, rel_n))
            return full == os.path.realpath(root) or full.startswith(
                os.path.realpath(root) + os.sep)
    return False


def fetch_source(root: str, shelf_id: str, rel: str,
                 line: int | None = None) -> dict:
    """Fetch one source file of a shelf. Returns a response dict; raises
    ``_SourceError(status, message)`` on rejection."""
    shelf = SHELF_BY_ID[shelf_id]
    rel = (rel or "").strip().replace("\\", "/")
    if not rel or rel.startswith("/") or ".." in rel.split("/"):
        raise _SourceError(400, "path must be a relative library path")
    rel_os = os.path.normpath(rel)
    if not _source_allowed(root, shelf, rel_os):
        raise _SourceError(403, f"{rel_os} is not a source of the "
                                f"{shelf.label} shelf")
    full = os.path.join(root, rel_os)
    if not os.path.isfile(full):
        raise _SourceError(404, f"no such file: {rel_os}")
    # Citations/paths are a wire format: forward slashes on every OS.
    rel_n = rel_os.replace(os.sep, "/")
    citation = rel_n
    if rel_n.endswith(".json"):
        try:
            data = json.loads(_read_text(full))
        except (json.JSONDecodeError, OSError) as exc:
            raise _SourceError(500, f"unreadable json: {exc}")
        return {"shelf": shelf_id, "path": rel_n, "citation": citation,
                "format": "json", "data": data}
    if rel_n.endswith(".jsonl"):
        lines: list[str] = []
        total = 0
        with open(full, "r", encoding="utf-8", errors="replace") as fh:
            for raw in fh:
                total += 1
                if line is not None:
                    if total == line:
                        lines.append(raw.rstrip("\n"))
                elif len(lines) < JSONL_PREVIEW_CAP:
                    lines.append(raw.rstrip("\n"))
        if line is not None:
            if total < line or not lines:
                raise _SourceError(404, f"{rel_n} has {total} lines, asked "
                                        f"for line {line}")
            citation = f"{rel_n}#L{line}"
            try:
                record = json.loads(lines[0])
            except json.JSONDecodeError:
                record = None
            return {"shelf": shelf_id, "path": rel_n, "citation": citation,
                    "format": "jsonl_line", "line": line, "record": record,
                    "raw": lines[0], "total_lines": total}
        return {"shelf": shelf_id, "path": rel_n, "citation": citation,
                "format": "jsonl", "lines": lines, "total_lines": total,
                "truncated": total > len(lines)}
    text = _read_text(full)
    truncated = len(text) > TEXT_CAP
    return {"shelf": shelf_id, "path": rel_n, "citation": citation,
            "format": "text", "text": text[:TEXT_CAP], "truncated": truncated}


class _SourceError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


# --------------------------------------------------------------------------
# router
# --------------------------------------------------------------------------


def _shelf_json(d: ShelfDef, count: int | None = None) -> dict:
    out = {"id": d.id, "label": d.label, "description": d.description,
           "sources": list(d.sources)}
    if count is not None:
        out["count"] = count
    return out


def _shelf_count(d: ShelfDef, entries: list[dict]) -> int:
    """Registry counts remain source counts; pagination uses volume counts."""
    if d.id == "conversations":
        return sum(int(e.get("fields", {}).get("source_count", 1)) for e in entries)
    return len(entries)


def make_shelf_router(root: str) -> APIRouter:
    root = os.path.realpath(root)
    router = APIRouter()

    def _page_params(page: int = Query(1, ge=1),
                     limit: int = Query(25, ge=1, le=200)):
        return page, limit

    @router.get("/api/shelves")
    def shelves_list():
        shelves = []
        for d in SHELF_DEFS:
            try:
                entries = shelf_entries(root, d.id)
                n = _shelf_count(d, entries)
            except (OSError, KeyError):
                n = 0
            shelves.append(_shelf_json(d, n))
        index_path = os.path.join(root, _shelves.SHELVES_DIR, "index.md")
        index_md = None
        if os.path.isfile(index_path):
            try:
                index_md = _read_text(index_path)
            except OSError:
                index_md = None
        return {"shelves": shelves, "index_markdown": index_md}

    @router.get("/api/shelves/{shelf_id}")
    def shelf_detail(shelf_id: str):
        d = SHELF_BY_ID.get(shelf_id)
        if d is None:
            return JSONResponse({"error": f"unknown shelf: {shelf_id}"}, 404)
        entries = shelf_entries(root, shelf_id)
        return {"shelf": _shelf_json(d, _shelf_count(d, entries)),
                "preview": entries[:5]}

    @router.get("/api/shelves/{shelf_id}/entries")
    def shelf_entries_route(shelf_id: str,
                            page: int = Query(1, ge=1),
                            limit: int = Query(25, ge=1, le=200),
                            day: str = Query("", description="Filter entries by day (YYYY-MM-DD)")):
        d = SHELF_BY_ID.get(shelf_id)
        if d is None:
            return JSONResponse({"error": f"unknown shelf: {shelf_id}"}, 404)
        entries = shelf_entries(root, shelf_id)
        if day:
            entries = [e for e in entries if e.get("day") == day]
        total = len(entries)
        pages = max(1, -(-total // limit))
        start = (page - 1) * limit
        return {"shelf": _shelf_json(d, _shelf_count(d, entries)),
                "total": total, "source_total": _shelf_count(d, entries),
                "page": page, "pages": pages, "limit": limit,
                "day": day or None,
                "entries": entries[start:start + limit]}

    @router.get("/api/shelves/{shelf_id}/days")
    def shelf_days(shelf_id: str):
        """Return sorted unique days (YYYY-MM-DD) that have entries on this shelf."""
        d = SHELF_BY_ID.get(shelf_id)
        if d is None:
            return JSONResponse({"error": f"unknown shelf: {shelf_id}"}, 404)
        entries = shelf_entries(root, shelf_id)
        day_set = {e.get("day") for e in entries if e.get("day")}
        days = sorted(day_set, reverse=True)
        return {"shelf": shelf_id, "days": days}

    @router.get("/api/shelves/{shelf_id}/search")
    def shelf_search(shelf_id: str, q: str = "",
                     page: int = Query(1, ge=1),
                     limit: int = Query(25, ge=1, le=200)):
        d = SHELF_BY_ID.get(shelf_id)
        if d is None:
            return JSONResponse({"error": f"unknown shelf: {shelf_id}"}, 404)
        if not q.strip():
            return JSONResponse({"error": "search needs ?q="}, 400)
        return search_shelf(root, shelf_id, q, page=page, limit=limit)

    @router.get("/api/search")
    def global_search(q: str = ""):
        # F5 — one search box across all nine shelves.
        if not q.strip():
            return JSONResponse({"error": "search needs ?q="}, 400)
        return search_all(root, q)

    @router.get("/api/shelves/{shelf_id}/source")
    def shelf_source(shelf_id: str, path: str = "",
                     line: int | None = Query(None, ge=1)):
        d = SHELF_BY_ID.get(shelf_id)
        if d is None:
            return JSONResponse({"error": f"unknown shelf: {shelf_id}"}, 404)
        try:
            return fetch_source(root, shelf_id, path, line=line)
        except _SourceError as exc:
            return JSONResponse({"error": exc.message}, exc.status)

    return router


def mount_shelves(app: FastAPI, root: str) -> None:
    """Attach the shelf/magic-book API to a Library app."""
    app.include_router(make_shelf_router(root))