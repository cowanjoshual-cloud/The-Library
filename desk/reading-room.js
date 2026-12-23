// desk/reading-room.js — Direct-to-work Reading Room with Multi-Stream SSE, Librarian Traces & Grounded Council
const $ = (id) => document.getElementById(id);

const CHAMBERS = {
  chat: {
    image: "/src/assets/images/desk_concierge_entity_1798043513974.jpg",
    alt: "Synthetic Concierge entity at the front desk",
    label: "Message Concierge",
    placeholder: "Message Concierge…",
    send: "Send",
  },
  work: {
    image: "/src/assets/images/desk_librarian_entity_1798043516894.jpg",
    alt: "Synthetic Librarian entity at the workroom desk",
    label: "Message The Librarian",
    placeholder: "Message The Librarian…",
    send: "Send",
  },
  council: {
    image: "/src/assets/images/council_camelot_entity_1798043517097.jpg",
    alt: "Concierge, The Librarian, The Archivist, and The Sentinel at the Round Table",
    label: "Message the Council",
    placeholder: "Ask the Council…",
    send: "Convene",
  },
};

const QUICK_CMD_RE = /^(model status|panel models|list models|model assignments|pause autonomy|resume autonomy|pause idle work|resume idle work)[?.!]*$/i;
const WORK_HANDOFF_RE = /^(work\s*:|ask the librarian|tell the librarian|hand this to the librarian)/i;

let mode = "chat";
let sending = false;
let connected = false;
let polling = false;
let jobs = [];
let chosenJob = null;
let renderedJournal = "";

let mailTab = "inbox";
let allLetters = [];
let chosenLetter = null;
let renderedMailbox = "";

let jarvisHistory = [];
let librarianHistory = [];
let councilHistory = [];
let latestSavedSession = null;
let currentLibrarianModel = "gemini-4-hydrogen";
let currentRouterSnap = null;

let activeSessionId = null;
let activeFetchController = null;

function libraryVoiceWork() {
  return mode === "work";
}

function setStatusDot(state, text) {
  const dot = $("statusDot");
  if (dot) dot.dataset.state = state;
  if ($("roomStatus") && text) $("roomStatus").textContent = text;
}

function showLiveBar(text, showContinue = false) {
  const bar = $("liveBar");
  const txt = $("liveText");
  const ckpt = $("checkpointActions");
  if (!bar || !txt) return;
  bar.hidden = false;
  txt.textContent = text;
  if (ckpt) ckpt.hidden = !showContinue;
}

function hideLiveBar() {
  const bar = $("liveBar");
  const ckpt = $("checkpointActions");
  if (bar) bar.hidden = true;
  if (ckpt) ckpt.hidden = true;
}

function updateModeMeta() {
  const meta = $("deskModelMeta");
  const sel = $("rrLibrarianModel");
  const seats = $("councilSeats");
  if (seats) seats.hidden = mode !== "council";

  if (mode === "council") {
    if (meta) meta.hidden = true;
    if (sel) sel.hidden = true;
  } else if (mode === "work") {
    if (meta) meta.hidden = true;
    if (sel) sel.hidden = false;
  } else {
    const active = currentRouterSnap?.recentDecisions?.[0]?.model || "gemini-4-hydrogen";
    const slot = currentRouterSnap?.models?.find((m) => m.id === active);
    if (meta) {
      meta.hidden = false;
      meta.textContent = slot ? `${active} · ${slot.remainingDaily}/${slot.rpdLimit}` : active;
    }
    if (sel) sel.hidden = true;
  }
}

function setMode(next, focus = false) {
  if (!(next in CHAMBERS)) return;
  mode = next;
  const copy = CHAMBERS[mode];

  const stage = $("chamberStage");
  if (stage) stage.dataset.stage = mode;

  document.querySelectorAll("[data-mode]").forEach((btn) => {
    btn.setAttribute("aria-selected", String(btn.dataset.mode === mode));
  });

  const img = $("chamberImage");
  if (img) {
    img.src = copy.image;
    img.alt = copy.alt;
  }
  if ($("inputLabel")) $("inputLabel").textContent = copy.label;
  if ($("inp")) $("inp").placeholder = copy.placeholder;
  if (!sending && $("sendLabel")) $("sendLabel").textContent = copy.send;

  updateModeMeta();
  renderActiveTranscript();
  if (focus && $("inp")) $("inp").focus();
}

