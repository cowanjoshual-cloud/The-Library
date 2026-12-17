"""Tests for bench.grade – the scoring function in library_runtime/bench.py."""
import json
import pytest
from library_runtime.bench import grade, EXPECTED


def test_all_correct_returns_all_keys():
    """All correct answers returns every key (count derived, never hardcoded)."""
    result = grade(json.dumps(EXPECTED))
    assert set(result) == set(EXPECTED.keys())
    assert len(result) == len(EXPECTED)


def test_partial_correct_returns_subset():
    """Partial correct returns only the matching keys."""
    data = dict(EXPECTED, coding=0, systems=0, reasoning=0)
    result = grade(json.dumps(data))
    assert set(result) == {"reviewer", "research", "archivist"}


def test_malformed_json_raises_value_error():
    """Malformed JSON raises ValueError (from json.loads)."""
    with pytest.raises(ValueError):
        grade("not json at all {{{{")


def test_markdown_wrapped_json_parses_correctly():
    """Markdown-wrapped JSON (```json ... ```) is stripped and parsed."""
    wrapped = "```json\n" + json.dumps(EXPECTED) + "\n```"
    result = grade(wrapped)
    assert set(result) == set(EXPECTED.keys())


def test_empty_object_returns_empty_list():
    """Empty JSON object returns no matching keys."""
    result = grade("{}")
    assert result == []
