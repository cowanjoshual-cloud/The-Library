"""Keep live operator settings outside release source."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def config_path(name, *, write=False):
    if name not in ("models.json", "routing_rules.json"):
        raise ValueError("Unknown Library operator setting")
    home = Path(os.environ.get("LIBRARY_HOME") or ROOT).resolve()
    override = home / "library" / "local_config" / name
    return override if write or override.exists() else ROOT / "config" / name