function renderActiveTranscript() {
  const list = $("messages");
  if (!list) return;
  list.replaceChildren();
  const hist = mode === "council" ? councilHistory : mode === "work" ? librarianHistory : jarvisHistory;
  for (const m of hist) {
    if (mode === "council") {
      if (m.role === "pass") {
        appendCouncilPass(m);
      } else {
        appendMessage(
          m.text,
          m.role === "user" ? "You" : m.sender || "Council",
          m.role === "user" ? "user" : "assist",
          m.toolActions || null,
          m.model || null,
          m.round || null,
          m.trace || null,
          m.status || null
        );
      }
    } else {
      appendMessage(
        m.text,
        m.role === "user" ? "You" : m.sender || (mode === "work" ? "The Librarian" : "Concierge"),
        m.role === "user" ? "user" : "assist",
        m.toolActions || null,
        m.model || null,
        null,
        m.trace || null,
        m.status || null
      );
    }
  }
  // Resume latest saved multi-stream session if current persona log is empty
  if (!hist.length && latestSavedSession && mode !== "council") {
    const matchPersona = mode === "work" ? "librarian" : "concierge";
    if (latestSavedSession.persona === matchPersona && latestSavedSession.userQuery) {
      appendMessage(latestSavedSession.userQuery, "You", "user");
      appendMessage(
        latestSavedSession.finalAnswer || "(stopped before synthesis)",
        mode === "work" ? "The Librarian" : "Concierge",
        "assist",
        null,
        latestSavedSession.model || null,
        null,
        {
          wavesRun: latestSavedSession.wavesRun,
          streamsCount: Array.isArray(latestSavedSession.streams) ? latestSavedSession.streams.length : 0,
          totalHops: latestSavedSession.totalHops,
          totalRefinedClaims: latestSavedSession.totalRefinedClaims,
          streams: latestSavedSession.streams || [],
        }
      );
    }
  }
  list.scrollTop = list.scrollHeight;
}

function appendCouncilPass(entry) {
  const list = $("messages");
  if (!list) return;
  const follow = list.scrollHeight - list.scrollTop - list.clientHeight < 100;
  const el = document.createElement("div");
  el.className = "council-pass";
  const prefix = entry.round ? `R${entry.round} · ` : "";
  el.textContent = `${prefix}${entry.sender} passed${entry.reason ? " — " + entry.reason : ""}`;
  list.appendChild(el);
  if (follow) list.scrollTop = list.scrollHeight;
}

