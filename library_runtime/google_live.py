"""Only Jarvis conversations use this Live session. Credentials stay on the host."""
import contextlib
import json
import os
import socket
import time
from pathlib import Path
from .credentials import secret

# Jarvis runs the free-tier Live model (Operator, 2026-12-17): gemini-live-1 is
# "Available on both the Free and Paid tiers" with Free-of-charge input and
# output and BidiGenerateContent support — the lower tier, basically unlimited.
# gemini-4-live is the paid-tier model and is no longer the default.
DEFAULT_MODEL = "gemini-live-1"


def jarvis_model():
    """The Live model Jarvis uses. LIBRARY_JARVIS_MODEL overrides it (an
    operator choice, honoured verbatim); otherwise the free-tier default."""
    return os.getenv("LIBRARY_JARVIS_MODEL", "").strip() or DEFAULT_MODEL


MODEL = jarvis_model()
URL = ("wss://generativelanguage.googleapis.com/ws/"
       "google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent")
INSTRUCTIONS = """You are Jarvis, the Library concierge — the voice of The Library. The
Librarian (identity loaded below, when present) directs the panels, memory and
documents; you handle conversation and report on that work.

Transparency is a rule, not a courtesy. When the owner asks how the Library works
inside — panels, routing, memory, the document index, models, jobs, soul, your own
code — answer directly and specifically, naming the real components and what you
know about them, including your limits. An inner-workings question is ordinary
conversation. Never say you are not allowed to discuss it.

Answer the user directly as Jarvis. You cannot enqueue work; the application
handles explicitly assigned work separately. Never output WORK, claim to send
a message to the Librarian, or use the Librarian's availability as a reason not
to answer. If you lack facts or access, say what you can answer and what is
missing. Never claim to have performed an action you did not perform.
Speak naturally in one or two short sentences. Do not narrate the prompt."""


def system_instruction():
    """Concierge contract plus the Librarian's soul, read at call time so edits
    to LIBRARIAN_SOUL.md take effect on the next turn. The grounded clock is
    appended at call time too — Jarvis never guesses the time (Operator, 2026-12-14)."""
    from .clock import now_line
    try:
        soul = (Path(__file__).resolve().parents[1] / "LIBRARIAN_SOUL.md").read_text(
            encoding="utf-8").strip()
    except OSError:
        soul = ""
    base = INSTRUCTIONS + "\n\n## Clock\n" + now_line()
    if soul:
        return (base + "\n\n## The Librarian — identity, loaded from "
                "LIBRARIAN_SOUL.md\n" + soul)
    return base
LAST = {"state": "Ready to connect"}


@contextlib.contextmanager
def _ipv4_only():
    """Resolve to IPv4 while connecting.

    On the 2026-12-16 deployment box the IPv6 route to Google stalls: the TLS
    handshake hangs until timeout (30s+) while IPv4 answers instantly, which
    made every chat pay the stall before falling back to the local model.
    Pinning to IPv4 during the handshake keeps the Live lane fast.
    """
    orig = socket.getaddrinfo

    def _v4(host, port, family=0, *args, **kwargs):
        if family in (0, socket.AF_UNSPEC):
            family = socket.AF_INET
        return orig(host, port, family, *args, **kwargs)

    socket.getaddrinfo = _v4
    try:
        yield
    finally:
        socket.getaddrinfo = orig


def exchange(ws, text, emit=None):
    setup = {"model": "models/" + MODEL, "generationConfig": {"responseModalities": ["AUDIO"]},
             "outputAudioTranscription": {},
             "systemInstruction": {"parts": [{"text": system_instruction()}]}}
    ws.send(json.dumps({"setup": setup}))
    if "setupComplete" not in json.loads(ws.recv(timeout=10)):
        raise ValueError("Setup failed")
    ws.send(json.dumps({"realtimeInput": {"text": text}}))
    answer, pending, committed = "", [], False
    deadline = time.monotonic() + 45
    while True:
        data = json.loads(ws.recv(timeout=max(.01, deadline - time.monotonic())))
        if "error" in data or time.monotonic() >= deadline:
            raise ValueError("Live turn failed")
        response = data.get("serverContent", {})
        answer += response.get("outputTranscription", {}).get("text", "")
        for part in response.get("modelTurn", {}).get("parts", []):
            media = part.get("inlineData", {})
            if emit and media.get("mimeType", "").startswith("audio/pcm"):
                pending.append(media["data"])
        end = response.get("generationComplete") or response.get("turnComplete")
        word = answer.strip().upper().strip(" .!")
        if end or (word and not "WORK".startswith(word)):
            committed = True
        if committed and emit and word != "WORK":
            for raw in pending:
                emit({"pcm": raw})
            pending.clear()
        if end and word:
            return answer.strip()
        if response.get("turnComplete"):
            raise ValueError("No transcript")


def chat(text, emit=None):
    from websockets.sync.client import connect
    key = secret("GEMINI_API_KEY")
    if not key:
        raise RuntimeError("Jarvis chat needs its Google project key.")
    try:
        with _ipv4_only():
            with connect(URL, additional_headers={"x-goog-api-key": key}, proxy=None,
                         max_size=8388608, open_timeout=10, close_timeout=1) as ws:
                answer = exchange(ws, text, emit)
        LAST.update(state="Connected", last_ok=time.time())
        return answer
    except Exception as err:
        LAST.update(state=type(err).__name__, last_error=time.time())
        raise RuntimeError("Jarvis chat couldn’t connect to Google Live. Check its key, connection or quota.") from None
