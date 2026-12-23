/* ======================= THE LIBRARY · THE LIVING HALL =======================
   Two-story wraparound balcony library, arranged on one clear front-to-back axis:
   - Front-center 1F: Jarvis's Concierge Desk, figure & 3D STT/TTS toggles
   - Behind Jarvis: freestanding bookshelves with sculpted, data-bound books
   - Rear-center 1F: monumental fireplace with chairs & seated reading view
   - Rear-center 2F: the Librarian's Office, directly above the fireplace
   - Alternating 2F Panel Room doors & built-in room-history bookshelves
   - Unified Magic Blackboard Panel Room view for every panel
   ============================================================================ */
import * as THREE from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";
import { RoomEnvironment } from "three/addons/environments/RoomEnvironment.js";
import {
  folioBlocks, folioDate, folioKind, folioStatus, folioSummary, folioTitle,
} from "./folio.js";

/* ------------------------------- helpers ---------------------------------- */
const $ = (s) => document.querySelector(s);
const esc = (s) =>
  String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

async function getJSON(url) {
  const r = await fetch(url);
  if (!r.ok) throw new Error(`${url} → ${r.status}`);
  return r.json();
}
async function postJSON(url, body) {
  const r = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body || {}),
  });
  const d = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(d.error || `${url} → ${r.status}`);
  return d;
}
function seeded(str) {
  let h = 2166136261;
  for (let i = 0; i < str.length; i++) {
    h ^= str.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return () => {
    h = Math.imul(h ^ (h >>> 15), 2246822507);
    h = Math.imul(h ^ (h >>> 13), 3266489909);
    return ((h ^= h >>> 16) >>> 0) / 4294967295;
  };
}

const BOOK_PALETTES = [
  { leather: "#6e2326", dark: "#3a1012", foil: "#dfc074" },
  { leather: "#1e4234", dark: "#0f241c", foil: "#e2c478" },
  { leather: "#223452", dark: "#111b2d", foil: "#d9b96a" },
  { leather: "#6a4320", dark: "#38210d", foil: "#e5c87d" },
  { leather: "#4a2846", dark: "#271426", foil: "#dcc078" },
  { leather: "#2a4747", dark: "#152626", foil: "#d8b86a" },
  { leather: "#78491f", dark: "#40240b", foil: "#f0d38a" },
  { leather: "#562f26", dark: "#2b1611", foil: "#d6b25e" },
];

/* ------------------------------ tiny tween engine ------------------------- */
const tweens = [];
const easeInOut = (t) => (t < 0.5 ? 2 * t * t : 1 - Math.pow(-2 * t + 2, 2) / 2);
const easeOut = (t) => 1 - Math.pow(1 - t, 3);
function tween(dur, update, onDone, ease = easeInOut) {
  tweens.push({ t0: performance.now(), dur, update, onDone, ease });
}
function runTweens(now) {
  for (let i = tweens.length - 1; i >= 0; i--) {
    const tw = tweens[i];
    const t = Math.min(1, (now - tw.t0) / tw.dur);
    tw.update(tw.ease(t), t);
    if (t >= 1) {
      tweens.splice(i, 1);
      tw.onDone && tw.onDone();
    }
  }
}

/* ---------------------------- RAIN ON WINDOWS (M1: atmosphere) ---------------------------- */
const rainDrops = [];
const rainCanvas = document.createElement("canvas");
rainCanvas.style.cssText = "position:fixed;top:0;left:0;width:100%;height:100%;pointer-events:none;z-index:10;display:none;";
document.body.appendChild(rainCanvas);
const rainCtx = rainCanvas.getContext("2d");
const rainRnd = seeded("rain");

function initRain() {
  rainCanvas.width = window.innerWidth;
  rainCanvas.height = window.innerHeight;
  rainCanvas.style.display = "block";
  rainDrops.length = 0;
  for (let i = 0; i < 180; i++) {
    rainDrops.push({
      x: rainRnd() * rainCanvas.width,
      y: rainRnd() * rainCanvas.height,
      len: 8 + rainRnd() * 24,
      speed: 280 + rainRnd() * 220,
      opacity: 0.15 + rainRnd() * 0.3,
      width: 0.5 + rainRnd() * 1.2,
    });
  }
}

function updateRain(dt, camZ) {
  if (camZ >= -10) {
    rainCanvas.style.display = "none";
    return;
  }
  rainCanvas.style.display = "block";
  if (rainCanvas.width !== window.innerWidth || rainCanvas.height !== window.innerHeight) {
    rainCanvas.width = window.innerWidth;
    rainCanvas.height = window.innerHeight;
  }
  rainCtx.clearRect(0, 0, rainCanvas.width, rainCanvas.height);
  rainCtx.strokeStyle = "rgba(200,220,255,0.6)";
  rainCtx.lineCap = "round";

  for (const d of rainDrops) {
    d.y += d.speed * dt;
    if (d.y > rainCanvas.height + d.len) {
      d.y = -d.len;
      d.x = rainRnd() * rainCanvas.width;
      d.speed = 280 + rainRnd() * 220;
    }
    rainCtx.globalAlpha = d.opacity;
    rainCtx.lineWidth = d.width;
    rainCtx.beginPath();
    rainCtx.moveTo(d.x, d.y);
    rainCtx.lineTo(d.x + 1.5, d.y + d.len);
    rainCtx.stroke();
  }
}

window.addEventListener("resize", () => {
  if (rainCanvas) {
    rainCanvas.width = window.innerWidth;
    rainCanvas.height = window.innerHeight;
  }
});

/* --------------------------------- audio ---------------------------------- */
const AudioFX = {
  ctx: null,
  fireGain: null,
  fireSrc: null,
  // M6: one master switch for every scene sound (fire, pages, doors, chalk),
  // remembered across visits. Default on; "0" in localStorage means muted.
  enabled: (() => {
    try { return localStorage.getItem("library.sceneSounds") !== "0"; } catch { return true; }
  })(),
  ensure() {
    if (!this.enabled) return null;
    if (this.ctx) return this.ctx;
    const AC = window.AudioContext || window.webkitAudioContext;
    if (!AC) return null;
    this.ctx = new AC();
    return this.ctx;
  },
  noiseBuffer(ctx, seconds = 2) {
    const buf = ctx.createBuffer(1, ctx.sampleRate * seconds, ctx.sampleRate);
    const d = buf.getChannelData(0);
    for (let i = 0; i < d.length; i++) d[i] = Math.random() * 2 - 1;
    return buf;
  },
  startFire() {
    const ctx = this.ensure();
    if (!ctx || this.fireSrc) return;
    ctx.resume && ctx.resume().catch(() => {});
    const src = ctx.createBufferSource();
    src.buffer = this.noiseBuffer(ctx, 3);
    src.loop = true;
    const lp = ctx.createBiquadFilter();
    lp.type = "lowpass";
    lp.frequency.value = 460;
    const g = ctx.createGain();
    g.gain.value = 0.045;
    src.connect(lp).connect(g).connect(ctx.destination);
    src.start();
    this.fireSrc = src;
    this.fireGain = g;
  },
  stopFire() {
    if (this.fireSrc) {
      try {
        this.fireSrc.stop();
      } catch {}
      this.fireSrc = null;
      this.fireGain = null;
    }
  },
  pop() {
    const ctx = this.ctx;
    if (!ctx || !this.fireGain) return;
    const t = ctx.currentTime;
    const src = ctx.createBufferSource();
    src.buffer = this.noiseBuffer(ctx, 0.08);
    const bp = ctx.createBiquadFilter();
    bp.type = "bandpass";
    bp.frequency.value = 950 + Math.random() * 2600;
    bp.Q.value = 5.5;
    const g = ctx.createGain();
    g.gain.setValueAtTime(0.11 + Math.random() * 0.14, t);
    g.gain.exponentialRampToValueAtTime(0.0001, t + 0.05 + Math.random() * 0.06);
    src.connect(bp).connect(g).connect(ctx.destination);
    src.start(t);
    src.stop(t + 0.16);
  },
  // M6: a door creak — a slow, low groan as heavy oak swings on its hinges.
  creak() {
    const ctx = this.ensure();
    if (!ctx) return;
    const t = ctx.currentTime;
    const o = ctx.createOscillator();
    o.type = "sawtooth";
    o.frequency.setValueAtTime(92 + Math.random() * 14, t);
    o.frequency.exponentialRampToValueAtTime(50, t + 0.55);
    const lp = ctx.createBiquadFilter();
    lp.type = "lowpass";
    lp.frequency.value = 320;
    const g = ctx.createGain();
    g.gain.setValueAtTime(0.0001, t);
    g.gain.exponentialRampToValueAtTime(0.045, t + 0.09);
    g.gain.exponentialRampToValueAtTime(0.0001, t + 0.62);
    o.connect(lp).connect(g).connect(ctx.destination);
    o.start(t);
    o.stop(t + 0.68);
  },
  // M6: chalk on slate — a short dry squeak with a little pitch jitter.
  chalk() {
    const ctx = this.ensure();
    if (!ctx) return;
    const t = ctx.currentTime;
    const src = ctx.createBufferSource();
    src.buffer = this.noiseBuffer(ctx, 0.12);
    const bp = ctx.createBiquadFilter();
    bp.type = "bandpass";
    bp.frequency.value = 2300 + Math.random() * 900;
    bp.Q.value = 9;
    const g = ctx.createGain();
    g.gain.setValueAtTime(0.0001, t);
    g.gain.exponentialRampToValueAtTime(0.045 + Math.random() * 0.025, t + 0.02);
    g.gain.exponentialRampToValueAtTime(0.0001, t + 0.1);
    src.connect(bp).connect(g).connect(ctx.destination);
    src.start(t);
    src.stop(t + 0.13);
  },
  chime() {
    const ctx = this.ensure();
    if (!ctx) return;
    const t = ctx.currentTime;
    [523.25, 659.25, 783.99].forEach((f, i) => {
      const o = ctx.createOscillator();
      o.type = "sine";
      o.frequency.value = f;
      const g = ctx.createGain();
      g.gain.setValueAtTime(0.0001, t + i * 0.07);
      g.gain.exponentialRampToValueAtTime(0.05, t + i * 0.07 + 0.02);
      g.gain.exponentialRampToValueAtTime(0.0001, t + i * 0.07 + 0.85);
      o.connect(g).connect(ctx.destination);
      o.start(t + i * 0.07);
      o.stop(t + i * 0.07 + 0.95);
    });
  },
  page() {
    const ctx = this.ensure();
    if (!ctx) return;
    const t = ctx.currentTime;
    const src = ctx.createBufferSource();
    src.buffer = this.noiseBuffer(ctx, 0.25);
    const hp = ctx.createBiquadFilter();
    hp.type = "highpass";
    hp.frequency.value = 1200;
    const g = ctx.createGain();
    g.gain.setValueAtTime(0.0001, t);
    g.gain.exponentialRampToValueAtTime(0.08, t + 0.03);
    g.gain.exponentialRampToValueAtTime(0.0001, t + 0.22);
    src.connect(hp).connect(g).connect(ctx.destination);
    src.start(t);
    src.stop(t + 0.3);
  },
  click() {
    const ctx = this.ensure();
    if (!ctx) return;
    const t = ctx.currentTime;
    const o = ctx.createOscillator();
    o.type = "triangle";
    o.frequency.setValueAtTime(640, t);
    o.frequency.exponentialRampToValueAtTime(320, t + 0.06);
    const g = ctx.createGain();
    g.gain.setValueAtTime(0.07, t);
    g.gain.exponentialRampToValueAtTime(0.0001, t + 0.08);
    o.connect(g).connect(ctx.destination);
    o.start(t);
    o.stop(t + 0.09);
  },
};

/* ------------------------- software WebGL detection ----------------------- */
const isSoftwareGl = (() => {
  try {
    const probe = document.createElement("canvas");
    const gl = probe.getContext("webgl2") || probe.getContext("webgl");
    if (!gl) return true;
    const ext = gl.getExtension("WEBGL_debug_renderer_info");
    const param = ext ? ext.UNMASKED_RENDERER_WEBGL : gl.RENDERER;
    const gpu = String(gl.getParameter(param) || "");
    gl.getExtension("WEBGL_lose_context")?.loseContext();
    return /SwiftShader|llvmpipe|softpipe|Software|Basic Render/i.test(gpu);
  } catch {
    return true;
  }
})();

/* ------------------------------- F3: THE MAILBOX ---------------------------
   Letters are folios (F3): unread letters open as illuminated pages in the
   magic mailbox; sealing a reply posts it with thread_id + reply_to, so the
   reply files as a folio on the Mailroom shelf — two-way letters.
   -------------------------------------------------------------------------- */
let mailboxLetters = [];
let mailboxOpenId = null;

function mailBadge(unread) {
  const badge = $("#mailBadge");
  if (!badge) return;
  badge.hidden = !(unread > 0);
  badge.textContent = unread || 0;
}

function mailWhen(iso) {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
}

async function refreshMailBadge() {
  try {
    const d = await getJSON("/api/letters");
    mailBadge(d.unread || 0);
  } catch { /* the badge simply keeps its last honest count */ }
}

async function loadMailbox() {
  try {
    const d = await getJSON("/api/letters");
    mailboxLetters = d.letters || [];
    mailBadge(d.unread || 0);
    renderMailList();
    return d;
  } catch (e) {
    console.warn("mailbox", e);
    return null;
  }
}

function renderMailList() {
  const list = $("#mailList");
  const empty = $("#mailEmpty");
  if (!list) return;
  list.replaceChildren();
  if (empty) empty.hidden = mailboxLetters.length > 0;
  for (const letter of mailboxLetters) {
    const item = document.createElement("button");
    item.type = "button";
    item.className = "mail-item"
      + (letter.status === "unread" ? " unread" : "")
      + (letter.id === mailboxOpenId ? " active" : "");
    const kind = letter.letter_type === "daily" || letter.letter_type === "morning" ? "Letter"
      : letter.letter_type === "reply" ? "Reply"
      : letter.letter_type === "verification" ? "Verification" : "Note";
    const who = letter.from === "Operator" ? "You" : (letter.from || "?");
    const to = letter.to === "Operator" ? "you" : (letter.to || "?");
    const line = document.createElement("span");
    line.className = "mail-item-line";
    const title = document.createElement("b");
    title.textContent = letter.subject || `${kind} — ${letter.id}`;
    const meta = document.createElement("small");
    meta.textContent = `${who} → ${to} · ${kind}`
      + (letter.status === "unread" ? " · unread" : "")
      + (letter.replied_by ? " · answered" : "")
      + " · " + mailWhen(letter.created_at);
    line.append(title, meta);
    item.appendChild(line);
    item.onclick = () => openMailLetter(letter.id);
    list.appendChild(item);
  }
}

async function openMailLetter(id) {
  const letter = mailboxLetters.find((l) => l.id === id);
  if (!letter) return;
  mailboxOpenId = id;
  AudioFX.click();
  const page = $("#mailPage");
  const hint = $("#mailHint");
  if (hint) hint.hidden = true;
  if (page) page.hidden = false;
  $("#mailSubject").textContent = letter.subject || "A letter";
  $("#mailDate").textContent = mailWhen(letter.created_at);
  $("#mailMetaLine").textContent = `From ${letter.from || "?"} · To ${letter.to || "?"}`
    + (letter.reply_to?.length ? ` · replies to ${letter.reply_to.length} letter(s)` : "")
    + (letter.replied_by ? " · answered" : "");
  renderFolioBlocks($("#mailBody"), { content: letter.body || "" }, { kind: "letter" });
  const form = $("#mailReplyForm");
  if (form) {
    form.hidden = false;
    form.dataset.thread = letter.thread_id || "";
    form.dataset.reply = letter.id;
    // Two-way letters: a reply Operator seals goes to the OTHER side of the thread,
    // even when the open letter is his own (then it goes to the Librarian).
    form.dataset.to = letter.from === "Operator" ? "Librarian" : (letter.from || "Librarian");
    form.dataset.subject = letter.subject || "";
    $("#mailReplyText").value = "";
    $("#mailReplyStatus").textContent = "";
  }
  renderMailList();
  if (letter.status === "unread") {
    try {
      await postJSON("/api/letters/read", { letter_id: id });
      letter.status = "read";
      renderMailList();
      refreshMailBadge();
    } catch { /* the letter is still readable; the mark simply didn’t stick */ }
  }
}

$("#mailReplyForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const form = e.currentTarget;
  const text = $("#mailReplyText").value.trim();
  const status = $("#mailReplyStatus");
  const btn = $("#mailReplySend");
  if (!text) return;
  btn.disabled = true;
  status.textContent = "Sealing the reply…";
  try {
    const reply = await postJSON("/api/letters/send", {
      from: "Operator",
      to: form.dataset.to || "Librarian",
      subject: "Re: " + (form.dataset.subject || "your letters"),
      body: text,
      thread_id: form.dataset.thread || undefined,
      reply_to: form.dataset.reply ? [form.dataset.reply] : undefined,
      letter_type: "reply",
    });
    status.textContent = `Filed as folio ${reply.id} — the Mailroom shelf has it.`;
    $("#mailReplyText").value = "";
    await loadMailbox();
    // Show Operator his own sealed words on the folio page he just filed, and keep
    // the filing confirmation visible on that page (openMailLetter clears it).
    openMailLetter(reply.id);
    $("#mailReplyStatus").textContent = `Filed as folio ${reply.id} — the Mailroom shelf has it.`;
  } catch (err) {
    status.textContent = `The seal failed — ${err.message}`;
  } finally {
    btn.disabled = false;
  }
});

$("#openMailboxBtn").onclick = async () => {
  AudioFX.chime();
  closeOverlays();
  $("#mailbox").classList.add("on");
  document.body.classList.add("overlay-open");
  await loadMailbox();
  // F3: an unread letter opens straight away as an illuminated folio page.
  const unread = mailboxLetters.find((l) => l.status === "unread");
  if (unread) openMailLetter(unread.id);
};
$("#mailboxClose").onclick = () => {
  AudioFX.page();
  closeOverlays();
};


// The badge stays honest without opening the mailbox (20s is gentle on the store).
refreshMailBadge();
setInterval(() => {
  if ($("#mailbox")?.classList.contains("on")) loadMailbox();
  else refreshMailBadge();
}, 20000);

/* Door-tween state lives above the WebGL throw so closeOverlays() is safe
   in gallery-fallback mode, where the 3D section never runs. */
let busy = false;
let activeDoor = null;

/* Chat-drawer wiring lives above the WebGL throw too (same pattern as the
   mailbox), so the Jarvis desk drawer and its F4 "filed as folio" indicator
   work in gallery-fallback mode. TDZ rules for this section: every helper the
   handlers call is a hoisted function declaration, and every piece of state
   they read (hovered/tooltip/voiceState/voiceSwitches) is declared here.
   3D-only calls are guarded on `renderer` (goToPreset, openFolio, gallery
   refresh below). */
let hovered = null;
let camTransition = null;
let goToPreset = () => {};
const tooltip = $("#tooltip");
const voiceState = {
  sttOn: false,
  ttsOn: false,
  rec: null,
  synth: typeof window !== "undefined" ? window.speechSynthesis : null,
};
const voiceSwitches = {};

// M3: the blackboard chalk-write timer list lives above the WebGL throw so
// gallery-fallback mode can cancel in-flight writes without a TDZ error —
// a `let` below the throw never initializes in fallback mode.
let bbTimers = [];

// F5: the reading-area state must exist above the WebGL throw so the global
// search results — and every reading overlay — work in gallery-fallback
// mode. Pure data, no 3D references.
const state = {
  shelves: [],
  panels: [],
  memories: [],
  shelf: null,
  shelfPage: 1,
  shelfPages: 1,
  shelfQuery: "",
  activeEntries: [],
  activeEntryIdx: 0,
  activeSourcePath: "",
  folioRequest: 0,
  panelId: null,
  bbEvents: [],
  bbIndex: 0,
  livePanelState: {},   // F1: live state from _state.json per panel
  panelDoorMeshes: new Map(), // F1: panelId -> { door, plate, stateDot }
};

$("#openDeskBtn").onclick = () => {
  AudioFX.page();
  closeOverlays();
  goToPreset("desk");
  openChat();
};
$("#chatClose").onclick = () => {
  AudioFX.page();
  closeOverlays();
};
$("#deskSttToggle").onclick = () => {
  AudioFX.click();
  toggleSTT();
};
$("#deskTtsToggle").onclick = () => {
  AudioFX.click();
  toggleTTS();
};
$("#chatMicBtn").onclick = () => {
  AudioFX.click();
  if (!voiceState.sttOn) toggleSTT();
  else startListeningOnce();
};
window.addEventListener("keydown", (e) => {
  if (e.key === "Escape") closeOverlays();
  if ((e.key === "h" || e.key === "H") && !anyOverlayOpen() && document.activeElement?.tagName !== "INPUT") {
    toggleDock();
  }
  // F5: "/" opens the global search across all nine shelves.
  if (e.key === "/" && !anyOverlayOpen() &&
      !["INPUT", "TEXTAREA"].includes(document.activeElement?.tagName)) {
    e.preventDefault();
    $("#globalSearch").classList.add("on");
    document.body.classList.add("overlay-open");
    $("#globalSearchInput").focus();
  }
});
$("#chatForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const input = $("#chatInput");
  const text = input.value.trim();
  if (!text) return;
  input.value = "";
  const log = $("#chatLog");
  appendChatBubble(log, { role: "user", text });
  const wait = appendChatBubble(log, { role: "assistant", sender: "Concierge", text: "…routing via Google Free Smart Router." });
  log.scrollTop = log.scrollHeight;
  try {
    const r = await postJSON("/api/concierge/chat", { input: text, voice: voiceState.sttOn || voiceState.ttsOn });
    if (r.router) updateRouterBar(r.router, r.routerDecision);
    const reply = r.final_answer || r.reply || r.text || "";
    wait.remove();
    appendChatBubble(log, {
      role: "assistant",
      sender: "Concierge",
      text: reply,
      model: r.model,
      difficulty: r.difficulty,
      toolActions: r.toolActions,
      folio_id: r.folio_id,
    });
    speakText(reply);
    if (renderer && Array.isArray(r.toolActions) && r.toolActions.some((a) => a.pendingVerificationId)) {
      loadPanelsAndBuildGallery();
    }
  } catch (err) {
    wait.firstChild.textContent = `(the desk crackles — ${err.message})`;
  }
  log.scrollTop = log.scrollHeight;
});

/* The Librarian drawer + Setup button wiring also lives above the WebGL
   throw (same pattern as the mailbox and the Jarvis drawer): the workroom
   drawer, its folio indicators, and the setup wizard work in
   gallery-fallback mode. Every helper these handlers call is a hoisted
   function declaration and pure DOM/fetch (refreshLibrarianWorkspace,
   renderVerificationQueue, populateLibrarianModelSelect touch no 3D state);
   the camera jump in jumpToJarvisBtn is renderer-guarded. */
