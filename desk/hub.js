// desk/hub.js - Tailscale Memory Station & Atomic Adventure Client
(function () {
  'use strict';

  // State
  let currentPersona = 'jarvis';
  let activeTab = 'working';
  let isSending = false;
  let eventSource = null;
  let currentAdventureElement = null;

  // DOM Elements
  const chatScroll = document.getElementById('chatScroll');
  const messagesContainer = document.getElementById('messagesContainer');
  const chatForm = document.getElementById('chatForm');
  const chatInput = document.getElementById('chatInput');
  const sendBtn = document.getElementById('sendBtn');
  const activityStatus = document.getElementById('activityStatus');
  const adventureCounter = document.getElementById('adventureCounter');
  const netStatusPill = document.getElementById('netStatusPill');
  const netDot = document.getElementById('netDot');
  const netText = document.getElementById('netText');
  const syncMemoryBtn = document.getElementById('syncMemoryBtn');
  const btnJarvis = document.getElementById('btnJarvis');
  const btnLibrarian = document.getElementById('btnLibrarian');
  const agentNameDisplay = document.getElementById('agentNameDisplay');

  // Memory DOM
  const countWorking = document.getElementById('countWorking');
  const countEpisodic = document.getElementById('countEpisodic');
  const countSemantic = document.getElementById('countSemantic');
  const tabWorking = document.getElementById('tabWorking');
  const tabEpisodic = document.getElementById('tabEpisodic');
  const tabSemantic = document.getElementById('tabSemantic');
  const tabGraph = document.getElementById('tabGraph');
  const tabNetwork = document.getElementById('tabNetwork');
  const paneWorking = document.getElementById('paneWorking');
  const paneEpisodic = document.getElementById('paneEpisodic');
  const paneSemantic = document.getElementById('paneSemantic');
  const paneGraph = document.getElementById('paneGraph');
  const paneNetwork = document.getElementById('paneNetwork');
  const memoryGraphCanvas = document.getElementById('memoryGraphCanvas');
  const graphCountTag = document.getElementById('graphCountTag');
  const themeToggleBtn = document.getElementById('themeToggleBtn');
  const activeTraceTitle = document.getElementById('activeTraceTitle');
  const activeTraceStatus = document.getElementById('activeTraceStatus');
  const activeTraceSteps = document.getElementById('activeTraceSteps');
  const recentTracesList = document.getElementById('recentTracesList');
  const episodicSearch = document.getElementById('episodicSearch');
  const episodicList = document.getElementById('episodicList');
  const semanticSearch = document.getElementById('semanticSearch');
  const semanticList = document.getElementById('semanticList');

  // Network DOM
  const netTypeTag = document.getElementById('netTypeTag');
  const infoClientIp = document.getElementById('infoClientIp');
  const infoHost = document.getElementById('infoHost');
  const infoPort = document.getElementById('infoPort');
  const infoTip = document.getElementById('infoTip');
  const tailscaleShareUrl = document.getElementById('tailscaleShareUrl');
  const copyUrlBtn = document.getElementById('copyUrlBtn');

  // Modals
  const claimModalBackdrop = document.getElementById('claimModalBackdrop');
  const openNewClaimBtn = document.getElementById('openNewClaimBtn');
  const cancelClaimBtn = document.getElementById('cancelClaimBtn');
  const newClaimForm = document.getElementById('newClaimForm');
  const folioModalBackdrop = document.getElementById('folioModalBackdrop');
  const folioModalTitle = document.getElementById('folioModalTitle');
  const folioModalBody = document.getElementById('folioModalBody');
  const closeFolioBtn = document.getElementById('closeFolioBtn');

  // Quick Chips
  const quickChips = document.getElementById('quickChips');

  // Mobile Drawer DOM
  const memoryCol = document.getElementById('memoryCol');
  const drawerBackdrop = document.getElementById('drawerBackdrop');
  const mobileDrawerOpenBtn = document.getElementById('mobileDrawerOpenBtn');
  const mobileDrawerCloseBtn = document.getElementById('mobileDrawerCloseBtn');
  const mobileDrawerBadge = document.getElementById('mobileDrawerBadge');

  // -------------------------------------------------------------
  // Initialization
  // -------------------------------------------------------------
  function init() {
    initNetworkInfo();
    initSSE();
    fetchSnapshot();
    loadRecentTraces();
    loadEpisodicFolios();
    loadSemanticClaims();
    bindEvents();
  }

  // -------------------------------------------------------------
  // Network Information
  // -------------------------------------------------------------
  async function initNetworkInfo() {
    try {
      const res = await fetch('/api/network/info');
      if (!res.ok) throw new Error('Network probe failed');
      const data = await res.json();

      const isTs = data.isTailscale;
      netText.textContent = isTs ? `Tailscale: ${data.clientIp}` : `Node: ${data.host}`;
      netDot.style.background = isTs ? 'var(--teal)' : 'var(--green)';
      netDot.style.boxShadow = isTs ? '0 0 8px var(--teal)' : '0 0 8px var(--green)';
      netStatusPill.title = data.tip || '';

      infoClientIp.textContent = data.clientIp || '127.0.0.1';
      infoHost.textContent = data.host || window.location.host;
      infoPort.textContent = String(data.port || 3000);
      infoTip.textContent = data.tip || 'Connected';
      netTypeTag.textContent = isTs ? 'Tailscale Mesh Node' : 'Local / Preview';

      const origin = window.location.origin;
      tailscaleShareUrl.textContent = `${origin}/hub`;

      const peers = data.peers || [];
      loadTailnetGraph(peers);
      const tailnetPeersList = document.getElementById('tailnetPeersList');
      const peerCountTag = document.getElementById('peerCountTag');
      if (peerCountTag) peerCountTag.textContent = `${peers.length} nodes`;

      if (tailnetPeersList) {
        if (peers.length === 0) {
          tailnetPeersList.innerHTML = `<div style="font-size:0.75rem; color: var(--text-dim);">No peers discovered.</div>`;
        } else {
          tailnetPeersList.innerHTML = peers.map(p => `
            <div style="background: var(--bg); border: 1px solid var(--border-subtle); border-radius: 6px; padding: 8px 10px; display: flex; align-items: center; justify-content: space-between;">
              <div style="display: flex; flex-direction: column; gap: 2px;">
                <div style="display: flex; align-items: center; gap: 6px;">
                  <span style="width: 7px; height: 7px; border-radius: 50%; background: ${p.status === 'online' ? 'var(--green)' : 'var(--text-dim)'};"></span>
                  <strong style="font-size: 0.82rem; color: var(--text-main);">${escapeHtml(p.name)}</strong>
                  <span style="font-size: 0.7rem; color: var(--teal); font-family: var(--font-mono);">(${escapeHtml(p.ip)})</span>
                </div>
                <div style="font-size: 0.72rem; color: var(--text-muted);">${escapeHtml(p.role)} • ${p.latencyMs}ms latency</div>
              </div>
              <span style="font-size: 0.68rem; color: var(--gold); background: rgba(212,175,55,0.08); padding: 2px 6px; border-radius: 4px; font-family: var(--font-mono);">${p.lastSeen}</span>
            </div>
          `).join('');
        }
      }
    } catch (err) {
      netText.textContent = 'Station Online';
      netDot.style.background = 'var(--gold)';
    }
  }

  // -------------------------------------------------------------
  // Server-Sent Events (SSE) Live Feed
  // -------------------------------------------------------------
  function initSSE() {
    if (eventSource) {
      try { eventSource.close(); } catch (_) {}
    }

    eventSource = new EventSource('/api/memory/events');

    eventSource.onopen = () => {
      activityStatus.textContent = 'Ready • Live memory stream connected';
    };

    eventSource.onmessage = (e) => {
      try {
        const payload = JSON.parse(e.data);
        handleMemoryEvent(payload);
      } catch (err) {
        // non-critical parse error
      }
    };

    eventSource.onerror = () => {
      activityStatus.textContent = 'Stream reconnecting…';
    };
  }

  function handleMemoryEvent(event) {
    if (!event || !event.type) return;

    if (event.type === 'working_trace_started') {
      const trace = event.trace;
      activeTraceTitle.textContent = `Trace ${trace.traceId ? trace.traceId.slice(0, 12) : ''}`;
      activeTraceStatus.textContent = 'Running';
      activeTraceStatus.style.background = 'rgba(212, 175, 55, 0.2)';
      activeTraceStatus.style.color = 'var(--gold)';
      activeTraceSteps.textContent = `User query: "${escapeHtml(trace.userQuery)}"`;
    } else if (event.type === 'working_step') {
      const step = event.step;
      adventureCounter.textContent = `${step.stepNumber} step(s) taken`;
      activityStatus.textContent = `Executed atomic hop ${step.stepNumber}: [${step.panel}]`;

      // Live append to active card
      activeTraceSteps.innerHTML = `<strong>Step ${step.stepNumber} [${escapeHtml(step.panel)}]:</strong> ${escapeHtml(step.summary)}`;

      // Live append to in-flight adventure trail if element exists
      if (currentAdventureElement) {
        appendStepToTrail(currentAdventureElement, step);
      }
    } else if (event.type === 'working_trace_finished') {
      const trace = event.trace;
      activeTraceTitle.textContent = `Idle`;
      activeTraceStatus.textContent = 'Standing By';
      activeTraceStatus.style.background = 'rgba(61, 219, 217, 0.08)';
      activeTraceStatus.style.color = 'var(--teal)';
      activeTraceSteps.textContent = `Last trace completed in ${trace.durationMs || 0}ms with ${trace.steps?.length || 0} atomic step(s).`;
      activityStatus.textContent = 'Ready • Single stream of thought • Write-first protocol';

      fetchSnapshot();
      loadRecentTraces();
    } else if (event.type === 'folio_created') {
      fetchSnapshot();
      loadEpisodicFolios();
    } else if (event.type === 'claim_committed' || event.type === 'claim_superseded') {
      fetchSnapshot();
      loadSemanticClaims();
    } else if (event.type === 'idle_consolidation') {
      activityStatus.textContent = `Idle consolidation: filed ${event.data?.consolidatedCount || 1} novel claim(s)`;
      fetchSnapshot();
      loadSemanticClaims();
    }
  }

  // -------------------------------------------------------------
  // Memory Data Fetchers
  // -------------------------------------------------------------
  async function fetchSnapshot() {
    try {
      const res = await fetch('/api/memory/snapshot');
      if (!res.ok) return;
      const data = await res.json();

      countWorking.textContent = String(data.tier1WorkingCount ?? data.workingTraceCount ?? 0);
      countEpisodic.textContent = String(data.tier2FoliosCount ?? data.episodicFolioCount ?? 0);
      countSemantic.textContent = String(data.tier3ClaimsCount ?? data.semanticClaimCount ?? 0);

      const totalMem = (data.tier2FoliosCount || 0) + (data.tier3ClaimsCount || 0);
      if (mobileDrawerBadge) {
        mobileDrawerBadge.textContent = String(totalMem);
      }

      const active = data.activeTrace || data.activeWorkingTrace;
      if (active) {
        const tid = active.id || active.traceId || '';
        activeTraceTitle.textContent = `Trace ${tid.slice(0, 12)}`;
        activeTraceStatus.textContent = 'In Flight';
        activeTraceSteps.textContent = `Steps: ${active.steps?.length || 0} | Query: "${escapeHtml(active.userQuery)}"`;
      }
    } catch (_) {}
  }

  async function loadRecentTraces() {
    try {
      const res = await fetch('/api/memory/working/list?limit=15');
      if (!res.ok) return;
      const data = await res.json();
      const traces = data.traces || [];

      if (traces.length === 0) {
        recentTracesList.innerHTML = `
          <div style="font-size: 0.78rem; color: var(--text-dim); padding: 8px;">
            No past adventure traces recorded yet.
          </div>`;
        return;
      }

      recentTracesList.innerHTML = traces.map(t => {
        const tid = t.id || t.traceId || 'trace';
        return `
        <div class="hub-card" style="padding: 10px 12px;">
          <div class="hub-card-head">
            <span class="hub-card-key">${escapeHtml(tid.slice(0, 14))}</span>
            <span class="hub-card-tag">${t.steps?.length || 0} steps</span>
          </div>
          <div class="hub-card-text" style="font-size: 0.8rem;">
            <strong>${escapeHtml(t.persona || 'agent')}:</strong> "${escapeHtml(t.userQuery)}"
          </div>
          <div class="hub-card-time">
            ${new Date(t.startedAt || t.createdAt || Date.now()).toLocaleTimeString()} • ${t.status || 'done'}
          </div>
        </div>
      `}).join('');
    } catch (_) {}
  }

  async function loadEpisodicFolios(query = '') {
    try {
      const url = query ? `/api/memory/folios?q=${encodeURIComponent(query)}` : '/api/memory/folios';
      const res = await fetch(url);
      if (!res.ok) return;
      const data = await res.json();
      const folios = data.folios || [];

      if (folios.length === 0) {
        episodicList.innerHTML = `
          <div style="font-size: 0.78rem; color: var(--text-dim); padding: 8px;">
            ${query ? 'No matching folios found.' : 'No episodic folios archived yet.'}
          </div>`;
        return;
      }

      episodicList.innerHTML = folios.map(f => `
        <div class="hub-card" style="cursor: pointer;" onclick="window.viewFolio('${escapeHtml(f.id)}')">
          <div class="hub-card-head">
            <span class="hub-card-key">${escapeHtml(f.title || f.id)}</span>
            <span class="hub-card-tag">${f.steps?.length || 0} steps</span>
          </div>
          <div class="hub-card-text" style="font-size: 0.8rem; color: var(--text-muted);">
            ${escapeHtml((f.summary || f.answer || '').slice(0, 140))}…
          </div>
          <div class="hub-card-time">
            ${new Date(f.createdAt).toLocaleDateString()} ${new Date(f.createdAt).toLocaleTimeString()}
          </div>
        </div>
      `).join('');
    } catch (_) {}
  }

  async function loadSemanticClaims(query = '') {
    try {
      const url = query ? `/api/memory/claims?q=${encodeURIComponent(query)}` : '/api/memory/claims';
      const res = await fetch(url);
      if (!res.ok) return;
      const data = await res.json();
      const claims = data.claims || [];

      if (claims.length === 0) {
        semanticList.innerHTML = `
          <div style="font-size: 0.78rem; color: var(--text-dim); padding: 8px;">
            ${query ? 'No claims match your search.' : 'No semantic claims committed yet. Click "+ New Claim" to register a durable truth.'}
          </div>`;
        return;
      }

      semanticList.innerHTML = claims.map(c => `
        <div class="hub-card">
          <div class="hub-card-head">
            <span class="hub-card-key">${escapeHtml(c.claimKey)}</span>
            <span class="hub-card-tag">${escapeHtml(c.kind || 'fact')}</span>
          </div>
          <div class="hub-card-text">
            ${escapeHtml(c.content)}
          </div>
          <div class="hub-card-time">
            Verified • Confidence: ${Math.round((c.confidence || 1.0) * 100)}% • ${new Date(c.updatedAt || c.createdAt).toLocaleDateString()}
          </div>
        </div>
      `).join('');
    } catch (_) {}
  }

  async function loadMemoryGraph() {
    try {
      const res = await fetch('/api/memory/graph');
      if (!res.ok) return;
      const data = await res.json();
      const nodes = data.nodes || [];
      const edges = data.edges || [];

      if (graphCountTag) {
        graphCountTag.textContent = `${nodes.length} nodes, ${edges.length} edges`;
      }

      if (!memoryGraphCanvas) return;
      const ctx = memoryGraphCanvas.getContext('2d');
      if (!ctx) return;

      const w = memoryGraphCanvas.width;
      const h = memoryGraphCanvas.height;
      ctx.clearRect(0, 0, w, h);

      // Background grid
      ctx.strokeStyle = 'rgba(255, 255, 255, 0.03)';
      ctx.lineWidth = 1;
      for (let x = 0; x < w; x += 30) {
        ctx.beginPath(); ctx.moveTo(x, 0); ctx.lineTo(x, h); ctx.stroke();
      }
      for (let y = 0; y < h; y += 30) {
        ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(w, y); ctx.stroke();
      }

      if (nodes.length === 0) {
        ctx.fillStyle = '#656d82';
        ctx.font = '12px sans-serif';
        ctx.textAlign = 'center';
        ctx.fillText('No memory nodes in graph yet.', w / 2, h / 2);
        return;
      }

      // Compute simple circular/radial positions
      const cx = w / 2;
      const cy = h / 2;
      const radius = Math.min(w, h) * 0.36;
      const nodeCoords = new Map();

      nodes.forEach((n, idx) => {
        const angle = (idx / nodes.length) * Math.PI * 2;
        const x = cx + Math.cos(angle) * radius;
        const y = cy + Math.sin(angle) * radius;
        nodeCoords.set(n.id, { x, y, ...n });
      });

      // Draw edges
      ctx.strokeStyle = 'rgba(212, 175, 55, 0.35)';
      ctx.lineWidth = 1.5;
      edges.forEach(e => {
        const source = nodeCoords.get(e.source);
        const target = nodeCoords.get(e.target);
        if (source && target) {
          ctx.beginPath();
          ctx.moveTo(source.x, source.y);
          ctx.lineTo(target.x, target.y);
          ctx.stroke();
        }
      });

      // Draw nodes
      nodeCoords.forEach(node => {
        ctx.beginPath();
        ctx.arc(node.x, node.y, node.type === 'claim' ? 8 : 12, 0, Math.PI * 2);
        ctx.fillStyle = node.type === 'claim' ? '#3ddbd9' : '#d4af37';
        ctx.fill();
        ctx.strokeStyle = '#090b10';
        ctx.lineWidth = 2;
        ctx.stroke();

        ctx.fillStyle = '#e8ebf2';
        ctx.font = '10px monospace';
        ctx.textAlign = 'center';
        const label = node.label.length > 16 ? node.label.slice(0, 14) + '…' : node.label;
        ctx.fillText(label, node.x, node.y + (node.type === 'claim' ? 20 : 22));
      });
    } catch (_) {}
  }

  function loadTailnetGraph(peers) {
    const container = document.getElementById('tailnetGraphContainer');
    const svgEl = document.getElementById('tailnetGraphSvg');
    const countTag = document.getElementById('tailnetGraphCountTag');
    if (!svgEl || !window.d3) return;

    const width = container.clientWidth || 360;
    const height = 260;

    d3.select(svgEl).selectAll('*').remove();

    const svg = d3.select(svgEl)
      .attr('viewBox', [0, 0, width, height]);

    const nodes = [
      { id: 'hub', name: 'Memory Station', role: 'Gateway', status: 'online', latencyMs: 0, isHub: true },
      ...(peers || []).map(p => ({ ...p, id: p.ip || p.name }))
    ];

    const links = (peers || []).map(p => ({
      source: 'hub',
      target: p.ip || p.name,
      latency: p.latencyMs || 10,
      status: p.status
    }));

    if (countTag) {
      countTag.textContent = `${nodes.length} nodes, ${links.length} routes`;
    }

    const simulation = d3.forceSimulation(nodes)
      .force('link', d3.forceLink(links).id(d => d.id).distance(75))
      .force('charge', d3.forceManyBody().strength(-100))
      .force('center', d3.forceCenter(width / 2, height / 2));

    const link = svg.append('g')
      .selectAll('line')
      .data(links)
      .join('line')
      .attr('stroke', d => d.status === 'online' ? 'var(--teal, #3ddbd9)' : 'var(--text-dim, #656d82)')
      .attr('stroke-opacity', 0.6)
      .attr('stroke-width', 1.5);

    const node = svg.append('g')
      .selectAll('g')
      .data(nodes)
      .join('g')
      .call(d3.drag()
        .on('start', (event, d) => {
          if (!event.active) simulation.alphaTarget(0.3).restart();
          d.fx = d.x;
          d.fy = d.y;
        })
        .on('drag', (event, d) => {
          d.fx = event.x;
          d.fy = event.y;
        })
        .on('end', (event, d) => {
          if (!event.active) simulation.alphaTarget(0);
          d.fx = null;
          d.fy = null;
        }));

    node.append('circle')
      .attr('r', d => d.isHub ? 12 : 8)
      .attr('fill', d => d.isHub ? 'var(--gold, #d4af37)' : (d.status === 'online' ? 'var(--teal, #3ddbd9)' : 'var(--text-dim, #656d82)'))
      .attr('stroke', '#090b10')
      .attr('stroke-width', 2);

    node.append('text')
      .text(d => d.name)
      .attr('x', 12)
      .attr('y', 4)
      .attr('fill', 'var(--text-main, #e8ebf2)')
      .attr('font-size', '10px')
      .attr('font-family', 'var(--font-mono)');

    simulation.on('tick', () => {
      link
        .attr('x1', d => d.source.x)
        .attr('y1', d => d.source.y)
        .attr('x2', d => d.target.x)
        .attr('y2', d => d.target.y);

      node
        .attr('transform', d => `translate(${Math.max(15, Math.min(width - 15, d.x))}, ${Math.max(15, Math.min(height - 15, d.y))})`);
    });
  }

  // -------------------------------------------------------------
  // Folio Modal Inspector
  // -------------------------------------------------------------
  window.viewFolio = async function (id) {
    try {
      const res = await fetch(`/api/memory/folios/${encodeURIComponent(id)}`);
      if (!res.ok) throw new Error('Folio not found');
      const folio = await res.json();

      folioModalTitle.textContent = folio.title || `Folio ${folio.id}`;
      folioModalBody.innerHTML = `
        <div style="font-size: 0.82rem; color: var(--text-dim);">
          Archived: ${new Date(folio.createdAt).toLocaleString()} • Persona: <span style="color:var(--gold);">${escapeHtml(folio.persona)}</span>
        </div>
        <div style="background: var(--bg); padding: 10px 12px; border-radius: 6px; border: 1px solid var(--border-subtle);">
          <div style="font-size: 0.72rem; color: var(--gold); font-weight: 600; text-transform: uppercase;">User Inquiry</div>
          <div style="font-size: 0.88rem; color: var(--text-main); margin-top: 4px;">${escapeHtml(folio.userQuery)}</div>
        </div>

        <div style="font-size: 0.75rem; color: var(--teal); font-weight: 600; text-transform: uppercase; margin-top: 4px;">
          Atomic Adventure Steps (${folio.steps?.length || 0})
        </div>
        <div style="display: flex; flex-direction: column; gap: 6px;">
          ${(folio.steps || []).map(s => `
            <div style="background: var(--bg-card-hover); border-left: 2px solid var(--gold); padding: 8px 10px; border-radius: 4px; font-size: 0.78rem;">
              <div style="display: flex; justify-content: space-between; color: var(--gold); font-family: var(--font-mono);">
                <span>Step ${s.stepNumber} [${escapeHtml(s.panel)}]</span>
                <span>${s.tokensUsed || 0} tokens</span>
              </div>
              <div style="color: var(--text-main); margin-top: 4px;">${escapeHtml(s.summary)}</div>
              ${s.finding ? `<div style="color: var(--text-muted); font-size: 0.74rem; margin-top: 4px; font-family: var(--font-mono);">${escapeHtml(s.finding.slice(0, 160))}</div>` : ''}
            </div>
          `).join('')}
        </div>

        <div style="background: var(--bg); padding: 12px; border-radius: 6px; border: 1px solid var(--border);">
          <div style="font-size: 0.72rem; color: var(--teal); font-weight: 600; text-transform: uppercase;">Synthesized Resolution</div>
          <div style="font-size: 0.88rem; color: var(--text-main); line-height: 1.5; margin-top: 4px;">
            ${escapeHtml(folio.answer || folio.summary)}
          </div>
        </div>
      `;

      folioModalBackdrop.classList.add('on');
    } catch (err) {
      alert('Could not load folio details: ' + err.message);
    }
  };

  function closeFolioModal() {
    folioModalBackdrop.classList.remove('on');
  }

  // -------------------------------------------------------------
  // Chat & Adventure Submission
  // -------------------------------------------------------------
  async function handleSubmit(e) {
    if (e) e.preventDefault();
    const query = chatInput.value.trim();
    if (!query || isSending) return;

    isSending = true;
    chatInput.value = '';
    sendBtn.disabled = true;
    activityStatus.textContent = 'Deciding next atomic step…';

    // 1. Render User Message
    appendUserMessage(query);

    // 2. Render Assistant Shell with Adventure Trail
    const assistantCard = appendAssistantPlaceholder(currentPersona);
    const trailEl = assistantCard.querySelector('.hub-adventure-trail');
    const trailStepsEl = assistantCard.querySelector('.trail-steps-box');
    const answerEl = assistantCard.querySelector('.answer-text-box');
    currentAdventureElement = trailStepsEl;

    try {
      const res = await fetch('/api/memory/adventure', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          query,
          persona: currentPersona,
          maxSteps: 6,
        }),
      });

      if (!res.ok) {
        const errJson = await res.json().catch(() => ({}));
        throw new Error(errJson.error || 'Server error running adventure');
      }

      const out = await res.json();
      const steps = out.steps || out.trace?.steps || [];
      const finalAns = out.final_answer || out.answer || out.reply || '';

      // Clear steps container and render finalized steps
      trailStepsEl.innerHTML = '';
      if (steps && steps.length > 0) {
        steps.forEach(s => appendStepToTrail(trailStepsEl, s));
      } else {
        trailStepsEl.innerHTML = '<div style="color:var(--text-dim);font-size:0.75rem;">Direct synthesis completed.</div>';
      }

      // Update answer text
      answerEl.innerHTML = formatMarkdown(finalAns);

      activityStatus.textContent = `Finished • ${steps.length} atomic steps executed • Written to Tier 1 & Tier 2`;
      adventureCounter.textContent = `${steps.length} step(s) taken`;
    } catch (err) {
      answerEl.innerHTML = `<span style="color: #ff6b6b;">Error: ${escapeHtml(err.message)}</span>`;
      activityStatus.textContent = 'Execution interrupted';
    } finally {
      isSending = false;
      sendBtn.disabled = false;
      currentAdventureElement = null;
      chatInput.focus();
      fetchSnapshot();
      scrollToBottom();
    }
  }

  function appendUserMessage(text) {
    const el = document.createElement('div');
    el.className = 'hub-msg user';
    el.innerHTML = `
      <div class="hub-msg-meta">
        <span>You</span>
        <span>${new Date().toLocaleTimeString()}</span>
      </div>
      <div class="hub-msg-body">${escapeHtml(text)}</div>
    `;
    messagesContainer.appendChild(el);
    scrollToBottom();
  }

  function appendAssistantPlaceholder(persona) {
    const el = document.createElement('div');
    el.className = 'hub-msg assistant';
    const personaTitle = persona === 'librarian' ? 'The Librarian' : 'Jarvis';
    el.innerHTML = `
      <div class="hub-msg-meta">
        <strong>${personaTitle}</strong>
        <span>Single Stream Atomic Adventure</span>
      </div>
      <div class="hub-msg-body">
        <div class="hub-adventure-trail">
          <div class="hub-trail-head">
            <span>⚡ Atomic Execution Trail</span>
            <span style="font-size:0.65rem;color:var(--gold);">Write-First Protocol</span>
          </div>
          <div class="trail-steps-box" style="display:flex;flex-direction:column;gap:4px;">
            <div style="color:var(--teal);font-size:0.74rem;display:flex;align-items:center;gap:6px;">
              <span class="hub-net-dot" style="animation: pulse 1s infinite;"></span>
              Injecting minimal context (&lt;200t) into atomic decider…
            </div>
          </div>
        </div>
        <div class="answer-text-box" style="margin-top: 10px; font-size: 0.92rem; line-height: 1.6;">
          <em style="color:var(--text-muted);">Formulating response…</em>
        </div>
      </div>
    `;
    messagesContainer.appendChild(el);
    scrollToBottom();
    return el;
  }

  function appendStepToTrail(trailStepsEl, step) {
    // Remove the initial loading placeholder if present
    const loadingPlaceholder = trailStepsEl.querySelector('.hub-net-dot');
    if (loadingPlaceholder && loadingPlaceholder.parentElement) {
      loadingPlaceholder.parentElement.remove();
    }

    const stepNum = step.stepNumber || step.stepIndex || 1;
    const summary = step.summary || step.action || step.inputSnippet || '';
    const finding = step.finding || step.outputSnippet || (step.discoveredFacts ? step.discoveredFacts.join('; ') : '');

    const stepEl = document.createElement('div');
    stepEl.className = 'hub-trail-step';
    stepEl.innerHTML = `
      <span class="hub-step-num">#${stepNum}</span>
      <span class="hub-step-panel">${escapeHtml(step.panel)}</span>
      <div class="hub-step-summary">
        <div>${escapeHtml(summary)}</div>
        ${finding ? `<div style="font-size:0.7rem;color:var(--text-dim);font-family:var(--font-mono);margin-top:2px;">↳ ${escapeHtml(finding.slice(0, 140))}</div>` : ''}
      </div>
    `;
    trailStepsEl.appendChild(stepEl);
    scrollToBottom();
  }

  function scrollToBottom() {
    chatScroll.scrollTop = chatScroll.scrollHeight;
  }

  // -------------------------------------------------------------
  // Semantic Claims Modal & Submission
  // -------------------------------------------------------------
  function openClaimModal() {
    claimModalBackdrop.classList.add('on');
    document.getElementById('claimKeyInput').focus();
  }

  function closeClaimModal() {
    claimModalBackdrop.classList.remove('on');
    newClaimForm.reset();
  }

  async function handleClaimSubmit(e) {
    e.preventDefault();
    const claimKey = document.getElementById('claimKeyInput').value.trim();
    const kind = document.getElementById('claimKindSelect').value;
    const content = document.getElementById('claimContentInput').value.trim();

    if (!claimKey || !content) return;

    try {
      const res = await fetch('/api/memory/claims', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          claimKey,
          kind,
          content,
          sourceRef: 'operator_ui_entry',
        }),
      });

      if (!res.ok) throw new Error('Failed to commit claim');
      closeClaimModal();
      loadSemanticClaims();
      fetchSnapshot();
    } catch (err) {
      alert('Error committing claim: ' + err.message);
    }
  }

  // -------------------------------------------------------------
  // Tabs Navigation
  // -------------------------------------------------------------
  function switchTab(tabName) {
    activeTab = tabName;
    [tabWorking, tabEpisodic, tabSemantic, tabGraph, tabNetwork].forEach(t => t && t.classList.remove('active'));
    [paneWorking, paneEpisodic, paneSemantic, paneGraph, paneNetwork].forEach(p => p && (p.style.display = 'none'));

    if (tabName === 'working') {
      tabWorking.classList.add('active');
      paneWorking.style.display = 'flex';
      loadRecentTraces();
    } else if (tabName === 'episodic') {
      tabEpisodic.classList.add('active');
      paneEpisodic.style.display = 'flex';
      loadEpisodicFolios(episodicSearch.value.trim());
    } else if (tabName === 'semantic') {
      tabSemantic.classList.add('active');
      paneSemantic.style.display = 'flex';
      loadSemanticClaims(semanticSearch.value.trim());
    } else if (tabName === 'graph') {
      tabGraph.classList.add('active');
      paneGraph.style.display = 'flex';
      loadMemoryGraph();
    } else if (tabName === 'network') {
      tabNetwork.classList.add('active');
      paneNetwork.style.display = 'flex';
      initNetworkInfo();
    }
  }

  // -------------------------------------------------------------
  // Event Listeners
  // -------------------------------------------------------------
  function bindEvents() {
    chatForm.addEventListener('submit', handleSubmit);

    // Persona buttons
    btnJarvis.addEventListener('click', () => {
      currentPersona = 'jarvis';
      btnJarvis.classList.add('active');
      btnLibrarian.classList.remove('active');
      agentNameDisplay.textContent = 'Jarvis';
      chatInput.placeholder = 'Ask Jarvis (Concierge & System Guide)…';
    });

    btnLibrarian.addEventListener('click', () => {
      currentPersona = 'librarian';
      btnLibrarian.classList.add('active');
      btnJarvis.classList.remove('active');
      agentNameDisplay.textContent = 'The Librarian';
      chatInput.placeholder = 'Inquire with The Librarian (Deep Memory & Synthesis)…';
    });

    // Tab buttons
    tabWorking.addEventListener('click', () => switchTab('working'));
    tabEpisodic.addEventListener('click', () => switchTab('episodic'));
    tabSemantic.addEventListener('click', () => switchTab('semantic'));
    if (tabGraph) tabGraph.addEventListener('click', () => switchTab('graph'));
    tabNetwork.addEventListener('click', () => switchTab('network'));

    // Theme toggle button
    if (themeToggleBtn) {
      let themeMode = 0;
      const themes = [
        { name: 'Obsidian Gold', bg: '#090b10', card: '#121620', gold: '#d4af37', text: '#e8ebf2' },
        { name: 'Parchment Retro', bg: '#f4f1ea', card: '#ffffff', gold: '#8b5a2b', text: '#2c221e' },
        { name: 'Cyberpunk Teal', bg: '#050b14', card: '#0f172a', gold: '#3ddbd9', text: '#f8fafc' },
      ];
      themeToggleBtn.addEventListener('click', () => {
        themeMode = (themeMode + 1) % themes.length;
        const th = themes[themeMode];
        document.documentElement.style.setProperty('--bg', th.bg);
        document.documentElement.style.setProperty('--bg-card', th.card);
        document.documentElement.style.setProperty('--gold', th.gold);
        document.documentElement.style.setProperty('--text-main', th.text);
        themeToggleBtn.innerHTML = `<span>🎨 ${th.name}</span>`;
      });
    }

    // Memory Sync button
    syncMemoryBtn.addEventListener('click', () => {
      syncMemoryBtn.style.transform = 'rotate(180deg)';
      setTimeout(() => { syncMemoryBtn.style.transform = 'none'; }, 300);
      fetchSnapshot();
      loadRecentTraces();
      loadEpisodicFolios(episodicSearch.value.trim());
      loadSemanticClaims(semanticSearch.value.trim());
    });

    // Search inputs
    let episodicDebounce = null;
    episodicSearch.addEventListener('input', () => {
      clearTimeout(episodicDebounce);
      episodicDebounce = setTimeout(() => {
        loadEpisodicFolios(episodicSearch.value.trim());
      }, 250);
    });

    let semanticDebounce = null;
    semanticSearch.addEventListener('input', () => {
      clearTimeout(semanticDebounce);
      semanticDebounce = setTimeout(() => {
        loadSemanticClaims(semanticSearch.value.trim());
      }, 250);
    });

    // Modals
    openNewClaimBtn.addEventListener('click', openClaimModal);
    cancelClaimBtn.addEventListener('click', closeClaimModal);
    newClaimForm.addEventListener('submit', handleClaimSubmit);
    closeFolioBtn.addEventListener('click', closeFolioModal);

    // Mobile drawer handlers
    if (mobileDrawerOpenBtn) {
      mobileDrawerOpenBtn.addEventListener('click', () => {
        if (memoryCol) memoryCol.classList.add('open');
        if (drawerBackdrop) drawerBackdrop.classList.add('open');
      });
    }

    if (mobileDrawerCloseBtn) {
      mobileDrawerCloseBtn.addEventListener('click', () => {
        if (memoryCol) memoryCol.classList.remove('open');
        if (drawerBackdrop) drawerBackdrop.classList.remove('open');
      });
    }

    if (drawerBackdrop) {
      drawerBackdrop.addEventListener('click', () => {
        if (memoryCol) memoryCol.classList.remove('open');
        if (drawerBackdrop) drawerBackdrop.classList.remove('open');
      });
    }

    // Quick chips
    quickChips.addEventListener('click', (e) => {
      const btn = e.target.closest('button[data-prompt]');
      if (!btn) return;
      chatInput.value = btn.getAttribute('data-prompt');
      chatInput.focus();
    });

    // Copy URL button
    copyUrlBtn.addEventListener('click', () => {
      const url = tailscaleShareUrl.textContent;
      navigator.clipboard.writeText(url).then(() => {
        const orig = copyUrlBtn.textContent;
        copyUrlBtn.textContent = 'Copied!';
        setTimeout(() => { copyUrlBtn.textContent = orig; }, 1800);
      });
    });
  }

  // -------------------------------------------------------------
  // Helpers
  // -------------------------------------------------------------
  function escapeHtml(str) {
    if (!str) return '';
    return String(str)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function formatMarkdown(text) {
    if (!text) return '';
    let html = escapeHtml(text);
    // bold
    html = html.replace(/\*\*(.*?)\*\*/g, '<strong>$1</strong>');
    // italics
    html = html.replace(/\*(.*?)\*/g, '<em>$1</em>');
    // inline code
    html = html.replace(/`([^`]+)`/g, '<code style="background:var(--bg-subtle);color:var(--teal);padding:2px 5px;border-radius:4px;font-family:var(--font-mono);font-size:0.85em;">$1</code>');
    // newlines
    html = html.replace(/\n\n/g, '<p style="margin: 8px 0;"></p>');
    html = html.replace(/\n/g, '<br/>');
    return html;
  }

  // Start on DOM ready
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
