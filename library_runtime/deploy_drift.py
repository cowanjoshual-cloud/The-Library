"""A11 — the drift watchdog.

Incidents that motivated this: X5 (the backend ran a full day without a
restart while every "restart" Operator performed was actually a model reload) and
the 2026-12-19 17:05 reconciliation (runtime git HEAD stale at f586a82 while
its disk files were current). The runtime checkout, the repo checkout and
GitHub can drift apart silently, and until a human notices, the live library
serves stale code — or a stale runtime blocks the next heal.

This pass runs at the end of every heartbeat beat:

* classify sync between the runtime checkout, the repo checkout and GitHub:
  in-sync / healed / dirty-code / conflict / runtime-ahead / diverged /
  offline / no-git / disabled / paused;
* auto-heal the safe case: runtime behind origin/main -> fetch + ff-only
  merge. Dirty files the incoming commits also carry are stashed (preserved,
  never lost) and GitHub's version takes over — Operator's law: the runtime must
  never diverge from GitHub. Byte-identical stashes are dropped after the
  merge; anything genuinely local-only stays in `git stash` and the brief
  says so. fleet.json (the runtime-local fleet board) is auto-stashed around
  the merge and restored;
* a restart is scheduled ONLY when code files actually changed between the
  old and new HEAD, no job is working/dispatched, and the restart cooldown
  (LIBRARY_DRIFT_RESTART_EVERY_S, default 900s) has elapsed. The restart runs
  detached after LIBRARY_DRIFT_RESTART_DELAY_S (default 20s); the L-52
  postboot probe records the boot, so the restart is verified, not assumed;
* diverged / dirty-code / conflict / healed states file one deduplicated Operator
  Brief under library/idle_artifacts/ (same class+HEAD pair briefs once), so
  the Librarian's idle agenda sees them. Data-file dirt (fleet.json, .md,
  .json — runtime state, not drift) is tolerated silently; code-file dirt
  (a hotfix on disk that was never committed — the X5 pattern) is flagged and
  never reverted;
* LIBRARY_DRIFT_WATCH=0 disables the pass; the desk pause file stops it too.

Fetch order: origin first (bounded by LIBRARY_DRIFT_FETCH_TIMEOUT_S, default
10s), then a fallback fetch from the local repo checkout (LIBRARY_REPO_HOME,
default /home/operator/The-Library) — so healing works even when the service has
no SSH agent or GitHub is unreachable.

Repo checkout sync is push-aware (L-62): when the repo checkout is AHEAD of
origin/main and origin is reachable, the queued commits are pushed
automatically (bounded, never forced) — the stranded-commit loop closes the
moment the network returns, with no cron run or human noticing. Push failures
(remote moved ahead, auth) are recorded honestly, never retried with force.

The desk pause file stops runtime churn, not sync: while paused the watchdog
still classifies the repo checkout and pushes queued commits (infrastructure),
but never merges the runtime, never schedules a restart, and files no
idle-artifact briefs (idle noise). The 2026-12-19/20 outage proved the cost
of full silence: the watchdog went quiet for 11h through a network outage and
7 commits stranded locally while its state file kept saying "in-sync".

State: library/deploy_drift.json (atomic write — last classification, HEADs,
healed commits, restarts scheduled, brief dedupe key). Never fatal — the
watchdog must never kill the pulse.
"""
from __future__ import annotations

import json
import logging
import os
import shlex
import subprocess
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from .settings import env_flag, env_float

log = logging.getLogger(__name__)

REPO_HOME_DEFAULT = "/home/operator/The-Library"
SERVICE_NAME_DEFAULT = "the-library"

# Files whose on-disk modification counts as CODE drift (hotfix on disk that
# was never committed). Everything else that is dirty is runtime data/state
# (fleet.json, markdown, json state) and is tolerated silently.
CODE_SUFFIXES = (".py", ".js", ".mjs", ".html", ".css", ".sh")

# Tracked files that are runtime-local state and get auto-stashed around the
# ff merge so a routine commit touching them never blocks the heal.
RUNTIME_LOCAL_STASH = ("fleet.json",)

# Job statuses that mean "a restart right now would kill real work".
BUSY_STATUSES = ("working", "dispatched")

BRIEF_CLASSES = ("healed", "dirty-code", "conflict", "runtime-ahead",
                 "diverged", "no-git")


# ------------------------------------------------------------------ git helpers

