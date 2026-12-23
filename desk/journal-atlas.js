/* desk/journal-atlas.js — Interactive D3 Memory Network, Routing Web, and Soul & Pulse Atlas */
(function () {
  "use strict";

  const SVG_NS = "http://www.w3.org/2000/svg";
  const PREFERS_REDUCED = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  const NODE_STYLE = {
    anchor:  { color: "#d9ac68", stroke: "#f7dfb0", r: 22 },
    trace:   { color: "#e6b974", stroke: "#0b100e", r: 11.5 },
    folio:   { color: "#6f9e81", stroke: "#0b100e", r: 11 },
    claim:   { color: "#8ab8d0", stroke: "#0b100e", r: 9 },
    session: { color: "#c99557", stroke: "#0b100e", r: 12 },
    letter:  { color: "#d8cbb2", stroke: "#0b100e", r: 10 },
  };

  const LINK_STYLE = {
    anchored:       { stroke: "rgba(217, 172, 104, 0.22)", width: 1.0, dash: null, arrow: false, dist: 128 },
    produced_folio: { stroke: "rgba(230, 185, 116, 0.62)", width: 1.5, dash: null, arrow: true,  dist: 88 },
    distilled_from: { stroke: "rgba(111, 158, 129, 0.70)", width: 1.5, dash: null, arrow: true,  dist: 82 },
    sourced_from:   { stroke: "rgba(138, 184, 208, 0.68)", width: 1.4, dash: null, arrow: true,  dist: 82 },
    supersedes:     { stroke: "rgba(224, 134, 108, 0.80)", width: 1.6, dash: "4 3", arrow: true, dist: 72 },
    streamed_trace: { stroke: "rgba(201, 149, 87, 0.72)",  width: 1.5, dash: null, arrow: true,  dist: 86 },
    refined_claim:  { stroke: "rgba(138, 184, 208, 0.66)", width: 1.4, dash: null, arrow: true,  dist: 90 },
    replied_to:     { stroke: "rgba(216, 203, 178, 0.72)", width: 1.5, dash: null, arrow: true,  dist: 76 },
    related_topic:  { stroke: "rgba(217, 172, 104, 0.30)", width: 1.0, dash: "2 4", arrow: false, dist: 138 },
  };

  const STATE = {
    atlas: null,
    activeTab: "memory",
    filter: "all",
    search: "",
    showHistory: true,
    selectedId: "anchor:library",
    hoveredId: null,
    positions: new Map(), // preserve dragged/pinned coordinates across filter switches & refreshes
    pinnedIds: new Set(),
    // D3 runtime handles
    sim: null,
    svg: null,
    zoom: null,
    zoomLayer: null,
    width: 760,
    height: 460,
    currentNodes: [],
    currentLinks: [],
    resizeObserver: null,
    didInitialFit: false,
    selectedBgCandidateId: null,
    bgActionBusy: false,
    bgDiffCache: new Map(),
    bgDiffMode: "unified",
    bgDiffFileIndex: 0,
    bgDiffLoadingId: null,
  };

  function el(tag, attrs = {}, parent = null) {
    const node = document.createElementNS(SVG_NS, tag);
    for (const [k, v] of Object.entries(attrs)) {
      node.setAttribute(k, String(v));
    }
    if (parent) parent.appendChild(node);
    return node;
  }

  function h(tag, className = "", text = null) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== null && text !== undefined) node.textContent = String(text);
    return node;
  }

  function truncate(str, n) {
    const s = String(str || "").replace(/\s+/g, " ").trim();
    return s.length > n ? s.slice(0, n - 1) + "…" : s;
  }

  function formatTimestamp(ts) {
    if (!ts) return "";
    const d = new Date(ts);
    if (Number.isNaN(d.getTime())) return String(ts).slice(0, 19);
    try {
      return d.toLocaleString([], {
        month: "short",
        day: "numeric",
        hour: "2-digit",
        minute: "2-digit",
      });
    } catch (_) {
      return String(ts).slice(0, 16);
    }
  }

  function hexPath(r) {
    const pts = [];
    for (let i = 0; i < 6; i++) {
      const a = (Math.PI / 3) * i - Math.PI / 6;
      pts.push(`${(Math.cos(a) * r).toFixed(1)},${(Math.sin(a) * r).toFixed(1)}`);
    }
    return pts.join(" ");
  }

  function diamondPath(r) {
    const d = r * 1.18;
    return `0,${-d.toFixed(1)} ${d.toFixed(1)},0 0,${d.toFixed(1)} ${(-d).toFixed(1)},0`;
  }

  function nodeRadius(d) {
    const base = (NODE_STYLE[d.group] || NODE_STYLE.claim).r;
    const bonus = Math.min(6, Math.max(0, (Number(d.weight) || 1) - 1) * 2.2);
    return d.group === "anchor" ? base : base + bonus;
  }

  function endpointId(ref) {
    return ref && typeof ref === "object" ? ref.id : String(ref || "");
  }

  async function loadAtlas() {
    const statsEl = document.getElementById("graphStatsLine");
    if (statsEl && !STATE.atlas) statsEl.textContent = "Loading…";
    try {
      const res = await fetch("/api/journal/atlas");
      if (!res.ok) throw new Error("atlas fetch failed");
      STATE.atlas = await res.json();
    } catch (_) {
      STATE.atlas = null;
      if (statsEl) statsEl.textContent = "Failed to load";
    }
    renderActiveTab();
  }

  async function loadAtlasPreserveView() {
    try {
      const res = await fetch("/api/journal/atlas");
      if (!res.ok) throw new Error("atlas fetch failed");
      STATE.atlas = await res.json();
    } catch (_) {
      return;
    }
    if (STATE.activeTab === "memory") {
      requestAnimationFrame(() => renderMemoryNetwork({ preserveTransform: true }));
    } else {
      renderActiveTab();
    }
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
      bluegreen: document.getElementById("paneBlueGreen"),
    };
    for (const [k, node] of Object.entries(panes)) {
      if (node) node.hidden = k !== tab;
    }
    renderActiveTab();
  }

  function renderActiveTab() {
    if (STATE.activeTab === "memory") {
      requestAnimationFrame(() => renderMemoryNetwork());
    } else if (STATE.activeTab === "routing") {
      stopSimulation();
      renderRoutingWeb();
    } else if (STATE.activeTab === "pulse") {
      stopSimulation();
      renderPulse();
    } else if (STATE.activeTab === "bluegreen") {
      stopSimulation();
      renderBlueGreen();
    } else {
      stopSimulation();
    }
  }

  function stopSimulation() {
    if (STATE.sim) {
      STATE.sim.stop();
    }
  }

  // ------------------------------------------------------------------
  // Fallback graph builder if server ever omits .graph
  // ------------------------------------------------------------------
  function getGraphData() {
    const atlas = STATE.atlas || {};
    if (atlas.graph && Array.isArray(atlas.graph.nodes) && Array.isArray(atlas.graph.links)) {
      return atlas.graph;
    }
    const mem = atlas.memory || {};
    const nodes = [
      {
        id: "anchor:library",
        rawId: "core_soul",
        group: "anchor",
        label: "The Library",
        tierLabel: "Core Anchor",
        meta: `${mem.tier1WorkingCount || 0} traces · ${mem.tier2FoliosCount || 0} folios · ${mem.tier3ClaimsCount || 0} claims`,
        status: "active",
        timestamp: "",
        body: "Always-reloaded Soul & Memory Anchor.",
        weight: 4,
      },
    ];
    const links = [];
    const folios = Array.isArray(atlas.folios) ? atlas.folios : [];
    folios.slice(0, 16).forEach((f) => {
      const id = `folio:${f.id}`;
      nodes.push({
        id,
        rawId: f.id,
        group: "folio",
        label: truncate(f.title || f.id, 24),
        tierLabel: "Episodic Folio",
        meta: f.updated_at || f.kind || "folio",
        status: f.kind || "closed",
        timestamp: f.updated_at || "",
        body: f.title || f.id,
        weight: 1.2,
      });
      links.push({ source: "anchor:library", target: id, relation: "anchored", label: "memory", weight: 1 });
    });
    const claims = Array.isArray(mem.recentClaims) ? mem.recentClaims : [];
    claims.forEach((c) => {
      const id = `claim:${c.id}`;
      nodes.push({
        id,
        rawId: c.id,
        group: "claim",
        label: truncate(c.claim_key || c.content, 24),
        tierLabel: "Semantic Claim",
        meta: `${c.kind || "fact"} · ${c.status || "active"}`,
        status: c.status || "active",
        timestamp: c.at || "",
        body: c.content || "",
        weight: 1.1,
      });
      const target = c.entry_id && nodes.some((n) => n.id === `folio:${c.entry_id}`) ? `folio:${c.entry_id}` : "anchor:library";
      links.push({ source: id, target, relation: target === "anchor:library" ? "anchored" : "distilled_from", label: target === "anchor:library" ? "memory" : "distilled from", weight: 1.4 });
    });
    return {
      nodes,
      links,
      stats: {
        totalNodes: nodes.length,
        totalLinks: links.length,
        totalStoredFolios: folios.length,
        totalStoredClaims: claims.length,
        collapsedSeedFolios: 0,
      },
    };
  }

  function filterGraph(raw) {
    const q = STATE.search.trim().toLowerCase();
    const visibleIds = new Set();
    const baseNodes = raw.nodes.filter((n) => {
      if (!STATE.showHistory && n.superseded) return false;
      return true;
    });

    const matchesFilter = (n) => {
      if (n.group === "anchor") return true;
      if (STATE.filter !== "all" && n.group !== STATE.filter) return false;
      if (!q) return true;
      const hay = `${n.label} ${n.rawId} ${n.tierLabel} ${n.meta} ${n.claimKey || ""} ${n.persona || ""} ${n.model || ""} ${n.body}`.toLowerCase();
      return hay.includes(q);
    };

    const matched = baseNodes.filter(matchesFilter);
    const nonAnchorMatches = matched.filter((n) => n.group !== "anchor");

    // If filtering/searching yields matches, keep matched nodes + anchor for context
    if (STATE.filter !== "all" || q) {
      if (q && nonAnchorMatches.length === 0) {
        return { nodes: [], links: [] };
      }
      matched.forEach((n) => visibleIds.add(n.id));
    } else {
      baseNodes.forEach((n) => visibleIds.add(n.id));
    }

    const filteredLinks = raw.links.filter((l) => {
      const s = endpointId(l.source);
      const t = endpointId(l.target);
      return visibleIds.has(s) && visibleIds.has(t);
    });

    // Shallow clone nodes/links so D3 mutating coordinates doesn't corrupt raw STATE.atlas
    const nodes = baseNodes
      .filter((n) => visibleIds.has(n.id))
      .map((n) => {
        const saved = STATE.positions.get(n.id);
        const clone = { ...n };
        if (saved) {
          clone.x = saved.x;
          clone.y = saved.y;
          if (STATE.pinnedIds.has(n.id)) {
            clone.fx = saved.x;
            clone.fy = saved.y;
          }
        } else if (n.group === "anchor") {
          clone.x = STATE.width / 2;
          clone.y = STATE.height / 2;
        }
        return clone;
      });

    const links = filteredLinks.map((l) => ({
      ...l,
      source: endpointId(l.source),
      target: endpointId(l.target),
    }));

    return { nodes, links };
  }

  function ensureCanvasSize() {
    const wrap = document.getElementById("memoryCanvasWrap");
    if (!wrap) return false;
    const rect = wrap.getBoundingClientRect();
    if (rect.width < 40 || rect.height < 40) return false;
    STATE.width = Math.round(rect.width);
    STATE.height = Math.round(rect.height);
    return true;
  }

  function buildAdjacency(links) {
    const map = new Map();
    for (const l of links) {
      const s = endpointId(l.source);
      const t = endpointId(l.target);
      if (!map.has(s)) map.set(s, []);
      if (!map.has(t)) map.set(t, []);
      map.get(s).push({ id: t, relation: l.relation, label: l.label, direction: "out" });
      map.get(t).push({ id: s, relation: l.relation, label: l.label, direction: "in" });
    }
    return map;
  }

  function updateInspector(node) {
    const titleEl = document.getElementById("memInsTitle");
    const metaEl = document.getElementById("memInsMeta");
    const idEl = document.getElementById("memInsId");
    const bodyEl = document.getElementById("memInsBody");
    const extrasEl = document.getElementById("memInsExtras");
    if (!titleEl || !metaEl || !bodyEl || !extrasEl) return;

    if (!node) {
      titleEl.textContent = "Memory Network";
      metaEl.textContent = "Select a node to inspect provenance and links";
      if (idEl) idEl.hidden = true;
      bodyEl.textContent = "Drag nodes to arrange clusters, scroll to zoom, or click any connected link in this panel to jump across the graph.";
      extrasEl.replaceChildren();
      return;
    }

    titleEl.textContent = node.label || node.rawId;
    const metaBits = [node.tierLabel || node.group];
    if (node.meta) metaBits.push(node.meta);
    if (node.timestamp) metaBits.push(formatTimestamp(node.timestamp));
    metaEl.textContent = metaBits.join(" · ");

    if (idEl) {
      idEl.hidden = false;
      idEl.textContent = node.rawId;
    }

    bodyEl.textContent = node.body || "";
    extrasEl.replaceChildren();

    // Claim / Memory quantitative attributes + live Pin & Status controls
    if (node.group === "claim") {
      const sec = h("div", "ins-section");
      sec.appendChild(h("div", "ins-heading", "Claim Ledger"));
      const bits = [];
      if (node.claimKey) bits.push(`Key: ${node.claimKey}`);
      if (node.status) bits.push(`Status: ${node.status}`);
      if (typeof node.activation === "number") bits.push(`Activation: ${node.activation.toFixed(2)}`);
      if (typeof node.qualityScore === "number") bits.push(`Quality: ${node.qualityScore.toFixed(2)}`);
      if (typeof node.recallCount === "number") bits.push(`Recalls: ${node.recallCount}`);
      if (node.pinned) bits.push("Pinned");
      sec.appendChild(h("div", "ins-kv", bits.join(" · ")));

      const row = h("div", "ins-actions-row");
      const statusMsg = h("div", "ins-status-msg", "");
      const pinBtn = h("button", "ins-action-btn", node.pinned ? "Unpin Claim" : "Pin Claim");
      pinBtn.type = "button";
      pinBtn.setAttribute("aria-pressed", node.pinned ? "true" : "false");

      const statusSelect = h("select", "ins-select");
      statusSelect.setAttribute("aria-label", "Claim status");
      ["active", "candidate", "needs_review", "superseded", "retracted"].forEach((st) => {
        const opt = h("option", "", st);
        opt.value = st;
        if ((node.status || "active") === st) opt.selected = true;
        statusSelect.appendChild(opt);
      });

      pinBtn.addEventListener("click", async () => {
        pinBtn.disabled = true;
        statusSelect.disabled = true;
        statusMsg.textContent = "Saving pin…";
        try {
          const res = await fetch(`/api/memory/claims/${encodeURIComponent(node.rawId)}/pin`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
          });
          const data = await res.json().catch(() => ({}));
          if (!res.ok) throw new Error(data.error || "Pin failed");
          await loadAtlasPreserveView();
        } catch (err) {
          pinBtn.disabled = false;
          statusSelect.disabled = false;
          statusMsg.textContent = err instanceof Error ? err.message : "Pin failed";
        }
      });

      statusSelect.addEventListener("change", async () => {
        const nextStatus = statusSelect.value;
        pinBtn.disabled = true;
        statusSelect.disabled = true;
        statusMsg.textContent = "Updating status…";
        try {
          const res = await fetch(`/api/memory/claims/${encodeURIComponent(node.rawId)}`, {
            method: "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ status: nextStatus }),
          });
          const data = await res.json().catch(() => ({}));
          if (!res.ok) throw new Error(data.error || "Status update failed");
          if (nextStatus === "superseded" && !STATE.showHistory) {
            STATE.showHistory = true;
            const histBtn = document.getElementById("graphHistoryToggle");
            if (histBtn) {
              histBtn.classList.add("active");
              histBtn.setAttribute("aria-pressed", "true");
            }
          }
          await loadAtlasPreserveView();
        } catch (err) {
          pinBtn.disabled = false;
          statusSelect.disabled = false;
          statusMsg.textContent = err instanceof Error ? err.message : "Status update failed";
        }
      });

      row.appendChild(pinBtn);
      row.appendChild(statusSelect);
      sec.appendChild(row);
      sec.appendChild(statusMsg);
      extrasEl.appendChild(sec);
    }

    // Source Provenance jump targets (Trace / Folio)
    const rawNodes = getGraphData().nodes || [];
    const rawById = new Map(rawNodes.map((n) => [n.id, n]));
    const jumpTargets = [];
    const seenJumpIds = new Set([node.id]);
    [
      ["Source Trace", node.sourceTraceId],
      ["Source Folio", node.sourceFolioId],
      ["Produced Folio", node.producedFolioId],
    ].forEach(([kindLabel, tid]) => {
      if (!tid || seenJumpIds.has(tid)) return;
      const targetNode = rawById.get(tid);
      if (!targetNode) return;
      seenJumpIds.add(tid);
      jumpTargets.push({ kindLabel, targetNode });
    });

    if (jumpTargets.length) {
      const sec = h("div", "ins-section");
      sec.appendChild(h("div", "ins-heading", "Source Provenance"));
      jumpTargets.forEach(({ kindLabel, targetNode }) => {
        const btn = h("button", "ins-jump-btn");
        btn.type = "button";
        btn.appendChild(document.createTextNode(`${kindLabel}: ${truncate(targetNode.label || targetNode.rawId, 24)}`));
        btn.appendChild(h("span", "", "Jump →"));
        btn.addEventListener("click", () => jumpToNode(targetNode.id));
        sec.appendChild(btn);
      });
      extrasEl.appendChild(sec);
    }

    // Atomic steps for traces & folios
    if (Array.isArray(node.steps) && node.steps.length) {
      const sec = h("div", "ins-section");
      sec.appendChild(h("div", "ins-heading", `Recorded Steps (${node.steps.length})`));
      node.steps.slice(0, 12).forEach((s) => {
        const row = h("div", "ins-step-row");
        const head = h("strong", "", `#${s.index} ${s.panel}.${s.action}`);
        row.appendChild(head);
        if (s.snippet) row.appendChild(document.createTextNode(` — ${truncate(s.snippet, 120)}`));
        sec.appendChild(row);
      });
      extrasEl.appendChild(sec);
    }

    // Distilled facts for traces
    if (Array.isArray(node.distilledFacts) && node.distilledFacts.length) {
      const sec = h("div", "ins-section");
      sec.appendChild(h("div", "ins-heading", `Distilled Facts (${node.distilledFacts.length})`));
      node.distilledFacts.slice(0, 8).forEach((fact) => {
        sec.appendChild(h("div", "ins-step-row", truncate(fact, 160)));
      });
      extrasEl.appendChild(sec);
    }

    // Collapsed welcome seed IDs (zero hidden data)
    if (Array.isArray(node.duplicateIds) && node.duplicateIds.length > 1) {
      const sec = h("div", "ins-section");
      sec.appendChild(h("div", "ins-heading", `Preserved Seed IDs (${node.duplicateIds.length})`));
      sec.appendChild(h("div", "ins-kv", node.duplicateIds.slice(0, 16).join("\n")));
      if (node.duplicateIds.length > 16) {
        sec.appendChild(h("div", "ins-kv", `…and ${node.duplicateIds.length - 16} more stored in disk ledger`));
      }
      extrasEl.appendChild(sec);
    }

    // Connected memory neighbors (clickable to fly & focus)
    const adj = buildAdjacency(STATE.currentLinks);
    const byId = new Map(STATE.currentNodes.map((n) => [n.id, n]));
    const neighbors = (adj.get(node.id) || [])
      .map((edge) => ({ edge, node: byId.get(edge.id) }))
      .filter((x) => x.node)
      .slice(0, 18);

    if (neighbors.length) {
      const sec = h("div", "ins-section");
      sec.appendChild(h("div", "ins-heading", `Connected Memory (${neighbors.length})`));
      neighbors.forEach(({ edge, node: nb }) => {
        const btn = h("button", "ins-neighbor-btn");
        btn.type = "button";
        btn.appendChild(h("strong", "", nb.label));
        const arrow = edge.direction === "out" ? "→" : "←";
        btn.appendChild(h("span", "", `${arrow} ${edge.label || edge.relation} · ${nb.tierLabel}`));
        btn.addEventListener("click", () => focusNode(nb.id));
        sec.appendChild(btn);
      });
      extrasEl.appendChild(sec);
    }
  }

  function jumpToNode(targetId) {
    if (!targetId) return;
    if (STATE.activeTab !== "memory") {
      switchTab("memory");
    }
    const alreadyVisible = STATE.currentNodes.some((n) => n.id === targetId);
    if (!alreadyVisible) {
      const rawNodes = getGraphData().nodes || [];
      const rawTarget = rawNodes.find((n) => n.id === targetId);
      if (!rawTarget) return;

      if (rawTarget.superseded && !STATE.showHistory) {
        STATE.showHistory = true;
        const histBtn = document.getElementById("graphHistoryToggle");
        if (histBtn) {
          histBtn.classList.add("active");
          histBtn.setAttribute("aria-pressed", "true");
        }
      }
      if (STATE.filter !== "all") {
        STATE.filter = "all";
        document.querySelectorAll("[data-graph-filter]").forEach((b) => {
          b.classList.toggle("active", b.dataset.graphFilter === "all");
        });
      }
      if (STATE.search) {
        STATE.search = "";
        const searchInput = document.getElementById("graphSearchInput");
        if (searchInput) searchInput.value = "";
      }
      STATE.selectedId = targetId;
      renderMemoryNetwork({ preserveTransform: true });
    }
    focusNode(targetId);
  }

  function focusNode(nodeId) {
    const target = STATE.currentNodes.find((n) => n.id === nodeId);
    if (!target) return;
    STATE.selectedId = nodeId;
    applyHighlight();
    updateInspector(target);
    if (STATE.svg && STATE.zoom && typeof target.x === "number" && typeof target.y === "number" && window.d3) {
      const d3 = window.d3;
      const cur = d3.zoomTransform(STATE.svg.node());
      const k = Math.max(cur.k, 1.05);
      const tx = STATE.width / 2 - target.x * k;
      const ty = STATE.height / 2 - target.y * k;
      const t = d3.zoomIdentity.translate(tx, ty).scale(k);
      if (PREFERS_REDUCED) STATE.svg.call(STATE.zoom.transform, t);
      else STATE.svg.transition().duration(320).call(STATE.zoom.transform, t);
    }
  }

  function fitGraphToView(immediate = false) {
    if (!window.d3 || !STATE.svg || !STATE.zoom || !STATE.currentNodes.length) return;
    const d3 = window.d3;
    let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
    for (const n of STATE.currentNodes) {
      const x = typeof n.x === "number" ? n.x : STATE.width / 2;
      const y = typeof n.y === "number" ? n.y : STATE.height / 2;
      const pad = nodeRadius(n) + 28;
      if (x - pad < minX) minX = x - pad;
      if (x + pad > maxX) maxX = x + pad;
      if (y - pad < minY) minY = y - pad;
      if (y + pad > maxY) maxY = y + pad;
    }
    const gw = Math.max(120, maxX - minX);
    const gh = Math.max(120, maxY - minY);
    const scale = Math.max(0.32, Math.min(1.5, Math.min((STATE.width - 48) / gw, (STATE.height - 64) / gh)));
    const cx = (minX + maxX) / 2;
    const cy = (minY + maxY) / 2;
    const transform = d3.zoomIdentity
      .translate(STATE.width / 2 - cx * scale, STATE.height / 2 - cy * scale - 6)
      .scale(scale);

    if (immediate || PREFERS_REDUCED) {
      STATE.svg.call(STATE.zoom.transform, transform);
    } else {
      STATE.svg.transition().duration(320).call(STATE.zoom.transform, transform);
    }
  }

  function applyHighlight() {
    if (!STATE.zoomLayer) return;
    const activeId = STATE.hoveredId || (STATE.selectedId !== "anchor:library" ? STATE.selectedId : null);
    const adj = buildAdjacency(STATE.currentLinks);
    const neighborSet = new Set();
    if (activeId) {
      neighborSet.add(activeId);
      for (const e of adj.get(activeId) || []) neighborSet.add(e.id);
    }

    STATE.zoomLayer.selectAll(".d3-node")
      .classed("is-selected", (d) => d.id === STATE.selectedId)
      .classed("is-pinned", (d) => STATE.pinnedIds.has(d.id))
      .classed("is-dimmed", (d) => Boolean(activeId) && !neighborSet.has(d.id));

    STATE.zoomLayer.selectAll(".d3-link")
      .classed("is-dimmed", (d) => {
        if (!activeId) return false;
        return endpointId(d.source) !== activeId && endpointId(d.target) !== activeId;
      })
      .classed("is-highlight", (d) => {
        if (!activeId) return false;
        return endpointId(d.source) === activeId || endpointId(d.target) === activeId;
      });

    STATE.zoomLayer.selectAll(".d3-edge-label")
      .classed("is-highlight", (d) => {
        if (!activeId || d.relation === "anchored") return false;
        return endpointId(d.source) === activeId || endpointId(d.target) === activeId;
      });
  }

  function showTooltip(event, d) {
    const tip = document.getElementById("graphTooltip");
    const wrap = document.getElementById("memoryCanvasWrap");
    if (!tip || !wrap) return;
    const adj = buildAdjacency(STATE.currentLinks);
    const deg = (adj.get(d.id) || []).length;

    tip.replaceChildren();
    tip.appendChild(h("strong", "", d.label));
    tip.appendChild(h("span", "", `${d.tierLabel} · ${deg} link${deg === 1 ? "" : "s"}`));
    if (d.meta) tip.appendChild(h("span", "", truncate(d.meta, 46)));
    tip.hidden = false;

    const rect = wrap.getBoundingClientRect();
    let x = event.clientX - rect.left + 14;
    let y = event.clientY - rect.top - 12;
    const tw = tip.offsetWidth || 180;
    const th = tip.offsetHeight || 48;
    if (x + tw > rect.width - 10) x = event.clientX - rect.left - tw - 14;
    if (y + th > rect.height - 34) y = rect.height - th - 36;
    if (y < 8) y = 8;
    if (x < 8) x = 8;
    tip.style.transform = `translate3d(${Math.round(x)}px, ${Math.round(y)}px, 0)`;
  }

  function hideTooltip() {
    const tip = document.getElementById("graphTooltip");
    if (tip) tip.hidden = true;
  }

  // ------------------------------------------------------------------
  // 1. Interactive D3 Force-Directed Memory Network
  // ------------------------------------------------------------------
  function renderMemoryNetwork(opts = {}) {
    const svgEl = document.getElementById("memoryGraphSvg");
    const statsEl = document.getElementById("graphStatsLine");
    const emptyEl = document.getElementById("graphEmptyState");
    if (!svgEl) return;

    const d3 = window.d3;
    if (!d3) {
      if (statsEl) statsEl.textContent = "D3 library unavailable";
      if (emptyEl) {
        emptyEl.hidden = false;
        emptyEl.textContent = "D3 visualization bundle failed to load.";
      }
      return;
    }

    const prevTransform =
      opts.preserveTransform && STATE.didInitialFit && STATE.svg
        ? d3.zoomTransform(svgEl)
        : null;

    // Wait for modal layout dimensions if dialog is still opening
    ensureCanvasSize();
    const width = STATE.width;
    const height = STATE.height;

    const raw = getGraphData();
    const { nodes, links } = filterGraph(raw);
    STATE.currentNodes = nodes;
    STATE.currentLinks = links;

    const storedFolios = raw.stats?.totalStoredFolios ?? 0;
    const storedClaims = raw.stats?.totalStoredClaims ?? 0;
    const collapsed = raw.stats?.collapsedSeedFolios ?? 0;
    if (statsEl) {
      const bits = [`${nodes.length} nodes`, `${links.length} links`];
      if (collapsed > 0) bits.push(`${storedFolios} folios (${collapsed} seed grouped)`);
      else if (storedFolios > 0) bits.push(`${storedFolios} folios`);
      if (storedClaims > 0) bits.push(`${storedClaims} claims`);
      statsEl.textContent = bits.join(" · ");
    }

    if (emptyEl) emptyEl.hidden = nodes.length > 0;

    stopSimulation();
    hideTooltip();

    const svg = d3.select(svgEl);
    svg.selectAll("*").remove();
    svg.attr("viewBox", `0 0 ${width} ${height}`);

    // Arrowhead markers per directed relation type
    const defs = svg.append("defs");
    const markerDefs = [
      ["produced_folio", "rgba(230, 185, 116, 0.78)"],
      ["distilled_from", "rgba(111, 158, 129, 0.85)"],
      ["sourced_from",   "rgba(138, 184, 208, 0.82)"],
      ["supersedes",     "rgba(224, 134, 108, 0.92)"],
      ["streamed_trace", "rgba(201, 149, 87, 0.82)"],
      ["refined_claim",  "rgba(138, 184, 208, 0.82)"],
      ["replied_to",     "rgba(216, 203, 178, 0.85)"],
    ];
    for (const [rel, color] of markerDefs) {
      defs.append("marker")
        .attr("id", `arrow-${rel}`)
        .attr("viewBox", "0 -4 8 8")
        .attr("refX", 7)
        .attr("refY", 0)
        .attr("markerWidth", 5.5)
        .attr("markerHeight", 5.5)
        .attr("orient", "auto")
        .append("path")
        .attr("d", "M0,-3.2L7.2,0L0,3.2Z")
        .attr("fill", color);
    }

    const aura = defs.append("radialGradient")
      .attr("id", "anchorAura")
      .attr("cx", "50%").attr("cy", "50%").attr("r", "50%");
    aura.append("stop").attr("offset", "0%").attr("stop-color", "#d9ac68").attr("stop-opacity", 0.34);
    aura.append("stop").attr("offset", "100%").attr("stop-color", "#d9ac68").attr("stop-opacity", 0);

    const zoomLayer = svg.append("g").attr("class", "d3-zoom-layer");
    const zoom = d3.zoom()
      .scaleExtent([0.28, 3.6])
      .on("zoom", (event) => {
        zoomLayer.attr("transform", event.transform);
      });

    svg.call(zoom)
      .on("dblclick.zoom", () => fitGraphToView(false))
      .on("click", (event) => {
        if (event.target === svgEl) {
          STATE.selectedId = "anchor:library";
          applyHighlight();
          const anchor = STATE.currentNodes.find((n) => n.id === "anchor:library") || null;
          updateInspector(anchor);
        }
      });

    STATE.svg = svg;
    STATE.zoom = zoom;
    STATE.zoomLayer = zoomLayer;

    if (!nodes.length) {
      updateInspector(null);
      return;
    }

    // Layers: edges -> edge labels -> nodes
    const linkGroup = zoomLayer.append("g").attr("class", "d3-links");
    const labelGroup = zoomLayer.append("g").attr("class", "d3-edge-labels");
    const nodeGroup = zoomLayer.append("g").attr("class", "d3-nodes");

    const linkSel = linkGroup.selectAll("line")
      .data(links)
      .join("line")
      .attr("class", "d3-link")
      .attr("stroke", (d) => (LINK_STYLE[d.relation] || LINK_STYLE.anchored).stroke)
      .attr("stroke-width", (d) => (LINK_STYLE[d.relation] || LINK_STYLE.anchored).width)
      .attr("stroke-dasharray", (d) => (LINK_STYLE[d.relation] || LINK_STYLE.anchored).dash)
      .attr("marker-end", (d) => (LINK_STYLE[d.relation]?.arrow ? `url(#arrow-${d.relation})` : null));

    const edgeLabelSel = labelGroup.selectAll("text")
      .data(links)
      .join("text")
      .attr("class", "d3-edge-label")
      .attr("text-anchor", "middle")
      .text((d) => (d.relation === "anchored" ? "" : d.label || d.relation));

    const nodeSel = nodeGroup.selectAll("g")
      .data(nodes, (d) => d.id)
      .join("g")
      .attr("class", "d3-node")
      .attr("tabindex", 0)
      .attr("role", "button")
      .attr("aria-label", (d) => `${d.tierLabel}: ${d.label}`);

    // Draw distinct geometric shapes per memory tier (non-hue-only coding)
    nodeSel.each(function (d) {
      const g = d3.select(this);
      const st = NODE_STYLE[d.group] || NODE_STYLE.claim;
      const r = nodeRadius(d);
      const fillColor = d.superseded ? "#596a73" : st.color;

      // Selection halo ring
      g.append("circle")
        .attr("class", "node-select-ring")
        .attr("r", r + 6)
        .attr("fill", "none")
        .attr("stroke", "#f0cf93")
        .attr("stroke-width", 1.5)
        .attr("stroke-dasharray", d.superseded ? "3 2" : null)
        .attr("opacity", 0);

      if (d.group === "anchor") {
        g.append("circle")
          .attr("r", r + 24)
          .attr("fill", "url(#anchorAura)")
          .attr("pointer-events", "none");
        g.append("circle")
          .attr("r", r + 3.5)
          .attr("fill", "none")
          .attr("stroke", "rgba(240, 207, 147, 0.45)")
          .attr("stroke-width", 1);
        g.append("circle")
          .attr("class", "node-shape")
          .attr("r", r)
          .attr("fill", fillColor)
          .attr("stroke", st.stroke)
          .attr("stroke-width", 1.6);
      } else if (d.group === "trace") {
        g.append("polygon")
          .attr("class", "node-shape")
          .attr("points", diamondPath(r))
          .attr("fill", fillColor)
          .attr("stroke", st.stroke)
          .attr("stroke-width", 1.6);
      } else if (d.group === "folio") {
        g.append("rect")
          .attr("class", "node-shape")
          .attr("x", -r * 0.92)
          .attr("y", -r * 0.92)
          .attr("width", r * 1.84)
          .attr("height", r * 1.84)
          .attr("rx", 3.5)
          .attr("fill", fillColor)
          .attr("stroke", d.duplicateCount > 1 ? "#f0cf93" : st.stroke)
          .attr("stroke-width", d.duplicateCount > 1 ? 1.8 : 1.5);
      } else if (d.group === "session") {
        g.append("polygon")
          .attr("class", "node-shape")
          .attr("points", hexPath(r * 1.05))
          .attr("fill", fillColor)
          .attr("stroke", st.stroke)
          .attr("stroke-width", 1.6);
      } else if (d.group === "letter") {
        const w = r * 2.15;
        const hh = r * 1.48;
        g.append("rect")
          .attr("class", "node-shape")
          .attr("x", -w / 2)
          .attr("y", -hh / 2)
          .attr("width", w)
          .attr("height", hh)
          .attr("rx", 2)
          .attr("fill", fillColor)
          .attr("stroke", st.stroke)
          .attr("stroke-width", 1.4);
        g.append("path")
          .attr("d", `M${-w / 2 + 1.5},${-hh / 2 + 1.5} L0,1.5 L${w / 2 - 1.5},${-hh / 2 + 1.5}`)
          .attr("fill", "none")
          .attr("stroke", "#4f4638")
          .attr("stroke-width", 1.1)
          .attr("pointer-events", "none");
      } else {
        // Semantic claim circle (visual coding per status + gold halo if pinned)
        let claimFill = fillColor;
        let claimDash = d.superseded ? "3 2" : null;
        if (d.status === "retracted") {
          claimFill = "#6c5656";
          claimDash = "2 2";
        } else if (d.status === "needs_review") {
          claimFill = "#e0a960";
        } else if (d.status === "candidate") {
          claimFill = "#7ea6b8";
        }
        g.append("circle")
          .attr("class", "node-shape")
          .attr("r", r)
          .attr("fill", claimFill)
          .attr("stroke", d.pinned ? "#f0cf93" : st.stroke)
          .attr("stroke-width", d.pinned ? 2.2 : 1.5)
          .attr("stroke-dasharray", claimDash);
      }

      // Subtle pin indicator dot for manually dragged nodes
      g.append("circle")
        .attr("class", "node-pin-mark")
        .attr("cx", r * 0.72)
        .attr("cy", -r * 0.72)
        .attr("r", 2.6)
        .attr("fill", "#f0cf93")
        .attr("stroke", "#0b100e")
        .attr("stroke-width", 0.9)
        .attr("opacity", 0);

      // Node label
      g.append("text")
        .attr("y", r + (d.group === "anchor" ? 15 : 13))
        .attr("text-anchor", "middle")
        .attr("fill", d.superseded ? "#9ba5aa" : "#f0e4cc")
        .attr("font-size", d.group === "anchor" ? "11.5px" : "9.5px")
        .attr("font-family", d.group === "anchor" ? "Cinzel, Georgia, serif" : "Cormorant Garamond, Georgia, serif")
        .attr("paint-order", "stroke")
        .attr("stroke", "#090e0c")
        .attr("stroke-width", "3px")
        .attr("stroke-linejoin", "round")
        .attr("pointer-events", "none")
        .text(truncate(d.label, d.group === "anchor" ? 20 : 22));
    });

    // Interactions: hover spotlight, click select, keyboard select, dblclick unpin
    nodeSel
      .on("pointerenter", (event, d) => {
        STATE.hoveredId = d.id;
        applyHighlight();
        showTooltip(event, d);
      })
      .on("pointermove", (event, d) => {
        if (STATE.hoveredId === d.id) showTooltip(event, d);
      })
      .on("pointerleave", () => {
        STATE.hoveredId = null;
        applyHighlight();
        hideTooltip();
      })
      .on("click", (event, d) => {
        event.stopPropagation();
        STATE.selectedId = d.id;
        applyHighlight();
        updateInspector(d);
      })
      .on("dblclick", (event, d) => {
        event.stopPropagation();
        d.fx = null;
        d.fy = null;
        STATE.pinnedIds.delete(d.id);
        applyHighlight();
        if (STATE.sim) STATE.sim.alphaTarget(0.18).restart();
        setTimeout(() => { if (STATE.sim) STATE.sim.alphaTarget(0); }, 250);
      })
      .on("keydown", (event, d) => {
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          STATE.selectedId = d.id;
          applyHighlight();
          updateInspector(d);
        }
      });

    // Force simulation tuned for crisp archival constellation spacing
    const sim = d3.forceSimulation(nodes)
      .force(
        "link",
        d3.forceLink(links)
          .id((d) => d.id)
          .distance((l) => (LINK_STYLE[l.relation] || LINK_STYLE.anchored).dist)
          .strength((l) => (l.relation === "related_topic" ? 0.16 : l.relation === "anchored" ? 0.25 : 0.65))
      )
      .force("charge", d3.forceManyBody().strength((d) => (d.group === "anchor" ? -520 : -240)))
      .force("collide", d3.forceCollide().radius((d) => nodeRadius(d) + 22).iterations(2))
      .force("x", d3.forceX(width / 2).strength((d) => (d.group === "anchor" ? 0.22 : 0.045)))
      .force("y", d3.forceY(height / 2).strength((d) => (d.group === "anchor" ? 0.22 : 0.055)));

    const drag = d3.drag()
      .on("start", (event, d) => {
        hideTooltip();
        if (!event.active) sim.alphaTarget(0.28).restart();
        d.fx = d.x;
        d.fy = d.y;
      })
      .on("drag", (event, d) => {
        d.fx = event.x;
        d.fy = event.y;
        STATE.positions.set(d.id, { x: event.x, y: event.y });
      })
      .on("end", (event, d) => {
        if (!event.active) sim.alphaTarget(0);
        // Pin node where the user dropped it (double-click or Reset unpins)
        STATE.pinnedIds.add(d.id);
        STATE.positions.set(d.id, { x: d.x, y: d.y });
        applyHighlight();
      });

    nodeSel.call(drag);

    const ticked = () => {
      linkSel
        .attr("x1", (d) => d.source.x)
        .attr("y1", (d) => d.source.y)
        .attr("x2", (d) => {
          if (!LINK_STYLE[d.relation]?.arrow) return d.target.x;
          const dx = d.target.x - d.source.x;
          const dy = d.target.y - d.source.y;
          const dist = Math.hypot(dx, dy) || 1;
          const pad = nodeRadius(d.target) + 4;
          return d.target.x - (dx / dist) * Math.min(pad, dist * 0.45);
        })
        .attr("y2", (d) => {
          if (!LINK_STYLE[d.relation]?.arrow) return d.target.y;
          const dx = d.target.x - d.source.x;
          const dy = d.target.y - d.source.y;
          const dist = Math.hypot(dx, dy) || 1;
          const pad = nodeRadius(d.target) + 4;
          return d.target.y - (dy / dist) * Math.min(pad, dist * 0.45);
        });

      edgeLabelSel
        .attr("x", (d) => (d.source.x + d.target.x) / 2)
        .attr("y", (d) => (d.source.y + d.target.y) / 2 - 4);

      nodeSel.attr("transform", (d) => {
        STATE.positions.set(d.id, { x: d.x, y: d.y });
        return `translate(${d.x.toFixed(1)},${d.y.toFixed(1)})`;
      });
    };

    sim.on("tick", ticked);
    STATE.sim = sim;

    // Pre-settle slightly so opening frame looks balanced instead of exploding from (0,0)
    const preTicks = PREFERS_REDUCED ? 180 : 65;
    sim.tick(preTicks);
    ticked();
    if (PREFERS_REDUCED) sim.stop();

    if (prevTransform) {
      svg.call(zoom.transform, prevTransform);
    } else {
      STATE.didInitialFit = true;
      fitGraphToView(true);
    }

    // Restore selected node (or fallback to anchor/first node)
    const selected =
      nodes.find((n) => n.id === STATE.selectedId) ||
      nodes.find((n) => n.id === "anchor:library") ||
      nodes[0];
    STATE.selectedId = selected ? selected.id : null;
    applyHighlight();
    updateInspector(selected || null);
  }

  // ------------------------------------------------------------------
  // 2. Routing Web (Chambers -> Providers -> Atomic Streams & Memory)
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
        { id: "c_council", x: 220, y: 330, w: 124, h: 44, label: "The Council", meta: "Round Table", body: "Sequential clockwise debate (min 2, max 7 rounds) starting with The Librarian.", color: "#c99557" },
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
      el("path", {
        d: `M ${x1} ${y1} C ${mx} ${y1}, ${mx} ${y2}, ${x2} ${y2}`,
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

    grid.replaceChildren();
    [
      ["Multi-Stream Runs", sessions.length],
      ["Atomic Hops Recorded", totalHops],
      ["Claims Refined", totalClaims],
      ["Archived Letters", archived],
    ].forEach(([label, val]) => {
      const card = h("div", "pulse-stat");
      card.appendChild(h("div", "pulse-stat-label", label));
      card.appendChild(h("div", "pulse-stat-val", val));
      grid.appendChild(card);
    });

    list.replaceChildren();
    if (!sessions.length) {
      list.appendChild(h("p", "mail-empty", "None"));
      return;
    }

    sessions.slice(0, 12).forEach((s) => {
      const row = h("div", "pulse-row");
      row.appendChild(h("div", "pulse-row-title", truncate(s.userQuery || "Session", 72)));
      row.appendChild(h("div", "pulse-row-meta", `${s.persona || "concierge"} · ${s.wavesRun || 0}w · ${s.totalHops || 0}h · ${s.totalRefinedClaims || 0} claims`));
      list.appendChild(row);
    });
  }

  // ------------------------------------------------------------------
  // 4. Blue / Green Staged Testing, Interactive Diffs & Live Promotion
  // ------------------------------------------------------------------
  function buildSplitDiffRows(lines) {
    const rows = [];
    let i = 0;
    while (i < lines.length) {
      const cur = lines[i];
      if (cur.type === "context" || cur.type === "skip") {
        rows.push({ left: cur, right: cur });
        i += 1;
        continue;
      }
      const dels = [];
      const adds = [];
      while (i < lines.length && lines[i].type === "del") {
        dels.push(lines[i]);
        i += 1;
      }
      while (i < lines.length && lines[i].type === "add") {
        adds.push(lines[i]);
        i += 1;
      }
      const len = Math.max(dels.length, adds.length);
      for (let k = 0; k < len; k++) {
        rows.push({ left: dels[k] || null, right: adds[k] || null });
      }
    }
    return rows;
  }

  function renderBlueGreenDiffPanel(candidateId) {
    const headEl = document.getElementById("bgDiffHead");
    const tabsEl = document.getElementById("bgDiffTabs");
    const summaryEl = document.getElementById("bgDiffSummary");
    const viewerEl = document.getElementById("bgDiffViewer");
    if (!viewerEl || !headEl || !tabsEl || !summaryEl) return;

    const cached = STATE.bgDiffCache.get(candidateId);
    if (!cached) {
      headEl.hidden = true;
      viewerEl.replaceChildren();
      if (STATE.bgDiffLoadingId !== candidateId) {
        STATE.bgDiffLoadingId = candidateId;
        viewerEl.appendChild(h("p", "mail-empty", "Loading staged diff…"));
        fetch(`/api/blue-green/candidates/${encodeURIComponent(candidateId)}/diff`)
          .then((r) => (r.ok ? r.json() : Promise.reject(new Error("Diff unavailable"))))
          .then((data) => {
            STATE.bgDiffCache.set(candidateId, data);
            if (STATE.bgDiffLoadingId === candidateId) STATE.bgDiffLoadingId = null;
            if (STATE.selectedBgCandidateId === candidateId) {
              STATE.bgDiffFileIndex = 0;
              renderBlueGreenDiffPanel(candidateId);
            }
          })
          .catch(() => {
            if (STATE.bgDiffLoadingId === candidateId) STATE.bgDiffLoadingId = null;
            if (STATE.selectedBgCandidateId === candidateId) {
              viewerEl.replaceChildren(h("p", "mail-empty", "Diff unavailable for this candidate."));
            }
          });
      } else {
        viewerEl.appendChild(h("p", "mail-empty", "Loading staged diff…"));
      }
      return;
    }

    const files = Array.isArray(cached.files) ? cached.files : [];
    if (!files.length) {
      headEl.hidden = true;
      viewerEl.replaceChildren(h("p", "mail-empty", "No file diffs recorded."));
      return;
    }

    if (STATE.bgDiffFileIndex >= files.length) STATE.bgDiffFileIndex = 0;
    const activeFile = files[STATE.bgDiffFileIndex];

    headEl.hidden = false;
    tabsEl.replaceChildren();
    files.forEach((f, idx) => {
      const btn = h("button", `bg-diff-file-tab${idx === STATE.bgDiffFileIndex ? " active" : ""}`);
      btn.type = "button";
      const base = String(f.path || "file").split("/").pop();
      btn.textContent = f.isNewFile ? `${base} (new)` : base;
      btn.title = f.path;
      btn.addEventListener("click", () => {
        STATE.bgDiffFileIndex = idx;
        renderBlueGreenDiffPanel(candidateId);
      });
      tabsEl.appendChild(btn);
    });

    summaryEl.textContent = `+${activeFile.addedCount || 0} / -${activeFile.removedCount || 0}`;
    document.querySelectorAll("[data-bg-diff-mode]").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.bgDiffMode === STATE.bgDiffMode);
    });

    viewerEl.replaceChildren();
    const lines = Array.isArray(activeFile.lines) ? activeFile.lines : [];
    if (!lines.length) {
      viewerEl.appendChild(h("p", "mail-empty", "File content matches live Blue."));
      return;
    }

    if (STATE.bgDiffMode === "split") {
      const grid = h("div", "bg-diff-split");
      const splitRows = buildSplitDiffRows(lines);
      splitRows.forEach((pair) => {
        if (pair.left?.type === "skip") {
          const skip = h("div", "bg-diff-skip bg-diff-skip-span", pair.left.text);
          grid.appendChild(skip);
          return;
        }
        const leftCell = h("div", `bg-diff-cell bg-diff-cell-${pair.left ? pair.left.type : "empty"}`);
        leftCell.appendChild(h("span", "bg-diff-ln", pair.left?.oldLine ?? ""));
        leftCell.appendChild(h("span", "bg-diff-code", pair.left ? pair.left.text : ""));

        const rightCell = h("div", `bg-diff-cell bg-diff-cell-${pair.right ? pair.right.type : "empty"}`);
        rightCell.appendChild(h("span", "bg-diff-ln", pair.right?.newLine ?? ""));
        rightCell.appendChild(h("span", "bg-diff-code", pair.right ? pair.right.text : ""));

        grid.append(leftCell, rightCell);
      });
      viewerEl.appendChild(grid);
    } else {
      const uni = h("div", "bg-diff-unified");
      lines.forEach((ln) => {
        if (ln.type === "skip") {
          uni.appendChild(h("div", "bg-diff-skip", ln.text));
          return;
        }
        const row = h("div", `bg-diff-line bg-diff-line-${ln.type}`);
        row.appendChild(h("span", "bg-diff-ln", ln.oldLine ?? ""));
        row.appendChild(h("span", "bg-diff-ln", ln.newLine ?? ""));
        row.appendChild(h("span", "bg-diff-sig", ln.type === "add" ? "+" : ln.type === "del" ? "−" : " "));
        row.appendChild(h("span", "bg-diff-code", ln.text ?? ""));
        uni.appendChild(row);
      });
      viewerEl.appendChild(uni);
    }
  }

  function renderBlueGreen(bgStatusOverride = null) {
    const bg = bgStatusOverride || (STATE.atlas && STATE.atlas.blueGreen) || null;
    const genMetaEl = document.getElementById("bgGenMeta");
    const rollbackBtn = document.getElementById("bgRollbackBtn");
    const listEl = document.getElementById("bgCandidateList");
    const emptyEl = document.getElementById("bgEmpty");
    const detailEl = document.getElementById("bgDetailContent");
    const titleEl = document.getElementById("bgCandTitle");
    const metaEl = document.getElementById("bgCandMeta");
    const pathsEl = document.getElementById("bgCandPaths");
    const testBtn = document.getElementById("bgTestBtn");
    const promoteBtn = document.getElementById("bgPromoteBtn");
    const checksEl = document.getElementById("bgChecksList");

    if (!listEl || !emptyEl || !detailEl) return;

    const generation = bg ? Number(bg.generation) || 0 : 0;
    const candidates = bg && Array.isArray(bg.candidates) ? bg.candidates : [];
    const activeId = bg ? bg.activeCandidateId : null;

    if (genMetaEl) {
      const bits = [`Generation ${generation}`, "Live Blue ready"];
      if (activeId) bits.push(`Active ${activeId}`);
      if (candidates.length) bits.push(`${candidates.length} candidate${candidates.length === 1 ? "" : "s"}`);
      genMetaEl.textContent = bits.join(" · ");
    }
    if (rollbackBtn) {
      rollbackBtn.disabled = !bg || !bg.canRollback || STATE.bgActionBusy;
    }

    listEl.replaceChildren();
    if (!candidates.length) {
      emptyEl.hidden = false;
      detailEl.hidden = true;
      return;
    }

    const selected =
      candidates.find((c) => c.id === STATE.selectedBgCandidateId) || candidates[0];
    STATE.selectedBgCandidateId = selected ? selected.id : null;

    candidates.forEach((c) => {
      const btn = h("button", "journal-item");
      btn.type = "button";
      btn.setAttribute("aria-pressed", c.id === STATE.selectedBgCandidateId ? "true" : "false");
      const statusLabel = String(c.status || "staged").toUpperCase();
      const diffBadge = c.diffSummary ? ` · +${c.diffSummary.added}/-${c.diffSummary.removed}` : "";
      btn.appendChild(h("small", "", `${statusLabel}${diffBadge} · ${formatTimestamp(c.createdAt)}`));
      btn.appendChild(document.createTextNode(truncate(c.reason || c.id, 64)));
      btn.addEventListener("click", () => {
        STATE.selectedBgCandidateId = c.id;
        STATE.bgDiffFileIndex = 0;
        renderBlueGreen(bg);
      });
      listEl.appendChild(btn);
    });

    if (!selected) {
      emptyEl.hidden = false;
      detailEl.hidden = true;
      return;
    }

    emptyEl.hidden = true;
    detailEl.hidden = false;

    if (titleEl) titleEl.textContent = selected.reason || selected.id;
    if (metaEl) {
      const bits = [selected.id, `Status: ${selected.status}`];
      if (selected.diffSummary) {
        bits.push(`${selected.diffSummary.files} file(s) (+${selected.diffSummary.added}/-${selected.diffSummary.removed})`);
      }
      if (selected.createdAt) bits.push(`Staged ${formatTimestamp(selected.createdAt)}`);
      if (selected.promotedAt) bits.push(`Promoted ${formatTimestamp(selected.promotedAt)}`);
      if (selected.rolledBackAt) bits.push(`Rolled back ${formatTimestamp(selected.rolledBackAt)}`);
      metaEl.textContent = bits.join(" · ");
    }
    if (pathsEl) {
      const pathList = Array.isArray(selected.paths) ? selected.paths : [];
      pathsEl.textContent = pathList.length ? `Files: ${pathList.join(", ")}` : "No files listed";
    }
    if (testBtn) {
      testBtn.disabled = STATE.bgActionBusy || selected.status === "promoted";
    }
    if (promoteBtn) {
      promoteBtn.disabled = STATE.bgActionBusy || selected.status !== "passed";
    }

    renderBlueGreenDiffPanel(selected.id);

    if (checksEl) {
      checksEl.replaceChildren();
      const report = selected.testReport;
      if (!report || !Array.isArray(report.checks) || !report.checks.length) {
        checksEl.appendChild(h("p", "mail-empty", "No Green test checks recorded yet."));
      } else {
        report.checks.forEach((chk) => {
          const row = h("div", "bg-check-row");
          row.setAttribute("data-ok", chk.ok ? "true" : "false");
          const head = h("div", "bg-check-head");
          head.appendChild(h("span", "bg-check-name", chk.name));
          head.appendChild(
            h("span", "bg-check-badge", `${chk.ok ? "PASS" : "FAIL"} · ${chk.durationMs || 0} ms`)
          );
          row.appendChild(head);
          if (chk.output) {
            row.appendChild(h("pre", "bg-check-out", truncate(chk.output, 400)));
          }
          checksEl.appendChild(row);
        });
      }
    }
  }

  function bind() {
    document.querySelectorAll("[data-journal-tab]").forEach((btn) => {
      btn.addEventListener("click", () => switchTab(btn.dataset.journalTab));
    });

    const refreshBtn = document.getElementById("refreshAtlasBtn");
    if (refreshBtn) refreshBtn.addEventListener("click", loadAtlas);

    document.querySelectorAll("[data-graph-filter]").forEach((btn) => {
      btn.addEventListener("click", () => {
        STATE.filter = btn.dataset.graphFilter || "all";
        document.querySelectorAll("[data-graph-filter]").forEach((b) => {
          b.classList.toggle("active", b === btn);
        });
        renderMemoryNetwork();
      });
    });

    const searchInput = document.getElementById("graphSearchInput");
    if (searchInput) {
      searchInput.addEventListener("input", () => {
        STATE.search = searchInput.value || "";
        renderMemoryNetwork();
      });
    }

    const histBtn = document.getElementById("graphHistoryToggle");
    if (histBtn) {
      histBtn.addEventListener("click", () => {
        STATE.showHistory = !STATE.showHistory;
        histBtn.classList.toggle("active", STATE.showHistory);
        histBtn.setAttribute("aria-pressed", String(STATE.showHistory));
        renderMemoryNetwork();
      });
    }

    const zoomInBtn = document.getElementById("graphZoomInBtn");
    if (zoomInBtn) {
      zoomInBtn.addEventListener("click", () => {
        if (!window.d3 || !STATE.svg || !STATE.zoom) return;
        STATE.svg.transition().duration(180).call(STATE.zoom.scaleBy, 1.28);
      });
    }
    const zoomOutBtn = document.getElementById("graphZoomOutBtn");
    if (zoomOutBtn) {
      zoomOutBtn.addEventListener("click", () => {
        if (!window.d3 || !STATE.svg || !STATE.zoom) return;
        STATE.svg.transition().duration(180).call(STATE.zoom.scaleBy, 0.78);
      });
    }
    const fitBtn = document.getElementById("graphFitBtn");
    if (fitBtn) fitBtn.addEventListener("click", () => fitGraphToView(false));

    const unpinBtn = document.getElementById("graphUnpinBtn");
    if (unpinBtn) {
      unpinBtn.addEventListener("click", () => {
        STATE.pinnedIds.clear();
        STATE.positions.clear();
        STATE.didInitialFit = false;
        renderMemoryNetwork();
      });
    }

    const wrap = document.getElementById("memoryCanvasWrap");
    if (wrap && typeof ResizeObserver === "function") {
      STATE.resizeObserver = new ResizeObserver(() => {
        if (STATE.activeTab !== "memory" || !STATE.atlas) return;
        const prevW = STATE.width;
        const prevH = STATE.height;
        if (ensureCanvasSize() && (Math.abs(STATE.width - prevW) > 8 || Math.abs(STATE.height - prevH) > 8)) {
          renderMemoryNetwork();
        }
      });
      STATE.resizeObserver.observe(wrap);
    }

    const journalDialog = document.getElementById("journal");
    if (journalDialog) {
      journalDialog.addEventListener("close", stopSimulation);
    }

    // Blue / Green staging, verification, promotion & rollback controls
    const toggleStageBtn = document.getElementById("bgToggleStageBtn");
    const cancelStageBtn = document.getElementById("bgCancelStageBtn");
    const stageForm = document.getElementById("bgStageForm");
    const stageStatusEl = document.getElementById("bgStageStatus");
    const bgActionStatusEl = document.getElementById("bgActionStatus");

    const setBgBusy = (busy, msg = "") => {
      STATE.bgActionBusy = busy;
      if (bgActionStatusEl && msg !== null) bgActionStatusEl.textContent = msg;
      renderBlueGreen();
    };

    if (toggleStageBtn && stageForm) {
      toggleStageBtn.addEventListener("click", () => {
        stageForm.hidden = !stageForm.hidden;
        if (!stageForm.hidden) {
          const p = document.getElementById("bgStagePath");
          if (p) p.focus();
        }
      });
    }
    if (cancelStageBtn && stageForm) {
      cancelStageBtn.addEventListener("click", () => {
        stageForm.hidden = true;
        if (stageStatusEl) stageStatusEl.textContent = "";
      });
    }

    if (stageForm) {
      stageForm.addEventListener("submit", async (e) => {
        e.preventDefault();
        const pathIn = document.getElementById("bgStagePath");
        const reasonIn = document.getElementById("bgStageReason");
        const contentIn = document.getElementById("bgStageContent");
        const submitBtn = document.getElementById("bgSubmitStageBtn");
        const filePath = pathIn ? pathIn.value.trim() : "";
        const reason = reasonIn ? reasonIn.value.trim() : "";
        const content = contentIn ? contentIn.value : "";
        if (!filePath) return;

        if (submitBtn) submitBtn.disabled = true;
        if (stageStatusEl) stageStatusEl.textContent = "Testing in isolated Green…";
        try {
          const res = await fetch("/api/blue-green/stage", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ path: filePath, content, reason: reason || "Staged edit", autoTest: true }),
          });
          const data = await res.json().catch(() => ({}));
          if (!res.ok) throw new Error(data.error || "Stage failed");
          if (data.candidate && data.candidate.id) {
            STATE.selectedBgCandidateId = data.candidate.id;
            STATE.bgDiffCache.delete(data.candidate.id);
          }
          if (STATE.atlas && data.status) STATE.atlas.blueGreen = data.status;
          stageForm.hidden = true;
          if (pathIn) pathIn.value = "";
          if (reasonIn) reasonIn.value = "";
          if (contentIn) contentIn.value = "";
          if (stageStatusEl) stageStatusEl.textContent = "";
          if (bgActionStatusEl) {
            bgActionStatusEl.textContent =
              data.candidate?.status === "passed" ? "Green tests passed. Ready to promote." : "Green tests failed.";
          }
          renderBlueGreen(data.status || null);
        } catch (err) {
          if (stageStatusEl) stageStatusEl.textContent = err instanceof Error ? err.message : "Stage failed";
        } finally {
          if (submitBtn) submitBtn.disabled = false;
        }
      });
    }

    const bgTestBtn = document.getElementById("bgTestBtn");
    if (bgTestBtn) {
      bgTestBtn.addEventListener("click", async () => {
        if (!STATE.selectedBgCandidateId || STATE.bgActionBusy) return;
        STATE.bgDiffCache.delete(STATE.selectedBgCandidateId);
        setBgBusy(true, "Running isolated Green suite…");
        try {
          const res = await fetch("/api/blue-green/test", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ candidateId: STATE.selectedBgCandidateId }),
          });
          const data = await res.json().catch(() => ({}));
          if (!res.ok && !data.candidate) throw new Error(data.error || "Test failed");
          if (STATE.atlas && data.status) STATE.atlas.blueGreen = data.status;
          STATE.bgActionBusy = false;
          if (bgActionStatusEl) {
            bgActionStatusEl.textContent =
              data.candidate?.status === "passed" ? "Green checks passed." : "Green checks failed.";
          }
          renderBlueGreen(data.status || null);
        } catch (err) {
          setBgBusy(false, err instanceof Error ? err.message : "Test failed");
        }
      });
    }

    const bgPromoteBtn = document.getElementById("bgPromoteBtn");
    if (bgPromoteBtn) {
      bgPromoteBtn.addEventListener("click", async () => {
        if (!STATE.selectedBgCandidateId || STATE.bgActionBusy) return;
        setBgBusy(true, "Promoting Green to live Blue…");
        try {
          const res = await fetch("/api/blue-green/promote", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ candidateId: STATE.selectedBgCandidateId }),
          });
          const data = await res.json().catch(() => ({}));
          if (!res.ok) throw new Error(data.error || "Promotion refused");
          STATE.bgActionBusy = false;
          if (bgActionStatusEl) bgActionStatusEl.textContent = `Promoted to Generation ${data.generation}.`;
          await loadAtlasPreserveView();
        } catch (err) {
          setBgBusy(false, err instanceof Error ? err.message : "Promotion failed");
        }
      });
    }

    const bgRollbackBtn = document.getElementById("bgRollbackBtn");
    if (bgRollbackBtn) {
      bgRollbackBtn.addEventListener("click", async () => {
        if (STATE.bgActionBusy) return;
        setBgBusy(true, "Rolling back Blue generation…");
        try {
          const res = await fetch("/api/blue-green/rollback", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({}),
          });
          const data = await res.json().catch(() => ({}));
          if (!res.ok) throw new Error(data.error || "Rollback failed");
          STATE.bgActionBusy = false;
          if (bgActionStatusEl) bgActionStatusEl.textContent = `Rolled back Generation ${data.rolledBackGeneration}.`;
          await loadAtlasPreserveView();
        } catch (err) {
          setBgBusy(false, err instanceof Error ? err.message : "Rollback failed");
        }
      });
    }

    document.querySelectorAll("[data-bg-diff-mode]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const nextMode = btn.dataset.bgDiffMode === "split" ? "split" : "unified";
        if (STATE.bgDiffMode === nextMode) return;
        STATE.bgDiffMode = nextMode;
        if (STATE.selectedBgCandidateId) renderBlueGreenDiffPanel(STATE.selectedBgCandidateId);
      });
    });
  }

  function openBlueGreen(candidateId = null) {
    if (candidateId) {
      STATE.selectedBgCandidateId = candidateId;
      STATE.bgDiffFileIndex = 0;
      STATE.bgDiffCache.delete(candidateId);
    }
    switchTab("bluegreen");
    loadAtlas();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", bind);
  } else {
    bind();
  }

  window.LibraryAtlas = { load: loadAtlas, switchTab, jumpToNode, openBlueGreen };
})();
