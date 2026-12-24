"""In-process retrieval sanity check over real folios.

The standalone retrieval_eval.py script was removed from the repo (see README).
This module now runs the same idea directly against the live memory: sample a
fixed set of indexed nodes, ask recall() for their title, and check whether the
originating node comes back within the top-k. Read-only by design: depth=0 and
reinforce=False keep the check from mutating activations or edges.
"""
import random


def evaluate(lib, sample_size=20, top_k=5, seed=20261223):
    memory = lib.memory
    nodes = [nd for nd in memory.nodes if nd.get("title")]
    if not nodes:
        return {"summary": {"sampled": 0}, "weakest": [],
                "note": "No folios indexed yet \u2014 nothing to evaluate."}
    sample = random.Random(seed).sample(nodes, min(sample_size, len(nodes)))
    recalled = 0
    ranks = []
    misses = []
    for nd in sample:
        query = nd["title"][:120]
        try:
            results = memory.recall(query, depth=0, top_k=top_k, reinforce=False)
        except Exception as exc:  # keep the sample moving on a single bad node
            misses.append({"source": nd.get("entry_id") or str(nd.get("id")),
                           "rank": None, "query": query, "error": str(exc)[:120]})
            continue
        origin = nd.get("entry_id") or str(nd.get("id"))
        rank = next((i + 1 for i, r in enumerate(results)
                     if (r.get("entry_id") or f"raw_{r.get('id')}") == origin), None)
        if rank:
            recalled += 1
            ranks.append(rank)
        else:
            misses.append({"source": origin, "rank": None, "query": query})
    weakest = sorted(misses, key=lambda m: m["query"])
    return {
        "summary": {
            "sampled": len(sample),
            "recalled_at_k": recalled,
            "recall_at_k": round(recalled / len(sample), 3),
            "k": top_k,
            "mean_rank": round(sum(ranks) / len(ranks), 2) if ranks else None,
        },
        "weakest": weakest[:2],
        "reproduce": "evaluate tool (library_runtime/evaluation.py, in-process self-retrieval)",
    }