$("#openLibrarianBtn").onclick = () => {
  AudioFX.chime();
  closeOverlays();
  openLibrarianChat();
};
$("#openSetupBtn").onclick = () => {
  AudioFX.click();
  window.LibrarySetup?.open(1);
};
// M6: the master switch for every scene sound, remembered across visits.
// Turning it on plays a confirmation chime — the click is also the user
// gesture the AudioContext needs before any sound can play.
(function initSoundToggle() {
  const btn = $("#soundToggle");
  if (!btn) return;
  const sync = () => {
    btn.setAttribute("aria-pressed", String(AudioFX.enabled));
    btn.textContent = AudioFX.enabled ? "Sounds" : "Muted";
  };
  sync();
  btn.onclick = () => {
    AudioFX.enabled = !AudioFX.enabled;
    try { localStorage.setItem("library.sceneSounds", AudioFX.enabled ? "1" : "0"); } catch {}
    if (AudioFX.enabled) { AudioFX.ensure(); AudioFX.chime(); } else { AudioFX.stopFire(); }
    sync();
  };
})();
$("#librarianClose").onclick = () => {
  AudioFX.page();
  closeOverlays();
};
$("#jumpToLibrarianBtn").onclick = () => {
  AudioFX.page();
  closeOverlays();
  openLibrarianChat();
};
$("#jumpToJarvisBtn").onclick = () => {
  AudioFX.page();
  closeOverlays();
  goToPreset("desk");
  openChat();
};
$("#libModelSelect").onchange = async (e) => {
  const model = e.target.value;
  if (!model) return;
  try {
    await postJSON("/api/chat/model", { model });
    await refreshLibrarianWorkspace();
  } catch {}
};
$("#librarianForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const inp = $("#librarianInput");
  const text = inp.value.trim();
  if (!text) return;
  inp.value = "";
  const log = $("#librarianLog");
  appendChatBubble(log, { role: "user", text });
  // Live thinking display: while the work runs, show one honest line with a
  // live elapsed counter. The old phase+evidence dump ("…Ready\n· file.md…")
  // leaked the Desk's idle status and stale evidence paths into the chat —
  // Operator asked for it gone (2026-12-19).
  const wait = appendChatBubble(log, { role: "assistant", sender: "The Librarian", text: "…working on it." });
  const t0 = Date.now();
  const waitEl = wait.querySelector("div");
  const tick = setInterval(() => {
    if (!waitEl.isConnected) { clearInterval(tick); return; }
    const s = Math.floor((Date.now() - t0) / 1000);
    waitEl.textContent = s < 5 ? "…working on it." : `…working on it (${s}s)`;
    log.scrollTop = log.scrollHeight;
  }, 1000);
  log.scrollTop = log.scrollHeight;
  try {
    const r = await postJSON("/api/librarian/chat", { input: text });
    clearInterval(tick);
    wait.remove();
    appendChatBubble(log, {
      role: "assistant",
      sender: "The Librarian",
      text: r.final_answer,
      model: r.model,
      folio_id: r.folio_id,
    });
    if (Array.isArray(r.verifications)) renderVerificationQueue(r.verifications);
  } catch (err) {
    clearInterval(tick);
    const el = wait.querySelector("div");
    if (el) el.textContent = `(workroom error — ${err.message})`;
  }
  log.scrollTop = log.scrollHeight;
});

/* F5 — global search: one box across all nine shelves. The overlay and its
   wiring live above the WebGL throw; results render as book pages in the
   reading area (openGlobalSearch), which is fallback-safe now that `state`
   is declared above the throw. */
$("#globalSearchClose").onclick = () => {
  AudioFX.page();
  closeOverlays();
};
$("#globalSearchForm").addEventListener("submit", (e) => {
  e.preventDefault();
  const q = $("#globalSearchInput").value.trim();
  if (!q) return;
  closeOverlays();
  openGlobalSearch(q);
});

async function openGlobalSearch(query) {
  clearHoverTip();
  state.shelf = { id: "__search__", name: "All shelves" };
  state.shelfQuery = query;
  state.shelfPage = 1;
  $("#shelfSearch").value = "";
  $("#readingShelfLabel").textContent = "ALL SHELVES";
  $("#readingTitle").textContent = `Search: ${query}`;
  $("#readingDesc").textContent = "One query run across every shelf on the stacks.";
  $("#reading").classList.add("on");
  document.body.classList.add("overlay-open");
  AudioFX.startFire();
  $("#pagePrev").style.visibility = "hidden";
  $("#pageNext").style.visibility = "hidden";
  $("#pageInfo").textContent = "reading the stacks…";
  const list = $("#readingList");
  list.innerHTML = '<div class="ob-toc-item"><b>Reading the stacks for your query…</b></div>';
  try {
    const d = await getJSON(`/api/search?q=${encodeURIComponent(query)}`);
    const matches = (d.results || []).flatMap((r) => r.matches || []);
    state.activeEntries = matches;
    state.activeEntryIdx = -1;
    const total = d.total ?? matches.length;
    $("#pageInfo").textContent = `${total} match${total === 1 ? "" : "es"} across all shelves`;
    list.innerHTML = "";
    if (!matches.length) {
      list.innerHTML = '<div class="ob-toc-item"><b>Nothing on the stacks answers that query.</b></div>';
      $("#obActiveTitle").textContent = "Blank Folio";
      $("#obActiveDate").textContent = "";
      $("#obActiveMeta").textContent = "";
      $("#obActiveSummary").textContent = "No volume on any shelf carries this word.";
      $("#obSourceControls").hidden = true;
      $("#obActiveBody").textContent = "";
      state.folioRequest += 1;
      return;
    }
    matches.forEach((m, idx) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "ob-toc-item";
      const when = folioDate(m);
      btn.innerHTML =
        `<small class="search-shelf-tag">${esc(m.shelf_name || m.shelf)}</small>` +
        `<b>${esc(folioTitle(m))}</b>` + (when ? `<small>${esc(when)}</small>` : "");
      btn.onclick = () => {
        AudioFX.page();
        selectBookInSpread(idx, m.shelf);
      };
      list.appendChild(btn);
    });
  } catch (e) {
    list.innerHTML = `<div class="ob-toc-item"><b>The stacks could not be read</b><small>${esc(e.message)}</small></div>`;
  }
}

/* F6 — the panel rooms are the workshop's control surface. The rooms list,
   the room's edit/add/remove strip, and the door-closing removal all live
   above the WebGL throw, so the workshop works in gallery-fallback mode.
   Backend: POST/PATCH/DELETE /api/panels — hot_panels persists new panels to
   disk and reloads them at boot; core panels are protected from removal by
   PanelRegistry.is_core_panel. */
async function refreshPanelRoomsList() {
  const list = $("#panelRoomsList");
  if (!list) return;
  list.innerHTML = '<div class="panel-room-item">Opening the second floor…</div>';
  try {
    const panels = await getJSON("/api/panels");
    state.panels = Array.isArray(panels) ? panels : [];
    list.innerHTML = "";
    state.panels.forEach((p) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "panel-room-item";
      const blurb = p.description ? String(p.description).slice(0, 90) : "";
      btn.innerHTML = `<b>${esc(p.name || p.id)}</b><small>${esc(p.id)}${blurb ? ` · ${esc(blurb)}` : ""}</small>`;
      btn.onclick = () => {
        AudioFX.chime();
        $("#panelRooms").classList.remove("on");
        openPanelRoom(p.id);
      };
      list.appendChild(btn);
    });
    if (!state.panels.length) {
      list.innerHTML = '<div class="panel-room-item">No panel rooms on the second floor yet.</div>';
    }
  } catch (e) {
    list.innerHTML = `<div class="panel-room-item">The second floor is dark — ${esc(e.message)}</div>`;
  }
}
$("#openPanelRoomsBtn").onclick = () => {
  AudioFX.chime();
  closeOverlays();
  $("#panelRooms").classList.add("on");
  document.body.classList.add("overlay-open");
  refreshPanelRoomsList();
};
$("#panelRoomsClose").onclick = () => {
  AudioFX.page();
  closeOverlays();
};

function prMsg(text, ok = true) {
  const el = $("#prWorkshopMsg");
  if (!el) return;
  el.textContent = text || "";
  el.className = "pr-workshop-msg " + (ok ? "ok" : "err");
}
function fillWorkshopForm() {
  const meta = state.panels.find((p) => p.id === state.panelId) || {};
  $("#prEditName").value = meta.name || "";
  $("#prEditDesc").value = meta.description || "";
  $("#prAddForm").hidden = true;
  prMsg("");
}
$("#prAddBtn").onclick = () => {
  AudioFX.click();
  const f = $("#prAddForm");
  f.hidden = !f.hidden;
  prMsg(f.hidden ? "" : "Give the new panel an id and a name — its door opens on the second floor.");
};
$("#prSaveBtn").onclick = async () => {
  const pid = state.panelId;
  if (!pid) return;
  const name = $("#prEditName").value.trim();
  const description = $("#prEditDesc").value.trim();
  try {
    const r = await postJSON(`/api/panels/${encodeURIComponent(pid)}`, { name, description });
    if (r.ok) {
      const meta = state.panels.find((p) => p.id === pid);
      if (meta) { meta.name = name || pid; meta.description = description; }
      $("#prTitle").textContent = name || pid;
      $("#prDesc").textContent = description;
      prMsg("The room's inscription has been re-carved.");
    } else {
      prMsg("The ink refused: " + (r.error || "not saved"), false);
    }
  } catch (e) {
    prMsg("Workshop error — " + e.message, false);
  }
};
$("#prCreateBtn").onclick = async () => {
  const pid = $("#prNewId").value.trim();
  const name = $("#prNewName").value.trim();
  const description = $("#prNewDesc").value.trim();
  if (!pid) { prMsg("The panel needs an id.", false); return; }
  try {
    const r = await postJSON("/api/panels", { panel_id: pid, name, description });
    if (r.ok) {
      $("#prNewId").value = "";
      $("#prNewName").value = "";
      $("#prNewDesc").value = "";
      prMsg(`Panel '${pid}' is built — its door stands on the second floor.`);
      await loadPanelsAndBuildGallery(); // rebuilds the bays in 3D; caught internally in fallback
    } else {
      prMsg("Could not open that door: " + (r.error || "rejected"), false);
    }
  } catch (e) {
    prMsg("Workshop error — " + e.message, false);
  }
};
$("#prRemoveBtn").onclick = async () => {
  const pid = state.panelId;
  if (!pid) return;
  if (!window.confirm(`Close this room? The panel '${pid}' is removed and its door closes for good.`)) return;
  AudioFX.page();
  // The door swings shut before the panel leaves the registry (3D only).
  const meshes = state.panelDoorMeshes?.get(pid);
  if (renderer && meshes?.doorPivot) {
    const from = meshes.doorPivot.rotation.y;
    tween(460, (v) => { meshes.doorPivot.rotation.y = from * (1 - v); });
    await new Promise((res) => setTimeout(res, 520));
  }
  try {
    const r = await fetch(`/api/panels/${encodeURIComponent(pid)}`, { method: "DELETE" });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(d.error || `DELETE → ${r.status}`);
    if (d.ok) {
      prMsg(`The door to '${pid}' has closed.`);
      await loadPanelsAndBuildGallery();
      closeOverlays();
    } else {
      prMsg("This room is load-bearing — core panels cannot be closed.", false);
    }
  } catch (e) {
    prMsg("Workshop error — " + e.message, false);
  }
};

/* ------------------------------- three setup ------------------------------ */
const stage = $("#stage");
const fallbackEl = $("#stageFallback");

let renderer;
try {
  renderer = new THREE.WebGLRenderer({
    antialias: !isSoftwareGl,
    powerPreference: "high-performance",
  });
} catch {
  renderer = null;
}

// WebGL fallback (Operator, 2026-12-20): without WebGL the old code threw here,
// which killed the whole module — every handler below never registered and the
// Librarian overlay could not open at all. Now the 3D build is skipped but the
// page (chats, overlays, forms) stays fully wired.
if (!renderer) {
  if (fallbackEl) fallbackEl.hidden = false;
  // F5: the reading area and global search need shelf metadata even without
  // WebGL, so seed state.shelves here (fire-and-forget; shelfMeta degrades
  // to the shelf id if this fails).
  getJSON("/api/shelves")
    .then((d) => { state.shelves = d.shelves || d || []; })
    .catch(() => {});
}

if (renderer) {
renderer.outputColorSpace = THREE.SRGBColorSpace;
renderer.toneMapping = THREE.ACESFilmicToneMapping;
renderer.toneMappingExposure = 1.18;
renderer.setPixelRatio(isSoftwareGl ? 1 : Math.min(window.devicePixelRatio, 2));
renderer.setSize(window.innerWidth, window.innerHeight);
renderer.shadowMap.enabled = !isSoftwareGl;
renderer.shadowMap.type = THREE.PCFSoftShadowMap;
stage.appendChild(renderer.domElement);

const MAX_ANISO = Math.min(8, renderer.capabilities.getMaxAnisotropy() || 1);

renderer.domElement.addEventListener("webglcontextlost", (e) => {
  e.preventDefault();
  if (fallbackEl) fallbackEl.hidden = false;
});
renderer.domElement.addEventListener("webglcontextrestored", () => {
  if (fallbackEl) fallbackEl.hidden = true;
});

const scene = new THREE.Scene();
scene.background = new THREE.Color(0x0b070e);
scene.fog = new THREE.FogExp2(0x160e12, 0.0105);

const pmremGenerator = new THREE.PMREMGenerator(renderer);
scene.environment = pmremGenerator.fromScene(new RoomEnvironment(), 0.04).texture;
pmremGenerator.dispose();

const camera = new THREE.PerspectiveCamera(58, window.innerWidth / window.innerHeight, 0.1, 180);

const CAM_PRESETS = {
  // From the entrance, the whole house axis reads at once: Jarvis in front,
  // stacks behind him, then the hearth and its upstairs office on the rear wall.
  hall: { pos: new THREE.Vector3(0, 7.0, 26.0), target: new THREE.Vector3(0, 4.0, -8) },
  desk: { pos: new THREE.Vector3(0, 2.9, 23.2), target: new THREE.Vector3(0, 2.0, 14.6) },
  hearth: { pos: new THREE.Vector3(0, 2.6, -18.5), target: new THREE.Vector3(0, 1.8, -27.2) },
  readingChair: { pos: new THREE.Vector3(-2.65, 1.68, -21.85), target: new THREE.Vector3(-0.05, 1.32, -26.8) },
  balconyL: { pos: new THREE.Vector3(-3.0, 7.6, 12.5), target: new THREE.Vector3(-11.4, 6.7, -5.5) },
  balconyR: { pos: new THREE.Vector3(3.0, 7.6, 12.5), target: new THREE.Vector3(11.4, 6.7, -5.5) },
};
camera.position.copy(CAM_PRESETS.hall.pos);

const controls = new OrbitControls(camera, renderer.domElement);
controls.target.copy(CAM_PRESETS.hall.target);
controls.enableDamping = !isSoftwareGl;
controls.dampingFactor = 0.06;
controls.enablePan = true;
controls.minDistance = 2.2;
controls.maxDistance = 42;
controls.minPolarAngle = Math.PI * 0.16;
controls.maxPolarAngle = Math.PI * 0.62;
controls.update();

camTransition = null;
controls.addEventListener("start", () => {
  camTransition = null;
});

goToPreset = function(name, custom) {
  // Gallery-fallback mode has no camera/controls/camTransition (all TDZ below
  // the WebGL throw) — bail before touching them.
  if (!renderer) return;
  const p = custom || CAM_PRESETS[name] || CAM_PRESETS.hall;
  camTransition = {
    t0: performance.now(),
    dur: 680,
    fromPos: camera.position.clone(),
    fromTarget: controls.target.clone(),
    pos: p.pos.clone(),
    target: p.target.clone(),
  };
  document.querySelectorAll(".dock-btn[data-cam]").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.cam === name);
  });
};

/* ------------------------------- lights ----------------------------------- */
const hemiLight = new THREE.HemisphereLight(0x8fa6d4, 0x3b2210, 0.88);
scene.add(hemiLight);

const keyLight = new THREE.DirectionalLight(0xffcf8b, 1.25);
keyLight.position.set(6, 16, 10);
keyLight.castShadow = !isSoftwareGl;
keyLight.shadow.mapSize.set(1024, 1024);
keyLight.shadow.camera.near = 1;
keyLight.shadow.camera.far = 65;
keyLight.shadow.camera.left = -18;
keyLight.shadow.camera.right = 18;
keyLight.shadow.camera.top = 28;
keyLight.shadow.camera.bottom = -28;
keyLight.shadow.bias = -0.0005;
keyLight.shadow.normalBias = 0.02;
scene.add(keyLight);

const rimLight = new THREE.DirectionalLight(0x7aa4e8, 0.25);
rimLight.position.set(-4, 11, -34);
scene.add(rimLight);

function candle(x, y, z, color = 0xffb35c, intensity = 16, dist = 24) {
  const l = new THREE.PointLight(color, intensity, dist, 1.85);
  l.position.set(x, y, z);
  // Store original intensity for flicker
  l.userData = { baseIntensity: intensity, phase: Math.random() * Math.PI * 2 };
  scene.add(l);
  registerCandleFlicker(l);
  return l;
}

/* --- CANDLE FLICKER ARRAY (M1: atmosphere) --- */
const candleLights = [];
function registerCandleFlicker(light) {
  if (light && !candleLights.includes(light)) candleLights.push(light);
}

/* ---------------------------- texture loading ----------------------------- */
const texLoader = new THREE.TextureLoader();
function loadArtTexture(url, { repeatX = 1, repeatY = 1 } = {}) {
  const t = texLoader.load(url);
  t.colorSpace = THREE.SRGBColorSpace;
  t.anisotropy = MAX_ANISO;
  if (repeatX !== 1 || repeatY !== 1) {
    t.wrapS = t.wrapT = THREE.RepeatWrapping;
    t.repeat.set(repeatX, repeatY);
  }
  return t;
}

const TEX_STAINED_GLASS = loadArtTexture("/src/assets/images/library_stained_glass_1797455930141.jpg");
const TEX_CARPET = loadArtTexture("/src/assets/images/library_tapestry_carpet_1797455930581.jpg", {
  repeatX: 1,
  repeatY: 4,
});
const TEX_RUG = loadArtTexture("/src/assets/images/library_tapestry_carpet_1797455930581.jpg");
const TEX_VAULT = loadArtTexture("/src/assets/images/library_vault_fresco_1797455931161.jpg", {
  repeatX: 1,
  repeatY: 3,
});
const TEX_MURAL = loadArtTexture("/src/assets/images/library_mural_alcove_1797455931615.jpg");
const TEX_CREST = loadArtTexture("/src/assets/images/library_parchment_crest_1797455931331.jpg");
const TEX_FLOWER_OF_LIFE = loadArtTexture("/desk/assets/flower-of-life.svg");

/* ---------------------------- procedural textures ------------------------- */
function parquetWoodTexture(base = "#4c2f18", dark = "#241408", grain = "#6a4424") {
  const c = document.createElement("canvas");
  c.width = c.height = 512;
  const g = c.getContext("2d");
  g.fillStyle = base;
  g.fillRect(0, 0, 512, 512);
  const rnd = seeded(base + dark + "parquet");
  const plankW = 64;
  const plankH = 128;
  for (let row = 0; row < 4; row++) {
    for (let col = 0; col < 8; col++) {
      const x = col * plankW;
      const y = (row * plankH + (col % 2) * 64) % 512;
      const shade = (rnd() - 0.5) * 18;
      g.fillStyle = `rgba(${86 + shade}, ${52 + shade * 0.6}, ${26 + shade * 0.3}, 0.55)`;
      g.fillRect(x + 1, y + 1, plankW - 2, plankH - 2);
      for (let k = 0; k < 24; k++) {
        g.fillStyle = k % 2 === 0 ? grain + "2a" : dark + "32";
        g.fillRect(x + 4 + rnd() * (plankW - 8), y + rnd() * (plankH - 20), 1.5, 16 + rnd() * 44);
      }
      g.strokeStyle = dark;
      g.lineWidth = 2;
      g.strokeRect(x, y, plankW, plankH);
    }
  }
  const t = new THREE.CanvasTexture(c);
  t.wrapS = t.wrapT = THREE.RepeatWrapping;
  t.colorSpace = THREE.SRGBColorSpace;
  t.anisotropy = MAX_ANISO;
  return t;
}

function stoneAshlarTexture() {
  const c = document.createElement("canvas");
  c.width = c.height = 512;
  const g = c.getContext("2d");
  g.fillStyle = "#2b231d";
  g.fillRect(0, 0, 512, 512);
  const rnd = seeded("ashlar");
  const rows = 8;
  const h = 512 / rows;
  for (let r = 0; r < rows; r++) {
    const offset = (r % 2) * 64;
    for (let x = -64; x < 512; x += 128) {
      const v = Math.floor(rnd() * 14) - 7;
      g.fillStyle = `rgb(${50 + v}, ${41 + v}, ${34 + v})`;
      g.fillRect(x + offset + 2, r * h + 2, 124, h - 4);
      for (let s = 0; s < 30; s++) {
        g.fillStyle = `rgba(255,240,210,${rnd() * 0.03})`;
        g.fillRect(x + offset + 4 + rnd() * 116, r * h + 4 + rnd() * (h - 8), 2, 2);
      }
    }
  }
  const t = new THREE.CanvasTexture(c);
  t.wrapS = t.wrapT = THREE.RepeatWrapping;
  t.colorSpace = THREE.SRGBColorSpace;
  t.anisotropy = MAX_ANISO;
  return t;
}

function tuftedVelvetTexture(base = "#5d181c", dark = "#2e0b0d") {
  const c = document.createElement("canvas");
  c.width = c.height = 256;
  const g = c.getContext("2d");
  g.fillStyle = base;
  g.fillRect(0, 0, 256, 256);
  const rnd = seeded(base + "velvet");
  for (let i = 0; i < 850; i++) {
    g.fillStyle = rnd() > 0.5 ? "rgba(255,215,195,0.035)" : "rgba(0,0,0,0.08)";
    g.fillRect(rnd() * 256, rnd() * 256, 2, 2);
  }
  g.strokeStyle = dark;
  g.lineWidth = 1.5;
  for (let i = -256; i < 512; i += 64) {
    g.beginPath();
    g.moveTo(i, 0);
    g.lineTo(i + 256, 256);
    g.moveTo(i + 256, 0);
    g.lineTo(i, 256);
    g.stroke();
  }
  const t = new THREE.CanvasTexture(c);
  t.wrapS = t.wrapT = THREE.RepeatWrapping;
  t.colorSpace = THREE.SRGBColorSpace;
  return t;
}

