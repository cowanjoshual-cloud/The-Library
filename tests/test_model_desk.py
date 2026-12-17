import json
import time
from types import SimpleNamespace
import pytest
from library_runtime import assignments, bench, catalog, catalog_sources, concierge, google_live, models
from library_runtime.panel_work import external, style_brief
from library_runtime.provider_http import ProviderError
from retrieval_eval import parse_folio


def candidate(**overrides):
    return dict(dict(provider="openrouter", model="a/x:free", state="candidate", limits="shared",
                     tested=time.time(), ms=20, remaining=2, observed={}, passes=list(bench.EXPECTED)), **overrides)


def fake(tmp_path):
    lib = SimpleNamespace(memory=SimpleNamespace(storage_dir=tmp_path))
    lib.catalog = catalog.Catalog(lib)
    lib.catalog.data.update(checked=time.time(), models={"a": candidate(), "b": candidate()},
                            assignments={"coding":"a"})
    return lib


def test_fixed_roles(monkeypatch):
    monkeypatch.setenv("LIBRARY_LIBRARIAN_MODEL", "local-Qwen")
    monkeypatch.setenv("LIBRARY_JARVIS_MODEL", "old")
    # R0 (2026-12-17): LIBRARY_JARVIS_MODEL overrides the Jarvis model.
    assert models.assigned("jarvis") == "old"
    monkeypatch.delenv("LIBRARY_JARVIS_MODEL")
    assert models.assigned("jarvis") == google_live.DEFAULT_MODEL
    assert models.assigned("librarian") == "local-Qwen"


def test_google_stream():
    class WS:
        messages = iter([{"setupComplete": {}},
                         {"serverContent": {"modelTurn":{"parts":[{"inlineData":{"mimeType":"audio/pcm","data":"AA=="}}]}}},
                         {"serverContent": {"outputTranscription":{"text":"Hello"}}},
                         {"serverContent": {"outputTranscription":{"text":" there"},"generationComplete":True}}])

        def send(self, value):
            assert json.loads(value)

        def recv(self, **_):
            return json.dumps(next(self.messages))

    events=[]
    assert google_live.exchange(WS(),"Hi",events.append) == "Hello there"
    assert events == [{"pcm":"AA=="}]


def test_google_failure_falls_back_to_local(monkeypatch):
    def unavailable(*_):
        raise RuntimeError("quota")
    monkeypatch.setattr(concierge,"chat",unavailable)
    monkeypatch.setattr(concierge,"local_reply",lambda *a: "local answer")
    result = concierge.respond(object(),"hello")
    assert result["final_answer"] == "local answer"
    # With the local model also unreachable Jarvis says so instead of raising.
    monkeypatch.setattr(concierge,"local_reply",lambda *a: "")
    result = concierge.respond(object(),"hello")
    assert "couldn't reach" in result["final_answer"]


@pytest.mark.parametrize("name,prices,ok", [("model:free",[0,0,0],True), ("m", [0,0,0],False),
                                           ("m:free",[0,0.001,0],False),("m:free",[0,0,1],False)])
def test_only_zero_routed_prices(name, prices, ok):
    assert catalog_sources.free_routed({"id":name, "pricing":dict(
        zip(["prompt","completion","request"],prices))}) == ok


def test_google_pricing_fails_closed():
    doc = '''# Pricing
## Example {% id="test-id" %}
{% table %}
  * Free Tier
  * Input price
  * Free of charge
  * Output price
  * Free of charge
{% /table %}'''
    assert catalog_sources.google_prices(doc) == {"test-id"}
    assert not catalog_sources.google_prices(doc.replace("Free of charge","Unavailable",1))


def test_scores_and_invalid_assignment(monkeypatch):
    answer = dict(bench.EXPECTED,coding=10)
    res = bench.measure({},lambda *_:json.dumps(answer))
    # EXPECTED has six roles; coding=10 is the one wrong answer → 5 passes.
    assert len(res["passes"]) == 5 and "coding" not in res["passes"]

    # Converged lane map (2026-12-17): triage is a hardcoded router — the
    # Librarian no longer picks models, so assign() must never call the model.
    def no_ask(*a):
        raise AssertionError("hardcoded router must not call the model")
    monkeypatch.setattr(assignments,"ask",no_ask)
    monkeypatch.setenv("LIBRARY_LIBRARIAN_MODEL","Qwen")
    # The standing floor is the result; no Librarian decision overrides it.
    assert assignments.assign(None,{"test":candidate(passes=res["passes"])})[0] == {
        "coding": assignments.DEFAULTS["coding"],
        "reasoning": assignments.DEFAULTS["reasoning"]}


def test_failed_source_is_stale_and_not_routable(monkeypatch,tmp_path):
    lib=fake(tmp_path)
    monkeypatch.setattr(catalog,"scan",lambda:({},{"openrouter":"timeout"}))
    state=lib.catalog.audit()
    assert state["models"]["a"]["state"]=="stale"
    # R1/R2: with no qualified candidates the standing Nvidia floor remains.
    assert state["assignments"]=={"coding":assignments.DEFAULTS["coding"],
                                 "reasoning":assignments.DEFAULTS["reasoning"]}
    assert catalog.Catalog(lib).snapshot()["errors"]=={"openrouter":"timeout"}


def test_quota_failure_invalidates_and_charges_shared_counter(monkeypatch,tmp_path):
    lib=fake(tmp_path)
    def fail(*a):
        raise ProviderError("HTTP 429",120)
    monkeypatch.setattr(catalog,"generate",fail)
    with pytest.raises(ProviderError):
        lib.catalog.consult("coding","a","public")
    state=lib.catalog.snapshot()
    assert state["models"]["b"]["remaining"]==1
    # R1/R2: the invalidated coding assignment falls back to the standing floor.
    assert state["assignments"]=={"coding":assignments.DEFAULTS["coding"],
                                 "reasoning":assignments.DEFAULTS["reasoning"]}
    assert state["models"]["a"]["retry"] > time.time()
    assert "public" not in lib.catalog.path.read_text()


@pytest.mark.parametrize("row", [candidate(remaining=0),candidate(tested=0),candidate(state="key needed"),
                                 candidate(error="failed"),candidate(retry=time.time()+3600)])
def test_failed_or_stale_ineligible(row):
    assert not assignments.eligible(row)


def test_private_data_and_evaluation_stay_local(tmp_path):
    lib=fake(tmp_path)
    assert external(lib,"coding",{"public_task":"Use blue for the button"})=="a"
    assert not external(lib,"coding",{"public_task":"read /home/user/secret"})
    assert not external(lib,"coding",{"task":"read local"})
    assert not external(lib,"archivist",{"task":"Run evaluate action","public_task":"public"})
    assert style_brief("Read /home/user then chat font 18px #abcd00")=="chat font 18px #abcd00"


def test_live_folio_excluded_from_measurement(tmp_path):
    path=tmp_path/"new.md"
    path.write_text("# Entry\n| **Status** | `IN PROGRESS` |\n")
    assert parse_folio(str(path)) is None
