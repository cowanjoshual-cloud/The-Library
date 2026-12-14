"""Tier-1 core block (item 8b): slot-addressable always-in-context state."""
import json
import os
from types import SimpleNamespace

from memory_ledger import MemoryLedger
from library_runtime.core_block import (
    build_core_block, enabled, estimate_tokens, load_core_block,
    max_tokens, refresh_core_block, slotted_records, status_brief,
)


def _rec(key, content, status="active", rid="id000001", updated="2026-12-14T00:00:00",
         typ="fact", **kw):
    rec = {"claim_key": key, "content": content, "status": status, "id": rid,
           "updated_at": updated, "type": typ, "source_refs": ["folio:x"]}
    rec.update(kw)
    return rec


def test_only_active_currently_valid_slotted_claims_become_slots():
    records = [
        _rec("Studio.Port", "Studio on port 8888"),
        _rec("studio.port", "Studio on port 9999", updated="2026-12-14T01:00:00"),
        _rec("rover.chassis", "wheeled FPV-Rover form"),
        _rec(None, "unslotted claim"),
        _rec("candidate.slot", "not yet confirmed", status="candidate"),
        _rec("dead.slot", "superseded", status="superseded"),
        _rec("future.slot", "not yet valid", valid_from="2999-01-01T00:00:00+00:00"),
        _rec("past.slot", "expired", valid_until="2020-01-01T00:00:00+00:00"),
    ]
    block = build_core_block(records, {"location": "router", "next_need": "check studio"},
                             "I am The Library, open and self-editing.")
    # casefolded delivery; latest update wins the shared slot
    assert block["slots"]["studio.port"]["value"] == "Studio on port 9999"
    assert block["slots"]["rover.chassis"]["value"] == "wheeled FPV-Rover form"
    for absent in ("candidate.slot", "dead.slot", "future.slot", "past.slot"):
        assert absent not in block["slots"]
    assert "[slot:studio.port]" in block["text"]
    assert "[working.next_need] check studio" in block["text"]
    assert block["token_estimate"] <= block["max_tokens"] <= 800


def test_budget_overflow_is_reported_never_silent(monkeypatch):
    monkeypatch.setenv("LIBRARY_TIER1_MAX_TOKENS", "80")
    records = [_rec(f"slot.{i:02d}", "value " + "x" * 200, rid=f"id{i:06d}") for i in range(12)]
    block = build_core_block(records, {}, "")
    assert block["max_tokens"] == 80
    assert estimate_tokens(block["text"]) <= 80
    assert block["omitted_slots"], "overflow must be reported, not dropped silently"
    assert set(block["omitted_slots"]).isdisjoint(block["slots"])


def test_token_cap_is_hard_and_configurable_down(monkeypatch):
    monkeypatch.setenv("LIBRARY_TIER1_MAX_TOKENS", "5000")
    assert max_tokens() == 800  # the <800-token contract is not negotiable
    monkeypatch.setenv("LIBRARY_TIER1_MAX_TOKENS", "100")
    assert max_tokens() == 100
    monkeypatch.setenv("LIBRARY_TIER1_MAX_TOKENS", "junk")
    assert max_tokens() == 800


def test_disabled_lane_renders_no_text(monkeypatch):
    monkeypatch.setenv("LIBRARY_TIER1", "0")
    assert not enabled()
    block = build_core_block([_rec("a.b", "present")], {}, "identity")
    assert block["text"] == "" and block["enabled"] is False
    assert "a.b" in block["slots"]  # structure computed; consumers gate on text


def test_refresh_persists_in_place_and_loads_back(tmp_path):
    storage = str(tmp_path / "library")
    block = refresh_core_block(storage, [_rec("rover.battery", "12V bus")],
                               {"location": "desk"}, "I am The Library.")
    path = os.path.join(storage, "core_block.json")
    assert os.path.isfile(path)
    loaded = load_core_block(storage)
    assert loaded["slots"]["rover.battery"]["value"] == "12V bus"
    assert "[slot:rover.battery] 12V bus" in loaded["text"]
    # in-place update: a changed claim replaces the same slot file content
    refresh_core_block(storage, [_rec("rover.battery", "24V bus")], {"location": "desk"}, "")
    assert load_core_block(storage)["slots"]["rover.battery"]["value"] == "24V bus"
    brief = status_brief(storage)
    assert brief["tier1_core_block"] is True
    assert "rover.battery" in brief["tier1_slots"]


def test_soul_panel_refreshes_block_at_transition(tmp_path):
    project = tmp_path / "project"; project.mkdir()
    (project / "LIBRARIAN_SOUL.md").write_text("# The Library\nI am open, self-editing and curious.")
    (project / "LIBRARIAN_SELF_GUIDE.md").write_text("# Editing\nRead source, change narrowly, verify behavior.")
    storage = tmp_path / "runtime" / "library"
    ledger = MemoryLedger(os.path.join(str(storage), "memory_records.jsonl"))
    rec = ledger.propose("Studio serves the brain lane on port 8888.",
                         source_refs=["folio:abc"], claim_key="library.studio.port")
    ledger.confirm(rec["id"])
    memory = SimpleNamespace(storage_dir=str(storage), ledger=ledger)
    from soul import SoulPanel
    panel = SoulPanel(str(project), memory)
    result = panel.execute({"entry_id": "entry-t1", "location": "router",
                            "phase": "working", "next_need": "studio port?"})
    data = result["data"]
    assert data["core_block"]["slots"]["library.studio.port"]["value"].startswith("Studio serves")
    assert "[slot:library.studio.port]" in data["soul_context"]
    persisted = json.loads((storage / "core_block.json").read_text(encoding="utf-8"))
    assert "library.studio.port" in persisted["slot_names"]


def test_memory_panel_core_block_action_and_confirm_refresh(tmp_path, monkeypatch):
    monkeypatch.delenv("LIBRARY_TIER1_FILE", raising=False)
    from gateway import ToolGateway
    from memory import TheLibraryMemory
    from panels import MemoryPanel
    memory = TheLibraryMemory(str(tmp_path / "library"))
    panel = MemoryPanel(memory, ToolGateway())

    # candidate alone never enters Tier-1 (narrow capture preserved)
    cand = memory.ledger.propose("Kokoro voice is the concierge voice.",
                                  source_refs=["folio:v"], claim_key="library.voice.backend")
    before = panel.execute({"action": "core_block"})
    assert before["status"] == "success"
    assert "library.voice.backend" not in before["data"]["slots"]

    # confirming the claim refreshes the block in place via the panel path
    confirmed = panel.execute({"action": "memory_confirm", "memory_id": cand["id"]})
    assert confirmed["status"] == "success"
    after = panel.execute({"action": "core_block", "next_need": "voice?"})
    assert after["data"]["slots"]["library.voice.backend"]["value"].startswith("Kokoro voice")
    assert "[slot:library.voice.backend]" in after["data"]["text"]

    status = panel.execute({"action": "status"})
    brief = status["data"]["tier1_core_block"]
    assert brief["tier1_core_block"] is True
    assert "library.voice.backend" in brief["tier1_slots"]
    assert brief["tier1_tokens"] <= brief["tier1_max_tokens"] <= 800
