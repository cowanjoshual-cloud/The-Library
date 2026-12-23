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
let gmailMessages = [];
let chosenGmailId = null;
let currentGmailMessage = null;
let gmailSearchQuery = "";
let gmailLoading = false;
let changeRequests = [];
let chosenRequestId = null;
let renderedMailbox = "";

let jarvisHistory = [];
let librarianHistory = [];
let councilHistory = [];
let latestSavedSession = null;
let currentLibrarianModel = "gemini-4-hydrogen";
let currentRouterSnap = null;

let activeSessionId = null;
let activeFetchController = null;

function googleHeaders() {
  return window.LibraryGoogleAuth?.authHeaders?.() || {};
}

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
    const active = currentRouterSnap?.recentDecisions?.[0]?.model || "gemini-3.5-flash-lite";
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

async function copyTextSafe(text) {
  try {
    if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch (_) {}
  try {
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.style.position = "fixed";
    ta.style.left = "-9999px";
    document.body.appendChild(ta);
    ta.select();
    const ok = document.execCommand("copy");
    document.body.removeChild(ta);
    return ok;
  } catch (_) {
    return false;
  }
}

const CODE_TOKEN_RE = /(\/\/.*$|#.*$|`(?:\\.|[^`\\])*`|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|\b(?:async|await|break|case|catch|class|const|continue|default|delete|do|else|export|extends|false|finally|for|from|function|if|import|in|instanceof|let|new|null|of|return|static|super|switch|this|throw|true|try|typeof|undefined|var|void|while|with|yield|def|elif|except|lambda|pass|raise|interface|type|enum|implements|readonly)\b|\b\d+(?:\.\d+)?\b|\b([A-Za-z_$][A-Za-z0-9_$]*)(?=\s*\())/g;

function highlightCodeLine(line, lang) {
  const frag = document.createDocumentFragment();
  if (!line) {
    frag.appendChild(document.createTextNode("\n"));
    return frag;
  }
  const cleanLang = String(lang || "").toLowerCase();
  let lastIdx = 0;
  CODE_TOKEN_RE.lastIndex = 0;
  let m;
  while ((m = CODE_TOKEN_RE.exec(line)) !== null) {
    if (m.index > lastIdx) {
      frag.appendChild(document.createTextNode(line.slice(lastIdx, m.index)));
    }
    const token = m[0];
    if (token.startsWith("#") && !["py", "python", "sh", "bash", "yaml", "yml", ""].includes(cleanLang)) {
      frag.appendChild(document.createTextNode(token));
      lastIdx = m.index + token.length;
      continue;
    }
    const span = document.createElement("span");
    if (token.startsWith("//") || token.startsWith("#")) span.className = "tok-cmt";
    else if (token.startsWith('"') || token.startsWith("'") || token.startsWith("`")) span.className = "tok-str";
    else if (/^\d/.test(token)) span.className = "tok-num";
    else if (m[2]) span.className = "tok-fn";
    else span.className = "tok-kw";
    span.textContent = token;
    frag.appendChild(span);
    lastIdx = m.index + token.length;
  }
  if (lastIdx < line.length) {
    frag.appendChild(document.createTextNode(line.slice(lastIdx)));
  }
  frag.appendChild(document.createTextNode("\n"));
  return frag;
}

function renderCodeBlock(codeText, lang) {
  const wrap = document.createElement("div");
  wrap.className = "md-code-wrap";

  const head = document.createElement("div");
  head.className = "md-code-head";
  const langSpan = document.createElement("span");
  langSpan.className = "md-code-lang";
  langSpan.textContent = (lang || "code").trim();

  const copyBtn = document.createElement("button");
  copyBtn.type = "button";
  copyBtn.className = "bubble-act-btn";
  copyBtn.textContent = "Copy code";
  copyBtn.onclick = async () => {
    const ok = await copyTextSafe(codeText);
    copyBtn.textContent = ok ? "Copied" : "Failed";
    setTimeout(() => {
      copyBtn.textContent = "Copy code";
    }, 1500);
  };
  head.append(langSpan, copyBtn);

  const pre = document.createElement("pre");
  pre.className = "md-code";
  const code = document.createElement("code");
  const lines = String(codeText || "").replace(/\r\n/g, "\n").split("\n");
  lines.forEach((ln) => code.appendChild(highlightCodeLine(ln, lang)));
  pre.appendChild(code);

  wrap.append(head, pre);
  return wrap;
}

function renderInlineMarkdown(text) {
  const frag = document.createDocumentFragment();
  const str = String(text || "");
  const inlineRe = /(`[^`\n]+`|\*\*[^*\n]+?\*\*|\*[^*\n]+?\*|\[[^\]\n]+\]\(https?:\/\/[^\s)]+\))/g;
  let last = 0;
  let m;
  while ((m = inlineRe.exec(str)) !== null) {
    if (m.index > last) {
      frag.appendChild(document.createTextNode(str.slice(last, m.index)));
    }
    const tok = m[0];
    if (tok.startsWith("`") && tok.endsWith("`")) {
      const code = document.createElement("code");
      code.className = "md-inline-code";
      code.textContent = tok.slice(1, -1);
      frag.appendChild(code);
    } else if (tok.startsWith("**") && tok.endsWith("**")) {
      const strong = document.createElement("strong");
      strong.textContent = tok.slice(2, -2);
      frag.appendChild(strong);
    } else if (tok.startsWith("*") && tok.endsWith("*")) {
      const em = document.createElement("em");
      em.textContent = tok.slice(1, -1);
      frag.appendChild(em);
    } else if (tok.startsWith("[")) {
      const lm = /^\[([^\]\n]+)\]\((https?:\/\/[^\s)]+)\)$/.exec(tok);
      if (lm) {
        const a = document.createElement("a");
        a.href = lm[2];
        a.target = "_blank";
        a.rel = "noopener noreferrer";
        a.textContent = lm[1];
        frag.appendChild(a);
      } else {
        frag.appendChild(document.createTextNode(tok));
      }
    }
    last = m.index + tok.length;
  }
  if (last < str.length) {
    frag.appendChild(document.createTextNode(str.slice(last)));
  }
  return frag;
}

function renderMarkdownBlocks(container, text) {
  const lines = String(text || "").replace(/\r\n/g, "\n").split("\n");
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (!line.trim()) {
      i += 1;
      continue;
    }
    const hMatch = /^(#{1,3})\s+(.+)$/.exec(line);
    if (hMatch) {
      const tag = hMatch[1].length === 1 ? "h3" : hMatch[1].length === 2 ? "h4" : "h5";
      const hEl = document.createElement(tag);
      hEl.className = "md-heading";
      hEl.appendChild(renderInlineMarkdown(hMatch[2]));
      container.appendChild(hEl);
      i += 1;
      continue;
    }
    if (/^\s*>\s?/.test(line)) {
      const bq = document.createElement("blockquote");
      bq.className = "md-quote";
      const qLines = [];
      while (i < lines.length && /^\s*>\s?/.test(lines[i])) {
        qLines.push(lines[i].replace(/^\s*>\s?/, ""));
        i += 1;
      }
      qLines.forEach((ql, idx) => {
        if (idx > 0) bq.appendChild(document.createElement("br"));
        bq.appendChild(renderInlineMarkdown(ql));
      });
      container.appendChild(bq);
      continue;
    }
    if (/^\s*[-*]\s+/.test(line)) {
      const ul = document.createElement("ul");
      ul.className = "md-list";
      while (i < lines.length && /^\s*[-*]\s+/.test(lines[i])) {
        const li = document.createElement("li");
        li.appendChild(renderInlineMarkdown(lines[i].replace(/^\s*[-*]\s+/, "")));
        ul.appendChild(li);
        i += 1;
      }
      container.appendChild(ul);
      continue;
    }
    if (/^\s*\d+\.\s+/.test(line)) {
      const ol = document.createElement("ol");
      ol.className = "md-list";
      while (i < lines.length && /^\s*\d+\.\s+/.test(lines[i])) {
        const li = document.createElement("li");
        li.appendChild(renderInlineMarkdown(lines[i].replace(/^\s*\d+\.\s+/, "")));
        ol.appendChild(li);
        i += 1;
      }
      container.appendChild(ol);
      continue;
    }
    const pLines = [];
    while (
      i < lines.length &&
      lines[i].trim() &&
      !/^(#{1,3})\s+/.test(lines[i]) &&
      !/^\s*>\s?/.test(lines[i]) &&
      !/^\s*[-*]\s+/.test(lines[i]) &&
      !/^\s*\d+\.\s+/.test(lines[i])
    ) {
      pLines.push(lines[i]);
      i += 1;
    }
    const p = document.createElement("p");
    pLines.forEach((pl, idx) => {
      if (idx > 0) p.appendChild(document.createElement("br"));
      p.appendChild(renderInlineMarkdown(pl));
    });
    container.appendChild(p);
  }
}

function renderMarkdownInto(container, text) {
  const src = String(text || "");
  const fenceRe = /```([a-zA-Z0-9_+-]*)\n([\s\S]*?)```/g;
  let last = 0;
  let m;
  while ((m = fenceRe.exec(src)) !== null) {
    if (m.index > last) {
      renderMarkdownBlocks(container, src.slice(last, m.index));
    }
    container.appendChild(renderCodeBlock(m[2], m[1]));
    last = m.index + m[0].length;
  }
  if (last < src.length) {
    renderMarkdownBlocks(container, src.slice(last));
  }
}

async function handoffReplyToLibrarian(text, btn) {
  const clean = String(text || "").trim();
  if (!clean) return;
  btn.disabled = true;
  btn.textContent = "Sending…";
  try {
    const firstLine = clean.split("\n")[0].replace(/^[#>*`\s]+/, "").slice(0, 56);
    const res = await fetch("/api/change-requests", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        title: firstLine ? `Concierge handoff: ${firstLine}` : "Concierge handoff",
        task: clean,
        rationale: "Handed directly from Concierge Reading Room reply.",
        submitted_by: "concierge",
      }),
    });
    if (!res.ok) throw new Error("Failed");
    btn.textContent = "Sent to Mailbox";
    await fetchChangeRequests().catch(() => {});
  } catch (_) {
    btn.textContent = "Handoff failed";
  } finally {
    setTimeout(() => {
      btn.disabled = false;
      btn.textContent = "Hand to Librarian";
    }, 2200);
  }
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

  const head = document.createElement("div");
  head.className = "bubble-head";

  const label = document.createElement("span");
  label.className = "byline";
  const parts = [who];
  if (round && role === "assist" && status !== "synthesis") parts.push(`R${round}`);
  if (model) parts.push(model);
  label.textContent = parts.join(" · ");
  head.appendChild(label);

  if (role !== "notice") {
    const actions = document.createElement("div");
    actions.className = "bubble-actions";

    const copyBtn = document.createElement("button");
    copyBtn.type = "button";
    copyBtn.className = "bubble-act-btn";
    copyBtn.textContent = "Copy";
    copyBtn.onclick = async () => {
      const ok = await copyTextSafe(text);
      copyBtn.textContent = ok ? "Copied" : "Failed";
      setTimeout(() => {
        copyBtn.textContent = "Copy";
      }, 1500);
    };
    actions.appendChild(copyBtn);

    if (role === "assist" && who === "Concierge") {
      const handBtn = document.createElement("button");
      handBtn.type = "button";
      handBtn.className = "bubble-act-btn";
      handBtn.textContent = "Hand to Librarian";
      handBtn.onclick = () => handoffReplyToLibrarian(text, handBtn);
      actions.appendChild(handBtn);
    }
    head.appendChild(actions);
  }

  message.appendChild(head);

  if (role === "assist") {
    const content = document.createElement("div");
    content.className = "md-body";
    renderMarkdownInto(content, text);
    message.appendChild(content);
  } else {
    const content = document.createElement("p");
    content.textContent = text;
    message.appendChild(content);
  }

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
        headers: { "Content-Type": "application/json", ...googleHeaders() },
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
            headers: { "Content-Type": "application/json", ...googleHeaders() },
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
          ...googleHeaders(),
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
// Mailbox (Letters, Live Gmail & Concierge Change Requests)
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

