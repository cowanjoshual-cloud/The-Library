import json
from types import SimpleNamespace

from soul import SoulPanel


def test_soul_reloads_identity_and_writes_current_and_entry_state(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    (project / "LIBRARIAN_SOUL.md").write_text("# The Library\nI am open, self-editing and curious.", encoding="utf-8")
    (project / "LIBRARIAN_SELF_GUIDE.md").write_text(
        "# Editing\nRead source, change narrowly, verify behavior.\n\n"
        "# Memory\nWrite the folio before retrieving context.", encoding="utf-8")
    memory = SimpleNamespace(storage_dir=str(tmp_path / "runtime" / "library"))
    panel = SoulPanel(str(project), memory)
    result = panel.execute({
        "entry_id": "entry-test", "location": "prompt_optimizer",
        "phase": "before_panel", "next_need": "edit memory code",
        "memory_refs": ["entry-older"],
        "last_step": {"panel_id": "router", "action": "route", "output_data": "inspect memory"},
    })
    data = result["data"]
    assert data["state"]["location"] == "prompt_optimizer"
    assert data["state"]["next_need"] == "edit memory code"
    assert "self-editing" in data["identity"]
    assert "Read source" in data["soul_context"]
    current = json.loads((tmp_path / "runtime" / "library" / "soul" / "current.json").read_text(encoding="utf-8"))
    assert current["entry_id"] == "entry-test"
    journals = list((tmp_path / "runtime" / "library" / "soul" / "entries").glob("*.jsonl"))
    assert len(journals) == 1
