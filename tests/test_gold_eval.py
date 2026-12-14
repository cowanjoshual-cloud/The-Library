"""Offline tests for the gold-standard paired memory eval (evals/gold_eval.py).

No model calls: schema validation against the real case file, the
deterministic scorer, judge-response parsing, and the ON-arm context
builder against a stub memory.
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "evals"))

import gold_eval


def test_case_file_is_25_wellformed_grounded_cases():
    cases = gold_eval.load_cases()  # validates fields + source_refs exist
    assert len(cases) == 25
    categories = {c["category"] for c in cases}
    assert {"change_of_mind", "config_debug"} <= categories
    for case in cases:
        assert len(case["key_facts"]) >= 1
        assert case["question"].strip().endswith("?")
        assert case["source_refs"]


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
