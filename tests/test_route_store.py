"""RD-L3 — write-first folio/memory protocol + digests. Hermetic: no model,
no live service. Every completed request must produce a readable route folio
and appear in the weekly digest; memory updates must happen on each write."""
import datetime
import json

import pytest

from library_parts import route_store
from library_parts.folios import LibraryEntry


@pytest.fixture(autouse=True)
def box(tmp_path, monkeypatch):
    monkeypatch.setenv("LIBRARY_HOME", str(tmp_path))
    (tmp_path / "library").mkdir(parents=True, exist_ok=True)
    return tmp_path


def make_entry(entry_id="entry_r1", prompt="research unsloth training"):
    return LibraryEntry(entry_id, prompt)


def add_steps(entry):
    entry.add_step(panel_id="orchestrator", action="receive_input",
                   input_data={}, functioning_explanation="input received", output_data={})
    entry.add_step(panel_id="search_panel", action="execute",
                   input_data={"query": "q"}, functioning_explanation="searched the web", output_data={})
    entry.add_step(panel_id="synthesis", action="answer",
                   input_data={}, functioning_explanation="wrote the answer", output_data={})


# ------------------------------------------------ write-first memory updates

def test_every_step_updates_the_route_index():
    entry = make_entry()
    add_steps(entry)
    route = route_store.load_route("entry_r1")
    assert route is not None
    assert len(route["steps"]) == 3          # one route line per folio step
    assert [s["panel"] for s in route["steps"]] == ["orchestrator", "search_panel", "synthesis"]
    # the route file is real JSON on disk (readable route folio)
    path = tmp = route_store._storage_dir() / "entry_r1.json"
    assert path.exists()
    json.loads(path.read_text(encoding="utf-8"))


def test_broken_route_write_never_kills_the_folio(tmp_path, monkeypatch):
    entry = make_entry()
    monkeypatch.setattr(route_store, "record_step",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    entry.add_step(panel_id="x", action="y", input_data={},
                   functioning_explanation="step", output_data={})
    assert len(entry.steps) == 1             # the folio step survived


# ------------------------------------------------------------ finalize route

def test_finalize_stamps_route_and_folds_memory_into_folio():
    entry = make_entry()
    add_steps(entry)
    entry.status = "completed"
    entry.completed_at = datetime.datetime.now().isoformat()
    entry.synthesis = "the answer"
    result = route_store.finalize_route(entry, gateway=None)   # no model: deterministic floor
    assert result["ok"] is True
    assert result["memory_lines"] >= 1
    route = route_store.load_route("entry_r1")
    assert route["request"].startswith("research unsloth")
    assert route["final_answer"] == "the answer"
    assert route["consolidated_memory"]
    assert entry.working_context["route_consolidated"] == route["consolidated_memory"]


def test_finalize_uses_model_calls_when_gateway_present():
    class FakeGateway:
        def execute(self, panel_id, action, params):
            assert panel_id == "prompt_optimizer" and action == "ai_completion"
            return {"response": "- asked about training\n- ran a search\n- wrote the result"}
    entry = make_entry()
    add_steps(entry)
    entry.status = "completed"
    entry.completed_at = datetime.datetime.now().isoformat()
    entry.synthesis = "done"
    result = route_store.finalize_route(entry, gateway=FakeGateway())
    assert result["model_calls"] == 2        # distill + consolidate
    route = route_store.load_route("entry_r1")
    assert route["consolidated_memory"][0].startswith("asked about training")


def test_finalize_feeds_tiered_memory():
    class FakeTiers:
        def __init__(self):
            self.routes = []
        def record_route(self, route, tier="library"):
            self.routes.append((route, tier))
            return {"ok": True}
    tiers = FakeTiers()
    entry = make_entry()
    add_steps(entry)
    entry.status = "completed"
    entry.completed_at = datetime.datetime.now().isoformat()
    entry.synthesis = "done"
    result = route_store.finalize_route(entry, tiers=tiers)
    assert result["tiers"]["ok"] is True
    assert len(tiers.routes) == 1
    assert tiers.routes[0][0]["route_id"] == "entry_r1"
    assert tiers.routes[0][1] == "library"


# ------------------------------------------------------------------ digests

def test_completed_request_appears_in_daily_and_weekly_digest():
    e1 = make_entry("entry_d1", "first request")
    add_steps(e1)
    e1.status = "completed"
    e1.completed_at = datetime.datetime.now().isoformat()
    e1.synthesis = "first result"
    route_store.finalize_route(e1)

    result = route_store.compile_digests()
    assert result["ok"] is True
    ddir = route_store._digest_dir()
    daily = sorted(ddir.glob("daily_*.md"))
    assert len(daily) == 1
    text = daily[0].read_text(encoding="utf-8")
    assert "first request" in text           # the request shows in the daily digest
    weekly = (ddir / "weekly.md").read_text(encoding="utf-8")
    assert "first request" in weekly         # and in the weekly digest


def test_digests_can_be_disabled():
    import os
    os.environ["LIBRARY_DIGEST"] = "0"
    try:
        assert route_store.compile_digests() == {"skipped": "disabled"}
    finally:
        del os.environ["LIBRARY_DIGEST"]


# ------------------------------------------------------------- orchestrator

def test_orchestrator_closes_with_route_store(tmp_path):
    """End-to-end through run_entry: route finalized at completion."""
    from library_parts.orchestrator import Orchestrator

    class FakePanel:
        id = "search_panel"
        name = "search_panel"
        def execute(self, payload, context=None):
            return {"functioning": "ran", "data": {"result": "ok"}}

    class FakeRegistry:
        def __init__(self):
            self.routing_trace = []
            self.panels = {FakePanel.id: FakePanel()}
        def get(self, pid): return self.panels.get(pid)
        def list_panels(self): return [{"id": p.id} for p in self.panels.values()]
        def has_panel(self, pid): return pid in self.panels

    class H(Orchestrator):
        def __init__(self):
            self.registry = FakeRegistry()
            self.memory = type("M", (), {"entries_dir": str(tmp_path / "entries")})()
            self._done = False
        def _reflect_and_decide(self, **kw):
            if self._done:
                return {"is_complete": True, "synthesis": "final"}
            self._done = True
            return {"is_complete": False, "next_panel": "search_panel",
                    "action": "execute", "input_payload": {"query": "q"}}
        def _prepare_panel_input(self, pid, payload, entry, history):
            return dict(payload)
        def _extract_latest_result(self, entry):
            return "latest"

    import activity
    activity.set_live = lambda pid, live: None
    entry = make_entry("entry_e2e")
    result = H().run_entry(entry)
    assert result["closed"] is True
    route = route_store.load_route("entry_e2e")
    assert route is not None
    assert route["status"] == "completed"
    assert route["final_answer"] == "final"
    assert len(route["steps"]) >= 2
