"""Shelves compiler (BUILD-LIST L-01) — the human-readable face of memory.

Day pages (time spine), task dossiers (cross-linked both ways), and the
citation contract: every ``↪ library/...`` line in the compiled output
must resolve to a real source record. Determinism matters for L-04's
overnight pass — same records in, same bytes out.
"""
import datetime
import hashlib
import json
import os

from library_runtime import shelves


def _epoch(y, mo, d, hh=12, mm=0):
    return datetime.datetime(y, mo, d, hh, mm).timestamp()


def _write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def _read(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def _measure_job(jid, day, status, answer, steps=40):
    y, mo, d = (int(x) for x in day.split("-"))
    return {
        "id": jid, "panel": "librarian", "owner": "idle",
        "payload": {"text": f"Idle initiative {day}. Measure the current memory "
                            f"system using the archivist evaluate action.", "model": None},
        "status": status, "created": _epoch(y, mo, d, 10), "updated": _epoch(y, mo, d, 11),
        "result": {"final_answer": answer, "steps_count": steps,
                   "entry_id": f"entry_{day.replace('-', '')}_090500_measure_the_memory"},
        "attempts": 1,
    }


def _fixture(root):
    """A miniature library tree with real-shaped records on two days."""
    lib = os.path.join(root, "library")
    act13 = [
        {"ts": "2026-12-13T10:51:24", "panel": "coding", "caller": "librarian",
         "input": "{}", "output": "{}", "status": "success", "duration_ms": 412},
        {"ts": "2026-12-13T23:59:01", "panel": "coding", "caller": "direct",
         "input": "{}", "output": None, "status": "error", "duration_ms": None},
    ]
    act14 = [
        {"ts": "2026-12-14T08:00:00", "panel": "letters", "caller": "librarian",
         "input": "{}", "output": "{}", "status": "success", "duration_ms": 10},
    ]
    _write(os.path.join(lib, "activity", "coding.jsonl"),
           "\n".join(json.dumps(r) for r in act13) + "\n")
    _write(os.path.join(lib, "activity", "letters.jsonl"),
           json.dumps(act14[0]) + "\n")

    jobs = {
        "aaaa1111": _measure_job("aaaa1111", "2026-12-13", "failed",
                                 "Review limit reached. Work was not accepted.", 58),
        "bbbb2222": _measure_job("bbbb2222", "2026-12-14", "done",
                                 "## Memory Evaluation\n- source@1: 6/20"),
        "cccc3333": {
            "id": "cccc3333", "panel": "librarian", "owner": "jarvis",
            "payload": {"text": "FOR THE LIBRARIAN FROM OPERATOR (via primary-node-Hermes): "
                                "Review the Library Annex proposal and file a verdict.",
                        "model": None},
            "status": "done", "created": _epoch(2026, 12, 14, 11),
            "updated": _epoch(2026, 12, 14, 12),
            "result": {"final_answer": "VERDICT: ACCEPT", "steps_count": 12},
            "attempts": 1},
        "dddd4444": {
            "id": "dddd4444", "panel": "librarian", "owner": "jarvis",
            "payload": {"text": "FOR THE LIBRARIAN FROM OPERATOR (via primary-node-Hermes) - "
                                "REFILED annex review, job cccc3333 (refiled)",
                        "model": None},
            "status": "done", "created": _epoch(2026, 12, 14, 12),
            "updated": _epoch(2026, 12, 14, 13),
            "result": {"final_answer": "VERDICT: ACCEPT (re-filed)", "steps_count": 9},
            "attempts": 1},
    }
    _write(os.path.join(lib, "jobs.json"), json.dumps({"jobs": jobs}, indent=1))

    _write(os.path.join(lib, "letters", "letter_20261213_205649_493e9a.json"),
           json.dumps({
               "id": "letter_20261213_205649_493e9a", "letter_type": "letter",
               "from": "Operator", "to": "Librarian",
               "subject": "A letter to test the mailbox", "status": "archived",
               "created_at": "2026-12-13T20:56:49.498110",
               "thread_id": "thread_x", "reply_to": [], "replied_by": None}))

    mem = [
        {"at": "2026-12-14T06:57:24.416950+00:00", "event_id": "e1", "op": "propose",
         "record": {"claim_key": "library.queue.item8.probe",
                    "content": "Queue item-8 verification probe.", "id": "m1"}},
        {"at": "2026-12-14T06:57:24.423988+00:00", "event_id": "e2", "op": "confirm",
         "memory_id": "m1"},
    ]
    _write(os.path.join(lib, "memory_records.jsonl"),
           "\n".join(json.dumps(r) for r in mem) + "\n")

    _write(os.path.join(lib, "entries", "entry_20261214_090500_measure_the_memory.md"),
           "# 📚 Library Folio: Measure The Memory\n\nbody\n")
    _write(os.path.join(lib, "entries", "entry_20261213_101500_crypto_price.md"),
           "# 📚 Library Folio: Crypto Price\n\nbody\n")
    _write(os.path.join(lib, "entries", "entry_20261213_103000_json_folio.json"),
           json.dumps({"id": "entry_20261213_103000_json_folio",
                       "title": "Idle Initiative Measure (json folio)",
                       "status": "failed", "created_at": "2026-12-13T10:30:00"}))
    return root


def _all_shelf_text(root):
    out = []
    base = os.path.join(root, "library", "shelves")
    for dirpath, _, names in os.walk(base):
        for n in sorted(names):
            if n.endswith(".md"):
                out.append(_read(os.path.join(dirpath, n)))
    return "\n".join(out)


def _tree_hash(root):
    h = hashlib.sha256()
    base = os.path.join(root, "library", "shelves")
    for dirpath, _, names in os.walk(base):
        for n in sorted(names):
            p = os.path.join(dirpath, n)
            h.update(os.path.relpath(p, base).encode())
            h.update(_read(p).encode())
    return h.hexdigest()


# --------------------------------------------------------------------------
# normalization units
# --------------------------------------------------------------------------

def test_normalize_strips_filing_ceremony():
    assert shelves.normalize_task_text(
        "Idle initiative 2026-12-13. Measure the memory system.") == \
        "Measure the memory system."
    assert shelves.normalize_task_text(
        "FOR THE LIBRARIAN FROM OPERATOR (via primary-node-Hermes): Review the annex") == \
        "Review the annex"
    assert shelves.normalize_task_text(
        "FOR THE LIBRARIAN FROM OPERATOR (via primary-node-Hermes) - REFILED annex review, "
        "job cccc3333 (refiled)") == "annex review"


def test_task_signature_groups_same_template_across_days():
    a = shelves.task_signature(
        "Idle initiative 2026-12-13. Measure the current memory system.")
    b = shelves.task_signature(
        "Idle initiative 2026-12-14. Measure the current memory system.")
    assert a == b


def test_dossier_merge_subset_rule():
    """'annex review' folds into 'Review the Library Annex proposal …'."""
    small = shelves._sig_tokens("annex review")
    big = shelves._sig_tokens("Review the Library Annex proposal and file a verdict")
    assert small <= big and len(small & big) >= 2
    # the memory initiatives must NOT merge with each other
    m1 = shelves._sig_tokens(
        "Measure the current memory system using the archivist evaluate action")
    m2 = shelves._sig_tokens(
        "Review memory organization. Consolidate useful material from memory pages")
    assert not (m1 <= m2 or m2 <= m1)


# --------------------------------------------------------------------------
# compile against the fixture tree
# --------------------------------------------------------------------------

def test_compile_creates_day_pages_and_dossiers(tmp_path):
    _fixture(str(tmp_path))
    report = shelves.compile_shelves(str(tmp_path))

    assert report["counts"]["job"] == 4
    assert report["counts"]["letter"] == 1
    assert report["counts"]["memory"] == 2
    assert report["counts"]["entry"] == 3
    assert report["counts"]["activity"] == 3
    # measure-family (2 jobs) + annex-family (2 jobs, merged) = 2 dossiers
    assert len(report["dossiers"]) == 2

    days_dir = tmp_path / "library" / "shelves" / "days"
    d13 = _read(days_dir / "2026-12-13.md")
    d14 = _read(days_dir / "2026-12-14.md")

    # day 13: the failed measure job, the letter, the coding panel, the folio
    assert "## Tasks" in d13
    assert "aaaa1111" in d13 and "**failed**" in d13
    assert "## Mailroom" in d13
    assert "library/letters/letter_20261213_205649_493e9a.json" in d13
    assert "## Panel activity" in d13 and "**coding**" in d13
    assert "library/activity/coding.jsonl" in d13
    assert "Crypto Price" in d13
    # json folios are collected too, with their status
    assert "Idle Initiative Measure (json folio)" in d13
    assert "entry_20261213_103000_json_folio.json" in d13

    # day 14: the done job, memory ledger, letters panel
    assert "bbbb2222" in d14 and "## Memory ledger" in d14
    assert "library.queue.item8.probe" in d14
    assert "memory_records.jsonl#L1" in d14
    assert "## Folios" in d14 and "Measure The Memory" in d14


def test_dossier_cross_links_both_ways(tmp_path):
    _fixture(str(tmp_path))
    _report = shelves.compile_shelves(str(tmp_path))
    dossiers_dir = tmp_path / "library" / "shelves" / "dossiers"
    files = sorted(os.listdir(dossiers_dir))
    assert len(files) == 2

    measure = None
    for name in files:
        text = _read(dossiers_dir / name)
        if "Measure the current memory system" in text:
            measure = text
    assert measure is not None
    # both occurrences, each citing its job record
    assert "aaaa1111" in measure and "bbbb2222" in measure
    assert "library/jobs.json#aaaa1111" in measure
    # day links out …
    assert "../days/2026-12-13.md" in measure
    assert "../days/2026-12-14.md" in measure
    # … and the day pages link back to the dossier
    d13 = _read(tmp_path / "library" / "shelves" / "days" / "2026-12-13.md")
    d14 = _read(tmp_path / "library" / "shelves" / "days" / "2026-12-14.md")
    slug = [f[:-3] for f in files if "Measure the current memory system"
            in _read(dossiers_dir / f)][0]
    assert f"../dossiers/{slug}.md" in d13
    assert f"../dossiers/{slug}.md" in d14
    # the refiled annex review merged into the proposal dossier
    annex = [f for f in files if f[:-3] != slug][0]
    atext = _read(dossiers_dir / annex)
    assert "cccc3333" in atext and "dddd4444" in atext
    assert "## Latest result" in atext


def test_every_citation_resolves(tmp_path):
    _fixture(str(tmp_path))
    shelves.compile_shelves(str(tmp_path))
    problems = shelves.resolve_citations(str(tmp_path), _all_shelf_text(str(tmp_path)))
    assert problems == []


def test_deterministic_idempotent_compile(tmp_path):
    _fixture(str(tmp_path))
    shelves.compile_shelves(str(tmp_path))
    first = _tree_hash(str(tmp_path))
    report2 = shelves.compile_shelves(str(tmp_path))
    assert _tree_hash(str(tmp_path)) == first
    assert report2["pruned"] == []


def test_stale_pages_pruned(tmp_path):
    _fixture(str(tmp_path))
    shelves.compile_shelves(str(tmp_path))
    _write(str(tmp_path / "library" / "shelves" / "days" / "2099-01-01.md"), "# old\n")
    _write(str(tmp_path / "library" / "shelves" / "dossiers" / "dead-task.md"), "# old\n")
    report = shelves.compile_shelves(str(tmp_path))
    assert not (tmp_path / "library" / "shelves" / "days" / "2099-01-01.md").exists()
    assert not (tmp_path / "library" / "shelves" / "dossiers" / "dead-task.md").exists()
    assert len(report["pruned"]) == 2


def test_minimal_tree_does_not_crash(tmp_path):
    _write(str(tmp_path / "library" / "jobs.json"), json.dumps({"jobs": {}}))
    report = shelves.compile_shelves(str(tmp_path))
    assert report["days"] == [] and report["dossiers"] == []
    assert (tmp_path / "library" / "shelves" / "index.md").is_file()


def test_folio_link_only_when_file_exists(tmp_path):
    _fixture(str(tmp_path))
    rec = shelves.Rec(day="2026-12-14", time="09:00:00", kind="job",
                      citation="library/jobs.json#x",
                      fields={"id": "x", "entry_id": "entry_20261214_090500_measure_the_memory"})
    assert shelves._folio_link(rec, str(tmp_path)) == \
        "../../entries/entry_20261214_090500_measure_the_memory.md"
    rec.fields["entry_id"] = "entry_20261213_103000_json_folio"
    assert shelves._folio_link(rec, str(tmp_path)) == \
        "../../entries/entry_20261213_103000_json_folio.json"
    rec.fields["entry_id"] = "entry_missing"
    assert shelves._folio_link(rec, str(tmp_path)) is None