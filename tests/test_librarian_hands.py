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


def test_tool_line_is_executed_not_shown(monkeypatch):
    ran = []
    monkeypatch.setattr(concierge, "_librarian_tool",
                        lambda desk, name, args: ran.append(name)
                        or "loras/ is empty")
    gateway = _FakeGateway([
        {"response": 'TOOL: list_dir {"path": "loras"}'},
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


def test_tool_markup_never_leaks_when_rounds_exhausted(monkeypatch):
    """Even if she only emits TOOL lines, the markup must not surface as text."""
    monkeypatch.setattr(concierge, "_librarian_tool", lambda desk, name, args: "obs")
    gateway = _FakeGateway([{"response": "TOOL: recent_work {}"}] * 8)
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


def test_promise_instead_of_action_gets_nudged(monkeypatch):
    """"I'll read the logs and report back" is chatter; nudge, then act."""
    from library_runtime import concierge as c
    assert c._is_promise("I'll read those three Studio logs and report back what's there.")
    assert c._is_promise("Let me check the shelf and see.")
    assert not c._is_promise("loras/ is empty — nothing has been trained yet.")
    assert not c._is_promise("Hey Josh. What do you need?")

    calls = {"n": 0}

    def _reply(desk, system, prompt, num_predict=500):
        calls["n"] += 1
        if calls["n"] == 1:
            return "I'll read those three Studio logs and report back what's there."
        return "The logs show three Studio restarts today; nothing about sessions."

    monkeypatch.setattr(c, "local_reply", _reply)
    monkeypatch.setattr(c.time, "sleep", lambda *_: None)
    c.HISTORY["librarian"].clear()
    out = c.respond(_FakeDesk(_FakeGateway([{}]), ), "look at the logs", direct=True)
    assert calls["n"] >= 2                     # the nudge forced a second pass
    assert "report back" not in out["final_answer"] or "logs show" in out["final_answer"]
    assert "TOOL:" not in out["final_answer"]
