# The Library

This repository contains the whole project with one shared front desk (`desk/hub.html`) and unified Concierge + Librarian API contract (`/api/concierge/*`, `/api/memory/adventure`, `/api/network/info`). Start with the [infrastructure map](INFRASTRUCTURE.md) or [model guide](MODEL_GUIDE.md).

| Component | Entry point |
|---|---|
| Shared Desk UI | [Front Desk](desk/hub.html) (served at `/` and `/hub` by both `gui.py` and `server.ts`) |
| Desktop and host (Python) | [Launcher](run_library.sh) and [service](deploy/the-library.service) |
| Web preview (Node.js) | [Server](server.ts) (`npm run dev`) |
| Concierge and the Librarian | [Runtime](library_runtime/) and [panels](library_parts/) |
| Memory | [Architecture](MEMORY_ARCHITECTURE.md) and [evaluations](evals/) |
| Android and private room | [Mesh setup](mesh/README.md) and [app](mesh/app/) |
| Peer agents | [Bridge guide](mesh/public/assets/aistudio/README_2dab3089.md) |

Use main for all components. Run Python checks from the repository root. Run Android and Firestore commands inside mesh. Installed services and local data stay on their respective machines.

The Concierge handles quick conversation, speech and progress. The Librarian directs real work, reviews evidence, retries or cross-checks results, and files the outcome. An idle worker draws new work from memory, research and retrieval experiments.

Read [the infrastructure map](INFRASTRUCTURE.md) before editing. Start the desktop with ./run_library.sh. The main entry for a new deployment is gui:app. Use one Uvicorn worker. For a portable setup install fastapi, uvicorn, websockets and optionally vosk. Desktop speech also requires a local Vosk model; report playback uses the made Kokoro voice via audio.cpp (Piper Ryan fallback if unavailable). Choose a provider using LIBRARY_OPENAI_COMPATIBLE_BASE_URL and LIBRARY_LIBRARIAN_MODEL. The Concierge uses Gemini 4 Live through websockets >= 14 with the GEMINI_API_KEY of a Google free-tier project. Set LIBRARY_PROVIDER_ENV to your private provider file. Keep credentials in a local service environment outside the source tree.

The CLI and underlying compatibility router remain available for existing integrations. The Concierge desktop uses the reviewed workflow.

## 🎛️ Built-in Core Functional Panels

| Panel | Identifier | Capabilities | Description |
| :--- | :--- | :--- | :--- |
| **Prompt Optimizer** | `prompt_optimizer` | `prompt_optimization`, `context_distillation` | Isolates target queries and strips noisy conversational preambles. |
| **Search Panel** | `search_panel` | `web_search`, `crypto_price`, `live_data` | Fetches live market quotes and web facts via secure gateway. |
| **Memory & Document Library** | `memory` | `memory_recall`, `memory_evolve`, `document_search`, `document_sources` | Recalls folios and source-linked typed memories; proposes, confirms, supersedes, retracts, and learns from explicit task-linked feedback. |
| **Soul and Working Context** | `soul` | `identity_load`, `working_state` | Reloads identity and self-editing guidance and records location and next need. |
| **Code Runner** | `code_runner` | `code_execute`, `computation` | Executes Python through the open gateway. |
| **Workspace File System** | `file_manager` | `file_read`, `file_write`, `file_list` | Reads and modifies files through the open gateway. |
| **Web Deep Reader** | `web_reader` | `web_fetch_page`, `article_extraction` | Fetches full web pages, strips HTML, and extracts clean article text. |
| **Model Selection** | `model_selector` | `model_discovery`, `weight_verification` | Inspects and validates local Ollama and GGUF model weights. |

---

## ⚡ Quick Start

### Start the desktop

Use Python 3.12 on the host. Configure [model providers](MODEL_GUIDE.md) before using Jarvis. Keep settings and credentials off GitHub.

```bash
git clone https://github.com/example/The-Library.git
cd The-Library
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
./run_library.sh
```

For an existing deployment, update main in place to keep the machine's memory and settings. The [room guide](mesh/README.md) covers the phone and peer agents. The desktop needs local speech assets for microphone input and report playback.

### Use the compatibility CLI

```bash
python3 main.py --interactive
```
Commands in the REPL:
- `/panels`: List currently registered panels.
- `/entries`: List persisted markdown folios.
- `/help`: Show command help.
- `/quit`: Exit.

