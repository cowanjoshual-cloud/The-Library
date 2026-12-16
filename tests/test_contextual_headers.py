"""Contextual retrieval headers (item 8b): anchors before embedding, fakes only."""
import os

from memory_ledger import MemoryLedger
from library_runtime.contextual_headers import (
    ContextualHeaderStore, deterministic_header, embed_texts_with_headers,
    headers_for, sanitize_header, enabled,
)


def test_deterministic_headers_carry_session_anchor():
    folio = deterministic_header(
        {"title": "Kokoro voice wiring", "tags": ["voice", "kokoro"],
         "created_at": "2026-12-14T01:00:00"}, "blend text", "folio")
    assert "Kokoro voice wiring" in folio and "2026-12-14" in folio and "voice" in folio
    assert folio.endswith("\n") and folio.count(". ") <= 2

    doc = deterministic_header(
        {"title": "Rover power", "path": "/x/rover.md", "chunk_index": 3}, "text", "document")
    assert "/x/rover.md" in doc and "chunk 3" in doc

    claim = deterministic_header(
        {"type": "fact", "claim_key": "rover.chassis", "tags": ["ant-e"],
         "source_refs": ["folio:abc"], "updated_at": "2026-12-13T00:00:00"},
        "text", "claim")
    assert "rover.chassis" in claim and "folio:abc" in claim


def test_sanitize_header_rejects_refusals_and_junk():
    assert sanitize_header("I cannot share that.", "fb") is None
    assert sanitize_header("", "fb") is None
    assert sanitize_header("short", "fb") is None
    assert sanitize_header("x" * 500, "fb") is None
    ok = sanitize_header('"This chunk sits in the rover power session where charging was debated."\n'
                         "Extra sentence three. Fourth sentence here.", "fb")
    assert ok and ok.count(". ") == 1 and ok.endswith("\n")


def test_headers_for_cache_llm_and_fallback(tmp_path, monkeypatch):
    monkeypatch.delenv("LIBRARY_CONTEXTUAL_HEADERS", raising=False)
    store = ContextualHeaderStore(str(tmp_path / "ctx.json"))
    items = [{"id": "a", "title": "Alpha session", "tags": ["alpha"]},
             {"id": "b", "title": "Beta session", "tags": ["beta"]}]
    texts = ["alpha body", "beta body"]
    calls = {"n": 0}

    def fake_llm(prompt):
        calls["n"] += 1
        assert "contextual anchor" in prompt
        if "Alpha session" in prompt:
            return "This passage belongs to the Alpha session about rover power budgets."
        raise RuntimeError("brain down")  # second item must fall back, not fail

    headers = headers_for(items, texts, "folio", store=store, generate_fn=fake_llm)
    assert items[0]["contextual_header_origin"] == "llm"
    assert "Alpha session" in items[0]["contextual_header"]
    assert items[1]["contextual_header_origin"] == "deterministic"
    assert "Beta session" in items[1]["contextual_header"]
    embedded = embed_texts_with_headers(texts, headers)
    assert embedded[0].startswith(items[0]["contextual_header"])
    assert embedded[0].endswith("alpha body")  # header prefixes, text intact

    # Cache round-trip: a fresh store over the same file serves both, no LLM calls.
    store2 = ContextualHeaderStore(str(tmp_path / "ctx.json"))
    again = headers_for(items, texts, "folio", store=store2, generate_fn=fake_llm)
    assert again == headers and calls["n"] == 2


def test_headers_disabled_means_raw_text(monkeypatch):
    monkeypatch.setenv("LIBRARY_CONTEXTUAL_HEADERS", "0")
    assert not enabled()
    items = [{"id": "a"}]
    assert headers_for(items, ["raw"], "folio") == [""]
    assert embed_texts_with_headers(["raw"], [""]) == ["raw"]
    assert "contextual_header" not in items[0]


def test_ledger_lane_embeds_header_and_annotates(tmp_path, monkeypatch):
    monkeypatch.delenv("LIBRARY_CONTEXTUAL_HEADERS", raising=False)
    monkeypatch.delenv("LIBRARY_CONTEXTUAL_HEADERS_FILE", raising=False)
    ledger = MemoryLedger(os.path.join(str(tmp_path), "memory_records.jsonl"))
    seen = []

    def spy_embed(texts):
        seen.extend(texts)
        return [[1.0, 0.0]] * len(texts)

    rec = ledger.propose("rover battery is 12V", kind="fact", claim_key="rover.battery",
                         source_refs=["folio:xyz"], tags=["rover"])
    ledger.confirm(rec["id"])
    rec2 = ledger.propose("rover battery notes on charging", kind="fact",
                          source_refs=["folio:xyz"], tags=["rover"])
    ledger.confirm(rec2["id"])
    hits = ledger.search("rover battery", top_k=2, embed_fn=spy_embed)
    assert hits and all("contextual_header" in h for h in hits)
    assert any(str(h.get("claim_key")) == "rover.battery" for h in hits)
    # The embedder saw header+text: a claim slot anchor precedes claim text.
    assert any("rover.battery" in t and "curated fact claim" in t for t in seen)
    # Cache file landed beside the ledger, sources untouched on disk.
    assert os.path.isfile(os.path.join(str(tmp_path), "contextual_headers.json"))