function showDetailPane(which) {
  const map = {
    empty: "letterEmpty",
    gmailPrompt: "gmailConnectPrompt",
    letter: "letterContent",
    gmail: "gmailContent",
    request: "changeReqContent",
  };
  for (const [key, id] of Object.entries(map)) {
    const el = $(id);
    if (el) el.hidden = key !== which;
  }
}

function confirmGmailAction({ title, summary, okLabel }) {
  return new Promise((resolve) => {
    const dlg = $("gmailConfirmDialog");
    if (!dlg || typeof dlg.showModal !== "function") {
      resolve(false);
      return;
    }
    $("gmailConfirmTitle").textContent = title || "Confirm Gmail Action";
    $("gmailConfirmSummary").textContent = summary || "";
    $("gmailConfirmOkBtn").textContent = okLabel || "Confirm & Proceed";

    let settled = false;
    const finish = (choice) => {
      if (settled) return;
      settled = true;
      $("gmailConfirmOkBtn").onclick = null;
      $("gmailConfirmCancelBtn").onclick = null;
      dlg.oncancel = null;
      dlg.onclose = null;
      if (dlg.open) dlg.close();
      resolve(choice);
    };

    $("gmailConfirmOkBtn").onclick = () => finish(true);
    $("gmailConfirmCancelBtn").onclick = () => finish(false);
    dlg.oncancel = () => finish(false);
    dlg.onclose = () => finish(false);
    dlg.showModal();
  });
}

