"""REDESIGN L2 — the orchestrator: write-first folio loop, improver at every
hop, thorough loop detection, entry-point return. Hermetic: fake registry,
fake panels, scripted router decisions (no model calls)."""
import pytest

from library_parts.orchestrator import Orchestrator
from library_parts.folios import LibraryEntry


class FakePanel:
    def __init__(self, pid, result="ok"):
        self.id = pid
        self.name = pid
        self.calls = []
        self._result = result

    def execute(self, payload, context=None):
        self.calls.append(payload)
        return {"functioning": f"fake {self.id} ran", "data": {"result": self._result}}


class FakeRegistry:
    def __init__(self, panels=()):
        self.panels = {p.id: p for p in panels}
        self.routing_trace = []

    def get(self, pid):
        return self.panels.get(pid)

    def list_panels(self):
        return [{"id": p.id} for p in self.panels.values()]

    def has_panel(self, pid):
        return pid in self.panels


class Harness(Orchestrator):
    def __init__(self, tmp_path, decisions, registry=None):
        self.registry = registry or FakeRegistry()
        self._decisions = list(decisions)
        self.memory = type("M", (), {"entries_dir": str(tmp_path / "entries")})()

    def _reflect_and_decide(self, **kw):
        if not self._decisions:
            return {"is_complete": True, "synthesis": "exhausted"}
        return self._decisions.pop(0)

    def _prepare_panel_input(self, pid, payload, entry, history):
        return dict(payload)

    def _extract_latest_result(self, entry):
        return "latest-result"


def make_entry(tmp_path, entry_point=None):
    entry = LibraryEntry("entry_test_1", "do the thing", entry_point=entry_point)
    return entry


def complete_decision(synthesis="all done"):
    return {"is_complete": True, "synthesis": synthesis}


def panel_decision(pid, payload=None):
    return {"is_complete": False, "next_panel": pid, "action": "execute",
            "input_payload": payload or {"query": "q"}}


@pytest.fixture(autouse=True)
def no_activity(monkeypatch, tmp_path):
    import activity
    monkeypatch.setattr(activity, "set_live", lambda pid, live: None)
    monkeypatch.setattr(activity, "ACTIVITY_DIR", str(tmp_path / "activity"), raising=False)


def test_write_first_and_completion(tmp_path):
    panel = FakePanel("search_panel")
    harness = Harness(tmp_path, [panel_decision("search_panel"), complete_decision()],
                      registry=FakeRegistry([panel]))
    entry = make_entry(tmp_path)
    result = harness.run_entry(entry)

    assert result["closed"] is True
    assert result["final_answer"] == "all done"
    assert entry.status == "completed"
    # write-first: input lands on the folio BEFORE anything else runs
    assert entry.steps[0].panel_id == "orchestrator"
    assert entry.steps[0].action == "receive_input"
    assert panel.calls  # the panel actually ran
    assert entry.steps[-1].action == "close_folio"
    # the folio is saved to disk
    import os
    assert os.path.exists(os.path.join(tmp_path / "entries", "entry_test_1.json"))


def test_entry_point_return(tmp_path):
    harness = Harness(tmp_path, [complete_decision()], registry=FakeRegistry())
    entry = make_entry(tmp_path, entry_point="letters")
    result = harness.run_entry(entry)
    assert result["entry_point"] == "letters"
    close = entry.steps[-1]
    assert close.input_data["entry_point"] == "letters"


def test_improver_runs_before_panel_dispatch(tmp_path):
    improver = FakePanel("prompt_optimizer")
    panel = FakePanel("search_panel")
    harness = Harness(tmp_path, [panel_decision("search_panel"), complete_decision()],
                      registry=FakeRegistry([improver, panel]))
    entry = make_entry(tmp_path)
    harness.run_entry(entry)

    actions = [(s.panel_id, s.action) for s in entry.steps]
    # two opening improver passes, then a pre-panel improver pass, then dispatch
    assert ("prompt_optimizer", "improve_pass_1") in actions
    assert ("prompt_optimizer", "improve_pass_2") in actions
    assert ("prompt_optimizer", "improve_for_panel") in actions
    # dispatch recorded before the panel executed (write-first ordering)
    dispatch_idx = actions.index(("AutonomousRouter", "panel_dispatch"))
    panel_idx = actions.index(("search_panel", "execute"))
    assert dispatch_idx < panel_idx


def test_loop_detection_forces_escalation_instead_of_closing(tmp_path):
    panel = FakePanel("search_panel")
    # A router that always returns the same panel decision for 8 bounces,
    # then declares completion — decisions never run out early, so the loop
    # only ends via completion or loop detection. Loop detection must force
    # escalation instead of closing.
    call_count = [0]
    class SpinHarness(Harness):
        def _reflect_and_decide(self, **kw):
            call_count[0] += 1
            if call_count[0] > 8:
                return {"is_complete": True, "synthesis": "finally resolved"}
            return panel_decision("search_panel", {"query": "same"})
    harness = SpinHarness(tmp_path, [], registry=FakeRegistry([panel]))
    entry = make_entry(tmp_path)
    result = harness.run_entry(entry)

    # The entry completed via the router's own is_complete, not loop closure.
    assert result["closed"] is True
    assert result["final_answer"] == "finally resolved"
    assert entry.status == "completed"
    # Loop detection fired with escalation notes — the loop was broken by
    # forcing a radical approach, not by closing the folio prematurely.
    break_notes = [s for s in entry.steps
                   if s.panel_id == "orchestrator" and "Loop break" in str(s.input_data)]
    assert break_notes
    # Escalation level rises with consecutive repeats.
    esc_steps = [s for s in entry.steps if s.panel_id == "orchestrator"
                 and "Escalation level" in str(s.input_data)]
    assert esc_steps


def test_missing_panel_closes_with_latest_result(tmp_path):
    harness = Harness(tmp_path, [panel_decision("ghost_panel"), complete_decision()],
                      registry=FakeRegistry())
    entry = make_entry(tmp_path)
    result = harness.run_entry(entry)
    assert result["final_answer"] == "latest-result"
    assert entry.status == "completed"


def test_orchestrator_disabled_by_default(monkeypatch):
    monkeypatch.delenv("RD_ORCHESTRATOR", raising=False)
    harness = Harness.__new__(Harness)
    assert harness.orchestrator_enabled() is False
    monkeypatch.setenv("RD_ORCHESTRATOR", "1")
    assert harness.orchestrator_enabled() is True
