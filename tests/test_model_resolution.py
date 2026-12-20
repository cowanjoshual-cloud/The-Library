"""Unified model resolution (2026-12-15 code upgrades):

precedence panel > role env > librarian env > config role > config
universal > provider default; config-tier names validated against the
provider's live list with a loud fallback; provider lists TTL-cached
so swapping the loaded model needs no restart.
"""
import json

import pytest

import model_defaults
from library_runtime import models as runtime_models


@pytest.fixture(autouse=True)
def _clean(monkeypatch, tmp_path):
    monkeypatch.setattr(model_defaults, "_cache", {})
    monkeypatch.setattr(model_defaults, "_cache_at", {})
    monkeypatch.setattr(model_defaults, "_last_failure_at", {})
    for var in ("LIBRARY_LIBRARIAN_MODEL", "LIBRARY_OPENAI_COMPATIBLE_MODEL",
                "LIBRARY_CODING_MODEL", "LIBRARY_ROUTER_MODEL"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("LIBRARY_HOME", str(tmp_path))
    return tmp_path


def _config(tmp_path, roles=None, panels=None):
    d = tmp_path / "library" / "local_config"
    d.mkdir(parents=True, exist_ok=True)
    (d / "models.json").write_text(json.dumps(
        {"roles": roles or {}, "panels": panels or {}, "chat_model": None}))
    return d / "models.json"


def _no_provider(monkeypatch):
    monkeypatch.setattr(model_defaults, "compatible_base_url", lambda: None)
    monkeypatch.setattr(model_defaults, "default_model", lambda refresh=False: "provider-default")


def test_precedence_panel_role_env_librarian_env_config(monkeypatch, tmp_path):
    _no_provider(monkeypatch)
    _config(tmp_path, roles={"coding": "cfg-coding", "universal": "cfg-universal"},
            panels={"mypanel": "panel-model"})
    # config tier
    assert model_defaults.resolve_model("coding") == "cfg-coding"
    assert model_defaults.resolve_model("router") == "cfg-universal"
    assert model_defaults.resolve_model("coding", panel="mypanel") == "panel-model"
    # librarian env beats config, loses to per-role env and panel
    monkeypatch.setenv("LIBRARY_LIBRARIAN_MODEL", "env-librarian")
    assert model_defaults.resolve_model("coding") == "env-librarian"
    assert model_defaults.resolve_model("coding", panel="mypanel") == "panel-model"
    monkeypatch.setenv("LIBRARY_CODING_MODEL", "env-coding")
    assert model_defaults.resolve_model("coding") == "env-coding"
    assert model_defaults.resolve_model("router") == "env-librarian"


def test_provider_default_when_nothing_configured(monkeypatch, tmp_path):
    _no_provider(monkeypatch)
    _config(tmp_path)
    assert model_defaults.resolve_model("coding") == "provider-default"


def test_config_model_absent_from_provider_falls_back_loudly(monkeypatch, tmp_path, caplog):
    _config(tmp_path, roles={"coding": "stale-model"})
    monkeypatch.setattr(model_defaults, "compatible_base_url", lambda: "http://provider")
    monkeypatch.setattr(model_defaults, "_compatible_model_ids",
                        lambda refresh=False: ["fresh-model", "other"])
    with caplog.at_level("WARNING"):
        assert model_defaults.resolve_model("coding") == "fresh-model"
    assert "stale-model" in caplog.text and "fresh-model" in caplog.text


def test_config_model_present_on_provider_is_honoured(monkeypatch, tmp_path):
    _config(tmp_path, roles={"coding": "cfg-model"})
    monkeypatch.setattr(model_defaults, "compatible_base_url", lambda: "http://provider")
    monkeypatch.setattr(model_defaults, "_compatible_model_ids",
                        lambda refresh=False: ["cfg-model", "other"])
    assert model_defaults.resolve_model("coding") == "cfg-model"


def test_env_model_honoured_verbatim_even_if_unlisted(monkeypatch, tmp_path):
    _config(tmp_path, roles={"coding": "cfg-model"})
    monkeypatch.setattr(model_defaults, "compatible_base_url", lambda: "http://provider")
    monkeypatch.setattr(model_defaults, "_compatible_model_ids",
                        lambda refresh=False: ["someone-else"])
    monkeypatch.setenv("LIBRARY_LIBRARIAN_MODEL", "testing-this-one")
    assert model_defaults.resolve_model("coding") == "testing-this-one"


def test_compatible_model_list_ttl_cache(monkeypatch, tmp_path):
    monkeypatch.setenv("LIBRARY_MODEL_LIST_TTL_S", "60")
    monkeypatch.setattr(model_defaults, "compatible_base_url", lambda: "http://provider")
    monkeypatch.setattr(model_defaults, "compatible_api_key", lambda: None)
    calls = {"n": 0}

    def fake_get_json(url, timeout=5, headers=None):
        calls["n"] += 1
        return {"data": [{"id": "m1"}]}

    monkeypatch.setattr("library_runtime.http_client.get_json", fake_get_json)
    assert model_defaults._compatible_model_ids() == ["m1"]
    assert model_defaults._compatible_model_ids() == ["m1"]
    assert calls["n"] == 1  # second call served from TTL cache
    # Expire the entry: next call refetches (model swap picked up live).
    model_defaults._cache_at["compatible_models:http://provider"] -= 3600
    assert model_defaults._compatible_model_ids() == ["m1"]
    assert calls["n"] == 2


def test_provider_list_prefers_loaded_model_first(monkeypatch, tmp_path):
    # Follow-loaded: Studio lists every known model with loaded flags;
    # the resolver's provider default must be the loaded one, wherever
    # it sits in the registry order, so swapping Studio's loaded model
    # needs no env change or restart.
    monkeypatch.setattr(model_defaults, "compatible_base_url", lambda: "http://provider")
    monkeypatch.setattr(model_defaults, "compatible_api_key", lambda: None)

    def fake_get_json(url, timeout=5, headers=None):
        return {"data": [
            {"id": "registry-first", "loaded": False},
            {"id": "second-row", "status": {"value": "loaded"}},
            {"id": "third-row"},
        ]}

    monkeypatch.setattr("library_runtime.http_client.get_json", fake_get_json)
    assert model_defaults._compatible_model_ids() == [
        "second-row", "registry-first", "third-row"]
    assert model_defaults.default_model() == "second-row"


def test_generation_model_never_promoted_as_chat_default(monkeypatch, tmp_path):
    # If Studio loads an image/diffusion model, follow-loaded must not
    # resolve the Librarian's chat brain to it: generation-task rows sort
    # after every chat-capable row (loaded or not), though they stay listed.
    monkeypatch.setattr(model_defaults, "compatible_base_url", lambda: "http://provider")
    monkeypatch.setattr(model_defaults, "compatible_api_key", lambda: None)

    def fake_get_json(url, timeout=5, headers=None):
        return {"data": [
            {"id": "flux-image", "loaded": True, "task": "text-to-image"},
            {"id": "chat-model", "loaded": False},
        ]}

    monkeypatch.setattr("library_runtime.http_client.get_json", fake_get_json)
    assert model_defaults._compatible_model_ids() == ["chat-model", "flux-image"]
    assert model_defaults.default_model() == "chat-model"


def test_assigned_delegates_and_keeps_jarvis_fixed(monkeypatch, tmp_path):
    _no_provider(monkeypatch)
    _config(tmp_path, roles={"coding": "cfg-coding"})
    monkeypatch.delenv("LIBRARY_JARVIS_MODEL", raising=False)
    assert runtime_models.assigned("jarvis") == runtime_models.MODEL
    assert runtime_models.assigned("coding") == "cfg-coding"
    monkeypatch.setenv("LIBRARY_LIBRARIAN_MODEL", "local-Qwen")
    assert runtime_models.assigned("librarian") == "local-Qwen"


def test_persisted_catalog_survives_discovery_outage(monkeypatch, tmp_path):
    # 2026-12-20: a long provider outage (Studio /v1/models blocked on a dead
    # network check) empties the in-memory stale window and every chat degraded
    # to "couldn't reach my model" even while completions answered fine. The
    # last good catalog is persisted to the data dir and served on failure.
    monkeypatch.setattr(model_defaults, "compatible_base_url", lambda: "http://provider")
    monkeypatch.setattr(model_defaults, "compatible_api_key", lambda: None)

    def boom(url, timeout=5, headers=None):
        raise TimeoutError("timed out")

    monkeypatch.setattr("library_runtime.http_client.get_json", boom)
    # First: a good discovery persists the catalog.
    monkeypatch.setattr("library_runtime.http_client.get_json",
                        lambda url, timeout=5, headers=None: {"data": [{"id": "m1"}, {"id": "m2"}]})
    assert model_defaults._compatible_model_ids() == ["m1", "m2"]
    persisted = tmp_path / "library" / "model_catalog.json"
    assert persisted.exists()
    # Then: outage + expired in-memory window (and empty _cache) -> persisted served.
    monkeypatch.setattr(model_defaults, "_cache", {})
    monkeypatch.setattr(model_defaults, "_cache_at", {})
    monkeypatch.setattr(model_defaults, "_last_failure_at", {})
    monkeypatch.setattr("library_runtime.http_client.get_json", boom)
    assert model_defaults._compatible_model_ids() == ["m1", "m2"]


def test_outage_probe_cost_is_one_attempt_and_serialised(monkeypatch, tmp_path):
    # 2026-12-20 (L-60): during an outage every caller paid its own 2x12s probe
    # and concurrent callers stamped the dead endpoint (journal: pairs of
    # attempt-1 failures seconds apart; /api/jarvis/status blocked 25s). With a
    # persisted catalog to serve, a failed discovery must cost ONE attempt, and
    # a second caller inside the backoff window must serve without probing.
    monkeypatch.setattr(model_defaults, "compatible_base_url", lambda: "http://provider")
    monkeypatch.setattr(model_defaults, "compatible_api_key", lambda: None)

    calls = {"n": 0}

    def boom(url, timeout=5, headers=None):
        calls["n"] += 1
        raise TimeoutError("timed out")

    # Seed: one good discovery persists the catalog.
    monkeypatch.setattr("library_runtime.http_client.get_json",
                        lambda url, timeout=5, headers=None: {"data": [{"id": "m1"}]})
    assert model_defaults._compatible_model_ids() == ["m1"]
    calls["n"] = 0
    # Outage + expired in-memory window -> persisted catalog served.
    monkeypatch.setattr(model_defaults, "_cache", {})
    monkeypatch.setattr(model_defaults, "_cache_at", {})
    monkeypatch.setattr("library_runtime.http_client.get_json", boom)
    assert model_defaults._compatible_model_ids() == ["m1"]
    assert calls["n"] == 1  # second attempt skipped: a fallback exists
    # Second caller inside the backoff window: served, no probe at all.
    assert model_defaults._compatible_model_ids() == ["m1"]
    assert calls["n"] == 1
