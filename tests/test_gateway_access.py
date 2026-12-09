import os

from gateway import ToolGateway


def test_project_access_is_the_default(monkeypatch):
    # Secure by default (c50c24c lineage): open access is an opt-in a host sets.
    monkeypatch.delenv("LIBRARY_OPEN_ACCESS", raising=False)
    assert ToolGateway().open_access is False
    monkeypatch.setenv("LIBRARY_OPEN_ACCESS", "1")
    assert ToolGateway().open_access is True


def test_gateway_access_can_be_reenabled_at_runtime(monkeypatch):
    monkeypatch.setenv("LIBRARY_OPEN_ACCESS", "0")
    gateway = ToolGateway()
    assert gateway.open_access is False

    assert gateway._do_gateway_config({"open_access": True}) == {
        "status": "success", "open_access": True
    }
    assert gateway._do_gateway_config({"open_access": "off"}) == {
        "status": "success", "open_access": False
    }
    assert gateway._do_gateway_config({"open_access": "yes"}) == {
        "status": "success", "open_access": True
    }


def test_sandbox_mode_resolves_symlinks_before_containment(tmp_path, monkeypatch):
    root = tmp_path / "project"
    outside = tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    (outside / "secret.txt").write_text("not in project", encoding="utf-8")
    link = root / "escape"
    try:
        link.symlink_to(outside, target_is_directory=True)
    except OSError:
        return

    monkeypatch.setattr(ToolGateway, "_BASE_DIR", str(root))
    monkeypatch.setenv("LIBRARY_OPEN_ACCESS", "0")
    gateway = ToolGateway()
    target, error = gateway.resolve_path(str(link / "secret.txt"))
    assert target is None
    assert error and "Sandboxed file access violation" in error["error"]


def test_sandbox_mode_rejects_sibling_prefix_path(tmp_path, monkeypatch):
    root = tmp_path / "project"
    sibling = tmp_path / "project-private"
    root.mkdir()
    sibling.mkdir()
    monkeypatch.setattr(ToolGateway, "_BASE_DIR", str(root))
    monkeypatch.setenv("LIBRARY_OPEN_ACCESS", "0")
    gateway = ToolGateway()
    target, error = gateway.resolve_path(str(sibling / "secret.txt"))
    assert target is None
    assert error and "Sandboxed file access violation" in error["error"]