function bookSpineTexture(palette) {
  const c = document.createElement("canvas");
  c.width = 128;
  c.height = 512;
  const g = c.getContext("2d");
  const grad = g.createLinearGradient(0, 0, 128, 0);
  grad.addColorStop(0, palette.dark);
  grad.addColorStop(0.28, palette.leather);
  grad.addColorStop(0.55, palette.leather);
  grad.addColorStop(1, palette.dark);
  g.fillStyle = grad;
  g.fillRect(0, 0, 128, 512);

  const rnd = seeded(palette.leather);
  for (let i = 0; i < 420; i++) {
    g.fillStyle = rnd() > 0.5 ? "rgba(255,235,200,0.035)" : "rgba(0,0,0,0.07)";
    g.fillRect(rnd() * 128, rnd() * 512, 2 + rnd() * 4, 2 + rnd() * 4);
  }

  const bands = [42, 68, 165, 345, 444, 470];
  bands.forEach((y) => {
    g.fillStyle = "rgba(0,0,0,0.38)";
    g.fillRect(6, y + 6, 116, 6);
    const bg = g.createLinearGradient(0, y, 0, y + 8);
    bg.addColorStop(0, "#fff2c2");
    bg.addColorStop(0.5, palette.foil);
    bg.addColorStop(1, "#7c5e24");
    g.fillStyle = bg;
    g.fillRect(8, y, 112, 7);
  });

  g.fillStyle = "#19110a";
  g.fillRect(16, 92, 96, 56);
  g.strokeStyle = palette.foil;
  g.lineWidth = 3;
  g.strokeRect(18, 94, 92, 52);
  g.fillStyle = palette.foil;
  g.fillRect(30, 114, 68, 3);
  g.fillRect(38, 124, 52, 2);

  g.save();
  g.translate(64, 255);
  g.rotate(Math.PI / 4);
  g.strokeStyle = palette.foil;
  g.lineWidth = 3;
  g.strokeRect(-20, -20, 40, 40);
  g.fillStyle = palette.foil;
  g.fillRect(-5, -5, 10, 10);
  g.restore();

  const t = new THREE.CanvasTexture(c);
  t.colorSpace = THREE.SRGBColorSpace;
  t.anisotropy = MAX_ANISO;
  return t;
}

function giltPagesTexture() {
  const c = document.createElement("canvas");
  c.width = 128;
  c.height = 256;
  const g = c.getContext("2d");
  g.fillStyle = "#eadcb8";
  g.fillRect(0, 0, 128, 256);
  for (let x = 4; x < 128; x += 5) {
    g.fillStyle = x % 10 === 0 ? "rgba(155,115,58,0.24)" : "rgba(110,80,40,0.13)";
    g.fillRect(x, 0, 2, 256);
  }
  const t = new THREE.CanvasTexture(c);
  t.colorSpace = THREE.SRGBColorSpace;
  return t;
}

function openGrimoirePageTexture(title = "FOLIA") {
  const c = document.createElement("canvas");
  c.width = 512;
  c.height = 512;
  const g = c.getContext("2d");
  const pg = g.createLinearGradient(0, 0, 512, 0);
  pg.addColorStop(0, "#d8c49a");
  pg.addColorStop(0.5, "#efe2c2");
  pg.addColorStop(1, "#cdb78a");
  g.fillStyle = pg;
  g.fillRect(0, 0, 512, 512);
  g.strokeStyle = "#8a6228";
  g.lineWidth = 6;
  g.strokeRect(22, 22, 468, 468);
  g.strokeStyle = "#c9a24d";
  g.lineWidth = 2;
  g.strokeRect(32, 32, 448, 448);

  g.fillStyle = "#7a2323";
  g.font = "700 34px Cinzel, Georgia, serif";
  g.fillText(title, 56, 94);
  g.fillStyle = "#2b1c10";
  for (let y = 132; y < 440; y += 26) {
    const w = 320 + ((y * 37) % 80);
    g.fillRect(56, y, w, 4);
  }
  g.strokeStyle = "#a37b2c";
  g.lineWidth = 3;
  g.beginPath();
  g.arc(380, 350, 56, 0, Math.PI * 2);
  g.stroke();
  g.beginPath();
  g.arc(380, 350, 36, 0, Math.PI * 2);
  g.stroke();

  const t = new THREE.CanvasTexture(c);
  t.colorSpace = THREE.SRGBColorSpace;
  t.anisotropy = MAX_ANISO;
  return t;
}

function labelTexture(text, { bg = "#21150c", fg = "#f2e2bd", border = "#c9a24d", w = 512, h = 128 } = {}) {
  const c = document.createElement("canvas");
  c.width = w;
  c.height = h;
  const g = c.getContext("2d");
  const grad = g.createLinearGradient(0, 0, 0, h);
  grad.addColorStop(0, "#2e1e11");
  grad.addColorStop(1, bg);
  g.fillStyle = grad;
  g.fillRect(0, 0, w, h);
  g.strokeStyle = border;
  g.lineWidth = 5;
  g.strokeRect(8, 8, w - 16, h - 16);
  g.strokeStyle = "rgba(242,226,189,0.28)";
  g.lineWidth = 1.5;
  g.strokeRect(16, 16, w - 32, h - 32);
  g.fillStyle = border;
  [
    [22, 22],
    [w - 22, 22],
    [22, h - 22],
    [w - 22, h - 22],
  ].forEach(([cx, cy]) => {
    g.beginPath();
    g.arc(cx, cy, 4, 0, Math.PI * 2);
    g.fill();
  });
  g.fillStyle = fg;
  g.font = `600 ${Math.round(h * 0.34)}px Cinzel, Georgia, serif`;
  g.textAlign = "center";
  g.textBaseline = "middle";
  g.fillText(text, w / 2, h / 2 + 2, w - 52);
  const t = new THREE.CanvasTexture(c);
  t.colorSpace = THREE.SRGBColorSpace;
  t.anisotropy = MAX_ANISO;
  return t;
}

function softGlowSpriteTexture(inner = "rgba(255,224,150,0.95)", outer = "rgba(255,140,40,0)") {
  const c = document.createElement("canvas");
  c.width = c.height = 128;
  const g = c.getContext("2d");
  const grd = g.createRadialGradient(64, 64, 2, 64, 64, 62);
  grd.addColorStop(0, inner);
  grd.addColorStop(0.35, "rgba(255,190,95,0.45)");
  grd.addColorStop(1, outer);
  g.fillStyle = grd;
  g.fillRect(0, 0, 128, 128);
  const t = new THREE.CanvasTexture(c);
  t.colorSpace = THREE.SRGBColorSpace;
  return t;
}

/* ------------------------------- materials -------------------------------- */
const floorTex = parquetWoodTexture("#4a2d16", "#211207", "#6e4726");
floorTex.repeat.set(6, 15);
const oakTex = parquetWoodTexture("#56361b", "#2a1809", "#784e29");
oakTex.repeat.set(2, 2);
const stoneTex = stoneAshlarTexture();
stoneTex.repeat.set(8, 3);
const velvetTex = tuftedVelvetTexture();

const matFloor = new THREE.MeshStandardMaterial({ map: floorTex, roughness: 0.68, metalness: 0.04 });
const matStone = new THREE.MeshStandardMaterial({ map: stoneTex, roughness: 0.85, metalness: 0.05 });
const matOak = new THREE.MeshStandardMaterial({ map: oakTex, roughness: 0.56, metalness: 0.06 });
const matMahogany = new THREE.MeshStandardMaterial({ color: 0x3b1f12, roughness: 0.46, metalness: 0.1 });
const matWalnut = new THREE.MeshStandardMaterial({ color: 0x26150c, roughness: 0.6, metalness: 0.06 });
const matVelvet = new THREE.MeshStandardMaterial({ map: velvetTex, roughness: 0.86, metalness: 0.04 });
const matBrass = new THREE.MeshPhysicalMaterial({
  color: 0xd4aa4f,
  roughness: 0.24,
  metalness: 0.92,
  clearcoat: 0.35,
  anisotropy: 0.6,
});
const matGold = new THREE.MeshPhysicalMaterial({
  color: 0xe6c368,
  roughness: 0.2,
  metalness: 0.95,
  emissive: 0x422a06,
  emissiveIntensity: 0.22,
});
const matIron = new THREE.MeshStandardMaterial({ color: 0x232026, roughness: 0.48, metalness: 0.82 });
const matWax = new THREE.MeshStandardMaterial({ color: 0xf4ead2, roughness: 0.65, metalness: 0.02 });
const matPages = new THREE.MeshStandardMaterial({ map: giltPagesTexture(), roughness: 0.8 });
const matGlow = (color, i = 1) =>
  new THREE.MeshStandardMaterial({ color, emissive: color, emissiveIntensity: i, roughness: 0.35 });

const bookSpineMats = BOOK_PALETTES.map(
  (p) =>
    new THREE.MeshStandardMaterial({
      map: bookSpineTexture(p),
      roughness: 0.52,
      metalness: 0.16,
    })
);
const bookBoardMats = BOOK_PALETTES.map(
  (p) =>
    new THREE.MeshStandardMaterial({
      color: new THREE.Color(p.leather),
      roughness: 0.66,
      metalness: 0.08,
    })
);

const TEX_GLOW_SPRITE = softGlowSpriteTexture();
const TEX_SAPPHIRE_SPRITE = softGlowSpriteTexture("rgba(180,225,255,0.95)", "rgba(70,130,240,0)");
const TEX_PAGE_OPEN = openGrimoirePageTexture("LIBER");

function addPart(geo, mat, x, y, z, parent = scene, cast = false, recv = false) {
  const m = new THREE.Mesh(geo, mat);
  m.position.set(x, y, z);
  if (cast && !isSoftwareGl) m.castShadow = true;
  if (recv && !isSoftwareGl) m.receiveShadow = true;
  parent.add(m);
  return m;
}

/* --------------------- sculpted hardcover book geometry ------------------- */
// Combines rounded spine, raised 3D spine cords, overhanging covers, and recessed parchment page block
// into ONE single multi-material BufferGeometry (material 0 = spine, 1 = leather cover, 2 = pages, 3 = brass bands)
function buildSculptedBookGeometry() {
  const parts = []; // { geo, matIdx }

  // Helper: convert any BufferGeometry into non-indexed with pos/norm/uv
  const pushGeo = (g, matIdx, tx = 0, ty = 0, tz = 0, rx = 0, ry = 0, rz = 0) => {
    const ng = g.index ? g.toNonIndexed() : g.clone();
    if (rx) ng.rotateX(rx);
    if (ry) ng.rotateY(ry);
    if (rz) ng.rotateZ(rz);
    if (tx || ty || tz) ng.translate(tx, ty, tz);
    if (!ng.attributes.normal) ng.computeVertexNormals();
    if (!ng.attributes.uv) {
      const n = ng.attributes.position.count;
      ng.setAttribute("uv", new THREE.BufferAttribute(new Float32Array(n * 2), 2));
    }
    parts.push({ geo: ng, matIdx });
  };

  // Unit dimensions (w = 1, h = 1, d = 1), scaled per volume at placement
  // 1. Recessed parchment page block (inset on top, bottom, and fore-edge -z)
  pushGeo(new THREE.BoxGeometry(0.76, 0.93, 0.88), 2, 0, 0, -0.04);

  // 2. Left & right overhanging leather cover boards
  pushGeo(new THREE.BoxGeometry(0.11, 1.0, 0.92), 1, -0.435, 0, -0.02);
  pushGeo(new THREE.BoxGeometry(0.11, 1.0, 0.92), 1, 0.435, 0, -0.02);

  // 3. Curved rounded leather spine along +z facing edge
  const spineCyl = new THREE.CylinderGeometry(0.49, 0.49, 1.0, 10, 1, false, -Math.PI / 2, Math.PI);
  pushGeo(spineCyl, 0, 0, 0, 0.42);

  // 4. Raised 3D spine cords/bands across the rounded spine
  for (const bandY of [-0.36, -0.14, 0.14, 0.36]) {
    const cord = new THREE.CylinderGeometry(0.525, 0.525, 0.04, 10, 1, false, -Math.PI / 2, Math.PI);
    pushGeo(cord, 3, 0, bandY, 0.42);
  }

  let totalVerts = 0;
  for (const p of parts) totalVerts += p.geo.attributes.position.count;
  const pos = new Float32Array(totalVerts * 3);
  const norm = new Float32Array(totalVerts * 3);
  const uv = new Float32Array(totalVerts * 2);

  const merged = new THREE.BufferGeometry();
  let offset = 0;
  for (const p of parts) {
    const count = p.geo.attributes.position.count;
    pos.set(p.geo.attributes.position.array, offset * 3);
    norm.set(p.geo.attributes.normal.array, offset * 3);
    uv.set(p.geo.attributes.uv.array, offset * 2);
    merged.addGroup(offset, count, p.matIdx);
    offset += count;
    p.geo.dispose();
  }
  merged.setAttribute("position", new THREE.BufferAttribute(pos, 3));
  merged.setAttribute("normal", new THREE.BufferAttribute(norm, 3));
  merged.setAttribute("uv", new THREE.BufferAttribute(uv, 2));
  return merged;
}

const SCULPTED_BOOK_GEO = buildSculptedBookGeometry();

function makeBookMesh(w, h, d, idx) {
  const sMat = bookSpineMats[idx % bookSpineMats.length];
  const bMat = bookBoardMats[idx % bookBoardMats.length];
  const m = new THREE.Mesh(SCULPTED_BOOK_GEO, [sMat, bMat, matPages, matGold]);
  m.scale.set(w, h, d);
  if (!isSoftwareGl) m.castShadow = true;
  return m;
}

/* ------------------------------ interactables ------------------------------ */
const interactables = [];
const shelfBookSlots = new Map(); // shelfId -> [{ mesh, defaultTitle }]
const panelBookSlots = new Map(); // panelId -> [{ mesh }]

function markInteract(mesh, data, tip) {
  mesh.userData.interact = data;
  mesh.userData.tip = tip;
  interactables.push(mesh);
  return mesh;
}

/* ==================== GRAND HALL & TWO-STORY WRAPAROUND BALCONY ==================== */
const HALL_W = 24.4;
const HALL_L = 56;
const GALLERY_Y = 5.2;
const VAULT_SPRING_Y = 11.4;

// Parquet floor
const floor = new THREE.Mesh(new THREE.PlaneGeometry(HALL_W + 6, HALL_L + 10), matFloor);
floor.rotation.x = -Math.PI / 2;
if (!isSoftwareGl) floor.receiveShadow = true;
scene.add(floor);

// Woven Persian central runner carpet (leads from front entrance past Jarvis's center desk to the fireside hearth)
const carpetMat = new THREE.MeshStandardMaterial({ map: TEX_CARPET, roughness: 0.92, metalness: 0.02 });
const carpet = new THREE.Mesh(new THREE.BoxGeometry(4.2, 0.03, HALL_L - 12), carpetMat);
carpet.position.set(0, 0.022, 0);
if (!isSoftwareGl) carpet.receiveShadow = true;
scene.add(carpet);

for (let z = -20; z <= 22; z += 10.5) {
  const rod = new THREE.Mesh(new THREE.CylinderGeometry(0.035, 0.035, 4.4, 12), matBrass);
  rod.rotation.z = Math.PI / 2;
  rod.position.set(0, 0.042, z);
  scene.add(rod);
}

// Stone outer walls & mahogany wainscoting
const sideWallGeo = new THREE.BoxGeometry(0.8, 12.4, HALL_L + 8);
addPart(sideWallGeo, matStone, -(HALL_W / 2 + 0.4), 6.2, 0, scene, false, true);
addPart(sideWallGeo, matStone, HALL_W / 2 + 0.4, 6.2, 0, scene, false, true);

const endWallGeo = new THREE.BoxGeometry(HALL_W + 4, 24.0, 0.9);
addPart(endWallGeo, matStone, 0, 12.0, -(HALL_L / 2 + 0.5), scene, false, true);
addPart(endWallGeo, matStone, 0, 12.0, HALL_L / 2 + 0.5, scene, false, true);

for (const side of [-1, 1]) {
  addPart(new THREE.BoxGeometry(0.18, 1.4, HALL_L + 4), matMahogany, side * (HALL_W / 2 - 0.06), 0.7, 0);
  addPart(new THREE.BoxGeometry(0.24, 0.14, HALL_L + 4), matBrass, side * (HALL_W / 2 - 0.08), 1.42, 0);
  addPart(new THREE.BoxGeometry(0.34, 0.34, HALL_L + 4), matMahogany, side * (HALL_W / 2 - 0.12), VAULT_SPRING_Y - 0.05, 0);
}

// Vaulted celestial fresco barrel ceiling overhead
const vaultGeo = new THREE.CylinderGeometry(
  HALL_W / 2 + 0.35,
  HALL_W / 2 + 0.35,
  HALL_L + 6,
  36,
  1,
  true,
  0,
  Math.PI
);
const vaultMat = new THREE.MeshStandardMaterial({
  map: TEX_VAULT,
  side: THREE.BackSide,
  roughness: 0.72,
  metalness: 0.08,
  emissive: 0x161c36,
  emissiveIntensity: 0.34,
});
const vaultMesh = new THREE.Mesh(vaultGeo, vaultMat);
vaultMesh.rotation.z = Math.PI / 2;
vaultMesh.rotation.y = Math.PI / 2;
vaultMesh.position.set(0, VAULT_SPRING_Y, 0);
scene.add(vaultMesh);

// Transverse Gothic vault ribs + corbels + gilded keystones
for (let z = -24; z <= 24; z += 12) {
  const rib = new THREE.Mesh(new THREE.TorusGeometry(HALL_W / 2 + 0.05, 0.25, 10, 40, Math.PI), matMahogany);
  rib.position.set(0, VAULT_SPRING_Y, z);
  scene.add(rib);

  const trimRib = new THREE.Mesh(new THREE.TorusGeometry(HALL_W / 2 - 0.16, 0.07, 8, 40, Math.PI), matBrass);
  trimRib.position.set(0, VAULT_SPRING_Y, z);
  scene.add(trimRib);

  for (const side of [-1, 1]) {
    addPart(new THREE.BoxGeometry(0.45, 0.9, 0.55), matMahogany, side * (HALL_W / 2 - 0.18), VAULT_SPRING_Y - 0.38, z);
  }
  const keystone = new THREE.Mesh(new THREE.OctahedronGeometry(0.34, 1), matGold);
  keystone.position.set(0, VAULT_SPRING_Y + HALL_W / 2 - 0.24, z);
  scene.add(keystone);
}

/* --------------------- radiant rose stained-glass window ------------------- */
const roseGrp = new THREE.Group();
roseGrp.position.set(0, 14.5, -(HALL_L / 2 - 0.04));

const roseGlassMat = new THREE.MeshStandardMaterial({
  map: TEX_STAINED_GLASS,
  emissiveMap: TEX_STAINED_GLASS,
  emissive: new THREE.Color(0xc8954a),
  emissiveIntensity: 0.65,
  roughness: 0.3,
  metalness: 0.08,
});
roseGrp.add(new THREE.Mesh(new THREE.CircleGeometry(4.4, 48), roseGlassMat));
roseGrp.add(new THREE.Mesh(new THREE.TorusGeometry(4.5, 0.3, 14, 48), matStone));
const innerRoseRing = new THREE.Mesh(new THREE.TorusGeometry(4.32, 0.11, 10, 48), matBrass);
innerRoseRing.position.z = 0.08;
roseGrp.add(innerRoseRing);
// The house seal: a real local vector engraving set into the rose window.
const flowerOfLife = new THREE.Mesh(
  new THREE.PlaneGeometry(7.65, 7.65),
  new THREE.MeshBasicMaterial({
    map: TEX_FLOWER_OF_LIFE,
    transparent: true,
    opacity: 0.92,
    depthWrite: false,
    toneMapped: false,
  })
);
flowerOfLife.position.z = 0.14;
flowerOfLife.name = "Flower of Life — the house seal";
roseGrp.add(flowerOfLife);

const beamCanvas = document.createElement("canvas");
beamCanvas.width = 64;
beamCanvas.height = 256;
const bg = beamCanvas.getContext("2d");
const bGrad = bg.createLinearGradient(0, 0, 0, 256);
bGrad.addColorStop(0, "rgba(255,212,140,0.2)");
bGrad.addColorStop(0.55, "rgba(255,196,120,0.07)");
bGrad.addColorStop(1, "rgba(255,180,100,0)");
bg.fillStyle = bGrad;
bg.fillRect(0, 0, 64, 256);
const beamTex = new THREE.CanvasTexture(beamCanvas);
beamTex.colorSpace = THREE.SRGBColorSpace;
const rayMat = new THREE.MeshBasicMaterial({
  map: beamTex,
  transparent: true,
  opacity: 0.42,
  blending: THREE.AdditiveBlending,
  depthWrite: false,
  side: THREE.DoubleSide,
});
for (const [rx, ry, rScale] of [
  [0, 14.0, 1],
  [-1.3, 13.5, 0.72],
  [1.3, 13.5, 0.72],
]) {
  const beam = new THREE.Mesh(new THREE.ConeGeometry(4.1 * rScale, 18, 24, 1, true), rayMat);
  beam.position.set(rx, ry - 4.2, -(HALL_L / 2 - 6.5));
  beam.rotation.x = Math.PI * 0.34;
  beam.rotation.z = -rx * 0.05;
  scene.add(beam);
}
scene.add(roseGrp);
registerCandleFlicker(candle(0, 13.8, -(HALL_L / 2 - 2.6), 0xffcb82, 24, 28));

/* --------------- TRUE TWO-STORY WRAPAROUND BALCONY & COLONNADE ------------ */
function makeFlutedColumn(x, z) {
  const col = new THREE.Group();
  col.position.set(x, 0, z);
  addPart(new THREE.CylinderGeometry(0.42, 0.46, 0.35, 8), matStone, 0, 0.175, 0, col, true, true);
  addPart(new THREE.TorusGeometry(0.32, 0.07, 10, 24), matBrass, 0, 0.38, 0, col).rotation.x = Math.PI / 2;
  addPart(new THREE.CylinderGeometry(0.26, 0.31, GALLERY_Y - 0.95, 14), matOak, 0, GALLERY_Y / 2 - 0.02, 0, col, true, true);
  addPart(new THREE.TorusGeometry(0.31, 0.06, 10, 24), matBrass, 0, GALLERY_Y - 0.52, 0, col).rotation.x = Math.PI / 2;
  addPart(new THREE.CylinderGeometry(0.44, 0.28, 0.34, 8), matMahogany, 0, GALLERY_Y - 0.25, 0, col, true, true);
  scene.add(col);
}

const balusterProfile = [
  new THREE.Vector2(0.06, 0),
  new THREE.Vector2(0.07, 0.12),
  new THREE.Vector2(0.035, 0.28),
  new THREE.Vector2(0.065, 0.52),
  new THREE.Vector2(0.03, 0.8),
  new THREE.Vector2(0.06, 0.96),
];
const balusterGeo = new THREE.LatheGeometry(balusterProfile, 12);

const BALCONY_DEPTH = 4.5;
const INNER_X = HALL_W / 2 - BALCONY_DEPTH; // 7.7
const BACK_EDGE_Z = -(HALL_L / 2 - BALCONY_DEPTH); // -23.5
const FRONT_EDGE_Z = HALL_L / 2 - BALCONY_DEPTH; // +23.5