function updateMailboxHeaderMeta() {
  const metaLine = $("mailMetaLine");
  if (!metaLine) return;
  if (mailTab === "gmail") {
    const auth = window.LibraryGoogleAuth?.getState?.();
    if (!auth?.hasToken) {
      metaLine.textContent = "Gmail not connected";
    } else {
      const email = auth.profile?.email || auth.user?.email || "Gmail";
      metaLine.textContent = `${email} · ${gmailMessages.length} shown`;
    }
    return;
  }
  if (mailTab === "requests") {
    const pending = changeRequests.filter((r) => r.status === "pending").length;
    metaLine.textContent = `${pending} pending · ${changeRequests.length} total`;
    return;
  }
  const inboxCount = allLetters.filter((l) => l.status !== "archived").length;
  const archivedCount = allLetters.filter((l) => l.status === "archived").length;
  metaLine.textContent = `${inboxCount} / ${archivedCount} archived`;
}

async function fetchAllLetters() {
  const res = await fetch("/api/letters?include_archived=1");
  if (!res.ok) throw new Error("Mailbox failed");
  const data = await res.json();
  allLetters = Array.isArray(data.letters) ? data.letters : [];
  const unreadCount = allLetters.filter((l) => l.status === "unread").length;
  const pendingReqs = changeRequests.filter((r) => r.status === "pending").length;
  letterBadge(unreadCount + pendingReqs);
  updateMailboxHeaderMeta();
}

