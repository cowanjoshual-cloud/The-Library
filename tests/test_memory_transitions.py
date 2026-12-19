import json
import urllib.request
from io import BytesIO
from pathlib import Path
from unittest.mock import Mock

from document_rag import DocumentRAG
from gateway import ToolGateway
from librarian import TheLibrarian
from main import TheLibrary
from memory import TheLibraryMemory
from model_registry import ModelRegistry
from session_manager import SessionManager


def test_repeated_prompts_and_interrupted_restart(tmp_path):
    """Same-day same-prompt repeats fold into ONE folio (2026-12-19 identity
    fold): a repeat is a checkpoint of the same episode, not a sibling. The
    fold must survive a restart, and distinct prompts stay distinct."""
    memory = TheLibraryMemory(str(tmp_path))
    first, second = [memory.create_entry("quartz " * 100) for _ in range(2)]
    assert first.id == second.id  # folded: one episode
    other = memory.create_entry("a different question entirely")
    assert other.id != first.id
    second.save(memory.entries_dir)
    first.complete(synthesis="finished", tags=[])
    for _ in range(4):
        memory.save_entry(first)
    restored = TheLibraryMemory(str(tmp_path))
    ids = [n["entry_id"] for n in restored.nodes]
    assert ids.count(first.id) == 1  # no sibling duplicates
    assert restored.nodes[0]["access_count"] == 1
    assert (tmp_path / "entries" / f"{first.id}.json").exists()


def test_graph_exclusion_applies_and_normal_recall_is_read_only(tmp_path):
    memory = TheLibraryMemory(str(tmp_path))
    memory.add_entry("quartz archive", "active")
    memory.add_entry("quartz collection", "prior")
    memory.edge_weights[(0, 1)] = memory.GRAPH_EDGE_MIN_WEIGHT
    hits = memory.recall("quartz archive", top_k=1, depth=1, exclude_entry_id="raw_0")
    assert [n["id"] for n in hits] == [1]
    assert [n["access_count"] for n in memory.nodes] == [1, 1]
    assert memory.edge_weights[(0, 1)] == memory.GRAPH_EDGE_MIN_WEIGHT
    snippets = memory.recall_for_injection("quartz", top_k=1, exclude_entry_id="raw_0")
    assert snippets[0]["entry_id"] == "raw_1"
    assert memory.nodes[1]["access_count"] == 1


def test_document_exclusion_before_limit(tmp_path):
    storage = tmp_path / "library"
    rag = DocumentRAG(str(tmp_path), str(storage))
    entries = storage / "entries"
    entries.mkdir()
    for name in ("active.md", "active.json", "prior.md"):
        (entries / name).write_text("violet orchard " * (10 if "active" in name else 1))
    rag.refresh()
    for enabled in (rag._fts_available, False):
        rag._fts_available = enabled
        hits = rag.search("violet orchard", top_k=1, exclude_entry_id="active")
        assert hits[0]["path"] == str(entries / "prior.md")


def test_gateway_and_legacy_session_boundaries(tmp_path, monkeypatch):
    monkeypatch.setenv("LIBRARY_OPEN_ACCESS", "0")
    gateway = ToolGateway()
    root = tmp_path / "project"
    root.mkdir()
    gateway._BASE_DIR = str(root)
    (root / "link").symlink_to(tmp_path)
    assert gateway.resolve_path(str(root / "link" / "outside"))[1]
    assert gateway.resolve_path(str(tmp_path / "project-copy"))[1]
    assert gateway._do_gateway_config({"open_access": True})["open_access"]
    assert not gateway._do_gateway_config({"open_access": False})["open_access"]
    assert gateway._do_gateway_config({"open_access": True})["open_access"]
    manager = SessionManager(TheLibraryMemory(str(tmp_path / "library")))
    (tmp_path / "outside.json").write_text('{"name":"other","id":"other"}')
    assert manager.load_session("../outside") is None
    (tmp_path / "sessions" / "old_name.json").write_text('{"name":"old name","id":"old"}')
    assert manager.load_session("old name").id == "old"


