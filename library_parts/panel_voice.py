"""The voice panel — the Librarian's made voice (item 7).

Kokoro-82M blend `af_heart`+`am_adam` (50/50, speed 0.9, list-stretching
shaping) served by audio.cpp `kokoro_tts` on CPU; Piper Ryan is the
never-fail fallback. See library_runtime/voice.py and voice-lab/VOICE.md.

Actions:
- status  backend, blend, speed, server/model presence, fallback record
- speak   synthesize text in the made voice; returns backend, byte count,
          sha256 prefix and WAV duration (the audio itself plays on the
          concierge lane via POST /api/jarvis/speech)
"""
import hashlib
import io
import wave
from typing import Any, Dict, Optional

from library_parts.panel_base import BasePanel

from library_runtime import voice as voice_lib


class VoicePanel(BasePanel):
    def __init__(self, memory=None, gateway=None):
        super().__init__(
            panel_id="voice",
            name="Voice Panel",
            description="The Librarian's made voice: Kokoro af_heart+am_adam "
                        "50/50 blend at speed 0.9 via audio.cpp kokoro_tts "
                        "(CPU), enumerated lists stretched with commas. "
                        "Piper Ryan remains the never-fail fallback.",
            capabilities=["voice_status", "voice_speak"],
        )
        self.memory = memory
        self.gateway = gateway

    def execute(self, input_data: Dict[str, Any], context: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        action = str(input_data.get("action", "status")).strip().lower()

        if action == "status":
            return self._ok("status", voice_lib.brief())

        if action == "speak":
            text = str(input_data.get("text") or
                       "I am Jarvis. I run on a primary-workstation primary-node, in Operator's office.")[:800]
            try:
                data = voice_lib.speak(text)
            except Exception as exc:  # noqa: BLE001 - panel reports, never raises
                return self._err("speak", f"{type(exc).__name__}: {exc}",
                                 extra=voice_lib.brief())
            duration = None
            try:
                with wave.open(io.BytesIO(data)) as wav:
                    duration = round(wav.getnframes() / wav.getframerate(), 2)
            except Exception:
                pass
            return self._ok("speak", {
                "backend": voice_lib._STATE["last_backend"],
                "voice": voice_lib.KOKORO_VOICE,
                "speed": voice_lib.kokoro_speed(),
                "bytes": len(data),
                "sha256": hashlib.sha256(data).hexdigest()[:16],
                "duration_sec": duration,
                "shaped_text": voice_lib.shape_for_speech(text),
                "status": voice_lib.brief(),
            })

        return self._err(action, "Unknown action. Actions: status, speak.")

    def _ok(self, action: str, data: Dict[str, Any]) -> Dict[str, Any]:
        return {"status": "success", "action": action, "result": data}

    def _err(self, action: str, message: str, extra: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        out = {"status": "error", "action": action, "error": message}
        if extra:
            out.update(extra)
        return out
