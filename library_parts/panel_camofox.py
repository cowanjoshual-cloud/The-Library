"""One-off, authorized page reads through an operator-managed local Camofox API."""
import json
import os
import re
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import ProxyHandler, Request, build_opener
from uuid import uuid4

from .panel_base import BasePanel


PANEL_ID = "camofox_reader"
MAX_RESPONSE = 256 * 1024
MAX_EVIDENCE = 8000
LOCAL_ENDPOINT = re.compile(r"http://(127\.0\.0\.1|\[::1\]|localhost)(?::([0-9]{1,5}))?/?")
HTTPS_HOST = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,62}")
TAB_ID = re.compile(r"[a-zA-Z0-9_-]{1,128}")


class CamofoxError(ValueError):
    pass


def _origin(url, *, setting=False):
    """Return the canonical HTTPS origin; no userinfo, alternate schemes, or wildcards."""
    if (not isinstance(url, str) or not url or len(url) > 2048 or "\\" in url
            or any(ord(ch) <= 32 or ord(ch) >= 127 for ch in url)):
        raise CamofoxError("Use a valid HTTPS URL without credentials")
    try:
        parts = urlsplit(url)
        host, port = parts.hostname, parts.port
    except ValueError:
        raise CamofoxError("Use a valid HTTPS URL without credentials") from None
    if (parts.scheme != "https" or not host or not HTTPS_HOST.fullmatch(host)
            or parts.username is not None or parts.password is not None or port == 0):
        raise CamofoxError("Use a valid HTTPS URL without credentials")
    if setting and (parts.path not in ("", "/") or "?" in url or "#" in url):
        raise CamofoxError("Configure plain HTTPS origins, without paths or queries")
    return "https://" + host + (f":{port}" if port not in (None, 443) else "")


class CamofoxReaderPanel(BasePanel):
    def __init__(self, base, allowed_origins, access_key=""):
        super().__init__(PANEL_ID, "Camofox Page Reader",
                         "Read one approved HTTPS page in an isolated browser session.",
                         ["browser_snapshot"])
        self.base, self.allowed_origins = base, frozenset(allowed_origins)
        self._access_key = access_key
        # No ambient proxies, HTTP redirects, or a browser endpoint set by a prompt.
        from library_runtime.provider_http import NoRedirect
        self._opener = build_opener(ProxyHandler({}), NoRedirect())

    @classmethod
    def configured(cls):
        endpoint = os.environ.get("LIBRARY_CAMOFOX_URL", "").strip()
        origins = os.environ.get("LIBRARY_CAMOFOX_ALLOWED_ORIGINS", "").split(",")
        match = LOCAL_ENDPOINT.fullmatch(endpoint)
        if not match or not any(item.strip() for item in origins):
            return None
        host, port = match.groups()
        port = int(port) if port else 80
        if not 1 <= port <= 65535:
            return None
        if host == "localhost":
            host = "127.0.0.1"
        try:
            allowed = {_origin(item.strip(), setting=True) for item in origins if item.strip()}
        except CamofoxError:
            return None
        key = os.environ.get("LIBRARY_CAMOFOX_ACCESS_KEY", "")
        if any(ord(ch) <= 32 or ord(ch) >= 127 for ch in key):
            return None
        return cls(f"http://{host}:{port}", allowed, key)

    def _approved(self, url):
        if _origin(url) not in self.allowed_origins:
            raise CamofoxError("Page origin is not approved for the Camofox reader")

    def _request(self, method, route, *, body=None, timeout=10):
        headers = {"Accept": "application/json"}
        if self._access_key:
            headers["Authorization"] = "Bearer " + self._access_key
        if body is not None:
            headers["Content-Type"] = "application/json"
        try:
            req = Request(self.base + route, data=None if body is None else json.dumps(body).encode(),
                          method=method, headers=headers)
            with self._opener.open(req, timeout=timeout) as response:
                data = response.read(MAX_RESPONSE + 1)
            if len(data) > MAX_RESPONSE:
                raise CamofoxError("Camofox response exceeded the reader limit")
            result = json.loads(data) if data else {}
            if not isinstance(result, dict) or result.get("error"):
                raise CamofoxError("Camofox returned an invalid or failed response")
            return result
        except HTTPError as exc:
            with exc:
                if method == "DELETE" and exc.code == 404:
                    return {}  # our session already exited or did not open
                raise CamofoxError(f"Camofox returned HTTP {exc.code}") from None
        except (URLError, OSError):
            raise CamofoxError("Local Camofox service is unavailable or timed out") from None
        except (UnicodeError, json.JSONDecodeError):
            raise CamofoxError("Camofox returned unreadable data") from None

    def execute(self, input_data, context=None):
        def fail(message):
            return {"origin": self.id, "status": "error", "error": message}

        url = input_data.get("url")
        try:
            if set(input_data) != {"url"}:
                raise CamofoxError("Camofox reader accepts only a page URL")
            self._approved(url)
        except CamofoxError as exc:
            return fail(str(exc))

        # Never adopt a Hermes tab or account profile. Clean up even if create
        # timed out after the server accepted it or a later response was rejected.
        user = "library-read-" + uuid4().hex
        result = fail("Camofox snapshot did not complete")
        try:
            tab = self._request("POST", "/tabs", body={"url": url, "userId": user, "sessionKey": user})
            status = tab.get("httpStatus")
            if tab.get("navigationOk") is False or (type(status) is int and status >= 400):
                raise CamofoxError("Camofox navigation was blocked or unsuccessful")
            tab_id = tab.get("tabId")
            if not isinstance(tab_id, str) or not TAB_ID.fullmatch(tab_id):
                raise CamofoxError("Camofox did not return a valid tab ID")
            if tab.get("url") is not None:
                self._approved(tab["url"])
            snapshot = self._request("GET", "/tabs/" + tab_id + "/snapshot?" + urlencode({"userId": user}))
            self._approved(snapshot.get("url"))
            content = snapshot.get("snapshot")
            if not isinstance(content, str) or not content.strip():
                raise CamofoxError("Camofox returned no readable page snapshot")
            result = {
                "origin": self.id, "status": "success",
                "data": {"url": snapshot["url"], "content": content[:MAX_EVIDENCE],
                         "trust": "untrusted_web_content",
                         "truncated": len(content) > MAX_EVIDENCE or bool(snapshot.get("truncated"))
                         or bool(snapshot.get("hasMore"))},
            }
        except CamofoxError as exc:
            result = fail(str(exc))
        finally:
            try:
                if self._request("DELETE", "/sessions/" + user, timeout=3).get("ok") is False:
                    raise CamofoxError("Camofox did not close the session")
            except CamofoxError:
                result["cleanup_warning"] = "Camofox session cleanup could not be confirmed"
        return result
