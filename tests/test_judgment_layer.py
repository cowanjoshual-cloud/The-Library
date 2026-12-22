"""Item 8 (judgment-layer fixes, 2026-12-14): synthesis cite-or-discard,
accept-review filesystem probe, concierge panel_trace, General-bucket split."""
import types
import pytest
from librarian import TheLibrarian
from main import TheLibrary
from library_runtime import director, concierge
from library_runtime.queue import Desk
from library_parts.synthesis import Synthesis
import hot_panels


@pytest.fixture
def desk(tmp_path, monkeypatch):
    monkeypatch.setattr(TheLibrarian, "start_background", lambda *_: None)
    monkeypatch.setattr(TheLibrarian, "schedule_maintenance", lambda *_: None)
    monkeypatch.setattr(hot_panels, "LIVE_DIR", str(tmp_path / "panels"))
    monkeypatch.setenv("LIBRARY_OPEN_ACCESS", "1")
    monkeypatch.setenv("LIBRARY_LIBRARIAN_MODEL", "lead")
    return Desk(TheLibrary(str(tmp_path)))


# --- synthesis: cite-or-discard recalled evidence ---------------------------

def test_synthesis_prompt_demands_cite_or_discard_of_recalled():
    captured = {}

    class FakeGateway:
        def execute(self, *args):
            captured["prompt"] = args[2]["prompt"]
            return {"response": "grounded answer"}

    s = Synthesis.__new__(Synthesis)
    s.gateway, s._synth_model = FakeGateway(), "synth"
    out = s._synthesize("what did we decide?", [],
                         recalled_context=[{"entry_id": "node350",
                                            "content": "the right answer"}])
    assert out == "grounded answer"
    prompt = captured["prompt"]
    assert "cite its id" in prompt
    assert "explicitly discard" in prompt
    assert "[recalled_memory:node350] the right answer" in prompt


def test_extract_latest_result_never_hides_recalled_behind_search_junk():
    step = types.SimpleNamespace(panel_id="search_panel",
                                 output_data={"result": "DDG junk result"})
    entry = types.SimpleNamespace(
        steps=[step],
        recalled_context=[{"entry_id": "node350", "content": "real prior answer"}],
        user_prompt="what was the price?")
    s = Synthesis.__new__(Synthesis)
    out = s._extract_latest_result(entry)
    assert "DDG junk result" in out
    assert "node350" in out and "real prior answer" in out
    assert "cite or explicitly discard" in out


# --- director: probed host facts in the accept-review prompt ----------------

def test_host_facts_probes_the_filesystem(tmp_path):
    db = tmp_path / "index.sqlite3"
    db.write_bytes(b"x" * 1234)
    entries = tmp_path / "library" / "entries"
    entries.mkdir(parents=True)
    (entries / "a.md").write_text("a")
    (entries / "b.md").write_text("b")
    (tmp_path / "library" / "memory_records.jsonl").write_text("{}\n")
    lib = types.SimpleNamespace(
        base_dir=str(tmp_path),
        document_rag=types.SimpleNamespace(status=lambda: {
            "documents": 675, "chunks": 7360, "database": str(db)}))
    facts = director.host_facts(lib)
    assert facts["document_index"]["documents"] == 675
    assert facts["document_index_bytes"] == 1234
    assert facts["folio_count"] == 2
    assert facts["memory_ledger_bytes"] == 3


def test_review_prompt_carries_probed_facts(desk, monkeypatch):
    prompts = []

    def brain(lib, model, prompt, limit=500):
        prompts.append(prompt)
        return {"decision": "blocked", "report": "stop"}

    monkeypatch.setattr(director, "ask_brain", brain)
    result = desk.lib.process_input("test", "probe the host facts", directed=True)
    assert result["status"] == "failed"
    assert prompts and "Probed host facts" in prompts[0]
    assert "folio_count" in prompts[0]


# --- concierge: panel_trace on the Jarvis lane -------------------------------

def test_concierge_chat_lane_emits_panel_trace(desk, monkeypatch):
    monkeypatch.setattr(concierge, "chat", lambda text, emit: "Hello, Operator.")
    res = concierge.respond(desk, "hello")
    assert res["final_answer"] == "Hello, Operator."
    trace = res["panel_trace"]
    assert trace[0]["panel"] == "jarvis" and trace[0]["action"] == "chat"
    assert trace[0]["functioning_explanation"]
    assert trace[0]["output_data"]["answer"] == "Hello, Operator."


def test_concierge_work_lane_emits_panel_trace(desk):
    res = concierge.respond(desk, "/work Read /etc/hostname")
    assert res["job"]
    actions = [(t["panel"], t["action"]) for t in res["panel_trace"]]
    assert ("jarvis", "route_work") in actions
    assert ("librarian", "enqueue_job") in actions
    enqueue = res["panel_trace"][-1]
    assert enqueue["output_data"]["job"] == res["job"]


def test_concierge_status_lane_emits_panel_trace(desk):
    res = concierge.respond(desk, "what are you working on")
    assert res["panel_trace"][0]["panel"] == "desk"
    assert res["panel_trace"][0]["action"] == "status"


# --- consolidation: the General bucket splits into real domains -------------

def test_infer_tags_domains():
    lib_tags = TheLibrarian.__new__(TheLibrarian)._infer_tags
    assert lib_tags("run ollama ps and tell me")[0] == "host_operations"
    assert lib_tags("do you know what model you are?")[0] == "conversation"
    assert lib_tags("Read the webpage at https://example.com")[0] == "web_research"
    assert lib_tags("what is 2+2?")[0] == "computational_logic"
    assert lib_tags("what is the capital of France")[0] == "general_knowledge"
    assert lib_tags("How does our decentralized memory library handle "
                    "session persistence?")[0] == "system_architecture"


def test_consolidation_splits_general_tagged_folios(desk, monkeypatch):
    librarian = desk.lib.librarian
    entries = [
        {"id": "e1", "tags": ["general"], "user_prompt": "run ollama ps",
         "synthesis": "", "content": "", "quality_score": 0.5,
         "created_at": "2026-12-13", "path": "e1.md"},
        {"id": "e2", "tags": ["general"], "user_prompt": "Read the webpage at https://example.com",
         "synthesis": "", "content": "", "quality_score": 0.5,
         "created_at": "2026-12-13", "path": "e2.md"},
        {"id": "e3", "tags": ["general"], "user_prompt": "what is the capital of France",
         "synthesis": "", "content": "", "quality_score": 0.5,
         "created_at": "2026-12-13", "path": "e3.md"},
        {"id": "e4", "tags": ["general"], "user_prompt": "hello",
         "synthesis": "", "content": "", "quality_score": 0.5,
         "created_at": "2026-12-13", "path": "e4.md"},
    ]
    monkeypatch.setattr(librarian, "_load_all_folio_data", lambda: entries)
    topics = {}

    def fake_article(tag, folios):
        topics[tag] = [f["id"] for f in folios]
        return f"{tag}.md"

    monkeypatch.setattr(librarian, "_synthesize_knowledge_article", fake_article)
    result = librarian.consolidate_memory(min_cluster_size=1)
    assert result["status"] == "success"
    assert topics["host_operations"] == ["e1"]
    assert topics["web_research"] == ["e2"]
    assert topics["general_knowledge"] == ["e3"]
    assert topics["conversation"] == ["e4"]
    assert "general" not in topics