async function fetchChangeRequests() {
  const res = await fetch("/api/change-requests");
  if (!res.ok) throw new Error("Failed to load change requests");
  const data = await res.json();
  changeRequests = Array.isArray(data.changeRequests) ? data.changeRequests : [];
  const unreadCount = allLetters.filter((l) => l.status === "unread").length;
  const pendingReqs = changeRequests.filter((r) => r.status === "pending").length;
  letterBadge(unreadCount + pendingReqs);
  updateMailboxHeaderMeta();
}

function renderGmailConnectPrompt() {
  const wrap = $("gmailConnectBtnWrap");
  const errEl = $("gmailConnectErr");
  const auth = window.LibraryGoogleAuth?.getState?.();
  if (wrap) {
    wrap.replaceChildren();
    if (window.LibraryGoogleAuth?.createSignInButton) {
      wrap.appendChild(window.LibraryGoogleAuth.createSignInButton("Connect Google & Gmail"));
    }
  }
  if (errEl) errEl.textContent = auth?.lastError || "";
  showDetailPane("gmailPrompt");
}

async function fetchGmailMessages(query = gmailSearchQuery) {
  const auth = window.LibraryGoogleAuth?.getState?.();
  if (!auth?.hasToken) {
    gmailMessages = [];
    currentGmailMessage = null;
    chosenGmailId = null;
    renderedMailbox = "";
    renderMailbox();
    return;
  }
  gmailLoading = true;
  renderedMailbox = "";
  renderMailbox();
  try {
    const params = new URLSearchParams({ maxResults: "15" });
    if (query) params.set("q", query);
    const res = await fetch(`/api/google/gmail/messages?${params.toString()}`, {
      headers: googleHeaders(),
    });
    if (res.status === 401) {
      window.LibraryGoogleAuth?.handleUnauthorized?.();
      gmailMessages = [];
      currentGmailMessage = null;
      return;
    }
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      throw new Error(err.error || "Gmail read failed");
    }
    const data = await res.json();
    gmailMessages = Array.isArray(data.messages) ? data.messages : [];
    if (gmailMessages.length && (!chosenGmailId || !gmailMessages.some((m) => m.id === chosenGmailId))) {
      await openGmailMessage(gmailMessages[0].id);
    } else if (!gmailMessages.length) {
      chosenGmailId = null;
      currentGmailMessage = null;
    }
  } catch (err) {
    const errEl = $("gmailStatus");
    if (errEl) errEl.textContent = err?.message || "Failed to load Gmail";
  } finally {
    gmailLoading = false;
    updateMailboxHeaderMeta();
    renderedMailbox = "";
    renderMailbox();
  }
}

async function openGmailMessage(id) {
  chosenGmailId = id;
  const preview = gmailMessages.find((m) => m.id === id);
  showDetailPane("gmail");
  $("gmailSubject").textContent = preview?.subject || "Loading…";
  $("gmailMeta").textContent = preview ? `${preview.from} · ${preview.date || ""}` : "";
  $("gmailBody").textContent = preview?.snippet || "Loading full message…";
  $("gmailReplyBody").value = "";
  $("gmailStatus").textContent = "";

  try {
    const res = await fetch(`/api/google/gmail/messages/${encodeURIComponent(id)}`, {
      headers: googleHeaders(),
    });
    if (res.status === 401) {
      window.LibraryGoogleAuth?.handleUnauthorized?.();
      renderedMailbox = "";
      renderMailbox();
      return;
    }
    if (!res.ok) throw new Error("Failed to read message");
    const msg = await res.json();
    if (chosenGmailId !== id) return;
    currentGmailMessage = msg;
    $("gmailSubject").textContent = msg.subject || "(No subject)";
    $("gmailMeta").textContent = `${msg.from} → ${msg.to || "me"}${msg.date ? " · " + msg.date : ""}`;
    $("gmailBody").textContent = msg.body || msg.snippet || "(Empty body)";
  } catch (err) {
    $("gmailStatus").textContent = err?.message || "Could not load full message";
  }
  renderedMailbox = "";
  renderMailbox();
}