function appendMessage(text, who, role, toolActions = null, model = null, round = null, trace = null, status = null) {
  if (typeof text !== "string" || !text.trim()) return;
  const list = $("messages");
  if (!list) return;
  const follow = role === "user" || list.scrollHeight - list.scrollTop - list.clientHeight < 100;

  const message = document.createElement("div");
  message.className = "bubble";
  message.dataset.role = role;
  if (round) message.dataset.round = String(round);
  if (status) message.dataset.status = status;

  const label = document.createElement("span");
  label.className = "byline";
  const parts = [who];
  if (round && role === "assist" && status !== "synthesis") parts.push(`R${round}`);
  if (model) parts.push(model);
  label.textContent = parts.join(" · ");

  const content = document.createElement("p");
  content.textContent = text;
  message.append(label, content);

  const steps = Array.isArray(trace?.steps) ? trace.steps : [];
  const streams = Array.isArray(trace?.streams) ? trace.streams : [];
  const totalHops = Number(trace?.totalHops ?? steps.length) || 0;
  const wavesRun = Number(trace?.wavesRun || 0);
  const claims = Number(trace?.totalRefinedClaims || 0);
  const hasRichTrace = totalHops > 0 || streams.length > 0;

  if (hasRichTrace) {
    const details = document.createElement("details");
    details.className = "trace-details";
    const summary = document.createElement("summary");
    const bits = [];
    if (wavesRun > 0) bits.push(`${wavesRun} wave${wavesRun === 1 ? "" : "s"}`);
    if (streams.length > 0) bits.push(`${streams.length} stream${streams.length === 1 ? "" : "s"}`);
    bits.push(`${totalHops} hop${totalHops === 1 ? "" : "s"}`);
    if (claims > 0) bits.push(`${claims} claim${claims === 1 ? "" : "s"}`);
    summary.textContent = bits.join(" · ");
    details.appendChild(summary);

    const tList = document.createElement("div");
    tList.className = "trace-list";
    if (steps.length) {
      steps.forEach((s) => {
        const row = document.createElement("div");
        row.textContent = `#${s.stepIndex || 1} [${s.panel || "room"}] ${s.action || ""}${s.outputSnippet ? " — " + String(s.outputSnippet).slice(0, 90) : ""}`;
        tList.appendChild(row);
      });
    } else {
      streams.forEach((s) => {
        const row = document.createElement("div");
        row.textContent = `W${s.wave || 1} [${s.label || "stream"}] ${s.stepsCount || 0} hops — ${String(s.objective || "").slice(0, 80)}`;
        tList.appendChild(row);
      });
    }
    details.appendChild(tList);
    message.appendChild(details);
  } else if (Array.isArray(toolActions) && toolActions.length) {
    const tBox = document.createElement("div");
    tBox.className = "bubble-tools";
    toolActions.forEach((a) => {
      const row = document.createElement("div");
      row.textContent = `[${a.panel}] ${a.summary}${a.pendingVerificationId ? " · pending" : ""}`;
      tBox.appendChild(row);
    });
    message.appendChild(tBox);
  }

  list.appendChild(message);
  if (follow) list.scrollTop = list.scrollHeight;
}

async function stopActiveRun() {
  if (!sending) return;
  showLiveBar("Stopping…", false);
  if (activeSessionId) {
    try {
      await fetch(`/api/memory/multistream/sessions/${encodeURIComponent(activeSessionId)}/stop`, {
        method: "POST",
      });
    } catch (_) {}
  } else if (activeFetchController) {
    activeFetchController.abort();
  }
}

async function continueActiveRun() {
  if (!activeSessionId) return;
  showLiveBar("Continuing…", false);
  try {
    await fetch(`/api/memory/multistream/sessions/${encodeURIComponent(activeSessionId)}/continue`, {
      method: "POST",
    });
  } catch (_) {
    showLiveBar("Continue failed", false);
  }
}

async function loadSeparatedHistories() {
  try {
    const [jRes, lRes, mRes, cRes, sRes] = await Promise.all([
      fetch("/api/concierge/chat").then((r) => (r.ok ? r.json() : null)),
      fetch("/api/librarian/chat").then((r) => (r.ok ? r.json() : null)),
      fetch("/api/models").then((r) => (r.ok ? r.json() : [])),
      fetch("/api/council").then((r) => (r.ok ? r.json() : null)),
      fetch("/api/memory/multistream/sessions?limit=1").then((r) => (r.ok ? r.json() : null)),
    ]);
    if (cRes && Array.isArray(cRes.history)) councilHistory = cRes.history;
    if (jRes) {
      jarvisHistory = jRes.history || [];
      currentRouterSnap = jRes.router || null;
    }
    if (lRes) {
      librarianHistory = lRes.history || [];
      if (lRes.model) currentLibrarianModel = lRes.model;
    }
    if (sRes && Array.isArray(sRes.sessions) && sRes.sessions[0]) {
      latestSavedSession = sRes.sessions[0];
    }
    const sel = $("rrLibrarianModel");
    if (sel && Array.isArray(mRes)) {
      const list = mRes.filter((m) => !/embed|bge/i.test(m));
      if (!list.includes(currentLibrarianModel)) list.unshift(currentLibrarianModel);
      sel.replaceChildren();
      list.forEach((m) => {
        const opt = document.createElement("option");
        opt.value = m;
        opt.textContent = m;
        if (m === currentLibrarianModel) opt.selected = true;
        sel.appendChild(opt);
      });
    }
    updateModeMeta();
    renderActiveTranscript();
  } catch (_) {}
}

