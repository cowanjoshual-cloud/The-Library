from datetime import datetime, timezone

import pytest

from memory_ledger import MemoryLedger


def test_memory_requires_provenance_and_valid_type(tmp_path):
    ledger = MemoryLedger(str(tmp_path / "memory_records.jsonl"))
    with pytest.raises(ValueError, match="source reference"):
        ledger.propose("Operator prefers concise answers")
    with pytest.raises(ValueError, match="Memory type"):
        ledger.propose("Some claim", kind="guess", source_refs=["folio:1"])


def test_candidate_confirmation_retraction_and_replay(tmp_path):
    path = tmp_path / "memory_records.jsonl"
    ledger = MemoryLedger(str(path))
    candidate = ledger.propose(
        "The Library keeps open host access by default",
        kind="preference",
        source_refs=["folio:entry-1"],
        confidence=0.95,
        tags=["library", "access"],
    )
    assert candidate["status"] == "candidate"
    assert ledger.search("open host access") == []
    assert ledger.search("open host access", include_candidates=True)[0]["id"] == candidate["id"]

    active = ledger.confirm(candidate["id"])
    assert active["status"] == "active"
    assert ledger.search("open host access")[0]["source_refs"] == ["folio:entry-1"]

    reloaded = MemoryLedger(str(path))
    assert reloaded.get(candidate["id"])["status"] == "active"
    retracted = reloaded.retract(candidate["id"], "User corrected the preference")
    assert retracted["status"] == "retracted"
    assert MemoryLedger(str(path)).search("open host access") == []
    assert MemoryLedger(str(path)).event_count == 3


def test_supersession_keeps_old_value_for_historical_queries(tmp_path):
    ledger = MemoryLedger(str(tmp_path / "memory_records.jsonl"))
    old = ledger.propose("The pond bridge is 30 feet long", source_refs=["folio:old"])
    ledger.confirm(old["id"])
    change_time = datetime.now(timezone.utc).isoformat()
    new = ledger.supersede(old["id"], "The pond bridge is 40 feet long",
                           source_refs=["folio:new"], valid_from=change_time)

    assert new["status"] == "active"
    assert ledger.search("pond bridge 40 feet")[0]["id"] == new["id"]
    assert ledger.search("pond bridge 30 feet") == []
    past = "2000-01-01T00:00:00+00:00"
    assert ledger.search("pond bridge 30 feet", as_of=past)[0]["id"] == old["id"]
    assert ledger.get(old["id"])["status"] == "superseded"


def test_memory_panel_exposes_propose_confirm_and_recall(tmp_path):
    from gateway import ToolGateway
    from memory import TheLibraryMemory
    from panels import MemoryPanel

    memory = TheLibraryMemory(str(tmp_path / "library"))
    panel = MemoryPanel(memory, ToolGateway())
    proposed = panel.execute({"action": "memory_propose", "content": "The test project uses a single main branch",
                              "type": "decision"}, {"entry_id": "folio-123"})
    assert proposed["status"] == "success"
    record = proposed["data"]["record"]
    assert record["source_refs"] == ["folio:folio-123"]
    assert record["status"] == "candidate"

    confirmed = panel.execute({"action": "memory_confirm", "memory_id": record["id"]})
    assert confirmed["data"]["record"]["status"] == "active"
    recalled = panel.execute({"action": "recall", "query": "single main branch"})
    assert recalled["data"]["claims"][0]["id"] == record["id"]


def test_feedback_is_provenanced_and_smoothly_updates_utility(tmp_path):
    path = tmp_path / "memory_records.jsonl"
    ledger = MemoryLedger(str(path))
    candidate = ledger.propose("The tool returns JSON", source_refs=["folio:source"], confidence=0.8)
    ledger.confirm(candidate["id"])
    with pytest.raises(ValueError, match="task or folio"):
        ledger.record_feedback(candidate["id"], True, "")

    helpful = ledger.record_feedback(candidate["id"], True, "folio:task-1", "Used successfully")
    assert helpful["utility"] == {
        "helpful": 1, "unhelpful": 0, "count": 1, "score": 0.6667,
        "last_feedback_at": helpful["utility"]["last_feedback_at"],
    }
    mixed = ledger.record_feedback(candidate["id"], False, "folio:task-2", "Stale for this version")
    assert mixed["utility"]["count"] == 2
    assert mixed["utility"]["score"] == 0.5
    assert len(MemoryLedger(str(path)).get(candidate["id"])["feedback_events"]) == 2


def test_returned_records_cannot_mutate_the_live_memory_projection(tmp_path):
    ledger = MemoryLedger(str(tmp_path / "memory_records.jsonl"))
    candidate = ledger.propose("The tool returns JSON", source_refs=["folio:source"], tags=["api"])
    ledger.confirm(candidate["id"])
    ledger.record_feedback(candidate["id"], True, "folio:task-1")

    for record in (ledger.get(candidate["id"]), ledger.list()[0], ledger.search("tool JSON")[0]):
        record["source_refs"].append("invented:source")
        record["tags"].append("invented-tag")
        record["utility"]["score"] = 0.0
        record["feedback_events"][0]["note"] = "mutated outside ledger"

    stored = ledger.get(candidate["id"])
    assert stored["source_refs"] == ["folio:source"]
    assert stored["tags"] == ["api"]
    assert stored["utility"]["score"] == 0.6667
    assert stored["feedback_events"][0]["note"] == ""
    assert MemoryLedger(str(tmp_path / "memory_records.jsonl")).get(candidate["id"]) == stored


