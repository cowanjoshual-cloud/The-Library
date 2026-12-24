"""The Jarvis (Concierge) tool lane: the same hands as the Librarian's
minus the right to alter the Library or its code (Operator, 2026-12-21).

Split out of concierge.py on 2026-12-24. Write gating (_jarvis_write_allowed,
_jarvis_shell_write_blocked) protects the Library root; everything outside
it is fair game for Jarvis.
"""
import os
import re
from pathlib import Path

from .concierge_prompts import honesty_block
from .concierge_tools import _clip, _guard_path, _librarian_tool, _library_root


# Paths Jarvis may not alter — the Library's own files and the Librarian's code.
_JARVIS_READONLY_DIRS = ("library", "library_runtime", "library_parts", "desk",
                         "live_panels", "tests", "tools", "scripts", "config",
                         "deploy", "evals", "annex", "sessions")
_JARVIS_READONLY_FILES = ("EVOLUTION.md", "LIBRARIAN_SOUL.md", "LIBRARIAN_SELF_GUIDE.md",
                          "REDESIGN_2026-12-19.md", "MEMORY_ARCHITECTURE.md",
                          "INFRASTRUCTURE.md", "README.md", "HANDOFF.md",
                          "main.py", "gui.py", "gateway.py", "librarian.py",
                          "memory.py", "memory_ledger.py", "soul.py", "server.ts")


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
    honesty = honesty_block()
    if honesty:
        base = base + "\n\n## Honesty / Honor / Integrity (Operator's tested prompt, 2026-12-19)\n" + honesty
    return base + "\n\n## Clock\n" + now_line()