async function readSse(resp, onEvent) {
  const reader = resp.body.getReader();
  const dec = new TextDecoder();
  let buf = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buf += dec.decode(value, { stream: true });
    let sep;
    while ((sep = buf.indexOf("\n\n")) >= 0) {
      const chunk = buf.slice(0, sep);
      buf = buf.slice(sep + 2);
      if (!chunk.trim()) continue;
      let ev = "message";
      const dataLines = [];
      for (const line of chunk.split("\n")) {
        if (line.startsWith("event:")) ev = line.slice(6).trim();
        else if (line.startsWith("data:")) dataLines.push(line.slice(5).trim());
      }
      if (!dataLines.length) continue;
      let payload;
      try { payload = JSON.parse(dataLines.join("\n")); } catch (_) { continue; }
      onEvent(ev, payload);
    }
  }
}

async function sendJarvis(text, work = false) {
  if (sending || !text.trim()) return;
  const targetMode = work ? "work" : mode;
  sending = true;
  activeSessionId = null;
  activeFetchController = new AbortController();
  $("sendbtn").disabled = true;
  $("sendLabel").textContent = "…";
  setStatusDot("busy", "Working");
  appendMessage(text, "You", "user");

  try {
    const voiceOn = typeof mic !== "undefined" && mic && !muted;

    if (targetMode === "council") {
      councilHistory.push({ role: "user", sender: "You", text });
      showLiveBar("Loading memory…");
      const resp = await fetch("/api/council/message", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ input: text }),
        signal: activeFetchController.signal,
      });
      if (!resp.ok || !resp.body) throw new Error("Council failed");
      await readSse(resp, (ev, payload) => {
        if (ev === "status") {
          if (payload.stage === "memory_loaded") {
            showLiveBar(`Memory: ${payload.memoryCount || 0} · Letters: ${payload.letterCount || 0} · R1/${payload.maxRounds || 7}`);
          } else if (payload.stage === "turn") {
            showLiveBar(`R${payload.round}/${payload.maxRounds || 7} · ${payload.seat}`);
          } else if (payload.stage === "synthesizing") {
            showLiveBar(`R${payload.round} · Librarian closing synthesis…`);
          }
        } else if (ev === "pass") {
          councilHistory.push(payload);
          appendCouncilPass(payload);
        } else if (ev === "reply") {
          councilHistory.push(payload);
          appendMessage(
            payload.text,
            payload.sender || "Council",
            "assist",
            payload.toolActions || null,
            payload.model || null,
            payload.round || null,
            null,
            payload.status || null
          );
        } else if (ev === "done" && payload.error) {
          appendMessage(payload.error, "Council", "notice");
        }
      });
    } else if (targetMode === "chat" && (voiceOn || QUICK_CMD_RE.test(text) || WORK_HANDOFF_RE.test(text))) {
      // Keep voice replies, quick control commands, and Librarian work handoffs intact
      const response = await (voiceOn
        ? liveReply(text, false)
        : fetch("/api/concierge/chat", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ input: text, voice: voiceOn }),
          }).then((r) => r.json()));
      if (!response || response.error || typeof response.final_answer !== "string") {
        throw new Error("Concierge reply missing");
      }
      if (Array.isArray(response.history)) jarvisHistory = response.history;
      if (response.router) currentRouterSnap = response.router;
      updateModeMeta();
      appendMessage(
        response.final_answer,
        "Concierge",
        "assist",
        response.toolActions || null,
        response.model || null,
        null,
        response.trace || null
      );
      if (!response.spoken && typeof say === "function") say(response.final_answer);
    } else {
      // Multi-Stream Recursive Atomic Engine for both Concierge and The Librarian
      const persona = targetMode === "work" ? "librarian" : "concierge";
      const targetHist = targetMode === "work" ? librarianHistory : jarvisHistory;
      targetHist.push({ role: "user", sender: "You", text });

      const live = { wave: 0, streams: 0, hops: 0, claims: 0, detail: "Planning streams…" };
      const updateBar = (ckpt = false) => {
        const bits = [];
        if (live.wave > 0) bits.push(`W${live.wave}`);
        if (live.streams > 0) bits.push(`${live.streams} streams`);
        if (live.hops > 0) bits.push(`${live.hops} hops`);
        if (live.claims > 0) bits.push(`${live.claims} claims`);
        showLiveBar(`${bits.length ? bits.join(" · ") + " — " : ""}${live.detail}`, ckpt);
      };
      updateBar(false);

      const resp = await fetch("/api/memory/multistream?stream=1", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Accept: "text/event-stream",
        },
        body: JSON.stringify({ query: text, persona, checkpointEveryWaves: 3 }),
        signal: activeFetchController.signal,
      });
      if (!resp.ok || !resp.body) {
        const errData = await resp.json().catch(() => ({}));
        throw new Error(errData.error || "Multi-stream failed");
      }

      let finalPayload = null;
      let streamError = null;
      await readSse(resp, (ev, payload) => {
        if (ev === "session_started") {
          activeSessionId = payload.sessionId || null;
        } else if (ev === "wave_planned") {
          live.wave = payload.wave || live.wave + 1;
          live.streams += Array.isArray(payload.streams) ? payload.streams.length : 0;
          live.detail = `running ${payload.streams?.length || 1} stream(s)`;
          updateBar(false);
        } else if (ev === "stream_hop") {
          live.hops += 1;
          live.detail = payload.step?.panel || "step";
          updateBar(false);
        } else if (ev === "refinement_completed") {
          live.claims += payload.refinement?.committedClaims?.length || 0;
          live.detail = payload.refinement?.done ? "synthesizing…" : "refining memory…";
          updateBar(false);
        } else if (ev === "wave_checkpoint") {
          live.detail = `paused at wave ${payload.wave} — continue?`;
          updateBar(true);
        } else if (ev === "session_stopped") {
          live.detail = "stopping & synthesizing…";
          updateBar(false);
        } else if (ev === "done") {
          finalPayload = payload;
        } else if (ev === "error") {
          streamError = payload.error || "Stream error";
        }
      });

      if (streamError && !finalPayload) throw new Error(streamError);
      if (finalPayload) {
        if (finalPayload.session) latestSavedSession = finalPayload.session;
        const answer = finalPayload.final_answer || finalPayload.answer || "";
        const trace = {
          steps: finalPayload.trace?.steps || finalPayload.steps || [],
          streams: finalPayload.session?.streams || [],
          wavesRun: finalPayload.session?.wavesRun || live.wave,
          totalHops: finalPayload.session?.totalHops || live.hops,
          totalRefinedClaims: finalPayload.session?.totalRefinedClaims || live.claims,
        };
        const sender = targetMode === "work" ? "The Librarian" : "Concierge";
        const model = finalPayload.model || (targetMode === "work" ? currentLibrarianModel : null);
        if (finalPayload.model && targetMode === "work") currentLibrarianModel = finalPayload.model;
        targetHist.push({ role: "assistant", sender, text: answer, model, trace });
        appendMessage(answer, sender, "assist", null, model, null, trace);
        if (typeof say === "function") say(answer);
        updateModeMeta();
      }
    }
    refreshRoom();
  } catch (err) {
    if (err && err.name === "AbortError") {
      appendMessage("Stopped.", "System", "notice");
    } else {
      appendMessage((err && err.message) || "No model responded. Check Setup.", "Error", "notice");
      setStatusDot("err", "Error");
    }
  } finally {
    sending = false;
    activeSessionId = null;
    activeFetchController = null;
    hideLiveBar();
    $("sendbtn").disabled = false;
    $("sendLabel").textContent = CHAMBERS[mode].send;
  }
}