def test_as_of_search_uses_validity_interval_without_matching_year_in_claim_text(tmp_path):
    ledger = MemoryLedger(str(tmp_path / "memory_records.jsonl"))
    old = ledger.propose("The active gateway policy is project-only access.",
                         source_refs=["folio:old"], claim_key="gateway.policy",
                         valid_from="2026-09-01T00:00:00+00:00")
    ledger.confirm(old["id"])
    ledger.supersede(old["id"], "The active gateway policy is open host access.",
                     source_refs=["folio:new"], valid_from="2026-12-01T00:00:00+00:00")

    hits = ledger.search("What gateway policy applied in November 2026?", as_of="2026-11-15T12:00:00+00:00")
    assert [hit["id"] for hit in hits] == [old["id"]]

def test_superseding_dependency_marks_transitive_procedures_for_review(tmp_path):
    path = tmp_path / "memory_records.jsonl"
    ledger = MemoryLedger(str(path))
    provider = ledger.propose("The active inference provider is Ollama.",
                              source_refs=["folio:provider-old"], claim_key="inference.provider")
    ledger.confirm(provider["id"])
    procedure = ledger.propose("Restart the active inference provider with ollama.service.",
                               kind="procedure", source_refs=["folio:procedure"],
                               claim_key="inference.restart", depends_on=[provider["id"]])
    ledger.confirm(procedure["id"])
    reminder = ledger.propose("The restart instructions are in the runbook.",
                              source_refs=["folio:runbook"], depends_on=[procedure["id"]])
    ledger.confirm(reminder["id"])

    with pytest.raises(ValueError, match="claim that this update will invalidate"):
        ledger.supersede(provider["id"], "The provider depends on its own procedure.",
                         source_refs=["folio:cycle"], claim_key="inference.provider",
                         depends_on=[procedure["id"]])

    current = ledger.supersede(provider["id"], "The active inference provider is Qwen server.",
                               source_refs=["folio:provider-new"], claim_key="inference.provider")

    assert ledger.get(procedure["id"])["status"] == "needs_review"
    assert ledger.get(reminder["id"])["status"] == "needs_review"
    assert procedure["id"] not in {hit["id"] for hit in ledger.search("restart active inference provider")}
    with pytest.raises(ValueError, match="dependencies are active"):
        ledger.confirm(procedure["id"])

    corrected = ledger.supersede(
        procedure["id"], "Restart the Qwen inference provider with hermes-qwen4-q8.service.",
        source_refs=["folio:procedure-new"], depends_on=[current["id"]]
    )
    assert corrected["status"] == "active"
    assert corrected["depends_on"] == [current["id"]]
    assert ledger.get(procedure["id"])["status"] == "superseded"
    assert MemoryLedger(str(path)).get(reminder["id"])["status"] == "needs_review"


def test_retracting_a_source_marks_dependent_claim_for_review(tmp_path):
    ledger = MemoryLedger(str(tmp_path / "memory_records.jsonl"))
    source = ledger.propose("The deployment service is alpha-daemon.", source_refs=["folio:source"])
    ledger.confirm(source["id"])
    dependent = ledger.propose("Restart alpha-daemon for deployment.", kind="procedure",
                               source_refs=["folio:procedure"], depends_on=[source["id"]])
    ledger.confirm(dependent["id"])

    ledger.retract(source["id"], "The provider claim was withdrawn.")

    assert ledger.get(dependent["id"])["status"] == "needs_review"
    assert ledger.search("restart alpha-daemon") == []

def test_claim_key_conflicts_require_explicit_supersession(tmp_path):
    ledger = MemoryLedger(str(tmp_path / "memory_records.jsonl"))
    first = ledger.propose("The active provider is llama.cpp", source_refs=["folio:one"],
                           claim_key="provider.active")
    ledger.confirm(first["id"])
    conflicting = ledger.propose("The active provider is Ollama", source_refs=["folio:two"],
                                 claim_key="provider.active")
    with pytest.raises(ValueError, match="Another active memory"):
        ledger.confirm(conflicting["id"])
    replacement = ledger.supersede(first["id"], "The active provider is Ollama",
                                   source_refs=["folio:two"])
    assert replacement["claim_key"] == "provider.active"
    assert ledger.search("active provider")[0]["id"] == replacement["id"]


def test_memory_validity_interval_is_checked(tmp_path):
    ledger = MemoryLedger(str(tmp_path / "memory_records.jsonl"))
    with pytest.raises(ValueError, match="later than valid_from"):
        ledger.propose("A dated claim", source_refs=["folio:one"],
                       valid_from="2026-12-02", valid_until="2026-12-01")
    with pytest.raises(ValueError, match="ISO-8601"):
        ledger.propose("A dated claim", source_refs=["folio:one"], valid_from="next Tuesday")


def test_claim_key_allows_nonoverlapping_validity_windows(tmp_path):
    ledger = MemoryLedger(str(tmp_path / "memory_records.jsonl"))
    current = ledger.propose("The active provider is llama.cpp", source_refs=["folio:one"],
                             valid_until="2026-12-13", claim_key="provider.active")
    ledger.confirm(current["id"])
    future = ledger.propose("The active provider is Ollama", source_refs=["folio:two"],
                            valid_from="2026-12-13", claim_key="provider.active")
    confirmed = ledger.confirm(future["id"])
    assert confirmed["status"] == "active"
