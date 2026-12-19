import json
from types import SimpleNamespace

import router_dynamic
from memory import LibraryEntry
from router_dynamic import DynamicRouter


class _Response:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        # OpenAI-compatible shape (Ollama removed 2026-12-19): the router's
        # reflection lane goes through the configured provider's /chat/completions.
        return json.dumps({
            "choices": [{"message": {"content": json.dumps({
                "reflection": "Use the memory panel.",
                "is_complete": False,
                "next_panel": "memory",
                "action": "answer",
                "input_payload": {"query": "current question"},
            })}}]
        }).encode("utf-8")


def test_router_makes_a_fresh_single_turn_model_request_each_transition(monkeypatch):
    monkeypatch.setenv("LIBRARY_OPENAI_COMPATIBLE_BASE_URL", "http://127.0.0.1:9/v1")
    bodies = []

    def fake_urlopen(request, timeout):
        bodies.append(json.loads(request.data.decode("utf-8")))
        return _Response()

    monkeypatch.setattr(router_dynamic.urllib.request, "urlopen", fake_urlopen)
    router = object.__new__(DynamicRouter)
    router.model_name = "test-router"
    router.registry = SimpleNamespace(has_panel=lambda panel_id: panel_id == "memory")
    entry = LibraryEntry("entry-test", "Where did we record the memory design?")
    entry.working_context = {"memory_context": [{"entry_id": "old", "content": "compact evidence"}]}

    panels = [{"id": "memory", "description": "memory and document retrieval", "capabilities": ["answer"]}]
    for bounce in (1, 2):
        assert router._reflect_and_decide(entry, panels, [], bounce)["next_panel"] == "memory"

    assert len(bodies) == 2
    for body in bodies:
        assert body["messages"] and len(body["messages"]) == 1
        assert body["messages"][0]["role"] == "user"
        assert "session_id" not in body
        assert "context" not in body
        assert "Relevant memory:" in body["messages"][0]["content"]
