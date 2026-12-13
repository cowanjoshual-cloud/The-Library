"""Desktop speech. Local recognition, Google Live chat audio, local report playback."""
import asyncio
import json
import os
import subprocess
from functools import lru_cache
from pathlib import Path

from fastapi import WebSocket, WebSocketDisconnect
from fastapi.responses import Response


def audio_home():
    return Path(os.getenv("LIBRARY_VOICE_DIR", "~/.local/share/the-library")).expanduser()


@lru_cache(maxsize=1)
def speech_model():
    from vosk import Model, SetLogLevel
    SetLogLevel(-1)
    return Model(str(audio_home() / "vosk-model-small-en-us-0.15"))


def speak(text):
    piper = os.getenv("LIBRARY_PIPER", str(Path.home() / ".local/bin/piper"))
    voice = os.getenv("LIBRARY_VOICE", str(audio_home() / "en_US-ryan-medium.onnx"))
    data = subprocess.run([piper, "--model", voice, "--output_file", "-"], text=False,
                          input=text.encode(), capture_output=True, check=True, timeout=45).stdout
    if not data.startswith(b"RIFF"):
        raise ValueError("Piper returned no wave audio")
    return data


def mount(app, desk):
    @app.websocket("/api/jarvis/talk")
    async def talk(ws: WebSocket):
        from .concierge import respond
        if ws.headers.get("origin") != "http://" + ws.headers.get("host", ""):
            await ws.close(1008)
            return
        await ws.accept()
        try:
            data = await ws.receive_json()
            loop = asyncio.get_running_loop()

            def emit(frame):
                future = asyncio.run_coroutine_threadsafe(ws.send_json(frame), loop)
                future.result(timeout=5)

            result = await asyncio.to_thread(respond, desk, data["input"], force=data.get("work"), emit=emit)
            await ws.send_json(result)
        except WebSocketDisconnect:
            return
        except Exception:
            if ws.client_state.name == "CONNECTED":
                await ws.send_json({"error": "Google Live voice unavailable. Check service status."})
        finally:
            if ws.client_state.name == "CONNECTED":
                await ws.close()

    @app.post("/api/jarvis/speech")
    def speech(body: dict):
        return Response(speak(str(body["text"])[:800]), media_type="audio/wav",
                        headers={"Cache-Control": "no-store"})

    @app.websocket("/api/jarvis/listen")
    async def listen(ws: WebSocket):
        from vosk import KaldiRecognizer
        origin = ws.headers.get("origin")
        if origin and origin != "http://" + ws.headers.get("host", ""):
            await ws.close(1008)
            return
        await ws.accept()
        try:
            rec = KaldiRecognizer(await asyncio.to_thread(speech_model), 16000)
            await ws.send_json({"ready": True})
            last = ""
            while True:
                frame = await ws.receive_bytes()
                if not frame:
                    await ws.send_json(json.loads(rec.FinalResult()))
                    await ws.close()
                    return
                done = await asyncio.to_thread(rec.AcceptWaveform, frame)
                result = rec.Result() if done else rec.PartialResult()
                if done or result != last:
                    await ws.send_json(json.loads(result))
                    last = result
        except WebSocketDisconnect:
            return
