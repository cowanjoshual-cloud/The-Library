"""Discover list prices separately from actual access. No guesswork about a model's price."""
import os
import re
from .provider_http import BASE, GOOGLE, request, key

PRICE = "https://aistudio.google.com/docs/pricing.md"
RATE = "https://aistudio.google.com/docs/rate-limits.md"


def row(provider, model, state, limits, source, **fields):
    return dict(provider=provider, model=model, state=state, limits=limits, source=source, **fields)


def free_id(s):
    return isinstance(s, str) and bool(re.fullmatch(r"[a-zA-Z0-9_~][a-zA-Z0-9._:/~+-]{0,158}", s))


def free_routed(item):
    rate = item.get("pricing") or {}
    try:
        return (free_id(item.get("id")) and item["id"].endswith(":free")
                and float(rate["prompt"]) == float(rate["completion"]) == float(rate.get("request", 0)) == 0
                and "text" in (item.get("architecture") or {}).get("output_modalities", ["text"]))
    except (ValueError, TypeError, KeyError):
        return False


def routed(provider):
    base = BASE[provider]
    balance, note = {}, "Account limits unknown"
    eligible = "candidate" if key(provider) else "key needed"
    if provider == "openrouter" and key(provider):
        meta = request(base + "/key", provider)["data"]
        daily = meta.get("free_model_daily_requests") or {}
        if "remaining" in daily:
            balance = {"daily": daily["limit"], "remaining": daily["remaining"]}
            note = "Shared UTC day, measured by /key"
        else:
            note = "Daily quota unavailable"
    return [row(provider, i["id"], eligible, note, base + "/models", **balance)
            for i in request(base + "/models")["data"] if free_routed(i)]


def google_prices(doc):
    found = set()
    for section in re.split(r"(?m)^## ", doc)[1:]:
        match = re.search(r'id="([a-z0-9.-]+)"', section.splitlines()[0])
        first = section.partition("{% table %}")[2].partition("{% /table %}")[0]
        if match and "* Free Tier" in first and all(
                re.search(r"\* " + direction + r" price[^\n]*\n\s*\* Free of charge", first)
                for direction in ("Input", "Output")):
            found.add(match[1])
    return found


def google():
    if not key("google"):
        return [row("google", "Gemini", "key needed", "Free project required", PRICE)]
    ids = google_prices(request(PRICE, markdown=True))
    if not ids:
        raise ValueError("No verified rates")
    result = []
    for item in request(GOOGLE + "/models?pageSize=1000", "google")["models"]:
        model = item["name"].removeprefix("models/")
        gemma = model.startswith("gemma-4-") and "gemma-4" in ids
        if not free_id(model) or not (gemma or model in ids):
            continue
        if "generateContent" not in item.get("supportedGenerationMethods", []):
            continue
        if re.search("live|image|tts|embed|audio|robot|banana|decision|transcribe|omni", model):
            continue
        state = "candidate" if gemma or os.getenv("LIBRARY_GOOGLE_FREE_PROJECT") == "1" else "check free project"
        result.append(row("google", model, state, "Per-project, exact text limits unknown", PRICE))
    return result


def local():
    api = "http://127.0.0.1:11434/api/"
    loaded = {x["name"] for x in request(api + "ps")["models"]}
    return [row("ollama", i["name"], "candidate" if i["name"] in loaded else "installed, unloaded",
                "Local resources, no API quota", api + "tags") for i in request(api + "tags")["models"]
            if free_id(i["name"]) and not i.get("remote_host") and not i["name"].endswith("cloud")]


def additional(provider):
    url = BASE[provider] + "/models"
    note = "Free plan required, exact limits depend on account"
    if not key(provider):
        return [row(provider, "Account", "key needed", note, url)]
    if provider not in os.getenv("LIBRARY_FREE_ACCOUNTS", "").split(","):
        return [row(provider, "Account", "check free project", note, url)]
    if provider == "ollama-cloud":
        url = "https://ollama.com/api/tags"
        names = [r["name"] for r in request(url)["models"] if "completion" in r.get("capabilities", [])]
    else:
        names = [r["id"] for r in request(url, provider)["data"] if r.get("active", True)]
    return [row(provider, n, "candidate", note, url) for n in names if free_id(n) and
            not re.search("embed|moderation|whisper|transcri|speech|audio|tts|guard|image", n, re.I)]
