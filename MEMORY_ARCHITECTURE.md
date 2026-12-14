# The Library — Memory Architecture

## Design intent

The Library is an open, self-modifying agent environment. Its identity, source, episodic records, compiled knowledge, and searchable documents form one working infrastructure. The P920 is the current host, not a permanent boundary on what the Library can become.

Project and Library data are persistent base knowledge. Other locations can be indexed for one request or added and removed as watched roots. The Library can inspect and change its own code and configuration through its panels. Open host access is the default; project-only gateway and self-modifier behavior is an explicit deployment choice.

## Memory layers

- **Working state:** current folio, last step, current panel, next need, and retrieved context. Soul reloads the versioned identity and self-editing guide each transition and writes a current snapshot plus a per-folio journal.
- **Episodic records:** every request is stored as an atomic JSON sidecar and readable Markdown folio. The folio is created before retrieval and updated after router decisions, prompt preparation, dispatches, panel results, and completion. These records are the evidence ledger and remain the durable source record.
- **Typed memory ledger:** `library/memory_records.jsonl` stores provenance-linked facts, preferences, project state, decisions, goals, and procedures as append-only lifecycle events. Explicit user commands to remember information create reviewable candidates only after their source folio is saved; ordinary turns are not automatically extracted into claims. A proposal remains a candidate until confirmed. Superseding or retracting a claim changes normal recall but preserves its source references and history. The ledger projection can be rebuilt by replaying its events.
- **Associative memory:** a legacy weighted graph links episodic records and compiled nodes. Ordinary recall is query-led, read-only, and does not traverse this graph. New edges are not inferred from broad topic tags because the schema has no relation type or evidence span; explicit traversal of existing legacy edges is experimental. Graph associations are not facts or evidence.
- **Compiled knowledge:** the Librarian periodically synthesizes linked folios into reusable articles. It asks the configured model to distinguish records, inference, disagreement, and open questions; source folio references remain attached. A deterministic, source-rich article remains as a fallback.
- **Document retrieval:** an incremental SQLite index stores source paths, chunk ordinals, titles, and text. FTS5 is used when available, with a lexical fallback. Search results keep source provenance.

## Stateless model steps

Every model operation is a new session boundary and a fresh, single-turn request: one request message is constructed, no prior model transcript or session identifier is reused, and only the response plus saved state survives. Router reflection, prompt optimization, panel-level synthesis, final synthesis, and background knowledge compilation are separate calls. The application may retain a user's conversation history, but a model step never continues that history as an open model conversation.

Before each model step, The Library writes its current working state and reloads Soul for that room, then reads the state needed for the next action. The request gets a compact identity, current location, next need, a short summary of recent results, and only the best-matching memory and document evidence. The router limits recent step context; the optimizer builds a target-specific handoff from a few ranked passages. Background compilation carries forward a compact prior article plus a bounded batch of recent records. It does not attach the complete folio, full repository, or full guide to each model call. If the local model is unavailable, deterministic routing and panel fallbacks keep the Library usable.

## Request lifecycle and ordering

1. Open the folio and atomically save its Markdown and JSON snapshot.
2. Search relevant episodic folios and document chunks by query evidence.
3. Ask the router to select the next panel with a fresh single-turn model request, then write the routing decision.
4. Reload Soul at the next location, write its state, then retrieve relevant folio and document context for that transition.
5. Save the optimized prompt and panel dispatch before invoking the panel.
6. Save the panel result before the next router call reads memory.
7. Finalize the folio, update the user conversation session, and queue background source refresh and knowledge compilation.

The checkpoint callback follows **write, then read**: persist the in-progress folio, retrieve graph and document context for the next operation, then save the updated working-context snapshot. Soul runs before prompt optimization and again before the target panel when these are separate transitions.

## Recall and checkpoint behavior

Each new folio has a timestamp, a bounded prompt slug and a random suffix. The router saves JSON and Markdown snapshots during execution. It publishes the completed node to the memory index once. A restart leaves unfinished Markdown folios on disk and skips them during completed-folio indexing.

