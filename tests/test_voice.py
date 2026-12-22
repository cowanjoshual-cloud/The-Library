"""Voice panel + made-voice speech lane (item 7).

Kokoro blend via audio.cpp is the default; Piper Ryan is the never-fail
fallback. These tests pin the request shape, the list-stretching delivery
shaping, the fallback recording, and the panel actions — no live server.
"""
import io
import wave

from library_runtime import voice


def _wav(seconds=0.5,rate=24000):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate)
        w.writeframes(b"\x00\x00" * int(seconds * rate))
    return buf.getvalue()


def test_shape_stretches_enumerated_lists():
    text = "The fleet: the greenhouse laptop; the home laptop; and me.\n- one\n- two | three"
    shaped = voice.shape_for_speech(text)
    assert ";" not in shaped and "|" not in shaped
    assert "greenhouse laptop, the home laptop, and me" in shaped
    assert "one, two, three" in shaped


def test_kokoro_request_shape(monkeypatch):
    seen = {}
    monkeypatch.setattr(voice, "_ensure_server", lambda: True)
    monkeypatch.setattr(voice, "_post_speech",
                        lambda text: seen.update(text=text) or _wav())
    data = voice.kokoro_speak("Jobs: build; test; ship.")
    assert data.startswith(b"RIFF")
    assert seen["text"] == "Jobs: build, test, ship."
    assert voice.KOKORO_VOICE == "af_heart+am_adam"
    assert voice.kokoro_speed() == 0.9


def test_speak_falls_back_to_piper_and_records(monkeypatch):
    monkeypatch.setenv("LIBRARY_VOICE_BACKEND", "kokoro")

    def boom(text):
        raise RuntimeError("audiocpp down")
    monkeypatch.setattr(voice, "kokoro_speak", boom)
    monkeypatch.setattr(voice, "piper_speak", lambda text: _wav())
    before = voice._STATE["fallbacks"]
    data = voice.speak("hello Operator")
    assert data.startswith(b"RIFF")
    assert voice._STATE["fallbacks"] == before + 1
    assert voice._STATE["last_backend"] == "piper"
    assert "audiocpp down" in voice._STATE["last_error"]


def test_speak_prefers_kokoro(monkeypatch):
    monkeypatch.setenv("LIBRARY_VOICE_BACKEND", "kokoro")
    monkeypatch.setattr(voice, "kokoro_speak", lambda text: _wav())
    monkeypatch.setattr(voice, "piper_speak",
                        lambda text: (_ for _ in ()).throw(AssertionError("piper called")))
    assert voice.speak("hello").startswith(b"RIFF")
    assert voice._STATE["last_backend"] == "kokoro"


def test_brief_never_raises_without_server(monkeypatch):
    monkeypatch.setattr(voice, "_server_healthy", lambda: None)
    voice._brief_cache.update(at=0.0, data=None)
    brief = voice.brief()
    assert brief["voice"] == "af_heart+am_adam"
    assert brief["kokoro_server"] is None
    assert brief["speed"] == 0.9


def test_voice_panel_status_and_speak(monkeypatch):
    from library_parts.panel_voice import VoicePanel
    monkeypatch.setattr(voice, "speak", lambda text: _wav(1.0))
    panel = VoicePanel()
    assert panel.id == "voice"
    status = panel.execute({"action": "status"})
    assert status["status"] == "success" and status["result"]["voice"] == "af_heart+am_adam"
    spoken = panel.execute({"action": "speak", "text": "Fleet: one; two."})
    assert spoken["status"] == "success"
    assert spoken["result"]["bytes"] > 1000
    assert spoken["result"]["duration_sec"] == 1.0
    assert spoken["result"]["shaped_text"] == "Fleet: one, two."
    assert panel.execute({"action": "bogus"})["status"] == "error"