// Side wraparound decks (Left & Right)
for (const side of [-1, 1]) {
  const deckX = side * (HALL_W / 2 - BALCONY_DEPTH / 2);
  const railX = side * INNER_X;

  addPart(new THREE.BoxGeometry(BALCONY_DEPTH, 0.38, HALL_L), matOak, deckX, GALLERY_Y - 0.19, 0, scene, false, true);
  addPart(new THREE.BoxGeometry(0.2, 0.46, HALL_L - BALCONY_DEPTH * 2 + 0.4), matMahogany, railX, GALLERY_Y - 0.18, 0);
  addPart(new THREE.BoxGeometry(0.14, 0.08, HALL_L - BALCONY_DEPTH * 2 + 0.4), matBrass, railX, GALLERY_Y + 0.06, 0);

  const railLen = HALL_L - BALCONY_DEPTH * 2;
  addPart(new THREE.CylinderGeometry(0.06, 0.06, railLen, 12), matBrass, railX, GALLERY_Y + 1.02, 0).rotation.x = Math.PI / 2;
  for (let z = BACK_EDGE_Z + 0.8; z <= FRONT_EDGE_Z - 0.8; z += 1.45) {
    addPart(balusterGeo, matMahogany, railX, GALLERY_Y + 0.05, z, scene);
  }

  // Columns & Gothic arches supporting the side balconies
  const colZs = [];
  for (let z = BACK_EDGE_Z; z <= FRONT_EDGE_Z; z += 7.8) colZs.push(z);
  colZs.forEach((z) => makeFlutedColumn(railX + side * 0.06, z));

  for (let i = 0; i < colZs.length - 1; i++) {
    const midZ = (colZs[i] + colZs[i + 1]) / 2;
    const span = (colZs[i + 1] - colZs[i]) / 2;
    const arch = new THREE.Mesh(new THREE.TorusGeometry(span * 0.92, 0.15, 10, 24, Math.PI), matMahogany);
    arch.rotation.y = Math.PI / 2;
    arch.position.set(railX + side * 0.06, GALLERY_Y - span * 0.92 - 0.15, midZ);
    scene.add(arch);
  }
}

// Back & Front wraparound balcony bridges (joining left & right balconies cleanly into a full wraparound!)
for (const zSign of [-1, 1]) {
  const deckZ = zSign * (HALL_L / 2 - BALCONY_DEPTH / 2);
  const railZ = zSign * (HALL_L / 2 - BALCONY_DEPTH);
  const bridgeSpan = INNER_X * 2;

  addPart(new THREE.BoxGeometry(bridgeSpan + 0.2, 0.38, BALCONY_DEPTH), matOak, 0, GALLERY_Y - 0.19, deckZ, scene, false, true);
  addPart(new THREE.BoxGeometry(bridgeSpan + 0.2, 0.46, 0.2), matMahogany, 0, GALLERY_Y - 0.18, railZ);
  addPart(new THREE.BoxGeometry(bridgeSpan + 0.2, 0.08, 0.14), matBrass, 0, GALLERY_Y + 0.06, railZ);

  addPart(new THREE.CylinderGeometry(0.06, 0.06, bridgeSpan, 12), matBrass, 0, GALLERY_Y + 1.02, railZ).rotation.z =
    Math.PI / 2;
  for (let x = -INNER_X + 0.8; x <= INNER_X - 0.8; x += 1.45) {
    addPart(balusterGeo, matMahogany, x, GALLERY_Y + 0.05, railZ, scene);
  }

  // Supporting columns flanking the center (leaving wide open sightline to the center-back fireplace!)
  for (const cx of [-4.1, 4.1]) {
    makeFlutedColumn(cx, railZ + zSign * 0.06);
  }
  const centerArch = new THREE.Mesh(new THREE.TorusGeometry(4.05, 0.16, 10, 28, Math.PI), matMahogany);
  centerArch.scale.set(1, 0.42, 1);
  centerArch.position.set(0, GALLERY_Y - 1.95, railZ + zSign * 0.06);
  scene.add(centerArch);
}

// Heraldic Library Crest medallion mounted prominently on the back wraparound balcony fascia above the fireplace
const crestGrp = new THREE.Group();
crestGrp.position.set(0, GALLERY_Y + 0.3, BACK_EDGE_Z + 0.18);
crestGrp.add(
  new THREE.Mesh(
    new THREE.CircleGeometry(1.15, 36),
    new THREE.MeshStandardMaterial({ map: TEX_CREST, roughness: 0.42, metalness: 0.25, emissive: 0x261606, emissiveIntensity: 0.25 })
  )
);
const crestBezel = new THREE.Mesh(new THREE.TorusGeometry(1.18, 0.08, 12, 40), matBrass);
crestBezel.position.z = 0.03;
crestGrp.add(crestBezel);
scene.add(crestGrp);

/* --------------------- 2F REAR CENTER: THE LIBRARIAN'S OFFICE --------------- */
// A real upstairs destination on the same rear-wall axis as the hearth below.
// It opens the existing Librarian workroom; it is not a fabricated panel room.
const librarianOffice = new THREE.Group();
librarianOffice.name = "Librarian's Office — rear second floor, above the fireplace";
librarianOffice.position.set(0, GALLERY_Y, -(HALL_L / 2 - 0.08));

// Carved stone threshold and mahogany architectural surround.
addPart(new THREE.BoxGeometry(5.5, 0.18, 0.9), matStone, 0, 0.09, 0.28, librarianOffice, false, true);
addPart(new THREE.BoxGeometry(4.35, 0.22, 0.42), matMahogany, 0, 3.28, 0.13, librarianOffice, true);
addPart(new THREE.BoxGeometry(4.62, 0.09, 0.48), matBrass, 0, 3.43, 0.15, librarianOffice);
for (const side of [-1, 1]) {
  addPart(new THREE.BoxGeometry(0.38, 3.45, 0.4), matMahogany, side * 1.55, 1.73, 0.12, librarianOffice, true);
  addPart(new THREE.BoxGeometry(0.07, 3.2, 0.045), matBrass, side * 1.55, 1.72, 0.35, librarianOffice);
  addPart(new THREE.CylinderGeometry(0.24, 0.3, 0.22, 12), matStone, side * 1.55, 0.22, 0.13, librarianOffice);
  addPart(new THREE.CylinderGeometry(0.3, 0.23, 0.24, 12), matBrass, side * 1.55, 3.18, 0.13, librarianOffice);
}

// Stained-glass transom: the same real house artwork used by the rose window.
const officeGlass = new THREE.MeshStandardMaterial({
  map: TEX_STAINED_GLASS,
  emissiveMap: TEX_STAINED_GLASS,
  emissive: 0xc28a45,
  emissiveIntensity: 0.62,
  roughness: 0.34,
  metalness: 0.08,
});
addPart(new THREE.PlaneGeometry(2.68, 0.7), officeGlass, 0, 3.76, 0.22, librarianOffice);
const officeArch = new THREE.Mesh(new THREE.TorusGeometry(1.56, 0.15, 12, 40, Math.PI), matMahogany);
officeArch.position.set(0, 3.24, 0.18);
librarianOffice.add(officeArch);
const officeArchGold = new THREE.Mesh(new THREE.TorusGeometry(1.39, 0.045, 10, 40, Math.PI), matBrass);
officeArchGold.position.set(0, 3.24, 0.35);
librarianOffice.add(officeArchGold);

// Two oak leaves with recessed panels, raised brass inlay and meeting stile.
const officeDoorMat = new THREE.MeshStandardMaterial({ map: oakTex, roughness: 0.48, metalness: 0.08 });
const officeDoors = [];
for (const side of [-1, 1]) {
  const leaf = addPart(
    new THREE.BoxGeometry(1.27, 2.96, 0.18),
    officeDoorMat,
    side * 0.65,
    1.55,
    0.2,
    librarianOffice,
    true
  );
  leaf.name = side < 0 ? "Librarian's Office — left oak door" : "Librarian's Office — right oak door";
  officeDoors.push(leaf);
  for (const [py, ph] of [[0.86, 0.88], [2.12, 1.02]]) {
    addPart(new THREE.BoxGeometry(0.87, ph, 0.055), matWalnut, side * 0.65, py, 0.315, librarianOffice);
    addPart(new THREE.BoxGeometry(0.77, ph - 0.1, 0.035), matMahogany, side * 0.65, py, 0.35, librarianOffice);
  }
  addPart(new THREE.BoxGeometry(0.035, 2.64, 0.035), matBrass, side * 0.13, 1.55, 0.34, librarianOffice);
  addPart(new THREE.SphereGeometry(0.075, 12, 12), matGold, side * 0.18, 1.48, 0.42, librarianOffice);
}
addPart(new THREE.BoxGeometry(0.08, 2.98, 0.08), matBrass, 0, 1.55, 0.36, librarianOffice);

// Gilded office nameplate, physically mounted beneath the transom.
const officePlate = new THREE.Mesh(
  new THREE.PlaneGeometry(3.45, 0.5),
  new THREE.MeshStandardMaterial({
    map: labelTexture("LIBRARIAN'S OFFICE", { w: 640, h: 112 }),
    roughness: 0.38,
    metalness: 0.28,
    emissive: 0x241607,
    emissiveIntensity: 0.25,
  })
);
officePlate.position.set(0, 4.36, 0.3);
librarianOffice.add(officePlate);
addPart(new THREE.BoxGeometry(3.58, 0.58, 0.05), matBrass, 0, 4.36, 0.25, librarianOffice);

// Warm lanterns and small sculpted flames mark the occupied upstairs room.
// M4: collected so the glow can track the library's presence state.
const officeLanternGlows = [];
for (const side of [-1, 1]) {
  const lx = side * 2.18;
  addPart(new THREE.BoxGeometry(0.1, 0.48, 0.16), matIron, lx, 2.54, 0.18, librarianOffice);
  addPart(new THREE.ConeGeometry(0.22, 0.18, 8), matBrass, lx, 2.9, 0.32, librarianOffice);
  addPart(new THREE.SphereGeometry(0.13, 12, 12), matGlow(0xffbd62, 1.5), lx, 2.62, 0.34, librarianOffice);
  const glow = new THREE.Sprite(new THREE.SpriteMaterial({
    map: TEX_GLOW_SPRITE,
    color: 0xffb85c,
    transparent: true,
    opacity: 0.58,
    blending: THREE.AdditiveBlending,
    depthWrite: false,
  }));
  glow.position.set(lx, 2.62, 0.42);
  glow.scale.set(0.95, 0.95, 1);
  librarianOffice.add(glow);
  officeLanternGlows.push(glow);
}

const officeInteraction = { kind: "librarianOffice" };
const officeTip = "Enter the Librarian's Office above the fireplace";
officeDoors.forEach((door) => markInteract(door, officeInteraction, officeTip));
markInteract(officePlate, officeInteraction, officeTip);
scene.add(librarianOffice);

/* --------------------------- spiral staircases to 2F balcony --------------- */
for (const sx of [-6.0, 6.0]) {
  const stairGrp = new THREE.Group();
  stairGrp.position.set(sx, 0, 18.8);
  addPart(new THREE.CylinderGeometry(0.16, 0.22, GALLERY_Y + 1.2, 16), matIron, 0, (GALLERY_Y + 1.2) / 2, 0, stairGrp);
  addPart(new THREE.SphereGeometry(0.24, 14, 14), matBrass, 0, GALLERY_Y + 1.32, 0, stairGrp);

  const steps = 16;
  const railPts = [];
  const dir = sx < 0 ? 1 : -1;
  for (let i = 0; i < steps; i++) {
    const a = dir * ((i / steps) * Math.PI * 1.55 - Math.PI * 0.35);
    const y = (i / steps) * GALLERY_Y;
    const tread = new THREE.Mesh(new THREE.BoxGeometry(1.4, 0.09, 0.42), matOak);
    tread.position.set(Math.cos(a) * 0.8, y + 0.08, Math.sin(a) * 0.8);
    tread.rotation.y = -a;
    stairGrp.add(tread);

    const post = new THREE.Mesh(new THREE.CylinderGeometry(0.024, 0.024, 0.9, 8), matBrass);
    post.position.set(Math.cos(a) * 1.38, y + 0.53, Math.sin(a) * 1.38);
    stairGrp.add(post);
    railPts.push(new THREE.Vector3(Math.cos(a) * 1.38, y + 0.98, Math.sin(a) * 1.38));
  }
  const railCurve = new THREE.CatmullRomCurve3(railPts);
  stairGrp.add(new THREE.Mesh(new THREE.TubeGeometry(railCurve, 36, 0.045, 8, false), matBrass));
  scene.add(stairGrp);
}

/* --------------------- 1F BACK MIDDLE: GRAND FIREPLACE & READING CHAIRS --- */
const hearthEmberLights = [];
const hearthFlames = [];
{
  const fp = new THREE.Group();
  fp.position.set(0, 0, -(HALL_L / 2 - 0.9));

  // Carved stone hearth dais, firebox & chimney breast rising beneath the back wraparound balcony
  addPart(new THREE.BoxGeometry(5.6, 0.24, 1.85), matStone, 0, 0.12, 0.45, fp, false, true);
  addPart(new THREE.BoxGeometry(0.95, 2.75, 1.3), matStone, -1.9, 1.5, 0.2, fp, true, true);
  addPart(new THREE.BoxGeometry(0.95, 2.75, 1.3), matStone, 1.9, 1.5, 0.2, fp, true, true);
  addPart(new THREE.BoxGeometry(5.1, 0.46, 1.45), matMahogany, 0, 3.05, 0.3, fp, true);
  addPart(new THREE.BoxGeometry(5.26, 0.14, 1.56), matOak, 0, 3.35, 0.32, fp);
  addPart(new THREE.BoxGeometry(3.8, 2.1, 0.85), matStone, 0, 4.4, 0.05, fp);

  // Dark arched firebox & brass hearth fender
  addPart(new THREE.BoxGeometry(2.85, 2.45, 0.4), new THREE.MeshStandardMaterial({ color: 0x0e0705, roughness: 1 }), 0, 1.42, -0.08, fp);
  addPart(new THREE.BoxGeometry(3.6, 0.14, 0.12), matBrass, 0, 0.3, 1.18, fp);
  for (const fx of [-1.75, 1.75]) addPart(new THREE.SphereGeometry(0.11, 10, 10), matBrass, fx, 0.42, 1.18, fp);

  // Wrought-iron log grate + crossed split oak logs
  for (const ax of [-0.65, 0.65]) addPart(new THREE.BoxGeometry(0.08, 0.36, 0.72), matIron, ax, 0.38, 0.35, fp);
  for (const [lx, ly, lz, rot] of [
    [-0.32, 0.56, 0.28, 0.26],
    [0.34, 0.58, 0.32, -0.22],
    [0, 0.68, 0.36, 0.05],
    [-0.1, 0.48, 0.44, -0.1],
  ]) {
    const log = new THREE.Mesh(new THREE.CylinderGeometry(0.13, 0.15, 1.55, 10), matWalnut);
    log.rotation.z = Math.PI / 2 + rot;
    log.position.set(lx, ly, lz);
    fp.add(log);
  }

  // Deep crimson glowing coals + soft organic dancing flame sprites (warm realistic hearth)
  const emberBed = new THREE.Mesh(new THREE.SphereGeometry(0.78, 14, 10), matGlow(0xc83208, 1.35));
  emberBed.scale.set(1.4, 0.18, 0.68);
  emberBed.position.set(0, 0.38, 0.34);
  fp.add(emberBed);

  for (let f = 0; f < 9; f++) {
    const flameSp = new THREE.Sprite(
      new THREE.SpriteMaterial({
        map: TEX_GLOW_SPRITE,
        color: f % 2 === 0 ? 0xff7b1c : 0xffbd48,
        transparent: true,
        opacity: 0.72,
        blending: THREE.AdditiveBlending,
        depthWrite: false,
      })
    );
    const fx = ((f - 4) / 4) * 0.85;
    const baseW = 0.72 + (1 - Math.abs(fx)) * 0.35;
    const baseH = 1.05 + (1 - Math.abs(fx)) * 0.6;
    flameSp.position.set(fx, 0.74 + (f % 3) * 0.14, 0.36 + (f % 2) * 0.06);
    flameSp.scale.set(baseW, baseH, 1);
    fp.add(flameSp);
    hearthFlames.push({ mesh: flameSp, baseW, baseH, baseY: flameSp.position.y, phase: f * 1.15 });
  }

  const flameHalo = new THREE.Sprite(
    new THREE.SpriteMaterial({ map: TEX_GLOW_SPRITE, color: 0xff8c2c, transparent: true, opacity: 0.68, blending: THREE.AdditiveBlending, depthWrite: false })
  );
  flameHalo.position.set(0, 1.15, 0.45);
  flameHalo.scale.set(3.4, 2.5, 1);
  fp.add(flameHalo);

  // Framed oil painting over the fireplace mantel
  addPart(new THREE.BoxGeometry(2.3, 1.55, 0.14), matMahogany, 0, 4.25, 0.5, fp);
  addPart(new THREE.BoxGeometry(2.12, 1.38, 0.16), matBrass, 0, 4.25, 0.51, fp);
  addPart(
    new THREE.PlaneGeometry(1.94, 1.22),
    new THREE.MeshStandardMaterial({ map: TEX_MURAL, roughness: 0.55, emissive: 0x1a1524, emissiveIntensity: 0.25 }),
    0,
    4.25,
    0.6,
    fp
  );

  scene.add(fp);
  hearthEmberLights.push(candle(0, 1.55, -(HALL_L / 2 - 2.6), 0xff8c38, 36, 26));
registerCandleFlicker(hearthEmberLights[hearthEmberLights.length - 1]);
}

// Circular Persian Hearth Rug in front of the fireplace
const hearthRug = new THREE.Mesh(
  new THREE.CylinderGeometry(4.5, 4.5, 0.035, 36),
  new THREE.MeshStandardMaterial({ map: TEX_RUG, roughness: 0.92, metalness: 0.02 })
);
hearthRug.position.set(0, 0.03, -23.5);
if (!isSoftwareGl) hearthRug.receiveShadow = true;
scene.add(hearthRug);

// Sculpted tufted-velvet Wingback Reading Armchairs arranged around the fireplace
function makeArmchair(x, z, rotY, label) {
  const ch = new THREE.Group();
  ch.position.set(x, 0, z);
  ch.rotation.y = rotY;

  // 4 turned mahogany legs + brass casters
  for (const [lx, lz] of [
    [-0.42, -0.4],
    [0.42, -0.4],
    [-0.42, 0.4],
    [0.42, 0.4],
  ]) {
    addPart(new THREE.CylinderGeometry(0.05, 0.035, 0.34, 10), matMahogany, lx, 0.17, lz, ch, true);
    addPart(new THREE.SphereGeometry(0.035, 8, 8), matBrass, lx, 0.035, lz, ch);
  }
  // Base frame + plush velvet cushion
  addPart(new THREE.BoxGeometry(0.98, 0.22, 0.96), matMahogany, 0, 0.42, 0, ch, true, true);
  const cushion = addPart(new THREE.BoxGeometry(0.84, 0.2, 0.86), matVelvet, 0, 0.58, 0.04, ch, true, true);
  // Tall tufted backrest + curved wingback side cheeks
  addPart(new THREE.BoxGeometry(0.96, 1.05, 0.22), matVelvet, 0, 1.08, -0.36, ch, true, true);
  for (const side of [-1, 1]) {
    addPart(new THREE.BoxGeometry(0.18, 0.52, 0.88), matVelvet, side * 0.44, 0.78, 0.02, ch, true);
    addPart(new THREE.CylinderGeometry(0.09, 0.09, 0.9, 10), matVelvet, side * 0.44, 0.96, 0.02, ch).rotation.x = Math.PI / 2;
    addPart(new THREE.BoxGeometry(0.14, 0.55, 0.34), matVelvet, side * 0.44, 1.24, -0.22, ch);
  }
  scene.add(ch);
  markInteract(cushion, { kind: "chair" }, label || "Sit by the crackling fire");
  return ch;
}

makeArmchair(-2.55, -22.2, 2.52, "Sit in the reading armchair by the fire");
makeArmchair(2.55, -22.2, -2.52, "Sit by the hearth");
makeArmchair(-3.65, -24.7, 1.9, "Sit by the fireplace");
makeArmchair(3.65, -24.7, -1.9, "Sit by the fireplace");

// Round mahogany reading table beside the main reading chair (holds an open book & reading lamp)
{
  const rt = new THREE.Group();
  rt.position.set(-1.15, 0, -24.0);
  addPart(new THREE.CylinderGeometry(0.28, 0.38, 0.1, 16), matMahogany, 0, 0.05, 0, rt);
  addPart(new THREE.CylinderGeometry(0.09, 0.12, 0.72, 14), matMahogany, 0, 0.42, 0, rt, true);
  addPart(new THREE.CylinderGeometry(0.62, 0.6, 0.07, 24), matOak, 0, 0.8, 0, rt, true, true);
  addPart(new THREE.TorusGeometry(0.61, 0.02, 8, 28), matBrass, 0, 0.8, 0, rt).rotation.x = Math.PI / 2;

  // Warm brass reading lamp on table edge
  addPart(new THREE.CylinderGeometry(0.08, 0.1, 0.04, 12), matBrass, 0.32, 0.85, -0.22, rt);
  addPart(new THREE.CylinderGeometry(0.02, 0.02, 0.36, 8), matBrass, 0.32, 1.04, -0.22, rt);
  addPart(new THREE.ConeGeometry(0.16, 0.14, 14, 1, true), matGlow(0xffd284, 1.2), 0.32, 1.22, -0.22, rt);

  // Open resting folio on the reading table
  const tblPageMat = new THREE.MeshStandardMaterial({ map: TEX_PAGE_OPEN, roughness: 0.7, side: THREE.DoubleSide });
  const lp = new THREE.Mesh(new THREE.PlaneGeometry(0.32, 0.42), tblPageMat);
  lp.position.set(-0.22, 0.86, 0.08);
  lp.rotation.x = -Math.PI / 2;
  lp.rotation.y = -0.15;
  rt.add(lp);
  const rp = new THREE.Mesh(new THREE.PlaneGeometry(0.32, 0.42), tblPageMat);
  rp.position.set(0.08, 0.86, 0.08);
  rp.rotation.x = -Math.PI / 2;
  rp.rotation.y = 0.15;
  rt.add(rp);
  scene.add(rt);
  candle(-0.85, 1.45, -24.1, 0xffd28e, 10, 10);
registerCandleFlicker(candleLights[candleLights.length - 1]);
}

/* ---------------------------- ornate chandeliers --------------------------- */
const chandelierLights = [];
const flameSprites = [];
const candleFlameGeo = new THREE.ConeGeometry(0.055, 0.17, 10);

