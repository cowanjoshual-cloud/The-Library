"""The Librarian's office chat must RUN her tool calls and route WORK lines.

Josh, 2026-12-19: "when i chat with the librarian they are just texting me
their tool calls and doing nothing." Two bugs pinned here:
- The WORK detector was anchored to the very start of the answer
  (re.match), so a preamble before the WORK line killed routing entirely —
  the WORK text was shown as chat and no job ever ran.
- The inline tool loop had been removed, so TOOL lines were stripped and
  never executed; she could not do quick lookups at all.
"""
import library_runtime.concierge as concierge


class _FakeGateway:
    """Returns queued results; empty queue = provider error."""

    def __init__(self, results):
        self._results = list(results)

    def execute(self, panel, action, params):
        if not self._results:
            return {"error": "model busy"}
        return self._results.pop(0)


class _FakeLib:
    def __init__(self, gateway):
        self.gateway = gateway


class _FakeDesk:
    def __init__(self, gateway):
        self.lib = _FakeLib(gateway)

    def note_access(self):
        pass


def _chat(gateway, monkeypatch, text="hello"):
    monkeypatch.setattr(concierge.time, "sleep", lambda *_: None)
    concierge.HISTORY["librarian"].clear()
    return concierge.respond(_FakeDesk(gateway), text, direct=True)


def test_work_line_with_preamble_routes(monkeypatch):
    """A preamble before WORK: must still route — the anchored regex missed it."""
    routed = []

    def _fake_submit(desk, task, owner, key):
        routed.append(task)
        return {"final_answer": "routed to the panels"}

    monkeypatch.setattr(concierge, "submit", _fake_submit)
    gateway = _FakeGateway([{"response": (
        "Josh, you're right — I shouldn't be sitting on that.\n\n"
        "WORK: Scan ~/.unsloth and report what's there.")}])
    out = _chat(gateway, monkeypatch)
    assert routed == ["Scan ~/.unsloth and report what's there."]
    assert out["final_answer"] == "routed to the panels"


def test_work_line_alone_still_routes(monkeypatch):
    routed = []
    monkeypatch.setattr(concierge, "submit",
                        lambda desk, task, owner, key: routed.append(task)
                        or {"final_answer": "routed"})
    gateway = _FakeGateway([{"response": "WORK: list the loras directory"}])
    _chat(gateway, monkeypatch)
    assert routed == ["list the loras directory"]


def _tool_call(name, args, cid="c1"):
    """A native tool_calls response body (OpenAI function-calling shape)."""
    import json as _json
    return {"response": "", "tool_calls": [
        {"type": "function", "id": cid,
         "function": {"name": name, "arguments": _json.dumps(args)}}]}


def test_tool_call_is_executed_not_shown(monkeypatch):
    """Native function calling: the model emits a structured tool_call, the
    Library executes it and feeds the observation back. No markup in chat."""
    ran = []
    monkeypatch.setattr(concierge, "_librarian_tool",
                        lambda desk, name, args: ran.append(name)
                        or "loras/ is empty")
    gateway = _FakeGateway([
        _tool_call("list_dir", {"path": "loras"}),
        {"response": "loras/ is empty — nothing has been trained yet."},
    ])
    out = _chat(gateway, monkeypatch)
    assert ran == ["list_dir"]
    assert "TOOL:" not in out["final_answer"]
    assert out["final_answer"] == "loras/ is empty — nothing has been trained yet."
    trace = out["panel_trace"][0]
    assert trace["output_data"]["tools_run"] == ["list_dir"]
    assert "list_dir" in trace["functioning"]
    assert trace["output_data"]["degraded"] is False


def test_tool_calls_never_leak_when_rounds_exhausted(monkeypatch):
    """Even if she only ever requests tools, no markup surfaces as text."""
    monkeypatch.setattr(concierge, "_librarian_tool", lambda desk, name, args: "obs")
    gateway = _FakeGateway([_tool_call("recent_work", {}, cid=f"c{i}") for i in range(8)])
    out = _chat(gateway, monkeypatch)
    assert "TOOL:" not in out["final_answer"]
    trace = out["panel_trace"][0]
    assert trace["output_data"]["degraded"] is True


def test_plain_conversation_untouched(monkeypatch):
    gateway = _FakeGateway([{"response": "Hey Josh. What do you need?"}])
    out = _chat(gateway, monkeypatch, text="hello, its josh")
    assert out["final_answer"] == "Hey Josh. What do you need?"
    assert out["panel_trace"][0]["output_data"]["degraded"] is False


def test_studio_sessions_tool_reaches_the_db(monkeypatch):
    """The Unsloth memories live in studio.db, not loose files.

    Josh, 2026-12-19: asked for the Unsloth memories and she shelled around
    ~/.unsloth, found only logs, and reported 'no conversation records'.
    """
    import sqlite3, tempfile, os
    from library_runtime import concierge as c
    tmp = tempfile.mkdtemp()
    db = os.path.join(tmp, "studio.db")
    con = sqlite3.connect(db)
    con.execute("create table learned_memory (scope text, project_id int, revision int, entries text)")
    import json as _json
    con.execute("insert into learned_memory values ('personal', null, 1, ?)",
                (_json.dumps({"reply_style": {"value": "User likes short replies"}}),))
    con.execute("create table chat_threads (id text, title text, model_id text, updated_at int)")
    con.execute("create table chat_messages (id int, thread_id text, role text)")
    con.execute("insert into chat_threads values ('t1', 'library functional check', 'qwen', 1797699306583)")
    con.execute("insert into chat_messages values (1, 't1', 'user')")
    con.commit(); con.close()

    monkeypatch.setattr(os.path, "expanduser", lambda p: db if "studio.db" in p else p)
    out = c._studio_sessions(8, "")
    assert "User likes short replies" in out          # learned_memory reached
    assert "library functional check" in out          # session thread reached
    assert "1 msgs" in out                            # message count reported


def test_studio_sessions_reports_missing_db(monkeypatch):
    import os
    from library_runtime import concierge as c
    monkeypatch.setattr(os.path, "expanduser", lambda p: "/nonexistent/studio.db")
    assert "no studio.db" in c._studio_sessions(5, "")


def test_promise_detection(monkeypatch):
    """_is_promise flags narration of future work instead of doing it now."""
    from library_runtime import concierge as c
    assert c._is_promise("I'll read those three Studio logs and report back what's there.")
    assert c._is_promise("Let me check the shelf and see.")
    assert not c._is_promise("loras/ is empty — nothing has been trained yet.")
    assert not c._is_promise("Hey Josh. What do you need?")


def test_native_tool_schemas_cover_the_tools(monkeypatch):
    """Every schema name must be a tool _librarian_tool actually executes."""
    from library_runtime import concierge as c
    names = {s["function"]["name"] for s in c.TOOL_SCHEMAS}
    assert "studio_sessions" in names
    assert "shell" in names
    assert "list_dir" in names
    # each schema must be a well-formed OpenAI function definition
    for s in c.TOOL_SCHEMAS:
        assert s["type"] == "function"
        assert "parameters" in s["function"]