// ------------------------------------------------------------------
// Journal Reports
// ------------------------------------------------------------------
function workName(job) {
  return String(job.payload?.text || (job.owner === "idle" ? "Background task" : "Task")).trim();
}
function workState(job) {
  return (
    {
      queued: "Queued",
      dispatched: "Running",
      working: "Working",
      done: "Done",
      failed: "Failed",
      expired: "Expired",
      cancelled: "Cancelled",
    }[job.status] || "Recorded"
  );
}
function showReport(job) {
  if (!job) {
    $("journalTask").textContent = "";
    $("journalReport").textContent = "";
    return;
  }
  $("journalTask").textContent = workName(job);
  $("journalReport").textContent = job.result?.final_answer || workState(job);
  $("journalList")
    .querySelectorAll("[data-job]")
    .forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.job === job.id)));
}
function renderJournalReports() {
  const list = $("journalList");
  if (!list) return;
  const recent = [...jobs].reverse().slice(0, 20);
  if (!chosenJob && recent.length) chosenJob = recent[0].id;
  const key = JSON.stringify([connected, chosenJob, recent.map((j) => [j.id, j.status, workName(j)])]);
  if (key === renderedJournal) return;
  renderedJournal = key;
  list.replaceChildren();
  if (!recent.length) {
    const empty = document.createElement("p");
    empty.className = "mail-empty";
    empty.textContent = "None";
    list.appendChild(empty);
    showReport(null);
    return;
  }
  for (const job of recent) {
    const item = document.createElement("button");
    item.className = "journal-item";
    item.type = "button";
    item.dataset.job = job.id;
    item.setAttribute("aria-pressed", String(chosenJob === job.id));
    const small = document.createElement("small");
    small.textContent = workState(job);
    item.append(small, document.createTextNode(workName(job).slice(0, 120)));
    item.onclick = () => {
      chosenJob = job.id;
      showReport(job);
    };
    list.appendChild(item);
  }
  showReport(recent.find((j) => j.id === chosenJob) || recent[0]);
}