for (const z of [-15, 2, 16]) {
  const grp = new THREE.Group();
  grp.position.set(0, 11.2, z);

  addPart(new THREE.CylinderGeometry(0.04, 0.04, 4.6, 10), matIron, 0, 2.3, 0, grp);
  addPart(new THREE.SphereGeometry(0.22, 14, 14), matBrass, 0, 0, 0, grp);
  addPart(new THREE.CylinderGeometry(0.14, 0.04, 0.42, 12), matBrass, 0, -0.32, 0, grp);

  const ring = new THREE.Mesh(new THREE.TorusGeometry(1.5, 0.075, 12, 48), matBrass);
  ring.rotation.x = Math.PI / 2;
  grp.add(ring);
  const innerRingC = new THREE.Mesh(new THREE.TorusGeometry(0.78, 0.045, 10, 36), matGold);
  innerRingC.rotation.x = Math.PI / 2;
  innerRingC.position.y = 0.28;
  grp.add(innerRingC);

  for (let i = 0; i < 8; i++) {
    const a = (i / 8) * Math.PI * 2;
    const cx = Math.cos(a) * 1.5;
    const cz = Math.sin(a) * 1.5;
    const armCurve = new THREE.CatmullRomCurve3([
      new THREE.Vector3(0, -0.08, 0),
      new THREE.Vector3(cx * 0.55, -0.26, cz * 0.55),
      new THREE.Vector3(cx, 0, cz),
    ]);
    grp.add(new THREE.Mesh(new THREE.TubeGeometry(armCurve, 12, 0.025, 8, false), matBrass));
    addPart(new THREE.CylinderGeometry(0.11, 0.06, 0.06, 12), matBrass, cx, 0.04, cz, grp);
    addPart(new THREE.CylinderGeometry(0.052, 0.058, 0.28, 10), matWax, cx, 0.2, cz, grp);
    const fl = new THREE.Mesh(candleFlameGeo, matGlow(0xffd278, 2.8));
    fl.position.set(cx, 0.42, cz);
    grp.add(fl);
    const haloSp = new THREE.Sprite(
      new THREE.SpriteMaterial({ map: TEX_GLOW_SPRITE, color: 0xffc066, transparent: true, opacity: 0.72, blending: THREE.AdditiveBlending, depthWrite: false })
    );
    haloSp.position.set(cx, 0.43, cz);
    haloSp.scale.set(0.62, 0.62, 1);
    grp.add(haloSp);
    flameSprites.push(haloSp);
  }
  scene.add(grp);
  chandelierLights.push(candle(0, 10.6, z, 0xffb862, 52, 40));
registerCandleFlicker(chandelierLights[chandelierLights.length - 1]);
}

/* ==================== 1F FRONT CENTER: JARVIS DESK & VOICE TOGGLES ==================== */
const deskGrp = new THREE.Group();
deskGrp.name = "Concierge — front-center first floor desk";
deskGrp.position.set(0, 0, 15.2); // Entrance side of the hall; every stack is behind him.

// Inlaid circular brass-and-mahogany center dais
addPart(new THREE.CylinderGeometry(4.4, 4.65, 0.14, 40), matMahogany, 0, 0.07, 0, deskGrp, false, true);
addPart(new THREE.TorusGeometry(4.42, 0.055, 10, 48), matBrass, 0, 0.14, 0, deskGrp).rotation.x = Math.PI / 2;

// Grand curved reception counter facing entrance (+z)
const deskBody = addPart(new THREE.BoxGeometry(5.2, 1.18, 1.5), matMahogany, 0, 0.73, 0.35, deskGrp, true, true);
addPart(new THREE.BoxGeometry(5.5, 0.13, 1.78), matWalnut, 0, 1.38, 0.35, deskGrp, true, true);
addPart(new THREE.BoxGeometry(5.56, 0.05, 1.82), matBrass, 0, 1.32, 0.35, deskGrp);

// Wing returns flanking Jarvis
for (const side of [-1, 1]) {
  addPart(new THREE.BoxGeometry(0.95, 1.18, 2.2), matMahogany, side * 2.15, 0.73, -0.5, deskGrp, true, true);
  addPart(new THREE.BoxGeometry(1.15, 0.13, 2.4), matWalnut, side * 2.15, 1.38, -0.5, deskGrp, true, true);
}
for (const px of [-1.8, 0, 1.8]) {
  addPart(new THREE.BoxGeometry(1.35, 0.8, 0.06), matOak, px, 0.73, 1.12, deskGrp);
  addPart(new THREE.BoxGeometry(1.42, 0.86, 0.03), matBrass, px, 0.73, 1.1, deskGrp);
}

// Brass desk plaque: CONCIERGE
const jarvisSign = new THREE.Mesh(
  new THREE.PlaneGeometry(1.5, 0.36),
  new THREE.MeshStandardMaterial({ map: labelTexture("CONCIERGE", { w: 512, h: 120 }), roughness: 0.38, metalness: 0.3 })
);
jarvisSign.position.set(0, 1.0, 1.16);
deskGrp.add(jarvisSign);

// Green-glass banker's lamp on corner
addPart(new THREE.CylinderGeometry(0.14, 0.18, 0.06, 14), matBrass, 2.05, 1.48, 0.45, deskGrp);
addPart(new THREE.CylinderGeometry(0.03, 0.04, 0.42, 10), matBrass, 2.05, 1.68, 0.45, deskGrp);
const lampShade = addPart(
  new THREE.CylinderGeometry(0.22, 0.25, 0.2, 14, 1, false, 0, Math.PI),
  new THREE.MeshStandardMaterial({ color: 0x1e6b48, emissive: 0xffe096, emissiveIntensity: 0.95, roughness: 0.25 }),
  2.05,
  1.9,
  0.45,
  deskGrp
);
lampShade.rotation.z = Math.PI / 2;
lampShade.rotation.y = Math.PI / 2;

// Stacked sculpted leather books on left corner of desk
for (let s = 0; s < 3; s++) {
  const b = makeBookMesh(0.42, 0.1, 0.34, s + 1);
  b.position.set(-2.05, 1.5 + s * 0.105, 0.45);
  b.rotation.y = 0.22 * (s - 1);
  deskGrp.add(b);
}

// ---------- PHYSICAL 3D STT & TTS TOGGLE SWITCHES ON JARVIS'S DESK ----------
// (voiceSwitches itself is declared in the chat-wiring section above the throw)
function makeDeskVoiceToggle(key, x, labelText, tipText) {
  const grp = new THREE.Group();
  grp.position.set(x, 1.45, 0.68);

  // Brass switch housing
  addPart(new THREE.BoxGeometry(0.54, 0.07, 0.42), matBrass, 0, 0.035, 0, grp);
  // Label plaque tilted slightly toward viewer
  const plaque = new THREE.Mesh(
    new THREE.PlaneGeometry(0.46, 0.16),
    new THREE.MeshStandardMaterial({ map: labelTexture(labelText, { w: 256, h: 90 }), roughness: 0.4, metalness: 0.3 })
  );
  plaque.position.set(0, 0.075, 0.12);
  plaque.rotation.x = -Math.PI / 3;
  grp.add(plaque);

  // Tilting brass lever arm + crystal tip orb
  const pivot = new THREE.Group();
  pivot.position.set(0, 0.08, -0.04);
  pivot.rotation.x = -0.42; // OFF = tilted back
  addPart(new THREE.CylinderGeometry(0.025, 0.032, 0.22, 10), matGold, 0, 0.11, 0, pivot);
  const gemMat = new THREE.MeshPhysicalMaterial({
    color: 0xd99b43,
    emissive: 0x8a5216,
    emissiveIntensity: 0.6,
    roughness: 0.15,
    clearcoat: 1,
  });
  const gem = new THREE.Mesh(new THREE.SphereGeometry(0.065, 14, 14), gemMat);
  gem.position.set(0, 0.24, 0);
  pivot.add(gem);
  grp.add(pivot);

  // Hit target box covering switch + plaque
  const hitBox = new THREE.Mesh(
    new THREE.BoxGeometry(0.62, 0.42, 0.52),
    new THREE.MeshBasicMaterial({ transparent: true, opacity: 0, depthWrite: false })
  );
  hitBox.position.set(0, 0.18, 0);
  grp.add(hitBox);
  markInteract(hitBox, { kind: "voiceToggle", toggle: key }, tipText);

  deskGrp.add(grp);
  voiceSwitches[key] = { pivot, gemMat, hitBox };
}

makeDeskVoiceToggle("stt", -1.18, "STT · IN", "Toggle Speech-to-Text (STT) on Concierge Desk");
makeDeskVoiceToggle("tts", 1.18, "TTS · OUT", "Toggle Text-to-Speech (TTS) on Concierge Desk");

// ---------- JARVIS HIMSELF: ARCANE STEWARD FIGURE + ARMILLARY BEHIND CENTER DESK ----------
const jarvisGrp = new THREE.Group();
jarvisGrp.position.set(0, 1.5, -0.65);

// Spectral tailored waistcoat & cloak silhouette (deep obsidian-indigo with subtle brass shimmer)
const cloakMat = new THREE.MeshPhysicalMaterial({
  color: 0x161b2e,
  emissive: 0x1c2f5c,
  emissiveIntensity: 0.42,
  roughness: 0.35,
  metalness: 0.3,
  transparent: true,
  opacity: 0.94,
});
const cloakPts = [
  new THREE.Vector2(0.5, -1.2),
  new THREE.Vector2(0.38, -0.55),
  new THREE.Vector2(0.42, 0.05),
  new THREE.Vector2(0.22, 0.42),
  new THREE.Vector2(0.13, 0.52),
];
const cloakMesh = new THREE.Mesh(new THREE.LatheGeometry(cloakPts, 20), cloakMat);
cloakMesh.position.y = 0.25;
jarvisGrp.add(cloakMesh);

// Brass collar / shoulder pauldron ring
const collar = new THREE.Mesh(new THREE.TorusGeometry(0.25, 0.036, 10, 28), matGold);
collar.rotation.x = Math.PI / 2;
collar.position.y = 0.68;
jarvisGrp.add(collar);

// Luminous arcane visage crystal core inside brass armillary rings
const orbMat = new THREE.MeshPhysicalMaterial({
  color: 0x90ccff,
  emissive: 0x4895eb,
  emissiveIntensity: 1.35,
  roughness: 0.14,
  metalness: 0.1,
  clearcoat: 1,
});
const orb = new THREE.Mesh(new THREE.IcosahedronGeometry(0.26, 3), orbMat);
orb.position.y = 1.05;
jarvisGrp.add(orb);

const orbHaloSprite = new THREE.Sprite(
  new THREE.SpriteMaterial({ map: TEX_SAPPHIRE_SPRITE, color: 0x9ecfff, transparent: true, opacity: 0.8, blending: THREE.AdditiveBlending, depthWrite: false })
);
orbHaloSprite.position.y = 1.05;
orbHaloSprite.scale.set(2.0, 2.0, 1);
jarvisGrp.add(orbHaloSprite);

const halo = new THREE.Mesh(new THREE.TorusGeometry(0.62, 0.028, 12, 48), matGold);
halo.position.y = 1.05;
halo.rotation.x = Math.PI / 2.5;
jarvisGrp.add(halo);
const halo2 = new THREE.Mesh(new THREE.TorusGeometry(0.8, 0.022, 12, 48), matBrass);
halo2.position.y = 1.05;
halo2.rotation.y = Math.PI / 3;
jarvisGrp.add(halo2);
const halo3 = new THREE.Mesh(new THREE.TorusGeometry(0.95, 0.016, 10, 48), matGlow(0x9ecfff, 1.1));
halo3.position.y = 1.05;
halo3.rotation.x = Math.PI / 1.7;
jarvisGrp.add(halo3);

deskGrp.add(jarvisGrp);

// M4: Jarvis blinks — the luminous visage dims for a moment every ~5-11 s.
// M4: presence tracking for the office lanterns — quiet, best-effort poll.
const REDUCED_MOTION = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
let jarvisBlinkUntil = -1;
let jarvisNextBlinkAt = 5 + Math.random() * 6;
let presenceGlowTarget = 0.58;
setInterval(async () => {
  try {
    const r = await fetch("/api/jarvis/status");
    const s = await r.json();
    const sig = (s && s.presence && s.presence.signals) || {};
    if (sig.running) presenceGlowTarget = 0.85;          // working: lanterns bright
    else if (sig.paused) presenceGlowTarget = 0.42;      // resting: lanterns low
    else presenceGlowTarget = 0.62;                      // quiet-ready: neutral
  } catch (e) { /* stay at the last known target */ }
}, 30000);

candle(0, 3.2, 14.6, 0x9ecfff, 16, 16);
registerCandleFlicker(candleLights[candleLights.length - 1]);
candle(2.05, 2.15, 15.65, 0xffd28e, 14, 14);
registerCandleFlicker(candleLights[candleLights.length - 1]);

markInteract(deskBody, { kind: "jarvis" }, "Speak with the Concierge at the center desk");
markInteract(orb, { kind: "jarvis" }, "Speak with the Concierge");
markInteract(cloakMesh, { kind: "jarvis" }, "Speak with the Concierge");
scene.add(deskGrp);

/* ==================== 1F FREESTANDING CARVED BOOKSHELVES ==================== */
// The room is architecture; the registry decides which stacks and volumes exist.
// Nothing is placed on a shelf merely to make it look full.
const stacksGroup = new THREE.Group();
stacksGroup.name = "Real Library stacks and folios";
scene.add(stacksGroup);

function forgetInteractables(predicate) {
  for (let i = interactables.length - 1; i >= 0; i--) {
    if (predicate(interactables[i].userData.interact)) interactables.splice(i, 1);
  }
}

function distributeAcross(total, bins) {
  return Array.from({ length: bins }, (_, i) =>
    Math.floor((total * (i + 1)) / bins) - Math.floor((total * i) / bins)
  );
}

function makeShelfUnit(x, z, opts = {}) {
  const grp = new THREE.Group();
  grp.position.set(x, 0, z);
  const W = 4.0;
  const H = 3.7;
  const D = 0.92;

  // Carved bracket feet lifting bookcase off the parquet floor
  for (const fx of [-W / 2 + 0.18, 0, W / 2 - 0.18]) {
    for (const fz of [-D / 2 + 0.14, D / 2 - 0.14]) {
      addPart(new THREE.BoxGeometry(0.22, 0.16, 0.2), matWalnut, fx, 0.08, fz, grp, true);
    }
  }
  // Stepped molded plinth base
  addPart(new THREE.BoxGeometry(W + 0.18, 0.18, D + 0.14), matMahogany, 0, 0.25, 0, grp, true, true);
  // Fluted side pilasters & central divider
  for (const sx of [-1, 1]) {
    addPart(new THREE.BoxGeometry(0.2, H - 0.16, D), matOak, sx * (W / 2 - 0.1), H / 2 + 0.08, 0, grp, true, true);
    for (const fz of [-D / 2, D / 2]) {
      addPart(new THREE.CylinderGeometry(0.055, 0.055, H - 0.45, 10), matMahogany, sx * (W / 2 - 0.02), H / 2 + 0.08, fz, grp);
    }
  }
  addPart(new THREE.BoxGeometry(0.14, H - 0.3, D - 0.08), matOak, 0, H / 2 + 0.08, 0, grp);
  // Recessed beadboard spine partition inside bookcase
  addPart(new THREE.BoxGeometry(W - 0.24, H - 0.32, 0.06), matWalnut, 0, H / 2 + 0.08, 0, grp);

  // Carved architrave + arched pediment crest + brass corner finials
  addPart(new THREE.BoxGeometry(W + 0.16, 0.18, D + 0.14), matMahogany, 0, H + 0.08, 0, grp, true);
  addPart(new THREE.BoxGeometry(W + 0.32, 0.14, D + 0.26), matOak, 0, H + 0.22, 0, grp, true);
  for (const sx of [-1, 1]) {
    addPart(new THREE.SphereGeometry(0.1, 10, 10), matBrass, sx * (W / 2 + 0.02), H + 0.38, 0, grp);
  }

  // Shelf planks with chamfered front bullnose trim & brass edge rail
  const shelvesY = [0.95, 1.85, 2.75];
  for (const y of shelvesY) {
    addPart(new THREE.BoxGeometry(W - 0.24, 0.09, D - 0.04), matOak, 0, y, 0, grp, false, true);
    addPart(new THREE.BoxGeometry(W - 0.24, 0.028, D + 0.03), matBrass, 0, y + 0.02, 0, grp);
  }

  // Volumes are added later, after this real shelf's entries arrive.
  const shelfId = opts.shelfId;
  grp.userData.shelfId = shelfId;
  grp.userData.shelfLabel = opts.name || shelfId;
  grp.userData.bookDepth = D;

  // Wrought-iron & brass lantern sconce on aisle end
  const sconceSide = x < 0 ? 1 : -1;
  const sx = sconceSide * (W / 2 + 0.1);
  addPart(new THREE.BoxGeometry(0.1, 0.28, 0.12), matIron, sx, 2.6, 0, grp);
  addPart(new THREE.CylinderGeometry(0.025, 0.025, 0.24, 8), matIron, sx + sconceSide * 0.12, 2.64, 0, grp).rotation.z =
    Math.PI / 2;
  addPart(new THREE.ConeGeometry(0.15, 0.12, 6), matBrass, sx + sconceSide * 0.23, 2.78, 0, grp);
  addPart(new THREE.SphereGeometry(0.095, 10, 10), matGlow(0xffb44c, 1.5), sx + sconceSide * 0.23, 2.62, 0, grp);
  const sconceHalo = new THREE.Sprite(
    new THREE.SpriteMaterial({ map: TEX_GLOW_SPRITE, color: 0xffb858, transparent: true, opacity: 0.55, blending: THREE.AdditiveBlending, depthWrite: false })
  );
  sconceHalo.position.set(sx + sconceSide * 0.23, 2.62, 0);
  sconceHalo.scale.set(0.75, 0.75, 1);
  grp.add(sconceHalo);

  // Brass-framed shelf plaque on top crest (on both front & back so readable from any angle)
  if (opts.name) {
    for (const fz of [D / 2 + 0.03, -(D / 2 + 0.03)]) {
      const plate = new THREE.Mesh(
        new THREE.PlaneGeometry(2.5, 0.54),
        new THREE.MeshStandardMaterial({ map: labelTexture(opts.name.toUpperCase()), roughness: 0.4, metalness: 0.25 })
      );
      plate.position.set(0, H + 0.62, fz);
      if (fz < 0) plate.rotation.y = Math.PI;
      grp.add(plate);
      addPart(new THREE.BoxGeometry(2.58, 0.6, 0.03), matBrass, 0, H + 0.62, fz - Math.sign(fz) * 0.025, grp);
      markInteract(plate, { kind: "shelf", shelfId }, `Browse ${opts.name}`);
    }
    addPart(new THREE.CylinderGeometry(0.04, 0.06, 0.28, 10), matBrass, 0, H + 0.34, 0, grp);
  }
  stacksGroup.add(grp);
  return grp;
}

function populateShelfVolumes(grp, shelf, volumes) {
  const shelfId = shelf.id;
  const shelfLabel = shelf.label || shelf.name || shelfId;
  const slots = [];
  shelfBookSlots.set(shelfId, slots);
  const rows = [1.0, 1.9, 2.8];
  const bayCounts = distributeAcross(volumes.length, 6);
  let offset = 0;

  // Three shelves on each face. Sparse collections stay sparse: every visible
  // spine below is bound to exactly one API entry, never a repeated stand-in.
  for (const face of [1, -1]) {
    rows.forEach((y, rowIndex) => {
      const count = bayCounts[(face === 1 ? 0 : 3) + rowIndex];
      const bay = volumes.slice(offset, offset + count);
      offset += count;
      if (!count) return;

      const usableWidth = 3.38;
      const bw = Math.max(0.055, Math.min(0.18, (usableWidth / count) * 0.74));
      const gap = Math.min(0.026, bw * 0.18);
      let bx = -(count * bw + (count - 1) * gap) / 2;
      bay.forEach((volume) => {
        const { entry, page, index } = volume;
        const rnd = seeded(`${shelfId}:${entry.id}`);
        const bh = 0.5 + rnd() * 0.24;
        const bd = grp.userData.bookDepth * (0.38 + rnd() * 0.06);
        const bk = makeBookMesh(bw, bh, bd, Math.floor(rnd() * bookSpineMats.length));
        bk.position.set(bx + bw / 2, y + bh / 2, face * (grp.userData.bookDepth * 0.24));
        if (face < 0) bk.rotation.y = Math.PI;
        bk.rotation.z = (rnd() - 0.5) * 0.055;
        bk.name = folioTitle(entry);
        grp.add(bk);

        const title = folioTitle(entry);
        const when = folioDate(entry);
        markInteract(
          bk,
          { kind: "book", shelfId, entryIndex: index, entryPage: page, entryId: entry.id, entryTitle: title },
          `${title}${when ? ` · ${when}` : ""} — ${shelfLabel}`
        );
        slots.push({ mesh: bk, entry, shelfLabel });
        bx += bw + gap;
      });
    });
  }
}

function buildFirstFloorStacks(bundles) {
  forgetInteractables((data) => data && (data.kind === "book" || data.kind === "shelf"));
  while (stacksGroup.children.length) stacksGroup.remove(stacksGroup.children[0]);
  shelfBookSlots.clear();

  const rows = Math.ceil(bundles.length / 2);
  const zStep = rows > 1 ? Math.min(7.2, 28.8 / (rows - 1)) : 0;
  bundles.forEach((bundle, i) => {
    const side = i % 2 === 0 ? -1 : 1;
    const row = Math.floor(i / 2);
    const shelf = bundle.shelf;
    const grp = makeShelfUnit(side * 4.6, 9.0 - row * zStep, {
      shelfId: shelf.id,
      name: shelf.label || shelf.name || shelf.id,
    });
    populateShelfVolumes(grp, shelf, bundle.volumes);
  });

  // Read-only scene evidence for native browser verification and accessibility.
  stage.dataset.realShelves = String(bundles.length);
  stage.dataset.realVolumes = String(bundles.reduce((sum, b) => sum + b.volumes.length, 0));
}

/* ========== 2F BALCONY SIDES: ALTERNATING PANEL ROOMS & BUILT-IN HISTORY BOOKSHELVES ========== */
const ellsGroup = new THREE.Group();
scene.add(ellsGroup);

function clear2FBays() {
  forgetInteractables((data) => data && data.kind === "panelRoom");
  while (ellsGroup.children.length) {
    ellsGroup.remove(ellsGroup.children[0]);
  }
  // F1: Clear stored door mesh refs since doors are rebuilt
  state.panelDoorMeshes.clear();
}

