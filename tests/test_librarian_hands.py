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
