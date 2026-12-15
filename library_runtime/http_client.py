"""Shared HTTP helpers for the Library's provider calls.

One place for timeout budgets, retry/backoff, and Retry-After handling.
The completion path historically carried its own loop (preserving the
verified 2026-12-12 retry semantics: transient statuses, Retry-After
honoured in seconds form capped at 120s, exponential-ish fallback);
this module is that loop, extracted so model discovery and every other
provider call share the same discipline.
"""
from __future__ import annotations

import json
import logging
import time
import urllib.error
import urllib.request
from typing import Any, Callable, Dict, Optional, Union

log = logging.getLogger(__name__)

RETRY_STATUSES = (408, 425, 429, 500, 502, 503, 504)
RETRY_AFTER_CAP_S = 120.0


def _retry_after_seconds(exc: urllib.error.HTTPError) -> float:
    raw = exc.headers.get("Retry-After") if exc.headers else None
    if raw:
        try:
            return max(0.0, min(float(raw), RETRY_AFTER_CAP_S))
        except (TypeError, ValueError):
            return 0.0  # HTTP-date form: fall back to backoff
    return 0.0


def get_json(url: str, timeout: float = 5.0,
             headers: Optional[Dict[str, str]] = None) -> Any:
    """One-shot GET returning parsed JSON. Raises on any failure."""
    req = urllib.request.Request(url, headers=headers or {})
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def post_json(url: Union[str, Callable[[], str]], body: Any, timeout: float = 300.0,
              headers: Union[Dict[str, str], Callable[[], Dict[str, str]], None] = None,
              attempts: int = 4,
              retry_statuses: tuple = RETRY_STATUSES,
              sleep: Callable[[float], None] = time.sleep) -> Any:
    """POST JSON with retries on transient failures.

    ``headers`` may be a dict or a callable invoked per attempt (so a
    rotating credential/provider descriptor is re-read each try, as the
    completion path has always done). Non-transient HTTP errors raise
    immediately; exhaustion re-raises the last error.
    """
    payload = json.dumps(body).encode("utf-8")
    last_exc: Exception | None = None
    for attempt in range(max(1, attempts)):
        target = url() if callable(url) else url
        hdrs = dict(headers() if callable(headers) else (headers or {}))
        hdrs.setdefault("Content-Type", "application/json")
        req = urllib.request.Request(target, data=payload, headers=hdrs)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            if exc.code not in retry_statuses or attempt >= attempts - 1:
                raise
            last_exc = exc
            wait = _retry_after_seconds(exc) or float(1 + attempt)
            log.info("provider %s -> HTTP %s; retrying in %.1fs (attempt %d/%d)",
                     target, exc.code, wait, attempt + 1, attempts)
            sleep(wait)
        except (TimeoutError, OSError) as exc:
            if attempt >= attempts - 1:
                raise
            last_exc = exc
            wait = float(1 + attempt)
            log.info("provider %s failed (%s); retrying in %.1fs (attempt %d/%d)",
                     target, exc, wait, attempt + 1, attempts)
            sleep(wait)
    assert last_exc is not None  # unreachable: loop returns or raises
    raise last_exc


# Alias: some callers think in terms of "with retries".
post_json_with_retries = post_json
