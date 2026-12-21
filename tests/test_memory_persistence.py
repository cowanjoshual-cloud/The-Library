import json

from memory import TheLibraryMemory


def test_entry_saves_atomic_markdown_and_resumable_context(tmp_path):
    memory = TheLibraryMemory(storage_dir=str(tmp_path / "library"))
    entry = memory.create_entry("Remember the panel transition state", session_name="test")
    entry.working_context = {
        "memory_context": [{"entry_id": "older", "content": "prior context"}],
        "document_context": [{"path": "/docs/source.md", "chunk_index": 2}],
    }

    markdown_path = memory.save_entry(entry)
    json_path = tmp_path / "library" / "entries" / f"{entry.id}.json"
    saved = json.loads(json_path.read_text(encoding="utf-8"))

    assert markdown_path.endswith(".md")
    assert "Remember the panel transition state" in open(markdown_path, encoding="utf-8").read()
    assert saved["working_context"]["document_context"][0]["chunk_index"] == 2
    assert not list((tmp_path / "library" / "entries").glob("*.tmp"))
