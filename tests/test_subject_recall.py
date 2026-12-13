from library_parts.relevance import retired_sources, prefer_named_subject
from library_parts.tfidf import _TfIdfIndex
from types import SimpleNamespace


def test_earlier_sources_are_available_for_historical_questions():
    ledger=SimpleNamespace(list=lambda:[
        {"status":"retracted","source_refs":["folio:a","folio:b"]},
        {"status":"active","source_refs":["folio:b"]}])
    assert retired_sources(ledger, "What is current?")=={"a"}
    assert retired_sources(ledger, "Compare previous and current versions")==set()
    assert retired_sources(ledger, "What did I say in April?")==set()


def test_similar_procedures_can_be_separated_and_explicitly_compared():
    idx=_TfIdfIndex()
    idx.index("a","Start the Raven service")
    idx.index("b","Start the Finch service")
    ranked=[(3,{"entry_id":"a"}),(2.8,{"entry_id":"b"})]
    assert prefer_named_subject("How do I start the Raven service?",ranked,idx)==ranked[:1]
    assert prefer_named_subject("Compare Raven and Finch",ranked,idx)==ranked
    assert prefer_named_subject("How do I start another service?",ranked,idx)==ranked
