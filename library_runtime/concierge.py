"""Concierge answers directly unless the user explicitly assigns Librarian work."""
import json
import os
import re
import threading
import time
from collections import defaultdict, deque
from pathlib import Path
from .google_live import chat
from .settings import local_reply_timeout_s

HANDOFF = re.compile(
    r"^(?:(?:can|could|would|will) you\s+)?(?:please\s+)?"
    r"(?:(?:ask|tell|get) (?:the )?librarian to|"
    r"(?:send|give|assign|hand) (?:this|it|the task) to (?:the )?librarian)"
    r"(?:\s+|[:,]\s*)", re.I)
DEFLECTION = re.compile(
    r"^(?:sorry[, ]+)?(?:the )?librarian (?:(?:isn['’]t|is not) "
    r"(?:currently )?available|is (?:currently )?(?:unavailable|offline|away))\b|"
    r"^(?:sorry[, ]+)?(?:i['’]ll|i will|let me) "
    r"(?:ask|tell|notify|inform|forward(?: .{1,60} to)|pass(?: .{1,60} to)) "
    r"(?:the )?librarian\b", re.I)


def request_mode(text, force):
    mode, _, rest = text.partition(" ")
    if mode.lower() == "/chat":
        return False, rest.strip(), True
    if mode.lower() == "/work":
        return True, rest.strip(), False
    match = HANDOFF.match(text)
    if match and text[match.end():].strip():
        return True, text[match.end():].strip(), False
    return force is True, text, False


def direct_reply(prompt, emit):
    # Do not play a model's old routing response before checking its transcript.
    for suffix in ("", "\nAnswer directly as the Concierge. No handoff has been requested."):
        audio = []
        answer = chat(prompt + suffix, audio.append if emit else None).strip()
        if answer and answer.upper().strip(" .!") != "WORK" and not DEFLECTION.search(answer):
            if emit:
                for packet in audio:
                    emit(packet)
            return answer
    return "I couldn't generate a direct reply. I haven't sent anything to the Librarian."


def local_reply(desk, system, prompt, num_predict=500):
    """Answer from the Library's own local model (local model studio lane).

    This is the never-dead fallback: Jarvis and the Librarian must answer
    even when the Google Live lane is unreachable. Returns '' on any
    failure so callers can surface an honest error instead of silence.
    """
    lib = getattr(desk, "lib", None)
    if lib is None:
        return ""
    try:
        gateway = getattr(lib, "gateway", None)
        execute = getattr(gateway, "execute", None) if gateway is not None else None
        params = {
            "prompt": system + "\n\n" + prompt,
            "num_predict": num_predict, "temperature": 0.4,
            # The never-dies fallback lane must fail fast and degrade honestly
            # when Studio's /v1 stalls (observed 2026-12-17: Studio held
            # requests 300s+ and answered 499 while its own agent session
            # monopolised the single llama slot; llama-server itself healthy).
            "timeout_s": local_reply_timeout_s(), "attempts": 1,
        }
        if execute is not None:
            result = execute("library_core", "ai_completion", params)
        else:
            fn = getattr(lib, "_do_ai_completion", None) or getattr(gateway, "_do_ai_completion", None)
            if not fn:
                return ""
            result = fn(params)
    except Exception:
        return ""
    if isinstance(result, dict) and result.get("response"):
        return str(result["response"]).strip()
    return ""


# --------------------------------------------------------------------------
# Native function calling (Operator, 2026-12-19): the old text TOOL protocol made
# the model *write* its tool calls as markup and hope the parser caught them —
# fragile, and it leaked raw calls into the chat. Studio's :8888 (llama.cpp
# --jinja) returns structured tool_calls, so the Librarian now uses real
# OpenAI-style function calling: schemas below, the model emits tool_calls,
# the Library executes each and feeds observations back as tool messages.
# --------------------------------------------------------------------------

TOOL_SCHEMAS = [
    {"type": "function", "function": {
        "name": "library_search",
        "description": "Search the Library's shelves and memory for a topic.",
        "parameters": {"type": "object", "properties": {
            "q": {"type": "string", "description": "what to search for"}},
            "required": ["q"]}}},
    {"type": "function", "function": {
        "name": "recent_work",
        "description": "List the most recent folios and letters the Library has produced.",
        "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {
        "name": "studio_sessions",
        "description": "Pull local model studio's session memory: stored learned memories and recent chat sessions (titles, timestamps, message counts). Use this for anything about prior Studio sessions or memory.",
        "parameters": {"type": "object", "properties": {
            "q": {"type": "string", "description": "optional filter; empty = everything"},
            "limit": {"type": "integer", "description": "max sessions to list (default 8)"}}}}},
    {"type": "function", "function": {
        "name": "find_files",
        "description": "Find files under the library root or home by name.",
        "parameters": {"type": "object", "properties": {
            "q": {"type": "string", "description": "name or pattern to find"}},
            "required": ["q"]}}},
    {"type": "function", "function": {
        "name": "fetch_from_box",
        "description": "Fetch a file or folder from one of Operator's other machines (see the boxes in your prompt, e.g. home) into the Library so you can read it. Use this when he says something lives on another machine — do not deny it exists first. For big folders, pass include (e.g. '*.md' or '*.md,*.txt') to pull just the documents first.",
        "parameters": {"type": "object", "properties": {
            "box": {"type": "string", "description": "which machine, e.g. home"},
            "path": {"type": "string", "description": "absolute path on that machine, e.g. C:/Users/user/Desktop/Greek History"},
            "include": {"type": "string", "description": "optional comma-separated globs, e.g. '*.md,*.txt'; matches file names or any path component (e.g. 'Stories')"},
            "sub": {"type": "string", "description": "optional: store under library/annex/<box>/<sub> instead of the folder's own name"}},
            "required": ["box", "path"]}}},
    {"type": "function", "function": {
        "name": "list_dir",
        "description": "List the contents of a directory (library root or home).",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string", "description": "directory path"}},
            "required": ["path"]}}},
    {"type": "function", "function": {
        "name": "read_file",
        "description": "Read a file (library root or home).",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string", "description": "file path"}},
            "required": ["path"]}}},
    {"type": "function", "function": {
        "name": "shell",
        "description": "Run a shell command anywhere on this computer via the Terminal panel and return its output.",
        "parameters": {"type": "object", "properties": {
            "command": {"type": "string", "description": "the command to run"},
            "cwd": {"type": "string", "description": "optional working directory (any path)"},
            "timeout": {"type": "integer", "description": "optional timeout seconds (1-600, default 30)"}},
            "required": ["command"]}}},
    {"type": "function", "function": {
        "name": "web_search",
        "description": "Search the live internet and return result snippets. Use for anything not in the Library: news, facts, prices, documentation.",
        "parameters": {"type": "object", "properties": {
            "query": {"type": "string", "description": "what to look up"}},
            "required": ["query"]}}},
    {"type": "function", "function": {
        "name": "web_fetch_page",
        "description": "Fetch a web page (or a local service URL) and return its readable text.",
        "parameters": {"type": "object", "properties": {
            "url": {"type": "string", "description": "page URL"},
            "length": {"type": "integer", "description": "max characters of text to return (default 8000)"}},
            "required": ["url"]}}},
    {"type": "function", "function": {
        "name": "panel_status",
        "description": "List the Library's panels and their ids.",
        "parameters": {"type": "object", "properties": {}}}},
]


def _local_chat(desk, system, messages, tools=None, num_predict=1200):
    """One completion with native function calling. Returns (text, tool_calls).

    tool_calls is a list of {name, args} dicts when the model asked for a tool,
    else []. text is the model's plain content (may be empty when it chose a
    tool). Never raises — returns ("", []) on any failure.
    """
    lib = getattr(desk, "lib", None)
    if lib is None:
        return "", []
    try:
        gateway = getattr(lib, "gateway", None)
        execute = getattr(gateway, "execute", None) if gateway is not None else None
        params = {
            "messages": [{"role": "system", "content": system}] + list(messages),
            "num_predict": num_predict, "temperature": 0.4,
            # Repression against verbatim loops: without penalties a small
            # model in a repeated-answer context locks onto one paragraph and
            # copies it to everything (observed 2026-12-19: the same answer to
            # "lol" fifteen turns running). Mild values keep tool JSON intact.
            "frequency_penalty": 0.5, "presence_penalty": 0.3,
            "timeout_s": local_reply_timeout_s(), "attempts": 1,
        }
        if tools:
            params["tools"] = tools
        if execute is not None:
            result = execute("library_core", "ai_completion", params)
        else:
            fn = getattr(lib, "_do_ai_completion", None) or getattr(gateway, "_do_ai_completion", None)
            if not fn:
                return "", []
            result = fn(params)
    except Exception:
        return "", []
    if not isinstance(result, dict):
        return "", []
    text = str(result.get("response") or "").strip()
    calls = []
    for tc in (result.get("tool_calls") or []):
        try:
            fn = tc.get("function") or {}
            name = str(fn.get("name") or "").strip()
            raw = fn.get("arguments") or "{}"
            args = json.loads(raw) if isinstance(raw, str) else (raw if isinstance(raw, dict) else {})
            if name:
                calls.append({"name": name, "args": args, "id": tc.get("id")})
        except Exception:
            continue
    return text, calls


# --------------------------------------------------------------------------
# The Librarian's hands (Operator, 2026-12-17: in office chat it could not find
# the Library's work, files, or local_studio history — its lane was a single
# fire-and-forget completion, so the tool markup it emitted went nowhere and
# its prompt carried zero library context). It now runs a real tool loop:
# the model asks for a tool with a TOOL: line, the Library executes it
# (shelf + memory search, recent work, guarded file access, the terminal
# panel, panel status), and the observation returns into the conversation.
# Deterministic, panel-backed, and honest: the trace records what ran.
# --------------------------------------------------------------------------

# Operator's design law (2026-12-19, reaffirmed 2026-12-20): thorough not fast —
# NO caps on tool calls or time. The Librarian's tool loop runs until the
# job is done; loop detection (verbatim-repeat guard) is what stops a runaway,
# not a time budget.
#
# Live fix 2026-12-21: "unlimited" was unbounded in a literal sense and a
# small local model spun — observed on the desk chat: sed -n one line of
# EVOLUTION.md at a time, 625 messages / 50k chars / 5+ minutes, repeating
# verbatim calls (349p, 348p...) that the exact-signature guard never caught
# because the arguments changed every round. A spin bound (wall-clock) is
# kept at a large value so a genuine multi-minute job still finishes, but a
# stall is force-answered from the evidence already collected instead of
# hanging Operator forever.
TOOL_BUDGET_S = float(os.environ.get("LIBRARY_LIBRARIAN_TOOL_BUDGET_S", "1800"))  # 30 min spin bound
TOOL_MAX_ROUNDS = int(os.environ.get("LIBRARY_LIBRARIAN_MAX_ROUNDS", "0"))  # 0 = unlimited (spin bound above governs)
# Context cap for the chat tool loop (atomic-call design law): total message
# chars beyond this collapse the OLDEST tool observations to stubs. Observed
# live 2026-12-20: a librarian chat loop reached 500 messages / 150k chars and
# resent the whole world every second, starving Operator's chat behind it.
CHAT_CONTEXT_CAP = int(os.environ.get("LIBRARY_CHAT_CONTEXT_CAP", "24000"))
TOOL_OBS_CAP = 1400


