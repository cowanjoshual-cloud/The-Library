"""Cross-referencing between folios — the linked_hits weak spot (2026-12-19).

The retrieval eval showed linked_hits_avg=0.05: when a folio is recalled, the
folios it cites rarely come back, because folios almost never cite each other.
This module fixes that deterministically (no model calls):

* attach(memory, entry, path): at save time, score every other indexed folio
  against this folio's tokens (TF-IDF), take the top few above a floor, and
  append a "## See also" section of markdown links to the folio file. Recall
  is similarity-led, so cited folios are exactly the ones recall surfaces —
  the citation and the ranking agree.
* backfill(entries_dir): the same over existing folios on disk that lack a
  "## See also" section. Builds its own index over the files; never touches
  the live memory instance, so it is safe to run while the service is up.

Nothing here is fatal: a broken cross-link pass must not lose a folio.
"""
from __future__ import annotations

import os
import re
from typing import Any, Dict, List, Tuple

from library_parts.tfidf import _TfIdfIndex

MIN_SCORE = 0.05
MAX_LINKS = 3
STATUS_RE = re.compile(r"\*\*Status\*\*\s*\|\s*`(?:IN PROGRESS|FAILED)`", re.I)
TITLE_RE = re.compile(r"^#\s*(?:Library Folio:\s*)?(.*?)\s*$", re.M)


def _append_section(path: str, scored: List[Tuple[float, str, str, str]]) -> List[str]:
    """Append the See-also section to a folio file. Returns the linked ids."""
    if not scored:
        return []
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            text = f.read()
    except OSError:
        return []
    if "## See also" in text:
        return []
    lines = ["", "## See also", ""]
    for _s, eid, title, fname in scored:
        lines.append(f"- [{title}]({fname})")
    try:
        with open(path, "a", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
    except OSError:
        return []
    return [eid for _s, eid, _t, _f in scored]


def attach(memory, entry, path: str) -> List[str]:
    """Link a just-saved folio to its most similar existing folios."""
    try:
        tokens = _TfIdfIndex._tokenize(entry.to_markdown())
        if not tokens:
            return []
        scored: List[Tuple[float, str, str, str]] = []
        for nd in getattr(memory, "nodes", []):
            eid = nd.get("entry_id")
            if not eid or eid == entry.id:
                continue
            s = memory._tfidf.score(eid, tokens)
            if s >= MIN_SCORE:
                fname = os.path.basename(nd.get("full_path") or f"{eid}.md")
                scored.append((s, eid, nd.get("title") or eid, fname))
        scored.sort(key=lambda x: -x[0])
        return _append_section(path, scored[:MAX_LINKS])
    except Exception:
        return []


def backfill(entries_dir: str, limit: int | None = None) -> Dict[str, int]:
    """Link existing folios on disk that have no See-also section yet."""
    folios: Dict[str, Tuple[str, str]] = {}
    for name in sorted(os.listdir(entries_dir)):
        if not name.endswith(".md"):
            continue
        path = os.path.join(entries_dir, name)
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                text = f.read()
        except OSError:
            continue
        if "## See also" in text or STATUS_RE.search(text):
            continue
        eid = name[:-3]
        m = TITLE_RE.search(text)
        folios[eid] = (text, m.group(1).strip() if m else eid)

    ids = sorted(folios)
    if limit:
        ids = ids[-limit:]
    index = _TfIdfIndex()
    for eid, (text, _t) in folios.items():
        index.index(eid, text)

    linked = 0
    for eid in ids:
        text, _t = folios[eid]
        tokens = _TfIdfIndex._tokenize(text)
        scored: List[Tuple[float, str, str, str]] = []
        for other in folios:
            if other == eid:
                continue
            s = index.score(other, tokens)
            if s >= MIN_SCORE:
                scored.append((s, other, folios[other][1], f"{other}.md"))
        scored.sort(key=lambda x: -x[0])
        if _append_section(os.path.join(entries_dir, f"{eid}.md"), scored[:MAX_LINKS]):
            linked += 1
    return {"scanned": len(folios), "linked": linked}
