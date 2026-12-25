"""Provider I/O. Never forward Authorization across hosts or include response bodies in errors."""
import json
import time
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, Request, build_opener
from .credentials import secret

GOOGLE = "https://generativelanguage.googleapis.com/v1beta"
BASE = {"openrouter": "https://openrouter.ai/api/v1", "nous": "https://inference-api.nousresearch.com/v1",
        "groq": "https://api.groq.com/openai/v1", "cerebras": "https://api.cerebras.ai/v1",
        "mistral": "https://api.mistral.ai/v1",
        "ollama-cloud": "https://ollama.com/v1"}
KEYS = {"google": "GEMINI_API_KEY", "ollama-cloud": "OLLAMA_API_KEY"}
FIELDS = ("x-ratelimit-limit-requests", "x-ratelimit-remaining-requests",
          "x-ratelimit-remaining-tokens", "x-ratelimit-reset-requests", "retry-after")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


class ProviderError(RuntimeError):
    def __init__(self, message, delay=900):
        super().__init__(message)
        self.until = int(time.time()) + delay


def key(provider):
    token = secret(KEYS.get(provider, provider.upper() + "_API_KEY"))
    if token:
        return token
    # Wizard fallback (2026-12-24): a visitor's provider key saved through the
    # setup portal (providers.json provider_keys) is honoured here too, so
    # keys entered in the wizard actually work instead of only env keys.
    try:
        from . import setup as _setup
        data = _setup.load()
        return str(((data.get("provider_keys") or {}).get(provider) or "")).strip()
    except Exception:
        return ""


def request(url, auth="", data=None, markdown=False, limits=None):
    headers = {"Accept": "text/markdown" if markdown else "application/json"}
    if auth and auth != "ollama":
        token = key(auth)
        if not token:
            raise ProviderError("Credential needed")
        if auth == "google":
            headers["x-goog-api-key"] = token
        else:
            headers["Authorization"] = "Bearer " + token
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = Request(url, headers=headers, data=json.dumps(data).encode() if data is not None else None)
    try:
        with build_opener(NoRedirect()).open(req, timeout=45 if data else 10) as res:
            if limits is not None:
                limits.update({k: res.headers[k] for k in FIELDS if res.headers.get(k)})
            body = res.read(16000001)
            if len(body) > 16000000:
                raise ProviderError("Catalog too large")
            return body.decode() if markdown else json.loads(body)
    except HTTPError as e:
        value = e.headers.get("retry-after", "")
        if limits is not None:
            limits.update({k: e.headers[k] for k in FIELDS if e.headers.get(k)})
        delay = int(value) if value.isdecimal() else (3600 if e.code == 429 else 900)
        raise ProviderError("HTTP " + str(e.code), max(delay, 60)) from None
    except (ValueError, OSError) as e:
        raise ProviderError(type(e).__name__) from None


def generate(row, prompt, limits, length=1800):
    provider, name = row["provider"], row["model"]
    if provider == "mesh":
        # RD-L6: mesh lanes delegate the task to the peer that advertises the
        # model; the peer runs its own lane and replies. No HTTP, no key.
        peer, sep, _advertised = str(name).partition("::")
        if not peer or not sep:
            raise ProviderError("Mesh lane row is missing a peer")
        from .mesh import delegate
        res = delegate(peer, prompt, timeout=120)
        if res.get("error"):
            raise ProviderError(str(res["error"]))
        answer = str(res.get("result", ""))
        if not answer:
            raise ProviderError("Empty answer")
        return answer.strip()
    if provider == "google":
        payload = {"contents": [{"parts": [{"text": prompt}]}],
                   "generationConfig": {"temperature": 0.1, "maxOutputTokens": length}}
        out = request(GOOGLE + "/models/" + name + ":generateContent", provider, payload, limits=limits)
        parts = out["candidates"][0]["content"]["parts"]
        answer = "".join(p.get("text", "") for p in parts if not p.get("thought"))
    else:
        payload = {"model": name, "messages": [{"role": "user", "content": prompt}],
                   "max_tokens": length, "stream": False}
        if provider == "openrouter":
            payload["provider"] = {"max_price": {"prompt": 0, "completion": 0, "request": 0}}
        out = request(BASE[provider] + "/chat/completions", provider, payload, limits=limits)
        answer = out["choices"][0]["message"]["content"]
    if not answer:
        raise ProviderError("Empty answer")
    return answer.strip()
