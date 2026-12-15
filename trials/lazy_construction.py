#!/usr/bin/env python3
"""Lazy-construction retrieval trial inspired by arXiv:2612.21580.

Compares two memory strategies:
  A) Pre-summarized: first 50 chars stored as summary at write time.
  B) Lazy (JIT): raw text stored, TF-IDF retrieval at query time.

No external deps. Stdlib only.
"""
import math, re
from collections import Counter

ENTRIES = [
    "The home desk voice uses Kokoro backend with af_heart and am_adam voices.",
    "Librarian runs on AtomicChat Qwen4-35B-A3B-Uncensored-GGUF model.",
    "Document RAG uses hybrid rerank with lexical-weighted RRF scoring.",
    "GPU broker manages allocation between inference and embedding tasks.",
    "Shelves module organizes library entries into thematic categories.",
    "Panel work dispatches tasks to specialist panels for execution.",
    "Director coordinates the librarian idle initiative cycle.",
    "Isolation module sandboxes trial code before promotion.",
    "Credentials store holds API keys and service tokens securely.",
    "Blue-green deployment swaps core source without restart.",
]

def tokenize(text):
    return re.findall(r'[a-z0-9]+', text.lower())

def tfidf_vectors(docs):
    tokenized = [tokenize(d) for d in docs]
    n = len(docs)
    df = Counter()
    for tokens in tokenized:
        df.update(set(tokens))
    vectors = []
    for tokens in tokenized:
        tf = Counter(tokens)
        vec = {t: (1 + math.log(c)) * math.log(n / (1 + df[t])) for t, c in tf.items()}
        vectors.append(vec)
    return vectors

def cosine_sim(v1, v2):
    common = set(v1) & set(v2)
    dot = sum(v1[t] * v2[t] for t in common)
    n1 = math.sqrt(sum(x*x for x in v1.values()))
    n2 = math.sqrt(sum(x*x for x in v2.values()))
    return dot / (n1 * n2) if n1 and n2 else 0.0

def retrieve(query, docs, top_k=3):
    all_docs = docs + [query]
    vecs = tfidf_vectors(all_docs)
    qv = vecs[-1]
    scores = [(i, cosine_sim(qv, vecs[i])) for i in range(len(docs))]
    scores.sort(key=lambda x: -x[1])
    return scores[:top_k]

def main():
    # --- Strategy A: Pre-summarized (first 50 chars) ---
    summaries = [e[:50] for e in ENTRIES]
    query = "what model does the librarian use"
    print("=== Strategy A: Pre-summarized (first 50 chars) ===")
    print(f"Query: {query}")
    for idx, score in retrieve(query, summaries):
        print(f"  [{score:.3f}] {summaries[idx]}")

    # --- Strategy B: Lazy JIT (raw text, retrieve then answer) ---
    print("\n=== Strategy B: Lazy JIT (raw text) ===")
    print(f"Query: {query}")
    hits = retrieve(query, ENTRIES)
    for idx, score in hits:
        print(f"  [{score:.3f}] {ENTRIES[idx]}")

    # Simple extractive answer from top hit
    best_idx = hits[0][0]
    print(f"\nAnswer (from top chunk): {ENTRIES[best_idx]}")
    print(f"\nConstruction cost: A=summarize {len(ENTRIES)} at write, B=0 at write")
    print(f"Retrieval cost:    A=TF-IDF on {len(summaries)} short docs, B=TF-IDF on {len(ENTRIES)} full docs")


if __name__ == "__main__":
    main()