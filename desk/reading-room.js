// The public-facing room shares the existing local Jarvis API and voice client.
// Panel administration lives at /workshop, not inside the room.
const $ = id => document.getElementById(id);
const choices = {
  chat: {
    place: 'THE FRONT DESK', title: 'Concierge', icon: '#bell',
    greeting: '“Welcome in. How can I help?”', byline: 'Concierge · Google Free Smart Router',
    label: 'Message for Concierge', placeholder: 'Ask Concierge to run panels, inspect shelves, or propose code…', send: 'Send'
  },
  work: {
    place: 'THE WORKROOM', title: 'The Librarian', icon: '#quill',
    greeting: 'Confer directly with The Librarian.', byline: 'Dedicated model · Code & folio verification',
    label: 'Message for The Librarian', placeholder: 'Ask The Librarian or review pending Concierge proposals…', send: 'Send to Librarian'
  },
  council: {
    place: 'THE COUNCIL ROOM', title: 'The Council', icon: '#council',
    greeting: 'Everyone is at the table. Speak, and the room answers together.', byline: 'Concierge · The Librarian · panel agents — all at once',
    label: 'Message for the Council', placeholder: 'Speak to the whole room…', send: 'Convene the Council'
  }
};
let mode = 'chat';
let sending = false;
let connected = false;
let polling = false;
let jobs = [];
let oldJobIds;
let chosenJob = null;
let renderedJournal = '';
let letters = [];
let chosenLetter = null;
let renderedMailbox = '';
let jarvisHistory = [];
let librarianHistory = [];
let councilHistory = [];
let currentLibrarianModel = 'gemini-4-hydrogen';
let currentRouterSnap = null;
const requested = new Set();
const announced = new Set();

function libraryVoiceWork() { return mode === 'work'; }

function renderActiveTranscript() {
  const list = $('messages');
  const note = $('welcomeNote');
  list.querySelectorAll('.bubble').forEach(el => el.remove());
  const hist = mode === 'council' ? councilHistory : (mode === 'work' ? librarianHistory : jarvisHistory);
  note.hidden = hist.length > 0;
  for (const m of hist) {
    if (mode === 'council') {
      appendMessage(m.text, m.role === 'user' ? 'You' : (m.sender || 'Council'), m.role === 'user' ? 'user' : 'assist', null, m.role !== 'user' && m.status === 'aligned' ? 'aligned' : null);
    } else {
      appendMessage(m.text, m.role === 'user' ? 'You' : (m.sender || (mode === 'work' ? 'The Librarian' : 'Concierge')), m.role === 'user' ? 'user' : 'assist', m.toolActions, m.model);
    }
  }
}

function updateModeMeta() {
  const meta = $('deskModelMeta');
  const sel = $('rrLibrarianModel');
  if (mode === 'council') {
    if (meta) meta.textContent = 'Council room · all members answer at once';
    if (sel) sel.hidden = true;
  } else if (mode === 'work') {
    if (meta) meta.textContent = `Model: ${currentLibrarianModel}`;
    if (sel) sel.hidden = false;
  } else {
    const active = currentRouterSnap?.recentDecisions?.[0]?.model || 'gemini-4-hydrogen';
    const slot = currentRouterSnap?.models?.find(m => m.id === active);
    if (meta) meta.textContent = `Smart Router · ${active}${slot ? ` · ${slot.remainingDaily}/${slot.rpdLimit} left` : ''}`;
    if (sel) sel.hidden = true;
  }
}

function setMode(next, focus = false) {
  if (!(next in choices)) return;
  mode = next;
  const copy = choices[mode];
  document.querySelectorAll('[data-mode]').forEach(button => {
    button.setAttribute('aria-pressed', String(button.dataset.mode === mode));
  });
  $('deskPlace').textContent = copy.place;
  $('deskTitle').textContent = copy.title;
  $('deskIcon').setAttribute('href', copy.icon);
  $('welcomeText').textContent = copy.greeting;
  $('welcomeByline').textContent = copy.byline;
  $('inputLabel').textContent = copy.label;
  $('inp').placeholder = copy.placeholder;
  if (!sending) $('sendLabel').textContent = copy.send;
  updateModeMeta();
  renderActiveTranscript();
  if (focus) $('inp').focus();
}