// ------------------------------------------------------------------
// Mailbox (Archive-Only)
// ------------------------------------------------------------------
function letterBadge(count) {
  const badge = $("mailBadge");
  if (!badge) return;
  const shown = Math.max(0, Number(count) || 0);
  badge.textContent = shown > 99 ? "99+" : String(shown);
  badge.hidden = shown === 0;
}

function letterWhen(letter) {
  try {
    return new Date(letter.created_at).toLocaleString([], {
      month: "short",
      day: "numeric",
      hour: "2-digit",
      minute: "2-digit",
    });
  } catch (_) {
    return "";
  }
}

async function fetchAllLetters() {
  const res = await fetch("/api/letters?include_archived=1");
  if (!res.ok) throw new Error("Mailbox failed");
  const data = await res.json();
  allLetters = Array.isArray(data.letters) ? data.letters : [];
  const inboxCount = allLetters.filter((l) => l.status !== "archived").length;
  const archivedCount = allLetters.filter((l) => l.status === "archived").length;
  const unreadCount = allLetters.filter((l) => l.status === "unread").length;
  letterBadge(unreadCount);
  const metaLine = $("mailMetaLine");
  if (metaLine) metaLine.textContent = `${inboxCount} / ${archivedCount} archived`;
}

function filteredLetters() {
  if (mailTab === "archived") return allLetters.filter((l) => l.status === "archived");
  if (mailTab === "all") return allLetters;
  return allLetters.filter((l) => l.status !== "archived");
}

function renderMailbox() {
  const list = $("mailboxList");
  if (!list) return;
  const items = filteredLetters();
  if ((!chosenLetter || !items.some((l) => l.id === chosenLetter)) && items.length) {
    chosenLetter = items[0].id;
  }
  const key = JSON.stringify([mailTab, chosenLetter, items.map((l) => [l.id, l.status, l.subject])]);
  if (key === renderedMailbox) return;
  renderedMailbox = key;
  list.replaceChildren();

  if (!items.length) {
    const empty = document.createElement("p");
    empty.className = "mail-empty";
    empty.textContent = "Empty";
    list.appendChild(empty);
    showLetter(null);
    return;
  }

  for (const letter of items) {
    const item = document.createElement("button");
    item.className = "journal-item";
    item.type = "button";
    item.dataset.letter = letter.id;
    item.setAttribute("aria-pressed", String(chosenLetter === letter.id));
    const small = document.createElement("small");
    small.textContent = `${letter.from || "Library"} · ${letterWhen(letter)}`;
    item.append(small, document.createTextNode((letter.subject || letter.id).slice(0, 120)));
    item.onclick = () => openLetter(letter.id);
    list.appendChild(item);
  }
  showLetter(items.find((l) => l.id === chosenLetter) || items[0]);
}

