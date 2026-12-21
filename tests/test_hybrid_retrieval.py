"""Hybrid dense+lexical retrieval (item 8b): fake embedders only — no network.

The fake vectors are keyed on markers so dense ranks are deterministic:
the query is axis [1, 0]; a text containing the marker word aligns with
the query, mid texts are partly aligned, stuffers are orthogonal.
"""
import os
import tempfile

from document_rag import DocumentRAG
from memory import TheLibraryMemory
from memory_ledger import MemoryLedger
from library_runtime.hybrid_retrieval import EmbeddingClient, cosine, rerank_hybrid


def fake_embed(texts):
    out = []
    for i, text in enumerate(texts):
        low = text.casefold()
        if i == 0 or "photovoltaic" in low:
            out.append([1.0, 0.0])
        elif "notes" in low or "log" in low or "entries" in low:
            out.append([0.3, 0.7])
        else:
            out.append([0.0, 1.0])
    return out


def dead_embed(texts):
    return None


# --- primitives -----------------------------------------------------------

def test_cosine_basics():
    assert cosine([1.0, 0.0], [1.0, 0.0]) == 1.0
    assert cosine([1.0, 0.0], [0.0, 1.0]) == 0.0
    assert cosine([1.0, 1.0], [1.0, 0.0]) > 0.7
    assert cosine([], [1.0]) == 0.0


def test_rerank_dead_embedder_keeps_lexical_order():
    items = [{"id": "a"}, {"id": "b"}, {"id": "c"}]
    out = rerank_hybrid("q", items, ["x", "y", "z"], embed_fn=dead_embed)
    assert [i["id"] for i in out] == ["a", "b", "c"]
    assert all("hybrid_score" not in i for i in out)


def test_rerank_lexical_primary_on_near_tie():
    # Lexical #1 with poor dense still beats lexical #2 with perfect dense
    # (weights 2:1) — exact filename/port hits are protected.
    items = [{"id": "exact"}, {"id": "topical"}]
    out = rerank_hybrid("q", items, ["zzzunrelated", "photovoltaic"], embed_fn=fake_embed)
    assert out[0]["id"] == "exact"
    assert out[0]["lexical_rank"] == 1
    assert out[0]["dense_score"] == 0.0
    assert out[1]["dense_score"] == 1.0


# --- embedding client transport (stubbed) ---------------------------------

def test_client_discovers_model_batches_and_caches(monkeypatch):
    monkeypatch.delenv("LIBRARY_HYBRID", raising=False)
    client = EmbeddingClient(base_url="http://embed.test/v1", model="", api_key="k")
    calls = {"models": 0, "embeddings": 0}

    def fake_request(path, payload=None):
        if path == "/models":
            calls["models"] += 1
            return {"data": [{"id": "chat/general-model"}, {"id": "nomic-embed-text"}]}
        if path == "/embeddings":
            calls["embeddings"] += 1
            return {"data": [{"embedding": [1.0, 0.0]} for _ in payload["input"]]}
        return None

    client._request = fake_request
    vecs = client.embed(["hello", "world"])
    assert vecs == [[1.0, 0.0], [1.0, 0.0]]
    assert client.available_model() == "nomic-embed-text"
    # second embed of the same texts is fully memoised
    assert client.embed(["hello", "world"]) == vecs
    assert calls == {"models": 1, "embeddings": 1}
    assert client.status()["embedding_model"] == "nomic-embed-text"


def test_client_negative_cache_and_disable_switch(monkeypatch):
    monkeypatch.delenv("LIBRARY_OPENAI_COMPATIBLE_BASE_URL", raising=False)
    client = EmbeddingClient(base_url="http://down.test/v1", model="")
    probes = {"n": 0}

    def fake_request(path, payload=None):
        probes["n"] += 1
        return None

    client._request = fake_request
    assert client.embed(["x"]) is None
    assert client.embed(["y"]) is None
    assert probes["n"] == 1  # dead endpoint not re-probed inside the TTL
    monkeypatch.setenv("LIBRARY_HYBRID", "0")
    assert client.available_model() is None


