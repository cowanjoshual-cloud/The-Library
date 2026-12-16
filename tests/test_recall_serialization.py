import datetime
import json
import os
import tempfile

from memory import TheLibraryMemory


def make_memory() -> TheLibraryMemory:
    tmp = tempfile.mkdtemp(prefix="lib_recall_json_")
    return TheLibraryMemory(storage_dir=os.path.join(tmp, "library"))


def test_recall_results_are_json_serializable():
    """Live graph nodes carry datetime timestamps; recall() copies must
    serialize them so recalled context survives JSON (SSE results, folio
    working_context). Regression: /api/chat died with 'Object of type
    datetime is not JSON serializable' (found 2026-12-13)."""
    mem = make_memory()
    a = mem.add_entry("quantum foam topology braiding", "test")
    mem._hebbian_reinforcement([mem.nodes[a]], datetime.datetime.now())

    hits = mem.recall("quantum foam topology", top_k=3, depth=0, reinforce=False)
    assert hits, "expected at least one recalled node"
    json.dumps(hits)  # must not raise
    for hit in hits:
        for key in ("created_at", "last_accessed_at"):
            assert not isinstance(hit.get(key), datetime.datetime), \
                f"{key} leaked a raw datetime into a recall() result"