function makePanelRoomDoor(side, z, panel) {
  const x = side * (HALL_W / 2 - 0.14);
  const rotY = side < 0 ? Math.PI / 2 : -Math.PI / 2;
  const grp = new THREE.Group();
  grp.position.set(x, GALLERY_Y, z);
  grp.rotation.y = rotY;

  // An actual open doorway: side pilasters and a lintel around a warm, dark
  // recess, rather than a solid block behind the leaf.
  addPart(new THREE.BoxGeometry(0.22, 3.15, 0.24), matWalnut, -0.94, 1.58, -0.04, grp);
  addPart(new THREE.BoxGeometry(0.22, 3.15, 0.24), matWalnut, 0.94, 1.58, -0.04, grp);
  addPart(new THREE.BoxGeometry(2.1, 0.24, 0.24), matWalnut, 0, 3.03, -0.04, grp);
  const recessMat = new THREE.MeshStandardMaterial({
    color: 0x0d0907,
    emissive: 0x3d1f0d,
    emissiveIntensity: 0.32,
    roughness: 1,
  });
  addPart(new THREE.BoxGeometry(1.68, 2.9, 0.06), recessMat, 0, 1.45, -0.16, grp);
  const thresholdGlow = new THREE.Sprite(new THREE.SpriteMaterial({
    map: TEX_GLOW_SPRITE,
    color: 0xe8a04d,
    transparent: true,
    opacity: 0.1,
    blending: THREE.AdditiveBlending,
    depthWrite: false,
  }));
  thresholdGlow.position.set(0, 1.45, -0.08);
  thresholdGlow.scale.set(1.5, 2.5, 1);
  grp.add(thresholdGlow);

  const archTop = new THREE.Mesh(new THREE.TorusGeometry(0.88, 0.15, 10, 24, Math.PI), matMahogany);
  archTop.position.set(0, 2.95, 0.04);
  grp.add(archTop);

  // Hinge the complete leaf, recessed panels and hardware as one object.
  const doorPivot = new THREE.Group();
  doorPivot.position.set(-0.83, 0, 0.1);
  grp.add(doorPivot);
  const doorMat = new THREE.MeshStandardMaterial({ map: oakTex, roughness: 0.56, metalness: 0.08 });
  const door = addPart(new THREE.BoxGeometry(1.66, 2.9, 0.14), doorMat, 0.83, 1.45, 0, doorPivot);
  addPart(new THREE.BoxGeometry(1.16, 0.9, 0.04), matWalnut, 0.83, 2.1, 0.07, doorPivot);
  addPart(new THREE.BoxGeometry(1.16, 0.8, 0.04), matWalnut, 0.83, 0.8, 0.07, doorPivot);
  addPart(new THREE.SphereGeometry(0.08, 12, 12), matBrass, 1.43, 1.4, 0.13, doorPivot);
  addPart(new THREE.BoxGeometry(0.09, 0.25, 0.03), matBrass, 1.43, 1.35, 0.08, doorPivot);

  const plate = new THREE.Mesh(
    new THREE.PlaneGeometry(1.85, 0.42),
    new THREE.MeshStandardMaterial({
      map: labelTexture((panel.name || panel.id).toUpperCase(), { w: 512, h: 120 }),
      roughness: 0.4,
      metalness: 0.25,
    })
  );
  plate.position.set(0, 4.28, 0.14);
  grp.add(plate);

  // F1: State indicator dot — small glowing sphere next to the plate
  const stateDotGeo = new THREE.SphereGeometry(0.06, 12, 12);
  const stateDotMat = new THREE.MeshBasicMaterial({
    color: 0x5fbf7f, // idle green
    transparent: true,
    opacity: 0.9,
  });
  const stateDot = new THREE.Mesh(stateDotGeo, stateDotMat);
  stateDot.position.set(1.0, 4.28, 0.18); // to the right of the plate
  grp.add(stateDot);

  ellsGroup.add(grp);

  // F1/M2: live state refs plus the physical hinge and threshold light.
  state.panelDoorMeshes.set(panel.id, { door, doorPivot, thresholdGlow, plate, stateDot, grp });

  const data = { kind: "panelRoom", panelId: panel.id, panelName: panel.name || panel.id, side, z };
  const tip = `Enter ${panel.name || panel.id} Room (Magic Blackboard & History)`;
  markInteract(door, data, tip);
  markInteract(plate, data, tip);
}

function makeRoomHistoryBuiltIn(side, z, panel) {
  const x = side * (HALL_W / 2 - 0.34);
  const rotY = side < 0 ? Math.PI / 2 : -Math.PI / 2;
  const grp = new THREE.Group();
  grp.position.set(x, GALLERY_Y, z);
  grp.rotation.y = rotY;

  addPart(new THREE.BoxGeometry(2.0, 3.4, 0.5), matMahogany, 0, 1.7, 0, grp);
  addPart(new THREE.BoxGeometry(2.18, 0.16, 0.6), matOak, 0, 3.48, 0.02, grp);

  const plate = new THREE.Mesh(
    new THREE.PlaneGeometry(1.72, 0.34),
    new THREE.MeshStandardMaterial({
      map: labelTexture(`${(panel.name || panel.id).slice(0, 16).toUpperCase()} HISTORY`, { w: 480, h: 96 }),
      roughness: 0.42,
      metalness: 0.25,
    })
  );
  plate.position.set(0, 3.84, 0.12);
  grp.add(plate);

  const events = Array.isArray(panel.historyEvents) ? panel.historyEvents : [];
  const slots = [];
  panelBookSlots.set(panel.id, slots);
  const shelfRows = [0.48, 1.32, 2.16, 2.98];
  const rowCounts = distributeAcross(events.length, shelfRows.length);
  let eventOffset = 0;

  shelfRows.forEach((y, rowIndex) => {
    addPart(new THREE.BoxGeometry(1.8, 0.06, 0.46), matOak, 0, y - 0.04, 0.04, grp);
    const count = rowCounts[rowIndex];
    const rowEvents = events.slice(eventOffset, eventOffset + count);
    eventOffset += count;
    if (!count) return;

    const bw = Math.max(0.06, Math.min(0.16, (1.52 / count) * 0.76));
    const gap = Math.min(0.022, bw * 0.16);
    let bx = -(count * bw + (count - 1) * gap) / 2;
    rowEvents.forEach((ev, localIndex) => {
      const historyIndex = eventOffset - count + localIndex;
      const rnd = seeded(`${panel.id}:${ev.ts || ev.time || historyIndex}:${historyIndex}`);
      const bh = 0.44 + rnd() * 0.18;
      const bk = makeBookMesh(bw, bh, 0.34, Math.floor(rnd() * bookSpineMats.length));
      bk.position.set(bx + bw / 2, y + bh / 2, 0.14);
      grp.add(bk);

      const caller = ev.caller || ev.source || "Library invocation";
      const when = String(ev.ts || ev.time || "").slice(0, 16).replace("T", " ");
      const status = ev.status || "recorded";
      bk.name = `${caller} · ${status}`;
      markInteract(
        bk,
        { kind: "panelRoom", panelId: panel.id, panelName: panel.name || panel.id, historyIndex, side, z },
        `${caller} · ${status}${when ? ` · ${when}` : ""} — ${panel.name || panel.id}`
      );
      slots.push({ mesh: bk, event: ev });
      bx += bw + gap;
    });
  });
  ellsGroup.add(grp);
}

function buildSecondFloorAlternatingBays(panels) {
  clear2FBays();
  panelBookSlots.clear();
  if (!panels || !panels.length) return;

  const leftPanels = [];
  const rightPanels = [];
  panels.forEach((p, idx) => (idx % 2 === 0 ? leftPanels : rightPanels).push(p));

  const placeSide = (side, list) => {
    // Each panel gets a paired [Built-in History Bookshelf] + [Panel Room Door] alternating cleanly along the wall!
    const totalBays = list.length * 2;
    const zMin = -21.0;
    const zMax = 21.0;
    const step = (zMax - zMin) / Math.max(1, totalBays - 1);
    list.forEach((panel, i) => {
      const zShelf = zMin + i * 2 * step;
      const zDoor = zMin + (i * 2 + 1) * step;
      makeRoomHistoryBuiltIn(side, zShelf, panel);
      makePanelRoomDoor(side, zDoor, panel);
    });
  };

  placeSide(-1, leftPanels);
  placeSide(1, rightPanels);
  stage.dataset.realPanelDoors = String(panels.length);
  stage.dataset.realHistoryVolumes = String(
    panels.reduce((sum, p) => sum + (Array.isArray(p.historyEvents) ? p.historyEvents.length : 0), 0)
  );
}

/* ------------------------------- dust motes ------------------------------- */
const DUST_N = 600;  // More motes for richer atmosphere
const dustGeo = new THREE.BufferGeometry();
const dustPos = new Float32Array(DUST_N * 3);
const dustVel = new Float32Array(DUST_N * 3);  // Individual velocities
const dustRnd = seeded("dust");
for (let i = 0; i < DUST_N; i++) {
  dustPos[i * 3] = (dustRnd() - 0.5) * (HALL_W - 2);
  dustPos[i * 3 + 1] = 0.4 + dustRnd() * 14;
  dustPos[i * 3 + 2] = (dustRnd() - 0.5) * HALL_L;
  // Per-mote drift velocity
  dustVel[i * 3] = (dustRnd() - 0.5) * 0.003;
  dustVel[i * 3 + 1] = 0.08 + dustRnd() * 0.22;
  dustVel[i * 3 + 2] = (dustRnd() - 0.5) * 0.003;
}
dustGeo.setAttribute("position", new THREE.BufferAttribute(dustPos, 3));
const dust = new THREE.Points(
  dustGeo,
  new THREE.PointsMaterial({
    color: 0xffe0a8,
    map: TEX_GLOW_SPRITE,
    size: 0.12,
    transparent: true,
    opacity: 0.45,
    blending: THREE.AdditiveBlending,
    depthWrite: false,
    sizeAttenuation: true,
  })
);
scene.add(dust);

/* ----------------------- HEARTBEAT OBSERVABILITY: Pulse Orb --------------- */
// A living pulse visualization in the Librarian's Office — the library's heart
const heartbeatPulseOrb = (() => {
  const grp = new THREE.Group();
  grp.position.set(0, GALLERY_Y + 1.8, -(HALL_L / 2 - 2.2));  // Floating above office threshold
  grp.name = "Heartbeat Pulse — the Library's living rhythm";

  // Core orb: pulses with the librarian's actual heartbeat state
  const coreMat = new THREE.MeshPhysicalMaterial({
    color: 0x3a1f1f,
    emissive: 0x8b2e2e,
    emissiveIntensity: 0,
    roughness: 0.15,
    metalness: 0.2,
    clearcoat: 1,
    transparent: true,
    opacity: 0.9,
  });
  const core = new THREE.Mesh(new THREE.IcosahedronGeometry(0.28, 2), coreMat);
  grp.add(core);

  // Outer breathing shell
  const shellMat = new THREE.MeshPhysicalMaterial({
    color: 0xc98a4a,
    emissive: 0xff6b2e,
    emissiveIntensity: 0,
    roughness: 0.1,
    metalness: 0.1,
    clearcoat: 1,
    transparent: true,
    opacity: 0.35,
  });
  const shell = new THREE.Mesh(new THREE.IcosahedronGeometry(0.42, 1), shellMat);
  grp.add(shell);

  // Halo ring — rotates, expands/contracts with pulse
  const ringMat = new THREE.MeshBasicMaterial({
    color: 0xff9944,
    transparent: true,
    opacity: 0.5,
    blending: THREE.AdditiveBlending,
    depthWrite: false,
  });
  const ring = new THREE.Mesh(new THREE.TorusGeometry(0.52, 0.018, 8, 48), ringMat);
  ring.rotation.x = Math.PI / 2;
  grp.add(ring);

  // Particle burst on each beat
  const burstParticles = [];
  for (let i = 0; i < 16; i++) {
    const p = new THREE.Sprite(
      new THREE.SpriteMaterial({
        map: TEX_GLOW_SPRITE,
        color: 0xffaa33,
        transparent: true,
        opacity: 0,
        blending: THREE.AdditiveBlending,
        depthWrite: false,
      })
    );
    p.scale.set(0, 0, 1);
    p.userData = { active: false, age: 0, dir: new THREE.Vector3() };
    grp.add(p);
    burstParticles.push(p);
  }

  scene.add(grp);

  return {
    grp,
    core,
    shell,
    ring,
    burstParticles,
    // State driven by actual /api/heartbeat data
    state: { phase: "idle", interval: 180, lastBeat: 0, nextBeat: 0, beats: [] },
    updateState(newState) {
      this.state = { ...this.state, ...newState };
    },
    triggerBeat() {
      // Called when a real heartbeat beat occurs
      this.state.lastBeat = performance.now() / 1000;
      this.state.nextBeat = this.state.lastBeat + this.state.interval;

      // Visual burst
      burstParticles.forEach((p, i) => {
        p.userData.active = true;
        p.userData.age = 0;
        const angle = (i / burstParticles.length) * Math.PI * 2;
        const tilt = (Math.random() - 0.5) * 0.5;
        p.userData.dir.set(Math.cos(angle) * Math.cos(tilt), Math.sin(tilt), Math.sin(angle) * Math.cos(tilt));
        p.userData.speed = 0.8 + Math.random() * 0.6;
        p.position.set(0, 0, 0);
        p.scale.set(0.1, 0.1, 1);
        p.material.opacity = 1;
        p.material.color.setHSL(0.08 + Math.random() * 0.04, 1, 0.55 + Math.random() * 0.15);
      });

      // Core flash
      coreMat.emissiveIntensity = 2.5;
      coreMat.emissive.setHex(0xff4400);
      shellMat.emissiveIntensity = 1.8;
      shellMat.emissive.setHex(0xff6600);
      ring.scale.set(1, 1, 1);
      ring.material.opacity = 0.8;
    },
    tick(dt, t) {
      // Breathing animation based on phase
      const phase = this.state.phase || "idle";
      const interval = this.state.interval || 180;
      const timeSinceBeat = t - this.state.lastBeat;
      const beatProgress = interval > 0 ? Math.min(1, timeSinceBeat / interval) : 0;

      // Core breathes - slow pulse when idle, faster when working
      const breathSpeed = phase === "deep" ? 0.35 : phase === "managing" ? 0.55 : 0.8;
      const breathAmp = phase === "deep" ? 0.18 : phase === "managing" ? 0.12 : 0.08;
      const breath = Math.sin(t * breathSpeed) * breathAmp + 1;
      core.scale.setScalar(breath);
      shell.scale.setScalar(breath * 1.05);

      // Emissive fade after beat
      coreMat.emissiveIntensity = Math.max(0, coreMat.emissiveIntensity - dt * 3);
      shellMat.emissiveIntensity = Math.max(0, shellMat.emissiveIntensity - dt * 3.5);

      // Ring expands and fades
      if (ring.scale.x < 2.5) {
        ring.scale.x += dt * 1.2;
        ring.scale.y += dt * 1.2;
        ring.material.opacity = Math.max(0, ring.material.opacity - dt * 0.8);
      } else {
        ring.scale.set(1, 1, 1);
        ring.material.opacity = 0;
      }

      // Burst particles
      burstParticles.forEach((p) => {
        if (!p.userData.active) return;
        p.userData.age += dt;
        p.position.addScaledVector(p.userData.dir, p.userData.speed * dt);
        p.userData.speed *= 0.96;
        const fade = 1 - p.userData.age / 1.5;
        p.material.opacity = Math.max(0, fade);
        p.scale.setScalar(0.1 + p.userData.age * 0.3);
        if (fade <= 0) p.userData.active = false;
      });

      // Ring rotation
      ring.rotation.z += dt * 0.3;
    },
  };
})();

/* ------------------------------ interaction -------------------------------- */
const raycaster = new THREE.Raycaster();
const pointer = new THREE.Vector2();
let lastMoveRaycast = 0;
let downPos = { x: 0, y: 0 };

/* --------------- HEARTBEAT STATE POLLING (A9: observability) --------------- */
async function fetchHeartbeatState() {
  try {
    const res = await fetch("/api/heartbeat");
    if (res.ok) {
      const data = await res.json();
      const lastBeatEpoch = data.last_beat?.epoch || 0;
      const nextBeatEpoch = lastBeatEpoch + (data.interval_s || 180);
      const prevLastBeat = heartbeatPulseOrb.state.lastBeat || 0;

      heartbeatPulseOrb.updateState({
        phase: data.state || "idle",
        interval: data.interval_s || 180,
        lastBeat: lastBeatEpoch,
        nextBeat: nextBeatEpoch,
      });

      // If a new beat happened since last poll, trigger visual
      if (lastBeatEpoch && lastBeatEpoch > prevLastBeat + 1) {
        heartbeatPulseOrb.triggerBeat();
      }
    }
  } catch (e) {
    // Silent - heartbeat may not be ready yet
  }
}
// Poll every 2 seconds
setInterval(fetchHeartbeatState, 2000);
fetchHeartbeatState();

function setPointer(e) {
  pointer.x = (e.clientX / window.innerWidth) * 2 - 1;
  pointer.y = -(e.clientY / window.innerHeight) * 2 + 1;
}

renderer.domElement.addEventListener("pointerdown", (e) => {
  downPos.x = e.clientX;
  downPos.y = e.clientY;
});

function clearHoverTip() {
  if (hovered) {
    unhover(hovered);
    hovered = null;
  }
  tooltip.hidden = true;
  document.body.style.cursor = "default";
}

window.addEventListener("pointermove", (e) => {
  if (anyOverlayOpen()) {
    clearHoverTip();
    return;
  }
  const now = performance.now();
  if (now - lastMoveRaycast < 40) return;
  lastMoveRaycast = now;

  setPointer(e);
  raycaster.setFromCamera(pointer, camera);
  const hit = raycaster.intersectObjects(interactables, false)[0];
  if (hit && hit.object.userData.interact) {
    if (hovered !== hit.object) {
      if (hovered) unhover(hovered);
      hovered = hit.object;
      hover(hovered);
    }
    tooltip.hidden = false;
    tooltip.textContent = hovered.userData.tip || "";
    tooltip.style.left = Math.min(e.clientX, window.innerWidth - 260) + "px";
    tooltip.style.top = Math.min(e.clientY, window.innerHeight - 60) + "px";
    document.body.style.cursor = "pointer";
  } else {
    clearHoverTip();
  }
});

function getMat(mesh) {
  return Array.isArray(mesh.material) ? mesh.material[0] : mesh.material;
}
function hover(mesh) {
  const m = getMat(mesh);
  if (!m || !m.emissive) return;
  mesh.userData._em = m.emissive.getHex();
  mesh.userData._emi = m.emissiveIntensity ?? 1;
  m.emissive.setHex(0xd98b3f);
  m.emissiveIntensity = Math.max(0.6, mesh.userData._emi);
}
function unhover(mesh) {
  const m = getMat(mesh);
  if (!m || !m.emissive || mesh.userData._em === undefined) return;
  m.emissive.setHex(mesh.userData._em);
  m.emissiveIntensity = mesh.userData._emi;
}


function enterPanelThroughDoor(data) {
  const refs = state.panelDoorMeshes.get(data.panelId);
  const reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  AudioFX.creak(); // M6: heavy oak on its hinges, even when motion is reduced
  if (!refs?.doorPivot || reduced) {
    stage.dataset.doorMotion = "open";
    stage.dataset.doorOpen = "1";
    openWithFade(() => openPanelRoom(data.panelId, data.historyIndex || 0));
    return;
  }

  busy = true;
  activeDoor = refs;
  stage.dataset.activeDoor = data.panelId;
  stage.dataset.doorMotion = "opening";
  stage.dataset.doorOpen = "0";
  const camPos = new THREE.Vector3(data.side * (HALL_W / 2 - 4.2), GALLERY_Y + 1.65, data.z);
  const camTgt = new THREE.Vector3(data.side * (HALL_W / 2 - 0.1), GALLERY_Y + 1.6, data.z);
  goToPreset(null, { pos: camPos, target: camTgt });
  if (camTransition) camTransition.dur = 1050;

  tween(
    820,
    (v) => {
      refs.doorPivot.rotation.y = v * Math.PI * 0.48;
      refs.thresholdGlow.material.opacity = 0.1 + v * 0.48;
      stage.dataset.doorOpen = v.toFixed(3);
    },
    null,
    easeOut
  );
  window.setTimeout(() => {
    if (activeDoor !== refs) return;
    openWithFade(() => {
      if (activeDoor !== refs) return;
      stage.dataset.doorMotion = "open";
      stage.dataset.doorOpen = "1";
      busy = false;
      openPanelRoom(data.panelId, data.historyIndex || 0);
    });
  }, 620);
}

function closeActiveDoor() {
  if (!activeDoor) return;
  AudioFX.creak(); // M6: the door groans back shut
  const refs = activeDoor;
  activeDoor = null;
  busy = false;
  const from = refs.doorPivot.rotation.y;
  const glow = refs.thresholdGlow.material.opacity;
  stage.dataset.doorMotion = "closing";
  tween(
    460,
    (v) => {
      refs.doorPivot.rotation.y = from * (1 - v);
      refs.thresholdGlow.material.opacity = glow + (0.1 - glow) * v;
      stage.dataset.doorOpen = (1 - v).toFixed(3);
    },
    () => {
      stage.dataset.doorMotion = "closed";
      stage.dataset.doorOpen = "0";
    },
    easeInOut
  );
}

renderer.domElement.addEventListener("click", (e) => {
  if (busy || anyOverlayOpen()) return;
  const dist = Math.hypot(e.clientX - downPos.x, e.clientY - downPos.y);
  if (dist > 6) return;
  setPointer(e);
  raycaster.setFromCamera(pointer, camera);
  const hit = raycaster.intersectObjects(interactables, false)[0];
  if (!hit) return;
  const data = hit.object.userData.interact;
  AudioFX.ensure();

  if (data.kind === "book") {
    flyBookToReadingChair(hit, data);
  } else if (data.kind === "shelf") {
    AudioFX.chime();
    sitAndOpenReading(data.shelfId, null);
  } else if (data.kind === "chair") {
    AudioFX.chime();
    sitAndOpenReading("conversations", null);
  } else if (data.kind === "panelRoom") {
    AudioFX.chime();
    enterPanelThroughDoor(data);
  } else if (data.kind === "librarianOffice") {
    AudioFX.chime();
    goToPreset(null, {
      pos: new THREE.Vector3(0, GALLERY_Y + 1.75, -18.6),
      target: new THREE.Vector3(0, GALLERY_Y + 2.0, -27.6),
    });
    openWithFade(() => openLibrarianChat());
  } else if (data.kind === "voiceToggle") {
    AudioFX.click();
    if (data.toggle === "stt") toggleSTT();
    else toggleTTS();
  } else if (data.kind === "jarvis") {
    AudioFX.page();
    goToPreset("desk");
    openChat();
  }
});

function anyOverlayOpen() {
  return ["#reading", "#panelRoom", "#chat", "#librarianChat", "#mailbox", "#globalSearch"].some((s) => $(s)?.classList.contains("on"));
}

