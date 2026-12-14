"""Desktop speech. Local recognition, Google Live chat audio, local report playback.

Report playback voice (item 7, 2026-12-14): the made voice from voice-lab —
Kokoro-82M, `af_heart`+`am_adam` 50/50 blend, speed 0.9, enumerated lists
stretched with commas — served by Unsloth's audio.cpp (`kokoro_tts`) on CPU
at 127.0.0.1:8199. This replaces the stock Piper Ryan default on the
concierge lane (`POST /api/jarvis/speech`). Piper stays as the never-fail
fallback: if the Kokoro server/binary/model is unavailable, `speak()` degrades
to Piper Ryan instead of erroring, and records the failure in `brief()`.
Force a backend with LIBRARY_VOICE_BACKEND=piper|kokoro.
"""
import asyncio
import http.client
import json
import os
import re
import subprocess
import threading
import time
from functools import lru_cache
from pathlib import Path

from fastapi import WebSocket, WebSocketDisconnect
from fastapi.responses import Response

# The made voice (voice-lab/VOICE.md): androgynous middle of the Kokoro
# heart<->adam axis. audio.cpp takes the blend as a single "+"-joined
# voice_id (equal weights; weighted syntax is rejected by the server).
KOKORO_VOICE = "af_heart+am_adam"
KOKORO_MODEL_ID = "librarian-kokoro"
_STATE = {"last_error": None, "fallbacks": 0, "last_backend": None, "ok": 0}
_lock = threading.Lock()
_proc = None
_brief_cache = {"at": 0.0, "data": None}


def audio_home():
    return Path(os.getenv("LIBRARY_VOICE_DIR", "~/.local/share/the-library")).expanduser()


def kokoro_speed():
    try:
        return float(os.getenv("LIBRARY_KOKORO_SPEED", "0.9"))
    except ValueError:
        return 0.9


def kokoro_port():
    try:
        return int(os.getenv("LIBRARY_KOKORO_PORT", "8199"))
    except ValueError:
        return 8199


def kokoro_binary():
    return Path(os.getenv("LIBRARY_AUDIOCPP_BIN",
                          "~/.unsloth/audio.cpp/audiocpp_server")).expanduser()


def kokoro_model():
    return Path(os.getenv("LIBRARY_KOKORO_MODEL",
                          str(audio_home() / "kokoro" / "kokoro-82m-q8_0.gguf"))).expanduser()


def voice_backend():
    return os.getenv("LIBRARY_VOICE_BACKEND", "kokoro").strip().lower()


def shape_for_speech(text):
    """Voice-lab delivery shaping: stretch enumerated lists so they are not
    read robotic-fast. Bullet/pipe/semicolon separated items become
    comma-separated clauses; newlines collapse to spaces."""
    text = str(text or "")
    text = re.sub(r"\s*\n\s*[-•*]\s*", ", ", text)
    text = text.replace("\n", " ")
    text = text.replace(" | ", ", ").replace(";", ",")
    text = re.sub(r"\s+", " ", text).strip()
    text = re.sub(r"\s+,", ",", text)
    text = re.sub(r",\s*,+", ", ", text)
    return text


# ---------------------------------------------------------------- Kokoro ----

def _cuda13_libdir():
    """audiocpp_server is a CUDA13 build: it needs libcublas.so.13 on the
    loader path even when running the CPU backend."""
    override = os.getenv("LIBRARY_AUDIOCPP_LIBDIR", "").strip()
    candidates = [override,
                  str(Path.home() / ".unsloth/studio/unsloth_studio/lib/python3.13/"
                                    "site-packages/nvidia/cu13/lib"),
                  str(Path.home() / ".local/lib/ollama/cuda_v13")]
    for cand in candidates:
        if cand and (Path(cand) / "libcublas.so.13").exists():
            return cand
    return ""


def _http(method, path, body=None, timeout=5):
    """http.client to loopback directly (urllib would route via HTTP_PROXY)."""
    conn = http.client.HTTPConnection("127.0.0.1", kokoro_port(), timeout=timeout)
    try:
        payload = json.dumps(body) if body is not None else None
        headers = {"Content-Type": "application/json"} if payload else {}
        conn.request(method, path, body=payload, headers=headers)
        resp = conn.getresponse()
        return resp.status, resp.read()
    finally:
        conn.close()


def _server_healthy():
    try:
        status, data = _http("GET", "/health", timeout=2)
        if status != 200:
            return None
        health = json.loads(data)
        status, data = _http("GET", "/v1/models", timeout=2)
        ids = {str(m.get("id")) for m in json.loads(data).get("data") or []}
        if KOKORO_MODEL_ID not in ids:
            return None
        return health
    except Exception:
        return None


