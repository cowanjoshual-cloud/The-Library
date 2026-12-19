"""The chat lane must never claim a real answer when the model didn't give one.

2026-12-16: a 5-second discovery hiccup while Unsloth Studio was busy made
the Librarian fall back to a canned reply — and the panel trace still
reported "answered directly (local model)". The library was lying to
itself. These tests pin the honesty: one retry before degrading, and a
degraded trace that says so.
"""
import library_runtime.concierge as concierge


class _FakeGateway:
    """Returns queued results; empty queue = provider error."""

    def __init__(self, results):
        self._results = list(results)
        self.calls = 0

    def execute(self, panel, action, params):
        self.calls += 1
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


def _chat(gateway, monkeypatch):
    monkeypatch.setattr(concierge.time, "sleep", lambda *_: None)
    concierge.HISTORY["librarian"].clear()
    return concierge.respond(_FakeDesk(gateway), "hello", direct=True)


def test_retry_recovers_real_answer(monkeypatch):
    out = _chat(_FakeGateway([{}, {"response": "real answer"}]), monkeypatch)
    assert out["final_answer"] == "real answer"
    trace = out["panel_trace"][0]
    assert trace["output_data"]["degraded"] is False
    assert "answered directly" in trace["functioning"]


def test_degraded_trace_is_honest(monkeypatch):
    gateway = _FakeGateway([{}, {}])
    out = _chat(gateway, monkeypatch)
    # The degraded answer is the grounded fallback: it says the model is
    # unreachable and answers from the Library's own records (was a canned
    # "couldn't reach" line before the grounded fallback landed).
    assert "unreachable" in out["final_answer"]
    assert gateway.calls == 2  # retried once before degrading
    trace = out["panel_trace"][0]
    assert trace["output_data"]["degraded"] is True
    assert "answered directly" not in trace["functioning"]
    assert "grounded" in trace["functioning"]  # says it did NOT answer directly


def test_empty_discovery_is_not_cached(monkeypatch):
    """A failed discovery must not poison the catalog for the whole TTL."""
    import model_defaults as md
    from library_runtime import http_client

    base = "http://stub/v1"
    monkeypatch.setattr(md, "compatible_base_url", lambda: base)
    monkeypatch.setattr(md, "compatible_api_key", lambda: None)
    monkeypatch.setattr(md.time, "sleep", lambda *_: None)
    md._cache.pop(f"compatible_models:{base}", None)

    calls = {"n": 0}

    def flaky_get_json(url, timeout=5, headers=None):
        calls["n"] += 1
        if calls["n"] <= 2:  # both attempts of the first call fail
            raise TimeoutError("studio busy")
        return {"data": [{"id": "m1", "loaded": True}]}

    monkeypatch.setattr(http_client, "get_json", flaky_get_json)

    assert md._compatible_model_ids(refresh=True) == []
    # Empty result was NOT cached: the next call must reach the provider
    # again and pick the recovered model up.
    assert md._compatible_model_ids() == ["m1"]
    assert calls["n"] == 3