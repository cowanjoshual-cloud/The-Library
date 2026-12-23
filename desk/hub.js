// desk/hub.js - Calm conversation-first client for The Library
// All tiered memory, hybrid retrieval, consolidation, and conflict checks run autonomously on the server.
(function () {
  'use strict';

  let currentPersona = 'concierge';
  let isSending = false;
  let shareUrl = `${window.location.origin}/hub`;
  let toastTimer = null;

  const chatScroll = document.getElementById('chatScroll');
  const messagesContainer = document.getElementById('messagesContainer');
  const chatForm = document.getElementById('chatForm');
  const chatInput = document.getElementById('chatInput');
  const sendBtn = document.getElementById('sendBtn');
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
  }

  function showToast(msg) {
    if (!hubToast) return;
    hubToast.textContent = msg;
    hubToast.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { hubToast.hidden = true; }, 2200);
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

  function bindEvents() {
    chatForm.addEventListener('submit', handleSubmit);

    btnConcierge.addEventListener('click', () => {
      currentPersona = 'concierge';
      btnConcierge.classList.add('active');
      btnLibrarian.classList.remove('active');
      agentNameDisplay.textContent = 'Concierge';
      chatInput.placeholder = 'Talk to Concierge…';
    });

    btnLibrarian.addEventListener('click', () => {
      currentPersona = 'librarian';
      btnLibrarian.classList.add('active');
      btnConcierge.classList.remove('active');
      agentNameDisplay.textContent = 'The Librarian';
      chatInput.placeholder = 'Ask The Librarian…';
    });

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

  async function handleSubmit(e) {
    e.preventDefault();
    const query = chatInput.value.trim();
    if (!query || isSending) return;

    isSending = true;
    chatInput.value = '';
    sendBtn.disabled = true;
    activityStatus.textContent = currentPersona === 'librarian' ? 'The Librarian is thinking…' : 'Concierge is thinking…';

    appendUserMessage(query);
    const bodyEl = appendAssistantPlaceholder(currentPersona);

    try {
      const res = await fetch('/api/memory/adventure', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ query, persona: currentPersona, maxSteps: 6 }),
      });

      const out = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(out.error || 'Request failed');

      const answer = out.final_answer || out.answer || out.reply || '';
      const steps = out.trace?.steps || out.steps || [];
      const avgTokens = typeof out.avgTokensPerHop === 'number' ? out.avgTokensPerHop : null;

      let traceHtml = '';
      if (steps.length > 0) {
        const label = `${steps.length} internal step${steps.length === 1 ? '' : 's'}${avgTokens ? ` • ~${avgTokens}t/hop` : ''}`;
        traceHtml = `
          <details class="hub-quiet-trace">
            <summary>▸ ${escapeHtml(label)}</summary>
            <div class="hub-quiet-trace-list">
              ${steps.map(s => `<div>#${escapeHtml(String(s.stepIndex || 1))} [${escapeHtml(s.panel || 'step')}] ${escapeHtml(s.action || '')}</div>`).join('')}
            </div>
          </details>
        `;
      }

      bodyEl.innerHTML = `${formatMarkdown(answer)}${traceHtml}`;
      activityStatus.textContent = 'Ready';
    } catch (err) {
      bodyEl.innerHTML = `<span style="color: #ff8585;">${escapeHtml(err.message)}</span>`;
      activityStatus.textContent = 'Ready';
    } finally {
      isSending = false;
      sendBtn.disabled = false;
      chatInput.focus();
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
    const title = persona === 'librarian' ? 'The Librarian' : 'Concierge';
    el.innerHTML = `
      <div class="hub-msg-meta">
        <strong>${title}</strong>
        <span>${new Date().toLocaleTimeString()}</span>
      </div>
      <div class="hub-msg-body">
        <span style="color: var(--text-muted); font-style: italic; display: inline-flex; align-items: center; gap: 8px;">
          <span class="hub-net-dot" style="animation: pulse 1.1s infinite;"></span>
          Working on it…
        </span>
      </div>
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