def test_stateless_request_through_real_panels(tmp_path, monkeypatch):
    # Ollama removed 2026-12-19: the fake provider is now the configured
    # OpenAI-compatible lane (/chat/completions), not localhost:11434.
    monkeypatch.setenv("LIBRARY_OPENAI_COMPATIBLE_BASE_URL", "http://127.0.0.1:9/v1")
    monkeypatch.setenv("LIBRARY_OPENAI_COMPATIBLE_MODEL", "test-model")
    monkeypatch.setattr(ModelRegistry, "load_models", lambda self: None)
    monkeypatch.setattr(TheLibrarian, "start_background", lambda *args: None)
    monkeypatch.setattr(TheLibrarian, "schedule_maintenance", lambda *args: None)
    lib = TheLibrary(str(tmp_path))
    lib.memory.add_entry("sapphire archive records", "prior")
    writes = Mock(wraps=lib.memory.save_graph_state)
    monkeypatch.setattr(lib.memory, "save_graph_state", writes)
    answers = iter([
        json.dumps({"next_panel": "memory", "action": "answer",
                    "input_payload": {"query": "sapphire archive"}}),
        "Read the sapphire archive.",
        "LATEST worker result from the sapphire archive is ready.",
        json.dumps({"is_complete": True}),
        "Final verified answer.",
    ])
    requests = []

    def respond(request, timeout):
        body = json.loads(request.data)
        requests.append(body)
        return BytesIO(json.dumps({"choices": [{"message": {"content": next(answers)}}]}).encode())

    monkeypatch.setattr(urllib.request, "urlopen", respond)
    result = lib.process_input("demo", "inspect collection")
    assert result["final_answer"] == "Final verified answer."
    assert len(requests) == 5
    for body in requests:
        assert len(body["messages"]) == 1
        assert not {"context", "session_id"}.intersection(body)
    prompts = [b["messages"][0]["content"] for b in requests]
    assert "LOCATION: prompt_optimizer" in prompts[1]
    assert "sapphire archive records" in prompts[1]
    assert "LOCATION: memory" in prompts[2]
    assert "Memory [raw_0]" in prompts[2]
    assert "LOCATION: final_synthesis" in prompts[4]
    assert "LATEST worker result" in prompts[4]
    assert "[soul]" not in prompts[4]
    assert writes.call_count == 1  # only the completed folio mutates graph state
    snapshot = json.loads(Path(result["markdown_path"]).with_suffix(".json").read_text())
    assert snapshot["status"] == "completed"
    assert snapshot["working_context"]["event"] == "entry_complete"


def test_recall_and_injection_find_evidence_after_legacy_excerpt_limit(tmp_path):
    memory = TheLibraryMemory(str(tmp_path / "library"))
    filler = "Routine maintenance heartbeat contains no alert. " * 24
    fact = "The orchard indicator status color code is violet-73."
    entry = memory.create_entry(filler + fact, title="Routine status log")
    entry.complete(synthesis="Saved the complete status log.")
    memory.save_entry(entry)

    hits = memory.recall("What is the status color code for the orchard indicator?", top_k=3)
    assert hits[0]["entry_id"] == entry.id
    snippets = memory.recall_for_injection(
        "What is the status color code for the orchard indicator?", top_k=3, max_snippet_len=120
    )
    assert fact.casefold() in snippets[0]["text"].casefold()
    assert len(snippets[0]["text"]) <= 120

    class CaptureGateway:
        prompt = ""
        def execute(self, panel_id, action, params):
            self.prompt = params["prompt"]
            return {"response": "The indicator code is violet-73."}

    from panels import MemoryPanel
    gateway = CaptureGateway()
    answer = MemoryPanel(memory, gateway)._answer("What is the status color code for the orchard indicator?",
                                                   hits, [], claims=[])
    assert answer == "The indicator code is violet-73."
    assert fact.casefold() in gateway.prompt.casefold()