def _git(cwd: str, *args: str, timeout: float = 15.0):
    """Run git in cwd; returns (returncode, stdout, stderr). Never raises."""
    try:
        proc = subprocess.run(("git",) + args, cwd=str(cwd),
                              capture_output=True, text=True, timeout=timeout)
        return proc.returncode, (proc.stdout or "").strip(), (proc.stderr or "").strip()
    except subprocess.TimeoutExpired:
        return 124, "", "timeout"
    except OSError as exc:
        return 127, "", str(exc)


def _head(cwd: str) -> Optional[str]:
    rc, out, _ = _git(cwd, "rev-parse", "HEAD")
    return out if rc == 0 and out else None


def _is_ancestor(cwd: str, a: str, b: str) -> bool:
    rc, _, _ = _git(cwd, "merge-base", "--is-ancestor", a, b)
    return rc == 0


def _changed_files(cwd: str, a: str, b: str) -> List[str]:
    rc, out, _ = _git(cwd, "diff", "--name-only", a, b)
    if rc != 0:
        return []
    return [line.strip() for line in out.splitlines() if line.strip()]


def _porcelain(cwd: str) -> List[str]:
    """Dirty tracked/untracked paths, best-effort parsed from --porcelain."""
    rc, out, _ = _git(cwd, "status", "--porcelain")
    if rc != 0:
        return []
    paths = []
    for line in out.splitlines():
        if len(line) < 4:
            continue
        path = line[3:].strip()
        if " -> " in path:          # rename: keep the new name
            path = path.rsplit(" -> ", 1)[1]
        if path:
            paths.append(path)
    return paths


def _is_code(path: str) -> bool:
    return path.lower().endswith(CODE_SUFFIXES)


def _blob_identical(cwd: str, path: str, ref: str) -> bool:
    """True when the working-tree file at `path` is byte-identical to the
    version of it at `ref` (works for tracked and untracked paths alike).
    Compared by blob SHA (hash-object vs the committed blob) — exact, no
    newline/encoding ambiguity. The X5 pattern: files copied to the runtime
    are exactly what a later commit carries — the 'conflict' is fake and the
    heal is safe."""
    rc, blob, _ = _git(cwd, "rev-parse", f"{ref}:{path}", timeout=20.0)
    if rc != 0 or not blob:
        return False
    rc2, local_hash, _ = _git(cwd, "hash-object", "--", path, timeout=20.0)
    return rc2 == 0 and local_hash.strip() == blob.strip()


# ------------------------------------------------------------------ classification

