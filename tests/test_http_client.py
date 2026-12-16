"""Shared HTTP client: retry/backoff/Retry-After discipline extracted
from the completion path must behave identically for every caller."""
import email.message
import json
import urllib.error

import pytest

from library_runtime import http_client


class _Resp:
    def __init__(self, payload):
        self._body = json.dumps(payload).encode()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self):
        return self._body


def _http_error(code, retry_after=None):
    hdrs = email.message.Message()
    if retry_after is not None:
        hdrs["Retry-After"] = retry_after
    return urllib.error.HTTPError("http://x", code, "err", hdrs, None)


def test_retry_then_success(monkeypatch):
    calls = {"n": 0}
    sleeps = []

    def fake_urlopen(req, timeout=None):
        calls["n"] += 1
        if calls["n"] < 3:
            raise _http_error(503)
        return _Resp({"ok": True})

    monkeypatch.setattr(http_client.urllib.request, "urlopen", fake_urlopen)
    out = http_client.post_json("http://x/chat", {"a": 1}, sleep=sleeps.append)
    assert out == {"ok": True}
    assert calls["n"] == 3
    assert sleeps == [1.0, 2.0]  # 1+attempt backoff


def test_retry_after_honoured_and_capped(monkeypatch):
    calls = {"n": 0}
    sleeps = []

    def fake_urlopen(req, timeout=None):
        calls["n"] += 1
        if calls["n"] == 1:
            raise _http_error(429, retry_after="9999")
        return _Resp({"ok": True})

    monkeypatch.setattr(http_client.urllib.request, "urlopen", fake_urlopen)
    http_client.post_json("http://x/chat", {}, sleep=sleeps.append)
    assert sleeps == [120.0]  # capped, not 9999


def test_non_transient_status_raises_immediately(monkeypatch):
    calls = {"n": 0}

    def fake_urlopen(req, timeout=None):
        calls["n"] += 1
        raise _http_error(400)

    monkeypatch.setattr(http_client.urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(urllib.error.HTTPError):
        http_client.post_json("http://x/chat", {}, sleep=lambda s: None)
    assert calls["n"] == 1


def test_url_and_headers_callables_reread_per_attempt(monkeypatch):
    seen = []
    state = {"key": "k1"}

    def fake_urlopen(req, timeout=None):
        seen.append((req.full_url, req.headers.get("Authorization")))
        if len(seen) == 1:
            state["key"] = "k2"  # credential rotates between attempts
            raise urllib.error.URLError("down")
        return _Resp({"ok": True})

    monkeypatch.setattr(http_client.urllib.request, "urlopen", fake_urlopen)
    http_client.post_json(
        lambda: "http://x/chat",
        {},
        headers=lambda: {"Authorization": f"Bearer {state['key']}"},
        sleep=lambda s: None,
    )
    assert seen == [("http://x/chat", "Bearer k1"), ("http://x/chat", "Bearer k2")]