function showLetter(letter) {
  const empty = $("letterEmpty");
  const content = $("letterContent");
  if (!letter) {
    if (empty) empty.hidden = false;
    if (content) content.hidden = true;
    return;
  }
  if (empty) empty.hidden = true;
  if (content) content.hidden = false;

  $("letterSubject").textContent = letter.subject || letter.id;
  $("letterMeta").textContent = `${letter.from} → ${letter.to} · ${letterWhen(letter)}`;
  $("letterBody").textContent = letter.body || "";
  $("letterReply").value = "";
  $("letterReplyForm").dataset.thread = letter.thread_id || "";
  $("letterReplyForm").dataset.reply = letter.id || "";
  $("letterReplyForm").dataset.to = letter.from || "Librarian";
  $("letterReplyForm").dataset.subject = letter.subject || "";
  $("letterStatus").textContent = "";

  const isArchived = letter.status === "archived";
  $("archiveLetterBtn").hidden = isArchived;
  $("restoreLetterBtn").hidden = !isArchived;
}

async function openLetter(id) {
  chosenLetter = id;
  const letter = allLetters.find((l) => l.id === id);
  showLetter(letter || null);
  if (letter?.status === "unread") {
    try {
      await fetch("/api/letters/read", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ letter_id: id }),
      });
      await fetchAllLetters();
    } catch (_) {}
  }
  renderedMailbox = "";
  renderMailbox();
}

async function archiveCurrentLetter() {
  if (!chosenLetter) return;
  const btn = $("archiveLetterBtn");
  btn.disabled = true;
  try {
    const res = await fetch("/api/letters/archive", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ letter_id: chosenLetter }),
    });
    if (!res.ok) throw new Error("Archive failed");
    await fetchAllLetters();
    chosenLetter = null;
    renderedMailbox = "";
    renderMailbox();
  } catch (_) {
    $("letterStatus").textContent = "Failed";
  } finally {
    btn.disabled = false;
  }
}

async function restoreCurrentLetter() {
  if (!chosenLetter) return;
  const btn = $("restoreLetterBtn");
  btn.disabled = true;
  try {
    const res = await fetch("/api/letters/restore", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ letter_id: chosenLetter }),
    });
    if (!res.ok) throw new Error("Restore failed");
    await fetchAllLetters();
    renderedMailbox = "";
    renderMailbox();
  } catch (_) {
    $("letterStatus").textContent = "Failed";
  } finally {
    btn.disabled = false;
  }
}

async function sendNewLetter(event) {
  event.preventDefault();
  const to = $("newLetterTo").value;
  const subject = $("newLetterSubject").value.trim();
  const body = $("newLetterBody").value.trim();
  if (!subject || !body) return;
  const btn = $("sendNewLetterBtn");
  btn.disabled = true;
  $("newLetterStatus").textContent = "Sending…";
  try {
    const res = await fetch("/api/letters/send", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ from: "Operator", to, subject, body }),
    });
    if (!res.ok) throw new Error("Send failed");
    $("newLetterSubject").value = "";
    $("newLetterBody").value = "";
    $("newLetterStatus").textContent = "Sent";
    $("mailComposeForm").hidden = true;
    await fetchAllLetters();
    renderedMailbox = "";
    renderMailbox();
  } catch (_) {
    $("newLetterStatus").textContent = "Failed";
  } finally {
    btn.disabled = false;
  }
}