function appendMessage(text, who, role, toolActions = null, model = null) {
  if (typeof text !== 'string' || !text.trim()) return;
  const list = $('messages');
  const follow = role === 'user' || list.scrollHeight - list.scrollTop - list.clientHeight < 72;
  $('welcomeNote').hidden = true;
  const message = document.createElement('div');
  message.className = 'bubble';
  message.dataset.role = role;
  const label = document.createElement('span');
  label.className = 'byline';
  label.textContent = model ? `${who} · ${model}` : who;
  const content = document.createElement('p');
  content.textContent = text;
  message.append(label, content);
  if (Array.isArray(toolActions) && toolActions.length) {
    const tBox = document.createElement('div');
    tBox.className = 'bubble-tools';
    toolActions.forEach(a => {
      const row = document.createElement('div');
      row.textContent = `[${a.panel}] ${a.summary}${a.pendingVerificationId ? ' · Pending Librarian verification' : ''}`;
      tBox.appendChild(row);
    });
    message.appendChild(tBox);
  }
  list.appendChild(message);
  if (follow) list.scrollTop = list.scrollHeight;
}

async function request(path, input) {
  const options = input === undefined ? undefined : {
    method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify(input)
  };
  const response = await fetch('/api/jarvis' + path, options);
  if (!response.ok) throw new Error('Library request failed');
  return response.json();
}

async function loadSeparatedHistories() {
  try {
    const [jRes, lRes, mRes, cRes] = await Promise.all([
      fetch('/api/jarvis/chat').then(r => r.ok ? r.json() : null),
      fetch('/api/librarian/chat').then(r => r.ok ? r.json() : null),
      fetch('/api/models').then(r => r.ok ? r.json() : []),
      fetch('/api/council').then(r => r.ok ? r.json() : null)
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
    const sel = $('rrLibrarianModel');
    if (sel && Array.isArray(mRes)) {
      const list = mRes.filter(m => !/embed|bge/i.test(m));
      if (!list.includes(currentLibrarianModel)) list.unshift(currentLibrarianModel);
      sel.replaceChildren();
      list.forEach(m => {
        const opt = document.createElement('option');
        opt.value = m;
        opt.textContent = m;
        if (m === currentLibrarianModel) opt.selected = true;
        sel.appendChild(opt);
      });
    }
    updateModeMeta();
    renderActiveTranscript();
  } catch {}
}

// Also called by the existing voice client for a final microphone transcript.
async function sendJarvis(text, work = false) {
  if (sending || !text.trim()) return;
  const targetMode = work ? 'work' : mode;
  sending = true;
  $('sendbtn').disabled = true;
  $('composer').setAttribute('aria-busy', 'true');
  $('sendLabel').textContent = targetMode === 'work' ? 'Consulting Librarian…' : 'Routing…';
  appendMessage(text, 'You', 'user');
  try {
    const voiceOn = typeof mic !== 'undefined' && mic && !muted;
    if (targetMode === 'council') {
      const resp = await fetch('/api/council/message', {
        method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({ input: text })
      });
      if (!resp.ok || !resp.body) throw new Error('Council request failed');
      const reader = resp.body.getReader();
      const dec = new TextDecoder();
      let buf = '';
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        buf += dec.decode(value, { stream: true });
        let sep;
        while ((sep = buf.indexOf('\n\n')) >= 0) {
          const chunk = buf.slice(0, sep);
          buf = buf.slice(sep + 2);
          let ev = '';
          let data = '';
          for (const line of chunk.split('\n')) {
            if (line.startsWith('event:')) ev = line.slice(6).trim();
            else if (line.startsWith('data:')) data += line.slice(5).trim();
          }
          if (!data) continue;
          let payload;
          try { payload = JSON.parse(data); } catch { continue; }
          if (ev === 'reply') {
            appendMessage(payload.text, payload.sender || 'Council', 'assist', null,
              payload.status === 'aligned' ? 'aligned' : null);
          } else if (ev === 'done' && payload.error) {
            appendMessage(payload.error, 'Council', 'notice');
          }
        }
      }
    } else if (targetMode === 'work') {
      const resp = await fetch('/api/librarian/chat', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({ input: text })
      });
      const response = await resp.json();
      if (!resp.ok || !response.final_answer) throw new Error('Librarian reply missing');
      if (Array.isArray(response.history)) librarianHistory = response.history;
      if (response.model) currentLibrarianModel = response.model;
      updateModeMeta();
      appendMessage(response.final_answer, 'The Librarian', 'assist', null, response.model);
      if (typeof say === 'function') say(response.final_answer);
    } else {
      const response = await (voiceOn ? liveReply(text, false) : fetch('/api/concierge/chat', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({ input: text, voice: voiceOn })
      }).then(r => r.json()));
      if (!response || response.error || typeof response.final_answer !== 'string') {
        throw new Error('Concierge reply missing');
      }
      if (Array.isArray(response.history)) jarvisHistory = response.history;
      if (response.router) currentRouterSnap = response.router;
      updateModeMeta();
      if (response.job) requested.add(response.job);
      appendMessage(response.final_answer, 'Concierge', 'assist', response.toolActions, response.model);
      if (!response.spoken && typeof say === 'function') say(response.final_answer);
    }
    refreshRoom();
  } catch {
    appendMessage('I couldn’t confirm that reached the desk. Check Setup or try again.', 'Library', 'notice');
  } finally {
    sending = false;
    $('sendbtn').disabled = false;
    $('composer').removeAttribute('aria-busy');
    $('sendLabel').textContent = choices[mode].send;
  }
}

