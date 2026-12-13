"""Disposable Linux Green rehearsals. Never runs a proposed change on Blue."""
import os
from pathlib import Path
import stat
import subprocess
import sys
import sysconfig
import tempfile


PASS = b"LIBRARY_GREEN_REHEARSAL_PASS"


class RehearsalError(RuntimeError):
    pass


_DRIVER = r"""
import os
from pathlib import Path
import socket
import sys

assert {name for _, name in socket.if_nameindex()} <= {"lo"}, "Unexpected network interface"
assert os.environ["HOME"] == "/tmp/home"
assert os.environ["LIBRARY_HOME"] == "/tmp/home"
assert not Path("/etc/passwd").exists()
Path("/tmp/home").mkdir()
sys.path.extend(sys.argv[1:])
import pytest
from fastapi.testclient import TestClient
sys.path.insert(0, "/candidate")
from gui import app, lib
assert lib.base_dir == "/tmp/home", "Green did not use the disposable data directory"
# Exercise the real ASGI route, without starting scheduled work or providers.
client = TestClient(app)
response = client.get("/api/health")
assert response.status_code == 200 and response.json()["status"] == "ok"
client.close()
if pytest.main(["-q", "-p", "no:cacheprovider", "-c", "/dev/null",
                "--rootdir", "/candidate", "--confcutdir", "/candidate/tests", "/candidate/tests"]):
    raise SystemExit(1)
print("LIBRARY_GREEN_REHEARSAL_PASS", flush=True)
"""


def _strict_command(project, driver, tests):
    # Fixed tooling, not an executable supplied by a panel argument or PATH.
    launcher, limits = Path("/usr/bin/bwrap"), Path("/usr/bin/prlimit")
    exe = Path(getattr(sys, "_base_executable", sys.executable)).resolve()
    base = Path(sys.base_prefix).resolve()
    if sys.platform != "linux" or not all(p.is_file() and os.access(p, os.X_OK) for p in (launcher, limits, exe)):
        raise RehearsalError("Green requires Linux, bubblewrap, prlimit and an installed Python runtime")
    if not exe.is_relative_to(base) or not any(base.is_relative_to(p) for p in (Path("/usr"), Path("/opt"))):
        raise RehearsalError("Green requires a base Python installation under /usr or /opt")
    args = [
        str(limits), "--cpu=180:180", "--as=2147483648:2147483648",
        "--fsize=33554432:33554432", "--nofile=256:256", "--",
        str(launcher), "--unshare-user", "--unshare-all", "--unshare-net", "--unshare-pid", "--disable-userns",
        "--cap-drop", "ALL", "--die-with-parent", "--new-session", "--clearenv",
        "--ro-bind", "/usr", "/usr",
        "--symlink", "usr/bin", "/bin", "--symlink", "usr/sbin", "/sbin",
        "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64",
        "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp",
        "--ro-bind", str(project), "/candidate", "--ro-bind", str(driver), "/driver.py",
        "--chdir", "/candidate",
    ]
    if not base.is_relative_to(Path("/usr")):
        args += ["--ro-bind", str(base), str(base)]
    # Every importable package directory of this interpreter, not only the venv's
    # own: system-site-packages venvs keep pytest/fastapi in the user site.
    package_dirs = [sysconfig.get_path(key) for key in ("purelib", "platlib")]
    package_dirs += [entry for entry in sys.path
                     if os.path.basename(entry) in ("site-packages", "dist-packages")]
    package_paths = []
    for path in dict.fromkeys(package_dirs):
        if path and Path(path).is_dir():
            mount = f"/vendor{len(package_paths)}"
            args += ["--ro-bind", str(Path(path).resolve()), mount]
            package_paths.append(mount)
    if tests is not None:
        args += ["--ro-bind", str(tests), "/candidate/tests"]
    variables = {
        "HOME": "/tmp/home", "LIBRARY_HOME": "/tmp/home", "XDG_CONFIG_HOME": "/tmp/home/.config",
        "XDG_DATA_HOME": "/tmp/home/.local/share", "XDG_CACHE_HOME": "/tmp/home/.cache",
        "TMPDIR": "/tmp", "PATH": "/usr/bin:/bin", "LANG": "C.UTF-8",
        "LIBRARY_IDLE_SECONDS": "0", "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
        "LIBRARY_LIVE_DIR": "/tmp/home/library/live_overrides",
    }
    for key, value in variables.items():
        args += ["--setenv", key, value]
    return args + ["--", str(exe), "-I", "-S", "-B", "/driver.py", *package_paths]


def rehearse(project, driver, original_tests, *, changed_tests=False):
    """Exercise direct app readiness and run original tests, plus changed candidate tests."""
    runs = (original_tests, None) if changed_tests else (original_tests,)
    for tests in runs:
        command = _strict_command(project, driver, tests)
        with tempfile.TemporaryFile() as output:
            try:
                run = subprocess.run(command, check=False, stdin=subprocess.DEVNULL, stdout=output,
                                     stderr=subprocess.STDOUT, env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"},
                                     timeout=210)
            except subprocess.TimeoutExpired:
                raise RehearsalError("Green rehearsal exceeded its time limit; nothing was promoted") from None
            except OSError:
                raise RehearsalError("Green sandbox could not start; nothing was promoted") from None
            output.seek(max(0, output.tell() - 4096))
            tail = output.read().splitlines()
        if run.returncode or not tail or tail[-1] != PASS:
            if any(line.startswith(b"bwrap:") for line in tail):
                raise RehearsalError("Green isolation could not initialize; no unsandboxed fallback")
            raise RehearsalError(f"Green boot or regression checks failed (exit {run.returncode})")


def write_driver(path):
    """Create the trusted driver outside the candidate's source mount."""
    path.write_text(_DRIVER, encoding="utf-8")
    path.chmod(stat.S_IRUSR)