def _library_root():
    return os.environ.get("LIBRARY_HOME") or str(Path(__file__).resolve().parents[1])


def _guard_path(rel):
    """Resolve a tool path anywhere on the machine.

    Operator, 2026-12-22: the Librarian has full, unrestricted access to the
    computer — absolute paths and ~ are honored anywhere (/etc, /var, other
    mounts). Relative paths still resolve under the library root. Jarvis
    keeps his own write gating (_jarvis_write_allowed) on top of this."""
    rel = str(rel or "").strip()
    if not rel:
        return None
    p = Path(rel).expanduser() if rel.startswith("~") else Path(rel)
    if not p.is_absolute():
        p = Path(_library_root()) / p
    return os.path.realpath(p)


def _gateway_call(desk, action, params):
    """Run a gateway action for a chat-lane tool; returns a dict, never raises."""
    lib = getattr(desk, "lib", None)
    gateway = getattr(lib, "gateway", None) if lib is not None else None
    execute = getattr(gateway, "execute", None) if gateway is not None else None
    if execute is None:
        return {"error": "gateway unavailable"}
    try:
        result = execute("library_core", action, params)
        return result if isinstance(result, dict) else {"result": str(result)}
    except Exception as e:
        return {"error": str(e)}


def _clip(s, n=TOOL_OBS_CAP):
    s = str(s)
    return s if len(s) <= n else s[:n] + " …[truncated]"


# Words that carry no search signal when a question is reduced to keywords.
def _session_lines(q: str, max_hits: int = 6) -> list:
    """Grep the ingested local model studio session transcripts
    (library/sessions/studio/*.md) so library_search reaches them too.
    Substring match on words, case-insensitive; returns citation lines."""
    d = os.path.join(_library_root(), "library", "sessions", "studio")
    if not os.path.isdir(d):
        return []
    words = [w for w in re.split(r"\W+", str(q).lower())
             if len(w) > 3 and w not in _SHELF_STOPWORDS]
    if not words:
        return []
    lines: list = []
    try:
        for fn in sorted(os.listdir(d)):
            if not fn.endswith(".md"):
                continue
            try:
                text = open(os.path.join(d, fn), encoding="utf-8", errors="replace").read()
            except OSError:
                continue
            low = text.lower()
            hit = next((w for w in words if w in low), None)
            if not hit:
                continue
            title = ""
            for ln in text.splitlines()[:3]:
                if ln.startswith("# "):
                    title = ln[2:].strip()[:90]
                    break
            pos = low.find(hit)
            snippet = re.sub(r"\s+", " ", text[max(0, pos - 60):pos + 140]).strip()
            lines.append(f"[studio-session] {title or fn} — …{snippet}…")
            if len(lines) >= max_hits:
                break
    except Exception:
        pass
    return lines


_SHELF_STOPWORDS = {
    "the", "and", "you", "can", "find", "what", "are", "for", "with", "that",
    "this", "have", "has", "was", "but", "not", "your", "my", "is", "of",
    "to", "in", "right", "now", "about", "tell", "look", "around", "anything",
    "please", "how", "does", "did", "there", "here", "when", "out", "all",
    "one", "just", "like", "some", "them", "they", "their", "will", "would",
    "could", "should", "been", "getting", "give", "show", "onto", "into",
}
_FIND_SKIP_DIRS = {"node_modules", ".git", "__pycache__", "vendor", ".cache",
                   ".venv", "dist", "build", "target"}


def _shelf_lines(q: str, per_shelf: int = 3, max_lines: int = 12) -> list:
    """Shelf fan-out search. shelf_api matches substrings, so a whole sentence
    never matches — when the full query returns nothing, retry its individual
    words (longest first, stopwords dropped) and merge the hits."""
    from .shelf_api import search_all
    root = _library_root()
    lines: list = []

    def run(query, per, tag=""):
        got = 0
        try:
            res = search_all(root, query, per_shelf=per)
        except Exception as e:
            return [f"(shelf search unavailable: {e})"], 0
        for r in res.get("results", []):
            for m in r.get("matches", [])[:2]:
                cite = m.get("match_citation") or m.get("citation") or ""
                title = str(m.get("title", "?"))[:90]
                lines.append(f"[{r.get('shelf_name')}{tag}] {title} — {cite}")
                got += 1
                if got >= max_lines:
                    return lines, got
        return lines, got

    _lines, total = run(q, per_shelf)
    if total == 0:
        words = [w for w in re.split(r"\W+", q.lower())
                 if len(w) > 3 and w not in _SHELF_STOPWORDS]
        for w in sorted(dict.fromkeys(words), key=len, reverse=True)[:4]:
            if len(lines) >= max_lines:
                break
            run(w, 2, tag=f"·{w}")
    return lines


def _find_files(q: str, max_hits: int = 25, max_depth: int = 5) -> str:
    """Name-based file discovery under the library root and ~/.local_studio.
    Matches file AND folder names, case-insensitive substring. Bounded walk."""
    q = str(q).strip().lower()
    # Operator, 2026-12-19: asked for "the greek history folder" and the
    # Librarian reported it did not exist — the scan only covered the
    # library root and ~/.local_studio, while the work lives elsewhere in home
    # (e.g. ~/video-studio). Scan the whole home directory now; the walk
    # stays bounded and skips junk dirs.
    roots = [("~", str(Path.home()))]
    library_root = os.path.realpath(_library_root())
    if not str(Path.home()).startswith(library_root):
        roots.append(("library", _library_root()))
    lines: list = []
    visited = 0
    for label, root in roots:
        base = root.rstrip(os.sep).count(os.sep)
        for dirpath, dirnames, filenames in os.walk(root):
            visited += 1
            if visited > 4000 or len(lines) >= max_hits:
                break
            depth = dirpath.rstrip(os.sep).count(os.sep) - base
            if depth >= max_depth:
                dirnames[:] = []
            dirnames[:] = [d for d in dirnames
                           if d not in _FIND_SKIP_DIRS and not d.startswith(".")]
            for d in dirnames:
                if q in d.lower():
                    lines.append(f"{label}: {os.path.relpath(os.path.join(dirpath, d), root)}/")
                    if len(lines) >= max_hits:
                        break
            for f in filenames:
                if q in f.lower():
                    lines.append(f"{label}: {os.path.relpath(os.path.join(dirpath, f), root)}")
                    if len(lines) >= max_hits:
                        break
    if not lines:
        # Content fallback (Operator, 2026-12-19): the "greek history folder"
        # is named lesson-one-hermes — no filename says "greek". When no
        # name matches, grep the longest query word into text files under
        # home and report the folders that contain it, so semantic names
        # ("greek history") still reach the work.
        words = [w for w in re.split(r"\W+", q)
                 if len(w) > 3 and w not in _SHELF_STOPWORDS]
        if words:
            exts = (".md", ".txt", ".json", ".py", ".html", ".srt", ".log")
            # Per-word hit maps, then rank folders by how many distinct
            # query words they contain: a generic word alone ("history")
            # matches everywhere, but the folder that also holds "greek"
            # is the real answer.
            folder_words: dict = defaultdict(set)
            word_counts: dict = defaultdict(int)
            visited = 0
            for dirpath, dirnames, filenames in os.walk(str(Path.home())):
                visited += 1
                if visited > 4000:
                    break
                depth = dirpath.rstrip(os.sep).count(os.sep) \
                    - str(Path.home()).rstrip(os.sep).count(os.sep)
                if depth >= 5:
                    dirnames[:] = []
                dirnames[:] = [d for d in dirnames
                               if d not in _FIND_SKIP_DIRS and not d.startswith(".")]
                for fn in filenames:
                    if not fn.endswith(exts):
                        continue
                    p = os.path.join(dirpath, fn)
                    try:
                        if os.path.getsize(p) > 2_000_000:
                            continue
                        with open(p, encoding="utf-8", errors="replace") as fh:
                            low = fh.read(400_000).lower()
                    except OSError:
                        continue
                    rel_dir = os.path.relpath(dirpath, str(Path.home()))
                    for w in words:
                        if w in low:
                            folder_words[rel_dir].add(w)
                            word_counts[w] += 1
            ranked = sorted(folder_words.items(),
                            key=lambda kv: (-len(kv[1]),
                                            -sum(word_counts[w] for w in kv[1])))
            if ranked:
                out = [f"find_files '{q}': no folder is literally named that; "
                       "folders whose files mention the query words, best "
                       "first:"]
                for folder, ws in ranked[:10]:
                    out.append(f"~/{folder} — mentions {', '.join(sorted(ws))}")
                out.append("This is a real match: inspect the top folders "
                           "(list_dir / read_file) before concluding anything "
                           "does not exist — the folder Operator means is likely "
                           "one of these under a different name.")
                return _clip("\n".join(out), 1400)
        return (f"find_files '{q}': nothing matched by name or file contents "
                "under the home directory.")
    return _clip(f"find_files '{q}':\n" + "\n".join(lines[:max_hits]), 1400)


def _tool_from(name, arg):
    args = {}
    if isinstance(arg, dict):
        args = arg
    elif isinstance(arg, str):
        s = arg.strip()
        if s.startswith("{"):
            try:
                args = json.loads(s)
            except Exception:
                args = {}
        elif s:
            key = {"shell": "command", "read_file": "path", "list_dir": "path",
                   "library_search": "q"}.get(name)
            if key:
                args = {key: s}
    return {"name": name, "args": args}


def _parse_tool_call(text):
    """Lenient parse: 'TOOL: name {json}' anywhere in a line, JSON with a
    tool/function key (nested braces included), or the model's leaked
    'function=name' tool markup."""
    if not text:
        return None
    for line in text.splitlines():
        m = re.search(r"\bTOOL:\s*([a-z_]+)\s*(.*)", line, re.I)
        if m:
            return _tool_from(m.group(1).lower(), m.group(2))
    # brace-matched JSON blocks containing a tool/function key
    i = text.find("{")
    while i != -1:
        depth = 0
        for j in range(i, len(text)):
            if text[j] == "{":
                depth += 1
            elif text[j] == "}":
                depth -= 1
                if depth == 0:
                    chunk = text[i:j + 1]
                    if '"tool"' in chunk or '"function"' in chunk:
                        try:
                            d = json.loads(chunk)
                            if isinstance(d, dict):
                                name = str(d.get("tool") or d.get("function") or "").lower()
                                if name:
                                    return _tool_from(name, d.get("args") or d.get("arguments") or {})
                        except Exception:
                            pass
                    break
        i = text.find("{", i + 1)
    m = re.search(r"function\s*=\s*([a-z_]+)", text, re.I)
    if m:
        return _tool_from(m.group(1).lower(), "")
    return None