function workName(job) {
  return String(job.payload?.text || (job.owner === 'idle' ? 'Library initiative' : 'Untitled task')).trim();
}
function workState(job) {
  return ({
    queued: 'Waiting its turn', dispatched: 'At the worktable', working: 'In progress',
    done: 'Report ready', failed: 'Needs attention', expired: 'Didn’t finish in time',
    cancelled: 'Cancelled'
  })[job.status] || 'Status unavailable';
}
function showReport(job) {
  $('journalDetail').hidden = !job;
  if (!job) return;
  $('journalTask').textContent = workName(job);
  $('journalReport').textContent =
    job.result?.final_answer || workState(job) + '.';
  $('journalList').querySelectorAll('[data-job]').forEach(b =>
    b.setAttribute('aria-pressed', String(b.dataset.job === job.id)));
}
function renderJournal() {
  const list = $('journalList');
  const recent = [...jobs].reverse().slice(0, 12);
  const key = JSON.stringify([connected, recent.map(job => [job.id, job.status, workName(job), job.result?.final_answer])]);
  if (key === renderedJournal) return;
  renderedJournal = key;
  const priorFocus = list.contains(document.activeElement) ? document.activeElement.dataset.job : null;
  list.replaceChildren();
  if (!recent.length) {
    const empty = document.createElement('p');
    empty.textContent = connected ? 'Nothing in the Journal yet.' : 'The Journal is unavailable while The Library reconnects.';
    list.appendChild(empty);
  }
  for (const job of recent) {
    const item = document.createElement('button');
    item.className = 'journal-item';
    item.type = 'button';
    item.dataset.job = job.id;
    item.setAttribute('aria-pressed', 'false');
    const badge = document.createElement('small');
    badge.textContent = (job.owner === 'idle' ? 'Librarian’s initiative · ' : '') + workState(job);
    item.append(badge, document.createTextNode(workName(job).slice(0, 120)));
    item.onclick = () => { chosenJob = job.id; showReport(job); };
    list.appendChild(item);
    if (item.dataset.job === priorFocus) item.focus();
  }
  const chosen = recent.find(job => job.id === chosenJob);
  if (!chosen) chosenJob = null;
  showReport(chosen);
}

function connectLabel(text, state) {
  const tag = $('roomStatus');
  if (tag.textContent !== text) tag.textContent = text;
  tag.dataset.state = state;
}

