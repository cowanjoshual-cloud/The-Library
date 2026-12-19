"""RD-L5 — council room. Hermetic: no model, no live service. Loop detection
must mark near-duplicates as aligned and end a converged sitting; the room's
transcript persists and every sitting files a route through L3."""
import json
import time
from types import SimpleNamespace

import pytest

from library_runtime import council


@pytest.fixture(autouse=True)
def box(tmp_path, monkeypatch):
    monkeypatch.setenv("LIBRARY_HOME", str(tmp_path))
    (tmp_path / "library").mkdir(parents=True, exist_ok=True)
    return tmp_path


def fake_desk():
    return SimpleNamespace(lib=None, note_access=lambda: None)


# ------------------------------------------------------------ loop detection

def test_duplicate_utterances_mark_aligned_and_converged_rounds_end_early(monkeypatch):
    # Every member says the same thing: round 0 speaks, round 1 is all
    # aligned -> the sitting ends without spending further rounds.
    monkeypatch.setattr(council, "_speak", lambda m, d, p, c: "The shelves are in order.")
    replies = []
    out = council.convene(fake_desk(), "is the room in order?",
                          members=[{"id": "a", "name": "A"}, {"id": "b", "name": "B"}],
                          rounds=4, on_reply=replies.append)
    assert out["ok"]
    assert out["rounds"] == 2                      # converged early, not 4
    second_round = [r for r in out["replies"] if r["round"] == 1]
    assert all(r["status"] == "aligned" for r in second_round)
    assert any("agrees with" in r["text"] for r in second_round)


# ------------------------------------------------- persistence + route filing

def test_sitting_persists_transcript_and_files_a_route(monkeypatch):
    answers = iter(["Jarvis view.", "Librarian view.", "extra."])
    monkeypatch.setattr(council, "_speak", lambda m, d, p, c: next(answers))
    out = council.convene(fake_desk(), "what is the state?",
                          members=[{"id": "jarvis", "name": "Jarvis"}], rounds=1)
    assert out["ok"] and out["replies"][0]["status"] == "ok"
    # transcript persisted and readable
    log = council.history()
    assert any(r["role"] == "user" and "state" in r["text"] for r in log)
    assert any(r["sender"] == "Jarvis" for r in log)
    # write-first route file exists with the user message + the reply step
    from library_parts import route_store
    route = route_store.load_route(out["route_id"])
    assert route is not None
    panels = [s["panel"] for s in route["steps"]]
    assert "council" in panels and "council:jarvis" in panels


# ------------------------------------------------------------------ the gate

def test_disabled_and_empty_inputs_fail_honestly(monkeypatch):
    monkeypatch.setattr(council, "_speak", lambda m, d, p, c: "ack")
    out = council.convene(fake_desk(), "hello")
    assert out["ok"]  # enabled by default, members defaulted
    monkeypatch.setattr(council, "enabled", lambda: False)
    assert "disabled" in council.convene(fake_desk(), "hello")["error"]
    monkeypatch.setattr(council, "enabled", lambda: True)
    assert "empty" in council.convene(fake_desk(), "   ")["error"]