def check(runtime_dir: str, repo_dir: str, *,
          schedule_restart: Optional[Callable[[], None]] = None,
          fetch_timeout: float = 10.0) -> Dict[str, Any]:
    """Classify runtime/repo/GitHub sync and heal the safe case. Pure with
    respect to the environment: paths in, result dict out, restart scheduling
    delegated to the caller's callback. Never raises."""
    result: Dict[str, Any] = {"class": "unknown", "notes": []}

    def record_repo_sync() -> None:
        """Repo-checkout sync, push-aware (L-62): queued commits go to
        origin automatically when it is reachable."""
        rs = _sync_repo_with_origin(repo_dir, fetch_timeout=fetch_timeout)
        result["repo_sync"] = rs["state"]
        if rs.get("push"):
            result["repo_push"] = rs["push"]

    rc, _, _ = _git(runtime_dir, "rev-parse", "--git-dir")
    if rc != 0:
        result["class"] = "no-git"
        result["notes"].append("runtime dir is not a git checkout")
        return result

    runtime_head = _head(runtime_dir)
    result["runtime_head"] = runtime_head

    # --- fetch the target: origin first, local repo checkout as fallback ---
    target, source = None, None
    rc, _, _ = _git(runtime_dir, "fetch", "origin", "main", timeout=fetch_timeout)
    if rc == 0:
        rc2, head, _ = _git(runtime_dir, "rev-parse", "origin/main")
        if rc2 == 0 and head:
            target, source = head, "origin"
    if target is None and repo_dir and Path(repo_dir).exists():
        rc, _, _ = _git(runtime_dir, "fetch", str(repo_dir), "main",
                         timeout=fetch_timeout)
        if rc == 0:
            rc2, head, _ = _git(runtime_dir, "rev-parse", "FETCH_HEAD")
            if rc2 == 0 and head:
                target, source = head, "repo-fallback"
    if target is None:
        result["class"] = "offline"
        result["notes"].append("neither origin nor the repo checkout could be fetched")
        return result

    result["target_head"] = target
    result["source"] = source

    if runtime_head == target:
        dirty = _porcelain(runtime_dir)
        dirty_code = [p for p in dirty if _is_code(p)]
        if dirty_code:
            result["class"] = "dirty-code"
            result["dirty_code"] = dirty_code
            result["notes"].append(
                "code files modified on disk but never committed: "
                + ", ".join(dirty_code[:10]))
        else:
            result["class"] = "in-sync"
        record_repo_sync()
        return result

    if _is_ancestor(runtime_dir, runtime_head, target):
        # Runtime is behind and fast-forwardable — the safe heal case.
        incoming = _changed_files(runtime_dir, runtime_head, target)
        dirty = _porcelain(runtime_dir)
        stashable = [p for p in dirty if p in RUNTIME_LOCAL_STASH]
        blockers = [p for p in dirty
                    if p not in RUNTIME_LOCAL_STASH and p in set(incoming)]
        merge_ref = "origin/main" if source == "origin" else "FETCH_HEAD"
        # Which blockers are byte-identical to what GitHub carries (the X5
        # pattern: the runtime holds files a later commit also carries)?
        fake_before = ([p for p in blockers
                        if _blob_identical(runtime_dir, p, merge_ref)]
                       if blockers else [])

        if stashable:
            _git(runtime_dir, "stash", "push", "-m", "drift-watchdog", "--", *stashable)

        stashed_blockers = False
        if blockers:
            # Operator's law: GitHub is the single source of truth — the runtime
            # must never diverge from it. Dirty files the incoming commits
            # also carry get stashed (preserved, never lost); GitHub's
            # versions take over. Nothing is silently discarded.
            rc_s, _, err_s = _git(runtime_dir, "stash", "push", "-u",
                                  "-m", "drift-watchdog-blockers", "--", *blockers)
            stashed_blockers = rc_s == 0
            if not stashed_blockers:
                if stashable:
                    _git(runtime_dir, "stash", "pop")
                result["class"] = "conflict"
                result["notes"].append(f"could not stash blockers: {err_s}")
                record_repo_sync()
                return result

        rc, out, err = _git(runtime_dir, "merge", "--ff-only", merge_ref)
        if rc != 0:
            if stashed_blockers:
                _git(runtime_dir, "stash", "pop")
            if stashable:
                _git(runtime_dir, "stash", "pop")
            result["class"] = "conflict"
            result["notes"].append(f"ff-only merge refused: {err or out}")
            record_repo_sync()
            return result

        if stashed_blockers:
            if len(fake_before) == len(blockers):
                # Every stashed file was byte-identical to GitHub's — the
                # stash is provably redundant, drop it.
                _git(runtime_dir, "stash", "drop")
            else:
                result["notes"].append(
                    "runtime-local edits not on GitHub were preserved in "
                    "`git stash` (most recent entry); GitHub's versions are "
                    "now on disk — commit or re-apply what matters")
        if stashable:
            rc2, _, err2 = _git(runtime_dir, "stash", "pop")
            if rc2 != 0:
                result["notes"].append(
                    f"stash pop failed, stash kept: {err2}")

        code_changed = [p for p in incoming if _is_code(p)]
        result["class"] = "healed"
        result["healed_from"] = runtime_head
        result["healed_to"] = target
        result["code_changed"] = bool(code_changed)
        result["changed_files"] = incoming[:50]
        if code_changed and schedule_restart is not None:
            schedule_restart()
        record_repo_sync()
        return result

    if _is_ancestor(runtime_dir, target, runtime_head):
        result["class"] = "runtime-ahead"
        result["notes"].append(
            "runtime has local commit(s) GitHub does not — commit and push "
            "from the runtime, or reconcile by hand")
        record_repo_sync()
        return result

    result["class"] = "diverged"
    result["notes"].append(
        "runtime and origin/main have diverged — reconcile by hand")
    record_repo_sync()
    return result


