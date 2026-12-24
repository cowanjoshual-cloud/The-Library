"""Concierge prompt lane: handoff detection, the direct Google Live reply,
the honesty-prompt wiring, and the Librarian's system prompt.

Split out of concierge.py on 2026-12-24. The Jarvis system prompt lives in
concierge_jarvis (it carries the write-restriction rules); both lanes share
honesty_block() so the tested honesty prompt is wired in exactly one place.
"""
import re
from pathlib import Path

from .google_live import chat
from .concierge_tools import _boxes_registry, _library_root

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




def honesty_block():
    """The tested honesty prompt (config/system_prompt_honesty.md), verbatim.

    Operator measured this against general-chat-model on 2026-12-19; it was
    never connected before 2026-12-21. If the file is missing, return "" so
    callers degrade to their embedded base rules — never silently skip
    honesty. Extracts the verbatim prompt block between the ``` fences."""
    try:
        honesty = (Path(_library_root()) / "config" / "system_prompt_honesty.md").read_text(
            encoding="utf-8").strip()
        m = re.search(r"```\s*\n(.*?)```", honesty, re.S)
        return m.group(1).strip() if m else honesty
    except OSError:
        return ""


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
    honesty = honesty_block()
    if honesty:
        base = base + "\n\n## Honesty / Honor / Integrity (Operator's tested prompt, 2026-12-19)\n" + honesty
    try:
        _boxes = _boxes_registry()
        box_line = ("; ".join(f"{k} — {v.get('label', k)}" for k, v in _boxes.items())
                    if _boxes else "none registered yet")
    except Exception:
        box_line = "none registered yet"
    hands = (
        "\n\n## Where things live\n"
        f"- Library root: {_library_root()}\n"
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