async function modifyCurrentGmail(action) {
  if (!chosenGmailId || !currentGmailMessage) return;
  const label = action === "trash" ? "Move to Trash" : "Archive";
  const ok = await confirmGmailAction({
    title: `Confirm Gmail ${label}`,
    summary: `${label} email from ${currentGmailMessage.from} with subject "${currentGmailMessage.subject}"?`,
    okLabel: label,
  });
  if (!ok) return;

  const btn = action === "trash" ? $("gmailTrashBtn") : $("gmailArchiveBtn");
  btn.disabled = true;
  $("gmailStatus").textContent = action === "trash" ? "Trashing…" : "Archiving…";
  try {
    const res = await fetch("/api/google/gmail/modify", {
      method: "POST",
      headers: { "Content-Type": "application/json", ...googleHeaders() },
      body: JSON.stringify({ messageId: chosenGmailId, action, confirmed: true }),
    });
    if (res.status === 401) {
      window.LibraryGoogleAuth?.handleUnauthorized?.();
      renderedMailbox = "";
      renderMailbox();
      return;
    }
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      throw new Error(err.error || "Gmail update failed");
    }
    chosenGmailId = null;
    currentGmailMessage = null;
    await fetchGmailMessages();
  } catch (err) {
    $("gmailStatus").textContent = err?.message || "Failed";
  } finally {
    btn.disabled = false;
  }
}

function extractEmailAddress(headerVal) {
  const match = String(headerVal || "").match(/<([^>]+)>/);
  return (match ? match[1] : String(headerVal || "")).trim();
}

async function sendGmailReply(event) {
  event.preventDefault();
  if (!currentGmailMessage) return;
  const body = $("gmailReplyBody").value.trim();
  if (!body || $("gmailReplyBtn").disabled) return;
  const to = extractEmailAddress(currentGmailMessage.from);
  const subject = /^re:/i.test(currentGmailMessage.subject || "")
    ? currentGmailMessage.subject
    : "Re: " + (currentGmailMessage.subject || "(No subject)");

  const ok = await confirmGmailAction({
    title: "Confirm Gmail Reply",
    summary: `To: ${to}\nSubject: ${subject}\n\n${body.slice(0, 420)}${body.length > 420 ? "…" : ""}`,
    okLabel: "Send Reply",
  });
  if (!ok) return;

  $("gmailReplyBtn").disabled = true;
  $("gmailStatus").textContent = "Sending…";
  try {
    const res = await fetch("/api/google/gmail/send", {
      method: "POST",
      headers: { "Content-Type": "application/json", ...googleHeaders() },
      body: JSON.stringify({
        to,
        subject,
        body,
        threadId: currentGmailMessage.threadId || "",
        confirmed: true,
      }),
    });
    if (res.status === 401) {
      window.LibraryGoogleAuth?.handleUnauthorized?.();
      renderedMailbox = "";
      renderMailbox();
      return;
    }
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      throw new Error(err.error || "Gmail reply failed");
    }
    $("gmailReplyBody").value = "";
    $("gmailStatus").textContent = "Reply sent";
  } catch (err) {
    $("gmailStatus").textContent = err?.message || "Failed";
  } finally {
    $("gmailReplyBtn").disabled = false;
  }
}

async function sendGmailCompose(event) {
  event.preventDefault();
  const to = $("gmailComposeTo").value.trim();
  const subject = $("gmailComposeSubject").value.trim();
  const body = $("gmailComposeBody").value.trim();
  if (!to || !subject || !body) return;

  const ok = await confirmGmailAction({
    title: "Confirm New Gmail Message",
    summary: `To: ${to}\nSubject: ${subject}\n\n${body.slice(0, 420)}${body.length > 420 ? "…" : ""}`,
    okLabel: "Send Email",
  });
  if (!ok) return;

  const btn = $("sendGmailComposeBtn");
  btn.disabled = true;
  $("gmailComposeStatus").textContent = "Sending…";
  try {
    const res = await fetch("/api/google/gmail/send", {
      method: "POST",
      headers: { "Content-Type": "application/json", ...googleHeaders() },
      body: JSON.stringify({ to, subject, body, confirmed: true }),
    });
    if (res.status === 401) {
      window.LibraryGoogleAuth?.handleUnauthorized?.();
      return;
    }
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      throw new Error(err.error || "Gmail send failed");
    }
    $("gmailComposeTo").value = "";
    $("gmailComposeSubject").value = "";
    $("gmailComposeBody").value = "";
    $("gmailComposeStatus").textContent = "Sent";
    $("gmailComposeForm").hidden = true;
    await fetchGmailMessages();
  } catch (err) {
    $("gmailComposeStatus").textContent = err?.message || "Failed";
  } finally {
    btn.disabled = false;
  }
}

