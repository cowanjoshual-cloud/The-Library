// The public-facing room shares the existing local Jarvis API and voice client.
// Panel administration lives at /workshop, not inside the room.
const $ = id => document.getElementById(id);
const choices = {
  chat: {
    place: 'THE FRONT DESK', title: 'Jarvis', icon: '#bell',
    greeting: '“Welcome in. How can I help?”', byline: 'Jarvis, your concierge',
    label: 'Message for Jarvis', placeholder: 'Ask Jarvis anything…', send: 'Send'
  },
  work: {
    place: 'THE WORKROOM', title: 'The Librarian', icon: '#quill',
    greeting: 'Leave a task at the worktable.', byline: 'Find progress and reports in the Journal',
    label: 'Task for the Librarian', placeholder: 'What should the Librarian work on?', send: 'Assign task'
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
const requested = new Set();
const announced = new Set();

function libraryVoiceWork() { return mode === 'work'; }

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
  if (focus) $('inp').focus();
}

function appendMessage(text, who, role) {
  if (typeof text !== 'string' || !text.trim()) return;
  const list = $('messages');
  const follow = role === 'user' || list.scrollHeight - list.scrollTop - list.clientHeight < 72;
  $('welcomeNote').hidden = true;
  const message = document.createElement('div');
  message.className = 'bubble';
  message.dataset.role = role;
  const label = document.createElement('span');
  label.className = 'byline';
  label.textContent = who;
  const content = document.createElement('p');
  content.textContent = text;
  message.append(label, content);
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

// Also called by the existing voice client for a final microphone transcript.
async function sendJarvis(text, work = false) {
  if (sending || !text.trim()) return;
  sending = true;
  $('sendbtn').disabled = true;
  $('composer').setAttribute('aria-busy', 'true');
  $('sendLabel').textContent = work ? 'Sending task…' : 'Sending…';
  appendMessage(text, 'You', 'user');
  try {
    const voiceOn = typeof mic !== 'undefined' && mic && !muted;
    const response = await (voiceOn ? liveReply(text, work) : request('', {input: text, work}));
    if (!response || response.error || typeof response.final_answer !== 'string') {
      throw new Error('Jarvis reply missing');
    }
    if (response.job) requested.add(response.job);
    appendMessage(response.final_answer, 'Jarvis', 'assist');
    if (!response.spoken && typeof say === 'function') say(response.final_answer);
    refreshRoom();
  } catch {
    appendMessage('I couldn’t confirm that reached the desk. Check the Journal before sending it again.', 'Library', 'notice');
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
    for (const job of jobs) {
      if (typeof job.result?.final_answer !== 'string' || announced.has(job.id)) continue;
      if (requested.has(job.id) || (job.owner !== 'idle' && oldJobIds && !oldJobIds.get(job.id))) {
        announced.add(job.id);
        requested.delete(job.id);
        appendMessage(job.result.final_answer, 'The Librarian', 'assist');
        if (job.owner === 'jarvis' && typeof say === 'function') say(job.result.final_answer);
      }
    }
    oldJobIds = new Map(jobs.map(job => [job.id, Boolean(job.result?.final_answer)]));
  } catch {
    connected = false;
    connectLabel('Reconnecting', 'offline');
    $('librarianPresence').textContent = 'Status unavailable';
  } finally {
    if ($('journal').open) renderJournal();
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
setMode('chat');
refreshRoom();
setInterval(refreshRoom, 1600);
