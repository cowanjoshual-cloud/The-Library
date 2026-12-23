/* ======================= THE LIBRARY · HALL.JS =======================
   Light front desk for the static-picture GUI. Same /api as the rest of
   the desk (gui.py / library_runtime/api.py) — no WebGL, no build step,
   one canvas dust layer that pauses when hidden.
   =================================================================== */

"use strict";

/* ---------------------------------------------------------------- dom */
const $ = (s) => document.querySelector(s);
const $$ = (s) => Array.from(document.querySelectorAll(s));
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({
  "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
}[c]));

const reduced = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

/* ---------------------------------------------------------------- api */
async function api(path, { method = "GET", body, headers = {} } = {}) {
  const opts = { method, headers: { "Content-Type": "application/json", ...headers } };
  if (body !== undefined) opts.body = JSON.stringify(body);
  const res = await fetch(path, opts);
  let data;
  try { data = await res.json(); } catch { data = null; }
  if (!res.ok) throw new Error(data && data.error ? data.error : `${path} → ${res.status}`);
  return data;
}
function toast(msg, { kind = "" } = {}) {
  const t = $("#toast");
  t.textContent = msg;
  t.className = kind ? kind : "";
  t.classList.add("show");
  clearTimeout(toast._timer);
  toast._timer = setTimeout(() => t.classList.remove("show"), 3000);
}

/* ---------------------------------------------------------------- views */
const VIEWS = $$(".view");
function showView(id) {
  VIEWS.forEach(v => {
    v.classList.toggle("current", v.id === id);
    if (v.id !== id) v.classList.remove("exit");
  });
  if (id === "viewHall") renderHallShelf();
  if (id === "viewReading") renderReadingShelf();
  if (id === "viewMailbox") loadMailbox();
  if (id === "viewPanels") loadPanels();
  if (id === "viewFolio") Magic.spark(window.innerWidth / 2, window.innerHeight / 2, 14);
  if (id === "viewSetup") loadSetup();
  window.scrollTo(0, 0);
}
function bindNav() {
  $$("[data-view]").forEach(b => b.addEventListener("click", () => showView(b.dataset.view)));
  $$("[data-back]").forEach(b => b.addEventListener("click", () => showView("viewHall")));
  // masthead shortcuts
  $("#openDeskBtn").onclick = () => showView("viewChat");
  $("#openLibrarianBtn").onclick = () => showView("viewLibrarian");
  $("#openMailboxBtn").onclick = () => showView("viewMailbox");
  $("#openPanelRoomsBtn").onclick = () => showView("viewPanels");
  $("#openSetupBtn").onclick = () => showView("viewSetup");
  $("#chatClose").onclick = () => showView("viewHall");
  $("#jumpToJarvisFromLib").onclick = () => showView("viewChat");
  $("#librarianClose").onclick = () => showView("viewHall");
  $("#readingBack").onclick = () => showView("viewHall");
  $("#folioClose").onclick = () => showView("viewReading");
  $("#mailboxClose").onclick = () => showView("viewHall");
  $("#panelsClose").onclick = () => showView("viewHall");
  $("#setupClose").onclick = () => showView("viewHall");
}

/* ---------------------------------------------------------------- health */
async function pollHealth() {
  try {
    const h = await api("/api/health");
    $("#groundHealth").textContent = `House awake — ${h.panels ?? 0} panels, ${h.entries ?? 0} folios`;
  } catch {
    $("#groundHealth").textContent = "The house is asleep";
  }
}
let healthTimer;
function startHealth() {
  pollHealth();
  healthTimer = setInterval(pollHealth, 15000);
}

