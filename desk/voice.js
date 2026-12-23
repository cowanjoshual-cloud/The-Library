// Browser Speech Recognition + Gemini TTS (with Web Speech synthesis fallback).
const byId = (id) => document.getElementById(id);
const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition || null;

let mic = false;
let playback = null;
let recognition = null;
let restartTimer = null;
let generation = 0;
let speaking = false;
let muted = false;
let chain = Promise.resolve();

function setListenLabel(text, pressed) {
  const btn = byId("listen");
  if (!btn) return;
  const span = btn.querySelector("span");
  if (span) span.textContent = text;
  else btn.textContent = text;
  btn.setAttribute("aria-pressed", pressed ? "true" : "false");
}

function cleanSpeechText(raw) {
  return String(raw || "")
    .replace(/```[\s\S]*?```/g, " code snippet ")
    .replace(/`([^`]+)`/g, "$1")
    .replace(/\[([^\]]+)\]\(https?:\/\/[^\s)]+\)/g, "$1")
    .replace(/[*_>#]+/g, " ")
    .replace(/\s+/g, " ")
    .trim();
}

function silence() {
  generation += 1;
  if (typeof stopLiveAudio === "function") stopLiveAudio();
  if (playback) {
    playback.pause();
    playback.onended?.();
    playback = null;
  }
  if (window.speechSynthesis) {
    try {
      window.speechSynthesis.cancel();
    } catch (_) {}
  }
  speaking = false;
}

function speakWithWebSpeech(text, runId) {
  if (!window.speechSynthesis || typeof SpeechSynthesisUtterance !== "function") {
    return Promise.reject(new Error("Web Speech synthesis unavailable"));
  }
  return new Promise((resolve, reject) => {
    if (!mic || muted || runId !== generation) {
      resolve();
      return;
    }
    const utter = new SpeechSynthesisUtterance(text);
    utter.lang = "en-US";
    utter.rate = 1.0;
    speaking = true;
    utter.onend = () => {
      speaking = false;
      resolve();
    };
    utter.onerror = (ev) => {
      speaking = false;
      reject(new Error(ev?.error || "Web Speech error"));
    };
    window.speechSynthesis.speak(utter);
  });
}

function say(text) {
  if (!mic || muted || !text) return;
  const cleaned = cleanSpeechText(text).slice(0, 1200);
  if (!cleaned) return;
  const id = generation;
  const chunks = cleaned.match(/[^.!?\n]+[.!?]?/g) || [cleaned];

  for (const chunk of chunks) {
    const piece = chunk.trim();
    if (!piece) continue;
    chain = chain
      .then(async () => {
        if (!mic || muted || id !== generation) return;
        let usedAudio = false;
        try {
          const response = await fetch("/api/concierge/speech", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ text: piece }),
          });
          const ctype = (response.headers.get("content-type") || "").toLowerCase();
          if (response.ok && ctype.startsWith("audio/")) {
            const blob = await response.blob();
            if (!mic || muted || id !== generation) return;
            if (blob.size > 0) {
              const url = URL.createObjectURL(blob);
              speaking = true;
              usedAudio = true;
              try {
                playback = new Audio(url);
                await new Promise((ok, fail) => {
                  playback.onended = ok;
                  playback.onerror = fail;
                  playback.play().catch(fail);
                });
              } finally {
                speaking = false;
                URL.revokeObjectURL(url);
                playback = null;
              }
            }
          }
        } catch (_) {
          // fall through to Web Speech synthesis
        }
        if (!usedAudio && mic && !muted && id === generation) {
          await speakWithWebSpeech(piece, id);
        }
      })
      .catch(() => {
        const heard = byId("heard");
        if (heard && mic) heard.textContent = "Speech playback blocked. Check browser audio permissions.";
      });
  }
}

function stopVoice() {
  mic = false;
  if (restartTimer) {
    clearTimeout(restartTimer);
    restartTimer = null;
  }
  if (recognition) {
    const r = recognition;
    recognition = null;
    r.onend = null;
    r.onerror = null;
    r.onresult = null;
    try {
      r.stop();
    } catch (_) {}
  }
  silence();
  setListenLabel("Voice", false);
  const heard = byId("heard");
  if (heard) heard.textContent = "";
  const quiet = byId("quiet");
  if (quiet) quiet.hidden = true;
}

function startRecognitionLoop() {
  if (!SpeechRec || !mic) return;
  const r = new SpeechRec();
  r.continuous = true;
  r.interimResults = true;
  r.lang = "en-US";
  recognition = r;

  r.onstart = () => {
    const heard = byId("heard");
    if (heard && mic) heard.textContent = "Listening";
  };

  r.onresult = (event) => {
    if (!mic || speaking) return;
    let interim = "";
    let finalText = "";
    for (let i = event.resultIndex; i < event.results.length; i++) {
      const res = event.results[i];
      const transcript = res[0]?.transcript || "";
      if (res.isFinal) finalText += transcript + " ";
      else interim += transcript;
    }
    const heard = byId("heard");
    if (finalText.trim()) {
      if (heard) heard.textContent = "Listening";
      if (typeof sendJarvis === "function") {
        sendJarvis(finalText.trim(), typeof libraryVoiceWork === "function" && libraryVoiceWork());
      }
    } else if (interim.trim() && heard) {
      heard.textContent = interim.trim().slice(-60);
    }
  };

  r.onerror = (event) => {
    const err = event?.error || "";
    const heard = byId("heard");
    if (err === "not-allowed" || err === "service-not-allowed") {
      stopVoice();
      if (heard) heard.textContent = "Microphone permission denied";
      return;
    }
    if (err === "no-speech" || err === "aborted") return;
    if (heard && mic) heard.textContent = `Speech: ${err || "retrying"}`;
  };

  r.onend = () => {
    if (!mic) return;
    restartTimer = setTimeout(() => {
      if (mic) startRecognitionLoop();
    }, 250);
  };

  try {
    r.start();
  } catch (err) {
    const heard = byId("heard");
    if (heard) heard.textContent = err?.message || "Speech start failed";
  }
}

function toggleVoice() {
  if (mic) {
    stopVoice();
    return;
  }
  mic = true;
  setListenLabel("Stop voice", true);
  const quiet = byId("quiet");
  if (quiet) {
    quiet.hidden = false;
    quiet.textContent = muted ? "Unmute" : "Mute";
  }
  const heard = byId("heard");

  if (!SpeechRec) {
    if (window.speechSynthesis) {
      if (heard) heard.textContent = "TTS active (mic recognition unsupported)";
    } else {
      stopVoice();
      if (heard) heard.textContent = "Speech unavailable in this browser";
    }
    return;
  }

  if (heard) heard.textContent = "Starting voice…";
  startRecognitionLoop();
}

const listenBtn = byId("listen");
if (listenBtn) listenBtn.onclick = toggleVoice;
const quietBtn = byId("quiet");
if (quietBtn) {
  quietBtn.onclick = () => {
    silence();
    muted = !muted;
    quietBtn.textContent = muted ? "Unmute" : "Mute";
  };
}
window.addEventListener("pagehide", stopVoice);