// ---- The Mailbox: letters are folios ---------------------------------------

function letterBadge(count) {
  const badge = $('mailBadge');
  const shown = Math.max(0, Number(count) || 0);
  badge.textContent = shown > 99 ? '99+' : String(shown);
  badge.hidden = shown === 0;
}

async function loadLetters() {
  const response = await fetch('/api/letters');
  if (!response.ok) throw new Error('Mailbox request failed');
  return response.json();
}

function letterWhen(letter) {
  try {
    return new Date(letter.created_at).toLocaleString([], {month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit'});
  } catch { return ''; }
}

function renderMailbox() {
  const list = $('mailboxList');
  const key = JSON.stringify([connected, letters.map(letter => [letter.id, letter.status, letter.subject, letter.body])]);
  if (key === renderedMailbox) return;
  renderedMailbox = key;
  list.replaceChildren();
  if (!letters.length) {
    const empty = document.createElement('p');
    empty.textContent = connected ? 'The mailbox is empty. The Librarian’s morning letter will arrive at dawn.' :
      'The mailbox is unavailable while The Library reconnects.';
    list.appendChild(empty);
  }
  for (const letter of letters) {
    const item = document.createElement('button');
    item.className = 'journal-item';
    item.type = 'button';
    item.dataset.letter = letter.id;
    item.setAttribute('aria-pressed', String(chosenLetter === letter.id));
    const badge = document.createElement('small');
    const kind = letter.letter_type === 'morning' ? 'Morning letter' :
      letter.letter_type === 'reply' ? 'Reply' : 'Letter';
    badge.textContent = `${kind} · ${letter.status === 'unread' ? 'unread' : letter.status} · ${letterWhen(letter)}`;
    item.append(badge, document.createTextNode((letter.subject || letter.id).slice(0, 120)));
    item.onclick = () => openLetter(letter.id);
    list.appendChild(item);
  }
  showLetter(letters.find(letter => letter.id === chosenLetter));
}

function showLetter(letter) {
  $('letterDetail').hidden = !letter;
  if (!letter) return;
  $('letterSubject').textContent = letter.subject || letter.id;
  const delivered = Object.entries(letter.delivered || {}).filter(([, at]) => at).map(([ch]) => ch);
  $('letterMeta').textContent = `From ${letter.from} · To ${letter.to} · Thread ${letter.thread_id}` +
    (letter.reply_to?.length ? ` · replies to ${letter.reply_to.length} letter(s)` : '') +
    (delivered.length ? ` · delivered: ${delivered.join(', ')}` : '');
  $('letterBody').textContent = letter.body || '';
  $('letterReply').value = '';
  $('letterReplyForm').dataset.thread = letter.thread_id || '';
  $('letterReplyForm').dataset.reply = letter.id || '';
  $('letterReplyForm').dataset.to = letter.from || 'Librarian';
  $('letterReplyForm').dataset.subject = letter.subject || '';
  $('letterStatus').textContent = '';
}

async function openLetter(id) {
  chosenLetter = id;
  const letter = letters.find(l => l.id === id);
  showLetter(letter);
  if (letter?.status === 'unread') {
    try {
      await fetch('/api/letters/read', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({letter_id: id})});
      const fresh = await loadLetters();
      letters = fresh.letters || [];
      letterBadge(fresh.unread);
    } catch { /* the letter is still readable; the mark simply didn’t stick */ }
  }
  renderMailbox();
}

async function sendLetterReply(event) {
  event.preventDefault();
  const form = $('letterReplyForm');
  const body = $('letterReply').value.trim();
  if (!body || $('letterReplyBtn').disabled) return;
  $('letterReplyBtn').disabled = true;
  $('letterStatus').textContent = 'Sealing the reply…';
  try {
    const response = await fetch('/api/letters/send', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({
        from: 'Operator', to: form.dataset.to || 'Librarian',
        subject: 'Re: ' + (form.dataset.subject || 'your letters'),
        body, thread_id: form.dataset.thread || undefined,
        reply_to: form.dataset.reply ? [form.dataset.reply] : undefined
      })
    });
    if (!response.ok) throw new Error('send failed');
    $('letterStatus').textContent = 'Reply sealed and sent. The Librarian will answer.';
    $('letterReply').value = '';
    const fresh = await loadLetters();
    letters = fresh.letters || [];
    letterBadge(fresh.unread);
    renderMailbox();
  } catch {
    $('letterStatus').textContent = 'The reply didn’t seal. Try again from the desk.';
  } finally {
    $('letterReplyBtn').disabled = false;
  }
}
function updateLibrarian(state) {
  const text = state.running ? 'At work' :
    !state.worker ? 'Away from the worktable' :
    /^waiting\b/i.test(String(state.provider || state.phase || '')) ? 'Waiting on the local model' :
    state.queue > 0 ? 'Work waiting' :
    state.idle ? 'In the workroom' : 'Ready for a task';
  $('librarianPresence').textContent = text;
}
async function refreshRoom() {
  if (polling) return;
  polling = true;
  try {
    const state = await request('/status');
    if (!state || !Array.isArray(state.jobs)) throw new Error('Library status missing');
    jobs = state.jobs.filter(job => typeof job?.id === 'string');
    connected = true;
    connectLabel('Room open', 'online');
    updateLibrarian(state);
    if (state.letters) letterBadge(state.letters.unread);
    if ($('mailbox').open) {
      try {
        const fresh = await loadLetters();
        letters = fresh.letters || [];
      } catch { /* keep the last snapshot */ }
    }
    for (const job of jobs) {
      if (typeof job.result?.final_answer !== 'string' || announced.has(job.id)) continue;
      if (requested.has(job.id) || (job.owner !== 'idle' && oldJobIds && !oldJobIds.get(job.id))) {
        announced.add(job.id);
        requested.delete(job.id);
        appendMessage(job.result.final_answer, 'The Librarian', 'assist');
        if ((job.owner === 'concierge' || job.owner === 'jarvis') && typeof say === 'function') say(job.result.final_answer);
      }
    }
    oldJobIds = new Map(jobs.map(job => [job.id, Boolean(job.result?.final_answer)]));
  } catch {
    connected = false;
    connectLabel('Reconnecting', 'offline');
    $('librarianPresence').textContent = 'Status unavailable';
  } finally {
    if ($('journal').open) renderJournal();
    if ($('mailbox').open) renderMailbox();
    polling = false;
  }
}

