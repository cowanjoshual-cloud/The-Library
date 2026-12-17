"""Shelf + magic-book API (BUILD-LIST L-02).

Fixture-root tests for the nine-shelf registry, paginated entries,
search, and the guarded source fetch — plus a real-data pass over the
compiled shelves on this box (skipped when ``library/shelves/days``
is absent, e.g. a fresh clone that never compiled).
"""
import datetime
import json
import os
import shutil
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from library_runtime import shelves
from library_runtime.shelf_api import SHELF_DEFS, make_shelf_router

REPO_ROOT = Path(__file__).resolve().parents[1]


def _epoch(y, mo, d, hh=12, mm=0):
    return datetime.datetime(y, mo, d, hh, mm).timestamp()


def _write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def _fixture(root):
    """A miniature library tree with real-shaped records, then compiled."""
    lib = os.path.join(root, "library")

    act = [
        {"ts": "2026-12-13T10:00:00", "panel": "coding", "caller": "librarian",
         "status": "success", "duration_ms": 400, "input": "{}", "output": "{}"},
        {"ts": "2026-12-13T11:00:00", "panel": "coding", "caller": "gui",
         "status": "success", "duration_ms": 500, "input": "{}", "output": "{}"},
        {"ts": "2026-12-14T09:30:00", "panel": "coding", "caller": "librarian",
         "status": "error", "duration_ms": 600, "input": "{}", "output": "{}"},
    ]
    _write(os.path.join(lib, "activity", "coding.jsonl"),
           "".join(json.dumps(r) + "\n" for r in act))
    _write(os.path.join(lib, "activity", "search_panel.jsonl"),
           json.dumps({"ts": "2026-12-13T12:00:00", "panel": "search_panel",
                       "caller": "router", "status": "success"}) + "\n")

    jobs = {
        "aaaa1111": {
            "id": "aaaa1111", "panel": "librarian", "owner": "idle",
            "payload": {"text": "Idle initiative 2026-12-13. Measure the "
                                "current memory system using the archivist "
                                "evaluate action."},
            "status": "done", "created": _epoch(2026, 12, 13, 10),
            "updated": _epoch(2026, 12, 13, 11),
            "result": {"final_answer": "Measured: 242 tests green.",
                       "steps_count": 30,
                       "entry_id": "entry_20261213_100000_hey_there_im_researching"},
            "attempts": 1,
        },
        "bbbb2222": {
            "id": "bbbb2222", "panel": "librarian", "owner": "jarvis",
            "payload": {"text": "Review the Library Annex proposal on the "
                                "review branch."},
            "status": "done", "created": _epoch(2026, 12, 14, 9),
            "updated": _epoch(2026, 12, 14, 10),
            "result": {"final_answer": "Annex proposal accepted.",
                       "steps_count": 12},
            "attempts": 1,
        },
    }
    _write(os.path.join(lib, "jobs.json"), json.dumps({"jobs": jobs}))

    _write(os.path.join(lib, "letters", "letter_l1.json"), json.dumps({
        "id": "L1", "letter_type": "note", "from": "Josh", "to": "Librarian",
        "subject": "Morning letter grounding", "status": "delivered",
        "created_at": "2026-12-13T08:00:00", "thread_id": "",
        "body": "Ground the letters in real facts. The zeppelin anecdote "
                "must cite a record."}))
    _write(os.path.join(lib, "letters", "letter_l2.json"), json.dumps({
        "id": "L2", "letter_type": "reply", "from": "Librarian", "to": "Operator",
        "subject": "Re: Morning letter grounding", "status": "delivered",
        "created_at": "2026-12-14T07:30:00", "thread_id": "L1",
        "body": "Grounded. Every claim now cites."}))

    mem = [
        {"at": "2026-12-13T12:00:00", "op": "add", "memory_id": "m1",
         "record": {"claim_key": "operator-main-machine",
                    "content": "The operator machine is workstation-1."}},
        {"at": "2026-12-14T06:00:00", "op": "change", "memory_id": "m2",
         "record": {"claim_key": "library-brain",
                    "content": "The library brain is local Q8."}},
    ]
    _write(os.path.join(lib, "memory_records.jsonl"),
           "".join(json.dumps(r) + "\n" for r in mem))

    _write(os.path.join(lib, "entries",
                         "entry_20261213_100000_hey_there_im_researching.md"),
           "# Hey there, I'm researching\n\nA folio about magnetic tape "
           "archives and slow memory.\n")
    _write(os.path.join(lib, "entries",
                         "entry_20261214_090000_for_the_librarian_from_operator.md"),
           "# For the Librarian from Operator\n\nFiled work for the Librarian.\n")

    _write(os.path.join(lib, "knowledge", "conversation.md"),
           "# Conversation\n\nFolios compiled by domain. Magnetic tape "
           "metaphors included.\n")

    _write(os.path.join(lib, "soul", "current.json"), json.dumps({
        "entry_id": "c" * 64, "location": "front desk", "phase": "managing",
        "next_need": "nothing", "last_step": "compiled the shelves",
        "identity_sha256": "d" * 64, "updated_at": "2026-12-14T09:00:00"}))
    _write(os.path.join(lib, "soul", "entries", "a" * 64 + ".current.json"),
           json.dumps({
               "entry_id": "a" * 64, "location": "office", "phase": "deep work",
               "next_need": "review", "last_step": "reviewed the annex",
               "identity_sha256": "e" * 64, "updated_at": "2026-12-13T13:00:00"}))

    _write(os.path.join(root, "LIBRARIAN_SOUL.md"),
           "# The Librarian's Soul\n\nFully open, fully traceable.\n")

    shelves.compile_shelves(root)
    return root


