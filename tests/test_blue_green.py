import json
import os
from pathlib import Path
import subprocess
from types import SimpleNamespace

from fastapi.testclient import TestClient
import pytest

from document_rag import DocumentRAG
from gateway import ToolGateway
from library_runtime import blue_green, tools, upgrade_sandbox
from library_parts.panel_blue_green import BlueGreenPanel
from model_registry import ModelRegistry
import model_defaults
from panels import PanelRegistry


@pytest.fixture
def blue(tmp_path):
    repo = tmp_path / "blue"
    home = tmp_path / "real-home"
    home.mkdir()
    repo.mkdir()
    (repo / "tests").mkdir()
    (repo / "main.py").write_text("VALUE = 1\n")
    (repo / "tests" / "test_original.py").write_text("def test_original(): assert True\n")
    (repo / ".gitignore").write_text("library/\n.env\n")
    env = {**os.environ, "GIT_AUTHOR_NAME": "Fixture", "GIT_COMMITTER_NAME": "Fixture",
           "GIT_AUTHOR_EMAIL": "fixture@example.test", "GIT_COMMITTER_EMAIL": "fixture@example.test"}
    for args in (("init", "-q"), ("add", "-A"), ("commit", "-qm", "baseline")):
        subprocess.run(["git", *args], cwd=repo, env=env, check=True)
    (repo / ".env").write_text("FAKE_TEST_CREDENTIAL=not-production")
    (home / "library").mkdir()
    (home / "library" / "private.txt").write_text("NEVER_INCLUDE_FAKE_PRIVATE_DATA")
    return repo, home


EDITS = [{"path": "main.py", "old": "VALUE = 1", "new": "VALUE = 2"}]


@pytest.fixture
def simulated(monkeypatch):
    calls = []

    def accept(candidate, driver, original_tests, *, changed_tests):
        assert candidate.parent != candidate
        assert not (candidate / ".git").exists()
        assert not (candidate / ".env").exists()
        assert not (candidate / "library").exists()
        assert not (candidate / "library" / "private.txt").exists()
        assert candidate / "tests" != original_tests
        assert "assert True" in (original_tests / "test_original.py").read_text()
        assert "assert lib.base_dir" in driver.read_text() and "/candidate/tests" in driver.read_text()
        calls.append((candidate, (candidate / "main.py").read_text(), changed_tests))

    monkeypatch.setattr(blue_green, "rehearse", accept)
    return calls


def test_registry_dispatch_prepare_promote_and_rollback_preserve_blue(blue, simulated, monkeypatch):
    repo, home = blue
    monkeypatch.setattr(ModelRegistry, "load_models", lambda self: None)
    monkeypatch.setitem(model_defaults._cache, "default_model", "fixture")
    monkeypatch.setattr("library_parts.panel_blue_green.SOURCE_ROOT", repo)
    monkeypatch.setenv("LIBRARY_HOME", str(home))
    registry = PanelRegistry(ModelRegistry(), ToolGateway())
    panel = registry.get("blue_green")
    assert isinstance(panel, BlueGreenPanel)
    book = SimpleNamespace(lib=SimpleNamespace(panel_registry=registry), entry=SimpleNamespace(id="fixture"))
    command = lambda **args: tools.execute(book, None, "coding", "blue_green", args)

    out = command(action="rehearse", changes=EDITS + [
        {"path": "tests/test_original.py", "content": "def test_original(): assert False\n"}
    ])
    assert out["status"] == "success" and simulated[0][1:] == ("VALUE = 2\n", True)
    assert not simulated[0][0].exists()
    assert blue_green.selected_source(repo, home) == repo
    assert command(action="promote", receipt=out["receipt"], content="untrusted")["status"] == "error"
    result = command(action="promote", receipt=out["receipt"])
    assert result["release"] == out["candidate"]
    green = blue_green.selected_source(repo, home)
    assert green != repo and (green / "main.py").read_text() == "VALUE = 2\n"
    assert (repo / "main.py").read_text() == "VALUE = 1\n"
    assert (home / "library" / "private.txt").read_text() == "NEVER_INCLUDE_FAKE_PRIVATE_DATA"
    assert command(action="status")["running"] == "blue"
    assert command(action="promote", receipt=out["receipt"])["status"] == "error"
    assert command(action="rollback")["selected"] is None
    assert blue_green.selected_source(repo, home) == repo
    assert green.is_dir()


def test_forged_receipt_and_changed_baseline_fail_closed(blue, simulated):
    repo, home = blue
    manager = blue_green.UpgradeManager(repo, home / "library")
    with pytest.raises(blue_green.UpgradeError, match="No current"):
        manager.promote("forged")
    receipt = manager.prepare(EDITS)["receipt"]
    (repo / "main.py").write_text("VALUE = 10\n")
    with pytest.raises(blue_green.UpgradeError, match="tracked changes"):
        manager.promote(receipt)
    assert blue_green.selected_source(repo, home) == repo
    assert not (manager.state / "releases").exists()
    assert (repo / "main.py").read_text() == "VALUE = 10\n"