function showChangeRequest(req) {
  const inspectBtn = $("reqInspectBgBtn");
  if (!req) {
    if (inspectBtn) inspectBtn.hidden = true;
    showDetailPane("empty");
    return;
  }
  showDetailPane("request");
  const isDraft = req.kind === "gmail_send" && req.gmailDraft;
  const linkedJob = req.job_id ? jobs.find((j) => j.id === req.job_id) : null;
  const candidateId = req.candidate_id || linkedJob?.result?.candidate_id || "";

  $("reqTitle").textContent = req.title || (isDraft ? `Gmail Draft: ${req.gmailDraft.subject}` : "Change Request");
  $("reqMeta").textContent = `${req.submitted_by || "concierge"} · ${req.status.toUpperCase()} · ${letterWhen(req)}`;

  if (isDraft) {
    const d = req.gmailDraft;
    $("reqBody").textContent =
      `Staged by The Librarian for your explicit confirmation:\n\n` +
      `To: ${d.to}\nSubject: ${d.subject}\n` +
      (req.rationale ? `Reason: ${req.rationale}\n` : "") +
      `\n---\n\n${d.body}`;
    $("reqApproveBtn").textContent = "Review & Send Email";
  } else {
    $("reqBody").textContent =
      (req.task || "") +
      (req.rationale ? `\n\nRationale:\n${req.rationale}` : "") +
      (req.job_id ? `\n\nLibrarian Job ID: ${req.job_id}` : "") +
      (candidateId ? `\nGreen Candidate: ${candidateId}` : "");
    $("reqApproveBtn").textContent = "Approve & Execute";
  }

  if (inspectBtn) {
    inspectBtn.hidden = !candidateId;
    inspectBtn.onclick = candidateId
      ? () => {
          $("mailbox").close();
          $("journal").showModal();
          window.LibraryAtlas?.openBlueGreen?.(candidateId);
        }
      : null;
  }

  const pending = req.status === "pending";
  $("reqApproveBtn").hidden = !pending;
  $("reqRejectBtn").hidden = !pending;
  $("reqStatus").textContent = pending ? "" : `Status: ${req.status}${req.decided_by ? " by " + req.decided_by : ""}`;
}

async function decideCurrentRequest(action) {
  const req = changeRequests.find((r) => r.id === chosenRequestId);
  if (!req || req.status !== "pending") return;

  if (action === "approve" && req.kind === "gmail_send" && req.gmailDraft) {
    const auth = window.LibraryGoogleAuth?.getState?.();
    if (!auth?.hasToken) {
      $("reqStatus").textContent = "Sign in with Google first (Setup or Gmail tab) before sending email.";
      return;
    }
    const d = req.gmailDraft;
    const ok = await confirmGmailAction({
      title: "Confirm Librarian Staged Email",
      summary: `To: ${d.to}\nSubject: ${d.subject}\n\n${d.body.slice(0, 420)}${d.body.length > 420 ? "…" : ""}`,
      okLabel: "Send Email",
    });
    if (!ok) return;

    $("reqApproveBtn").disabled = true;
    $("reqRejectBtn").disabled = true;
    $("reqStatus").textContent = "Sending via Gmail…";
    try {
      const res = await fetch("/api/google/gmail/send", {
        method: "POST",
        headers: { "Content-Type": "application/json", ...googleHeaders() },
        body: JSON.stringify({
          to: d.to,
          subject: d.subject,
          body: d.body,
          threadId: d.threadId || "",
          verificationId: req.id,
          confirmed: true,
        }),
      });
      if (res.status === 401) {
        window.LibraryGoogleAuth?.handleUnauthorized?.();
        $("reqStatus").textContent = "Google session expired — sign in again.";
        return;
      }
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        throw new Error(err.error || "Gmail send failed");
      }
      await fetchChangeRequests();
      renderedMailbox = "";
      renderMailbox();
    } catch (err) {
      $("reqStatus").textContent = err?.message || "Failed";
    } finally {
      $("reqApproveBtn").disabled = false;
      $("reqRejectBtn").disabled = false;
    }
    return;
  }

  $("reqApproveBtn").disabled = true;
  $("reqRejectBtn").disabled = true;
  $("reqStatus").textContent = action === "approve" ? "Dispatching to Librarian…" : "Rejecting…";
  try {
    const res = await fetch(`/api/change-requests/${encodeURIComponent(req.id)}/decide`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ action }),
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      throw new Error(err.error || "Decision failed");
    }
    await fetchChangeRequests();
    renderedMailbox = "";
    renderMailbox();
  } catch (err) {
    $("reqStatus").textContent = err?.message || "Failed";
  } finally {
    $("reqApproveBtn").disabled = false;
    $("reqRejectBtn").disabled = false;
  }
}

function filteredLetters() {
  if (mailTab === "archived") return allLetters.filter((l) => l.status === "archived");
  if (mailTab === "all") return allLetters;
  return allLetters.filter((l) => l.status !== "archived");
}

