"""Central environment/settings access for the Library.

Historically every module parsed its own env vars ad hoc (131 getenv
sites), so a typo silently changed behaviour. This module is the one
place that pattern converges to: typed getters with validation and a
warning on garbage, plus the handful of shared knobs (model-list TTL,
completion timeout, API token, data dir). Modules keep their own
feature-specific env names; they just stop hand-rolling the parsing.
"""
from __future__ import annotations

import logging
import os
from pathlib import Path

log = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parents[1]


def env_float(name: str, default: float) -> float:
    raw = os.getenv(name, "")
    if not raw.strip():
        return default
    try:
        return float(raw)
    except (TypeError, ValueError):
        log.warning("env %s=%r is not a number; using default %s", name, raw, default)
        return default


def env_int(name: str, default: int) -> int:
    raw = os.getenv(name, "")
    if not raw.strip():
        return default
    try:
        return int(float(raw))
    except (TypeError, ValueError):
        log.warning("env %s=%r is not an integer; using default %s", name, raw, default)
        return default


def env_flag(name: str, default: bool = True) -> bool:
    """LIBRARY_X=0 disables; anything else (incl. unset) keeps the default."""
    raw = os.getenv(name, "")
    if not raw.strip():
        return default
    return raw.strip() != "0"


def data_dir() -> Path:
    """Where runtime data lives.

    ``LIBRARY_DATA_DIR`` wins outright (the XDG-style split: code in the
    repo, data in ``~/.local/share/the-library/data``). Otherwise the
    historical layout — ``$LIBRARY_HOME/library`` — applies, so existing
    deployments are untouched until the operator opts in.
    """
    override = os.getenv("LIBRARY_DATA_DIR", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    home = Path(os.environ.get("LIBRARY_HOME") or ROOT).resolve()
    return home / "library"


def model_list_ttl_s() -> float:
    return max(0.0, env_float("LIBRARY_MODEL_LIST_TTL_S", 60.0))


def completion_timeout_s() -> float:
    return max(1.0, env_float("LIBRARY_COMPLETION_TIMEOUT_S", 300.0))


def local_reply_timeout_s() -> float:
    """Per-attempt cap for the never-dies local fallback lane (Studio /v1).

    A stalled Studio holds chat requests open indefinitely (observed
    2026-12-17: 300s+ holds, HTTP 499 on client give-up) while llama-server
    itself stays healthy — the fallback must degrade honestly instead of
    hanging the desk for up to 4x the global completion timeout.
    """
    return max(1.0, env_float("LIBRARY_LOCAL_REPLY_TIMEOUT_S", 60.0))


def api_token() -> str:
    """Optional shared-secret for /api routes (empty = no token required)."""
    return os.getenv("LIBRARY_API_TOKEN", "").strip()


def allowed_hosts() -> set:
    """Extra Host values the HTTP layer accepts beyond loopback —
    ``LIBRARY_ALLOWED_HOSTS`` (comma-separated, e.g. a Tailscale IP/name
    for reaching the GUI from another of the operator's own machines).
    Empty by default: loopback only."""
    raw = os.getenv("LIBRARY_ALLOWED_HOSTS", "")
    return {part.strip().lower().rstrip(".") for part in raw.split(",") if part.strip()}
