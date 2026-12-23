// desk/hub.js - Calm conversation-first client for The Library
// Shared identically by both Node (server.ts) and Python (gui.py) runtimes.
(function () {
  'use strict';

  let currentPersona = 'concierge';
  let isSending = false;
  let activeSessionId = null;
  let activeFetchController = null;
  let shareUrl = `${window.location.origin}/hub`;
  let toastTimer = null;

  const chatScroll = document.getElementById('chatScroll');
  const messagesContainer = document.getElementById('messagesContainer');
  const welcomeMsg = document.getElementById('welcomeMsg');
  const chatForm = document.getElementById('chatForm');
  const chatInput = document.getElementById('chatInput');
  const sendBtn = document.getElementById('sendBtn');
  const stopBtn = document.getElementById('stopBtn');
  const activityStatus = document.getElementById('activityStatus');
  const netStatusPill = document.getElementById('netStatusPill');
  const netDot = document.getElementById('netDot');
  const netText = document.getElementById('netText');
  const btnConcierge = document.getElementById('btnConcierge');
  const btnLibrarian = document.getElementById('btnLibrarian');
  const agentNameDisplay = document.getElementById('agentNameDisplay');
  const themeToggleBtn = document.getElementById('themeToggleBtn');
  const quickChips = document.getElementById('quickChips');
  const hubToast = document.getElementById('hubToast');

  function init() {
    initNetworkIndicator();
    initThemeSwitcher();
    bindEvents();
    resumeLatestSession();
  }

  function showToast(msg) {
    if (!hubToast) return;
    hubToast.textContent = msg;
    hubToast.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { hubToast.hidden = true; }, 2200);
  }

  function setPersona(persona) {
    currentPersona = persona === 'librarian' ? 'librarian' : 'concierge';
    if (currentPersona === 'librarian') {
      btnLibrarian.classList.add('active');
      btnConcierge.classList.remove('active');
      agentNameDisplay.textContent = 'The Librarian';
      chatInput.placeholder = 'Ask The Librarian…';
    } else {
      btnConcierge.classList.add('active');
      btnLibrarian.classList.remove('active');
      agentNameDisplay.textContent = 'Concierge';
      chatInput.placeholder = 'Talk to Concierge…';
    }
  }

  function setRunningState(running) {
    isSending = running;
    sendBtn.disabled = running;
    sendBtn.hidden = running;
    if (stopBtn) stopBtn.hidden = !running;
    if (!running) {
      activeSessionId = null;
      activeFetchController = null;
    }
  }

  async function initNetworkIndicator() {
    try {
      const res = await fetch('/api/network/info');
      if (!res.ok) return;
      const data = await res.json();
      const isTs = Boolean(data.isTailscale || data.cliAvailable);
      netText.textContent = isTs ? 'Tailnet' : 'Online';
      netDot.style.background = isTs ? 'var(--teal)' : 'var(--green)';
      netDot.style.boxShadow = isTs ? '0 0 8px var(--teal)' : '0 0 8px var(--green)';
      shareUrl = `${window.location.origin}/hub`;
      netStatusPill.title = `Click to copy ${shareUrl}`;
    } catch (_) {
      netText.textContent = 'Online';
    }
  }

  function initThemeSwitcher() {
    if (!themeToggleBtn) return;
    let themeMode = 0;
    const themes = [
      { name: 'Theme', bg: '#090b10', card: '#121620', gold: '#d4af37', text: '#e8ebf2' },
      { name: 'Parchment', bg: '#f4f1ea', card: '#ffffff', gold: '#8b5a2b', text: '#2c221e' },
      { name: 'Teal', bg: '#050b14', card: '#0f172a', gold: '#3ddbd9', text: '#f8fafc' },
    ];
    themeToggleBtn.addEventListener('click', () => {
      themeMode = (themeMode + 1) % themes.length;
      const th = themes[themeMode];
      document.documentElement.style.setProperty('--bg', th.bg);
      document.documentElement.style.setProperty('--bg-card', th.card);
      document.documentElement.style.setProperty('--gold', th.gold);
      document.documentElement.style.setProperty('--text-main', th.text);
      themeToggleBtn.textContent = th.name;
    });
  }

  async function stopActiveSession() {
    if (!isSending) return;
    activityStatus.textContent = 'Stopping…';
    if (activeSessionId) {
      try {
        await fetch(`/api/memory/multistream/sessions/${encodeURIComponent(activeSessionId)}/stop`, {
          method: 'POST',
        });
      } catch (_) {
        // ignore network errors on stop
      }
    } else if (activeFetchController) {
      activeFetchController.abort();
    }
  }

  async function continueActiveSession(sessionId, ckptEl, liveLineEl) {
    if (ckptEl) ckptEl.remove();
    if (liveLineEl) {
      liveLineEl.textContent = 'Continuing to next wave…';
    }
    activityStatus.textContent = 'Continuing…';
    try {
      await fetch(`/api/memory/multistream/sessions/${encodeURIComponent(sessionId)}/continue`, {
        method: 'POST',
      });
    } catch (_) {
      showToast('Could not continue session');
    }
  }

  async function resumeLatestSession() {
    try {
      const res = await fetch('/api/memory/multistream/sessions?limit=1');
      if (!res.ok) return;
      const data = await res.json();
      const latest = Array.isArray(data.sessions) ? data.sessions[0] : null;
      if (!latest || !latest.userQuery) return;

      if (latest.persona === 'librarian' || latest.persona === 'concierge') {
        setPersona(latest.persona);
      }

      if (welcomeMsg) welcomeMsg.hidden = true;
      const ts = latest.completedAt || latest.startedAt;
      const timeLabel = ts ? new Date(ts).toLocaleTimeString() : 'Previous';
      appendUserMessage(latest.userQuery, timeLabel);
      const bodyEl = appendAssistantPlaceholder(currentPersona, timeLabel);

      const answer = latest.finalAnswer || (latest.status === 'error' ? 'Session did not complete.' : '');
      const traceHtml = buildTraceHtml(latest, null, null);
      const statusTag = latest.status === 'stopped'
        ? '<div class="hub-quiet-note" style="margin-top:6px;">Stopped early — showing gathered synthesis.</div>'
        : '';
      bodyEl.innerHTML = `${formatMarkdown(answer)}${statusTag}${traceHtml}`;
      activityStatus.textContent = 'Resumed latest session';
      scrollToBottom();
    } catch (_) {
      // ignore resume errors and keep calm welcome message
    }
  }

  function bindEvents() {
    chatForm.addEventListener('submit', handleSubmit);
    if (stopBtn) {
      stopBtn.addEventListener('click', stopActiveSession);
    }

    btnConcierge.addEventListener('click', () => setPersona('concierge'));
    btnLibrarian.addEventListener('click', () => setPersona('librarian'));

    netStatusPill.addEventListener('click', () => {
      if (navigator.clipboard) {
        navigator.clipboard.writeText(shareUrl).then(() => showToast('Copied Library URL'));
      }
    });

    quickChips.addEventListener('click', (e) => {
      const btn = e.target.closest('button[data-prompt]');
      if (!btn) return;
      chatInput.value = btn.getAttribute('data-prompt');
      chatInput.focus();
    });
  }

  function buildTraceHtml(session, flatSteps, avgTokens) {
    const streams = Array.isArray(session?.streams) ? session.streams : [];
    const wavesRun = session?.wavesRun || 0;
    const totalHops = session?.totalHops || (Array.isArray(flatSteps) ? flatSteps.length : 0);
    const refinedCount = session?.totalRefinedClaims || 0;
    if (totalHops === 0 && streams.length === 0) return '';

    const parts = [];
    if (wavesRun > 0) parts.push(`${wavesRun} wave${wavesRun === 1 ? '' : 's'}`);
    if (streams.length > 0) parts.push(`${streams.length} stream${streams.length === 1 ? '' : 's'}`);
    parts.push(`${totalHops} hop${totalHops === 1 ? '' : 's'}`);
    if (refinedCount > 0) parts.push(`${refinedCount} claim${refinedCount === 1 ? '' : 's'} refined`);
    if (typeof avgTokens === 'number' && avgTokens > 0) parts.push(`~${avgTokens}t/hop`);

    const label = parts.join(' • ');
    let rowsHtml = '';
    if (Array.isArray(flatSteps) && flatSteps.length > 0) {
      rowsHtml = flatSteps
        .map((s) => `<div>#${escapeHtml(String(s.stepIndex || 1))} [${escapeHtml(s.panel || 'step')}] ${escapeHtml(s.action || '')}</div>`)
        .join('');
    } else if (streams.length > 0) {
      rowsHtml = streams
        .map((s) => `<div>W${escapeHtml(String(s.wave || 1))} [${escapeHtml(s.label || 'stream')}] ${escapeHtml(String(s.stepsCount || 0))} hops — ${escapeHtml((s.objective || '').slice(0, 90))}</div>`)
        .join('');
    }

    return `
      <details class="hub-quiet-trace">
        <summary>▸ ${escapeHtml(label)}</summary>
        <div class="hub-quiet-trace-list">${rowsHtml}</div>
      </details>
    `;
  }

  function renderLiveProgress(bodyEl, state) {
    const parts = [];
    if (state.wave > 0) parts.push(`Wave ${state.wave}`);
    if (state.streams > 0) parts.push(`${state.streams} stream${state.streams === 1 ? '' : 's'}`);
    if (state.hops > 0) parts.push(`${state.hops} hop${state.hops === 1 ? '' : 's'}`);
    if (state.claims > 0) parts.push(`${state.claims} refined`);
    const prefix = parts.length ? `${parts.join(' • ')} — ` : '';
    const detail = state.detail || 'Planning streams…';
    bodyEl.innerHTML = `
      <div class="hub-live-line">
        <span class="hub-net-dot" style="animation: pulse 1.1s infinite; flex-shrink: 0;"></span>
        <span class="hub-live-text">${escapeHtml(prefix + detail)}</span>
      </div>
    `;
    activityStatus.textContent = prefix + detail;
  }

  function renderCheckpointPrompt(bodyEl, ev, liveState) {
    const existing = bodyEl.querySelector('.hub-checkpoint');
    if (existing) existing.remove();

    const liveText = bodyEl.querySelector('.hub-live-text');
    if (liveText) {
      liveText.textContent = `Paused after wave ${ev.wave} (${ev.totalHops} hops, ${ev.totalRefinedClaims} claims refined)`;
    }
    activityStatus.textContent = `Checkpoint at wave ${ev.wave}`;

    const box = document.createElement('div');
    box.className = 'hub-checkpoint';
    box.innerHTML = `
      <div>Wave ${escapeHtml(String(ev.wave))} complete • ${escapeHtml(String(ev.totalHops))} hops • ${escapeHtml(String(ev.totalRefinedClaims))} claims refined. Run ${escapeHtml(String(ev.nextStreamsCount))} more follow-up stream${ev.nextStreamsCount === 1 ? '' : 's'}?</div>
      <div class="hub-checkpoint-actions">
        <button type="button" class="hub-btn" data-action="continue">Continue</button>
        <button type="button" class="hub-stop-btn" style="padding: 6px 12px; font-size: 0.8rem;" data-action="stop">Stop &amp; synthesize</button>
      </div>
    `;
    box.querySelector('[data-action="continue"]').addEventListener('click', () => {
      continueActiveSession(ev.sessionId, box, liveText);
      liveState.detail = `Starting wave ${ev.wave + 1}…`;
    });
    box.querySelector('[data-action="stop"]').addEventListener('click', () => {
      box.remove();
      stopActiveSession();
    });
    bodyEl.appendChild(box);
    scrollToBottom();
  }

  async function handleSubmit(e) {
    e.preventDefault();
    const query = chatInput.value.trim();
    if (!query || isSending) return;

    if (welcomeMsg) welcomeMsg.hidden = true;
    chatInput.value = '';
    activeFetchController = new AbortController();
    setRunningState(true);

    appendUserMessage(query);
    const bodyEl = appendAssistantPlaceholder(currentPersona);

    const liveState = { wave: 0, streams: 0, hops: 0, claims: 0, detail: 'Planning atomic streams…' };
    renderLiveProgress(bodyEl, liveState);

    try {
      const res = await fetch('/api/memory/multistream?stream=1', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          Accept: 'text/event-stream',
        },
        body: JSON.stringify({ query, persona: currentPersona, checkpointEveryWaves: 3 }),
        signal: activeFetchController.signal,
      });

      if (!res.ok || !res.body) {
        const errData = await res.json().catch(() => ({}));
        throw new Error(errData.error || 'Request failed');
      }

      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buffer = '';
      let finalPayload = null;
      let streamError = null;

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });

        let sepIdx;
        while ((sepIdx = buffer.indexOf('\n\n')) !== -1) {
          const chunk = buffer.slice(0, sepIdx);
          buffer = buffer.slice(sepIdx + 2);
          if (!chunk.trim()) continue;

          let evName = 'message';
          const dataLines = [];
          for (const line of chunk.split('\n')) {
            if (line.startsWith('event:')) evName = line.slice(6).trim();
            else if (line.startsWith('data:')) dataLines.push(line.slice(5).trim());
          }
          if (!dataLines.length) continue;

          let payload;
          try {
            payload = JSON.parse(dataLines.join('\n'));
          } catch (_) {
            continue;
          }

          if (evName === 'session_started') {
            activeSessionId = payload.sessionId || null;
          } else if (evName === 'wave_planned') {
            liveState.wave = payload.wave || liveState.wave + 1;
            liveState.streams += Array.isArray(payload.streams) ? payload.streams.length : 0;
            liveState.detail = `Running ${payload.streams?.length || 1} parallel stream${payload.streams?.length === 1 ? '' : 's'}…`;
            renderLiveProgress(bodyEl, liveState);
          } else if (evName === 'stream_hop') {
            liveState.hops += 1;
            const panel = payload.step?.panel || 'room';
            liveState.detail = `exploring ${panel}`;
            renderLiveProgress(bodyEl, liveState);
          } else if (evName === 'refinement_completed') {
            const added = payload.refinement?.committedClaims?.length || 0;
            liveState.claims += added;
            liveState.detail = payload.refinement?.done ? 'Synthesizing answer…' : 'Refining memory for next wave…';
            renderLiveProgress(bodyEl, liveState);
          } else if (evName === 'wave_checkpoint') {
            renderCheckpointPrompt(bodyEl, payload, liveState);
          } else if (evName === 'session_stopped') {
            liveState.detail = 'Synthesizing gathered findings…';
            renderLiveProgress(bodyEl, liveState);
          } else if (evName === 'done') {
            finalPayload = payload;
          } else if (evName === 'error') {
            streamError = payload.error || 'Stream error';
          }
        }
      }

      if (streamError && !finalPayload) {
        throw new Error(streamError);
      }

      if (finalPayload) {
        const answer = finalPayload.final_answer || finalPayload.answer || finalPayload.reply || '';
        const steps = finalPayload.trace?.steps || finalPayload.steps || [];
        const avgTokens = typeof finalPayload.avgTokensPerHop === 'number' ? finalPayload.avgTokensPerHop : null;
        const traceHtml = buildTraceHtml(finalPayload.session, steps, avgTokens);
        const statusTag = finalPayload.session?.status === 'stopped'
          ? '<div class="hub-quiet-note" style="margin-top:6px;">Stopped early — showing gathered synthesis.</div>'
          : '';
        bodyEl.innerHTML = `${formatMarkdown(answer)}${statusTag}${traceHtml}`;
      }
      activityStatus.textContent = 'Ready';
    } catch (err) {
      if (err && err.name === 'AbortError') {
        bodyEl.innerHTML = `<span style="color: var(--text-muted);">Stopped.</span>`;
      } else {
        bodyEl.innerHTML = `<span style="color: #ff8585;">${escapeHtml(err.message)}</span>`;
      }
      activityStatus.textContent = 'Ready';
    } finally {
      setRunningState(false);
      chatInput.focus();
      scrollToBottom();
    }
  }

  function appendUserMessage(text, timeLabel) {
    const el = document.createElement('div');
    el.className = 'hub-msg user';
    el.innerHTML = `
      <div class="hub-msg-meta">
        <span>You</span>
        <span>${escapeHtml(timeLabel || new Date().toLocaleTimeString())}</span>
      </div>
      <div class="hub-msg-body">${escapeHtml(text)}</div>
    `;
    messagesContainer.appendChild(el);
    scrollToBottom();
  }

  function appendAssistantPlaceholder(persona, timeLabel) {
    const el = document.createElement('div');
    el.className = 'hub-msg assistant';
    const title = persona === 'librarian' ? 'The Librarian' : 'Concierge';
    el.innerHTML = `
      <div class="hub-msg-meta">
        <strong>${title}</strong>
        <span>${escapeHtml(timeLabel || new Date().toLocaleTimeString())}</span>
      </div>
      <div class="hub-msg-body"></div>
    `;
    messagesContainer.appendChild(el);
    scrollToBottom();
    return el.querySelector('.hub-msg-body');
  }

  function scrollToBottom() {
    chatScroll.scrollTop = chatScroll.scrollHeight;
  }

  function escapeHtml(str) {
    if (str === null || str === undefined) return '';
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
    html = html.replace(/\*\*(.*?)\*\*/g, '<strong>$1</strong>');
    html = html.replace(/\*(.*?)\*/g, '<em>$1</em>');
    html = html.replace(/`([^`]+)`/g, '<code style="background:var(--bg-subtle);color:var(--teal);padding:2px 5px;border-radius:4px;font-family:var(--font-mono);font-size:0.85em;">$1</code>');
    html = html.replace(/\n\n/g, '<p style="margin: 8px 0;"></p>');
    html = html.replace(/\n/g, '<br/>');
    return html;
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