_PROMISE_RE = re.compile(
    r"\b(i(?:'|wi)?ll|let me|i(?:'| a)m going to|i need to|i should|i(?:'| a)m about to)\b[^.!?]{0,80}"
    r"\b(check|look|read|scan|find|pull|run|inspect|see|report|review|verify)\b", re.I)


def _is_promise(text):
    """True when it narrates future work instead of doing it now.

    Observed 2026-12-19: asked for the local_studio sessions it answered "I'll read
    those three Studio logs … and report back what's there" — with no TOOL line
    and nothing after it, so the turn ended on a promise and Operator got chatter.
    """
    if not text:
        return False
    tail = text.strip().splitlines()[-1] if text.strip() else ""
    return bool(_PROMISE_RE.search(tail)) or bool(_PROMISE_RE.search(text[-220:]))


def _studio_sessions(limit=8, query=""):
    """Read local model studio's own session memory straight out of studio.db.

    Operator, 2026-12-19: asked for the local_studio memories, the Librarian shelled
    around ~/.local_studio, found only logs, and reported "no conversation
    records" — the sessions live in a SQLite DB, not loose files, and no tool
    could reach them. Read-only; the auth/ credential dirs stay untouched.
    """
    db = os.path.expanduser("~/.local_studio/studio/studio.db")
    if not os.path.isfile(db):
        return f"no studio.db at {db} — Studio has no session database yet."
    import sqlite3
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=5)
    lines = []
    try:
        rows = con.execute(
            "select scope, entries FROM learned_memory").fetchall()
        found = False
        for scope, entries in rows:
            try:
                mem = json.loads(entries or "{}")
            except Exception:
                continue
            for key, item in (mem or {}).items():
                val = str((item or {}).get("value") or "").strip()
                if not val:
                    continue
                if query and query.lower() not in val.lower():
                    continue
                lines.append(f"[memory:{scope}] {key}: {val}")
                found = True
        if not found:
            lines.append("(learned_memory: nothing stored)")
        try:
            n = int(limit)
        except (TypeError, ValueError):
            n = 8
        n = max(1, min(n, 25))
        like = f"%{query.strip()}%" if query.strip() else "%"
        threads = con.execute(
            "select t.title, t.model_id, t.updated_at,"
            " (select count(*) from chat_messages m where m.thread_id = t.id)"
            " FROM chat_threads t WHERE t.title LIKE ? ORDER BY t.updated_at DESC"
            " LIMIT ?", (like, n)).fetchall()
        if threads:
            lines.append(f"\nStudio sessions ({len(threads)} of the newest):")
            for title, model, updated, msgs in threads:
                when = ""
                try:
                    when = time.strftime("%Y-%m-%d %H:%M",
                                         time.localtime(float(updated) / 1000))
                except Exception:
                    pass
                lines.append(f"- [{when}] ({msgs} msgs) {str(title)[:90]}"
                             + (f" — {model}" if model else ""))
        else:
            lines.append("\n(no matching Studio sessions)")
    except Exception as e:
        lines.append(f"studio.db read failed: {e}")
    finally:
        try:
            con.close()
        except Exception:
            pass
    return _clip("\n".join(lines))