/* --------------------- BOOK FLIGHT -> SEATED READING CHAIR ----------------- */
function flyBookToReadingChair(hit, data) {
  busy = true;
  AudioFX.page();
  const start = hit.point.clone();

  // Animated 3D book flying from the freestanding bookshelf toward the fireside reading table
  const grp = new THREE.Group();
  const pal = BOOK_PALETTES[Math.floor(Math.random() * BOOK_PALETTES.length)];
  const coverMat = new THREE.MeshStandardMaterial({ color: pal.leather, roughness: 0.48, metalness: 0.14 });
  const coverL = new THREE.Mesh(new THREE.BoxGeometry(0.56, 0.78, 0.045), coverMat);
  const coverR = coverL.clone();
  const pageMat = new THREE.MeshStandardMaterial({
    map: TEX_PAGE_OPEN,
    emissive: 0xffe9b8,
    emissiveIntensity: 0.75,
    roughness: 0.75,
  });
  const pages = new THREE.Mesh(new THREE.BoxGeometry(0.52, 0.72, 0.06), pageMat);
  coverL.position.x = -0.28;
  coverR.position.x = 0.28;
  grp.add(coverL, coverR, pages);
  grp.position.copy(start);
  grp.scale.setScalar(0.55);
  scene.add(grp);

  // Move camera into the velvet reading chair while the book glides into place!
  goToPreset("readingChair");
  AudioFX.startFire();

  const tableTarget = new THREE.Vector3(-1.15, 1.32, -24.0);
  const from = start.clone();
  tween(
    760,
    (t) => {
      grp.position.lerpVectors(from, tableTarget, t);
      grp.position.y += Math.sin(t * Math.PI) * 1.1;
      grp.scale.setScalar(0.55 + t * 0.7);
      grp.rotation.y = t * Math.PI * 1.25;
    },
    () => {
      tween(
        340,
        (t) => {
          coverL.rotation.y = t * 1.85;
          coverR.rotation.y = -t * 1.85;
        },
        () => {
          scene.remove(grp);
          busy = false;
          openReading(data.shelfId, data.entryId || null, data.entryIndex ?? 0, data.entryPage || 1);
        },
        easeOut
      );
    },
    easeOut
  );
}

function sitAndOpenReading(shelfId, entryId) {
  goToPreset("readingChair");
  AudioFX.startFire();
  openReading(shelfId, entryId, 0);
}

function openWithFade(fn) {
  const f = $("#fade");
  f.classList.add("on");
  setTimeout(() => {
    fn();
    setTimeout(() => f.classList.remove("on"), 120);
  }, 360);
}

/* ------------------------------- overlays & dock --------------------------- */
function closeOverlays() {
  closeActiveDoor();
  const wasReading = $("#reading").classList.contains("on");
  document.querySelectorAll(".overlay.on").forEach((o) => o.classList.remove("on"));
  document.body.classList.remove("overlay-open");
  AudioFX.stopFire();
  if (wasReading) {
    goToPreset("hall");
  }
}
$("#readingBack").onclick = () => {
  AudioFX.page();
  closeOverlays();
};
$("#prBack").onclick = () => {
  AudioFX.page();
  closeOverlays();
};
function toggleDock() {
  const wrap = $("#dockWrap");
  const btn = $("#dockToggle");
  const collapsed = wrap.classList.toggle("collapsed");
  btn.setAttribute("aria-expanded", String(!collapsed));
  btn.textContent = collapsed ? "▴ Show Controls" : "▾ Hide Controls";
}
$("#dockToggle").onclick = toggleDock;
document.querySelectorAll(".dock-btn[data-cam]").forEach((btn) => {
  btn.onclick = () => goToPreset(btn.dataset.cam);
});
$("#dockMemories").onclick = () => {
  AudioFX.chime();
  sitAndOpenReading("day-books", null);
};

/* ------------------------- STT / TTS VOICE CONTROLS ------------------------ */
// (voiceState itself is declared in the chat-wiring section above the throw)
function syncVoiceUI() {
  const sttText = voiceState.sttOn ? "STT · Voice In: ON" : "STT · Voice In: OFF";
  const ttsText = voiceState.ttsOn ? "TTS · Voice Out: ON" : "TTS · Voice Out: OFF";

  const dStt = $("#deskSttToggle");
  const dTts = $("#deskTtsToggle");
  if (dStt) {
    dStt.setAttribute("aria-pressed", String(voiceState.sttOn));
    dStt.querySelector("span:last-child").textContent = sttText;
  }
  if (dTts) {
    dTts.setAttribute("aria-pressed", String(voiceState.ttsOn));
    dTts.querySelector("span:last-child").textContent = ttsText;
  }
  const dockStt = $("#dockSttBtn");
  const dockTts = $("#dockTtsBtn");
  if (dockStt) {
    dockStt.setAttribute("aria-pressed", String(voiceState.sttOn));
    dockStt.textContent = voiceState.sttOn ? "STT On" : "STT Off";
  }
  if (dockTts) {
    dockTts.setAttribute("aria-pressed", String(voiceState.ttsOn));
    dockTts.textContent = voiceState.ttsOn ? "TTS On" : "TTS Off";
  }

  // Flip physical 3D crystal toggle switches on Jarvis's Desk!
  if (voiceSwitches.stt) {
    const sw = voiceSwitches.stt;
    sw.pivot.rotation.x = voiceState.sttOn ? 0.42 : -0.42;
    sw.gemMat.color.setHex(voiceState.sttOn ? 0x4ce09a : 0xd99b43);
    sw.gemMat.emissive.setHex(voiceState.sttOn ? 0x1d9e64 : 0x8a5216);
    sw.gemMat.emissiveIntensity = voiceState.sttOn ? 1.8 : 0.55;
  }
  if (voiceSwitches.tts) {
    const sw = voiceSwitches.tts;
    sw.pivot.rotation.x = voiceState.ttsOn ? 0.42 : -0.42;
    sw.gemMat.color.setHex(voiceState.ttsOn ? 0x6ac7ff : 0xd99b43);
    sw.gemMat.emissive.setHex(voiceState.ttsOn ? 0x2277c9 : 0x8a5216);
    sw.gemMat.emissiveIntensity = voiceState.ttsOn ? 1.8 : 0.55;
  }

  const banner = $("#voiceBanner");
  if (banner) {
    if (voiceState.sttOn || voiceState.ttsOn) {
      banner.hidden = false;
      banner.textContent = [
        voiceState.sttOn ? "Speech-to-Text microphone armed" : "",
        voiceState.ttsOn ? "Text-to-Speech voice replies enabled" : "",
      ]
        .filter(Boolean)
        .join(" · ");
    } else {
      banner.hidden = true;
    }
  }
}

function startListeningOnce() {
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!SR) {
    const banner = $("#voiceBanner");
    if (banner) {
      banner.hidden = false;
      banner.textContent = "Browser SpeechRecognition is unavailable here — type directly at the Concierge desk.";
    }
    return;
  }
  if (voiceState.rec) {
    try {
      voiceState.rec.stop();
    } catch {}
  }
  const rec = new SR();
  rec.lang = "en-US";
  rec.interimResults = false;
  rec.maxAlternatives = 1;
  rec.onresult = (ev) => {
    const transcript = ev.results?.[0]?.[0]?.transcript?.trim();
    if (transcript) {
      if (!$("#chat").classList.contains("on")) openChat();
      $("#chatInput").value = transcript;
      $("#chatForm").requestSubmit();
    }
  };
  rec.onerror = () => {
    // stay quiet on aborted/no-speech
  };
  rec.onend = () => {
    if (voiceState.sttOn && $("#chat").classList.contains("on")) {
      setTimeout(() => {
        if (voiceState.sttOn) {
          try {
            rec.start();
          } catch {}
        }
      }, 300);
    }
  };
  voiceState.rec = rec;
  try {
    rec.start();
  } catch {}
}

function toggleSTT() {
  voiceState.sttOn = !voiceState.sttOn;
  if (voiceState.sttOn) {
    startListeningOnce();
  } else if (voiceState.rec) {
    try {
      voiceState.rec.stop();
    } catch {}
    voiceState.rec = null;
  }
  syncVoiceUI();
}

function speakText(text) {
  if (!voiceState.ttsOn || !text) return;
  if (!voiceState.synth || typeof SpeechSynthesisUtterance === "undefined") return;
  try {
    voiceState.synth.cancel();
    const utt = new SpeechSynthesisUtterance(text.slice(0, 800));
    utt.rate = 0.96;
    utt.pitch = 0.95;
    voiceState.synth.speak(utt);
  } catch {}
}

function toggleTTS() {
  voiceState.ttsOn = !voiceState.ttsOn;
  if (!voiceState.ttsOn && voiceState.synth) {
    try {
      voiceState.synth.cancel();
    } catch {}
  } else if (voiceState.ttsOn) {
    speakText("Concierge voice output enabled.");
  }
  syncVoiceUI();
}

$("#dockSttBtn").onclick = () => {
  AudioFX.click();
  toggleSTT();
};
$("#dockTtsBtn").onclick = () => {
  AudioFX.click();
  toggleTTS();
};
syncVoiceUI();

/* ===================== SHELVES & SEATED OPEN BOOK VIEW ==================== */
// (state itself is declared in the chat-wiring block above the WebGL throw,
//  so the reading area and global search work in gallery-fallback mode)

async function fetchShelfVolumes(shelf) {
  // The API permits 200 records per page. Follow every page so a large real
  // shelf never gains duplicate books merely to fill the available space.
  const first = await getJSON(`/api/shelves/${shelf.id}/entries?limit=200&page=1`);
  const docs = [first];
  const remaining = [];
  for (let page = 2; page <= (first.pages || 1); page++) {
    remaining.push(getJSON(`/api/shelves/${shelf.id}/entries?limit=200&page=${page}`));
  }
  docs.push(...(await Promise.all(remaining)));
  const entries = docs.flatMap((doc) => doc.entries || []);
  return entries.map((entry, i) => ({
    entry,
    page: Math.floor(i / 20) + 1, // the reading spread uses twenty volumes per page
    index: i % 20,
  }));
}

async function loadShelvesAndPopulateBooks() {
  try {
    const d = await getJSON("/api/shelves");
    state.shelves = d.shelves || d || [];
    const bundles = await Promise.all(
      state.shelves.map(async (shelf) => {
        try {
          return { shelf, volumes: await fetchShelfVolumes(shelf) };
        } catch (e) {
          console.warn(`shelf ${shelf.id}`, e);
          return { shelf, volumes: [] };
        }
      })
    );
    if (renderer) buildFirstFloorStacks(bundles);
  } catch (e) {
    console.warn("shelves", e);
  }
}

function shelfMeta(id) {
  return state.shelves.find((s) => s.id === id) || { id, name: id };
}

async function openReading(shelfId, targetEntryId = null, targetIdx = 0, targetPage = 1) {
  clearHoverTip();
  state.shelf = shelfMeta(shelfId);
  state.shelfPage = Math.max(1, targetPage || 1);
  state.shelfQuery = "";
  $("#shelfSearch").value = "";
  $("#readingShelfLabel").textContent = (state.shelf.name || state.shelf.label || shelfId).toUpperCase();
  $("#readingTitle").textContent = state.shelf.name || state.shelf.label || shelfId;
  $("#readingDesc").textContent =
    state.shelf.description || "Seated in the reading armchair with the fire crackling beside you.";
  $("#reading").classList.add("on");
  document.body.classList.add("overlay-open");
  AudioFX.startFire();
  await loadShelf(shelfId, null, targetEntryId, targetIdx);
}

async function loadShelf(shelfId, query, targetEntryId = null, targetIdx = 0) {
  if (!shelfId) return;
  state.shelf.id = shelfId;
  state.shelfQuery = query ?? state.shelfQuery;
  const list = $("#readingList");
  list.innerHTML = `<div class="ob-toc-item"><b>Opening the shelf…</b></div>`;
  try {
    let d;
    if (state.shelfQuery) {
      d = await getJSON(`/api/shelves/${shelfId}/search?q=${encodeURIComponent(state.shelfQuery)}&limit=20`);
    } else {
      d = await getJSON(`/api/shelves/${shelfId}/entries?limit=20&page=${state.shelfPage}`);
    }
    const entries = d.entries || d.results || d.matches || (Array.isArray(d) ? d : []);
    state.activeEntries = entries;
    state.shelfPages = d.pages || Math.max(1, Math.ceil((d.total || entries.length) / 20));
    $("#pageInfo").textContent = state.shelfQuery
      ? `${entries.length} match${entries.length === 1 ? "" : "es"}`
      : `p. ${d.page || state.shelfPage}/${state.shelfPages}`;
    $("#pagePrev").style.visibility = !state.shelfQuery && (d.page || 1) > 1 ? "visible" : "hidden";
    $("#pageNext").style.visibility = !state.shelfQuery && (d.page || 1) < state.shelfPages ? "visible" : "hidden";

    list.innerHTML = "";
    if (!entries.length) {
      list.innerHTML = `<div class="ob-toc-item"><b>No volumes filed here yet.</b></div>`;
      $("#obActiveTitle").textContent = "Blank Folio";
      $("#obActiveDate").textContent = "";
      $("#obActiveMeta").textContent = "";
      $("#obActiveSummary").textContent = "This shelf has no recorded entries yet.";
      $("#obSourceControls").hidden = true;
      $("#obActiveBody").textContent = "";
      state.folioRequest += 1;
      return;
    }

    let chosenIdx = 0;
    if (targetEntryId) {
      const found = entries.findIndex((e) => e.id === targetEntryId);
      if (found >= 0) chosenIdx = found;
    } else if (targetIdx >= 0) {
      chosenIdx = targetIdx % entries.length;
    }

    entries.forEach((en, idx) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "ob-toc-item" + (idx === chosenIdx ? " active" : "");
      const when = folioDate(en);
      btn.innerHTML = `<b>${esc(folioTitle(en))}</b>${when ? `<small>${esc(when)}</small>` : ""}`;
      btn.onclick = () => {
        AudioFX.page();
        selectBookInSpread(idx, shelfId);
      };
      list.appendChild(btn);
    });

    await selectBookInSpread(chosenIdx, shelfId);
  } catch (e) {
    list.innerHTML = `<div class="ob-toc-item"><b>Could not open shelf</b><small>${esc(e.message)}</small></div>`;
  }
}

function renderFolioBlocks(container, source, entry) {
  const blocks = folioBlocks(source, entry);
  const nodes = blocks.map((block) => {
    if (block.type === "heading") {
      const heading = document.createElement("h3");
      heading.textContent = block.text;
      return heading;
    }
    if (block.type === "quote") {
      const quote = document.createElement("blockquote");
      quote.textContent = block.text;
      return quote;
    }
    if (block.type === "list") {
      const list = document.createElement("ul");
      block.items.forEach((item) => {
        const li = document.createElement("li");
        li.textContent = item;
        list.appendChild(li);
      });
      return list;
    }
    const paragraph = document.createElement("p");
    paragraph.textContent = block.text;
    return paragraph;
  });
  container.replaceChildren(...nodes);
}

async function selectBookInSpread(idx, shelfId, sourcePath = null) {
  state.activeEntryIdx = idx;
  const en = state.activeEntries[idx];
  const request = ++state.folioRequest;
  document.querySelectorAll("#readingList .ob-toc-item").forEach((el, i) => el.classList.toggle("active", i === idx));
  if (!en) return;

  $("#obActiveTitle").textContent = folioTitle(en);
  $("#obActiveDate").textContent = folioDate(en);
  $("#obActiveMeta").textContent = [folioKind(en), folioStatus(en)].filter(Boolean).join(" · ");
  $("#obActiveSummary").textContent = folioSummary(en);

  const primary = en.source || {};
  const archives = Array.isArray(en.fields?.archival_sources) ? en.fields.archival_sources : [];
  const selectedPath = sourcePath || primary.path || "";
  const archive = archives.find((item) => item.path === selectedPath);
  state.activeSourcePath = selectedPath;
  const controls = $("#obSourceControls");
  controls.hidden = !archives.length;
  $("#obSourceMode").textContent = archive
    ? `Archival source · ${archive.label || "Library record"}`
    : "Illuminated manuscript";
  $("#obArchiveSource").textContent = archive ? "Return to manuscript" : "Open archival record";
  $("#obArchiveSource").onclick = () => {
    if (state.activeEntries[state.activeEntryIdx] !== en) return;
    AudioFX.page();
    const nextPath = archive ? primary.path : archives[0]?.path;
    if (nextPath) selectBookInSpread(state.activeEntryIdx, shelfId, nextPath);
  };

  const body = $("#obActiveBody");
  body.textContent = "Turning pages from the stacks…";
  try {
    const src = archive || primary;
    const qs = new URLSearchParams();
    if (src.path) qs.set("path", src.path);
    if (src.line) qs.set("line", src.line);
    const d = await getJSON(`/api/shelves/${shelfId}/source?${qs}`);
    // Neither a quick volume turn nor a source toggle may restore stale pages.
    if (state.folioRequest !== request) return;
    renderFolioBlocks(body, d, en);
  } catch (e) {
    if (state.folioRequest !== request) return;
    body.textContent = `The source could not be opened — ${e.message}`;
  }
}