def test_client_fastembed_backend(monkeypatch):
    import sys, types
    loads = {"n": 0}

    class FakeFE:
        def __init__(self, model_name=None, cache_dir=None):
            loads["n"] += 1
            loads["model"] = model_name
        def embed(self, texts):
            return [[1.0, 0.0] if "good" in t else [0.0, 1.0] for t in texts]

    fake = types.ModuleType("fastembed")
    fake.TextEmbedding = FakeFE
    monkeypatch.setitem(sys.modules, "fastembed", fake)
    monkeypatch.delenv("LIBRARY_HYBRID", raising=False)
    client = EmbeddingClient(backend="fastembed", model="BAAI/bge-small-en-v1.5")
    assert client.available_model() == "BAAI/bge-small-en-v1.5"
    vecs = client.embed(["good text", "bad text", "good text"])
    assert vecs == [[1.0, 0.0], [0.0, 1.0], [1.0, 0.0]]
    assert loads["n"] == 1  # lazy single load; repeat text memoised
    assert client.status()["embedding_backend"] == "fastembed"


def test_client_fastembed_failure_degrades(monkeypatch):
    import sys, types
    fake = types.ModuleType("fastembed")
    def boom(*a, **k):
        raise RuntimeError("no model for you")
    fake.TextEmbedding = boom
    monkeypatch.setitem(sys.modules, "fastembed", fake)
    monkeypatch.delenv("LIBRARY_HYBRID", raising=False)
    client = EmbeddingClient(backend="fastembed")
    assert client.embed(["x"]) is None
    assert "fastembed" in (client.last_error or "")


# --- ledger lane ----------------------------------------------------------

def _ledger(tmp_path):
    return MemoryLedger(os.path.join(tmp_path, "memory_records.jsonl"))


def _confirm(ledger, content, confidence):
    rec = ledger.propose(content, kind="fact", source_refs=["folio:test"],
                         confidence=confidence)
    return ledger.confirm(rec["id"])


def test_ledger_hybrid_promotes_semantic_match_into_top_k(tmp_path):
    ledger = _ledger(str(tmp_path))
    stuffer = _confirm(ledger, "rover power charging solar daytime rover power charging solar daytime", 0.9)
    mid1 = _confirm(ledger, "rover power charging notes", 0.9)
    mid2 = _confirm(ledger, "rover power solar log", 0.8)
    target = _confirm(ledger, "rover solar cells replenish batteries during daytime photovoltaic", 0.6)

    lexical = ledger.search("rover power charging solar daytime", top_k=3, embed_fn=dead_embed)
    assert [r["id"] for r in lexical[:2]] == [stuffer["id"], mid1["id"]]
    assert target["id"] not in [r["id"] for r in lexical]

    hybrid = ledger.search("rover power charging solar daytime", top_k=3, embed_fn=fake_embed)
    ids = [r["id"] for r in hybrid]
    assert target["id"] in ids          # promoted across the top-k boundary
    assert mid2["id"] not in ids        # displaced by the dense winner
    by_id = {r["id"]: r for r in hybrid}
    assert by_id[target["id"]]["dense_score"] == 1.0
    assert by_id[stuffer["id"]]["dense_score"] == 0.0
    assert by_id[target["id"]]["lexical_rank"] > by_id[stuffer["id"]]["lexical_rank"]
    assert all("hybrid_score" in r for r in hybrid)


def test_ledger_search_unchanged_without_embedder(tmp_path):
    ledger = _ledger(str(tmp_path))
    a = _confirm(ledger, "rover power charging solar daytime", 0.9)
    b = _confirm(ledger, "rover power notes", 0.5)
    got = ledger.search("rover power charging solar daytime", top_k=5, embed_fn=dead_embed)
    assert [r["id"] for r in got] == [a["id"], b["id"]]


# --- DocumentRAG lane -----------------------------------------------------

def _rag(tmp_path, embed_fn):
    project = tmp_path / "project"
    project.mkdir(exist_ok=True)
    storage = project / "library"
    files = {
        "stuffer.md": "# Rover power\nrover power charging solar daytime rover power charging solar daytime\n",
        "mid1.md": "# Rover notes\nrover power charging notes about schedules\n",
        "mid2.md": "# Rover log\nrover power solar log entries\n",
        "target.md": "# Rover energy\nrover solar photovoltaic replenish batteries\n",
    }
    for name, text in files.items():
        (project / name).write_text(text, encoding="utf-8")
    rag = DocumentRAG(str(project), str(storage), embed_fn=embed_fn)
    rag.refresh()
    return rag, project


