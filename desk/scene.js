/* ============================ THE LIBRARY · SCENE ============================ */
"use strict";

/* ------------------------------- helpers ---------------------------------- */
const $ = (s) => document.querySelector(s);
const j = (s) => Array.from(document.querySelectorAll(s));
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

async function getJSON(url) {
  const r = await fetch(url);
  if (!r.ok) throw new Error(`${url} → ${r.status}`);
  return r.json();
}
async function postJSON(url, body) {
  const r = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) });
  const d = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(d.error || `${url} → ${r.status}`);
  return d;
}

/* ----------------------------- scene sounds ------------------------------- */
/* The flat scene (/classic) gets the same audio language as the 3D hall:
   one master switch shared with world.js via the SAME localStorage key
   ("library.sceneSounds"), gated through ensure() so every sound honors it.
   All call sites are user gestures, so the AudioContext unlocks cleanly. */
const SceneFX = {
  ctx: null,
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
  noiseBuffer(ctx, seconds) {
    const buf = ctx.createBuffer(1, Math.max(1, Math.floor(ctx.sampleRate * seconds)), ctx.sampleRate);
    const d = buf.getChannelData(0);
    for (let i = 0; i < d.length; i++) d[i] = Math.random() * 2 - 1;
    return buf;
  },
  page() { // paper swish — shelf opening, page turns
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
  creak() { // heavy oak on its hinges — panel-room doors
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
  chalk() { // chalk on slate — blackboard navigation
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
  chime() { // soft confirmation — answers arriving, letters sealed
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
  click() { // soft latch — opening a conversation, the mailbox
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

/* seeded rng for book spines */
function seeded(str) {
  let h = 2166136261;
  for (let i = 0; i < str.length; i++) { h ^= str.charCodeAt(i); h = Math.imul(h, 16777619); }
  return () => { h = Math.imul(h ^ (h >>> 15), 2246822507); h = Math.imul(h ^ (h >>> 13), 3266489909); return ((h ^= h >>> 16) >>> 0) / 4294967295; };
}
const SPINE_COLORS = ["#7a2e2e", "#2e4a3a", "#2e3a5a", "#8a6a2e", "#5a3a5a", "#3a5a5a", "#6b4a2e", "#4a3a2a", "#7a5a2e", "#3a2e4a"];
function spines(id, n) {
  const rnd = seeded(id);
  let out = "";
  for (let i = 0; i < n; i++) {
    const c = SPINE_COLORS[Math.floor(rnd() * SPINE_COLORS.length)];
    const w = 4 + Math.floor(rnd() * 6);
    const hgt = 58 + Math.floor(rnd() * 42);
    out += `<i class="spine" style="width:${w}px;height:${hgt}%;background:${c}"></i>`;
  }
  return out;
}

/* ------------------------------- state ------------------------------------ */
const state = {
  shelves: [],
  panels: [],
  shelf: null,          // {id, name, description}
  shelfPage: 1,
  shelfPages: 1,
  shelfQuery: "",
  panel: null,          // panel id
  panelMeta: null,
  bbIndex: 0,
  bbEvents: [],
  livePanelState: {},   // F1: live state from _state.json per panel
  doorOpening: false,   // M2: one physical door transition at a time
  returnTo: "ground",   // where "back" goes from the reading area
  chatTarget: "jarvis", // jarvis | librarian
  mic: false,
  muted: false,
  presence: "idle",
};

/* ------------------------------- views ------------------------------------ */
const VIEWS = ["ground", "upper", "panelRoom", "reading", "office"];
function go(name, opts = {}) {
  const current = VIEWS.find((v) => $("#" + v).classList.contains("on"));
  if (current === "panelRoom" && name !== "panelRoom") SceneFX.creak(); // the door groans shut behind you
  VIEWS.forEach((v) => $("#" + v).classList.toggle("on", v === name));
  if (name === "upper") loadPanels();
  if (name === "panelRoom") loadBlackboard();
  if (name === "reading") loadShelf(opts.shelf || state.shelf?.id, opts.query ?? state.shelfQuery);
  if (name === "office") { loadLetters(); loadPulseLedger(); pollPresence(); }
}
document.addEventListener("click", (e) => {
  const b = e.target.closest("[data-back]");
  if (b) go(b.dataset.back);
});
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") {
    if ($("#chatDrawer").classList.contains("on")) return closeChat();
    if ($("#lettersDrawer").classList.contains("on")) return $("#lettersDrawer").classList.remove("on");
    const on = VIEWS.find((v) => $("#" + v).classList.contains("on"));
    if (on === "upper" || on === "panelRoom" || on === "office") go("ground");
    else if (on === "reading") go(state.returnTo);
  }
});

/* ------------------------------ shelves ----------------------------------- */
async function loadShelves() {
  try {
    const d = await getJSON("/api/shelves");
    state.shelves = d.shelves || d || [];
    const left = $("#shelvesLeft"), right = $("#shelvesRight");
    left.innerHTML = ""; right.innerHTML = "";
    state.shelves.forEach((s, i) => {
      const el = document.createElement("div");
      el.className = "shelf-unit";
      el.title = s.description || s.name || s.id;
      el.innerHTML = `
        <div class="spines">${spines(s.id, 14)}</div>
        <div class="shelf-board"></div>
        <div class="shelf-plate"><b>${esc(s.name || s.label || s.id)}</b><span>${s.count ?? ""}</span></div>`;
      el.onclick = () => openShelf(s);
      (i < Math.ceil(state.shelves.length / 2) ? left : right).appendChild(el);
    });
  } catch (e) { console.warn("shelves", e); }
}
function openShelf(s) {
  SceneFX.page(); // pulling a volume off the shelf
  state.shelf = { id: s.id, name: s.name || s.label || s.id, description: s.description || "" };
  state.shelfPage = 1; state.shelfQuery = "";
  state.returnTo = $("#ground").classList.contains("on") ? "ground" : "upper";
  go("reading");
}

/* ---------------------------- reading area -------------------------------- */
async function loadShelf(shelfId, query) {
  if (!shelfId) return;
  state.shelf = state.shelf || { id: shelfId };
  state.shelf.id = shelfId;
  state.shelfQuery = query ?? state.shelfQuery;
  $("#shelfSearch").value = state.shelfQuery;
  const meta = state.shelves.find((s) => s.id === shelfId) || {};
  $("#readingTitle").textContent = meta.name || meta.label || shelfId;
  $("#readingDesc").textContent = meta.description || "";
  $("#readingBack").dataset.back = state.returnTo;
  const list = $("#readingList");
  list.innerHTML = `<div class="book-page"><div class="bp-head"><b>Opening the shelf…</b></div></div>`;
  try {
    // Load available days for jump-to-day dropdown
    loadShelfDays(shelfId);
    let d;
    const dayFilter = $("#shelfDayFilter").value;
    const params = new URLSearchParams();
    if (state.shelfQuery) {
      params.set("q", state.shelfQuery);
      params.set("limit", "20");
      d = await getJSON(`/api/shelves/${shelfId}/search?${params}`);
    } else {
      params.set("limit", "20");
      params.set("page", String(state.shelfPage));
      if (dayFilter) params.set("day", dayFilter);
      d = await getJSON(`/api/shelves/${shelfId}/entries?${params}`);
    }
    const entries = d.entries || d.results || (Array.isArray(d) ? d : []);
    state.shelfPages = d.pages || Math.max(1, Math.ceil((d.total || entries.length) / 20));
    $("#pageInfo").textContent = state.shelfQuery ? `${entries.length} match${entries.length === 1 ? "" : "es"}` : `page ${d.page || state.shelfPage} of ${state.shelfPages}`;
    $("#pagePrev").style.visibility = (!state.shelfQuery && (d.page || 1) > 1) ? "visible" : "hidden";
    $("#pageNext").style.visibility = (!state.shelfQuery && (d.page || 1) < state.shelfPages) ? "visible" : "hidden";
    list.innerHTML = "";
    if (!entries.length) {
      list.innerHTML = `<div class="book-page"><div class="bp-head"><b>The shelf is quiet.</b></div><p class="bp-sum">Nothing filed here yet.</p></div>`;
      return;
    }
    entries.forEach((en, i) => {
      const el = bookPage(en, shelfId);
      el.style.setProperty("--turn-i", String(Math.min(i, 12)));
      list.appendChild(el);
    });
  } catch (e) {
    list.innerHTML = `<div class="book-page"><div class="bp-head"><b>Could not open the shelf.</b></div><p class="bp-sum">${esc(e.message)}</p></div>`;
  }
}

async function loadShelfDays(shelfId) {
  try {
    const d = await getJSON(`/api/shelves/${shelfId}/days`);
    const select = $("#shelfDayJump");
    const currentValue = select.value;
    select.innerHTML = `<option value="">Jump to day…</option>`;
    d.days.forEach((day) => {
      const opt = document.createElement("option");
      opt.value = day;
      opt.textContent = day;
      select.appendChild(opt);
    });
    if (currentValue && d.days.includes(currentValue)) {
      select.value = currentValue;
    }
  } catch (e) { console.warn("shelf days", e); }
}
function bookPage(en, shelfId) {
  const el = document.createElement("div");
  el.className = "book-page";
  const title = en.title || en.subject || en.id || "Untitled";
  const when = [en.day || en.date || "", en.time || ""].filter(Boolean).join(" · ");
  let extraHtml = "";
  // F2: Dossier cross-links to day books
  if (en.kind === "dossier" && en.day) {
    extraHtml += `<div class="bp-crosslink"><a class="plaque" data-day="${esc(en.day)}" data-shelf="day-books" title="Open day book for ${esc(en.day)}">📖 Open Day Book → ${esc(en.day)}</a></div>`;
  }
  // F2: Open on blackboard for panel traces
  if (en.kind === "panel-trace" && en.id) {
    extraHtml += `<div class="bp-crosslink"><button class="plaque" data-panel="${esc(en.id)}" title="Open this panel's blackboard">⚙ Open on Blackboard</button></div>`;
  }
  el.innerHTML = `
    <div class="bp-head"><b>${esc(title)}</b><span>${esc(when)}</span></div>
    ${en.summary || en.snippet ? `<p class="bp-sum">${esc(en.summary || en.snippet)}</p>` : ""}
    <div class="bp-tags">
      ${en.kind ? `<span class="bp-tag">${esc(en.kind)}</span>` : ""}
      ${en.status ? `<span class="bp-tag">${esc(en.status)}</span>` : ""}
      ${en.citation ? `<span class="bp-tag">${esc(en.citation)}</span>` : ""}
    </div>
    ${extraHtml}
    <div class="bp-body" hidden></div>`;
  el.onclick = async (ev) => {
    // Handle crosslink clicks separately
    const target = ev.target.closest("a[data-day], button[data-panel]");
    if (target) {
      ev.stopPropagation();
      if (target.matches("a[data-day]")) {
        const day = target.dataset.day;
        const shelf = target.dataset.shelf;
        state.shelfPage = 1;
        loadShelf(shelf, "");
        // Set the day filter after loadShelf starts
        setTimeout(() => { $("#shelfDayFilter").value = day; loadShelf(shelf); }, 0);
      } else if (target.matches("button[data-panel]")) {
        const panel = target.dataset.panel;
        openPanelRoom(panel);
      }
      return;
    }
    const body = el.querySelector(".bp-body");
    if (!body.hidden) { body.hidden = true; el.classList.remove("open"); return; }
    el.classList.add("open");
    body.hidden = false;
    if (body.dataset.loaded) return;
    body.textContent = "Fetching from the stacks…";
    try {
      const src = en.source || {};
      const qs = new URLSearchParams();
      if (src.path) qs.set("path", src.path);
      if (src.line) qs.set("line", src.line);
      const d = await getJSON(`/api/shelves/${shelfId}/source?${qs}`);
      body.textContent = d.content ?? d.text ?? (d.lines ? d.lines.join("\n") : JSON.stringify(d, null, 1));
      body.dataset.loaded = "1";
    } catch (e) { body.textContent = `(source unavailable — ${e.message})`; }
  };
  return el;
}
$("#pagePrev").onclick = () => { SceneFX.page(); state.shelfPage = Math.max(1, state.shelfPage - 1); loadShelf(); };
$("#pageNext").onclick = () => { SceneFX.page(); state.shelfPage = Math.min(state.shelfPages, state.shelfPage + 1); loadShelf(); };
$("#shelfSearchBtn").onclick = () => { state.shelfPage = 1; loadShelf(state.shelf?.id, $("#shelfSearch").value.trim()); };
$("#shelfSearch").addEventListener("keydown", (e) => { if (e.key === "Enter") $("#shelfSearchBtn").click(); });
$("#shelfDayFilter").addEventListener("change", () => { state.shelfPage = 1; loadShelf(state.shelf?.id); });
$("#shelfDayJump").addEventListener("change", () => {
  const day = $("#shelfDayJump").value;
  if (day) { $("#shelfDayFilter").value = day; state.shelfPage = 1; loadShelf(state.shelf?.id); }
  else { $("#shelfDayFilter").value = ""; state.shelfPage = 1; loadShelf(state.shelf?.id); }
});
$("#readingArea").onclick = () => openShelf(state.shelves.find((s) => s.id === "conversations") || state.shelves[0]);

/* ------------------------------- panels ----------------------------------- */
async function loadPanels() {
  try {
    const panels = await getJSON("/api/panels");
    state.panels = panels || [];
    const half = Math.ceil(state.panels.length / 2);
    const render = (list, rack) => {
      rack.innerHTML = "";
      list.forEach((p) => {
        const el = document.createElement("div");
        el.className = "panel-door";
        el.innerHTML = `
          <div class="pd-frame" title="${esc(p.name)} — ${esc(p.description || "")}">
            <div class="pd-leaf"></div><div class="pd-leaf"></div>
          </div>
          <span class="pd-plate">${esc(p.name || p.id)}</span>`;
        el.querySelector(".pd-frame").onclick = () => openPanelRoom(p.id, { door: el });
        rack.appendChild(el);
      });
    };
    render(state.panels.slice(0, half), $("#doorsLeft"));
    render(state.panels.slice(half), $("#doorsRight"));
  } catch (e) { console.warn("panels", e); }
}

/* ----------------------------- panel room --------------------------------- */
function openPanelRoom(pid, transition = {}) {
  if (state.doorOpening) return;
  SceneFX.creak(); // heavy oak swings open
  state.panel = pid;
  state.bbIndex = 0;
  const meta = state.panels.find((p) => p.id === pid);
  state.panelMeta = meta;
  $("#panelRoomTitle").textContent = meta?.name || pid;
  $("#panelRoomDesc").textContent = meta?.description || "";

  const door = transition.door;
  const reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  if (!door || reduced) {
    go("panelRoom");
    return;
  }

  state.doorOpening = true;
  door.dataset.motion = "opening";
  door.classList.add("opening");
  document.body.classList.add("door-walking");
  window.setTimeout(() => {
    go("panelRoom");
    state.doorOpening = false;
    document.body.classList.remove("door-walking");
    door.dataset.motion = "open";
    // Reset the physical door after the room has arrived so returning to the
    // hall reveals a gentle close rather than a snapped-back leaf.
    window.setTimeout(() => {
      door.classList.remove("opening");
      door.dataset.motion = "closed";
    }, 450);
  }, 720);
}
async function loadBlackboard() {
  $("#bbPrompt").textContent = "…";
  try {
    const d = await getJSON(`/api/panel/${state.panel}/activity`);
    state.bbEvents = Array.isArray(d) ? d : (d.events || d.items || []);
    state.livePanelState[state.panel] = d.live || {}; // F1: store live state
    state.bbIndex = 0;
    renderBB();
    renderPanelHistory();
  } catch (e) {
    state.bbEvents = [];
    state.livePanelState[state.panel] = {};
    $("#bbFrom").textContent = $("#bbPrompt").textContent = $("#bbTo").textContent = "—";
    $("#bbCount").textContent = "0 / 0";
  }
}
function renderBB() {
  const ev = state.bbEvents[state.bbIndex];
  const n = state.bbEvents.length;
  $("#bbCount").textContent = `${n ? state.bbIndex + 1 : 0} / ${n}`;

  // F1: Live state badge in the panel room header
  const live = state.livePanelState[state.panel] || {};
  const liveBadge = $("#prLiveBadge");
  if (liveBadge) {
    const status = live.status || "idle";
    const updated = live.updated || "";
    liveBadge.textContent = `${status.toUpperCase()}${updated ? ` · ${updated.slice(11, 19)}` : ""}`;
    liveBadge.className = "pr-live-badge " + (status === "running" ? "running" : status === "error" ? "error" : "idle");
    liveBadge.hidden = false;
  }

  if (!ev) {
    $("#bbFrom").textContent = $("#bbPrompt").textContent = $("#bbTo").textContent = $("#bbTime").textContent = "—";
    return;
  }
  $("#bbFrom").textContent = ev.caller || ev.source || ev.from || "the library";
  let inp = ev.input ?? ev.prompt ?? "";
  if (typeof inp === "string" && inp.trim().startsWith("{")) {
    try { inp = JSON.stringify(JSON.parse(inp), null, 1); } catch (_) {}
  }
  $("#bbPrompt").textContent = String(inp || "—").slice(0, 1200);
  const out = ev.output ?? ev.result ?? ev.destination ?? ev.status ?? "";
  const outText = typeof out === "string" ? out : JSON.stringify(out, null, 2);

  // F1: Expandable/collapsible output with copy button
  const toEl = $("#bbTo");
  toEl.dataset.full = outText;
  toEl.dataset.short = outText.length > 300 ? outText.slice(0, 300) + "…" : outText;
  toEl.textContent = toEl.dataset.short;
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
  j(".ph-item").forEach((el, i) => el.classList.toggle("active", i === state.bbIndex));
}
function toggleOutputExpand(el, btn) {
  if (el.classList.toggle("expanded")) {
    el.textContent = el.dataset.full;
    btn.textContent = "Collapse";
  } else {
    el.textContent = el.dataset.short;
    btn.textContent = "Expand";
  }
  // Copy on double-click when expanded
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
function renderPanelHistory() {
  const rack = $("#panelHistory");
  rack.innerHTML = "";
  state.bbEvents.forEach((ev, i) => {
    const el = document.createElement("div");
    el.className = "ph-item" + (i === state.bbIndex ? " active" : "");
    const c = SPINE_COLORS[(ev.caller || "?").length % SPINE_COLORS.length];
    el.innerHTML = `<i class="ph-book" style="background:${c}"></i><small>${esc((ev.ts || ev.time || "").slice(0, 16).replace("T", " "))}<br>${esc(ev.caller || "library")}</small>`;
    el.onclick = () => { state.bbIndex = i; renderBB(); };
    rack.appendChild(el);
  });
}
$("#bbPrev").onclick = () => { if (state.bbIndex < state.bbEvents.length - 1) { SceneFX.chalk(); state.bbIndex++; renderBB(); } };
$("#bbNext").onclick = () => { if (state.bbIndex > 0) { SceneFX.chalk(); state.bbIndex--; renderBB(); } };

/* ------------------------------- office ----------------------------------- */
$("#officeDoor").onclick = () => go("office");
$("#officeMail").onclick = () => {
  const drawer = $("#lettersDrawer");
  const opening = !drawer.classList.contains("on");
  drawer.classList.toggle("on");
  if (opening) SceneFX.click();
};
$("#lettersClose").onclick = () => $("#lettersDrawer").classList.remove("on");

async function loadLetters() {
  try {
    const d = await getJSON("/api/letters");
    const letters = d.letters || [];
    const badge = $("#mailBadge");
    badge.hidden = !(d.unread > 0);
    badge.textContent = d.unread || 0;
    const list = $("#lettersList");
    list.innerHTML = "";
    if (!letters.length) {
      list.innerHTML = `<div class="letter-item"><b>The mailbox is empty.</b><small>Write below and the Librarian will receive it.</small></div>`;
      return;
    }
    letters.forEach((lt) => {
      const el = document.createElement("div");
      el.className = "letter-item" + (lt.read ? "" : " unread");
      const subj = lt.subject || lt.title || lt.letter_type || "Letter";
      const who = lt.sender ? `from ${lt.sender}` : (lt.to ? `to ${lt.to}` : "");
      el.innerHTML = `<b>${esc(subj)}</b><small>${esc(who)} · ${esc((lt.created || lt.date || "").slice(0, 16).replace("T", " "))}</small><div class="letter-body" hidden></div>`;
      el.onclick = async () => {
        const body = el.querySelector(".letter-body");
        if (!body.hidden) { body.hidden = true; return; }
        body.hidden = false;
        el.classList.remove("unread");
        if (!body.dataset.loaded) {
          body.textContent = "Unfolding…";
          try {
            const full = await getJSON(`/api/letters/${lt.id || lt.letter_id}`);
            body.textContent = full.body ?? full.text ?? JSON.stringify(full, null, 1);
            body.dataset.loaded = "1";
            postJSON("/api/letters/read", { letter_id: lt.id || lt.letter_id }).catch(() => {});
          } catch (e) { body.textContent = `(could not unfold — ${e.message})`; }
        }
      };
      list.appendChild(el);
    });
  } catch (e) { console.warn("letters", e); }
}
$("#letterSend").onclick = async () => {
  const body = $("#letterText").value.trim();
  if (!body) return;
  try {
    await postJSON("/api/letters/send", { body, sender: "Operator", to: "Librarian" });
    $("#letterText").value = "";
    SceneFX.chime(); // the letter is sealed and sent
    loadLetters();
  } catch (e) { alert("Seal failed: " + e.message); }
};

/* ---------------------------- pulse ledger (A9) --------------------------- */
async function loadPulseLedger() {
  try {
    const hb = await getJSON("/api/heartbeat");
    // Current state badge
    const stateEl = $("#pulseState");
    const currentEl = $("#pulseCurrent");
    const lastBeatEl = $("#pulseLastBeat");
    const intervalEl = $("#pulseInterval");
    const countEl = $("#pulseCount");
    const memoryEl = $("#pulseMemory");
    const timelineEl = $("#pulseTimeline");
    const sparkEl = $("#pulseSpark");

    const state = hb.state || "idle";
    const stateLabels = { idle: "At the desk — ready", tending: "Tending the library", deep: "Deep work — do not disturb" };
    const stateColors = { idle: "#5fbf7f", tending: "#e9a13b", deep: "#6f9fe8" };
    stateEl.textContent = stateLabels[state] || state;
    stateEl.style.color = stateColors[state] || "var(--parchment)";
    currentEl.textContent = stateLabels[state] || state;
    currentEl.style.color = stateColors[state] || "inherit";

    const last = hb.last_beat;
    if (last) {
      const when = new Date(last.epoch * 1000);
      lastBeatEl.textContent = when.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
      intervalEl.textContent = `${Math.round(last.interval_s || 0)}s`;
    } else {
      lastBeatEl.textContent = "—";
      intervalEl.textContent = "—";
    }
    countEl.textContent = hb.beat_count ?? "—";
    memoryEl.textContent = (hb.memory_writes || []).length;

    // Transitions timeline (most recent first)
    timelineEl.innerHTML = "";
    const transitions = (hb.transitions || []).slice().reverse(); // oldest first for timeline
    if (transitions.length) {
      transitions.forEach((tr) => {
        const el = document.createElement("div");
        el.className = "pulse-event";
        const ts = new Date(tr.ts * 1000);
        const arrow = tr.to === "deep" ? "▼" : tr.to === "tending" ? "▲" : "●";
        const reason = tr.reason ? ` — ${tr.reason}` : "";
        el.innerHTML = `
          <span class="pulse-event-time">${ts.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}</span>
          <span class="pulse-event-arrow">${arrow}</span>
          <span class="pulse-event-to">${tr.to}</span>
          <span class="pulse-event-reason">${esc(reason)}</span>
        `;
        timelineEl.appendChild(el);
      });
    } else {
      timelineEl.innerHTML = `<div class="pulse-event"><span class="pulse-event-reason">No state turns recorded yet</span></div>`;
    }

    // Interval sparkline (last 8 beats from recent log)
    sparkEl.innerHTML = "";
    const recent = hb.recent || [];
    const beats = recent.slice(-8); // last 8 beats
    if (beats.length) {
      const intervals = beats.map((b) => b.interval_s || 0);
      const maxI = Math.max(...intervals, 1);
      beats.forEach((b) => {
        const bar = document.createElement("div");
        bar.className = `pulse-spark-bar ${b.state || "idle"}`;
        const h = Math.max(4, Math.round((b.interval_s / maxI) * 56));
        bar.style.height = `${h}px`;
        bar.title = `${b.state || "idle"} — ${Math.round(b.interval_s || 0)}s — ${b.reason || ""}`;
        sparkEl.appendChild(bar);
      });
    } else {
      sparkEl.innerHTML = `<div style="width:100%;display:flex;align-items:center;justify-content:center;height:100%;color:var(--parchment-dim);font-family:var(--fell);font-style:italic;">No beats recorded yet</div>`;
    }
  } catch (e) {
    console.warn("pulse ledger", e);
  }
}

/* ------------------------------ presence ---------------------------------- */
const PRESENCE = {
  idle:     { label: "At the desk — ready for a quick chat", color: "rgba(95,191,127,.55)" },
  managing: { label: "Tending the library — pausable, come chat soon", color: "rgba(233,161,59,.55)" },
  deep:     { label: "Deep work — it will take a while to step away", color: "rgba(111,159,232,.6)" },
};
async function pollPresence() {
  try {
    const st = await getJSON("/api/jarvis/status");
    // A3: the server now derives the lamp from real signals (heartbeat pulse,
    // panel activity, letters, jobs) and tells us *why*. Fall back to the old
    // client-side guess only if the snapshot is missing.
    const pv = st.presence;
    let p;
    if (pv && PRESENCE[pv.state]) {
      p = pv.state;
    } else {
      p = "idle";
      const busy = Boolean(st.running) || String(st.phase || "").match(/dispatch|research|execut|verif/i);
      const queued = Number(st.queue || st.jobs?.queued || 0) > 0;
      if (busy && (queued || String(st.phase || "").match(/deep/i))) p = "deep";
      else if (busy || queued) p = "managing";
      const hbState = (st.heartbeat || {}).state;
      if (hbState === "deep") p = "deep";
      else if (hbState === "tending" && p === "idle") p = "managing";
    }
    state.presence = p;
    const cfg = PRESENCE[p];
    ["libLamp", "officeLamp"].forEach((id) => {
      const el = $("#" + id);
      if (el) el.style.setProperty("--lamp-c", cfg.color);
    });
    // Why-lines: the server's reasons, strongest first.
    let whyLines = (pv && Array.isArray(pv.reasons) && pv.reasons.length)
      ? pv.reasons.slice(0, 4)
      : [];
    const hb = st.heartbeat || {};
    const last = hb.last_beat;
    if (!whyLines.length && last && last.reason) {
      whyLines = [`${last.reason} · next beat in ${Math.round(last.next_beat_in_s || 0)}s`];
    } else if (last && last.next_beat_in_s != null) {
      whyLines.push(`next beat in ${Math.round(last.next_beat_in_s)}s`);
    }
    const mwrites = (hb.memory_writes || []).length;
    const memLine = mwrites
      ? `Ledger: ${hb.beat_count || 0} beats, ${mwrites} pulse record(s) filed`
      : "";
    const tipParts = [`The Librarian's light — ${cfg.label}`];
    if (hb.state) tipParts.push(`Heartbeat: ${hb.state} (${Math.round(hb.interval_s || 0)}s pulse)`);
    whyLines.forEach((r) => tipParts.push("• " + r));
    if (memLine) tipParts.push(memLine);
    $("#libPresence").textContent = cfg.label;
    const bulb = j(".office-lamp .bulb");
    bulb.forEach((b) => {
      b.style.background = p === "idle" ? "#5fbf7f" : p === "managing" ? "#e9a13b" : "#6f9fe8";
      b.style.boxShadow = `0 0 12px ${cfg.color}`;
    });
    const libLamp = $("#libLamp");
    if (libLamp) libLamp.title = tipParts.join("\n");
    // Refresh pulse ledger when office is visible
    if ($("#office").classList.contains("on")) loadPulseLedger();
  } catch (_) {}
}
setInterval(pollPresence, 10000);

/* ------------------------------ chat drawer -------------------------------- */
function openChat(target) {
  SceneFX.click(); // a soft latch as the conversation opens
  state.chatTarget = target;
  const drawer = $("#chatDrawer");
  // Two separate threads: each character keeps their own conversation.
  $("#threadJarvis").hidden = target === "librarian";
  $("#threadLibrarian").hidden = target !== "librarian";
  if (target === "librarian") {
    $("#chatWho").textContent = "The Librarian";
    $("#chatSub").textContent = "in the office";
    $("#chatWork").hidden = true;
  } else {
    $("#chatWho").textContent = "Concierge";
    $("#chatSub").textContent = "concierge";
    $("#chatWork").hidden = false;
  }
  pollPresence();
  drawer.classList.add("on");
  const box = $("#chatMessages");
  box.scrollTop = box.scrollHeight;
  setTimeout(() => $("#chatInput").focus(), 350);
}
function closeChat() { $("#chatDrawer").classList.remove("on"); }
$("#chatClose").onclick = closeChat;
$("#jarvisFig").onclick = () => openChat("jarvis");
$("#jarvisDesk").onclick = () => openChat("jarvis");
$("#librarianFig").onclick = () => openChat("librarian");
$("#libLamp").onclick = () => openChat("librarian");

function addMsg(text, who, thread) {
  const el = document.createElement("div");
  el.className = "msg " + who;
  el.textContent = text;
  const box = $(thread === "librarian" ? "#threadLibrarian" : "#threadJarvis");
  box.appendChild(el);
  const scroller = $("#chatMessages");
  scroller.scrollTop = scroller.scrollHeight;
  return el;
}

/* sendJarvis — used by the drawer AND by voice.js (STT results) */
async function sendJarvis(text, work = false) {
  text = String(text || "").trim();
  if (!text) return;
  const target = state.chatTarget;
  addMsg(text, "user", target);
  const pending = addMsg("…", "assist", target);
  try {
    let r;
    if (target === "librarian") {
      // Her own thread: she answers directly, synchronously, in character.
      r = await postJSON("/api/jarvis", { input: text, who: "librarian" });
    } else if (state.mic && !state.muted) {
      r = await liveReply(text, work);
    } else {
      r = await postJSON("/api/jarvis", { input: text, work: work });
    }
    const answer = r.final_answer ?? r.answer ?? r.text ?? r.reply ?? JSON.stringify(r);
    const spoken = r.spoken ?? answer;
    pending.textContent = answer;
    SceneFX.chime(); // the answer has arrived
    if (!state.muted && target === "jarvis") say(spoken);
  } catch (e) {
    pending.textContent = "⚠ " + e.message;
  }
}
function libraryVoiceWork() {
  return state.chatTarget === "librarian" ? false : $("#chatWork").classList.contains("armed");
}
$("#chatSend").onclick = () => {
  const v = $("#chatInput").value;
  if (!v.trim()) return;
  $("#chatInput").value = "";
  sendJarvis(v, false);
};
$("#chatInput").addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); $("#chatSend").click(); }
});
$("#chatWork").onclick = () => {
  const v = $("#chatInput").value;
  if (!v.trim()) return;
  $("#chatInput").value = "";
  sendJarvis(v, true);
};

