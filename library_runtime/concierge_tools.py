"""The Librarian's hands: tool schemas, guarded file access, and every
tool executor the chat lanes can call (search, files, shell, Studio
sessions, box fetches, web, panels).

Split out of concierge.py on 2026-12-24. The Jarvis lane (concierge_jarvis)
reuses these executors behind its write gating.
"""
import json
import os
import re
import time
from collections import defaultdict
from pathlib import Path

TOOL_OBS_CAP = 1400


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

_SMALLTALK_WORDS_FALLBACK = ["hello", "hey", "hi", "greeting", "how are you", "thank you", "thanks"]


def _conversational_words() -> list:
    """Greeting/small-talk words from config/routing_rules.json (shared with
    the router so both lanes agree on what counts as small talk)."""
    try:
        cfg = json.loads((Path(_library_root()) / "config" / "routing_rules.json").read_text(encoding="utf-8"))
        words = (cfg.get("rules") or {}).get("conversational") or []
        if words:
            return [str(w).lower() for w in words]
    except Exception:
        pass
    return list(_SMALLTALK_WORDS_FALLBACK)


def _is_smalltalk(text: str) -> bool:
    """True for pure greetings/small talk with no task content.

    Operator, 2026-12-24: a 'hi' must never spawn investigation streams or a
    keyword-search dump of $HOME. Same shape as the router's conversational
    gate: whole-word match, no '?', at most a few words."""
    t = (text or "").strip().lower()
    if not t or "?" in t:
        return False
    words = re.findall(r"\b\w+\b", t)
    if len(words) > 6:
        return False
    return any(_greeting_hit(w, t) for w in _conversational_words())


def _greeting_hit(word: str, text: str) -> bool:
    """Whole-word match, but 4+ letter greetings also accept suffixes so
    'Greetings :))' counts as a greeting ('greetings' != 'greeting' under
    plain \\b\\b). Short words like 'hi' stay exact so 'high' never matches."""
    w = re.escape(word)
    pat = rf"\b{w}\b" if len(word) <= 3 else rf"\b{w}\w*\b"
    return re.search(pat, text) is not None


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


def _provider_configured() -> bool:
    """True when ANY model source is set up: an OpenAI-compatible endpoint,
    a Gemini API key, or a saved provider key from onboarding. Used to keep
    the no-model degraded turn honest-but-helpful for a fresh install
    instead of dumping Library internals at a first-time visitor."""
    try:
        from library_runtime.model_defaults import compatible_base_url
        if compatible_base_url():
            return True
    except Exception:
        pass
    try:
        from .credentials import secret
        if str(secret("GEMINI_API_KEY") or "").strip():
            return True
    except Exception:
        pass
    try:
        from . import setup as _setup
        keys = _setup.load().get("provider_keys") or {}
        if any(str(v or "").strip() for v in keys.values()):
            return True
    except Exception:
        pass
    return False


def _grounded_fallback(desk, text, collected=None):
    """Model unreachable: answer from the Library's own records instead of stalling.

    Operator asked for library work/files while Studio was down — a degraded turn
    should still hand him what the stacks actually hold, honestly labelled:
    shelf hits (title + citation), real file paths, and recent folios/letters.

    With NO model source configured at all (fresh install), the stacks dump
    reads like debugging output to a new visitor — answer with plain setup
    guidance instead. The dump stays for the configured-but-down case.
    """
    # Operator, 2026-12-24 (post-mortem of the 'Greetings :))' session): a
    # degraded turn on small talk or on a synthetic stream directive must NOT
    # dump keyword-search results from $HOME — the 19:05 run answered 'hi'
    # with find_files hits for 'acknowledge'/'greeting' across unrelated
    # repos. Small talk gets the polite offer; stream directives get an
    # honest skip. The stacks dump stays for real task queries with the
    # model down.
    text_s = (text or "").strip()
    if text_s.lower().startswith("[stream:"):
        return ("Model lane unreachable — skipping this synthetic stream "
                "directive instead of degrading to a filesystem keyword search.")
    if _is_smalltalk(text_s):
        return ("Hello! I'm the Librarian — how may I assist you? "
                "(My model lane is briefly unreachable, so I'm not doing "
                "stack work right now.)")
    if not _provider_configured():
        return ("I don't have a model to speak with yet — no model provider is "
                "configured on this install. Finish setup (or open Settings) and "
                "connect one: a Google API key for the Concierge, or an "
                "OpenAI-compatible endpoint — Ollama, LM Studio, or any /v1 URL — "
                "for the Librarian. Once that's done I can answer properly.")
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

