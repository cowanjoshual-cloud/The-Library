#!/usr/bin/env python3
"""Offline retrieval eval for The Library's memory.

Samples real folios and queries their titles. Exact source hits are reported
separately from exact normalized-title-family hits, because repeated titles can
identify more than one distinct dated episode. This remains a title lookup
diagnostic, not a semantic-relevance, answer-accuracy, or task-utility benchmark.
"""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import re
import sys
DEFAULT_STORAGE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "library")
ENTRY_RE = re.compile(r"(entry_\d+_[^)\s]*?\.md)")


def parse_folio(path: str) -> dict | None:
    with open(path, encoding="utf-8", errors="replace") as fh:
        text = fh.read()
    entry_id = os.path.basename(path)[: -len(".md")]
    title = entry_id
    m = re.search(r"^#\s*(?:Library Folio:\s*)?(.*?)\s*$", text, re.M)
    if m:
        title = m.group(1).strip() or entry_id
    linked = {m.group(1)[:-3] for m in ENTRY_RE.finditer(text)}
    linked.discard(entry_id)
    if re.search(r"\*\*Status\*\*\s*\|\s*`(?:IN PROGRESS|FAILED)`", text, re.I):
        return None
    return {"entry_id": entry_id, "title": title, "linked": sorted(linked), "path": path}


def norm_title(title: str) -> str:
    words = re.sub(r"[^a-z0-9]+", " ", title.lower()).split()
    return " ".join(words[:8])



def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--storage", default=DEFAULT_STORAGE)
    ap.add_argument("--limit", type=int, default=20)
    ap.add_argument("--top-k", type=int, default=5)
    ap.add_argument("--depth", type=int, default=0)
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    from memory import TheLibraryMemory

    entries = []
    for sub in ("entries", "knowledge", "archive"):
        d = os.path.join(args.storage, sub)
        if os.path.isdir(d):
            for name in sorted(os.listdir(d)):
                if name.endswith(".md"):
                    entry = parse_folio(os.path.join(d, name))
                    if entry:
                        entries.append(entry)
    entries.sort(key=lambda x: x["entry_id"])
    if not entries:
        print("no folios found", file=sys.stderr)
        return 2

    # One representative per normalized title family (2026-12-19). The live
    # ledger held 15 identical "Idle Initiative 20261218..." folios; sampling
    # them all spent 15 of 20 case slots demanding indistinguishable entry_ids
    # — a duplicate artifact, not a weak spot. Families: newest representative
    # wins (the one recall should actually return).
    families: dict[str, dict] = {}
    for entry in entries:
        fam = norm_title(entry["title"])
        cur = families.get(fam)
        if cur is None or entry["entry_id"] > cur["entry_id"]:
            families[fam] = entry
    representatives = sorted(families.values(), key=lambda x: x["entry_id"])
    step = max(1, len(representatives) // args.limit)
    sample = representatives[::step][: args.limit]

    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        mem = TheLibraryMemory(storage_dir=args.storage)

    titles_by_family = {}
    for entry in entries:
        titles_by_family.setdefault(norm_title(entry["title"]), set()).add(entry["entry_id"])

    results = []
    for case in sample:
        try:
            hits = mem.recall(
                case["title"], depth=args.depth, top_k=args.top_k, reinforce=False
            )
        except TypeError:
            # Older memory.py has no read-only mode.
            hits = mem.recall(case["title"], depth=args.depth, top_k=args.top_k)
        hits = hits[: args.top_k]
        ids = [h.get("entry_id") for h in hits]
        titles = [h.get("title", "") for h in hits]
        rank = ids.index(case["entry_id"]) + 1 if case["entry_id"] in ids else None
        family_ids = titles_by_family.get(norm_title(case["title"]), {case["entry_id"]})
        family_hit = any(h.get("entry_id") in family_ids for h in hits)
        linked_hits = len(set(ids) & set(case["linked"]))
        results.append(
            {
                "query": case["title"][:200],
                "source": case["entry_id"],
                "source_rank": rank,
                "title_family_size": len(family_ids),
                "title_family_hit": family_hit,
                "linked": len(case["linked"]),
                "linked_hits": linked_hits,
                "unique": len({norm_title(t) for t in titles}),
                "returned": ids,
            }
        )

    n = len(results)
    summary = {
        "cases": n,
        "source_at_1": sum(1 for r in results if r["source_rank"] == 1),
        "source_at_k": sum(1 for r in results if r["source_rank"] is not None),
        "unambiguous_source_at_1": sum(
            1 for r in results if r["title_family_size"] == 1 and r["source_rank"] == 1
        ),
        "exact_title_family_at_k": sum(1 for r in results if r["title_family_hit"]),
        "unambiguous_sources": sum(1 for r in results if r["title_family_size"] == 1),
        "ambiguous_sources": sum(1 for r in results if r["title_family_size"] > 1),
        "unambiguous_source_at_k": sum(
            1 for r in results if r["title_family_size"] == 1 and r["source_rank"] is not None
        ),
        "metric_note": "title lookup only; does not measure answer correctness or task utility",
        "linked_hits_avg": round(sum(r["linked_hits"] for r in results) / n, 2),
        "unique_avg": round(sum(r["unique"] for r in results) / n, 2),
        "top_k": args.top_k,
        "depth": args.depth,
    }
    payload = {"summary": summary, "results": results}
    print(json.dumps(payload, indent=2))
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())