def _ensure_server():
    """Reuse a healthy Kokoro server on the port, else spawn audiocpp_server
    (CPU backend — the 3090 stays free for the Librarian brain) and wait."""
    global _proc
    if _server_healthy() is not None:
        return True
    binary, model = kokoro_binary(), kokoro_model()
    if not binary.exists():
        raise RuntimeError(f"audio.cpp binary missing: {binary}")
    if not model.exists():
        raise RuntimeError(f"Kokoro GGUF missing: {model}")
    with _lock:
        if _proc is not None and _proc.poll() is None and _server_healthy() is not None:
            return True
        server_dir = audio_home() / "kokoro" / "server"
        server_dir.mkdir(parents=True, exist_ok=True)
        config = {"host": "127.0.0.1", "port": kokoro_port(), "backend": "cpu",
                  "lazy_load": False, "max_loaded_models": 1, "busy_timeout_ms": 0,
                  "models": [{"id": KOKORO_MODEL_ID, "family": "kokoro_tts",
                              "path": str(model), "task": "tts", "mode": "offline"}]}
        config_path = server_dir / "server.json"
        config_path.write_text(json.dumps(config), encoding="utf-8")
        env = dict(os.environ)
        libdir = _cuda13_libdir()
        parts = [str(binary.parent)] + ([libdir] if libdir else []) + \
                [p for p in env.get("LD_LIBRARY_PATH", "").split(os.pathsep) if p]
        env["LD_LIBRARY_PATH"] = os.pathsep.join(dict.fromkeys(parts))
        threads = os.getenv("LIBRARY_KOKORO_THREADS", "8").strip()
        cmd = [str(binary), "--config", str(config_path), "--no-ui"]
        if threads:
            cmd += ["--threads", threads]
        log = open(server_dir / "server.log", "ab")
        _proc = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT,
                                 stdin=subprocess.DEVNULL, env=env,
                                 start_new_session=True)
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            if _proc.poll() is not None:
                tail = ""
                try:
                    tail = (server_dir / "server.log").read_bytes()[-600:].decode("utf-8", "replace")
                except OSError:
                    pass
                raise RuntimeError(f"audiocpp_server exited rc={_proc.poll()}: {tail.strip()}")
            if _server_healthy() is not None:
                return True
            time.sleep(0.5)
        raise RuntimeError("audiocpp_server did not become healthy in 60s")


def _post_speech(text):
    status, data = _http("POST", "/v1/audio/speech",
                         {"model": KOKORO_MODEL_ID, "input": text,
                          "options": {"voice_id": KOKORO_VOICE, "speed": kokoro_speed()}},
                         timeout=60)
    if status != 200:
        raise RuntimeError(f"Kokoro speech HTTP {status}: {data[:200]!r}")
    return data


def kokoro_speak(text):
    _ensure_server()
    data = _post_speech(shape_for_speech(text))
    if not data.startswith(b"RIFF"):
        raise ValueError("Kokoro returned no wave audio")
    return data


# ----------------------------------------------------------------- Piper ----

def piper_speak(text):
    piper = os.getenv("LIBRARY_PIPER", str(Path.home() / ".local/bin/piper"))
    voice = os.getenv("LIBRARY_VOICE", str(audio_home() / "en_US-ryan-medium.onnx"))
    data = subprocess.run([piper, "--model", voice, "--output_file", "-"], text=False,
                          input=text.encode(), capture_output=True, check=True, timeout=45).stdout
    if not data.startswith(b"RIFF"):
        raise ValueError("Piper returned no wave audio")
    return data


def speak(text):
    """Concierge report playback. Kokoro blend first; Piper Ryan is the
    never-fail fallback (recorded, never silent)."""
    if voice_backend() != "piper":
        try:
            data = kokoro_speak(text)
            _STATE.update(last_backend="kokoro", ok=_STATE["ok"] + 1)
            return data
        except Exception as exc:  # noqa: BLE001 - degrade, don't fail speech
            _STATE.update(last_error=f"{type(exc).__name__}: {exc}",
                          fallbacks=_STATE["fallbacks"] + 1)
    data = piper_speak(text)
    _STATE.update(last_backend="piper")
    return data


def brief():
    """Cheap, cached status for /api/jarvis/status + the voice panel."""
    now = time.monotonic()
    if _brief_cache["data"] is not None and now - _brief_cache["at"] < 5:
        return _brief_cache["data"]
    health = _server_healthy() if voice_backend() != "piper" else None
    data = {
        "backend_configured": voice_backend(),
        "backend_last": _STATE["last_backend"],
        "voice": KOKORO_VOICE,
        "speed": kokoro_speed(),
        "kokoro_binary": str(kokoro_binary()),
        "kokoro_binary_present": kokoro_binary().exists(),
        "kokoro_model": str(kokoro_model()),
        "kokoro_model_present": kokoro_model().exists(),
        "kokoro_port": kokoro_port(),
        "kokoro_server": None if health is None else {
            "status": health.get("status"), "backend": health.get("backend"),
            "version": health.get("version")},
        "last_error": _STATE["last_error"],
        "fallbacks": _STATE["fallbacks"],
        "spoken_ok": _STATE["ok"],
    }
    _brief_cache.update(at=now, data=data)
    return data


@lru_cache(maxsize=1)
def speech_model():
    from vosk import Model, SetLogLevel
    SetLogLevel(-1)
    return Model(str(audio_home() / "vosk-model-small-en-us-0.15"))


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
                        headers={"Cache-Control": "no-store",
                                 "X-Voice-Backend": str(_STATE["last_backend"] or "unknown")})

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