document.querySelectorAll('[data-mode]').forEach(button => {
  button.onclick = () => setMode(button.dataset.mode, true);
});
$('composer').onsubmit = event => {
  event.preventDefault();
  const text = $('inp').value.trim();
  if (!text || sending) return;
  $('inp').value = '';
  sendJarvis(text, mode === 'work');
};
$('inp').onkeydown = event => {
  if (event.key === 'Enter' && !event.shiftKey && !event.isComposing && event.keyCode !== 229) {
    event.preventDefault();
    $('composer').requestSubmit();
  }
};
$('openJournal').onclick = () => { renderJournal(); $('journal').showModal(); };
$('closeJournal').onclick = () => $('journal').close();
$('openMailbox').onclick = async () => {
  try {
    const fresh = await loadLetters();
    letters = fresh.letters || [];
    letterBadge(fresh.unread);
  } catch { /* keep the last snapshot */ }
  renderMailbox();
  $('mailbox').showModal();
};
$('closeMailbox').onclick = () => $('mailbox').close();
$('letterReplyForm').onsubmit = sendLetterReply;
if ($('openSetup')) $('openSetup').onclick = () => window.LibrarySetup?.open(1);
if ($('rrLibrarianModel')) {
  $('rrLibrarianModel').onchange = async (e) => {
    const model = e.target.value;
    if (!model) return;
    await fetch('/api/chat/model', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({ model })
    }).catch(() => {});
    currentLibrarianModel = model;
    updateModeMeta();
  };
}
setMode('chat');
loadSeparatedHistories();
if (window.LibrarySetup) {
  window.LibrarySetup.init({ onComplete: () => loadSeparatedHistories() });
}
refreshRoom();
setInterval(refreshRoom, 1600);