async function sendLetterReply(event) {
  event.preventDefault();
  const form = $("letterReplyForm");
  const body = $("letterReply").value.trim();
  if (!body || $("letterReplyBtn").disabled) return;
  $("letterReplyBtn").disabled = true;
  $("letterStatus").textContent = "Sending…";
  try {
    const response = await fetch("/api/letters/send", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        from: "Operator",
        to: form.dataset.to || "Librarian",
        subject: "Re: " + (form.dataset.subject || "letter"),
        body,
        thread_id: form.dataset.thread || undefined,
        reply_to: form.dataset.reply ? [form.dataset.reply] : undefined,
      }),
    });
    if (!response.ok) throw new Error("send failed");
    $("letterStatus").textContent = "Sent";
    $("letterReply").value = "";
    await fetchAllLetters();
    renderedMailbox = "";
    renderMailbox();
  } catch (_) {
    $("letterStatus").textContent = "Failed";
  } finally {
    $("letterReplyBtn").disabled = false;
  }
}

async function refreshRoom() {
  if (polling) return;
  polling = true;
  try {
    const res = await fetch("/api/concierge/status");
    if (!res.ok) throw new Error("status failed");
    const state = await res.json();
    if (Array.isArray(state.jobs)) jobs = state.jobs.filter((j) => typeof j?.id === "string");
    connected = true;
    if (!sending) {
      setStatusDot(state.running ? "busy" : "ok", state.running ? "Working" : state.queue > 0 ? `Queued (${state.queue})` : "Connected");
    }
    if (state.letters) letterBadge(state.letters.unread);
  } catch (_) {
    connected = false;
    setStatusDot("err", "Offline");
  } finally {
    if ($("journal")?.open) renderJournalReports();
    polling = false;
  }
}

// Events
document.querySelectorAll("[data-mode]").forEach((btn) => {
  btn.onclick = () => setMode(btn.dataset.mode, true);
});

$("composer").onsubmit = (e) => {
  e.preventDefault();
  const text = $("inp").value.trim();
  if (!text || sending) return;
  $("inp").value = "";
  sendJarvis(text, mode === "work");
};
$("inp").onkeydown = (e) => {
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing && e.keyCode !== 229) {
    e.preventDefault();
    $("composer").requestSubmit();
  }
};

$("stopBtn").onclick = stopActiveRun;
$("continueBtn").onclick = continueActiveRun;

$("openSetup").onclick = () => window.LibrarySetup?.open();
$("openMailbox").onclick = async () => {
  try { await fetchAllLetters(); } catch (_) {}
  renderedMailbox = "";
  renderMailbox();
  $("mailbox").showModal();
};
$("closeMailbox").onclick = () => $("mailbox").close();
$("openJournal").onclick = () => {
  renderJournalReports();
  window.LibraryAtlas?.load();
  $("journal").showModal();
};
$("closeJournal").onclick = () => $("journal").close();

document.querySelectorAll("[data-mail-tab]").forEach((btn) => {
  btn.onclick = () => {
    mailTab = btn.dataset.mailTab;
    document.querySelectorAll("[data-mail-tab]").forEach((b) => b.classList.toggle("active", b === btn));
    chosenLetter = null;
    renderedMailbox = "";
    renderMailbox();
  };
});
$("toggleComposeMail").onclick = () => {
  const f = $("mailComposeForm");
  f.hidden = !f.hidden;
  if (!f.hidden) $("newLetterSubject").focus();
};
$("cancelComposeMail").onclick = () => { $("mailComposeForm").hidden = true; };
$("mailComposeForm").onsubmit = sendNewLetter;
$("letterReplyForm").onsubmit = sendLetterReply;
$("archiveLetterBtn").onclick = archiveCurrentLetter;
$("restoreLetterBtn").onclick = restoreCurrentLetter;

if ($("rrLibrarianModel")) {
  $("rrLibrarianModel").onchange = async (e) => {
    const model = e.target.value;
    if (!model) return;
    await fetch("/api/chat/model", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ model }),
    }).catch(() => {});
    currentLibrarianModel = model;
    updateModeMeta();
  };
}

// Init — open straight into Concierge ready to type
setMode("chat", true);
loadSeparatedHistories();
fetchAllLetters().catch(() => {});
window.LibrarySetup?.init({ onComplete: () => loadSeparatedHistories() });
refreshRoom();
setInterval(refreshRoom, 3000);