/* ---------------------------------------------------------------- magic canvas (dust + sparkles) */
const Magic = (() => {
  const canvas = $("#magic");
  const ctx = canvas.getContext("2d");
  let w, h, raf, running = false;
  const dust = [];
  const sparks = [];

  function resize() {
    const dpr = 1; // laptop-light: no retina cost
    w = canvas.width = window.innerWidth * dpr;
    h = canvas.height = window.innerHeight * dpr;
    ctx.scale(dpr, dpr);
  }
  function seedDust() {
    dust.length = 0;
    for (let i = 0; i < (reduced ? 0 : 16); i++) {
      dust.push({
        x: Math.random() * w, y: Math.random() * h,
        vx: (Math.random() - 0.5) * 0.18, vy: (Math.random() - 0.5) * 0.18,
        r: 0.5 + Math.random() * 1.2,
        a: 0.15 + Math.random() * 0.25,
        phase: Math.random() * 6.28
      });
    }
  }
  function burst(x, y, count = 10) {
    if (reduced) return;
    for (let i = 0; i < count; i++) {
      const ang = Math.random() * 6.28;
      const sp = 0.6 + Math.random() * 1.4;
      sparks.push({
        x, y,
        vx: Math.cos(ang) * sp, vy: Math.sin(ang) * sp,
        life: 0.55 + Math.random() * 0.45,
        age: 0,
        col: Math.random() > 0.5 ? "var(--brass)" : "var(--ember)"
      });
    }
  }
  function loop() {
    ctx.clearRect(0, 0, w, h);
    // dust motes — slow drift, gentle pulse
    for (const d of dust) {
      d.x += d.vx; d.y += d.vy;
      d.phase += 0.02;
      d.a = 0.15 + Math.sin(d.phase) * 0.12;
      if (d.x < 0) d.x = w; if (d.x > w) d.x = 0;
      if (d.y < 0) d.y = h; if (d.y > h) d.y = 0;
      ctx.fillStyle = `rgba(201,162,77,${d.a})`;
      ctx.beginPath(); ctx.arc(d.x, d.y, d.r, 0, 6.28); ctx.fill();
    }
    // spark bursts — quick magical pop
    for (let i = sparks.length - 1; i >= 0; i--) {
      const s = sparks[i];
      s.age += 0.045;
      if (s.age >= s.life) { sparks.splice(i, 1); continue; }
      s.x += s.vx; s.y += s.vy; s.vy += 0.05; // gentle gravity
      const t = 1 - s.age / s.life;
      ctx.fillStyle = `rgba(201,162,77,${t * 0.9})`;
      ctx.beginPath(); ctx.arc(s.x, s.y, t * 2.2, 0, 6.28); ctx.fill();
    }
    raf = requestAnimationFrame(loop);
  }
  function start() {
    if (running || reduced) return;
    resize(); seedDust(); running = true; loop();
  }
  function stop() { running = false; cancelAnimationFrame(raf); }
  window.addEventListener("resize", resize);
  document.addEventListener("visibilitychange", () => {
    document.hidden ? stop() : start();
  });
  return { start, stop, spark: burst };
})();