@pytest.mark.parametrize("failure", ["namespace denied", "no test marker", "test failure"])
def test_failed_sandbox_never_creates_receipt_or_selection(blue, monkeypatch, failure):
    repo, home = blue

    def decline(*args, **kwargs):
        raise upgrade_sandbox.RehearsalError(failure)

    monkeypatch.setattr(blue_green, "rehearse", decline)
    manager = blue_green.UpgradeManager(repo, home / "library")
    result = blue_green.run_action(manager, "rehearse", {"changes": EDITS})
    assert result["status"] == "error" and "receipt" not in result
    assert blue_green.selected_source(repo, home) == repo
    assert not manager.state.exists()


def test_rehearsals_do_not_compete_for_resources(blue, monkeypatch):
    repo, home = blue
    manager = blue_green.UpgradeManager(repo, home / "library")

    def running(*args, **kwargs):
        with pytest.raises(blue_green.UpgradeError, match="already running"):
            manager.prepare(EDITS)

    monkeypatch.setattr(blue_green, "rehearse", running)
    assert manager.prepare(EDITS)["status"] == "success"


def test_competing_receipts_cannot_overwrite_selected_release(blue, simulated):
    repo, home = blue
    manager = blue_green.UpgradeManager(repo, home / "library")
    first = manager.prepare(EDITS)["receipt"]
    second = manager.prepare([{"path": "main.py", "content": "VALUE = 3\n"}])["receipt"]
    manager.promote(first)
    with pytest.raises(blue_green.UpgradeError, match="selection changed"):
        manager.promote(second)
    green = blue_green.selected_source(repo, home)
    assert (green / "main.py").read_text() == "VALUE = 2\n"
    (green / "main.py").write_text("VALUE = 99\n")
    with pytest.raises(blue_green.UpgradeError, match="bytes changed"):
        blue_green.selected_source(repo, home)
    manager.rollback()
    assert blue_green.selected_source(repo, home) == repo


def test_receipt_after_expiry_is_not_promoted(blue, simulated, monkeypatch):
    repo, home = blue
    clock = [0]
    monkeypatch.setattr(blue_green.time, "monotonic", lambda: clock[0])
    manager = blue_green.UpgradeManager(repo, home / "library")
    receipt = manager.prepare(EDITS)["receipt"]
    clock[0] = blue_green.RECEIPT_SECONDS
    with pytest.raises(blue_green.UpgradeError, match="No current"):
        manager.promote(receipt)
    assert blue_green.selected_source(repo, home) == repo


def test_default_rag_does_not_index_inactive_release(blue, simulated):
    repo, home = blue
    manager = blue_green.UpgradeManager(repo, home / "library")
    rehearsal = manager.prepare([{"path": "main.py", "content": "upgradetestprivatemarker = 2\n"}])
    manager.promote(rehearsal["receipt"])
    green = blue_green.selected_source(repo, home)
    assert (green / "main.py").exists()
    blue_index = DocumentRAG(str(repo), str(home / "library"))
    blue_index.refresh()
    assert not blue_index.search("upgradetestprivatemarker")
    green_index = DocumentRAG(str(green), str(home / "library"))
    green_index.refresh()
    assert any(hit["path"] == str(green / "main.py") for hit in green_index.search("upgradetestprivatemarker"))


def test_gui_and_gateway_core_boundaries_are_not_general_access_controls(tmp_path, monkeypatch):
    monkeypatch.setenv("LIBRARY_OPEN_ACCESS", "1")  # pinned: the test asserts the mode is unchanged
    from gui import app
    client = TestClient(app)
    code = "raise RuntimeError('must not execute in the live process')"
    assert client.post("/api/panel/terminal/code", json={"code": code}).status_code == 409
    assert client.post("/api/panels", json={"id": "self_modifier", "code": code}).status_code == 400
    assert client.delete("/api/panels/terminal").json() == {"ok": False}
    forged = client.post("/api/panel/blue_green/run", json={"input": json.dumps(
        {"action": "promote", "receipt": "fake"})}).json()
    assert forged["status"] == "error" and "No current passing rehearsal" in forged["error"]
    protected = Path(__file__).resolve().parents[1] / "main.py"
    original = protected.read_bytes()
    outside = tmp_path / "backup.py"
    outside.write_text(code)
    for edit in ({"action": "write_source", "path": str(protected), "content": code},
                 {"action": "apply_patch", "path": str(protected), "old": "class TheLibrary:", "new": code},
                 {"action": "restore", "backup_path": str(outside), "to": str(protected)}):
        result = client.post("/api/panel/self_modifier/run", json=edit).json()
        assert result["status"] == "error" and "Blue/Green" in result["error"]
    assert protected.read_bytes() == original
    gateway = ToolGateway()
    assert gateway.execute("library_core", "module_reload", {"module": "main"})["status"] == "error"
    assert gateway.open_access
