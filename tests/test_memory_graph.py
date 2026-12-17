import datetime
import os
import tempfile

from memory import TheLibraryMemory, _TfIdfIndex


def make_memory() -> TheLibraryMemory:
    tmp = tempfile.mkdtemp(prefix="lib_graph_")
    return TheLibraryMemory(storage_dir=os.path.join(tmp, "library"))


def test_coactivation_updates_links_and_traversal():
    mem = make_memory()
    a = mem.add_entry("quantum foam topology braiding", "test")
    b = mem.add_entry("braid topology data structures memory", "test")
    c = mem.add_entry("bread dough hydration ratio", "test")
    na, nb, nc = mem.nodes[a], mem.nodes[b], mem.nodes[c]
    now = datetime.datetime.now()

    # Six co-activations push the pair above the traversal threshold.
    for _ in range(6):
        mem._hebbian_reinforcement([na, nb], now)

    pair = (min(a, b), max(a, b))
    assert mem.edge_weights[pair] >= mem.GRAPH_EDGE_MIN_WEIGHT
    assert b in na["links"] and a in nb["links"]

    # A single co-activation is below threshold and must not be traversed.
    mem._hebbian_reinforcement([na, nc], now)
    weak = (min(a, c), max(a, c))
    assert mem.edge_weights[weak] < mem.GRAPH_EDGE_MIN_WEIGHT

    hits = mem.recall("quantum foam topology braiding", top_k=2, depth=1, reinforce=False)
    ids = [h["id"] for h in hits]
    assert b in ids, ids
    assert c not in ids, ids


def test_adjacency_filters_weak_edges_and_traversal_caps_fanout():
    mem = make_memory()
    a = mem.add_entry("quantum foam topology", "test")
    seeds = [mem.add_entry(f"braid pattern memory {i}", "test") for i in range(10)]
    weak = mem.add_entry("bridal veil fabric care", "test")
    na = mem.nodes[a]
    now = datetime.datetime.now()
    for s in seeds:
        for _ in range(6):
            mem._hebbian_reinforcement([na, mem.nodes[s]], now)
    mem._hebbian_reinforcement([na, mem.nodes[weak]], now)

    adj = mem._weighted_adjacency()
    neighbours = [i for i, _w in adj.get(a, [])]
    assert len(neighbours) == 10
    assert weak not in neighbours
    assert all(mem.edge_weights[(min(a, i), max(a, i))] >= mem.GRAPH_EDGE_MIN_WEIGHT for i in neighbours)

    # Only `a` matches the query, so the result set shows the fan-out cap.
    hits = mem.recall("quantum foam topology", top_k=10, depth=2, reinforce=False)
    assert len(hits) <= 1 + mem.GRAPH_MAX_FANOUT, hits
    assert weak not in [h["id"] for h in hits]


def test_link_list_is_capped():
    mem = make_memory()
    a = mem.add_entry("capped link list target", "test")
    na = mem.nodes[a]
    for i in range(20):
        b = mem.add_entry(f"capped link list neighbour {i}", "test")
        mem._add_link(a, b)
    assert len(na["links"]) == mem.MAX_LINKS_PER_NODE


def test_deduplicate_preserves_distinct_episodes_and_can_be_disabled():
    mem = make_memory()
    a = mem.add_entry("quantum foam topology braiding", "test")
    b = mem.add_entry("quantum foam topology braiding copy", "test")
    hits = mem.recall("quantum foam topology braiding", top_k=5, depth=0, reinforce=False)
    ids = [h["id"] for h in hits]
    assert sum(i in ids for i in (a, b)) == 2
    raw = mem.recall(
        "quantum foam topology braiding", top_k=5, depth=0, reinforce=False, dedupe=False
    )
    assert sum(h["id"] in (a, b) for h in raw) == 2

def test_normal_recall_is_read_only_and_skips_legacy_graph_edges():
    mem = make_memory()
    a = mem.add_entry("quartz archive", "current")
    b = mem.add_entry("unrelated greeting", "old")
    pair = (min(a, b), max(a, b))
    mem.edge_weights[pair] = mem.GRAPH_EDGE_MIN_WEIGHT
    before = dict(mem.edge_weights)

    hits = mem.recall("quartz archive", top_k=2)

    assert [hit["id"] for hit in hits] == [a]
    assert mem.edge_weights == before
    assert [node["access_count"] for node in mem.nodes] == [1, 1]


def test_librarian_does_not_infer_graph_links_from_topic_clusters(tmp_path):
    from librarian import TheLibrarian

    mem = TheLibraryMemory(storage_dir=os.path.join(str(tmp_path), "library"))
    ids = [mem.add_entry(f"topic record {i}", "test") for i in range(6)]
    entries = [
        {"id": mem.nodes[i]["entry_id"], "created_at": f"2026-01-0{i + 1}T00:00:00"}
        for i in ids
    ]
    librarian = TheLibrarian(mem, base_dir=str(tmp_path))

    before = dict(mem.edge_weights)
    librarian._wire_cluster_edges(entries)
    assert mem.edge_weights == before


def test_tfidf_reindex_replaces_document_statistics():
    index = _TfIdfIndex()
    index.index("episode", "purple zebra orchard")
    index.index("episode", "silver fox meadow")

    assert index._n_docs == 1
    assert index._df["purple"] == 0
    assert index._df["silver"] == 1


def test_archived_episode_and_json_sidecar_remain_searchable(tmp_path):
    import datetime

    memory = TheLibraryMemory(storage_dir=str(tmp_path / "library"))
    entry = memory.create_entry("rare cobalt orchard decision")
    entry.complete("The chosen path was cobalt orchard", tags=["project_state"])
    memory.save_entry(entry)
    old = datetime.datetime.now() - datetime.timedelta(days=31)
    node = memory.nodes[memory._id_to_node_idx[entry.id]]
    node["last_accessed_at"] = old

    archived = memory.prune_cold_nodes(dry_run=False)
    assert archived["pruned_count"] == 1
    assert node["is_archived"] is True
    assert (tmp_path / "library" / "archive" / f"{entry.id}.json").exists()
    assert [hit["entry_id"] for hit in memory.recall("cobalt orchard decision")] == [entry.id]

    restored = TheLibraryMemory(storage_dir=str(tmp_path / "library"))
    assert [hit["entry_id"] for hit in restored.recall("cobalt orchard decision")] == [entry.id]