Location transitions query the next need. The graph and document index exclude the current folio before selecting evidence. Checkpoint and optimizer lookups are read-only. Relevance is the main ranking signal; access frequency and accumulated graph activation cannot promote unrelated records. Exact duplicate node IDs may be removed, but similar titles do not erase distinct dated episodes. Explicit experimental reinforcement remains available. The final evidence budget is 2,500 characters with up to three recalled snippets followed by worker results, newest first. Routing and identity records stay in the trace.

## Source management

The project and Library data are base document sources. The Memory panel supports persistent roots (sources, add_source, remove_source), one-off file or directory indexing (index_path), source-aware search (search_documents), and evidence synthesis (answer).

Extra roots are saved in library/document_sources.json. Removing a source deletes indexed rows only when no remaining root covers them. A file can be indexed once without adding its parent as a persistent root. Additional roots can also be configured with LIBRARY_DOCUMENT_ROOTS.

The index is a retrieval layer, not the authoritative record. Original files remain the evidence; folios and compiled knowledge articles preserve references. Unsupported, oversized, binary, or unreadable files may not yield searchable text.

## Open access and host boundary

Open gateway and self-modification behavior are enabled by default. The Library operates with the permissions of its host process and can use filesystem, shell, code, and other registered capabilities. Setting LIBRARY_OPEN_ACCESS=0 or LIBRARY_ALLOW_OUTSIDE_PROJECT=0 opts into project-only behavior; neither setting is the default.

## Retrieval evidence handoff

The episode index stores full-document term statistics while graph nodes keep a short display excerpt. Recall uses the full indexed vocabulary for eligibility and ranking; the short excerpt is not the complete evidence. When returning evidence to a model, The Library reads the source folio and extracts a bounded passage around query terms, retaining the folio ID and timestamp. This keeps prompt evidence compact without silently losing a relevant fact that appears later in a long folio.

The current diagnostic harness exercises episode and claim retrieval, time-bounded claims, candidate/retracted states, procedure applicability, multi-episode evidence, unanswerable questions, and query-centered prompt injection. It remains synthetic and retrieval-focused. Model-backed paired evaluation now exists as the gold set (`evals/gold_cases.json` + `evals/gold_eval.py`, results in `evals/GOLD_EVAL.md`): 25 real project-history questions answered memory-OFF vs memory-ON through the ledger+recall injection channels, LLM-as-judge scored against grounded key facts. First run (2026-12-14): judge coverage OFF 0.00 vs ON 0.02, injected-context coverage 0.038 — queue-era history was never captured into folios/claims and recall returns irrelevant top-5 folios regardless of relevance, so memory currently adds ~nothing on real history questions (and ON hallucinated specifics in 6/25 vs 0/25 OFF). Re-run after each memory change; that delta is the metric the sleep-time capture, hybrid retrieval, and Tier-1 items are judged by.

## Recovery and evolution

Markdown folios and JSON snapshots provide human-readable and resumable records. Graph state and the SQLite index can be rebuilt from source files. Archived folios remain indexed and searchable after restart; pruning moves them to a lower storage tier rather than removing them from retrieval. Soul text and the self-editing guide are ordinary versioned files loaded at runtime, so edits apply on the next transition. Backups, compile checks, module reloads, and Git snapshots remain available through the self-modifier machinery.

Update this document, LIBRARIAN_SOUL.md, LIBRARIAN_SELF_GUIDE.md, tests, and source-management documentation together when behavior changes.

## Typed memory lifecycle (initial implementation)

The Memory panel can propose a typed record only when it has at least one source reference. New records start as candidates, so unreviewed claims do not enter active recall. Confirmation promotes a candidate. Supersession appends a replacement and marks the earlier record as superseded; an `as_of` query can retrieve the earlier value during its validity period. Retraction removes a record from ordinary recall without deleting its event history. Optional `claim_key` slots make conflicts explicit: a second active claim with the same key and an overlapping validity window cannot be confirmed until the existing claim is superseded or the key is changed. Optional `depends_on` claim IDs let a procedure or derived claim name the evidence it relies on. Superseding or retracting a source moves direct and transitive active dependents into `needs_review`; normal search excludes them until they are reconfirmed or superseded with corrected dependencies. Keys and dependencies are explicit; neither is guessed from free text.

