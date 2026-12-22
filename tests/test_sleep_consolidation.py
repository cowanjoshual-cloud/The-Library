"""Sleep-time consolidation: stale-slot diff proposes candidates only.

Narrow-capture guarantee under test: the pass never promotes, supersedes, or
retracts anything itself — it files candidates linked to their folio, and
only the Librarian's explicit confirm_supersede applies the change.
"""
import pytest

from library_runtime.sleep_consolidation import run_sleep_consolidation
from memory_ledger import MemoryLedger

NEW = "2027-01-15T03:00:00+00:00"  # after the claim's confirmation event time (now)
OLD = "2026-12-01T03:00:00+00:00"


def _ledger_with_stale_port(tmp_path):
    ledger = MemoryLedger(str(tmp_path / "memory_records.jsonl"))
    claim = ledger.propose(
        "local model studio serves the Library brain lane on port 9999.",
        source_refs=["folio:old-studio"], claim_key="library.studio.port",
        confidence=0.9, tags=["library", "studio"],
    )
    ledger.confirm(claim["id"])
    return ledger, ledger.get(claim["id"])


def _folio(content, when=NEW, entry_id="entry-new"):
    return {"entry_id": entry_id, "content": content, "created_at": when}


def test_newer_folio_with_different_port_proposes_candidate_only(tmp_path):
    ledger, claim = _ledger_with_stale_port(tmp_path)
    folios = [_folio(
        "The Library brain lane now uses local model studio at "
        "http://127.0.0.1:8888/v1 for chat completions."
    )]

    report = run_sleep_consolidation(ledger, folios)
    assert report["proposed"] == 1
    proposal = report["proposals"][0]
    assert proposal["supersedes"] == claim["id"]
    assert proposal["claim_key"] == "library.studio.port"
    assert proposal["folio_id"] == "folio:entry-new"
    assert "8888" in proposal["assertion"]

    candidate = ledger.get(proposal["candidate_id"])
    assert candidate["status"] == "candidate"  # never auto-promoted
    assert candidate["supersedes"] == claim["id"]
    assert candidate["source_refs"] == ["folio:entry-new"]
    assert candidate["claim_key"] == "library.studio.port"
    # The stale claim is untouched and still the active recall answer.
    assert ledger.get(claim["id"])["status"] == "active"
    assert ledger.search("local model studio port")[0]["id"] == claim["id"]


def test_dry_run_proposes_nothing(tmp_path):
    ledger, _claim = _ledger_with_stale_port(tmp_path)
    folios = [_folio(
        "The Library brain lane now uses local model studio at "
        "http://127.0.0.1:8888/v1 for chat completions."
    )]
    report = run_sleep_consolidation(ledger, folios, dry_run=True)
    assert report["dry_run"] is True
    assert report["proposed"] == 1
    assert "candidate_id" not in report["proposals"][0]
    assert ledger.list(status="candidate") == []


def test_confirm_supersede_applies_only_on_librarian_approval(tmp_path):
    ledger, claim = _ledger_with_stale_port(tmp_path)
    folios = [_folio(
        "The Library brain lane now uses local model studio at "
        "http://127.0.0.1:8888/v1 for chat completions."
    )]
    candidate_id = run_sleep_consolidation(ledger, folios)["proposals"][0]["candidate_id"]

    replacement = ledger.confirm_supersede(candidate_id)
    assert replacement["status"] == "active"
    assert replacement["supersedes"] == claim["id"]
    assert "8888" in replacement["content"]
    assert ledger.get(claim["id"])["status"] == "superseded"
    assert ledger.get(candidate_id)["status"] == "retracted"  # consumed
    # Replacement's validity starts at the folio's timestamp (2027 in this
    # fixture), so query as of after it takes effect.
    hits = ledger.search("local model studio 8888", as_of="2027-02-01T00:00:00+00:00")
    assert hits[0]["id"] == replacement["id"]

    # Replay: the whole lifecycle survives a reload.
    reloaded = MemoryLedger(str(tmp_path / "memory_records.jsonl"))
    assert reloaded.get(replacement["id"])["status"] == "active"
    assert reloaded.get(claim["id"])["status"] == "superseded"