// M5: Page turns — the left page physically flips when the pager is used.
function turnPage(dir) {
  const page = document.querySelector("#reading .ob-page-left");
  if (!page || window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
  page.classList.remove("turn-next", "turn-prev");
  void page.offsetWidth; // restart the animation
  page.classList.add(dir === "next" ? "turn-next" : "turn-prev");
  setTimeout(() => page.classList.remove("turn-next", "turn-prev"), 550);
}
// Test hook: headless verification drives the reading overlay directly.
window.__libraryTest = { openReading, turnPage };
$("#pagePrev").onclick = () => {
  AudioFX.page();
  state.shelfPage = Math.max(1, state.shelfPage - 1);
  turnPage("prev");
  loadShelf(state.shelf.id);
};
$("#pageNext").onclick = () => {
  AudioFX.page();
  state.shelfPage = Math.min(state.shelfPages, state.shelfPage + 1);
  turnPage("next");
  loadShelf(state.shelf.id);
};
$("#shelfSearchBtn").onclick = () => {
  const q = $("#shelfSearch").value.trim();
  // Global-search mode: re-run the all-shelves query instead of the shelf 404.
  if (state.shelf?.id === "__search__") {
    openGlobalSearch(q || state.shelfQuery);
    return;
  }
  state.shelfPage = 1;
  loadShelf(state.shelf.id, q);
};
$("#shelfSearch").addEventListener("keydown", (e) => {
  if (e.key === "Enter") $("#shelfSearchBtn").click();
});

/* ================= UNIFIED 2F PANEL ROOM (MAGIC BLACKBOARD + MEMORIES) ================= */
async function loadPanelsAndBuildGallery() {
  try {
    const panels = await getJSON("/api/panels");
    const configured = Array.isArray(panels) ? panels : [];
    state.panels = await Promise.all(
      configured.map(async (panel) => {
        try {
          const d = await getJSON(`/api/panel/${encodeURIComponent(panel.id)}/activity?limit=50`);
          const historyEvents = Array.isArray(d) ? d : d.events || d.items || [];
          return { ...panel, historyEvents };
        } catch (e) {
          console.warn(`panel history ${panel.id}`, e);
          return { ...panel, historyEvents: [] };
        }
      })
    );
    buildSecondFloorAlternatingBays(state.panels);
  } catch (e) {
    console.warn("panels", e);
  }
  try {
    const mem = await getJSON("/api/memory");
    state.memories = mem.summary || [];
  } catch {}
}

async function openPanelRoom(panelId, initialIndex = 0) {
  clearHoverTip();
  state.panelId = panelId;
  const meta = state.panels.find((p) => p.id === panelId) || { id: panelId, name: panelId, description: "" };
  $("#prTitle").textContent = meta.name || panelId;
  $("#prDesc").textContent = meta.description || "Panel study room — Magic Blackboard & room memories.";
  $("#prModelTag").textContent = meta.model_name ? `Model: ${meta.model_name}` : "";
  fillWorkshopForm(); // F6: prefill the room's workshop strip
  $("#panelRoom").classList.add("on");
  document.body.classList.add("overlay-open");

  $("#bbPrompt").textContent = "Reading this room's history…";
  $("#bbFrom").textContent = "—";
  $("#bbTo").textContent = "—";
  $("#bbTime").textContent = "—";
  $("#bbMemories").textContent = "—";

  try {
    const d = await getJSON(`/api/panel/${encodeURIComponent(panelId)}/activity`);
    state.bbEvents = Array.isArray(d) ? d : d.events || d.items || [];
    // Live state from _state.json
    state.livePanelState = d.live || {};
    state.bbIndex = Math.min(Math.max(0, initialIndex), Math.max(0, state.bbEvents.length - 1));
    renderPanelBlackboard(meta, true); // M3: write the blackboard in on entry
    renderPanelHistoryShelf();
    updateDoorStateDots(); // F1: update door plates with live state
  } catch (e) {
    state.bbEvents = [];
    state.livePanelState = {};
    $("#bbPrompt").textContent = `Could not load history: ${e.message}`;
    $("#bbCount").textContent = "0 / 0";
  }
}

// F1: Update 2F balcony door state indicators (3D dot color)
function updateDoorStateDots() {
  // Door state dots are stored in state.panelDoorMeshes Map
  if (!state.panelDoorMeshes) return;
  state.panelDoorMeshes.forEach((meshes, pid) => {
    const live = state.livePanelState[pid] || {};
    const status = live.status || "idle";
    const dot = meshes.stateDot;
    if (dot && dot.material) {
      if (status === "running") {
        dot.material.color.setHex(0xe9a13b); // amber — working
        dot.material.opacity = 1.0;
      } else if (status === "error") {
        dot.material.color.setHex(0xbf3f3f); // red — failed
        dot.material.opacity = 1.0;
      } else if (status === "success") {
        dot.material.color.setHex(0x5fbf7f); // green — last run ok
        dot.material.opacity = 0.7;
      } else {
        dot.material.color.setHex(0x5fbf7f); // idle green
        dot.material.opacity = 0.5;
      }
    }
  });
}

/* ---------------- M3: chalk-writing blackboard ----------------
   On room entry the blackboard writes itself in: PROMPT first, TO staggered
   behind it (~260ms), memory items fading in one by one. A chalk-dust glow
   rides along while a line is being written. History navigation renders
   instantly, and any new render cancels an in-flight write so nothing
   fights itself. */
function bbClearTimers() {
  bbTimers.forEach((t) => { clearInterval(t); clearTimeout(t); });
  bbTimers = [];
  document.querySelectorAll(".chalk-writing").forEach((el) => el.classList.remove("chalk-writing"));
}
function chalkWrite(el, text, animate, delayMs) {
  if (!el) return;
  if (!animate) { el.textContent = text; return; }
  const start = () => {
    const ticks = 22, tickMs = 32; // ~0.7s to write any length
    const step = Math.max(1, Math.ceil(text.length / ticks));
    let i = 0;
    el.textContent = "";
    el.classList.add("chalk-writing");
    const timer = setInterval(() => {
      i = Math.min(text.length, i + step);
      el.textContent = text.slice(0, i);
      if (i >= text.length) { clearInterval(timer); el.classList.remove("chalk-writing"); }
    }, tickMs);
    bbTimers.push(timer);
  };
  if (delayMs > 0) bbTimers.push(setTimeout(start, delayMs));
  else start();
}

function renderPanelBlackboard(meta, animate = false) {
  bbClearTimers();
  const reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const writeChalk = !!animate && !reduced;
  if (writeChalk) {
    // M6: the chalk squeaks as the board is written in (a few dry strokes).
    [0, 200, 420].forEach((ms) => window.setTimeout(() => AudioFX.chalk(), ms));
  }
  const n = state.bbEvents.length;
  const ev = state.bbEvents[state.bbIndex];
  $("#bbCount").textContent = `${n ? state.bbIndex + 1 : 0} / ${n}`;

  // F1: Live state badge in the panel room header
  const live = state.livePanelState[state.panelId] || {};
  const liveBadge = $("#prLiveBadge");
  if (liveBadge) {
    const status = live.status || "idle";
    const updated = live.updated || "";
    liveBadge.textContent = `${status.toUpperCase()}${updated ? ` · ${updated.slice(11, 19)}` : ""}`;
    liveBadge.className = "pr-live-badge " + (status === "running" ? "running" : status === "error" ? "error" : "idle");
    liveBadge.hidden = false;
  }

  if (!ev) {
    $("#bbFrom").textContent = "the library";
    $("#bbPrompt").textContent = "No recorded invocations in this panel room yet.";
    $("#bbTo").textContent = meta?.capabilities?.length ? `Capabilities: ${meta.capabilities.join(", ")}` : "—";
    $("#bbTime").textContent = "—";
    $("#bbTo").classList.remove("expanded");
    return;
  }

  $("#bbFrom").textContent = ev.caller || ev.source || "library";
  const inp = ev.input ?? ev.prompt ?? "";
  chalkWrite($("#bbPrompt"), typeof inp === "string" ? inp : JSON.stringify(inp, null, 2), writeChalk, 0);
  const out = ev.output ?? ev.result ?? ev.status ?? "";
  const outText = typeof out === "string" ? out : JSON.stringify(out, null, 2);

  // F1: Expandable/collapsible output with copy button
  const toEl = $("#bbTo");
  toEl.dataset.full = outText;
  toEl.dataset.short = outText.length > 300 ? outText.slice(0, 300) + "…" : outText;
  chalkWrite(toEl, toEl.dataset.short, writeChalk, 260);
  toEl.classList.remove("expanded");

  // Add/ensure expand toggle button
  let expandBtn = $("#bbExpandBtn");
  if (!expandBtn) {
    expandBtn = document.createElement("button");
    expandBtn.id = "bbExpandBtn";
    expandBtn.type = "button";
    expandBtn.className = "bb-expand-btn";
    expandBtn.textContent = "Expand";
    expandBtn.onclick = () => toggleOutputExpand(toEl, expandBtn);
    toEl.parentNode.insertBefore(expandBtn, toEl.nextSibling);
  }
  expandBtn.textContent = "Expand";
  expandBtn.hidden = outText.length <= 300;

  $("#bbTime").textContent = `${ev.ts || ev.time || ""} (${ev.status || "ok"}${ev.duration_ms != null ? ` · ${ev.duration_ms}ms` : ""})`;

  // Filter relevant memories for this panel room + general library context
  const pidLower = String(state.panelId || "").toLowerCase();
  const relMemories = state.memories.filter(
    (m) =>
      m.content.toLowerCase().includes(pidLower) ||
      (m.claim_key || "").toLowerCase().includes(pidLower) ||
      (m.source_ref || "").toLowerCase().includes(pidLower)
  );
  const shownMemories = relMemories.length ? relMemories : state.memories.slice(0, 2);
  const memBox = $("#bbMemories");
  memBox.innerHTML = shownMemories.length
    ? shownMemories.map((m) => `<div class="bb-mem-item">${esc(m.content)} <small>(${esc(m.source_ref)})</small></div>`).join("")
    : `<div class="bb-mem-item">No linked memory nodes yet.</div>`;
  if (writeChalk) {
    memBox.querySelectorAll(".bb-mem-item").forEach((el, i) => {
      el.classList.add("chalk-fade");
      bbTimers.push(setTimeout(() => { el.style.opacity = "1"; }, 220 + i * 140));
    });
  }

  document.querySelectorAll("#prHistory .pr-book-btn").forEach((el, i) => el.classList.toggle("active", i === state.bbIndex));
}

function toggleOutputExpand(el, btn) {
  if (el.classList.toggle("expanded")) {
    el.textContent = el.dataset.full;
    btn.textContent = "Collapse";
  } else {
    el.textContent = el.dataset.short;
    btn.textContent = "Expand";
  }
  // Copy on double-click
  if (el.classList.contains("expanded")) {
    el.ondblclick = () => {
      navigator.clipboard.writeText(el.dataset.full).then(() => {
        const old = btn.textContent;
        btn.textContent = "Copied!";
        setTimeout(() => { btn.textContent = "Collapse"; }, 1200);
      });
    };
  }
}

function renderPanelHistoryShelf() {
  const rack = $("#prHistory");
  rack.innerHTML = "";
  $("#prShelfCount").textContent = `${state.bbEvents.length} volume${state.bbEvents.length === 1 ? "" : "s"}`;
  if (!state.bbEvents.length) {
    rack.innerHTML = `<div class="pr-book-btn"><div><b>Shelf is quiet</b><small>No invocations filed yet</small></div></div>`;
    return;
  }
  state.bbEvents.forEach((ev, i) => {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "pr-book-btn" + (i === state.bbIndex ? " active" : "");
    const pal = BOOK_PALETTES[i % BOOK_PALETTES.length];
    b.style.borderLeftColor = pal.foil;
    const when = String(ev.ts || ev.time || "").slice(0, 16).replace("T", " ");
    const label = ev.caller ? `${ev.caller} → ${ev.status || "ok"}` : `Record #${i + 1}`;
    b.innerHTML = `<div><b>${esc(label)}</b><small>${esc(when)}</small></div>`;
    b.onclick = () => {
      AudioFX.page();
      state.bbIndex = i;
      const meta = state.panels.find((p) => p.id === state.panelId);
      renderPanelBlackboard(meta);
    };
    rack.appendChild(b);
  });
}

$("#bbPrev").onclick = () => {
  if (state.bbIndex < state.bbEvents.length - 1) {
    AudioFX.page();
    state.bbIndex++;
    renderPanelBlackboard(state.panels.find((p) => p.id === state.panelId));
  }
};
$("#bbNext").onclick = () => {
  if (state.bbIndex > 0) {
    AudioFX.page();
    state.bbIndex--;
    renderPanelBlackboard(state.panels.find((p) => p.id === state.panelId));
  }
};

/* ------------------------------- concierge (JARVIS · SMART ROUTER) -------- */
function updateRouterBar(router, lastDecision) {
  const bar = $("#jarvisRouterBar");
  if (!bar || !router) return;
  const activeId = lastDecision?.model || router.recentDecisions?.[0]?.model || "gemini-4-hydrogen";
  const slot = (router.models || []).find((m) => m.id === activeId) || router.models?.[0];
  const tier = lastDecision?.difficulty || router.recentDecisions?.[0]?.difficulty || "standard";
  const left = slot ? `${slot.remainingDaily}/${slot.rpdLimit} daily left` : "";
  bar.textContent = `Google Free Smart Router · ${activeId} · ${tier}${left ? ` · ${left}` : ""}`;
}

function appendChatBubble(log, msg) {
  const isUser = msg.role === "user";
  const wrap = document.createElement("div");
  wrap.className = `con-msg ${isUser ? "you" : "jarvis"}`;
  const textEl = document.createElement("div");
  textEl.textContent = msg.text || "";
  wrap.appendChild(textEl);

  if (!isUser && Array.isArray(msg.toolActions) && msg.toolActions.length) {
    const toolsBox = document.createElement("div");
    toolsBox.className = "con-tools";
    msg.toolActions.forEach((act) => {
      const item = document.createElement("div");
      item.className = "con-tool-item" + (act.pendingVerificationId ? " pending" : "");
      item.textContent = `[${act.panel}] ${act.summary}${act.pendingVerificationId ? " · Awaiting Librarian verification" : ""}`;
      toolsBox.appendChild(item);
    });
    wrap.appendChild(toolsBox);
  }

  if (!isUser && (msg.model || msg.difficulty)) {
    const meta = document.createElement("div");
    meta.className = "con-meta";
    meta.textContent = [msg.sender || "Concierge", msg.model, msg.difficulty].filter(Boolean).join(" · ");
    wrap.appendChild(meta);
  }

  // F4: every filed exchange shows where its folio landed, and opens it.
  if (!isUser && msg.folio_id) {
    const filed = document.createElement("button");
    filed.type = "button";
    filed.className = "con-filed";
    filed.textContent = `filed as folio #${folioRef(msg.folio_id).slice(-8)}`;
    filed.title = "Open this conversation in the reading chair";
    filed.onclick = () => openFolio(msg.folio_id);
    wrap.appendChild(filed);
  }

  log.appendChild(wrap);
  return wrap;
}

function folioRef(folioId) {
  // Older records stored the .md path; newer ones store the entry id. Reduce
  // either to the bare entry id the conversations shelf keys on.
  let id = String(folioId || "");
  if (id.includes("/")) id = id.split("/").pop().replace(/\.md$/, "");
  return id;
}

function openFolio(folioId) {
  AudioFX.page();
  // The reading overlay is fallback-safe (state is declared above the throw),
  // so folio indicators open the book in every mode; the reading room is the
  // last resort if the overlay itself fails.
  openReading("conversations", folioRef(folioId)).catch(() => {
    window.location.href = "/reading-room";
  });
}

async function openChat() {
  clearHoverTip();
  $("#chat").classList.add("on");
  document.body.classList.add("overlay-open");
  const log = $("#chatLog");
  try {
    const d = await getJSON("/api/jarvis/chat");
    updateRouterBar(d.router);
    log.replaceChildren();
    const hist = Array.isArray(d.history) ? d.history : [];
    if (!hist.length) {
      const name = window.LibrarySetup?.getStatus()?.userName;
      appendChatBubble(log, {
        role: "assistant",
        sender: "Concierge",
        text: `${name ? `Welcome back, ${name}. ` : "Good evening. "}I am the Concierge at the center desk with full Library panel access. Ask me to run any panel, inspect shelves, or propose code changes (which The Librarian verifies first).`,
        model: d.router?.models?.[1]?.id || "gemini-4-hydrogen",
      });
    } else {
      hist.forEach((m) => appendChatBubble(log, m));
    }
    log.scrollTop = log.scrollHeight;
  } catch {
    if (!log.children.length) {
      appendChatBubble(log, {
        role: "assistant",
        sender: "Concierge",
        text: "Good evening. Concierge here at the center desk.",
      });
    }
  }
  $("#chatInput").focus();
}

/* ------------------------------- THE LIBRARIAN (SEPARATE CHAT & VERIFICATION) */
async function populateLibrarianModelSelect(activeModel) {
  const sel = $("#libModelSelect");
  if (!sel) return;
  try {
    const models = await getJSON("/api/models");
    const list = Array.isArray(models) ? models.filter((m) => !/embed|bge/i.test(m)) : [];
    if (activeModel && !list.includes(activeModel)) list.unshift(activeModel);
    sel.innerHTML = list
      .map((m) => `<option value="${esc(m)}" ${m === activeModel ? "selected" : ""}>${esc(m)}</option>`)
      .join("");
  } catch {}
}

function renderVerificationQueue(items) {
  const box = $("#libVerifyList");
  const countEl = $("#libVerifyCount");
  if (!box) return;
  const list = Array.isArray(items) ? [...items].reverse() : [];
  const pendingCount = list.filter((v) => v.status === "pending").length;
  if (countEl) countEl.textContent = `${pendingCount} pending`;
  if (!list.length) {
    box.innerHTML = `<div class="verif-card"><div class="verif-meta">No code or work proposals waiting for Librarian verification.</div></div>`;
    return;
  }
  box.replaceChildren();
  list.forEach((v) => {
    const card = document.createElement("div");
    card.className = `verif-card ${v.status || "pending"}`;

    const top = document.createElement("div");
    top.className = "verif-top";
    const titleEl = document.createElement("b");
    titleEl.textContent = v.title || v.task || v.id;
    const stateEl = document.createElement("span");
    stateEl.className = "verif-state";
    stateEl.textContent = v.status || "pending";
    top.append(titleEl, stateEl);

    const meta = document.createElement("div");
    meta.className = "verif-meta";
    meta.textContent = `${v.kind || "task"} · by ${v.submitted_by || "concierge"}${v.targetId || v.targetPath ? ` · target: ${v.targetId || v.targetPath}` : ""}`;

    card.append(top, meta);
    if (v.rationale) {
      const rat = document.createElement("div");
      rat.className = "verif-meta";
      rat.textContent = v.rationale;
      card.appendChild(rat);
    }
    if (v.proposedCode) {
      const pre = document.createElement("pre");
      pre.className = "verif-code";
      pre.textContent = v.proposedCode.slice(0, 800);
      card.appendChild(pre);
    }

    if (v.status === "pending") {
      const acts = document.createElement("div");
      acts.className = "verif-actions";

      const autoBtn = document.createElement("button");
      autoBtn.type = "button";
      autoBtn.className = "brass";
      autoBtn.textContent = "Librarian Verify";
      autoBtn.onclick = async () => {
        autoBtn.disabled = true;
        autoBtn.textContent = "Reviewing…";
        try {
          await postJSON(`/api/verification/${encodeURIComponent(v.id)}/librarian-review`, {});
          await refreshLibrarianWorkspace();
          await loadPanelsAndBuildGallery();
        } catch (err) {
          autoBtn.textContent = err.message;
        }
      };

      const accBtn = document.createElement("button");
      accBtn.type = "button";
      accBtn.className = "brass";
      accBtn.textContent = "Approve & Apply";
      accBtn.onclick = async () => {
        accBtn.disabled = true;
        await postJSON(`/api/verification/${encodeURIComponent(v.id)}/decide`, { verdict: "accepted" });
        await refreshLibrarianWorkspace();
        await loadPanelsAndBuildGallery();
      };

      const rejBtn = document.createElement("button");
      rejBtn.type = "button";
      rejBtn.className = "brass";
      rejBtn.textContent = "Reject";
      rejBtn.onclick = async () => {
        rejBtn.disabled = true;
        await postJSON(`/api/verification/${encodeURIComponent(v.id)}/decide`, { verdict: "rejected" });
        await refreshLibrarianWorkspace();
      };

      acts.append(autoBtn, accBtn, rejBtn);
      card.appendChild(acts);
    }
    box.appendChild(card);
  });
}

async function refreshLibrarianWorkspace() {
  const d = await getJSON("/api/librarian/chat");
  const meta = $("#librarianModelMeta");
  if (meta) {
    meta.textContent = `Model: ${d.model}`;
  }
  await populateLibrarianModelSelect(d.model);
  const log = $("#librarianLog");
  if (log) {
    log.replaceChildren();
    const hist = Array.isArray(d.history) ? d.history : [];
    if (!hist.length) {
      appendChatBubble(log, {
        role: "assistant",
        sender: "The Librarian",
        text: `Welcome to the workroom. I run separately from the Concierge on ${d.model}, and I verify every Library code change before it takes effect.`,
        model: d.model,
      });
    } else {
      hist.forEach((m) => appendChatBubble(log, m));
    }
    log.scrollTop = log.scrollHeight;
  }
  renderVerificationQueue(d.verifications || []);
}

async function openLibrarianChat() {
  clearHoverTip();
  $("#librarianChat").classList.add("on");
  document.body.classList.add("overlay-open");
  try {
    await refreshLibrarianWorkspace();
  } catch (err) {
    const log = $("#librarianLog");
    if (log) appendChatBubble(log, { role: "assistant", sender: "The Librarian", text: `Workroom notice: ${err.message}` });
  }
  $("#librarianInput").focus();
}

/* --------------------------------- boot ------------------------------------ */
window.addEventListener("resize", () => {
  if (!renderer) return;
  camera.aspect = window.innerWidth / window.innerHeight;
  camera.updateProjectionMatrix();
  renderer.setPixelRatio(isSoftwareGl ? 1 : Math.min(window.devicePixelRatio, 2));
  renderer.setSize(window.innerWidth, window.innerHeight);
});

async function boot() {
  if (window.LibrarySetup) {
    await window.LibrarySetup.init({
      onComplete: (st) => {
        if (st?.userName) {
          $("#groundHealth").textContent = `Welcome, ${st.userName}`;
        }
        if ($("#librarianChat")?.classList.contains("on")) {
          refreshLibrarianWorkspace();
        }
      },
    });
  }
  await Promise.all([loadShelvesAndPopulateBooks(), loadPanelsAndBuildGallery()]);
  try {
    const hb = await getJSON("/api/heartbeat");
    const h = hb.heartbeat || hb;
    const uName = window.LibrarySetup?.getStatus()?.userName;
    $("#groundHealth").textContent = h.alive
      ? (uName ? `The house is awake · ${uName}` : "The house is awake")
      : "The house is quiet";
  } catch {
    $("#groundHealth").textContent = "The house is quiet";
  }
}
boot();

/* ---------------------------------- loop ----------------------------------- */
let frameId = 0;
function afterDraw(cb) {
  const gl = renderer.getContext();
  if (!gl || typeof gl.fenceSync !== "function") {
    frameId = window.setTimeout(cb, 80);
    return;
  }
  const sync = gl.fenceSync(gl.SYNC_GPU_COMMANDS_COMPLETE, 0);
  gl.flush();
  const poll = () => {
    const st = sync && gl.getSyncParameter(sync, gl.SYNC_STATUS);
    if (st === gl.UNSIGNALED) {
      frameId = window.setTimeout(poll, 5);
    } else {
      gl.deleteSync(sync);
      frameId = window.setTimeout(cb, 80);
    }
  };
  frameId = window.setTimeout(poll, 5);
}

let last = performance.now();
function tick(now = performance.now()) {
  const dt = Math.min(0.05, (now - last) / 1000);
  last = now;
  runTweens(now);

  if (camTransition) {
    const u = Math.min(1, (now - camTransition.t0) / camTransition.dur);
    const k = easeOut(u);
    camera.position.lerpVectors(camTransition.fromPos, camTransition.pos, k);
    controls.target.lerpVectors(camTransition.fromTarget, camTransition.target, k);
    if (u >= 1) camTransition = null;
  }
  controls.update();

  const t = now / 1000;

  // Jarvis floating hover & rotating celestial armillary rings
  jarvisGrp.position.y = 1.5 + Math.sin(t * 1.4) * 0.08;
  halo.rotation.z = t * 0.55;
  halo2.rotation.x = t * 0.42;
  halo3.rotation.y = -t * 0.35;
  orb.rotation.y = t * 0.45;

  // M4: Figures breathe — the cloak rises and falls slowly; the visage blinks
  // (brief dim) every ~5-11 s; the office lantern glow tracks presence state.
  const breath = REDUCED_MOTION ? 0 : Math.sin(t * 0.85);
  cloakMesh.scale.set(1 + breath * 0.006, 1 + breath * 0.014, 1 + breath * 0.006);
  orb.position.y = 1.05 + breath * 0.01;
  orbHaloSprite.position.y = orb.position.y;
  let blinkK = 1;
  if (!REDUCED_MOTION) {
    if (jarvisBlinkUntil < 0 && t > jarvisNextBlinkAt) jarvisBlinkUntil = t + 0.16;
    if (jarvisBlinkUntil > 0) {
      if (t >= jarvisBlinkUntil) {
        jarvisBlinkUntil = -1;
        jarvisNextBlinkAt = t + 5 + Math.random() * 6;
      } else {
        blinkK = 0.25;
      }
    }
  }
  orb.material.emissiveIntensity = (1.3 + Math.sin(t * 2.2) * 0.2) * blinkK;
  orbHaloSprite.material.opacity = 0.8 * (0.7 + 0.3 * blinkK);
  officeLanternGlows.forEach((g, i) => {
    const flick = 0.94 + Math.sin(t * 5 + i * 2.3) * 0.06;
    const target = presenceGlowTarget * flick;
    g.material.opacity += (target - g.material.opacity) * Math.min(1, dt * 2);
  });

  // 3D Hearth flames flicker & ambient crackle pop when sitting by the fire
  hearthFlames.forEach((f) => {
    const pulse = 0.86 + Math.sin(t * 8.5 + f.phase) * 0.22 + Math.cos(t * 13 + f.phase) * 0.1;
    f.mesh.scale.set(f.baseW * (0.94 + Math.cos(t * 6.5 + f.phase) * 0.1), f.baseH * pulse, 1);
    f.mesh.position.y = f.baseY + Math.sin(t * 7.2 + f.phase) * 0.06;
  });
  if ($("#reading").classList.contains("on") && Math.random() < 0.07) {
    AudioFX.pop();
  }

  chandelierLights.forEach((l, i) => {
    l.intensity = 48 + Math.sin(t * 6.5 + i * 2.1) * 4.5 + Math.sin(t * 13 + i) * 1.8;
  });
  hearthEmberLights.forEach((l, i) => {
    l.intensity = 34 + Math.sin(t * 9 + i) * 6.5 + Math.sin(t * 17) * 2.5;
  });
  flameSprites.forEach((sp, i) => {
    const s = 0.58 + Math.sin(t * 9 + i * 1.7) * 0.07;
    sp.scale.set(s, s, 1);
  });

  // Rain on the tall windows (procedural, cheap, toggleable)
  // We render rain as a screen-space overlay when camera is near rear wall
  const camZ = camera.position.z;
  if (camZ < -15 && rainDrops.length === 0) {
    initRain();
  }
  if (rainDrops.length > 0) {
    updateRain(dt, camZ);
  }

  // Heartbeat pulse orb tick (A9: observability)
  if (heartbeatPulseOrb && typeof heartbeatPulseOrb.tick === "function") {
    heartbeatPulseOrb.tick(dt, t);
  }

  // Candle flicker (M1: atmosphere)
  candleLights.forEach((l) => {
    if (!l || !l.userData) return;
    const ud = l.userData;
    ud.phase += dt * 8.5;
    const flicker = Math.sin(ud.phase) * 0.18 + Math.sin(ud.phase * 2.3) * 0.08 + Math.sin(ud.phase * 5.7) * 0.04;
    l.intensity = ud.baseIntensity * (1 + flicker);
  });

  // Fireplace glow pulse (M1: atmosphere) - hearth embers breathe
  hearthEmberLights.forEach((l, i) => {
    if (!l || !l.userData) return;
    const ud = l.userData;
    ud.phase = (ud.phase || 0) + dt * 3.2;
    const pulse = Math.sin(ud.phase) * 0.22 + Math.sin(ud.phase * 1.7) * 0.1;
    l.intensity = (ud.baseIntensity || 36) * (1 + pulse);
  });

  // Dust motes drift (enhanced with per-mote velocity)
  const pos = dustGeo.attributes.position;
  for (let i = 0; i < DUST_N; i++) {
    let y = pos.getY(i) + dustVel[i * 3 + 1] * dt;
    if (y > 14) y = 0.3;
    pos.setY(i, y);
    pos.setX(i, pos.getX(i) + dustVel[i * 3] * dt + Math.sin(t * 0.35 + i) * 0.0022);
    pos.setZ(i, pos.getZ(i) + dustVel[i * 3 + 2] * dt + Math.cos(t * 0.28 + i) * 0.0018);
  }
  pos.needsUpdate = true;

  renderer.render(scene, camera);

  if (isSoftwareGl) afterDraw(() => tick());
  else frameId = requestAnimationFrame(tick);
}

tick();
} // end if (renderer) — 3D build stops here
