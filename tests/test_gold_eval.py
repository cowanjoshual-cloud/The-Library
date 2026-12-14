"""Offline tests for the gold-standard paired memory eval (evals/gold_eval.py).

No model calls: schema validation against a synthetic case file, the
deterministic scorer, judge-response parsing, and the ON-arm context
builder against a stub memory.
"""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "evals"))

import gold_eval


def test_public_case_file_is_wellformed_and_grounded():
    cases = gold_eval.load_cases()  # validates fields + source_refs exist
    assert len(cases) == 3
    categories = {c["category"] for c in cases}
    assert {"change_of_mind", "config_debug"} <= categories
    for case in cases:
        assert len(case["key_facts"]) >= 1
        assert case["question"].strip().endswith("?")
        assert case["source_refs"]


def test_missing_source_still_fails_validation(tmp_path):
    cases = gold_eval.load_cases()
    with pytest.raises(ValueError, match="source_ref does not exist"):
        gold_eval.validate_cases(cases, root=tmp_path)


def test_remote_requires_explicit_opt_in_before_probe(monkeypatch, capsys):
    monkeypatch.setenv("GOLD_EVAL_BASE_URL", "https://example.test/v1")
    monkeypatch.setattr(gold_eval.urllib.request, "build_opener",
                        lambda *a: pytest.fail("must not open a provider"))
    assert gold_eval.main(["--mode", "paired"]) == 3
    assert "--allow-remote" in capsys.readouterr().err


def test_local_default_does_not_inherit_hermes_key(monkeypatch):
    for key in ("GOLD_EVAL_BASE_URL", "GOLD_EVAL_API_KEY", "GOLD_EVAL_MODEL"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("OPENROUTER_API_KEY", "not-an-eval-key")
    client = gold_eval.ModelClient()
    assert client.base_url == "http://127.0.0.1:8888/v1"
    assert client.api_key is None
    assert not any(isinstance(x, gold_eval.urllib.request.ProxyHandler)
                   for x in client.opener.handlers)
    assert gold_eval.NoRedirect().redirect_request(
        None, None, 307, "", {}, "https://example.test") is None


def test_remote_opt_in_requires_https_and_explicit_model(monkeypatch):
    monkeypatch.delenv("GOLD_EVAL_MODEL", raising=False)
    with pytest.raises(ValueError, match="HTTPS"):
        gold_eval.ModelClient("http://example.test/v1", allow_remote=True)
    with pytest.raises(ValueError, match="GOLD_EVAL_MODEL"):
        gold_eval.ModelClient("https://example.test/v1", allow_remote=True)
    client = gold_eval.ModelClient("https://example.test/v1", model="fixture-model",
                                   allow_remote=True)
    assert client.model == "fixture-model"


def test_keyfact_coverage_alternatives():
    facts = [["af_heart"], ["50/50", "equal"], ["0.9"]]
    score, hits = gold_eval.keyfact_coverage("The blend is AF_HEART + am_adam, equal weights, speed 0.9.", facts)
    assert score == 1.0 and hits == [True, True, True]
    score, hits = gold_eval.keyfact_coverage("I do not know.", facts)
    assert score == 0.0 and hits == [False, False, False]
    # partial: one of three groups
    score, _ = gold_eval.keyfact_coverage("af_heart only", facts)
    assert abs(score - 1 / 3) < 1e-9


def test_parse_judge_strict_and_embedded():
    obj = gold_eval.parse_judge(
        '{"off_coverage": 0.2, "on_coverage": 0.9, "off_hallucination": true, '
        '"on_hallucination": false, "notes": "memory carried it"}')
    assert obj["off_coverage"] == 0.2 and obj["on_coverage"] == 0.9
    assert obj["off_hallucination"] is True and obj["on_hallucination"] is False
    # judge wrapping JSON in prose still parses
    obj = gold_eval.parse_judge('Here is the result: {"off_coverage": 1, "on_coverage": 1} done')
    assert obj["off_coverage"] == 1.0


class _StubLedger:
    def search(self, query, top_k=3):
        return [{"id": "claim-1", "content": "The studio ignores unknown model names."}]


class _StubMemory:
    ledger = _StubLedger()

    def recall(self, query, depth=0, top_k=5, reinforce=False):
        return [{"entry_id": "entry-9", "title": "Studio notes",
                 "synthesis": "A bogus model name still gets the loaded model served."}]


def test_build_memory_context_injects_claims_and_folios():
    context, sources = gold_eval.build_memory_context(_StubMemory(), "bogus model name?")
    assert "claim-1" in context and "ignores unknown model" in context
    assert "entry-9" in context
    assert sources == ["claim:claim-1", "folio:entry-9"]


def test_prompts_carry_the_contract():
    assert "{question}" in gold_eval.ANSWER_OFF
    assert "memory context" in gold_eval.ANSWER_ON
    assert "ONLY a JSON object" in gold_eval.JUDGE


def test_summarize_paired_rows():
    rows = [
        {"id": "a", "keyword_coverage": {"off": 0.0, "on": 1.0},
         "judge": {"off_coverage": 0.1, "on_coverage": 0.9,
                   "off_hallucination": True, "on_hallucination": False}},
        {"id": "b", "keyword_coverage": {"off": 0.5, "on": 0.5},
         "judge": {"error": "boom"}},
    ]
    s = gold_eval.summarize(rows)
    assert s["cases"] == 2
    assert s["judge_on_mean"] == 0.9
    assert s["judge_off_hallucinations"] == 1
    assert s["judge_errors"] == 1
    assert s["keyword_off_mean"] == 0.25