def _client(root):
    app = FastAPI()
    app.include_router(make_shelf_router(root))
    return TestClient(app)


@pytest.fixture()
def lib_root(tmp_path):
    root = str(tmp_path)
    _fixture(root)
    return root


@pytest.fixture()
def client(lib_root):
    return _client(lib_root)


# ---------------------------------------------------------------- registry


def test_registry_lists_nine_shelves(client):
    r = client.get("/api/shelves")
    assert r.status_code == 200
    d = r.json()
    ids = [s["id"] for s in d["shelves"]]
    assert ids == ["day-books", "dossiers", "conversations", "mailroom",
                   "projects", "study", "ledger", "traces", "librarian"]
    assert len(SHELF_DEFS) == 9
    for s in d["shelves"]:
        assert s["label"] and s["description"] and s["sources"]
        assert s["count"] >= 0
    assert "# The Shelves" in d["index_markdown"]


def test_detail_and_unknown_shelf(client):
    r = client.get("/api/shelves/day-books")
    assert r.status_code == 200
    d = r.json()
    assert d["shelf"]["count"] >= 1
    assert isinstance(d["preview"], list)
    assert client.get("/api/shelves/nope").status_code == 404
    assert client.get("/api/shelves/nope/entries").status_code == 404
    assert client.get("/api/shelves/nope/search?q=x").status_code == 404


# --------------------------------------------------------------- entries


def test_entries_pagination_newest_first(client):
    r = client.get("/api/shelves/day-books/entries")
    d = r.json()
    assert d["total"] == 2
    days = [e["day"] for e in d["entries"]]
    assert days == ["2026-12-14", "2026-12-13"]
    r = client.get("/api/shelves/day-books/entries", params={"limit": 1})
    d = r.json()
    assert d["pages"] == 2 and len(d["entries"]) == 1
    assert d["entries"][0]["day"] == "2026-12-14"
    r = client.get("/api/shelves/day-books/entries",
                   params={"limit": 1, "page": 2})
    assert r.json()["entries"][0]["day"] == "2026-12-13"


def test_entries_limit_validation(client):
    assert client.get("/api/shelves/day-books/entries",
                      params={"limit": 500}).status_code == 422
    assert client.get("/api/shelves/day-books/entries",
                      params={"page": 0}).status_code == 422


def test_conversations_entries(client):
    d = client.get("/api/shelves/conversations/entries").json()
    assert d["total"] == 2
    titles = [e["title"] for e in d["entries"]]
    assert titles[0] == "For the Librarian from Operator"
    e = d["entries"][1]
    assert e["citation"] == ("library/entries/"
                             "entry_20261213_100000_hey_there_im_researching.md")
    assert e["source"]["path"] == e["citation"]