/* ---------------------------------------------------------------- helpers */
function fmtDate(ts) {
  if (!ts) return "—";
  try { return new Date(ts).toLocaleString(undefined, { day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" }); } catch { return String(ts); }
}
function normMsg(m) {
  const who = m.who || m.role || m.sender || "Library";
  const text = m.text ?? m.content ?? m.final_answer ?? m.message ?? "";
  return { who, text, model: m.model, time: m.time };
}
function renderMessage(el, who, text, model) {
  const div = document.createElement("div");
  div.className = "msg";
  const isUser = /^(you|user|me|operator)$/i.test(String(who));
  div.classList.add(isUser ? "user" : "assist");
  const bubble = document.createElement("div");
  bubble.className = "bubble";
  bubble.textContent = text;
  const w = document.createElement("div");
  w.className = "who";
  w.textContent = isUser ? "You" : who;
  div.append(w, bubble);
  if (model) {
    const meta = document.createElement("div");
    meta.className = "meta";
    meta.textContent = model;
    div.append(meta);
  }
  el.appendChild(div);
  el.scrollTop = el.scrollHeight;
}

/* ---------------------------------------------------------------- chat (jarvis) */
let chatModel = "";
async function loadChatModel() {
  try {
    const m = await api("/api/chat/model");
    chatModel = m.model || "";
    $("#chatModel").textContent = `model: ${chatModel || "—"}`;
    fillModelSelect($("#runModel"), chatModel);
  } catch { $("#chatModel").textContent = "model: —"; }
}
async function fillModelSelect(sel, current) {
  try {
    const list = await api("/api/models");
    sel.replaceChildren();
    const opt = document.createElement("option"); opt.value = ""; opt.textContent = "— panel default —"; sel.appendChild(opt);
    list.forEach(m => {
      const o = document.createElement("option"); o.value = m; o.textContent = m;
      if (m === current) o.selected = true;
      sel.appendChild(o);
    });
  } catch {}
}
async function loadJarvis() {
  try {
    const d = await api("/api/jarvis/chat");
    const hist = Array.isArray(d.history) ? d.history : [];
    $("#chatMessages").replaceChildren();
    hist.forEach(m => { const n = normMsg(m); renderMessage($("#chatMessages"), n.who, n.text, n.model); });
    if (d.router) $("#chatPlace").textContent = `Router: ${d.router}`;
  } catch (e) {
    $("#chatMessages").replaceChildren();
    renderMessage($("#chatMessages"), "Library", `Couldn't reach the desk: ${e.message}`);
  }
}
async function sendJarvis(text) {
  try {
    const d = await api("/api/jarvis/chat", { method: "POST", body: { input: text, model: chatModel || undefined } });
    if (d.error) throw new Error(d.error);
    if (Array.isArray(d.history)) {
      $("#chatMessages").replaceChildren();
      d.history.slice(-6).forEach(m => { const n = normMsg(m); renderMessage($("#chatMessages"), n.who, n.text, n.model); });
    } else {
      renderMessage($("#chatMessages"), "Concierge", d.final_answer || String(d), d.model);
    }
    chatModel = d.model || chatModel;
    $("#chatModel").textContent = `model: ${chatModel || "—"}`;
  } catch (e) {
    renderMessage($("#chatMessages"), "Library", `That didn't reach the desk: ${e.message}`);
    toast(e.message, { kind: "err" });
  }
}

/* ---------------------------------------------------------------- librarian */
async function loadLibrarian() {
  try {
    const d = await api("/api/librarian/chat");
    $("#libModel").textContent = `model: ${d.model || "—"}`;
    const hist = Array.isArray(d.history) ? d.history : [];
    $("#librarianMessages").replaceChildren();
    hist.forEach(m => { const n = normMsg(m); renderMessage($("#librarianMessages"), n.who, n.text, n.model); });
    loadVerifications();
  } catch (e) {
    renderMessage($("#librarianMessages"), "Library", `The workroom is dark: ${e.message}`);
  }
}
async function sendLibrarian(text) {
  try {
    const d = await api("/api/librarian/chat", { method: "POST", body: { input: text } });
    if (d.error) throw new Error(d.error);
    renderMessage($("#librarianMessages"), "The Librarian", d.final_answer || String(d), d.model);
    loadVerifications();
  } catch (e) {
    renderMessage($("#librarianMessages"), "Library", `It couldn't take it: ${e.message}`);
    toast(e.message, { kind: "err" });
  }
}
async function loadVerifications() {
  try {
    const d = await api("/api/verification");
    const items = Array.isArray(d.items) ? d.items : [];
    $("#verifyCount").textContent = `${items.length} pending`;
    const list = $("#verifyList");
    list.replaceChildren();
    items.forEach(v => {
      const card = document.createElement("div");
      card.className = "verify-item";
      const meta = document.createElement("span");
      meta.className = "v-meta";
      meta.textContent = v.id.slice(0, 12);
      const task = document.createElement("div");
      task.textContent = v.task || v.description || String(v);
      card.append(meta, task);
      if (!v.verdict) {
        const actions = document.createElement("div");
        actions.className = "verify-actions";
        const yes = document.createElement("button");
        yes.className = "btn emerald"; yes.textContent = "Accept";
        yes.onclick = () => decideVerification(v.id, "accepted", card);
        const no = document.createElement("button");
        no.className = "btn danger"; no.textContent = "Reject";
        no.onclick = () => decideVerification(v.id, "rejected", card);
        actions.append(yes, no);
        card.append(actions);
      } else {
        const done = document.createElement("div");
        done.className = "v-meta";
        done.textContent = `decided: ${v.verdict}`;
        card.append(done);
      }
      list.appendChild(card);
    });
  } catch { /* verification endpoint may not exist in older builds */ }
}
async function decideVerification(vid, verdict, card) {
  const rationale = prompt(`Why ${verdict} this?`);
  if (rationale === null) return;
  try {
    await api(`/api/verification/${vid}/decide`, { method: "POST", body: { verdict, rationale } });
    card.querySelectorAll("button").forEach(b => b.disabled = true);
    const done = document.createElement("div");
    done.className = "v-meta";
    done.textContent = `decided: ${verdict}`;
    card.append(done);
    toast(`Verdict recorded: ${verdict}`);
    loadVerifications();
  } catch (e) { toast(e.message, { kind: "err" }); }
}

/* ---------------------------------------------------------------- shelf / folios */
let entriesCache = [];
async function loadEntries() {
  try { entriesCache = await api("/api/entries"); } catch { entriesCache = []; }
  return entriesCache;
}
function renderHallShelf() {
  const list = $("#hallShelf");
  list.replaceChildren();
  const recent = entriesCache.slice(0, 8);
  if (!recent.length) {
    list.innerHTML = `<div class="folio-card"><div class="folio-body"><span class="folio-line">The shelf is empty. Write something to the desk and a folio appears here.</span></div></div>`;
    return;
  }
  recent.forEach(name => {
    const card = document.createElement("a");
    card.className = "folio-card";
    card.href = "#";
    card.onclick = (e) => { e.preventDefault(); openFolio(name); };
    card.innerHTML = `<div class="folio-seal">SEAL</div><div class="folio-body"><span class="folio-name">${esc(name)}</span><span class="folio-line">Opened volume · tap to read</span></div>`;
    list.appendChild(card);
  });
}
async function renderReadingShelf() {
  const list = $("#readingList");
  list.replaceChildren();
  await loadEntries();
  const input = $("#shelfFilter");
  const filter = () => {
    const q = input.value.toLowerCase();
    list.replaceChildren();
    const shown = entriesCache.filter(n => n.toLowerCase().includes(q));
    if (!shown.length) { list.textContent = "No folios match."; return; }
    shown.forEach(name => {
      const card = document.createElement("a");
      card.className = "entry-card";
      card.href = "#";
      card.textContent = name;
      card.onclick = (e) => { e.preventDefault(); openFolio(name); };
      list.appendChild(card);
    });
  };
  input.addEventListener("input", filter);
  filter();
}
async function openFolio(name) {
  $("#folioTitle").textContent = name;
  $("#folioBody").textContent = "Unsealing…";
  try {
    const d = await api(`/api/entry/${encodeURIComponent(name)}`);
    const body = d.content != null ? String(d.content) : String(d);
    $("#folioDisplayTitle").textContent = d.id || name;
    $("#folioMeta").textContent = `Folio ${esc(d.id || name)} &middot; ${body.length} characters`;
    $("#folioBody").innerHTML = body.split("\n\n").map(p => `<p>${esc(p)}</p>`).join("");
    Magic.spark(window.innerWidth / 2, window.innerHeight / 2, 12);
    showView("viewFolio");
  } catch (e) {
    $("#folioBody").textContent = `The folio won't open: ${e.message}`;
    showView("viewFolio");
  }
}

/* ---------------------------------------------------------------- mailbox */
async function loadMailbox() {
  const list = $("#mailList");
  list.replaceChildren();
  try {
    const letters = await api("/api/letters");
    const arr = Array.isArray(letters) ? letters : (letters && letters.letters ? letters.letters : []);
    // badge
    const badge = $("#mailBadge");
    badge.hidden = !arr.length;
    if (arr.length) badge.textContent = arr.length > 99 ? "99+" : String(arr.length);
    if (!arr.length) { list.textContent = "The mailbox is empty. The Librarian's morning letter arrives at dawn."; return; }
    arr.forEach(l => {
      const card = document.createElement("a");
      card.className = "letter-card";
      card.href = "#";
      card.innerHTML = `<span class="from">${esc(l.from || l.sender || "—")}</span><div class="subj">${esc(l.subject || "(no subject)")}</div><div class="when">${fmtDate(l.date || l.sent || l.received)}</div>`;
      card.onclick = async (e) => {
        e.preventDefault();
        try {
          const letter = await api("/api/letters/read", { method: "POST", body: { letter_id: l.id } });
          openLetter(letter);
        } catch (e) { toast(e.message, { kind: "err" }); }
      };
      list.appendChild(card);
    });
  } catch (e) {
    list.textContent = `The mailbox won't open: ${e.message}`;
  }
}
function openLetter(l) {
  const reader = $("#mailReader");
  $("#mailSubject").textContent = l.subject || "(no subject)";
  $("#mailMeta").textContent = `From ${esc(l.from || l.sender || "—")} &middot; ${fmtDate(l.date || l.sent)} &middot; thread ${l.thread_id || "—"}`;
  $("#mailBody").textContent = l.body || String(l);
  const form = $("#mailReplyForm");
  form.hidden = false;
  form.onsubmit = async (e) => {
    e.preventDefault();
    const body = $("#mailReplyText").value.trim();
    if (!body) return;
    const status = $("#mailReplyStatus");
    status.textContent = "Sealing…";
    try {
      await api("/api/letters/send", {
        method: "POST",
        body: { body, to: l.from || l.sender || "Librarian", subject: `Re: ${l.subject || ""}`, thread_id: l.thread_id, reply_to: l.id }
      });
      status.textContent = "Sealed and filed.";
      $("#mailReplyText").value = "";
      toast("Reply sealed.");
      loadMailbox();
    } catch (err) {
      status.textContent = err.message;
      toast(err.message, { kind: "err" });
    }
  };
  $("#mailReplyCancel").onclick = () => { form.hidden = true; };
  reader.hidden = false;
  showView("mailbox");
}

/* ---------------------------------------------------------------- panels */
async function loadPanels() {
  const list = $("#panelList");
  list.replaceChildren();
  try {
    const panels = await api("/api/panels");
    const arr = Array.isArray(panels) ? panels : [];
    if (!arr.length) { list.textContent = "No panel rooms found."; return; }
    arr.forEach(p => {
      const card = document.createElement("div");
      card.className = "panel-card";
      const caps = Array.isArray(p.capabilities) ? p.capabilities.join(", ") : "";
      card.innerHTML = `<div class="panel-head"><span class="panel-name">${esc(p.name || p.id)}</span><span class="panel-caps">${esc(caps)}</span></div><p class="panel-desc">${esc(p.description || "")}</p><button class="brass" style="margin-top:8px">Open room</button>`;
      card.querySelector("button").onclick = () => openRunDialog(p);
      list.appendChild(card);
    });
  } catch (e) {
    list.textContent = `The panel hall won't open: ${e.message}`;
  }
  $("#panelBlackboard").className = "blackboard empty";
  $("#panelBlackboard").textContent = "No panel run yet. Open a room to tend it.";
}
const runDialog = $("#runDialog");
let runPid = "";
function openRunDialog(p) {
  runPid = p.id;
  $("#runTitle").textContent = `Open room — ${p.name || p.id}`;
  $("#runInput").value = "";
  $("#runMsg").textContent = "";
  runDialog.classList.remove("hidden");
  $("#runInput").focus();
}
$("#runCancel").onclick = () => runDialog.classList.add("hidden");
$("#runGo").onclick = async () => {
  const input = $("#runInput").value.trim();
  if (!input) { $("#runMsg").textContent = "The room needs a task."; return; }
  const model = $("#runModel").value || undefined;
  $("#runGo").disabled = true;
  $("#runMsg").textContent = "The panel is at work…";
  try {
    const res = await api(`/api/panel/${encodeURIComponent(runPid)}/run`, {
      method: "POST",
      body: { input, model }
    });
    const bb = $("#panelBlackboard");
    bb.className = "blackboard";
    bb.textContent = `FROM ${runPid}\nPROMPT ${esc(input)}\nTO Library\nAT ${new Date().toLocaleTimeString()}\n\n${JSON.stringify(res, null, 2)}`;
    magic.spark(window.innerWidth * 0.72, window.innerHeight * 0.28, 16);
    toast("Panel room reports.");
    runDialog.classList.add("hidden");
  } catch (e) {
    $("#runMsg").textContent = e.message;
    toast(e.message, { kind: "err" });
  } finally {
    $("#runGo").disabled = false;
  }
};
window.addEventListener("click", (e) => {
  if (e.target === runDialog) runDialog.classList.add("hidden");
});

/* ---------------------------------------------------------------- setup */
async function loadSetup() {
  try {
    const st = await api("/api/setup/status");
    const s = $("#setupStatus");
    s.innerHTML = `<span class="${st.ok ? "setup-ok" : "setup-warn"}">${st.ok ? "●" : "○"}</span> ${st.message || JSON.stringify(st)}`;
  } catch (e) {
    $("#setupStatus").textContent = `Setup not reachable: ${e.message}`;
  }
  const block = $("#setupModelBlock");
  block.innerHTML = "";
  try {
    const list = await api("/api/models");
    block.innerHTML = `<div style="font-family:var(--plate);font-size:.78rem;letter-spacing:.1em;text-transform:uppercase;margin-bottom:6px">Available models</div>` + list.map(m => `<div style="padding:3px 0;font-family:var(--mono);font-size:.82rem">${esc(m)}</div>`).join("");
  } catch {}
}
async function setupDiscover() {
  try {
    await api("/api/setup/discover", { method: "POST" });
    toast("Discovery complete.");
    loadSetup();
  } catch (e) { toast(e.message, { kind: "err" }); }
}

/* ---------------------------------------------------------------- sound toggle (honour only) */
(function soundPrefs() {
  const btn = $("#soundToggle");
  try {
    const on = localStorage.getItem("library.sceneSounds") !== "0";
    btn.setAttribute("aria-pressed", String(on));
  } catch {}
  btn.onclick = () => {
    try {
      const pressed = btn.getAttribute("aria-pressed") === "true";
      localStorage.setItem("library.sceneSounds", pressed ? "0" : "1");
      btn.setAttribute("aria-pressed", String(!pressed));
      toast(pressed ? "Sounds off" : "Sounds on");
    } catch {}
  };
})();

/* ---------------------------------------------------------------- wires */
document.addEventListener("DOMContentLoaded", async () => {
  bindNav();
  startHealth();
  Magic.start();
  await loadChatModel();
  await loadJarvis();
  await loadEntries();
  await loadSetup();

  // jarvis composer
  $("#chatForm").onsubmit = async (e) => {
    e.preventDefault();
    const input = $("#chatInput");
    const text = input.value.trim();
    if (!text) return;
    renderMessage($("#chatMessages"), "You", text);
    input.value = "";
    await sendJarvis(text);
  };

  // librarian composer
  $("#librarianForm").onsubmit = async (e) => {
    e.preventDefault();
    const input = $("#librarianInput");
    const text = input.value.trim();
    if (!text) return;
    renderMessage($("#librarianMessages"), "You", text);
    input.value = "";
    await sendLibrarian(text);
  };

  // setup discover
  $("#setupDiscover").onclick = setupDiscover;
  $("#setupRefresh").onclick = loadSetup;

  // shelf search on hall opens shelf entries live
  $("#shelfSearchBtn").onclick = () => { renderReadingShelf(); showView("reading"); };
});

// unload: stop the dust loop
window.addEventListener("pagehide", () => Magic.stop());

// Direct link: http://host:8765/#librarian opens the Librarian workroom.
if (location.hash === "#librarian") showView("viewLibrarian");

// Enter sends, Shift+Enter makes a new line (Operator, 2026-12-21: the composer
// only fired on the Send button, so Enter typed newlines forever).
for (const [formSel, inputSel] of [["#chatForm", "#chatInput"], ["#librarianForm", "#librarianInput"]]) {
  const inp = document.querySelector(inputSel);
  if (!inp) continue;
  inp.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      document.querySelector(formSel).requestSubmit();
    }
  });
}
