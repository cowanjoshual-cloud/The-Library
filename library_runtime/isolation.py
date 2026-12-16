"""Optional disposable Linux Python process. Restrict only this child."""
import subprocess
import sys
from pathlib import Path


def trial(code, timeout=20):
    child = Path(__file__).with_name("trial_child.py")
    run = subprocess.run([sys.executable, "-I", "-S", str(child)], input=code, text=True,
                         env={}, capture_output=True, timeout=timeout, cwd="/")
    return {"status": "error" if run.returncode else "success", "exit_code": run.returncode,
            "stdout": run.stdout[:12000], "stderr": run.stderr[:4000]}