def test_mailroom_entries(client):
    d = client.get("/api/shelves/mailroom/entries").json()
    assert d["total"] == 2
    assert d["entries"][0]["title"] == "Re: Morning letter grounding"
    assert "Josh → Librarian" in d["entries"][1]["summary"]
    assert d["entries"][1]["fields"]["thread_id"] == ""


def test_projects_grouped_by_family(client):
    d = client.get("/api/shelves/projects/entries").json()
    fams = {e["title"]: e for e in d["entries"]}
    assert set(fams) == {"idle initiative", "jarvis job"}
    idle = fams["idle initiative"]
    assert idle["fields"]["job_count"] == 1
    assert idle["fields"]["dossiers"] and idle["citation"] == "library/jobs.json"
    assert "done" in idle["summary"]


def test_study_entries(client):
    d = client.get("/api/shelves/study/entries").json()
    assert d["total"] == 1
    assert d["entries"][0]["title"] == "Conversation"
    assert "Magnetic tape" in d["entries"][0]["summary"]


def test_ledger_entries(client):
    d = client.get("/api/shelves/ledger/entries").json()
    assert d["total"] == 2
    assert d["entries"][0]["fields"]["op"] == "change"
    assert d["entries"][1]["fields"]["claim_key"] == "operator-main-machine"
    assert d["entries"][1]["source"]["line"] is not None


def test_traces_entries(client):
    d = client.get("/api/shelves/traces/entries").json()
    by_id = {e["id"]: e for e in d["entries"]}
    assert set(by_id) == {"coding", "search_panel"}
    coding = by_id["coding"]
    assert coding["fields"]["records"] == 3
    assert coding["citation"] == "library/activity/coding.jsonl#L3"
    assert coding["status"] == "error"          # last record wins
    assert by_id["search_panel"]["fields"]["records"] == 1


def test_librarian_entries(client):
    d = client.get("/api/shelves/librarian/entries").json()
    kinds = {e["kind"] for e in d["entries"]}
    assert {"soul-doc", "soul-state", "soul-entry"} <= kinds
    assert d["entries"][0]["day"] == "2026-12-14"   # current state is newest


# ---------------------------------------------------------------- search


def test_search_by_title(client):
    d = client.get("/api/shelves/mailroom/search",
                   params={"q": "morning letter"}).json()
    assert d["total"] >= 1
    assert any("Morning letter grounding" in m["title"] for m in d["matches"])


def test_search_file_content(client):
    d = client.get("/api/shelves/mailroom/search",
                   params={"q": "zeppelin"}).json()
    assert d["total"] == 1
    m = d["matches"][0]
    assert "zeppelin" in m["excerpt"]
    assert m["match_citation"] == "library/letters/letter_l1.json"
    # metadata match carries the entry citation
    d = client.get("/api/shelves/study/search",
                   params={"q": "conversation"}).json()
    assert d["total"] == 1
    assert d["matches"][0]["match_citation"].endswith(".md")


def test_search_jsonl_line_citation(client):
    d = client.get("/api/shelves/traces/search",
                   params={"q": "09:30:00"}).json()
    assert d["total"] == 1
    assert d["matches"][0]["match_citation"] == "library/activity/coding.jsonl#L3"


def test_search_empty_query(client):
    assert client.get("/api/shelves/mailroom/search",
                      params={"q": "  "}).status_code == 400


# --------------------------------------------------------------- sources


def test_source_text_page(client):
    d = client.get("/api/shelves/day-books/source",
                   params={"path": "library/shelves/days/2026-12-13.md"}).json()
    assert d["format"] == "text"
    assert "Day Book" in d["text"]
    assert d["citation"] == "library/shelves/days/2026-12-13.md"


def test_source_json(client):
    d = client.get("/api/shelves/mailroom/source",
                   params={"path": "library/letters/letter_l1.json"}).json()
    assert d["format"] == "json"
    assert d["data"]["id"] == "L1"


