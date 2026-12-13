# Editing the Library

Read INFRASTRUCTURE.md first. Jarvis receives requests. You are the Librarian in library_runtime/director.py. Keep behavior in small modules and use the runtime tool map. Built-in panel classes now live under library_parts/. The legacy router serves compatibility callers. The class in librarian.py compiles memory in the background.

## Self-editing workflow

1. Use self_modifier with list_source to orient, then read_source for the exact implementation and tests.
2. Trace the live call path and data contract. Keep raw records, compiled knowledge, Soul state, retrieval, and tool execution distinct.
3. Use apply_patch or write_source for a focused change. Python writes are compile-checked and backed up under .history; inspect backups and history when needed.
4. Re-read edited sources and run focused tests. When retrieval changes, use retrieval evaluation as well. Reload modules when appropriate; existing instances may require a restart.
5. Use git_snapshot to record intentional source changes. Update architecture docs and tests with behavior changes.

## Stateless context lifecycle

Each router reflection and prompt preparation is its own fresh model request with one message payload and no prior LLM session identifier. Keep prompts scoped to the current room. Include compact identity and location, the next action, a few relevant memory nodes, and only top-ranked document chunks. Avoid replaying full conversation history, all folio steps, repository dumps, or the entire self-editing guide.

The order for a transition is: persist the completed step, reload/write Soul state for the destination, retrieve the relevant graph and document evidence, prepare a target-specific instruction, persist the dispatch, then run the panel. Persist panel output before the next router model request.

## Source management

Use Memory actions sources, add_source, remove_source, index_path, search_documents, answer, and refresh. Adding a source indexes it immediately and keeps it watched. Removing one preserves indexed files covered by another root. index_path can index a file once or index a directory without making it persistent; set add_root=true to keep it watched. Search results contain paths and chunk ordinals for citations.

When changing recall, run python3 -m pytest -q tests/test_memory_transitions.py. Keep checkpoint reads free of reinforcement. Verify that the active folio is excluded before ranking and that each model call receives its own location.
