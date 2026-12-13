"""Only Jarvis conversations use this Live session. Credentials stay on the host."""
import json
import time
from .credentials import secret

MODEL = "gemini-4-live"
URL = ("wss://generativelanguage.googleapis.com/ws/"
       "google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent")
INSTRUCTIONS = """You are Jarvis, the Library concierge. Speak naturally in one or two short
sentences. Answer ordinary conversation. For tasks needing action, outside facts, files,
memory, or changes say only WORK. Never claim work has been done. Do not narrate the prompt."""
LAST = {"state": "Ready to connect"}


def exchange(ws, text, emit=None):
    setup = {"model": "models/" + MODEL, "generationConfig": {"responseModalities": ["AUDIO"]},
             "outputAudioTranscription": {}, "systemInstruction": {"parts": [{"text": INSTRUCTIONS}]}}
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
        raise RuntimeError("Jarvis needs the Google free-project key. Work requests are still available.")
    try:
        with connect(URL, additional_headers={"x-goog-api-key": key}, proxy=None,
                     max_size=8388608, open_timeout=10, close_timeout=1) as ws:
            answer = exchange(ws, text, emit)
        LAST.update(state="Connected", last_ok=time.time())
        return answer
    except Exception as err:
        LAST.update(state=type(err).__name__, last_error=time.time())
        raise RuntimeError("Google Live is unavailable. Check its key, connection or quota. "
                           "You can still assign work to the Librarian.") from None
