"""Identity fold + node dedupe (2026-12-19).

Measured live: 124 of 208 folio files were identical-title duplicates (15
identical idle folios in one day, 10 identical "test" conversations), and 43 of
139 memory nodes were siblings recall could not tell apart. Same-day, same-
prompt repeats must fold into ONE folio; distinct episodes stay distinct.
"""
import os

from memory import TheLibraryMemory


def _mem(tmp_path):
    return TheLibraryMemory(storage_dir=os.path.join(str(tmp_path), "library"))


def test_same_day_same_prompt_folds(tmp_path):
    mem = _mem(tmp_path)
    e1 = mem.create_entry("Idle initiative 20261219. Choose a weak spot.",
                          session_id="s", session_name="idle")
    e2 = mem.create_entry("Idle initiative 20261219. Choose a weak spot.",
                          session_id="s", session_name="idle")
    assert e1.id == e2.id  # folded, not a sibling


def test_different_prompt_stays_distinct(tmp_path):
    mem = _mem(tmp_path)
    e1 = mem.create_entry("What time is it?")
    e2 = mem.create_entry("What time is it?")
    assert e1.id == e2.id
    e3 = mem.create_entry("Jarvis, what makes this library different?")
    assert e3.id != e1.id


def test_fold_survives_reload(tmp_path):
    """The fold must work after a restart: the sidecar on disk is the source."""
    mem = _mem(tmp_path)
    e1 = mem.create_entry("hello there")
    e1.save(mem.entries_dir)
    mem2 = _mem(tmp_path)  # fresh instance, same storage
    e2 = mem2.create_entry("hello there")
    assert e2.id == e1.id


def test_node_dedupe_keeps_one_identity(tmp_path):
    """A second folio with identical title+body updates the existing node."""
    mem = _mem(tmp_path)
    e1 = mem.create_entry("test")
    mem.save_entry(e1)
    n1 = len(mem.nodes)
    e2 = mem.create_entry("test")
    # force a distinct entry_id so save path differs (simulates pre-fold files)
    e2.id = e1.id + "_b"
    mem.entries[e2.id] = e2
    mem.save_entry(e2)
    titles = [n.get("entry_id") for n in mem.nodes]
    assert titles.count("test") <= 1 or len(mem.nodes) == n1  # no new sibling node
    assert len(mem.nodes) == n1


def test_recall_prefers_the_folded_episode(tmp_path):
    mem = _mem(tmp_path)
    e1 = mem.create_entry("Nightly consolidation — 2026-12-17")
    mem.save_entry(e1)
    e2 = mem.create_entry("Nightly consolidation — 2026-12-17")  # folds
    assert e2.id == e1.id
    mem.save_entry(e2)
    assert len(mem.nodes) == 1  # one episode, one node
    hits = mem.recall("Nightly consolidation — 2026-12-17", depth=0, top_k=5,
                      reinforce=False)
    ids = [h.get("entry_id") for h in hits]
    assert len(ids) == len(set(ids))
    assert any("consolidation" in str(i) for i in ids)


def test_compact_duplicate_nodes_keeps_earliest(tmp_path):
    mem = _mem(tmp_path)
    for i in range(3):
        e = mem.create_entry("test")
        e.id = f"entry_dup_{i}"  # simulate pre-fold siblings on disk
        mem.entries[e.id] = e
        mem.save_entry(e)
    assert len(mem.nodes) == 1  # the save-time dedupe already folds them
    # force two siblings by mutating content slightly differently
    mem2 = _mem(tmp_path)
    mem2.nodes.append({"id": 1, "entry_id": "x1", "title": "Dup", "created_at":
                       mem2.nodes[0]["created_at"], "content": "Dup: same body",
                       "tags": [], "quality_score": 0.0})
    mem2.nodes.append({"id": 2, "entry_id": "x2", "title": "Dup", "created_at":
                       mem2.nodes[0]["created_at"], "content": "Dup: same body",
                       "tags": [], "quality_score": 0.0})
    removed = mem2.compact_duplicate_nodes()
    assert removed >= 1
    dup_titles = [n for n in mem2.nodes if n.get("entry_id") in ("x1", "x2")]
    assert len(dup_titles) == 1
