"""Discover list prices separately from actual access. No guesswork about a model's price."""
import json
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
    items = request(base + "/models")["data"]
    rows = [row(provider, i["id"], eligible, note, base + "/models", **balance)
            for i in items if free_routed(i)]
    if provider == "openrouter":
        rows = _mark_rotation(rows, items)
    return rows


def _mark_rotation(rows, items):
    """R2 (Josh, 2026-12-17): Josh's Nvidia rotation family from
    config/models.json must be visible in the catalog even when a member is
    not a free route (paid members) or absent from OpenRouter. Free members
    keep their candidate state and gain `rotating`; the Librarian's
    assignments prefer them and rotate across the family's per-model free
    quotas instead of burning one model's limit."""
    rotating = rotation_ids()
    if not rotating:
        return rows
    seen = {r["model"] for r in rows}
    listed = {i.get("id"): i for i in items if isinstance(i, dict)}
    for position, model_id in enumerate(rotating):
        if model_id in seen:
            for r in rows:
                if r["model"] == model_id:
                    r["rotating"] = True
                    r["rotation_position"] = position
            continue
        item = listed.get(model_id)
        state = "paid, rotation member" if item is not None else "not listed"
        rows.append(row("openrouter", model_id, state,
                        "Rotation family member, not a free route",
                        BASE["openrouter"] + "/models",
                        rotating=True, rotation_position=position))
    return rows


def google_prices(doc):
    """Free-tier model ids from the Google AI pricing doc.

    The doc changed format in 2026-12 (HTML <table> with a Free Tier column,
    model ids in heading anchors `{#id}`); the old {% table %} markdown form
    is kept as a fallback so either format parses. A section counts as free
    only when BOTH its Free Tier input and output prices say 'Free of
    charge' — fails closed like before.
    """
    found = set()
    for section in re.split(r"(?m)^## ", doc)[1:]:
        head = section.splitlines()[0] if section else ""
        match = (re.search(r"\{#([\w.-]+)\}", head)
                 or re.search(r'id="([\w.-]+)"', head)
                 or re.search(r"(?m)^\*\[`([\w.-]+)`\]", section))
        if not match:
            continue
        if _section_free(section):
            found.add(match.group(1))
    return found


def _section_free(section):
    for table in re.findall(r"<table>(.*?)</table>", section, re.S):
        rows = [[re.sub(r"<[^>]+>", "", c).strip()
                 for c in re.findall(r"<t[hd]>(.*?)</t[hd]>", tr, re.S)]
                for tr in re.findall(r"<tr>(.*?)</tr>", table, re.S)]
        rows = [r for r in rows if r]
        if not rows:
            continue
        free_idx = next((i for i, c in enumerate(rows[0]) if "free tier" in c.lower()), None)
        if free_idx is None:
            continue
        free = {}
        for row in rows[1:]:
            if len(row) <= free_idx:
                continue
            label = row[0].lower()
            if label.startswith("input price"):
                free["in"] = "free of charge" in row[free_idx].lower()
            elif label.startswith("output price"):
                free["out"] = "free of charge" in row[free_idx].lower()
        if free.get("in") and free.get("out"):
            return True
    # Legacy {% table %} markdown format (pre-2026-12 docs).
    first = section.partition("{% table %}")[2].partition("{% /table %}")[0]
    if "* Free Tier" in first:
        return all(re.search(r"\* " + direction + r" price[^\n]*\n\s*\* Free of charge", first)
                   for direction in ("Input", "Output"))
    return False


def rotation_ids():
    """Josh's Nvidia rotation family (config/models.json nvidia_rotating),
    read live. Empty list when the config is missing or malformed — the
    catalog then behaves exactly as before."""
    try:
        from .local_config import config_path
        data = json.loads(config_path("models.json").read_text())
        ids = data.get("nvidia_rotating") if isinstance(data, dict) else None
        return [i for i in ids if isinstance(i, str)] if isinstance(ids, list) else []
    except Exception:
        return []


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
