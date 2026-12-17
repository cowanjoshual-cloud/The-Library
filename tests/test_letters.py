"""Letterbox view test.

The evolution run trimmed this suite on 2026-12-17 and lost the fixture and
imports; restored here. The view action opens a letter as a folio page and
marks it read (the spec the stub asserted).
"""
import pytest

from library_runtime import letters
from library_parts.panel_letters import LettersPanel


@pytest.fixture(autouse=True)
def box(tmp_path, monkeypatch):
    monkeypatch.setenv("LIBRARY_HOME", str(tmp_path))
    monkeypatch.setenv("LIBRARY_LETTERS_MESH_TARGETS", "P920")
    monkeypatch.setattr(letters, "_mesh_post",
                        lambda text, target: {"ok": True, "target": target})


def test_view_letter(box):
    letter = letters.create("Josh", "Librarian", "Test letter content")
    panel = LettersPanel()
    panel.lib = object()
    result = panel.execute({"action": "view", "letter_id": letter["id"]})
    assert result["status"] == "success"
    assert "Test letter content" in result["data"]["letter"]["body"]
    assert result["data"]["letter"]["status"] == "read"