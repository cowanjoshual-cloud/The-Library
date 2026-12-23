/* desk/journal-atlas.js — Interactive SVG Memory Web, Routing Web, and Soul & Pulse Atlas */
(function () {
  "use strict";

  const SVG_NS = "http://www.w3.org/2000/svg";
  const STATE = {
    atlas: null,
    activeTab: "memory",
  };

  function el(tag, attrs = {}, parent = null) {
    const node = document.createElementNS(SVG_NS, tag);
    for (const [k, v] of Object.entries(attrs)) {
      node.setAttribute(k, String(v));
    }
    if (parent) parent.appendChild(node);
    return node;
  }

  function truncate(str, n) {
    const s = String(str || "").trim();
    return s.length > n ? s.slice(0, n - 1) + "…" : s;
  }

  async function loadAtlas() {
    try {
      const res = await fetch("/api/journal/atlas");
      if (!res.ok) throw new Error("atlas fetch failed");
      STATE.atlas = await res.json();
    } catch (_) {
      STATE.atlas = null;
    }
    renderActiveTab();
  }

  function switchTab(tab) {
    STATE.activeTab = tab;
    document.querySelectorAll("[data-journal-tab]").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.journalTab === tab);
    });
    const panes = {
      memory: document.getElementById("paneMemory"),
      routing: document.getElementById("paneRouting"),
      pulse: document.getElementById("panePulse"),
      reports: document.getElementById("paneReports"),
    };
    for (const [k, node] of Object.entries(panes)) {
      if (node) node.hidden = k !== tab;
    }
    renderActiveTab();
  }

  function renderActiveTab() {
    if (STATE.activeTab === "memory") renderMemoryWeb();
    else if (STATE.activeTab === "routing") renderRoutingWeb();
    else if (STATE.activeTab === "pulse") renderPulse();
  }

  // ------------------------------------------------------------------
  // 1. Memory Web (Interactive radial node-link graph)
  // ------------------------------------------------------------------
  function renderMemoryWeb() {
    const svg = document.getElementById("memoryGraphSvg");
    if (!svg) return;
    svg.replaceChildren();

    const atlas = STATE.atlas;
    const cx = 380;
    const cy = 220;

    // Subtle concentric ring guides (Tier 1 inner, Tier 2 middle, Tier 3 outer)
    for (const [r, label] of [[86, "Working"], [150, "Episodic & Folios"], [208, "Semantic Memory"]]) {
      el("circle", {
        cx, cy, r,
        fill: "none",
        stroke: "rgba(217, 172, 104, 0.14)",
        "stroke-dasharray": "4 6",
      }, svg);
      const t = el("text", {
        x: cx, y: cy - r + 13,
        "text-anchor": "middle",
        fill: "rgba(217, 172, 104, 0.55)",
        "font-size": "9.5",
        "font-family": "JetBrains Mono, monospace",
      }, svg);
      t.textContent = label;
    }

    const mem = atlas?.memory || {};
    const semanticRaw = Array.isArray(mem.semantic) ? mem.semantic : (Array.isArray(mem.claims) ? mem.claims : []);
    const episodicRaw = Array.isArray(mem.episodic) ? mem.episodic : (Array.isArray(mem.entries) ? mem.entries : []);
    const foliosRaw = Array.isArray(atlas?.folios) ? atlas.folios : [];
    const sessionsRaw = Array.isArray(atlas?.sessions) ? atlas.sessions : [];

    const nodes = [
      {
        id: "core_soul",
        label: "The Library",
        tier: "Core Identity",
        meta: "Always-reloaded Soul & Memory Anchor",
        body: atlas?.soulState
          ? `Location: ${atlas.soulState.location || "desk"}\nLast step: ${atlas.soulState.lastStep || "ready"}\nNext need: ${atlas.soulState.nextNeed || "awaiting prompt"}`
          : "All working traces, episodic folios, semantic claims, and permanently archived letters anchor here.",
        x: cx, y: cy, r: 26, color: "#d9ac68",
      },
    ];

    const edges = [];

    // Ring 1: Working traces / recent sessions
    const workingItems = sessionsRaw.slice(0, 6);
    workingItems.forEach((s, i) => {
      const ang = (Math.PI * 2 * i) / Math.max(1, workingItems.length) - Math.PI / 2;
      const id = `work_${s.id || i}`;
      nodes.push({
        id,
        label: truncate(s.userQuery || "Session", 16),
        tier: "Working Trace",
        meta: `${s.wavesRun || 1} wave(s) · ${s.totalHops || 0} hops · ${s.persona || "concierge"}`,
        body: s.finalAnswer || s.userQuery || "Active session trace.",
        x: cx + Math.cos(ang) * 86,
        y: cy + Math.sin(ang) * 86,
        r: 12,
        color: "#e6b974",
      });
      edges.push({ from: "core_soul", to: id, color: "rgba(230, 185, 116, 0.42)" });
    });

    // Ring 2: Episodic entries & folios
    const epiCombined = [
      ...episodicRaw.slice(0, 6).map((e) => ({
        title: e.title || e.summary || e.id || "Memory",
        kind: e.kind || "episodic",
        body: e.content || e.summary || "",
        meta: e.createdAt || e.created_at || "Episodic folio",
      })),
      ...foliosRaw.slice(0, 6).map((f) => ({
        title: f.title || f.id,
        kind: f.kind || "folio",
        body: `Stored folio (${f.kind || "note"}).\nUpdated: ${f.updated_at || ""}`,
        meta: `Folio · ${f.kind || "note"}`,
      })),
    ].slice(0, 10);

    epiCombined.forEach((e, i) => {
      const ang = (Math.PI * 2 * i) / Math.max(1, epiCombined.length) - Math.PI / 4;
      const id = `epi_${i}`;
      nodes.push({
        id,
        label: truncate(e.title, 15),
        tier: "Episodic / Folio",
        meta: e.meta,
        body: e.body || e.title,
        x: cx + Math.cos(ang) * 150,
        y: cy + Math.sin(ang) * 150,
        r: 10,
        color: "#6f9e81",
      });
      edges.push({
        from: workingItems.length ? `work_${workingItems[i % workingItems.length].id || (i % workingItems.length)}` : "core_soul",
        to: id,
        color: "rgba(111, 158, 129, 0.36)",
      });
    });

    // Ring 3: Semantic claims
    const semItems = semanticRaw.slice(0, 14);
    semItems.forEach((c, i) => {
      const ang = (Math.PI * 2 * i) / Math.max(1, semItems.length) + 0.18;
      const id = `sem_${i}`;
      const label = c.claimKey || c.key || c.topic || c.content || `Claim ${i + 1}`;
      nodes.push({
        id,
        label: truncate(label, 14),
        tier: "Semantic Memory",
        meta: `${c.kind || "fact"} · ${c.sourceRef || c.source || "verified"}`,
        body: c.content || c.text || String(label),
        x: cx + Math.cos(ang) * 204,
        y: cy + Math.sin(ang) * 204,
        r: 8.5,
        color: "#8ab8d0",
      });
      const target = epiCombined.length ? `epi_${i % epiCombined.length}` : "core_soul";
      edges.push({ from: target, to: id, color: "rgba(138, 184, 208, 0.32)" });
    });

    // Draw edges first
    const byId = new Map(nodes.map((n) => [n.id, n]));
    edges.forEach((edge) => {
      const a = byId.get(edge.from);
      const b = byId.get(edge.to);
      if (!a || !b) return;
      el("line", {
        x1: a.x, y1: a.y, x2: b.x, y2: b.y,
        stroke: edge.color,
        "stroke-width": 1.3,
      }, svg);
    });

    // Draw nodes
    nodes.forEach((n) => {
      const g = el("g", { class: "graph-node", tabindex: "0", role: "button", "aria-label": `${n.tier}: ${n.label}` }, svg);
      el("circle", {
        cx: n.x, cy: n.y, r: n.r,
        fill: n.color,
        stroke: "#0c1210",
        "stroke-width": 1.8,
      }, g);
      const lbl = el("text", {
        x: n.x, y: n.y + n.r + 12,
        "text-anchor": "middle",
        fill: "#f0e4cc",
        "font-size": n.id === "core_soul" ? "11.5" : "9.5",
        "font-family": n.id === "core_soul" ? "Cinzel, Georgia, serif" : "Cormorant Garamond, Georgia, serif",
      }, g);
      lbl.textContent = n.label;

      const show = () => {
        const title = document.getElementById("memInsTitle");
        const meta = document.getElementById("memInsMeta");
        const body = document.getElementById("memInsBody");
        if (title) title.textContent = n.label;
        if (meta) meta.textContent = `${n.tier} · ${n.meta}`;
        if (body) body.textContent = n.body;
      };
      g.addEventListener("click", show);
      g.addEventListener("keydown", (e) => {
        if (e.key === "Enter" || e.key === " ") { e.preventDefault(); show(); }
      });
    });

    if (nodes[0]) {
      const title = document.getElementById("memInsTitle");
      const meta = document.getElementById("memInsMeta");
      const body = document.getElementById("memInsBody");
      if (title) title.textContent = nodes[0].label;
      if (meta) meta.textContent = `${nodes[0].tier} · ${nodes[0].meta}`;
      if (body) body.textContent = nodes[0].body;
    }
  }

  // ------------------------------------------------------------------
  // 2. Routing Web (Chambers -> Planner -> Providers -> Rooms & Memory)
  // ------------------------------------------------------------------
  function renderRoutingWeb() {
    const svg = document.getElementById("routingGraphSvg");
    if (!svg) return;
    svg.replaceChildren();

    const atlas = STATE.atlas || {};
    const prov = atlas.providers || {};
    const ks = prov.keyStatus || {};
    const sessions = Array.isArray(atlas.sessions) ? atlas.sessions : [];

    const activeProviders = [
      { id: "p_google", label: "Google Gemini", active: Boolean(prov.geminiConfigured), detail: "Concierge Smart Router & free-tier pool." },
      { id: "p_local", label: "Local / Ollama", active: Boolean(prov.customModelUrl), detail: prov.customModelUrl || "No local URL configured yet in Setup." },
      { id: "p_nvidia", label: "NVIDIA NIM", active: Boolean(ks.nvidia), detail: "OpenAI-compatible developer credits." },
      { id: "p_openrouter", label: "OpenRouter", active: Boolean(ks.openrouter), detail: "Shared :free model pool." },
      { id: "p_groq", label: "Groq / Cerebras", active: Boolean(ks.groq || ks.cerebras), detail: "Ultra-fast inference lanes." },
      { id: "p_more", label: "Other Cloud", active: Boolean(ks.mistral || ks.deepseek || ks.huggingface || ks.together || ks.sambanova || ks.nous), detail: "Mistral, DeepSeek, HF, Together, SambaNova, Nous." },
    ];

    const col = {
      user: [{ id: "u_you", x: 70, y: 220, w: 96, h: 48, label: "You", meta: "Reading Room", body: "Prompts enter from Concierge, The Librarian, or the Camelot Round Table.", color: "#d9ac68" }],
      chambers: [
        { id: "c_concierge", x: 220, y: 110, w: 124, h: 44, label: "Concierge", meta: "Front Desk", body: "Routes directly through Google Gemini free-tier smart router.", color: "#e6b974" },
        { id: "c_librarian", x: 220, y: 220, w: 124, h: 44, label: "The Librarian", meta: "Workroom", body: `Primary model: ${prov.librarianModel || "default"}. Uses local/uncensored endpoint first when connected.`, color: "#6f9e81" },
        { id: "c_council", x: 220, y: 330, w: 124, h: 44, label: "The Council", meta: "Round Table", body: "Convenes Concierge, The Librarian, The Archivist, and The Sentinel in parallel.", color: "#c99557" },
      ],
      providers: activeProviders.map((p, i) => ({
        id: p.id,
        x: 430,
        y: 66 + i * 62,
        w: 142,
        h: 40,
        label: p.label,
        meta: p.active ? "Connected" : "Idle / unconfigured",
        body: p.detail,
        color: p.active ? "#8ab8d0" : "rgba(150, 145, 132, 0.35)",
      })),
      dest: [
        { id: "d_streams", x: 650, y: 140, w: 130, h: 48, label: "Atomic Streams", meta: `${sessions.length} saved session(s)`, body: "Uncapped hop-by-hop stateless room transitions with soft wave checkpoints.", color: "#d9ac68" },
        { id: "d_memory", x: 650, y: 295, w: 130, h: 48, label: "Memory Ledger", meta: `${atlas.letters?.archived || 0} archived letters`, body: "Semantic claims, folios, and permanently archived letters feed every future prompt.", color: "#6f9e81" },
      ],
    };

    const allNodes = [...col.user, ...col.chambers, ...col.providers, ...col.dest];
    const byId = new Map(allNodes.map((n) => [n.id, n]));

    const links = [
      ["u_you", "c_concierge", 0.65],
      ["u_you", "c_librarian", 0.65],
      ["u_you", "c_council", 0.5],
      ["c_concierge", "p_google", prov.geminiConfigured ? 0.85 : 0.25],
      ["c_librarian", "p_local", prov.customModelUrl ? 0.9 : 0.2],
      ["c_librarian", "p_nvidia", ks.nvidia ? 0.75 : 0.16],
      ["c_librarian", "p_openrouter", ks.openrouter ? 0.75 : 0.16],
      ["c_librarian", "p_groq", ks.groq || ks.cerebras ? 0.7 : 0.16],
      ["c_librarian", "p_more", activeProviders[5].active ? 0.7 : 0.16],
      ["c_council", "p_google", 0.4],
      ["c_council", "p_local", prov.customModelUrl ? 0.55 : 0.18],
      ...activeProviders.map((p) => [p.id, "d_streams", p.active ? 0.55 : 0.15]),
      ["d_streams", "d_memory", 0.8],
    ];

    links.forEach(([from, to, op]) => {
      const a = byId.get(from);
      const b = byId.get(to);
      if (!a || !b) return;
      const x1 = a.x + a.w / 2;
      const y1 = a.y;
      const x2 = b.x - b.w / 2;
      const y2 = b.y;
      const mx = (x1 + x2) / 2;
      const d = `M ${x1} ${y1} C ${mx} ${y1}, ${mx} ${y2}, ${x2} ${y2}`;
      el("path", {
        d,
        fill: "none",
        stroke: `rgba(217, 172, 104, ${op})`,
        "stroke-width": op > 0.6 ? 2 : 1.2,
      }, svg);
    });

    allNodes.forEach((n) => {
      const g = el("g", { class: "graph-node", tabindex: "0", role: "button", "aria-label": `${n.label}: ${n.meta}` }, svg);
      el("rect", {
        x: n.x - n.w / 2,
        y: n.y - n.h / 2,
        width: n.w,
        height: n.h,
        rx: 5,
        fill: "#111a16",
        stroke: n.color,
        "stroke-width": 1.4,
      }, g);
      const t = el("text", {
        x: n.x,
        y: n.y - 2,
        "text-anchor": "middle",
        fill: "#f3e8d2",
        "font-size": "11",
        "font-family": "Cinzel, Georgia, serif",
      }, g);
      t.textContent = n.label;
      const m = el("text", {
        x: n.x,
        y: n.y + 12,
        "text-anchor": "middle",
        fill: "#b6aa94",
        "font-size": "8.5",
        "font-family": "JetBrains Mono, monospace",
      }, g);
      m.textContent = truncate(n.meta, 20);

      const show = () => {
        const title = document.getElementById("routeInsTitle");
        const meta = document.getElementById("routeInsMeta");
        const body = document.getElementById("routeInsBody");
        if (title) title.textContent = n.label;
        if (meta) meta.textContent = n.meta;
        if (body) body.textContent = n.body;
      };
      g.addEventListener("click", show);
      g.addEventListener("keydown", (e) => {
        if (e.key === "Enter" || e.key === " ") { e.preventDefault(); show(); }
      });
    });

    const first = col.chambers[0];
    if (first) {
      const title = document.getElementById("routeInsTitle");
      const meta = document.getElementById("routeInsMeta");
      const body = document.getElementById("routeInsBody");
      if (title) title.textContent = first.label;
      if (meta) meta.textContent = first.meta;
      if (body) body.textContent = first.body;
    }
  }

  // ------------------------------------------------------------------
  // 3. Soul & Pulse (Chronological sessions, waves & permanent archive)
  // ------------------------------------------------------------------
  function renderPulse() {
    const grid = document.getElementById("pulseSummaryGrid");
    const list = document.getElementById("pulseTimeline");
    if (!grid || !list) return;

    const atlas = STATE.atlas || {};
    const sessions = Array.isArray(atlas.sessions) ? atlas.sessions : [];
    const totalHops = sessions.reduce((acc, s) => acc + (Number(s.totalHops) || 0), 0);
    const totalClaims = sessions.reduce((acc, s) => acc + (Number(s.totalRefinedClaims) || 0), 0);
    const archived = atlas.letters?.archived ?? 0;

    grid.innerHTML = `
      <div class="pulse-stat">
        <div class="pulse-stat-label">Multi-Stream Runs</div>
        <div class="pulse-stat-val">${sessions.length}</div>
      </div>
      <div class="pulse-stat">
        <div class="pulse-stat-label">Atomic Hops Recorded</div>
        <div class="pulse-stat-val">${totalHops}</div>
      </div>
      <div class="pulse-stat">
        <div class="pulse-stat-label">Claims Refined</div>
        <div class="pulse-stat-val">${totalClaims}</div>
      </div>
      <div class="pulse-stat">
        <div class="pulse-stat-label">Archived Letters</div>
        <div class="pulse-stat-val">${archived}</div>
      </div>
    `;

    list.replaceChildren();
    if (!sessions.length) {
      const empty = document.createElement("p");
      empty.className = "mail-empty";
      empty.textContent = "None";
      list.appendChild(empty);
      return;
    }

    sessions.slice(0, 12).forEach((s) => {
      const row = document.createElement("div");
      row.className = "pulse-row";
      const left = document.createElement("div");
      left.className = "pulse-row-title";
      left.textContent = truncate(s.userQuery || "Session", 72);
      const right = document.createElement("div");
      right.className = "pulse-row-meta";
      right.textContent = `${s.persona || "concierge"} · ${s.wavesRun || 0}w · ${s.totalHops || 0}h · ${s.totalRefinedClaims || 0} claims`;
      row.append(left, right);
      list.appendChild(row);
    });
  }

  function bind() {
    document.querySelectorAll("[data-journal-tab]").forEach((btn) => {
      btn.addEventListener("click", () => switchTab(btn.dataset.journalTab));
    });
    const refreshBtn = document.getElementById("refreshAtlasBtn");
    if (refreshBtn) refreshBtn.addEventListener("click", loadAtlas);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", bind);
  } else {
    bind();
  }

  window.LibraryAtlas = { load: loadAtlas, switchTab };
})();
