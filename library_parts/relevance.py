"""Prefer current sources and named entities. Historical evidence remains addressable."""
import re
from .tfidf import _TfIdfIndex


def retired_sources(ledger, query):
    if not ledger or not re.search(r"\b(current|currently|now|latest|today|present)\b", query, re.I):
        return set()
    if re.search(r"\b(previous|former|earlier|before|history|historical|past|changed|compare)\b", query, re.I):
        return set()
    current, retired = set(), set()
    for claim in ledger.list():
        refs = {s[6:] for s in claim.get("source_refs", []) if s.startswith("folio:")}
        if claim["status"] == "active":
            current.update(refs)
        if claim["status"] in {"superseded", "retracted"}:
            retired.update(refs)
    return retired - current


def prefer_named_subject(query, ranked, index):
    """For a single specific subject, prefer direct evidence over generic procedural matches."""
    if len(ranked) < 2:
        return ranked
    words = re.findall(r"\b[A-Za-z][A-Za-z0-9]+\b", query)
    names = {w.lower() for pos, w in enumerate(words)
             if (any(c.isdigit() for c in w) or (w.isupper() and len(w) > 1) or
                 (pos > 0 and w[0].isupper())) and w.lower() not in _TfIdfIndex._STOP}
    if len(names) != 1 or re.search(r"\b(compare|versus|instead|different|previous|both)\b", query, re.I):
        return ranked
    subject = next(iter(names))
    matches = [(score, node) for score, node in ranked
               if subject in index.tokens(node.get("entry_id", ""))]
    if not matches or matches[0][0] < ranked[0][0] * .8:
        return ranked
    return matches