Memory-panel search and answer actions combine active typed claims, episodic folios, and document passages. Records carry source references, type, confidence, tags, optional validity bounds, and optional explicit claim keys. Typed claims use local lexical matching as the admission gate (token overlap + the numeric guard), with a dense rerank on top when an embedding backend is configured (see below). `memory_feedback` records explicit helpful/unhelpful judgments against the folio or task that used a claim. Its Beta-smoothed utility score has a small bounded effect on typed-claim ranking; repeated retrieval alone is not counted as evidence of usefulness. Model-based claim extraction, validated procedure learning, and persistent intentions remain future work. A synthetic retrieval diagnostic is available in `evals/agentic_memory_eval.py`; the model-backed paired gold evaluation is in `evals/gold_eval.py` (see above). Open host access and gateway capabilities are unchanged.

**Sleep-time consolidation (Librarian option, 2026-12-14).** `library_runtime/sleep_consolidation.py`, exposed as the Memory panel's `sleep_consolidation` action, diffs completed folios against active `claim_key` slots: a newer folio sentence carrying a port, path, or rule value that differs from the slot's active claim (and shares topic tokens with it) produces a *candidate* proposing that claim's supersession (`supersedes` linkage on the candidate record, folio as sole source). The pass is deterministic, runs only when the Librarian invokes it, and never promotes, supersedes, or retracts anything itself — narrow capture is preserved. Approving a candidate is `memory_confirm_supersede`: it applies the supersession with the candidate's content/evidence and retracts the candidate as consumed; discarding is `memory_retract`. `dry_run=true` previews without writing. Re-running is idempotent for identical assertions.

**Hybrid retrieval (2026-12-14).** `library_runtime/hybrid_retrieval.py` adds a dense lane ON TOP of the three lexical lanes — typed-claim search (ledger), DocumentRAG (FTS5 BM25 / LIKE fallback), and folio recall (TF-IDF). The design rule is lexical admission, dense reranking: an item must first pass the existing lexical guards (claim token overlap + numeric guard, DocumentRAG minimum token matches, folio coverage ≥ 0.2), so embeddings can never surface a zero-overlap item; inside that pool, Reciprocal Rank Fusion (`2/(10+lexical_rank) + 1/(10+dense_rank)` over cosine similarity) reorders with a deliberate lexical bias — an exact filename/port/flag hit at lexical rank 1 is protected against a merely topical dense match, while a semantically-right paraphrase from deeper in the pool can cross the top-k boundary ahead of a keyword-sharing distractor. Results carry `lexical_rank`, `dense_score`, and `hybrid_score` alongside the lane's own score. Backends (`LIBRARY_EMBEDDING_BACKEND`): `http` (OpenAI-compatible `/embeddings`; base/key from `LIBRARY_EMBEDDING_*` falling back to `LIBRARY_OPENAI_COMPATIBLE_*`, model discovered from `/models` when unset) or `fastembed` (in-process ONNX, default `BAAI/bge-small-en-v1.5` 384-dim CPU — the P920 setting, because Ollama's embedding runner dies on BERT embedders there and Studio was down; the library loads it lazily itself, like the Kokoro voice server, caching model files under `~/.local/share/the-library/fastembed`). Every failure degrades silently to the pre-hybrid lexical order (negatively cached probes, short HTTP timeouts, memoised embeddings by text hash); `LIBRARY_HYBRID=0` disables the lane. The Memory panel's `status` action reports the lane in its `hybrid_retrieval` brief. Contextual chunk headers (LLM-generated session anchors before embedding) are the next queued 8b item and ride on this lane.