### Run the offline test suite
```bash
python3 -m pip install -r requirements-dev.txt
python3 -m pytest tests/ -q
(cd mesh/public/assets/aistudio && python3 -m unittest discover -s .)
```
Validates:
- Fresh single-message model calls through routing, optimization, memory and final synthesis with simulated responses
- Human-readable Markdown step verification
- Query-led episodic recall over source folios; legacy graph traversal is opt-in and experimental
- Dynamic runtime panel addition and modification

---

## 🌌 Access Model & Configuration

The Library is intentionally open. It can inspect and modify its own source, use the filesystem and shell through its panels, and access capabilities available to its host process. Normal operating-system permissions still determine what the account running The Library can reach.

The gateway and self-modifier are open by default. Project-only behavior is an explicit opt-in:

    # Open host access is the default
    python3 main.py

    # Optional project-only gateway and self-modifier behavior
    LIBRARY_OPEN_ACCESS=0 LIBRARY_ALLOW_OUTSIDE_PROJECT=0 python3 main.py

The GUI binds to 127.0.0.1:8765 by default. Use the private room to reach Jarvis remotely.

Python and shell commands run with the host user's privileges. Their gateway switches inherit the current open access mode unless explicitly set. Open access can be switched off and back on at runtime. These controls do not isolate self-modifying code. Keep the unauthenticated GUI private.

### Memory and document sources

Every request opens and saves its JSON and Markdown folio before retrieval. Router decisions, Soul transitions, prompt preparation, dispatches, and panel results are checkpointed. Each transition uses the current folio state and retrieves evidence for its next task. The graph receives the completed folio once. Background maintenance refreshes changed files and compiles linked knowledge articles.

Project and Library data are persistent base sources. The Memory panel manages additional roots or one-off indexing:

- sources: list configured roots.
- add_source: add and immediately index a persistent directory.
- remove_source: stop tracking a non-base root and remove indexed content not covered by another active root.
- index_path: index a file or directory; set add_root=true to keep a directory watched.
- search_documents: search indexed documents with source paths and chunk references.
- answer: synthesize a response from episodic memory, typed memories, and document evidence with citations.
- memory_propose: create a candidate fact, preference, project state, decision, goal, or procedure. It must link to at least one source reference and stays out of normal recall until confirmed. An optional explicit `claim_key` groups claims that describe the same state slot. Procedures and derived claims can include `depends_on` claim IDs; when a source changes or is retracted, dependent claims move to `needs_review` and leave ordinary recall until a human or agent reconfirms or replaces them.
- memory_confirm: promote a candidate or restore a `needs_review` claim after its dependencies are active.
- memory_supersede: replace an active or `needs_review` claim while preserving its prior value and evidence for historical queries.
- memory_confirm_supersede: approve a supersession *candidate* (see sleep_consolidation): applies its proposed replacement to the named target claim and consumes the candidate. The Librarian's explicit step — nothing auto-promotes.
- sleep_consolidation: the sleep-time pass the Librarian can run on demand (`dry_run=true` previews). Diffs completed folios against active `claim_key` slots; where a newer folio establishes a different port, path, or rule value than the slot carries, it files a source-linked supersession *candidate* for that claim. Candidates only — the target stays active until `memory_confirm_supersede` or `memory_retract` resolves them.
- memory_retract: remove a claim from normal recall while retaining its event history.
- memory_list / memory_search: inspect the typed ledger, including candidates when requested.
- memory_feedback: record an explicit helpful/unhelpful judgment linked to the task or folio that used the memory. Its smoothed utility score has only a small bounded effect on ranking.
- Hybrid retrieval (`LIBRARY_EMBEDDING_BACKEND=http|fastembed`, `LIBRARY_HYBRID=0` disables): dense embeddings rerank — never replace — the lexical candidate pool in typed-claim search, document search, and folio recall (lexical-weighted Reciprocal Rank Fusion; exact filenames/ports/flags stay protected at lexical rank 1). Results carry `dense_score`/`hybrid_score`. Any embedding failure degrades to plain lexical order. See MEMORY_ARCHITECTURE.md.
- Contextual headers (`LIBRARY_CONTEXTUAL_HEADERS=0` disables): a 1–2 sentence session anchor (LLM-generated via the Memory panel's `contextual_headers` pre-fill action, cached in `library/contextual_headers.json`; deterministic metadata anchor as fallback) is prepended to claim/chunk/folio text *before embedding only* — sources are never mutated. Hits carry `contextual_header`/`contextual_header_origin`.
- Tier-1 core block (`LIBRARY_TIER1=0` disables; `LIBRARY_TIER1_MAX_TOKENS` lowers the cap, clamped to 800): a structured <800-token always-in-context block with slot-addressable state — identity, working location/phase, next need, last step, and one slot per active currently-valid `claim_key` (latest update wins). Only confirmed slotted claims enter it; candidates/unslotted claims stay in the recall lane. Overflow slots are reported under `omitted_slots`, never dropped silently. The Soul panel refreshes `library/core_block.json` in place at every transition (and the Memory panel on confirm/supersede/retract and its `core_block` action); `Notebook.enter` uses the block text in place of the truncated soul slice. Building it never calls a model and any failure degrades to the pre-Tier-1 prompt shape.

Typed memory events are stored in library/memory_records.jsonl when records are created. Episodic folios remain the source record; typed memories are curated, provenance-linked views. A narrow capture path recognizes explicit commands such as “remember that …”, “remember this: …”, and “save this to memory: …” after the folio is persisted, then creates a source-linked candidate. Exact active/candidate duplicates are reused. The candidate is never promoted automatically; confirm it in the Memory panel before normal recall can use it. This intentionally avoids model-inferred personal facts and captures no ordinary statement without an explicit memory command. Operations append lifecycle events rather than deleting earlier claims. Active claims are included by MemoryPanel search and answer; candidate memories require explicit inclusion. Superseded claims can be searched with an as_of time through the ledger API. Claims sharing an explicit claim_key and overlapping validity windows cannot both be confirmed; update a slot by superseding its active claim. Explicit outcome feedback is retained with provenance; retrieval frequency alone does not count as evidence that a memory was useful. The task-level retrieval diagnostic is synthetic and does not measure model answer accuracy or task utility; see MEMORY_RESEARCH.md.

Additional roots are saved in library/document_sources.json. SQLite FTS5 is used when available, with a lexical fallback otherwise. Search results keep path and chunk provenance.

### Environment variables

| Variable | Default | Purpose |
| :--- | :--- | :--- |
| LIBRARY_HOME | Repository directory | Select persistent home and runtime data location. |
| LIBRARY_GUI_HOST | 127.0.0.1 | GUI bind address. |
| LIBRARY_OPEN_ACCESS | 0 | Project-only gateway behavior by default; hosts opt in to open access with 1. |
| LIBRARY_ALLOW_OUTSIDE_PROJECT | 1 | Set to 0 to opt into project-only self-modification. |
| LIBRARY_ALLOW_CODE_EXECUTION | Inherit open access | Set to 0 to disable gateway Python execution or 1 to enable it. |
| LIBRARY_ALLOW_TERMINAL_EXECUTION | Inherit open access | Set to 0 to disable gateway shell execution or 1 to enable it. |
| LIBRARY_DOCUMENT_ROOTS | empty | Path-separated additional persistent document roots. |
| LIBRARY_RAG_MAX_FILE_BYTES | 8 MiB | Maximum source file size indexed by document RAG. |
| LIBRARY_OPENAI_COMPATIBLE_BASE_URL | unset | Opt in to an OpenAI-compatible API base such as `http://localhost:18435/v1`; unset keeps Ollama as the completion provider. |
| LIBRARY_OPENAI_COMPATIBLE_API_KEY | unset | Optional bearer credential for the configured provider; keep it in the process environment or secret manager, never in Git. |
| LIBRARY_OPENAI_COMPATIBLE_MODEL | unset | Optional explicit model ID; otherwise configured role IDs are matched against `/models`, then the first discovered model is used. |

The Soul panel reloads the Library identity and self-editing guide at every transition, while each model call receives only a compact location/task state and a few ranked evidence passages. The full codebase and guide are searchable without being dumped into every prompt.
---

## 📊 Offline Memory Diagnostics

These diagnostics make retrieval behavior visible without calling a model. They are small engineering checks, not general memory benchmarks.

```bash
# Task-level evidence, temporal-state, quarantine, abstention, and injection checks
python3 evals/agentic_memory_eval.py --top-k 5

# Paired stale-decision retrieval diagnostic
python3 decision_eval.py --top-k 5
```

The task-level report separates episode-source recall from typed-claim recall, stale-source exposure, candidate quarantine, and whether a query-specific evidence span reaches the prompt budget. It uses synthetic fixtures and does not measure model reasoning or task success.

```bash
# Title lookup diagnostic over saved folios
python3 retrieval_eval.py --limit 20 --top-k 5

# Paired current-vs-archived command retrieval
python3 decision_eval.py --top-k 1
python3 decision_eval.py --top-k 4
```

`retrieval_eval.py` measures title lookup only; it does not score answer correctness. `decision_eval.py` uses four synthetic counterfactual pairs and reports source rank, fact recovery, archived-command exposure, and an exact-command replay proxy. The proxy is not an LLM reasoning, command execution, or task-success score.

Observed with the current code: for 8 variants, the current source ranked first in all cases at both top-k 1 and top-k 4. At top-k 4, the older source ranked second in all 8 cases; the replay proxy therefore flags every wider context as ambiguous. This is a useful stale-evidence signal, not evidence that a model would choose the old command. The fixture is deliberately small and cannot support broad performance claims; the model gateway must be connected before model decision quality can be measured.

---

## 🤖 Model Endpoints

The `ToolGateway` defaults to Ollama `/api/chat` at `http://localhost:11434`. Set `LIBRARY_OPENAI_COMPATIBLE_BASE_URL` to opt into an OpenAI-compatible `/v1` provider; optional bearer credentials stay outside the repository. Model discovery and the GUI selector follow the configured provider. Set `LIBRARY_OPENAI_COMPATIBLE_MODEL` to pin one model across roles, or map provider model IDs in `config/models.json` ("roles" and "panels" sections). The gateway will not silently substitute a different model when an explicit panel model ID is invalid.

| Endpoint | Port | Notes |
| :--- | :--- | :--- |
| Ollama | 11434 | Default `ToolGateway` completion provider; remains available when the optional provider is unset |
| llama.cpp server | 18435 | Host-specific OpenAI-compatible `/v1` example; opt in with `LIBRARY_OPENAI_COMPATIBLE_BASE_URL` |

Keep any API key outside the repository (environment variable or secret manager). The adapter does not reuse credentials from a separately running model service; configure the URL, optional key, and model in The Library process environment.

---

## 🧩 Adding and Modifying Panels at Runtime

Panels can be registered and configured dynamically from within the agent program:

```python
from main import TheLibrary
from panels import CustomPanel

lib = TheLibrary()

# 1. Define custom panel handler
def sentiment_analyzer(input_data, context=None):
    text = input_data.get("text", "")
    return {
        "origin": "sentiment_panel",
        "status": "success",
        "data": {"sentiment": "bullish", "confidence": 0.95},
        "functioning": f"Analyzed sentiment of {len(text)} characters."
    }

# 2. Register panel dynamically
panel = CustomPanel(
    panel_id="crypto_sentiment",
    name="Crypto Sentiment Analyzer",
    description="Analyzes market sentiment from headlines and social data.",
    capabilities=["sentiment_analysis"],
    handler=sentiment_analyzer
)
lib.add_panel(panel)

# 3. Modify panel at runtime
lib.modify_panel("crypto_sentiment", description="Updated description for high-frequency sentiment.")
```

---

## 📄 Structure of a Generated Library Folio

Each interaction creates an open Markdown document (e.g. `library/entries/entry_20261102_152228_hey_there_im_researching.md`):

1. **Folio Metadata Table**: Entry ID, Created At, Status, Session, Tags, and Linked Folios.
2. **Initial Inquiry & Entry Objective**: The raw user prompt and agent goal.
3. **Recalled Memory & Context Trails**: Prior folios retrieved by query; optional legacy graph exploration is labeled experimental.
4. **Execution Narrative: Step-by-Step Functioning**:
   - Every bounce and panel call with timestamps.
   - **How it Functioned**: Detailed explanation of the logic and transformations.
   - Structured JSON input and output.
5. **Final Synthesis & Resolution**: The completed resolution.
6. **Network & Graph Linkages**: Clickable links connecting this folio to related memory nodes.

---

## License

MIT License — see [LICENSE](LICENSE) for the full text.