function renderMailbox() {
  const list = $("mailboxList");
  if (!list) return;

  const searchRow = $("gmailSearchRow");
  if (searchRow) searchRow.hidden = mailTab !== "gmail";
  updateMailboxHeaderMeta();

  if (mailTab === "gmail") {
    const auth = window.LibraryGoogleAuth?.getState?.();
    const key = JSON.stringify(["gmail", Boolean(auth?.hasToken), gmailLoading, chosenGmailId, gmailMessages.map((m) => [m.id, m.subject, m.unread])]);
    if (key === renderedMailbox) return;
    renderedMailbox = key;
    list.replaceChildren();

    if (!auth?.hasToken) {
      const empty = document.createElement("p");
      empty.className = "mail-empty";
      empty.textContent = "Google sign-in required";
      list.appendChild(empty);
      renderGmailConnectPrompt();
      return;
    }
    if (gmailLoading && !gmailMessages.length) {
      const empty = document.createElement("p");
      empty.className = "mail-empty";
      empty.textContent = "Loading Gmail…";
      list.appendChild(empty);
      showDetailPane("empty");
      return;
    }
    if (!gmailMessages.length) {
      const empty = document.createElement("p");
      empty.className = "mail-empty";
      empty.textContent = "No Gmail messages matched";
      list.appendChild(empty);
      showDetailPane("empty");
      return;
    }

    for (const m of gmailMessages) {
      const item = document.createElement("button");
      item.className = "journal-item";
      item.type = "button";
      item.dataset.gmail = m.id;
      item.setAttribute("aria-pressed", String(chosenGmailId === m.id));
      const small = document.createElement("small");
      small.textContent = `${m.unread ? "● " : ""}${m.from}`;
      item.append(small, document.createTextNode((m.subject || "(No subject)").slice(0, 120)));
      item.onclick = () => openGmailMessage(m.id);
      list.appendChild(item);
    }
    if (chosenGmailId && currentGmailMessage?.id === chosenGmailId) {
      showDetailPane("gmail");
    } else if (gmailMessages[0] && !chosenGmailId) {
      openGmailMessage(gmailMessages[0].id);
    }
    return;
  }

  if (mailTab === "requests") {
    if ((!chosenRequestId || !changeRequests.some((r) => r.id === chosenRequestId)) && changeRequests.length) {
      chosenRequestId = changeRequests[0].id;
    }
    const key = JSON.stringify(["requests", chosenRequestId, changeRequests.map((r) => [r.id, r.status, r.title])]);
    if (key === renderedMailbox) return;
    renderedMailbox = key;
    list.replaceChildren();

    if (!changeRequests.length) {
      const empty = document.createElement("p");
      empty.className = "mail-empty";
      empty.textContent = "No pending requests";
      list.appendChild(empty);
      showDetailPane("empty");
      return;
    }

    for (const req of changeRequests) {
      const item = document.createElement("button");
      item.className = "journal-item";
      item.type = "button";
      item.dataset.req = req.id;
      item.setAttribute("aria-pressed", String(chosenRequestId === req.id));
      const small = document.createElement("small");
      small.textContent = `${req.status.toUpperCase()} · ${req.submitted_by || "concierge"}`;
      item.append(small, document.createTextNode((req.title || req.task || req.id).slice(0, 120)));
      item.onclick = () => {
        chosenRequestId = req.id;
        renderedMailbox = "";
        renderMailbox();
      };
      list.appendChild(item);
    }
    showChangeRequest(changeRequests.find((r) => r.id === chosenRequestId) || changeRequests[0]);
    return;
  }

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
  if (!letter) {
    showDetailPane("empty");
    return;
  }
  showDetailPane("letter");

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

function updateSetupButtonLabel(authSnap, serverName) {
  const full = authSnap?.profile?.name || authSnap?.user?.displayName || serverName || "";
  const first = full && full !== "Operator" ? full.split(/\s+/)[0] : "";
  const badge = $("wordmarkUserBadge");
  const brandBtn = $("brandSetupBtn");
  if (badge) {
    if (first) {
      badge.textContent = first;
      badge.hidden = false;
    } else {
      badge.textContent = "";
      badge.hidden = true;
    }
  }
  if (brandBtn) {
    brandBtn.title = full
      ? `The Library · Operator: ${full} · Click to reassign models & setup`
      : "The Library · Click to reassign models & setup";
  }
  const oldBtn = $("openSetup");
  if (oldBtn) {
    const label = first ? `Setup · ${first}` : "Setup";
    const span = oldBtn.querySelector("span") || oldBtn;
    span.textContent = label;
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
    letterBadge((state.letters?.unread || 0) + (state.pendingChangeRequests || 0));
    updateSetupButtonLabel(window.LibraryGoogleAuth?.getState?.(), state.userName);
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

document.querySelectorAll(".chip-btn").forEach((chip) => {
  chip.onclick = () => {
    const prompt = chip.getAttribute("data-prompt");
    if (prompt && $("inp")) {
      $("inp").value = prompt;
      if (prompt.toLowerCase().includes("librarian:") || prompt.toLowerCase().includes("optimize")) {
        setMode("work", true);
      }
      $("composer").requestSubmit();
    }
  };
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

async function clearActiveChat() {
  if (sending) return;
  const btn = $("clearChatBtn");
  if (btn) btn.disabled = true;
  try {
    const res = await fetch("/api/chat/clear", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ mode }),
    });
    if (!res.ok) throw new Error("Clear failed");
    if (mode === "council") councilHistory = [];
    else if (mode === "work") librarianHistory = [];
    else jarvisHistory = [];
    if (latestSavedSession && ((mode === "work" && latestSavedSession.persona === "librarian") || (mode === "chat" && latestSavedSession.persona === "concierge"))) {
      latestSavedSession = null;
    }
    renderActiveTranscript();
  } catch (_) {
    appendMessage("Could not clear history.", "System", "notice");
  } finally {
    if (btn) btn.disabled = false;
  }
}
if ($("clearChatBtn")) $("clearChatBtn").onclick = clearActiveChat;

if ($("brandSetupBtn")) $("brandSetupBtn").onclick = () => window.LibrarySetup?.open();
if ($("openSetup")) $("openSetup").onclick = () => window.LibrarySetup?.open();
$("openMailbox").onclick = async () => {
  try {
    await Promise.all([fetchAllLetters(), fetchChangeRequests()]);
  } catch (_) {}
  renderedMailbox = "";
  renderMailbox();
  if (mailTab === "gmail" && window.LibraryGoogleAuth?.getState?.()?.hasToken) {
    fetchGmailMessages().catch(() => {});
  }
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
    if ($("mailComposeForm")) $("mailComposeForm").hidden = true;
    if ($("gmailComposeForm")) $("gmailComposeForm").hidden = true;
    chosenLetter = null;
    renderedMailbox = "";
    renderMailbox();
    if (mailTab === "gmail" && window.LibraryGoogleAuth?.getState?.()?.hasToken && !gmailMessages.length) {
      fetchGmailMessages().catch(() => {});
    } else if (mailTab === "requests") {
      fetchChangeRequests().then(() => {
        renderedMailbox = "";
        renderMailbox();
      }).catch(() => {});
    }
  };
});
$("toggleComposeMail").onclick = () => {
  if (mailTab === "gmail") {
    if (!window.LibraryGoogleAuth?.getState?.()?.hasToken) {
      renderGmailConnectPrompt();
      return;
    }
    const g = $("gmailComposeForm");
    if (g) {
      g.hidden = !g.hidden;
      if ($("mailComposeForm")) $("mailComposeForm").hidden = true;
      if (!g.hidden) $("gmailComposeTo").focus();
    }
    return;
  }
  const f = $("mailComposeForm");
  f.hidden = !f.hidden;
  if ($("gmailComposeForm")) $("gmailComposeForm").hidden = true;
  if (!f.hidden) $("newLetterSubject").focus();
};
$("cancelComposeMail").onclick = () => { $("mailComposeForm").hidden = true; };
$("mailComposeForm").onsubmit = sendNewLetter;
$("letterReplyForm").onsubmit = sendLetterReply;
$("archiveLetterBtn").onclick = archiveCurrentLetter;
$("restoreLetterBtn").onclick = restoreCurrentLetter;