def _sync_repo_with_origin(repo_dir: str, fetch_timeout: float = 10.0,
                           push_timeout: float = 30.0) -> Dict[str, Any]:
    """Repo checkout sync against origin/main — push-aware (L-62).

    When the repo is AHEAD and origin is reachable, the queued commits are
    pushed automatically (bounded, never forced): GitHub catches up the moment
    the network returns. Returns {"state": str, "push": Optional[dict]} where
    push is None when nothing was queued/needed, and otherwise records the
    attempt honestly (reason unreachable / pushed N / failed with error).
    """
    if not repo_dir or not Path(repo_dir, ".git").exists():
        return {"state": "no-repo", "push": None}
    reachable = _git(repo_dir, "ls-remote", "--exit-code", "origin", "main",
                     timeout=fetch_timeout)[0] == 0
    _git(repo_dir, "fetch", "origin", "main", timeout=fetch_timeout)  # best effort
    head = _head(repo_dir)
    rc, remote_head, _ = _git(repo_dir, "rev-parse", "origin/main")
    if rc != 0 or not remote_head:
        reason = "origin reachable but no origin/main ref" if reachable \
            else "origin unreachable"
        return {"state": "unknown",
                "push": {"attempted": False, "reason": reason}}
    if not head:
        return {"state": "unknown",
                "push": {"attempted": False, "reason": "repo HEAD unreadable"}}
    if head == remote_head:
        return {"state": "in-sync", "push": None}
    if _is_ancestor(repo_dir, remote_head, head):
        # Repo is ahead — push the queued commits when origin is reachable.
        if not reachable:
            return {"state": "ahead",
                    "push": {"attempted": False, "reason": "origin unreachable"}}
        rc_n, n, _ = _git(repo_dir, "rev-list", "--count",
                          f"{remote_head}..{head}")
        rc_p, out, err = _git(repo_dir, "push", "origin", "main",
                              timeout=push_timeout)
        if rc_p == 0:
            return {"state": "in-sync",
                    "push": {"attempted": True, "pushed": True,
                             "commits": n or "?"}}
        return {"state": "ahead",
                "push": {"attempted": True, "pushed": False,
                         "commits": n or "?", "error": (err or out)[:200]}}
    if _is_ancestor(repo_dir, head, remote_head):
        return {"state": "behind", "push": None}
    return {"state": "diverged", "push": None}


# ------------------------------------------------------------------ restart

