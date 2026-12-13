import json
from pathlib import Path
import pytest
from librarian import TheLibrarian
from main import TheLibrary
from library_runtime import director, specialists, theme, concierge
from library_runtime.queue import Desk
from library_runtime.mesh import addressed
from library_runtime.plugins import editable, install
from library_runtime.tools import success
import hot_panels


@pytest.fixture
def desk(tmp_path, monkeypatch):
    monkeypatch.setattr(TheLibrarian, "start_background", lambda *_: None)
    monkeypatch.setattr(TheLibrarian, "schedule_maintenance", lambda *_: None)
    monkeypatch.setattr(hot_panels, "LIVE_DIR", str(tmp_path / "panels"))
    monkeypatch.setenv("LIBRARY_LIBRARIAN_MODEL", "lead")
    monkeypatch.setenv("LIBRARY_CODING_MODEL", "worker")
    monkeypatch.setenv("LIBRARY_REVIEWER_MODEL", "check")
    return Desk(TheLibrary(str(tmp_path)))


def run(desk, text):
    return desk.lib.process_input("test", text, directed=True)


def script(monkeypatch, choices, actions):
    def ask(*args):
        return choices.pop(0)
    monkeypatch.setattr(director, "ask", ask)
    monkeypatch.setattr(specialists, "ask", lambda *a, **k: actions.pop(0))


def test_no_premature_success_and_independent_verification(desk, monkeypatch):
    decisions = [{"decision":"accept","report":"unsupported"},
                 {"decision":"dispatch","panel":"coding","task":"read file"},
                 {"decision":"accept","report":"still unsupported"},
                 {"decision":"retry","panel":"coding","task":"try again"},
                 {"decision":"verify","panel":"reviewer","task":"check"},
                 {"decision":"accept","report":"verified"}]
    sample = Path(desk.lib.base_dir) / "sample"
    sample.write_text("result")
    events = [{"tool":"file_read","args":{"path":str(sample)+"-missing"}},
              {"tool":"file_read","args":{"path":str(sample)}},
              {"tool":"assessment","args":{"finding":"matches"}}]
    script(monkeypatch, decisions, events)
    result = run(desk, "read and verify the sample")
    assert result["final_answer"] == "verified"
    assert not decisions and not events
    steps = result["panel_trace"]
    assert [s["output_data"]["ok"] for s in steps if s["action"] == "evidence"] == [False, True, True]
    assert [s["output_data"]["model"] for s in steps if s["action"]=="dispatch"] == ["worker","worker","check"]
    assert Path(result["markdown_path"]).is_file()


def test_style_appears_only_after_review(desk, monkeypatch):
    script(monkeypatch,[{"decision":"dispatch","panel":"coding","task":"set font"},
                        {"decision":"blocked","report":"wrong value"}],[])
    monkeypatch.setattr("library_runtime.models.ask",lambda *a: {"chatSize": 23})
    assert run(desk,"make the chat font 22px")["status"] == "failed"
    assert not theme.Theme(desk.lib).path.exists()
    script(monkeypatch,[{"decision":"dispatch","panel":"coding","task":"set font"},
                        {"decision":"accept","report":"changed"}],[])
    assert run(desk,"make the chat font 23px")["status"] == "success"
    assert theme.Theme(desk.lib).read()["chatSize"] == 23


@pytest.mark.parametrize("out", [{"status":"timeout"},{"error":"failed"},{"exit_code":1},
                                  {"status":"success","data":{"error":"offline"}},{}])
def test_tool_failure_cannot_be_approved(out):
    assert not success(out)


def test_jarvis_stays_available_and_deduplicates_delivery(desk, monkeypatch):
    monkeypatch.setattr(concierge, 'chat', lambda text, emit: 'Hi from Google')
    a=concierge.respond(desk,"Read /etc/hostname","mesh","same-id")
    b=concierge.respond(desk,"Read /etc/hostname","mesh","same-id")
    assert a==b and len(desk.jobs()) == 1
    assert "job" not in concierge.respond(desk,"hello")
    assert Desk(desk.lib).select()["id"] == a["job"]


def test_idle_work_is_persistent_and_yields_to_user(desk):
    desk.interval=10
    desk.pause(True)
    desk.next_idle=0
    assert desk.select() is None
    desk.pause(False)
    assert desk.select()["owner"]=="idle"
    desk.enqueue("Priority work")
    assert desk.select()["owner"]=="jarvis"


def test_room_only_direct():
    message=dict(type="request",source_target="Jarvis",target="Jarvis",body="hello",id="a")
    assert addressed(message,"Jarvis")
    assert not addressed({**message, "source_target":"@all"},"Jarvis")
    assert not addressed({**message, "mode":"consult"},"Jarvis")


def test_hotload_and_failed_build_preserve_last_panel(desk):
    source=editable(desk.lib,"terminal")
    assert install(desk.lib,"terminal",source)["applied"]
    active=desk.lib.panel_registry.get("terminal")
    assert not install(desk.lib,"terminal","x=42")["ok"]
    assert hot_panels.read_source("terminal")==source
    assert desk.lib.panel_registry.get("terminal") is active