/* voice toggles: desk buttons mirror the drawer ones */
$("#chatMic").onclick = () => $("#listen").click();
$("#chatMute").onclick = () => $("#quiet").click();
new MutationObserver(() => {
  const p = $("#listen").getAttribute("aria-pressed") === "true";
  if (state.mic !== p) {
    state.mic = p;
    $("#chatMic").setAttribute("aria-pressed", String(p));
  }
  const m = $("#quiet").hasAttribute("hidden") || $("#quiet").classList.contains("muted");
  if (state.muted !== !m) {
    state.muted = !m;
    const label = $("#chatMuteLabel");
    if (label) label.textContent = state.muted ? "Muted" : "Sound on";
  }
}).observe(document.body, { attributes: true, subtree: true, attributeFilter: ["aria-pressed", "class", "hidden"] });

/* ------------------------------- stairs ------------------------------------ */
/* The room is one view now: no floor navigation. Guards kept for safety. */
if ($("#goUpper")) $("#goUpper").onclick = () => go("upper");
if ($("#goGround")) $("#goGround").onclick = () => go("ground");

/* ------------------------------- health ------------------------------------ */
async function loadHealth() {
  try {
    const h = await getJSON("/api/health");
    $("#groundHealth").textContent = `${h.panels} panels · ${h.entries} entries`;
  } catch (_) {}
}

/* --------------------------- scene sound toggle ---------------------------- */
/* M6 parity for the flat scene: same master switch, same localStorage key as
   the 3D hall, so muting in one view mutes the other. */
(function initSceneSound() {
  const btn = $("#sceneSoundToggle");
  if (!btn) return;
  const paint = () => {
    btn.setAttribute("aria-pressed", String(SceneFX.enabled));
    btn.textContent = SceneFX.enabled ? "Sounds" : "Muted";
  };
  paint();
  btn.onclick = () => {
    SceneFX.enabled = !SceneFX.enabled;
    try { localStorage.setItem("library.sceneSounds", SceneFX.enabled ? "1" : "0"); } catch {}
    if (SceneFX.enabled) { SceneFX.ensure(); SceneFX.chime(); } // confirm unmute
    paint();
  };
})();

/* -------------------------------- boot -------------------------------------- */
loadShelves();
loadPanels(); /* every panel door stands in the one room — no second-floor trip */
loadHealth();
pollPresence();