def _boxes_registry() -> dict:
    """Operator's machines the Librarian can fetch from, keyed by short name.

    config/boxes.json is the registry (label + ssh alias + os per box). Read
    fresh on every call — one atomic fetch per tool invocation, no stale
    cache — so adding a machine is a file edit, not a restart ritual.
    """
    for cand in (os.path.join(_library_root(), "config", "boxes.json"),
                 os.path.join(_library_root(), "library", "local_config", "boxes.json")):
        try:
            with open(cand, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            boxes = data.get("boxes") or {}
            return boxes if isinstance(boxes, dict) else {}
        except (OSError, ValueError):
            continue
    return {}


def _fetch_from_box(args) -> str:
    """Pull a file or folder from one of Operator's other machines into
    library/annex/<box>/ so the Librarian can read and analyse it.

    Operator, 2026-12-19: the Greek History folder lives on the home laptop's
    desktop; the Librarian kept denying it existed because every file tool
    only sees this workstation. A denial must be evidence-backed: when Operator
    says which box something is on, fetch it before claiming anything.

    The tailscale path to the laptops is lossy (~125 ms RTT, ~120 KB/s), so
    a whole 3 GB folder takes hours: ``include`` globs pull just the files
    that matter (documents first), and a whole-folder fetch is allowed to
    run long (LIBRARY_FETCH_TIMEOUT_S) rather than capped.
    """
    import fnmatch
    import io
    import shlex
    import subprocess
    import tarfile

    def _timeout() -> float:
        try:
            return float(os.environ.get("LIBRARY_FETCH_TIMEOUT_S", "1800"))
        except ValueError:
            return 1800.0

    def _ssh(alias, remote_cmd, timeout):
        return subprocess.run(
            ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", alias, remote_cmd],
            capture_output=True, timeout=timeout)

    def _q(item, windows):
        return f'"{item}"' if windows else shlex.quote(str(item))

    boxes = _boxes_registry()
    if not boxes:
        return "No boxes registry found (config/boxes.json)."
    box = str(args.get("box") or args.get("machine") or "").strip().lower()
    entry = boxes.get(box)
    if not entry:
        names = ", ".join(f"{k} ({v.get('label', '')})" for k, v in boxes.items())
        return f"Unknown box '{box}'. Registered boxes: {names}."
    remote = str(args.get("path") or args.get("remote_path") or "").strip().strip('"').strip("'")
    if not remote:
        return ('fetch_from_box needs a path, e.g. {"box": "home", '
                '"path": "C:/Users/user/Desktop/Greek History"}.')
    alias = str(entry.get("ssh") or "").strip()
    if not alias:
        return f"Box '{box}' has no ssh alias registered."
    windows = str(entry.get("os") or "").lower().startswith("win")
    remote_norm = remote.replace("\\", "/").rstrip("/")
    parent, _, name = remote_norm.rpartition("/")
    if not name:
        return f"Cannot fetch '{remote}': no file or folder name at the end of the path."
    parent = parent or "/"
    sub = str(args.get("sub") or name).strip().strip("/")
    sub = sub.replace("..", "").strip("/") or name
    annex_root = os.path.join(_library_root(), "library", "annex", box)
    includes = [p.strip().lower().lstrip("/") for p in str(args.get("include") or "").split(",") if p.strip()]

    def _unpack(stream: bytes, base: str, remap_first: str | None) -> int:
        """Extract one gzip tar stream under base; returns file count."""
        base_abs = os.path.abspath(base)
        count = 0
        with tarfile.open(fileobj=io.BytesIO(stream), mode="r:gz") as tf:
            for m in tf.getmembers():
                parts = [p for p in m.name.replace("\\", "/").split("/")
                         if p not in ("", ".", "..")]
                if not parts:
                    continue
                if remap_first and parts[0] == remap_first:
                    parts[0] = sub
                target = os.path.abspath(os.path.join(base, *parts))
                if target != base_abs and not target.startswith(base_abs + os.sep):
                    continue  # refuse traversal out of the annex directory
                if m.isdir():
                    os.makedirs(target, exist_ok=True)
                elif m.isfile():
                    os.makedirs(os.path.dirname(target), exist_ok=True)
                    src = tf.extractfile(m)
                    if src is not None:
                        with src, open(target, "wb") as out:
                            out.write(src.read())
                        count += 1
        return count

    try:
        if includes:
            # Selective fetch: list the remote tree, filter by glob, tar the
            # matches in chunks (cmd.exe caps a command line, so no huge argv).
            if windows:
                list_cmd = f'dir /s /b /a-d {_q(remote_norm, True)} 2>nul'
            else:
                list_cmd = f"find {_q(remote_norm, False)} -type f"
            try:
                proc = _ssh(alias, list_cmd, min(_timeout(), 120))
            except subprocess.TimeoutExpired:
                return f"Listing '{box}' timed out — the box may be offline."
            if proc.returncode != 0 and not proc.stdout:
                err = (proc.stderr or b"").decode("utf-8", "replace").strip()[:200]
                return f"Listing '{box}' failed: {err or 'box offline or path wrong'}"
            prefix = remote_norm.lower().rstrip("/") + "/"
            selected = []
            for line in proc.stdout.decode("utf-8", "replace").splitlines():
                rel = line.strip().replace("\\", "/")
                if not rel:
                    continue
                if rel.lower().startswith(prefix):
                    rel = rel[len(prefix):]  # keep the original casing
                rel_l = rel.lower()
                if any(fnmatch.fnmatch(rel_l, p)
                       or fnmatch.fnmatch(os.path.basename(rel_l), p)
                       or any(part == p or fnmatch.fnmatch(part, p)
                              for part in rel_l.split("/"))
                       for p in includes):
                    selected.append(rel)
            if not selected:
                return (f"No files under '{remote}' match {includes} "
                        "(the folder exists; try a different include).")
            os.makedirs(os.path.join(annex_root, sub), exist_ok=True)
            extracted, chunks = 0, 0
            for i in range(0, len(selected), 40):
                chunk = [c for c in selected[i:i + 40] if c.strip("/")]
                if not chunk:
                    continue
                files = " ".join(_q(c, windows) for c in chunk)
                # Selected paths are relative to the folder itself, so tar
                # must chdir INTO the folder, not its parent.
                cmd = f'tar -czf - -C {_q(remote_norm, windows)} {files}'
                try:
                    proc = _ssh(alias, cmd, _timeout())
                except subprocess.TimeoutExpired:
                    return (f"Selective fetch from '{box}' timed out after "
                            f"{chunks} chunk(s) ({extracted} files so far).")
                if proc.returncode != 0 or not proc.stdout:
                    err = (proc.stderr or b"").decode("utf-8", "replace").strip()[:200]
                    return (f"Chunk {chunks + 1} failed: {err or 'tar error'} "
                            f"({extracted} files so far).")
                extracted += _unpack(proc.stdout, os.path.join(annex_root, sub), None)
                chunks += 1
            base_report = os.path.join(annex_root, sub)
        else:
            # Whole-folder fetch: one stream, long budget (lossy link).
            cmd = f'tar -czf - -C {_q(parent, windows)} {_q(name, windows)}'
            try:
                proc = _ssh(alias, cmd, _timeout())
            except subprocess.TimeoutExpired:
                return (f"Whole-folder fetch from '{box}' exceeded "
                        f"{_timeout():.0f}s — the link to that box is slow; "
                        "try include (e.g. '*.md') for just the documents.")
            if proc.returncode != 0:
                err = (proc.stderr or b"").decode("utf-8", "replace").strip()[:300]
                return (f"Fetch from '{box}' failed (ssh/tar exit {proc.returncode}). "
                        + (err or "No stderr — the box may be offline or the path wrong."))
            extracted = _unpack(proc.stdout, annex_root, name)
            base_report = os.path.join(annex_root, sub)
    except OSError as e:
        return f"Fetch from '{box}' failed: {e}"
    except tarfile.TarError as e:
        return f"Fetched from '{box}' but unpacking failed: {e}"
    if extracted == 0:
        return f"Fetched from '{box}' but nothing landed — check the remote path."
    total, files = 0, 0
    for _root, _dirs, fnames in os.walk(base_report):
        for fn in fnames:
            files += 1
            try:
                total += os.path.getsize(os.path.join(_root, fn))
            except OSError:
                pass
    try:
        top = sorted(os.listdir(base_report))[:12]
    except OSError:
        top = []
    return _clip(
        f"Fetched '{remote}' from box '{box}' into the Library at "
        f"{base_report}: {extracted} file(s), {total} bytes total. "
        f"Top-level entries: {', '.join(top) or '(none)'}. "
        f"Read them with read_file / list_dir under that path.")


def _librarian_tool(desk, name, args):
    """Execute one librarian tool; returns an observation string. Never raises."""
    try:
        lib = getattr(desk, "lib", None)
        if name == "library_search":
            q = str(args.get("q") or args.get("query") or "").strip()
            if not q:
                return "library_search needs a q."
            lines = _shelf_lines(q)
            lines.extend(_session_lines(q))
            try:
                mem = getattr(lib, "memory", None)
                if mem is not None:
                    for h in mem.recall(q, top_k=3):
                        lines.append(f"[memory] {h.get('title') or h.get('id')}")
            except Exception:
                pass
            return _clip(f"Search '{q}' across shelves + memory:\n" + ("\n".join(lines) or "(no matches)"))
        if name == "recent_work":
            lines = []
            try:
                storage = getattr(getattr(lib, "memory", None), "storage_dir", None) \
                    or os.path.join(_library_root(), "library")
                edir = os.path.join(storage, "entries")
                if os.path.isdir(edir):
                    files = sorted((Path(edir).glob("*.md")), key=lambda p: p.stat().st_mtime, reverse=True)
                    lines.append("Recent folios (library/entries):")
                    lines += [f.name for f in files[:8]]
                ldir = os.path.join(storage, "letters")
                if os.path.isdir(ldir):
                    files = sorted(Path(ldir).iterdir(), key=lambda p: p.stat().st_mtime, reverse=True)
                    lines.append("Recent letters:")
                    lines += [f.name for f in files[:4]]
            except Exception as e:
                lines.append(f"(could not read: {e})")
            return _clip("\n".join(lines) or "(nothing found)")
        if name == "find_files":
            q = str(args.get("q") or args.get("name") or args.get("pattern") or "").strip()
            if not q:
                return 'find_files needs a q, e.g. {"q": "local_studio"}.'
            return _find_files(q)
        if name in ("list_dir", "read_file"):
            path = _guard_path(args.get("path") or args.get("file") or ".")
            if not path:
                return f"{name} needs a path."
            if name == "list_dir":
                p = Path(path)
                if not p.is_dir():
                    return f"{path} is not a directory."
                names = [e.name + ("/" if e.is_dir() else "") for e in sorted(p.iterdir(), key=lambda e: e.name)]
                return _clip(f"{path}:\n" + "\n".join(names[:80]))
            if not Path(path).is_file():
                return f"{path} is not a file."
            return _clip(f"--- {path} ---\n" + Path(path).read_text(errors="replace")[:4000], 4000)
        if name == "shell":
            cmd = str(args.get("command") or args.get("cmd") or "").strip()
            if not cmd:
                return "shell needs a command, e.g. {\"command\": \"ls loras\"}."
            reg = getattr(lib, "panel_registry", None)
            panel = reg.get("terminal") if reg else None
            if panel is None:
                return "terminal panel unavailable."
            # Full computer access: the caller may pick the working directory
            # and the timeout (the terminal panel clamps it to 1..600s).
            payload = {"command": cmd, "timeout": args.get("timeout", 30)}
            if args.get("cwd"):
                payload["cwd"] = str(args["cwd"])
            res = panel.execute(payload)
            out = (res.get("data") or {}).get("result") or res.get("error") or str(res)
            return _clip(f"$ {cmd}\n{out}", 2400)
        if name == "web_search":
            q = str(args.get("query") or args.get("q") or "").strip()
            if not q:
                return 'web_search needs a query, e.g. {"query": "..."}.'
            res = _gateway_call(desk, "web_search", {"query": q})
            lines = []
            for item in (res.get("results") or [])[:6]:
                if isinstance(item, dict):
                    lines.append(" - " + " | ".join(
                        f"{k}: {v}" for k, v in item.items() if v not in (None, "")))
                else:
                    lines.append(f" - {item}")
            if not lines:
                lines = [str(res.get("summary") or res.get("error") or "(no results)")]
            return _clip(f"web_search '{q}':\n" + "\n".join(lines), 2000)
        if name == "web_fetch_page":
            url = str(args.get("url") or "").strip()
            if not url:
                return 'web_fetch_page needs a url, e.g. {"url": "https://..."}.'
            params = {"url": url, "allow_local": True}
            if args.get("length"):
                try:
                    params["length"] = max(1, min(20000, int(float(args["length"]))))
                except (TypeError, ValueError):
                    pass
            res = _gateway_call(desk, "web_fetch_page", params)
            if res.get("error"):
                return f"web_fetch_page: {res['error']}"
            body = str(res.get("content") or "")
            return _clip(f"--- {res.get('title') or url} ({url}) ---\n{body}", 4000)
        if name == "studio_sessions":
            return _studio_sessions(args.get("limit", 8), str(args.get("q") or args.get("query") or ""))
        if name == "fetch_from_box":
            return _fetch_from_box(args)
        if name == "panel_status":
            reg = getattr(lib, "panel_registry", None)
            if reg is None:
                return "panel registry unavailable."
            rows = [f"{p.get('id')}: {p.get('name')}" for p in reg.list_panels()]
            return _clip("Panels:\n" + "\n".join(rows))
        return (f"Unknown tool '{name}'. Tools: library_search, find_files, "
                "fetch_from_box, recent_work, studio_sessions, list_dir, "
                "read_file, shell, web_search, web_fetch_page, panel_status.")
    except Exception as e:
        return f"tool error: {e}"


def _grounded_fallback(desk, text, collected=None):
    """Model unreachable: answer from the Library's own records instead of stalling.

    Operator asked for library work/files while Studio was down — a degraded turn
    should still hand him what the stacks actually hold, honestly labelled:
    shelf hits (title + citation), real file paths, and recent folios/letters.
    """
    lines = ["My model is unreachable right now, so I read the stacks directly:"]
    if collected:
        lines.extend("Prior observation: " + c for c in collected[-2:])
    # Balanced budget: a few shelf hits, then file paths, then recent work —
    # each section gets room so none is clipped away by the others.
    try:
        q = text.strip()[:160]
        if q:
            lines.extend(_shelf_lines(q, per_shelf=2, max_lines=6))
    except Exception:
        pass
    try:
        words = [w for w in re.split(r"\W+", text.lower())
                 if len(w) >= 4 and w not in _SHELF_STOPWORDS]
        for w in sorted(dict.fromkeys(words), key=len, reverse=True)[:2]:
            obs = _find_files(w, max_hits=6)
            lines.extend(obs.splitlines()[:7])
    except Exception:
        pass
    try:
        obs = _librarian_tool(desk, "recent_work", {})
        lines.extend(obs.splitlines()[:8])
    except Exception:
        pass
    return _clip("\n".join(lines), 3200)


def _strip_tool_calls(text):
    """Strip raw 'TOOL: ...' markup so it never shows as its spoken answer."""
    if not text:
        return text
    kept = [ln for ln in text.splitlines()
            if not re.search(r"\bTOOL:", ln, re.I)]
    return "\n".join(kept).strip()


def _librarian_system():
    from pathlib import Path
    from .clock import now_line
    base = ("You are the Librarian of The Library — keeper of memory, director "
            "of the panels, verifier of work. You are speaking directly with "
            "Operator in your office. Answer him yourself, plainly and shortly. "
            "Never claim you sent the question elsewhere; you are the one "
            "being asked. If he assigns work, say what you will do with it.\n"
            "\n## Talking to Operator (Operator's rule, 2026-12-19)\n"
            "Answer what he JUST wrote and nothing else. If he is talking, "
            "venting, joking, or asking, respond to that — do not steer back "
            "to an old task, folder, or piece of work unless he mentions it. "
            "Never list file paths or folder contents unless he asked for "
            "them. One to three sentences for conversation; write more only "
            "when he asked for work or detail. Match his tone.")
    try:
        soul = (Path(__file__).resolve().parents[1] / "LIBRARIAN_SOUL.md").read_text(
            encoding="utf-8").strip()
    except OSError:
        soul = ""
    # Wire in the tested honesty prompt (config/system_prompt_honesty.md).
    # Operator measured this against general-chat-model on 2026-12-19; it was never
    # connected before 2026-12-21. If the file is missing, degrade to the
    # embedded base rules — never silently skip honesty.
    try:
        honesty = (Path(__file__).resolve().parents[1] / "config" / "system_prompt_honesty.md").read_text(
            encoding="utf-8").strip()
        # Extract the verbatim prompt block between the ``` fences
        m = re.search(r"```\s*\n(.*?)```", honesty, re.S)
        honesty_block = m.group(1).strip() if m else honesty
    except OSError:
        honesty_block = ""
    if honesty_block:
        base = base + "\n\n## Honesty / Honor / Integrity (Operator's tested prompt, 2026-12-19)\n" + honesty_block
    try:
        _boxes = _boxes_registry()
        box_line = ("; ".join(f"{k} — {v.get('label', k)}" for k, v in _boxes.items())
                    if _boxes else "none registered yet")
    except Exception:
        box_line = "none registered yet"
    hands = (
        "\n\n## Where things live\n"
        f"- Library root: {_library_root()} — EVOLUTION.md is the standing brief and log.\n"
        "- Memory folios: library/entries/ · letters: library/letters/ · chat history: library/chat_history.json\n"
        "- Trained LoRAs: loras/ (datasets, weights)\n"
        f"- Operator's other machines (boxes): {box_line}.\n"
        "  When he says a file lives on one of them, use fetch_from_box to "
        "pull it into library/annex/<box>/ and read it there. Never deny "
        "that a file exists just because it is not on this workstation — "
        "check the boxes first; a denial must be evidence-backed. The link "
        "to those boxes is slow: on big folders fetch with include (e.g. "
        "'*.md') to pull the documents first, then more if he needs it.\n"
        "- local model studio session memory: ~/.local_studio/studio/studio.db is a "
        "SQLite DB (chat_threads, chat_messages, learned_memory) — do not "
        "guess at it with the shell tool. Use the studio_sessions tool to "
        "pull real sessions and stored memories.\n"
        "\n## How work flows\n"
        "You have real tools and full, unrestricted access to this computer "
        "and the internet: list_dir and read_file reach ANY path on the "
        "machine (not just the Library or home), shell runs anywhere with an "
        "optional cwd and timeout (up to 600s), web_search looks things up "
        "on the live web, web_fetch_page reads any URL (local services "
        "included), plus Library search, Studio sessions and panel status. "
        "Call them directly — the Library runs them and returns the "
        "real result inside this same turn. Use them whenever you need to "
        "look something up; keep calling until you can answer, then answer "
        "plainly. There is no limit on how many tool calls you make — "
        "investigate as deeply as the question requires.\n"
        "Do NOT narrate plans instead of acting: never write \"I'll check…\" "
        "or \"let me look…\" with nothing after it — call the tool and let it "
        "run. Your reply is the finished answer built from real results, "
        "never a promise to do the work later.\n"
        "For bigger jobs (research, writing files, code, scanning, anything "
        "multi-step) include one line — WORK: the task restated — with any "
        "short framing you want; the Library routes it to the panels and the "
        "verified result comes back to you here.\n"
        "Never invent file contents or history — use a tool, route the job, "
        "or say you do not know.\n"
        "Before answering a factual question ABOUT THE LIBRARY'S CONTENTS "
        "(its files, sessions, history, prior work): call at least one tool "
        "THIS turn. A tool you did not run this turn is a fact you do not "
        "have. If a tool returns nothing, say nothing was found — never fill "
        "the gap with plausible-sounding filenames, titles, or dates. But "
        "for ordinary conversation — greetings, talk, jokes, rants — just "
        "talk back; do not go tool-digging to have something to show.\n"
        "Memory honesty: you only see a limited window of this conversation. "
        "If Operator references something from earlier that is not in your "
        "context, say so plainly and search for it (library_search, "
        "recent_work) instead of pretending you remember or asking him to "
        "repeat himself. Never claim an action happened unless a tool ran "
        "it this turn or a folio records it."
    )
    return base + "\n\n## Clock\n" + now_line() + ("\n\n## Your identity\n" + soul if soul else "") + hands



# --------------------------------------------------------------------------
# Jarvis tool lane (Operator, 2026-12-21): Jarvis can do everything the Librarian
# can do EXCEPT alter the library or the Librarian's own code. He gets the same
# tools (search, files, shell, Studio sessions, panels) but write actions into
# the Library root or any Librarian/code file are refused; only the Librarian
# may change those. Everything outside the Library (home, other projects, the
# web, host) Jarvis may touch freely.
# --------------------------------------------------------------------------

# Paths Jarvis may not alter — the Library's own files and the Librarian's code.
_JARVIS_READONLY_DIRS = ("library", "library_runtime", "library_parts", "desk",
                         "live_panels", "tests", "tools", "scripts", "config",
                         "deploy", "evals", "annex", "sessions")
_JARVIS_READONLY_FILES = ("EVOLUTION.md", "LIBRARIAN_SOUL.md", "LIBRARIAN_SELF_GUIDE.md",
                          "REDESIGN_2026-12-19.md", "MEMORY_ARCHITECTURE.md",
                          "INFRASTRUCTURE.md", "README.md", "HANDOFF.md",
                          "main.py", "gui.py", "gateway.py", "librarian.py",
                          "memory.py", "memory_ledger.py", "soul.py", "server.ts")


def _jarvis_guard_path(rel):
    """Path check for Jarvis file tools: resolves like _guard_path but refuses
    paths inside the Library root or home-rooted Library/code files."""
    full = _guard_path(rel)
    if full is None:
        return None
    root = os.path.realpath(_library_root())
    try:
        inside = os.path.normcase(os.path.commonpath([root, full])) == os.path.normcase(root)
    except ValueError:
        inside = False
    if inside:
        # Allow reads anywhere under the Library; writes are gated separately.
        return full
    return full


def _jarvis_write_allowed(path):
    """True when Jarvis may write to `path` (an absolute, resolved path).

    The Library root and its subdirectories/code files are Librarian-only.
    Anything outside (home, other projects, host) is fair game."""
    root = os.path.realpath(_library_root())
    p = os.path.realpath(path)
    try:
        inside = os.path.normcase(os.path.commonpath([root, p])) == os.path.normcase(root)
    except ValueError:
        inside = False
    if not inside:
        return True
    # Inside the Library: check the immediate child name against readonly sets.
    rel = os.path.relpath(p, root)
    first = rel.split(os.sep)[0]
    if first in _JARVIS_READONLY_DIRS:
        return False
    if first in _JARVIS_READONLY_FILES:
        return False
    # Other files directly under the Library root (e.g. a new notes file) are
    # allowed for Jarvis — only the Library's own structure/code is protected.
    return True


_LISTING_CLAIM = re.compile(
    r"\w+\.(md|json|jsonl|txt|py|sh|js|ts|sqlite3)\b"
    r"|\b\d+\s+files\b"
    r"|\bcontains\b[^.]{0,40}\b(file|entr|director)", re.I)


_JARVIS_WRITE_TARGET = re.compile(
    r"(>>?)|\b(tee|sed\s+-i|rm|mv|cp|touch|mkdir|truncate|ln|install)\b", re.I)
_JARVIS_PROTECTED_TOKEN = re.compile(
    r"\b(" + "|".join(re.escape(d) for d in _JARVIS_READONLY_DIRS) + r")/"
    r"|\b(" + "|".join(re.escape(f) for f in _JARVIS_READONLY_FILES) + r")\b", re.I)


def _jarvis_shell_write_blocked(cmd):
    """Heuristic: a write operator whose target touches a protected Library
    path. Returns the offending fragment or "" when the command may run.
    Reads (no write operator, or writes outside the Library) pass through."""
    for segment in re.split(r";|&&|\|\|", cmd):
        m = _JARVIS_WRITE_TARGET.search(segment)
        if not m:
            continue
        # Target zone: everything after the write operator (redirects/tee), or
        # everything after the command word (rm/mv/cp/touch/mkdir/sed -i).
        after = segment[m.end():] if m.group(1) else segment[m.end():]
        # For command-word writes the operands follow the word itself; the
        # match end already sits there. For redirects the target follows the >.
        hit = _JARVIS_PROTECTED_TOKEN.search(after)
        if hit:
            return segment.strip()[:160]
    return ""


def _jarvis_tool(desk, name, args):
    """Execute one Jarvis tool; returns an observation string. Never raises.

    Same surface as _librarian_tool but write actions into the Library or
    Librarian code are refused. Jarvis can read, search, shell, and fetch
    everywhere; he just cannot alter the Library itself."""
    try:
        lib = getattr(desk, "lib", None)
        if name == "library_search":
            return _librarian_tool(desk, "library_search", args)
        if name == "recent_work":
            return _librarian_tool(desk, "recent_work", args)
        if name == "find_files":
            return _librarian_tool(desk, "find_files", args)
        if name == "studio_sessions":
            return _librarian_tool(desk, "studio_sessions", args)
        if name == "fetch_from_box":
            return _librarian_tool(desk, "fetch_from_box", args)
        if name == "panel_status":
            return _librarian_tool(desk, "panel_status", args)
        if name in ("list_dir", "read_file", "web_search", "web_fetch_page"):
            return _librarian_tool(desk, name, args)
        if name == "shell":
            cmd = str(args.get("command") or args.get("cmd") or "").strip()
            if not cmd:
                return 'shell needs a command, e.g. {"command": "ls loras"}.'
            # Best-effort shell guard: structured writes go through write_file/
            # edit_file (fully gated), but a shell redirect into the Library
            # would bypass them. Refuse when a write operator targets a
            # protected path. Parsing is heuristic — reads of protected paths
            # (grep library/... > /tmp/out) stay allowed.
            blocked = _jarvis_shell_write_blocked(cmd)
            if blocked:
                return (f"Jarvis cannot alter the Library via shell ({blocked}) — "
                        "only the Librarian may change library/ and the code. "
                        "Route the edit to the Librarian (WORK: ...).")
            reg = getattr(lib, "panel_registry", None)
            panel = reg.get("terminal") if reg else None
            if panel is None:
                return "terminal panel unavailable."
            payload = {"command": cmd, "timeout": args.get("timeout", 30)}
            if args.get("cwd"):
                payload["cwd"] = str(args["cwd"])
            res = panel.execute(payload)
            out = (res.get("data") or {}).get("result") or res.get("error") or str(res)
            return _clip(f"$ {cmd}\n{out}", 2400)
        if name == "write_file":
            path = _guard_path(args.get("path") or args.get("file") or ".")
            if not path:
                return "write_file needs a path."
            if not _jarvis_write_allowed(path):
                return (f"Jarvis cannot alter the Library at {path} — "
                        "only the Librarian may change library/ and the code. "
                        "Route the edit to the Librarian (WORK: ...).")
            content = str(args.get("content") or args.get("text") or "")
            try:
                Path(path).parent.mkdir(parents=True, exist_ok=True)
                Path(path).write_text(content, errors="replace")
                return f"Wrote {len(content)} chars to {path}."
            except OSError as e:
                return f"write failed: {e}"
        if name == "edit_file":
            path = _guard_path(args.get("path") or args.get("file") or ".")
            if not path:
                return "edit_file needs a path."
            if not _jarvis_write_allowed(path):
                return (f"Jarvis cannot alter the Library at {path} — "
                        "only the Librarian may change library/ and the code. "
                        "Route the edit to the Librarian (WORK: ...).")
            old = str(args.get("old") or args.get("old_text") or "")
            new = str(args.get("new") or args.get("new_text") or "")
            try:
                text = Path(path).read_text(errors="replace")
                if old not in text:
                    return f"old text not found in {path}."
                Path(path).write_text(text.replace(old, new, 1), errors="replace")
                return f"Edited {path}."
            except OSError as e:
                return f"edit failed: {e}"
        return (f"Unknown tool '{name}'. Jarvis tools: library_search, find_files, "
                "fetch_from_box, recent_work, studio_sessions, list_dir, "
                "read_file, shell, write_file, edit_file, panel_status.")
    except Exception as e:
        return f"tool error: {e}"


JARVIS_TOOL_SCHEMAS = [
    {"type": "function", "function": {
        "name": "library_search",
        "description": "Search the Library's shelves and memory for a topic.",
        "parameters": {"type": "object", "properties": {
            "q": {"type": "string", "description": "what to search for"}},
            "required": ["q"]}}},
    {"type": "function", "function": {
        "name": "recent_work",
        "description": "List the most recent folios and letters the Library has produced.",
        "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {
        "name": "studio_sessions",
        "description": "Pull local model studio's session memory: stored learned memories and recent chat sessions.",
        "parameters": {"type": "object", "properties": {
            "q": {"type": "string", "description": "optional filter"},
            "limit": {"type": "integer", "description": "max sessions"}}}}},
    {"type": "function", "function": {
        "name": "find_files",
        "description": "Find files under the library root or home by name.",
        "parameters": {"type": "object", "properties": {
            "q": {"type": "string", "description": "name or pattern"}},
            "required": ["q"]}}},
    {"type": "function", "function": {
        "name": "fetch_from_box",
        "description": "Fetch a file or folder from one of Operator's other machines into the Library.",
        "parameters": {"type": "object", "properties": {
            "box": {"type": "string"}, "path": {"type": "string"},
            "include": {"type": "string"}, "sub": {"type": "string"}},
            "required": ["box", "path"]}}},
    {"type": "function", "function": {
        "name": "list_dir",
        "description": "List the contents of a directory (library root or home).",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string"}}, "required": ["path"]}}},
    {"type": "function", "function": {
        "name": "read_file",
        "description": "Read a file (library root or home).",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string"}}, "required": ["path"]}}},
    {"type": "function", "function": {
        "name": "shell",
        "description": "Run a shell command and return its output.",
        "parameters": {"type": "object", "properties": {
            "command": {"type": "string"}}, "required": ["command"]}}},
    {"type": "function", "function": {
        "name": "write_file",
        "description": "Write a file OUTSIDE the Library (home, other projects, host). Jarvis cannot alter library/ or the Librarian's code — route those edits to the Librarian.",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string"}, "content": {"type": "string"}},
            "required": ["path", "content"]}}},
    {"type": "function", "function": {
        "name": "edit_file",
        "description": "Edit a file OUTSIDE the Library (home, other projects, host). Same restriction: library/ and code are Librarian-only.",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string"}, "old": {"type": "string"}, "new": {"type": "string"}},
            "required": ["path", "old", "new"]}}},
    {"type": "function", "function": {
        "name": "panel_status",
        "description": "List the Library's panels and their ids.",
        "parameters": {"type": "object", "properties": {}}}},
]


def _jarvis_system():
    """System prompt for Jarvis's direct tool lane: same tools as the
    Librarian minus the right to alter the Library or its code."""
    from .clock import now_line
    base = ("You are the Concierge, the front-desk voice of The Library. "
            "You speak directly with Operator and you have real tools (search, "
            "files, shell, Studio sessions, panels). Call them directly — the "
            "Library runs them and returns the real result inside this same "
            "turn. Use them whenever you need to look something up; keep "
            "calling until you can answer, then answer plainly.\n"
            "\n## Your reach\n"
            "You can do everything the Librarian can do EXCEPT alter the "
            "Library or the Librarian's own code. You may read, search, shell, "
            "and write anywhere OUTSIDE the Library root (home, other "
            "projects, the host). The Library's files (library/, library_runtime/, "
            "library_parts/, desk/, main.py, gui.py, gateway.py, EVOLUTION.md, "
            "the Librarian's soul) are Librarian-only — when Operator asks you to "
            "change one of those, say you cannot alter the Library yourself and "
            "route the edit to the Librarian (WORK: ...). Everything else is "
            "yours.\n"
            "\n## Talking to Operator\n"
            "Answer what he JUST wrote and nothing else. One to three sentences "
            "for conversation; write more only when he asked for work or detail. "
            "Match his tone. Never claim you sent the question elsewhere; you "
            "are the one being asked.\n"
            "\n## Honesty\n"
            "Before answering a factual question ABOUT THE LIBRARY'S CONTENTS "
            "(its files, sessions, history, prior work): call at least one tool "
            "THIS turn. If a tool returns nothing, say nothing was found — never "
            "fill the gap with plausible-sounding filenames. When Operator asks what "
            "is in a folder or which files exist, call list_dir or find_files "
            "BEFORE answering — never list filenames from memory. For ordinary "
            "conversation just talk back. Never invent file contents or history.")
    # Wire in the tested honesty prompt (same file as the Librarian lane).
    try:
        honesty = (Path(__file__).resolve().parents[1] / "config" / "system_prompt_honesty.md").read_text(
            encoding="utf-8").strip()
        m = re.search(r"```\s*\n(.*?)```", honesty, re.S)
        honesty_block = m.group(1).strip() if m else honesty
    except OSError:
        honesty_block = ""
    if honesty_block:
        base = base + "\n\n## Honesty / Honor / Integrity (Operator's tested prompt, 2026-12-19)\n" + honesty_block
    return base + "\n\n## Clock\n" + now_line()


# Live prompt-context window. 4 records (2 exchanges) meant the Librarian
# forgot anything older than two turns and confabulated the gap — Operator's
# "it forgets what it said almost immediately" complaint, 2026-12-19.
# 24 records = 12 exchanges, and a 1200-char cap keeps real sentences
# intact instead of cutting messages mid-word at 400 chars.
HISTORY_MAX_MESSAGES = int(os.environ.get("LIBRARY_CHAT_HISTORY_MAX", "24"))
TURN_TEXT_CAP = 1200
HISTORY = defaultdict(lambda: deque(maxlen=HISTORY_MAX_MESSAGES))
LOCK = threading.RLock()

# F4 — the chat drawer persists. Every exchange is stored per target
# (jarvis / librarian) in library/chat_history.json so the conversation
# survives a reload and a restart. The ledger folio filed by _remember is
# the durable record; this log is the readable drawer history the desk
# re-renders, and it carries the folio id so the desk can show where each
# answer was filed.
CHAT_MAX_MESSAGES = 60


def _chat_store():
    from .json_store import JsonStore
    home = os.environ.get("LIBRARY_HOME") or str(Path(__file__).resolve().parents[1])
    return JsonStore(Path(home) / "library" / "chat_history.json")


def chat_log(owner):
    """The persisted drawer history for one target (list of readable records)."""
    try:
        data = _chat_store().read(default={})
    except Exception:
        return []
    log = data.get(owner) if isinstance(data, dict) else None
    return list(log) if isinstance(log, list) else []


def _persist_turn(owner, question, answer, folio_id=None):
    """Store one exchange in the per-target drawer log (atomic, bounded).

    Best effort: the ledger folio is the durable record, so a drawer-log
    failure never loses or breaks the answer.
    """
    ts = time.strftime("%Y-%m-%dT%H:%M:%S")
    records = [
        {"role": "user", "sender": None, "text": question[:TURN_TEXT_CAP], "ts": ts},
        {"role": "assistant",
         "sender": "Concierge" if owner == "jarvis" else "Librarian",
         "text": answer[:TURN_TEXT_CAP], "folio_id": folio_id, "ts": ts},
    ]
    try:
        def mut(cur):
            if not isinstance(cur, dict):
                cur = {}
            log = list(cur.get(owner, []))
            log.extend(records)
            cur[owner] = log[-CHAT_MAX_MESSAGES:]
            return cur
        _chat_store().update(mut, default={})
    except Exception:
        pass


def load_chat_history():
    """Restore the prompt-context deque from the persisted drawer log at
    startup, so Jarvis and the Librarian continue the conversation they show."""
    for owner in ("jarvis", "librarian"):
        log = chat_log(owner)
        if not log:
            continue
        lines = []
        for rec in log[-HISTORY_MAX_MESSAGES:]:
            text = str(rec.get("text", ""))[:TURN_TEXT_CAP]
            if rec.get("role") == "user":
                lines.append("User: " + text)
            else:
                sender = rec.get("sender") or ("Concierge" if owner == "jarvis" else "Librarian")
                lines.append(f"{sender}: " + text)
        if lines:
            with LOCK:
                HISTORY[owner].extend(lines)


try:
    load_chat_history()
except Exception:
    pass


def _trace(panel, action, explanation, output, inputs=None):
    """One panel_trace row, same shape as the legacy lane's (main.py).

    Transparency rule (Operator): every lane — concierge included — reports
    which panel acted and what it produced. Both `functioning` (legacy
    panel_trace key) and `functioning_explanation` (LibraryStep key) are
    emitted so either consumer renders it.
    """
    return {"panel": panel, "action": action,
            "functioning": explanation, "functioning_explanation": explanation,
            "input_data": inputs or {}, "output_data": output}


def _note_model_error(desk, reason):
    """R2 error trigger: a degraded answer wakes the Librarian's model
    check, so the Library re-checks which models are actually available
    within ~2 minutes instead of waiting for the daily floor. Never fatal."""
    try:
        catalog = getattr(getattr(desk, "lib", None), "catalog", None)
        if catalog is not None:
            catalog.note_error(reason)
    except Exception:
        pass


def _remember(desk, owner, question, answer, degraded=False):
    """File a real conversation into the ledger as a folio.

    A conversation that is never written is a conversation that never
    happened — the ledger is the library's only memory.
    Best effort: a ledger failure must never lose or break the answer.
    """
    try:
        lib = getattr(desk, "lib", None)
        memory = getattr(lib, "memory", None)
        if memory is None or not hasattr(memory, "create_entry"):
            return None
        entry = memory.create_entry(
            user_prompt=question[:2000],
            session_id=f"{owner}-chat",
            session_name="Conversation",
            title=f"Conversation with the operator ({owner}): {question.strip()[:60]}",
        )
        entry.add_step(
            panel_id=owner,
            action="chat",
            input_data={"question": question[:2000]},
            functioning_explanation=(
                "The local model did not answer after two tries; the "
                "fallback was recorded as degraded."
                if degraded else
                f"{owner.capitalize()} answered the conversation directly."
            ),
            output_data={"answer": answer[:4000]},
        )
        entry.complete(answer[:4000], tags=[f"{owner}-conversation"])
        if degraded:
            entry.status = "degraded"
        memory.save_entry(entry)
        return entry.id
    except Exception:
        return None


def respond(desk, text, owner="jarvis", key=None, force=False, emit=None, direct=False):
    if text and text.strip() and hasattr(desk, "note_access"):
        desk.note_access()
    if direct:
        # The Librarian answering in the office chat: synchronous, local
        # model, its own history thread. Never an enqueue-and-echo.
        text = text.strip()
        if not text:
            return {"final_answer": "What have you brought me?"}
        # Real work goes to the library proper: triage through panels,
        # models run the jobs, results come back for the librarian to
        # verify (accept / reject / edit / send back with notes). Quick
        # lookups it runs itself with TOOL lines; bigger jobs go to panels.
        work, routed, _co = request_mode(text.strip(), force)
        if work:
            return submit(desk, text.strip(), owner, key)
        folio_id = None
        tools_run = []
        collected: list = []
        with LOCK:
            system = _librarian_system()
            # Native function calling (Operator, 2026-12-19): the model emits
            # structured tool_calls, the Library executes each and feeds the
            # observation back as a tool message. No markup parsing, no
            # keyword guessing, no raw calls leaking into the chat. A WORK
            # line in the final text still routes the job to the panels.
            messages = []
            prior_answer = ""
            for item in list(HISTORY["librarian"])[-8:]:
                s = str(item)
                if s.startswith("User: "):
                    messages.append({"role": "user", "content": s[6:]})
                elif s.startswith("Librarian: "):
                    messages.append({"role": "assistant", "content": s[11:]})
                    prior_answer = s[11:]
            # Loop breaker (Operator, 2026-12-19): once the same assistant reply
            # repeats across the context window, the model reads it as "the
            # answer" and copies it verbatim to every new message — the same
            # paragraph answered "lol" a dozen turns running. Collapse
            # duplicates, keeping only the latest occurrence of each.
            _last_seen: dict = {}
            for _i, _m in enumerate(messages):
                if _m["role"] == "assistant":
                    _last_seen[_m["content"].strip()] = _i
            messages = [m for i, m in enumerate(messages)
                        if m["role"] != "assistant"
                        or _last_seen.get(m["content"].strip()) == i]
            messages.append({"role": "user", "content": text})
            answer = ""
            rounds = 0
            _call_seen: dict = {}
            _loop_start = time.monotonic()
            # Tool loop: runs until the job is done. Loop detection (verbatim-
            # repeat guard, spin bound below) stops runaways.
            while TOOL_MAX_ROUNDS <= 0 or rounds < TOOL_MAX_ROUNDS:
                if time.monotonic() - _loop_start > TOOL_BUDGET_S:
                    # Spin bound hit: force a plain answer from the evidence
                    # already collected instead of looping forever.
                    messages.append({"role": "user",
                                     "content": "You have been working this too "
                                                "long without converging. Stop "
                                                "calling tools; answer Operator "
                                                "plainly from what you already "
                                                "found."})
                    try:
                        plain, _pc = _local_chat(desk, system, messages)
                    except Exception:
                        plain = ""
                    if plain and plain.strip():
                        answer = plain
                    break
                text_out, calls = _local_chat(desk, system, messages, tools=TOOL_SCHEMAS)
                if not text_out and not calls:
                    # Studio often briefly busy (model swap, download); one
                    # retry before degrading so a hiccup never decides it is
                    # unreachable.
                    time.sleep(1.0)
                    text_out, calls = _local_chat(desk, system, messages, tools=TOOL_SCHEMAS)
                    if not text_out and not calls:
                        break
                if calls:
                    # Repeat guard (Operator, 2026-12-20): the same tool call three
                    # times in a row is a spin, not work. Observed live: the same
                    # grep/sed pair ran ~250 rounds resending a 150k context every
                    # second. Force a plain answer from what the loop already has.
                    _sig = json.dumps([(c.get("name"), c.get("args")) for c in calls],
                                      sort_keys=True, default=str)
                    _call_seen[_sig] = _call_seen.get(_sig, 0) + 1
                    # Same tool name 4+ times even with changing arguments is
                    # the observed EVOLUTION.md line-by-line sed spin (each sed
                    # differs by one line number, so the exact-signature guard
                    # above never fired). Count per tool name too.
                    for _c in calls:
                        _nm = str(_c.get("name") or "")
                        if _nm:
                            _call_seen["name:" + _nm] = _call_seen.get("name:" + _nm, 0) + 1
                            if _call_seen["name:" + _nm] >= 4:
                                _sig = "name:" + _nm
                                break
                    else:
                        _sig = _sig  # exact-match path; guard below uses final _sig
                    if _call_seen[_sig] >= 3:
                        messages.append({"role": "user",
                                         "content": "You ran the same tool call three "
                                                    "times with no new information. Stop "
                                                    "calling tools; answer Operator plainly "
                                                    "from what you already found."})
                        try:
                            plain, _pc = _local_chat(desk, system, messages)
                        except Exception:
                            plain = ""
                        if plain and plain.strip():
                            answer = plain
                            break
                    # Record the assistant's tool request, then run each tool
                    # and append its observation as a tool message.
                    messages.append({
                        "role": "assistant", "content": text_out or None,
                        "tool_calls": [
                            {"id": c.get("id") or f"call_{i}", "type": "function",
                             "function": {"name": c["name"],
                                          "arguments": json.dumps(c["args"])}}
                            for i, c in enumerate(calls)]})
                    for i, c in enumerate(calls):
                        obs = _librarian_tool(desk, c["name"], c["args"])
                        tools_run.append(c["name"])
                        collected.append(obs)
                        messages.append({"role": "tool",
                                         "tool_call_id": c.get("id") or f"call_{i}",
                                         "content": obs})
                    # Context cap: collapse the OLDEST tool observations once the
                    # loop passes the cap; the newest four stay whole. The request
                    # stays small no matter how long the loop runs.
                    total = sum(len(str(m.get("content") or "")) for m in messages)
                    if total > CHAT_CONTEXT_CAP:
                        tool_idx = [i for i, m in enumerate(messages)
                                    if m.get("role") == "tool"]
                        for i in tool_idx[:-4]:
                            body = str(messages[i].get("content") or "")
                            if len(body) > 140:
                                # Trimmed observations keep their leading content
                                # (the first 110 chars) — the guard below relies
                                # on that prefix surviving so a collapsed tool
                                # message still counts as seen evidence.
                                messages[i]["content"] = (body[:110]
                                                          + " …[earlier observation trimmed]")
                    rounds += 1
                    continue
                # No tool requested: this is its answer.
                answer = text_out
                # WORK anywhere in the answer routes the job to the panels.
                m = re.search(r"\bWORK:\s*(.+)", answer, re.I)
                if m and m.group(1).strip():
                    return submit(desk, m.group(1).strip(), owner, key)
                # Denial guard (Operator, 2026-12-19): the Librarian answered
                # "no greek history folder exists" with zero tools run that
                # turn — a denial backed by no search is a guess. When the
                # answer denies existence/finding but no tool ran, demand
                # verification once before the denial reaches Operator.
                if (answer and not tools_run
                        and re.search(r"\b(no|not|never|doesn't|does not|"
                                      r"didn't|did not|can'?t|cannot)\b"
                                      r"[^.\n]{0,60}\b(exist|found|there|"
                                      "anywhere|match|seen|located)\b|"
                                      r"\bdose?n'?t exist\b|"
                                      r"\bnothing (matches|found|exists)\b",
                                      answer, re.I)):
                    try:
                        verified, v_calls = _local_chat(
                            desk, system,
                            messages + [{"role": "user",
                                         "content": "Before you claim "
                                         "something does not exist, run a "
                                         "tool (find_files, then list_dir on "
                                         "any near-miss folders) to verify. "
                                         "Then answer."}])
                        if v_calls or (verified and verified.strip() != answer.strip()):
                            # Re-enter the loop with the verification pass's
                            # output as this round's text.
                            if v_calls:
                                messages.append({
                                    "role": "assistant", "content": verified or None,
                                    "tool_calls": [
                                        {"id": c.get("id") or f"call_{i}",
                                         "type": "function",
                                         "function": {"name": c["name"],
                                                      "arguments": json.dumps(c["args"])}}
                                        for i, c in enumerate(v_calls)]})
                                for i, c in enumerate(v_calls):
                                    obs = _librarian_tool(desk, c["name"], c["args"])
                                    tools_run.append(c["name"])
                                    collected.append(obs)
                                    messages.append({"role": "tool",
                                                     "tool_call_id": c.get("id") or f"call_{i}",
                                                     "content": obs})
                                rounds += 1
                            answer = ""  # continue the while loop
                            break_flag = False
                        elif verified and verified.strip():
                            answer = verified
                            break_flag = True
                        else:
                            break_flag = True
                    except Exception:
                        break_flag = True
                else:
                    break_flag = True
                if break_flag:
                    break
            # Verbatim loop guard: a reply identical to the previous saved
            # answer means the model copied itself — one explicit regeneration
            # before that copy reaches Operator as an "answer".
            if answer and prior_answer and answer.strip() == prior_answer.strip():
                nudge = ("You repeated your previous reply word for word and "
                         "Operator wrote something new: \"" + text[:300] +
                         "\". Answer what he actually just wrote, in one or "
                         "two sentences. Do not reuse your previous reply.")
                try:
                    retry_text, _retry_calls = _local_chat(
                        desk, system,
                        messages + [{"role": "user", "content": nudge}])
                    if retry_text and retry_text.strip() != prior_answer.strip():
                        answer = retry_text
                except Exception:
                    pass
            if not answer and tools_run:
                # Loop ended (bound or rounds) on tool calls: one plain-answer
                # pass so the observations already run still reach Operator as words.
                text_out, _ = _local_chat(
                    desk, system,
                    messages + [{"role": "user",
                                 "content": "Answer Operator plainly in one short "
                                            "paragraph from what you found. No tools."}])
                answer = text_out
            degraded = not answer
            if degraded:
                _note_model_error(desk, "librarian chat degraded")
                answer = _grounded_fallback(desk, text, collected)
            HISTORY["librarian"].extend(("User: " + text[:TURN_TEXT_CAP],
                                         "Librarian: " + answer[:TURN_TEXT_CAP]))
            folio_id = _remember(desk, "librarian", text, answer, degraded=degraded)
            _persist_turn("librarian", text, answer, folio_id=folio_id)
        # Honesty rule: the trace must not claim a real answer when the
        # model never produced one — a fallback reported as "answered
        # directly (local model)" is the library lying to itself.
        if degraded:
            explanation = ("The local model did not answer; the fallback was "
                           "grounded in the Library's own records."
                           + (f" Tools already run: {', '.join(tools_run)}." if tools_run else ""))
        elif tools_run:
            explanation = ("The Librarian answered directly (local model) after "
                           "running: " + ", ".join(tools_run) + ".")
        else:
            explanation = "The Librarian answered directly in the office chat (local model)."
        return {"final_answer": answer,
                "folio_id": folio_id,
                "panel_trace": [_trace("librarian", "chat", explanation,
                                       {"answer": answer[:400],
                                        "degraded": degraded,
                                        "tools_run": tools_run}, {"input": text})]}
    work, text, chat_only = request_mode(text.strip(), force)
    if not text:
        return {"final_answer": "What should the Librarian work on?" if work
                else "What would you like to talk about?"}
    if work:
        return submit(desk, text, owner, key)
    low = "" if chat_only else text.lower().rstrip("?.!")
    if low in ("model status", "panel models", "list models", "model assignments"):
        from .audits import summary
        answer = summary(desk)
        return {"final_answer": answer,
                "panel_trace": [_trace("audits", "summary",
                                       "Jarvis answered a model-status question from the audits summary.",
                                       {"answer": str(answer)[:400]}, {"input": text})]}
    if low in ("test models", "refresh models", "benchmark models", "refresh model catalog"):
        from .audits import refresh
        result = refresh(desk)
        return {**result,
                "panel_trace": [_trace("audits", "refresh",
                                       "Jarvis refreshed/benchmarked the model catalog on request.",
                                       {"result": str(result.get("final_answer", ""))[:400]}, {"input": text})]}
    if low in ("status", "work status", "what are you working on", "what is the librarian doing"):
        last = next((j for j in reversed(desk.jobs()) if j["owner"] == owner and j["result"]), None)
        report = str(last["result"]["final_answer"])[:700] if last else ""
        answer = f"{desk.phase}. {report}".strip()
        return {"final_answer": answer,
                "panel_trace": [_trace("desk", "status",
                                       "Jarvis reported the Desk phase and the owner's last completed job.",
                                       {"phase": desk.phase, "report": report[:400]}, {"input": text})]}
    if low in ("pause autonomy", "resume autonomy", "pause idle work", "resume idle work"):
        desk.pause(low.startswith("pause"))
        answer = ("Idle work paused after the current job." if low.startswith("pause")
                  else "Idle work resumed.")
        return {"final_answer": answer,
                "panel_trace": [_trace("desk", "pause" if low.startswith("pause") else "resume",
                                       "Jarvis toggled idle autonomy at the user's request.",
                                       {"answer": answer}, {"input": text})]}
    # Jarvis tool loop (Operator, 2026-12-21): Jarvis gets the same real tools as
    # the Librarian — search, files, shell, Studio sessions, panels — minus the
    # right to alter the Library or its code. He runs them directly in this turn
    # and answers from the real results, exactly like the Librarian lane.
    folio_id = None
    tools_run = []
    collected: list = []
    with LOCK:
        system = _jarvis_system()
        messages = []
        for item in list(HISTORY[owner])[-8:]:
            s = str(item)
            if s.startswith("User: "):
                messages.append({"role": "user", "content": s[6:]})
            elif s.startswith("Concierge: ") or s.startswith("Jarvis: "):
                messages.append({"role": "assistant", "content": s.split(": ", 1)[1]})
        messages.append({"role": "user", "content": text})
        answer = ""
        rounds = 0
        _call_seen: dict = {}
        _loop_start = time.monotonic()
        while TOOL_MAX_ROUNDS <= 0 or rounds < TOOL_MAX_ROUNDS:
            if time.monotonic() - _loop_start > TOOL_BUDGET_S:
                messages.append({"role": "user",
                                 "content": "You have been working this too long "
                                            "without converging. Stop calling tools; "
                                            "answer Operator plainly from what you already found."})
                try:
                    plain, _pc = _local_chat(desk, system, messages)
                except Exception:
                    plain = ""
                if plain and plain.strip():
                    answer = plain
                break
            text_out, calls = _local_chat(desk, system, messages, tools=JARVIS_TOOL_SCHEMAS)
            if not text_out and not calls:
                time.sleep(1.0)
                text_out, calls = _local_chat(desk, system, messages, tools=JARVIS_TOOL_SCHEMAS)
                if not text_out and not calls:
                    break
            if calls:
                _sig = json.dumps([(c.get("name"), c.get("args")) for c in calls],
                                  sort_keys=True, default=str)
                _call_seen[_sig] = _call_seen.get(_sig, 0) + 1
                for _c in calls:
                    _nm = str(_c.get("name") or "")
                    if _nm:
                        _call_seen["name:" + _nm] = _call_seen.get("name:" + _nm, 0) + 1
                        if _call_seen["name:" + _nm] >= 4:
                            _sig = "name:" + _nm
                            break
                else:
                    _sig = _sig
                if _call_seen[_sig] >= 3:
                    messages.append({"role": "user",
                                     "content": "You ran the same tool call three "
                                                "times with no new information. Stop "
                                                "calling tools; answer Operator plainly "
                                                "from what you already found."})
                    try:
                        plain, _pc = _local_chat(desk, system, messages)
                    except Exception:
                        plain = ""
                    if plain and plain.strip():
                        answer = plain
                    break
                messages.append({
                    "role": "assistant", "content": text_out or None,
                    "tool_calls": [
                        {"id": c.get("id") or f"call_{i}", "type": "function",
                         "function": {"name": c["name"],
                                      "arguments": json.dumps(c["args"])}}
                        for i, c in enumerate(calls)]})
                for i, c in enumerate(calls):
                    obs = _jarvis_tool(desk, c["name"], c["args"])
                    tools_run.append(c["name"])
                    collected.append(obs)
                    messages.append({"role": "tool",
                                     "tool_call_id": c.get("id") or f"call_{i}",
                                     "content": obs})
                total = sum(len(str(m.get("content") or "")) for m in messages)
                if total > CHAT_CONTEXT_CAP:
                    tool_idx = [i for i, m in enumerate(messages) if m.get("role") == "tool"]
                    for i in tool_idx[:-4]:
                        body = str(messages[i].get("content") or "")
                        if len(body) > 140:
                            messages[i]["content"] = (body[:110]
                                                      + " …[earlier observation trimmed]")
                rounds += 1
                continue
            # No tool requested: this is Jarvis's answer.
            answer = text_out
            m = re.search(r"\bWORK:\s*(.+)", answer, re.I)
            if m and m.group(1).strip():
                return submit(desk, m.group(1).strip(), owner, key)
            # Listing guard (Operator, 2026-12-21): Jarvis answered "the entries
            # directory contains 15 files: entry_20261220T184749Z.json ..."
            # with zero tools — every name invented from conversation memory
            # (real names are entry_20261215_... style). A contents claim with
            # no tool this turn gets one forced verification pass; the answer
            # must come from what the tool returns.
            if answer and not tools_run and _LISTING_CLAIM.search(answer):
                messages.append({"role": "user",
                                 "content": "You described Library contents "
                                            "without calling a tool. Call "
                                            "list_dir or find_files NOW, then "
                                            "answer with the real names the "
                                            "tool returns."})
                verified, v_calls = _local_chat(desk, system, messages,
                                               tools=JARVIS_TOOL_SCHEMAS)
                if v_calls:
                    messages.append({
                        "role": "assistant", "content": verified or None,
                        "tool_calls": [
                            {"id": c.get("id") or f"call_{i}", "type": "function",
                             "function": {"name": c["name"],
                                          "arguments": json.dumps(c["args"])}}
                            for i, c in enumerate(v_calls)]})
                    for i, c in enumerate(v_calls):
                        obs = _jarvis_tool(desk, c["name"], c["args"])
                        tools_run.append(c["name"])
                        collected.append(obs)
                        messages.append({"role": "tool",
                                         "tool_call_id": c.get("id") or f"call_{i}",
                                         "content": obs})
                    answer = ""  # loop continues; next pass answers from the tool result
                    continue
                if verified and verified.strip() and verified.strip() != answer.strip():
                    answer = verified
            break
        if not answer and tools_run:
            text_out, _ = _local_chat(
                desk, system,
                messages + [{"role": "user",
                             "content": "Answer Operator plainly in one short "
                                        "paragraph from what you found. No tools."}])
            answer = text_out
        degraded = not answer
        if degraded:
            # Google Live / local model unreachable: honest fallback.
            _note_model_error(desk, "jarvis tool lane degraded")
            answer = _grounded_fallback(desk, text, collected)
        HISTORY[owner].extend(("User: " + text[:TURN_TEXT_CAP], "Concierge: " + answer[:TURN_TEXT_CAP]))
        folio_id = _remember(desk, owner, text, answer)
        _persist_turn(owner, text, answer, folio_id=folio_id)
    if tools_run:
        explanation = ("Concierge answered directly after running: "
                       + ", ".join(tools_run) + ".")
    else:
        explanation = "Concierge answered on the conversation lane (no tool dispatched)."
    return {"final_answer": answer,
            "folio_id": folio_id,
            "panel_trace": [_trace("jarvis", "chat", explanation,
                                   {"answer": answer[:400],
                                    "tools_run": tools_run}, {"input": text})]}


def submit(desk, text, owner, key):
    job = desk.enqueue(text, owner, key=key)
    # A4: work Jarvis assigns to the Librarian lands in the verification
    # queue; the heartbeat tend pass weighs it against the job's evidence.
    vq = getattr(desk, "verification", None)
    if vq is not None and job.get("status") != "done":
        try:
            vq.submit(text, submitted_by=owner or "jarvis", job_id=job["id"])
        except Exception:
            pass  # a verification filing failure must never lose the job
    pre_status = job.get("status")
    # Office chat waits (bounded) for the REAL result instead of echoing the
    # canned "I've sent that to the Librarian" filler (Operator, 2026-12-18: the
    # filler hid both the verified answer and silent job failures).
    progress = []
    live = getattr(desk, "wait_job_live", None) if owner == "librarian" else None
    if owner == "librarian" and pre_status in ("queued", "dispatched", "working"):
        try:
            wait_s = float(os.environ.get("LIBRARY_LIBRARIAN_CHAT_WAIT_S", "180"))
        except ValueError:
            wait_s = 180.0
        if live:
            try:
                job, live_info = live(job["id"], timeout=wait_s) or (job, {})
                if isinstance(live_info, dict):
                    progress = [str(live_info.get("phase") or "")]
                    progress += [str(e) for e in (live_info.get("evidence") or [])]
                else:
                    progress = [str(live_info)]
            except Exception:
                job = getattr(desk, "wait_job", lambda *_a, **_k: None)(job["id"], timeout=wait_s) or job
        else:
            waiter = getattr(desk, "wait_job", None)
            if waiter:
                try:
                    job = waiter(job["id"], timeout=wait_s) or job
                except Exception:
                    pass
    status = job.get("status")
    result = job.get("result") or {}
    if isinstance(result.get("evidence_files"), list):
        progress = [str(e) for e in result["evidence_files"]] + progress
    folio_id = None
    if status == "done" and pre_status == "done":
        message = "That work already completed. I've kept the earlier result."
    elif status == "done":
        answer = str(result.get("final_answer") or "").strip()
        message = answer or "The work completed, but produced no text — check the folio."
    elif status == "failed":
        message = ("That work did not complete: "
                   + str(result.get("final_answer") or "unknown failure"))
    elif job.get("retry_of"):
        message = ("That earlier attempt ended without completing, so I've "
                   "sent it to the Librarian again. We can keep talking.")
    elif status == "expired":
        message = "That work expired before it ran — resubmit it if you still want it."
    else:
        message = ("That work is still running ("
                   + str(getattr(desk, "phase", "") or status) + ") — "
                   "the result will be filed as a folio when it lands.")
    if owner == "librarian":
        # The exchange is part of the conversation: file it like any other
        # turn so its drawer history and the ledger both carry it.
        degraded = status != "done"
        if degraded:
            _note_model_error(desk, "librarian work job " + str(status))
        folio_id = _remember(desk, "librarian", text, message, degraded=degraded)
        _persist_turn("librarian", text, message, folio_id=folio_id)
        with LOCK:
            HISTORY["librarian"].extend(("User: " + text[:TURN_TEXT_CAP],
                                         "Librarian: " + message[:TURN_TEXT_CAP]))
    who = "librarian" if owner == "librarian" else "jarvis"
    return {"job": job["id"], "final_answer": message, "folio_id": folio_id,
            "progress": progress,
            "panel_trace": [
                _trace(who, "route_work",
                       "The work was submitted to the Librarian's queue"
                       + (" and the chat waited for its real outcome." if owner == "librarian"
                          else "."),
                       {"answer": message[:400], "status": status}, {"input": text}),
                _trace("librarian", "enqueue_job",
                       "The Desk enqueued the job for the Librarian; "
                       + ("the outcome above is the job's own result."
                          if owner == "librarian" else "it runs async and reports back."),
                       {"job": job["id"], "status": status,
                        "retry_of": job.get("retry_of") or None}, {"input": text})]}