def test_same_port_value_is_corroboration_not_staleness(tmp_path):
    ledger = MemoryLedger(str(tmp_path / "memory_records.jsonl"))
    claim = ledger.propose(
        "local model studio serves the Library brain lane on port 8888.",
        source_refs=["folio:old"], claim_key="library.studio.port",
    )
    ledger.confirm(claim["id"])
    folios = [_folio(
        "The Library brain lane now uses local model studio at "
        "http://127.0.0.1:8888/v1 for chat completions."
    )]
    assert run_sleep_consolidation(ledger, folios)["proposed"] == 0
    assert ledger.list(status="candidate") == []


def test_older_folio_never_proposes_against_newer_claim(tmp_path):
    ledger, _claim = _ledger_with_stale_port(tmp_path)
    folios = [_folio(
        "The Library brain lane now uses local model studio at "
        "http://127.0.0.1:8888/v1 for chat completions.", when=OLD,
    )]
    assert run_sleep_consolidation(ledger, folios)["proposed"] == 0


def test_unrelated_folio_and_rerun_dedup(tmp_path):
    ledger, _claim = _ledger_with_stale_port(tmp_path)
    unrelated = [_folio("The pond bridge garden compost schedule moved to :7777 weekly.")]
    assert run_sleep_consolidation(ledger, unrelated)["proposed"] == 0

    folios = [_folio(
        "The Library brain lane now uses local model studio at "
        "http://127.0.0.1:8888/v1 for chat completions."
    )]
    assert run_sleep_consolidation(ledger, folios)["proposed"] == 1
    # Second pass: an identical candidate already exists — no duplicates.
    assert run_sleep_consolidation(ledger, folios)["proposed"] == 0
    assert len(ledger.list(status="candidate")) == 1


def test_new_path_against_stale_slot(tmp_path):
    ledger = MemoryLedger(str(tmp_path / "memory_records.jsonl"))
    claim = ledger.propose(
        "The Library service unit lives at /home/user/.config/systemd/user/old-library.service.",
        source_refs=["folio:old-unit"], claim_key="library.service.path", tags=["library"],
    )
    ledger.confirm(claim["id"])
    folios = [_folio(
        "The Library service unit now lives at "
        "/home/user/.config/systemd/user/the-library.service on this host."
    )]
    report = run_sleep_consolidation(ledger, folios)
    assert report["proposed"] == 1
    assert "the-library.service" in report["proposals"][0]["assertion"]


def test_supersedes_validation_and_plain_candidate_rejection(tmp_path):
    ledger, claim = _ledger_with_stale_port(tmp_path)
    with pytest.raises(KeyError, match="Unknown memory id"):
        ledger.propose("Some new value", source_refs=["folio:x"], supersedes="nope")
    plain = ledger.propose("An ordinary candidate claim", source_refs=["folio:x"])
    with pytest.raises(ValueError, match="does not propose a supersession"):
        ledger.confirm_supersede(plain["id"])
    assert ledger.get(claim["id"])["status"] == "active"


def test_memory_panel_sleep_consolidation_actions(tmp_path):
    from gateway import ToolGateway
    from memory import TheLibraryMemory
    from panels import MemoryPanel

    memory = TheLibraryMemory(str(tmp_path / "library"))
    claim = memory.ledger.propose(
        "local model studio serves the Library brain lane on port 9999.",
        source_refs=["folio:old-studio"], claim_key="library.studio.port",
        tags=["library", "studio"],
    )
    memory.ledger.confirm(claim["id"])
    memory.nodes.append({
        "entry_id": "entry-panel", "is_knowledge": False,
        "created_at": NEW,
        "content": (
            "The Library brain lane now uses local model studio at "
            "http://127.0.0.1:8888/v1 for chat completions."
        ),
    })
    panel = MemoryPanel(memory, ToolGateway())

    dry = panel.execute({"action": "sleep_consolidation", "dry_run": True})
    assert dry["status"] == "success"
    assert dry["data"]["proposed"] == 1
    assert memory.ledger.list(status="candidate") == []

    run = panel.execute({"action": "sleep_consolidation"})
    assert run["status"] == "success"
    candidate_id = run["data"]["proposals"][0]["candidate_id"]
    assert memory.ledger.get(candidate_id)["status"] == "candidate"
    assert memory.ledger.get(claim["id"])["status"] == "active"

    confirmed = panel.execute(
        {"action": "memory_confirm_supersede", "memory_id": candidate_id}
    )
    assert confirmed["status"] == "success"
    assert confirmed["data"]["record"]["status"] == "active"
    assert memory.ledger.get(claim["id"])["status"] == "superseded"
