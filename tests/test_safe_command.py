"""safe_command: argv execution for simple commands, shell only when
the command actually uses shell syntax; timeouts clamped."""
import sys

from library_runtime.safe_command import clamp_timeout, run_command, uses_shell


def test_uses_shell_classification():
    assert uses_shell("ls -la") is False
    assert uses_shell("git status --short") is False
    assert uses_shell("ls | wc -l") is True
    assert uses_shell("echo 'hi there'") is True
    assert uses_shell("cat a.txt > b.txt") is True
    assert uses_shell("echo $HOME") is True


def test_clamp_timeout():
    assert clamp_timeout(30) == 30
    assert clamp_timeout("abc") == 30
    assert clamp_timeout(99999) == 600
    assert clamp_timeout(0) == 1
    assert clamp_timeout(None) == 30


def test_empty_command_is_noop_success():
    result = run_command("")
    assert result.returncode == 0
    assert result.stdout == ""


def test_quoted_command_runs_and_stdout_captured():
    result = run_command(f'{sys.executable} -c "print(7)"', timeout=30)
    assert result.returncode == 0
    assert "7" in result.stdout
