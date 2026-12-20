"""L-62 — drift watchdog repo-sync is push-aware.

The 2026-12-19/20 outage stranded 7 commits locally while the watchdog sat
paused and its state file kept saying "in-sync". These tests prove the loop
closes: queued commits push automatically when origin is reachable, the
failure mode records honestly, and a paused desk still syncs GitHub without
touching the runtime or filing idle noise.
"""
import json
import subprocess
from pathlib import Path

from library_runtime import deploy_drift as dd


def _run(cwd, *args):
    subprocess.run(("git",) + args, cwd=str(cwd), check=True,
                   capture_output=True, text=True)


def _make_repo(tmp_path):
    """A repo checkout + a bare origin, in sync at one commit."""
    origin = tmp_path / "origin.git"
    repo = tmp_path / "repo"
    origin.mkdir()
    repo.mkdir()
    _run(origin, "init", "--bare", "-b", "main")
    _run(repo, "init", "-b", "main")
    _run(repo, "config", "user.email", "t@example.com")
    _run(repo, "config", "user.name", "test")
    _run(repo, "remote", "add", "origin", str(origin))
    (repo / "f.txt").write_text("base")
    _run(repo, "add", ".")
    _run(repo, "commit", "-m", "base")
    _run(repo, "push", "-u", "origin", "main")
    return repo, origin


def test_ahead_repo_pushes_when_origin_reachable(tmp_path):
    repo, origin = _make_repo(tmp_path)
    (repo / "f.txt").write_text("queued 1")
    _run(repo, "commit", "-am", "queued 1")
    (repo / "f.txt").write_text("queued 2")
    _run(repo, "commit", "-am", "queued 2")

    rs = dd._sync_repo_with_origin(str(repo), fetch_timeout=5.0,
                                   push_timeout=10.0)
    assert rs["state"] == "in-sync"
    assert rs["push"] and rs["push"]["pushed"] is True
    assert rs["push"]["commits"] == "2"
    # origin actually caught up
    head = subprocess.run(("git", "-C", str(repo), "rev-parse", "HEAD"),
                          capture_output=True, text=True).stdout.strip()
    remote = subprocess.run(("git", "--git-dir", str(origin), "rev-parse",
                             "main"), capture_output=True, text=True).stdout.strip()
    assert remote == head


def test_ahead_repo_records_unreachable_origin_honestly(tmp_path):
    repo, origin = _make_repo(tmp_path)
    (repo / "f.txt").write_text("queued")
    _run(repo, "commit", "-am", "queued")
    _run(repo, "remote", "set-url", "origin", str(tmp_path / "dead.git"))

    rs = dd._sync_repo_with_origin(str(repo), fetch_timeout=2.0,
                                   push_timeout=5.0)
    assert rs["state"] == "ahead"
    assert rs["push"]["attempted"] is False
    assert rs["push"]["reason"] == "origin unreachable"
    # nothing lost: the commit is still local HEAD
    head = subprocess.run(("git", "-C", str(repo), "rev-parse", "HEAD"),
                          capture_output=True, text=True).stdout.strip()
    assert head


def test_paused_tend_still_pushes_without_runtime_churn(tmp_path, monkeypatch):
    repo, origin = _make_repo(tmp_path)
    (repo / "f.txt").write_text("stranded during outage")
    _run(repo, "commit", "-am", "stranded during outage")

    home = tmp_path / "home"
    (home / "library").mkdir(parents=True)
    pause = home / "library" / "idle.paused"
    pause.touch()

    monkeypatch.setenv("LIBRARY_HOME", str(home))
    monkeypatch.setenv("LIBRARY_REPO_HOME", str(repo))
    monkeypatch.setenv("LIBRARY_DRIFT_WATCH", "1")

    class FakeDesk:
        pause_file = pause

    result = dd.tend(FakeDesk())
    assert result["class"] == "paused"
    # GitHub caught up even while the desk was paused
    assert result["repo_push"]["pushed"] is True
    head = subprocess.run(("git", "-C", str(repo), "rev-parse", "HEAD"),
                          capture_output=True, text=True).stdout.strip()
    remote = subprocess.run(("git", "--git-dir", str(origin), "rev-parse",
                             "main"), capture_output=True, text=True).stdout.strip()
    assert remote == head
    # state recorded, no restart scheduled, no idle-artifact brief filed
    state = json.loads((home / "library" / "deploy_drift.json").read_text())
    assert state["class"] == "paused"
    assert state["repo_sync"] == "in-sync"
    assert "last_restart_at" not in state
    assert not (home / "library" / "idle_artifacts").exists()