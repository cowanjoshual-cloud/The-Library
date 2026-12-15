"""Terminal-panel command execution without gratuitous shell parsing.

The terminal panel legitimately runs shell commands for the Librarian
(gateway-gated by open_access) — pipes and redirection are part of its
job. But most commands are simple argv invocations, and those went
through a shell for no reason, inheriting quoting surprises. This
helper splits the difference:

- no shell metacharacters → ``shlex.split`` + ``subprocess.run(argv)``
  (no shell at all)
- metacharacters present → shell, exactly as before (the panel's
  documented capability), so existing workflows don't break

Timeouts are clamped (1..600s) instead of trusted from the caller.
"""
from __future__ import annotations

import re
import shlex
import subprocess
from types import SimpleNamespace

SHELL_META = re.compile(r"[|&;<>$`\\\"'\n\r*?~#(){}[\]!]")


def uses_shell(command: str) -> bool:
    return bool(SHELL_META.search(command or ""))


def clamp_timeout(value, default: int = 30) -> int:
    try:
        t = int(float(value))
    except (TypeError, ValueError):
        return default
    return max(1, min(600, t))


def run_command(command: str, timeout=30, cwd=None):
    """Run ``command``; returns a CompletedProcess-shaped result.

    Raises subprocess.TimeoutExpired / OSError like subprocess.run.
    """
    cmd = (command or "").strip()
    timeout = clamp_timeout(timeout)
    if not cmd:
        return SimpleNamespace(args=[], stdout="", stderr="", returncode=0)
    if uses_shell(cmd):
        return subprocess.run(cmd, shell=True, capture_output=True,
                              text=True, timeout=timeout, cwd=cwd)
    argv = shlex.split(cmd, posix=True)
    return subprocess.run(argv, shell=False, capture_output=True,
                          text=True, timeout=timeout, cwd=cwd)