def _spawn_restart() -> None:
    """Detached delayed restart of the library service (X5 pattern). The
    postboot probe records the boot, so the restart is verified after the
    fact rather than assumed."""
    service = os.environ.get("LIBRARY_SERVICE_NAME", SERVICE_NAME_DEFAULT)
    delay = int(env_float("LIBRARY_DRIFT_RESTART_DELAY_S", 20.0))
    cmd = f"sleep {delay}; systemctl --user restart {shlex.quote(service)}"
    try:
        subprocess.Popen(["sh", "-c", cmd], stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
        log.info("drift watchdog scheduled detached restart of %s in %ds",
                 service, delay)
    except OSError as exc:
        log.warning("drift watchdog could not schedule restart: %s", exc)


# ------------------------------------------------------------------ state + briefs

def _state_path(runtime_home: str) -> Path:
    return Path(runtime_home) / "library" / "deploy_drift.json"


def _load_state(runtime_home: str) -> Dict[str, Any]:
    try:
        with open(_state_path(runtime_home), "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_state(runtime_home: str, state: Dict[str, Any]) -> None:
    path = _state_path(runtime_home)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(state, f, indent=2, sort_keys=True)
        os.replace(tmp, path)
    except OSError as exc:
        log.warning("drift watchdog could not persist state: %s", exc)


def _write_brief(runtime_home: str, result: Dict[str, Any]) -> None:
    """One grounded Operator Brief for a drift state — every line comes from the
    classification, nothing is invented."""
    ts = time.strftime("%Y-%m-%d_%H%M%S")
    path = Path(runtime_home) / "library" / "idle_artifacts" / f"drift-{ts}.md"
    lines = [
        f"# Drift watchdog brief — {result.get('class', 'unknown')}",
        "",
        f"- timestamp: {time.strftime('%Y-%m-%d %H:%M:%S')}",
        f"- runtime HEAD: `{result.get('runtime_head', '?')}`",
        f"- target HEAD: `{result.get('target_head', '?')}` (via {result.get('source', '?')})",
    ]
    if result.get("healed_from"):
        lines.append(f"- healed: `{result['healed_from']}` -> `{result['healed_to']}`")
    if result.get("code_changed"):
        lines.append("- code files changed in the heal: a detached restart "
                     "was scheduled (postboot probe records the boot)")
    push = result.get("repo_push")
    if push:
        if push.get("pushed"):
            lines.append(f"- queued repo commits pushed to GitHub "
                         f"({push.get('commits', '?')} commit(s))")
        elif push.get("attempted"):
            lines.append(f"- repo push failed: {push.get('error', '?')}")
        else:
            lines.append(f"- repo push skipped: {push.get('reason', '?')}")
    for note in result.get("notes", []):
        lines.append(f"- {note}")
    if result.get("changed_files"):
        lines.append("- incoming changes: " + ", ".join(result["changed_files"][:20]))
    lines.append(f"- repo checkout sync: {result.get('repo_sync', 'unknown')}")
    lines.append("")
    lines.append("Grounded: every line above comes from git output captured "
                 "at classification time. No invention.")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        log.info("drift watchdog filed brief: %s", path.name)
    except OSError as exc:
        log.warning("drift watchdog could not file brief: %s", exc)


# ------------------------------------------------------------------ tend

def tend(desk) -> Dict[str, Any]:
    """End-of-beat drift check. Never fatal — the watchdog must not kill the
    pulse. Returns the classification for callers/tests."""
    if not env_flag("LIBRARY_DRIFT_WATCH", True):
        return {"class": "disabled"}

    runtime_home = os.environ.get("LIBRARY_HOME") or os.getcwd()
    repo_home = os.environ.get("LIBRARY_REPO_HOME", REPO_HOME_DEFAULT)

    pause = getattr(desk, "pause_file", None)
    if pause is not None and Path(pause).exists():
        # Drift is infrastructure, not idle noise: while the desk is paused
        # the watchdog still keeps GitHub in sync (pushes queued repo commits
        # the moment the network returns) but never merges the runtime, never
        # schedules a restart, and files no idle-artifact briefs. The
        # 2026-12-19/20 outage proved the cost of full silence: 11h quiet
        # through a network outage, 7 commits stranded, state stuck "in-sync".
        rs = _sync_repo_with_origin(repo_home)
        if rs.get("push") and rs["push"].get("pushed"):
            log.info("drift watchdog (paused): pushed queued repo commits "
                     "to origin (%s)", rs["push"].get("commits", "?"))
        state = _load_state(runtime_home)
        state.update({
            "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "class": "paused",
            "repo_sync": rs["state"],
            "repo_push": rs.get("push"),
        })
        _save_state(runtime_home, state)
        return {"class": "paused", "repo_sync": rs["state"],
                "repo_push": rs.get("push")}
    state = _load_state(runtime_home)
    last_restart_at = float(state.get("last_restart_at") or 0.0)
    cooldown = env_float("LIBRARY_DRIFT_RESTART_EVERY_S", 900.0)

    def schedule_restart() -> None:
        nonlocal last_restart_at
        # Gate 1: no job actually working — a restart now would kill real work.
        try:
            jobs = desk.jobs() if hasattr(desk, "jobs") else []
        except Exception:
            jobs = []
            schedule_restart.busy = True  # unknown -> assume busy, be safe
        if any(j.get("status") in BUSY_STATUSES for j in jobs):
            return
        # Gate 2: restart cooldown — never flap the service.
        now = time.time()
        if now - last_restart_at < cooldown:
            return
        if getattr(schedule_restart, "busy", False):
            return
        _spawn_restart()
        last_restart_at = now
        state["last_restart_at"] = now

    result = check(runtime_home, repo_home, schedule_restart=schedule_restart,
                   fetch_timeout=env_float("LIBRARY_DRIFT_FETCH_TIMEOUT_S", 10.0))

    cls = result.get("class", "unknown")
    push = result.get("repo_push") or {}
    brief_key = None
    if cls in BRIEF_CLASSES:
        brief_key = (f"{cls}:{result.get('runtime_head', '')}:"
                     f"{result.get('target_head', '')}")
    elif push.get("attempted") and not push.get("pushed"):
        # A queued-commit push that failed is signal-worthy; a successful
        # push needs no brief — GitHub itself is the evidence.
        brief_key = f"repo-push-failed:{push.get('error', '')[:80]}"
    if brief_key and brief_key != state.get("last_brief_key"):
        _write_brief(runtime_home, result)
        state["last_brief_key"] = brief_key

    state.update({
        "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "class": cls,
        "runtime_head": result.get("runtime_head"),
        "target_head": result.get("target_head"),
        "source": result.get("source"),
        "repo_sync": result.get("repo_sync"),
        "repo_push": result.get("repo_push"),
        "notes": result.get("notes", []),
        "healed": ({"from": result["healed_from"], "to": result["healed_to"]}
                   if result.get("healed_from") else None),
    })
    _save_state(runtime_home, state)
    log.info("drift watchdog: %s (runtime %s, target %s, repo %s)", cls,
             (result.get("runtime_head") or "?")[:7],
             (result.get("target_head") or "?")[:7],
             result.get("repo_sync", "unknown"))
    return result
