"""Stable bootstrap for an explicitly selected source tree, using separate persistent data."""
import json
import os
from pathlib import Path
import sys

from library_runtime.blue_green import UpgradeError, UpgradeManager, selected_source


def main():
    blue = Path(__file__).resolve().parent
    home = Path(os.environ.get("LIBRARY_HOME") or blue).resolve()
    try:
        if sys.argv[1:] == ["--rollback-release"]:
            print(json.dumps(UpgradeManager(blue, home / "library").rollback()))
            return
        source = selected_source(blue, home)
    except UpgradeError as exc:
        raise SystemExit(f"Cannot start the selected Library release: {exc}") from None
    os.environ["LIBRARY_HOME"] = str(home)
    os.environ["LIBRARY_BLUE_ROOT"] = str(blue)
    os.environ["LIBRARY_LIVE_DIR"] = str(home / "library" / "live_overrides")
    os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
    os.chdir(source)
    os.execv(sys.executable, [sys.executable, "-B", "-m", "uvicorn", "gui:app", *sys.argv[1:]])


if __name__ == "__main__":
    main()