if ($("cancelGmailCompose")) $("cancelGmailCompose").onclick = () => { $("gmailComposeForm").hidden = true; };
if ($("gmailComposeForm")) $("gmailComposeForm").onsubmit = sendGmailCompose;
if ($("gmailReplyForm")) $("gmailReplyForm").onsubmit = sendGmailReply;
if ($("gmailArchiveBtn")) $("gmailArchiveBtn").onclick = () => modifyCurrentGmail("archive");
if ($("gmailTrashBtn")) $("gmailTrashBtn").onclick = () => modifyCurrentGmail("trash");
if ($("gmailSearchBtn")) {
  $("gmailSearchBtn").onclick = () => {
    gmailSearchQuery = ($("gmailSearchInput")?.value || "").trim();
    fetchGmailMessages(gmailSearchQuery);
  };
}
if ($("gmailSearchInput")) {
  $("gmailSearchInput").onkeydown = (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      gmailSearchQuery = ($("gmailSearchInput")?.value || "").trim();
      fetchGmailMessages(gmailSearchQuery);
    }
  };
}
if ($("gmailRefreshBtn")) $("gmailRefreshBtn").onclick = () => fetchGmailMessages(gmailSearchQuery);
if ($("reqApproveBtn")) $("reqApproveBtn").onclick = () => decideCurrentRequest("approve");
if ($("reqRejectBtn")) $("reqRejectBtn").onclick = () => decideCurrentRequest("reject");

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
Promise.all([fetchAllLetters(), fetchChangeRequests()]).catch(() => {});
window.LibraryGoogleAuth?.init?.();
window.LibraryGoogleAuth?.onChange?.((snap) => {
  updateSetupButtonLabel(snap);
  if ($("mailbox")?.open && mailTab === "gmail") {
    renderedMailbox = "";
    renderMailbox();
    if (snap?.hasToken && !gmailMessages.length && !gmailLoading) {
      fetchGmailMessages(gmailSearchQuery).catch(() => {});
    }
  }
});
window.LibrarySetup?.init({
  onComplete: (status) => {
    loadSeparatedHistories();
    updateSetupButtonLabel(window.LibraryGoogleAuth?.getState?.(), status?.userName);
  },
});
window.refreshRoom = refreshRoom;
refreshRoom();
setInterval(refreshRoom, 3000);
