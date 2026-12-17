"""R2 model-check: Google pricing parser, daily floor + error trigger, rotation preference."""
import time
from types import SimpleNamespace

from library_runtime import assignments, catalog as catalog_mod, catalog_sources


HTML_DOC = '''# Gemini Developer API pricing

## Gemini 4 Flash {#gemini-4-flash}

*[`gemini-4-flash`](/docs/models/gemini-4-flash)*

Standard

<table>
<thead>
<tr>
<th>

Feature

</th>
<th>

Free Tier

</th>
<th>

Paid Tier, per 1M tokens in USD

</th>
</tr>
</thead>
<tbody>
<tr>
<th>

Input price

</th>
<th>

Free of charge

</th>
<th>

$1.50

</th>
</tr>
<tr>
<td>

Output price (including thinking tokens)

</td>
<td>

Free of charge

</td>
<td>

$7.50

</td>
</tr>
</tbody>
</table>

## Gemini 4 Carbon {#gemini-4-carbon}

> **Note:** Gemini 4 Carbon is not available on the Free tier.

<table>
<thead>
<tr><th>Feature</th><th>Free Tier</th><th>Paid Tier, per 1M tokens in USD</th></tr>
</thead>
<tbody>
<tr><th>Input price</th><th>Not available</th><th>$4.00</th></tr>
<tr><td>Output price</td><td>Not available</td><td>$12.00</td></tr>
</tbody>
</table>
'''


def test_google_prices_parses_current_doc_format():
    # The 2026-12 doc uses HTML tables and `{#id}` heading anchors; a model
    # counts as free only when its Free Tier input AND output are free.
    assert catalog_sources.google_prices(HTML_DOC) == {"gemini-4-flash"}


def test_daily_floor_and_error_trigger(tmp_path):
    lib = SimpleNamespace(memory=SimpleNamespace(storage_dir=str(tmp_path)))
    cat = catalog_mod.Catalog(lib)
    now = int(time.time())
    cat.data.update(models={}, assignments={}, checked=now - 90000, next=now - 3600)
    assert cat.daily_due()           # >24h since the last check → due
    cat.note_error("chat degraded")  # error trigger pulls `next` forward
    assert cat.data["next"] <= int(time.time()) + 120
    assert cat.data["errors"]["operator"] == "chat degraded"
    cat.data.update(checked=int(time.time()), next=int(time.time()) + 3600)
    assert not cat.daily_due()       # a fresh check is not daily-due


def test_rotation_floor_prefers_spare_quota(monkeypatch):
    monkeypatch.setattr(assignments, "DEFAULTS", {"coding": "nvidia/a:free"})
    passes = ["coding", "reasoning", "research"]
    rows = {
        "openrouter/nvidia/a:free": {"provider": "openrouter", "model": "nvidia/a:free",
                                     "state": "candidate", "tested": time.time(), "ms": 30,
                                     "passes": passes, "remaining": 0, "rotating": True},
        "openrouter/nvidia/b:free": {"provider": "openrouter", "model": "nvidia/b:free",
                                     "state": "candidate", "tested": time.time(), "ms": 40,
                                     "passes": passes, "remaining": 3, "rotating": True},
    }
    # Default out of quota → rotate to the family member with spare quota.
    assert assignments._rotation_floor(rows)["coding"] == "openrouter/nvidia/b:free"
    # Default with quota → no rotation needed.
    rows["openrouter/nvidia/a:free"]["remaining"] = 2
    assert assignments._rotation_floor(rows)["coding"] == "openrouter/nvidia/a:free"