def test_source_jsonl_line(client):
    d = client.get("/api/shelves/traces/source",
                   params={"path": "library/activity/coding.jsonl",
                           "line": 2}).json()
    assert d["format"] == "jsonl_line"
    assert d["record"]["status"] == "success"
    assert d["total_lines"] == 3
    assert d["citation"] == "library/activity/coding.jsonl#L2"


def test_source_jsonl_preview_capped(client):
    d = client.get("/api/shelves/traces/source",
                   params={"path": "library/activity/coding.jsonl"}).json()
    assert d["format"] == "jsonl"
    assert len(d["lines"]) == 3 and d["truncated"] is False


def test_source_errors(client):
    base = "/api/shelves/day-books/source"
    r = client.get(base, params={"path": "../outside.md"})
    assert r.status_code == 400
    # valid file, wrong shelf's source
    r = client.get(base, params={"path": "library/jobs.json"})
    assert r.status_code == 403
    r = client.get(base, params={"path": "library/entries/"
                                      "entry_20261213_100000_hey_there_im_researching.md"})
    assert r.status_code == 403
    # right shelf, missing file
    r = client.get(base, params={"path": "library/shelves/days/1999-01-01.md"})
    assert r.status_code == 404
    # line out of range
    r = client.get("/api/shelves/traces/source",
                   params={"path": "library/activity/coding.jsonl",
                           "line": 99})
    assert r.status_code == 404


def test_empty_shelf_shape(tmp_path):
    root = str(tmp_path)
    _fixture(root)
    shutil.rmtree(os.path.join(root, "library", "letters"))
    c = _client(root)
    d = c.get("/api/shelves/mailroom/entries").json()
    assert d["total"] == 0 and d["entries"] == [] and d["pages"] == 1


# ------------------------------------------------------------- real data


@pytest.mark.skipif(
    not (REPO_ROOT / "library" / "shelves" / "days").is_dir(),
    reason="compiled shelves not present on this box")
def test_real_compiled_data():
    c = _client(str(REPO_ROOT))
    d = c.get("/api/shelves").json()
    counts = {s["id"]: s["count"] for s in d["shelves"]}
    assert counts["day-books"] >= 1
    # Sanity check that real entries compiled, not a volume target: this box
    # keeps ~50 live folios (older ones archive to library/archive_cold), and
    # the >= 100 threshold failed on legitimately quiet days.
    assert counts["conversations"] >= 25
    assert counts["mailroom"] >= 1
    assert counts["traces"] >= 5
    assert counts["librarian"] >= 2

    days = c.get("/api/shelves/day-books/entries", params={"limit": 1}).json()
    page = days["entries"][0]
    src = c.get("/api/shelves/day-books/source",
                params={"path": page["source"]["path"]}).json()
    assert src["format"] == "text" and "Day Book" in src["text"]

    dossier = c.get("/api/shelves/dossiers/entries",
                    params={"limit": 1}).json()["entries"][0]
    assert dossier["summary"]
    jobs = c.get("/api/shelves/projects/entries").json()
    assert jobs["total"] >= 1


def test_shelf_entries_cache_invalidates_on_write(tmp_path):
    """The mtime/size signature cache must never serve a stale list
    across a write (2026-12-15 code upgrades)."""
    from library_runtime.shelf_api import shelf_entries

    _fixture(str(tmp_path))
    first = shelf_entries(str(tmp_path), "traces")
    coding_first = next(e for e in first if e["id"] == "coding")
    assert "3 records" in coding_first["summary"]

    # Cached: identical result, and mutating the returned copy must not
    # poison the cache.
    again = shelf_entries(str(tmp_path), "traces")
    assert again == first
    again[0]["title"] = "mutated"
    assert shelf_entries(str(tmp_path), "traces")[0]["title"] != "mutated"

    # A write changes the signature -> fresh entries.
    trace_path = tmp_path / "library" / "activity" / "coding.jsonl"
    with open(trace_path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"ts": "2026-12-15T08:00:00", "panel": "coding",
                             "caller": "gui", "status": "success"}) + "\n")
    refreshed = shelf_entries(str(tmp_path), "traces")
    coding_after = next(e for e in refreshed if e["id"] == "coding")
    assert "4 records" in coding_after["summary"]