def test_document_rag_hybrid_rerank(tmp_path):
    rag, project = _rag(tmp_path, fake_embed)
    lexical_rag = DocumentRAG(str(project), str(project / "library"), embed_fn=dead_embed)
    query = "rover power charging solar daytime"
    lexical_paths = [os.path.basename(h["path"]) for h in lexical_rag.search(query, top_k=3)]
    assert "target.md" not in lexical_paths  # BM25 alone buries it at #4
    hits = rag.search(query, top_k=3)
    paths = [os.path.basename(h["path"]) for h in hits]
    assert paths[0] == "stuffer.md"          # lexical #1 stays protected
    assert "target.md" in paths              # dense winner crosses into top-3
    assert all("hybrid_score" in h and "dense_score" in h for h in hits)
    target = next(h for h in hits if h["path"].endswith("target.md"))
    assert target["dense_score"] == 1.0


def test_document_rag_dead_embedder_keeps_bm25_order(tmp_path):
    rag, project = _rag(tmp_path, dead_embed)
    hits = rag.search("rover power charging solar daytime", top_k=3)
    assert hits and hits[0]["path"].endswith("stuffer.md")
    assert all("hybrid_score" not in h for h in hits)


# --- folio recall lane ----------------------------------------------------

def test_folio_recall_hybrid_annotates_without_polluting_nodes():
    tmp = tempfile.mkdtemp(prefix="lib_hybrid_")
    mem = TheLibraryMemory(storage_dir=os.path.join(tmp, "library"))
    a = mem.add_entry("rover power charging solar daytime rover power charging solar daytime", "test")
    b = mem.add_entry("rover power charging schedule notes", "test")
    c = mem.add_entry("rover solar daytime photovoltaic replenish", "test")

    mem._hybrid_embed_fn = fake_embed
    hits = mem.recall("rover power charging solar daytime", top_k=3, depth=0, reinforce=False)
    assert hits
    assert all("dense_score" in h and "hybrid_score" in h for h in hits)
    # live graph nodes are never annotated in place
    for nid in (a, b, c):
        assert "dense_score" not in mem.nodes[nid]
        assert "hybrid_score" not in mem.nodes[nid]

    mem._hybrid_embed_fn = dead_embed
    plain = mem.recall("rover power charging solar daytime", top_k=3, depth=0, reinforce=False)
    assert plain[0]["id"] == a
    assert all("dense_score" not in h for h in plain)


def _marker_embedder(scores):
    """embed_fn giving each marker text a controlled cosine vs the query."""
    import math

    def embed(texts):
        out = []
        for i, text in enumerate(texts):
            if i == 0:
                out.append([1.0, 0.0])
                continue
            c = min(1.0, max(0.0, scores[text]))
            out.append([c, math.sqrt(max(0.0, 1.0 - c * c))])
        return out

    return embed


def test_rerank_anchor_pins_relevant_lexical_top_hit():
    # Pure RRF demotes lexical #1 (dense rank 5) below #2 (dense rank 1):
    # 2/11+1/15 < 2/12+1/11. But #1 is still 60% as semantically relevant as
    # the best dense hit — an exact hit — so the anchor keeps it first.
    scores = {"m1": 0.6, "m2": 1.0, "m3": 0.95, "m4": 0.9, "m5": 0.85, "m6": 0.1}
    items = [{"id": f"lex{i}"} for i in range(1, 7)]
    out = rerank_hybrid("q", items, list(scores), embed_fn=_marker_embedder(scores))
    assert out[0]["id"] == "lex1"
    assert out[0].get("lexical_anchor") is True
    assert out[1]["id"] == "lex2"


def test_rerank_anchor_releases_when_lexical_top_rejected_by_dense():
    # Lexical #1 is actively rejected by the embeddings (0.2 vs best 1.0):
    # the semantic winner takes rank 1 as before — keyword stuffers stay
    # demotable.
    scores = {"m1": 0.2, "m2": 1.0, "m3": 0.9, "m4": 0.8, "m5": 0.7, "m6": 0.6}
    items = [{"id": f"lex{i}"} for i in range(1, 7)]
    out = rerank_hybrid("q", items, list(scores), embed_fn=_marker_embedder(scores))
    assert out[0]["id"] == "lex2"
    assert all("lexical_anchor" not in i for i in out)
