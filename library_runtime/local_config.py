"""Keep live operator settings outside release source."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _data_home() -> Path:
    """Runtime data root: LIBRARY_DATA_DIR wins outright; otherwise the
    historical $LIBRARY_HOME (or repo root). See settings.data_dir()."""
    override = os.environ.get("LIBRARY_DATA_DIR", "").strip()
    if override:
        return Path(override).expanduser().resolve().parent.resolve()
    home = Path(os.environ.get("LIBRARY_HOME") or ROOT).resolve()
    return home


def config_path(name, *, write=False):
    if name not in ("models.json", "routing_rules.json"):
        raise ValueError("Unknown Library operator setting")
    override_dir = os.environ.get("LIBRARY_DATA_DIR", "").strip()
    if override_dir:
        override = Path(override_dir).expanduser() / "local_config" / name
    else:
        override = _data_home() / "library" / "local_config" / name
    return override if write or override.exists() else ROOT / "config" / name
