// Copyright (c) 2026 Ryan Ven
// SPDX-License-Identifier: Apache-2.0
{
const { invoke } = window.__TAURI__.core, { listen } = window.__TAURI__.event;
const $ = id => document.getElementById(id), main = $('main');
const ICONS = { store: '<path d="M4 5h16v4H4zM6 9v10h12V9M10 13h4"/>', bin: '<path d="M5 7h14M10 7V4h4v3M7 7l1 13h8l1-13"/>', undo: '<path d="M9 7L4 12l5 5M4 12h10a6 6 0 016 6"/>', down: '<path d="M6 9l6 6 6-6"/>', tick: '<path d="M5 12l5 5 9-10"/>', talk: '<path d="M4 5h12v9H9l-5 4zM19 9v11l-4-3h-4"/>', plus: '<path d="M12 5v14M5 12h14"/>', read: '<path d="M4 5h7a2 2 0 012 2v12a2 2 0 00-2-2H4zM20 5h-5a2 2 0 00-2 2"/>', edit: '<path d="M4 20l4-1L19 8l-3-3L5 16z"/>', cmd: '<path d="M5 7l5 5-5 5M12 17h7"/>', no: '<path d="M6 6l12 12M18 6L6 18"/>', box: '<path d="M12 3l8 4.5v9L12 21l-8-4.5v-9zM4 7.5l8 4.5 8-4.5M12 12v9"/>', pause: '<path d="M8 5v14M16 5v14"/>', play: '<path d="M7 5l12 7-12 7z"/>', info: '<circle cx="12" cy="12" r="9"/><path d="M12 11v5M12 8v.01"/>', clip: '<path d="M20 11l-8.5 8.5a5 5 0 01-7-7L13 4a3.5 3.5 0 015 5l-8.5 8.5a2 2 0 01-3-3L14 7"/>', folder: '<path d="M3 7a2 2 0 012-2h4l2 2h8a2 2 0 012 2v8a2 2 0 01-2 2H5a2 2 0 01-2-2z"/>', leaf: '<path d="M5 19c0-9 5-14 14-14 0 9-5 14-14 14zM5 19l7-7"/>', find: '<circle cx="11" cy="11" r="6"/><path d="M16 16l4 4"/>', net: '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3a14 14 0 010 18M12 3a14 14 0 000 18"/>' };
const icon = name => `<svg viewBox="0 0 24 24" aria-hidden="true">${ICONS[name]}</svg>`;
// Characters that could hide or reorder text are made visible, so what you approve is what it says.
const HIDDEN = /[\u0000-\u0008\u000b-\u001f\u007f-\u009f\u200e\u200f\u2028-\u202e\u2066-\u2069]/g;
const esc = text => String(text ?? '').replace(/\r\n/g, '\n').replace(HIDDEN, '\ufffd').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const AGENTS = { claude: { name: 'Claude', letter: 'C' }, codex: { name: 'Codex', letter: 'X' }, agy: { name: 'Antigravity', letter: 'A' }, local: { name: 'Local Model', letter: 'L' } };
const LABELS = { ask: ['Needs your answer', 1], work: ['Working', 0], review: ['Ready to review', 1], blocked: ['Blocked: check the changes', 1], read: ['Answered', 0], kept: ['Kept', 0], gone: ['Discarded', 0], same: ['No changes', 0], failed: ['Didn’t finish', 0], stopped: ['Stopped', 0] };
const S = { ready: false, trouble: '', view: 'start', at: null, tab: 'chat', open: false, pick: ['claude'], write: true, here: false, light: false, project: null, closing: false, choice: {}, chats: {}, menu: null, notify: true, billing: {}, link: null, archive: { days: null, older: 0 }, sure: null,
  data: { paused: false, projects: [], manualProjects: [], workareas: [], targets: [], runs: [], boxes: {} }, boxPlan: {}, live: {}, logs: {}, reviews: {}, usage: {}, checks: {}, fields: {}, shut: new Set(), pane: 'changes', files: {}, look: null, attached: [], term: null, net: {}, netWatch: null, work: {}, servers: null, skills: null, lounge: { local: true, list: [], pick: ['claude', 'codex', 'agy'], seen: null, busy: false, error: '', helper: '', here: false }, pulls: {}, tools: { servers: [], projects: {} }, wf: { data: null, project: null, busy: false, error: '', preview: null }, use: { search: false, helpers: false, skills: true, memory: true, tools: true } };
try { for (const [key, on] of Object.entries(JSON.parse(localStorage.getItem('use')) ?? {})) if (key in S.use) S.use[key] = on === true; } catch { /* the usual choices */ }
try { for (const [key, kept] of Object.entries(JSON.parse(localStorage.getItem('choice')) ?? {})) if (key in AGENTS) S.choice[key] = { model: String(kept.model ?? ''), effort: String(kept.effort ?? '') }; } catch { /* each program's own */ }
try { S.notify = localStorage.getItem('notify') !== 'off'; } catch { /* on */ }

// Talking to the engine -------------------------------------------------------
const waiting = new Map();
let asked = 0;
function call(method, params = {}) {
  const id = ++asked;
  return new Promise((done, fail) => {
    waiting.set(id, { done, fail });
    invoke('engine_send', { line: JSON.stringify({ id, method, params }) }).catch(error => { waiting.delete(id); fail(new Error(error)); });
  });
}
const attempt = work => Promise.resolve(work).catch(error => toast(error.message));

function hear(line) {
  let found;
  try { found = JSON.parse(line); } catch { return; }
  if (!found.event) {
    const each = waiting.get(found.id);
    waiting.delete(found.id);
    if (each) 'error' in found ? each.fail(new Error(found.error)) : each.done(found.result);
    return;
  }
  if (found.event === 'terminal') { if (S.term?.id === found.terminal) S.term.screen.write(found.text); else early.push(found); return; }
  if (found.event === 'terminal-closed') { closedTerminal(found.terminal, found.problem); return; }
  if (found.event === 'network') { addNetEvent(found.box, found.record); return; }
  if (found.event === 'network-closed') { const net = netOf(found.box); net.watching = false; if (found.problem) net.error = found.problem; if (S.netWatch === found.box) S.netWatch = null; draw(); return; }
  if (found.event === 'lounge') { attempt(findLounge()); return; }
  if (found.event === 'box') {
    const now = S.work[found.kind];
    if (now?.busy) {
      now.lines = [...now.lines, found.text].slice(-12);
      const pre = S.view === 'boxes' && main.querySelector(`[data-built="${found.kind}"]`);
      if (pre) pre.textContent = now.lines.map(line => String(line ?? '').replace(/\r\n/g, '\n').replace(HIDDEN, '\ufffd')).join('\n');
      else draw();
    }
    return;
  }
  const live = S.live[found.ticket];
  if (found.event === 'finished') ended.add(found.ticket);
  if (!live) return;
  if (live.agent !== 'local' && found.event === 'plan') {
    live.coffeeSource = found.boxed ? 'box' : 'pc';
    if (found.boxed) S.boxPlan[live.agent] = { limits: found.limits, extra: found.extra };
    Coffee.update(live.coffeeSource, found.limits, Date.now(), live.agent);
    return;
  }
  if (found.event === 'run' && found.kind === 'plan_live') {
    if (live.agent !== 'local') Coffee.update(live.coffeeSource || (live.here || !S.data.boxes[live.agent] ? 'pc' : 'box'), [found.data], Date.now(), live.agent);
    return;
  }
  if (found.event === 'notice') live.notices.push(found.text);
  if (found.event === 'began') {
    const key = keyOf(live);
    Object.assign(live, { run: found.run, workspace: found.workspace });
    S.logs[found.run] = [];
    delete S.reviews[found.workspace];
    if (S.at === key) S.at = found.workspace;
    if (!live.here && live.agent in AGENTS) loadNet(live.agent);
    attempt(refresh());
  }
  if (found.event === 'run') {
    if (found.kind === 'text_delta') {
      live.streaming = String(found.data?.text ?? '');
      if (S.view === 'run' && current()?.live === live) {
        if ($('stream')) paintStream(live);
        else draw();
      }
      return;
    }
    if (found.kind === 'usage_live') {
      live.liveUsage = found.data;
      const chip = S.view === 'run' && current()?.live === live ? $('live-usage') : null;
      if (chip) { chip.textContent = fmtUsage(live.liveUsage, true); return; }
      draw();
      return;
    }
    if (found.kind === 'text') live.streaming = '';
    if (found.kind === 'usage' || found.kind === 'ended') live.liveUsage = null;
    if (found.kind === 'ended') live.streaming = '';
    (S.logs[live.run] ??= []).push({ kind: found.kind, data: found.data });
    if (found.kind === 'approval_needed') { live.question = found.data; if (!live.rest || live.here || found.data.each) { Crew.chime('ask'); nudge(`${who(live.agent)} needs your answer`, live.prompt.trim().split('\n')[0], keyOf(live)); } }
    if (found.kind === 'approval_answered' || found.kind === 'ended') live.question = null;
  }
  if (found.event === 'finished') {
    if (found.error) toast(found.error);
    if (!live.run && S.at === keyOf(live)) { S.fields.draft = live.prompt; go('start'); }  // it never began, so the words come back
    if (!found.error && S.logs[live.run]?.findLast(event => event.kind === 'ended')?.data.status === 'done') { cheer(keyOf(live)); Crew.chime('done'); }
    live.streaming = '';
    live.liveUsage = null;
    if (!live.here && live.agent in AGENTS) loadNet(live.agent);
    delete S.live[found.ticket];
    delete S.reviews[live.workspace];
    delete S.files[live.workspace];
    if (!live.queued) nudge(found.error || S.logs[live.run]?.findLast(event => event.kind === 'ended')?.data.status !== 'done' ? `${who(live.agent)} stopped` : `${who(live.agent)} is done`, live.prompt.trim().split('\n')[0], keyOf(live));
    const went = !found.error && S.logs[live.run]?.findLast(event => event.kind === 'ended')?.data.status === 'done';
    attempt(refresh().then(() => live.queued && next(live, went)));
  }
  draw();
}

const ended = new Set();
let streamFrame = null;
function paintStream(live) {
  if (streamFrame) return;
  streamFrame = requestAnimationFrame(() => {
    streamFrame = null;
    const el = S.view === 'run' && current()?.live === live ? $('stream') : null;
    if (!el) return;
    el.innerHTML = Text.html(live.streaming, esc);
    const chat = $('chat');
    if (chat && chat.scrollHeight - chat.scrollTop - chat.clientHeight < 120) chat.scrollTop = chat.scrollHeight;
  });
}
const allTargets = () => S.data.targets?.length ? S.data.targets : (S.data.projects ?? []).map(path => ({ path, kind: 'project', workarea: null }));
const targetInfo = path => allTargets().find(each => each.path === path);
const targetKind = path => targetInfo(path)?.kind ?? (S.data.projects?.includes(path) ? 'project' : 'workarea');
const loungeProject = () => S.data.projects.includes(S.project) ? S.project : S.data.projects[0] ?? null;
const coffeeFor = (agent, boxed, model = '') => agent === 'local' ? '' : agent === 'agy' ? Coffee.slot(boxed, 'agy', Coffee.poolFor(model)) : Coffee.slot(boxed, agent);
const planFor = key => (key !== 'local' && !S.here && S.data.boxes[key] ? (S.boxPlan[key] ?? (key === 'claude' ? null : S.usage[key])) : S.usage[key]);
async function refresh() {
  const [data, archived] = await Promise.all([call('state'), call('archive')]);
  Object.assign(S, { data, archive: archived });
  for (const run of S.data.runs) {
    if (!run.ticket || S.live[run.ticket] || ended.has(run.ticket)) continue;  // it may have ended while this answer was on its way
    // The page was reloaded while this was running.
    const live = S.live[run.ticket] = { ticket: run.ticket, agent: run.provider, prompt: run.prompt, project: run.project, here: run.here, run: run.id, workspace: run.workspace, notices: [], question: null, streaming: '', liveUsage: null };
    S.logs[run.id] = await call('events', { run: run.id });
    const last = S.logs[run.id].findLast(event => event.kind.startsWith('approval_'));
    if (last?.kind === 'approval_needed') live.question = last.data;
  }
  const paths = allTargets().map(each => each.path);
  if (!paths.includes(S.project)) S.project = paths[0] ?? null;
  load();
  draw();
}

// Fetch what the open conversation needs.
function load() {
  const group = S.view === 'run' && current();
  if (!group) { stopNetWatch(); return; }
  for (const run of group.runs) if (!S.logs[run.id]) {
    S.logs[run.id] = [];
    attempt(call('events', { run: run.id }).then(events => { S.logs[run.id] = events; draw(); }));
  }
  if (group.box && !S.net[group.box]?.status && !S.net[group.box]?.busy && !S.net[group.box]?.error) loadNet(group.box);
  if (S.pane === 'network' && group.box) watchNet(group.box);
  else stopNetWatch();
  if (S.pane === 'files') loadFiles(place(group));
  // Reading the changes ends a terminal in that box, so it waits until you look at them.
  if (group.changes === 'open' && !group.live && !S.reviews[group.workspace] && !(S.term?.workspace === group.workspace && S.pane !== 'changes')) {
    const now = S.reviews[group.workspace] = { loading: true };
    call('review', { workspace: group.workspace }).then(found => ({ ...found, parts: Diff.files(found.diff) }), error => ({ error: error.message }))
      .then(found => { if (S.reviews[group.workspace] === now) S.reviews[group.workspace] = found; draw(); });
  }
}

// Conversations: every run in one copy of a project belongs together -----------
const keyOf = live => live.workspace ?? live.into ?? live.ticket;
function groups() {
  const found = new Map();
  for (const run of S.data.runs) {
    const key = run.workspace ?? run.id;
    if (!found.has(key)) found.set(key, { key, runs: [], workspace: run.workspace, changes: run.changes, branch: run.branch, pull: run.pull, workforce: run.workforce, workspaceKind: run.workspaceKind ?? 'project', applied: run.applied, agent: run.provider, project: run.project, box: run.box, here: run.here, archived: run.archived, started: run.started, live: null });
    found.get(key).runs.unshift(run);
  }
  for (const live of Object.values(S.live)) {
    const key = keyOf(live);
    if (!found.has(key)) found.set(key, { key, runs: [], workspace: null, changes: null, workspaceKind: targetKind(live.project), agent: live.agent, project: live.project, started: new Date().toISOString(), box: live.here ? null : live.agent, here: live.here });
    found.get(key).live = live;
  }
  return [...found.values()].map(group => ({ ...group, title: (group.runs[0]?.prompt ?? group.live.prompt).trim().split('\n')[0], status: statusOf(group) }))
    .sort((a, b) => b.started.localeCompare(a.started));
}
function statusOf({ live, runs, changes, workspace }) {
  if (live) return live.question ? 'ask' : 'work';
  const last = runs.at(-1);
  if (changes === 'open') return S.reviews[workspace]?.problems?.length ? 'blocked' : 'review';
  if (changes === 'accepted') return 'kept';
  if (changes === 'rejected') return 'gone';
  if (last.status === 'failed') return 'failed';
  if (last.status !== 'done') return 'stopped';
  return last.mode === 'read' ? 'read' : 'same';
}
const current = () => groups().find(group => group.key === S.at);
const folder = path => path ? path.split(/[\\/]/).filter(Boolean).at(-1) : 'Project';
// The agent's character, or its letter when the crew is switched off.
const mark = (agent, pose = 'idle', size = 1) => Crew.look.crew && agent in AGENTS ? Crew.canvas(agent, pose, size) : `<span class="mark ${agent in AGENTS ? agent : 'local'}" aria-hidden="true">${AGENTS[agent]?.letter ?? '?'}</span>`;
const called = (agent, group) => Crew.name(agent, S.servers, agent === 'local' ? chosen(agent, group).model : '') ?? 'An agent';
const glad = {};  // what just went well, for a few seconds
function cheer(key) { glad[key] = Date.now() + 4000; setTimeout(draw, 4100); }
function poseOf({ key, live, status }) {
  if (live) return live.question ? 'ask' : live.queued && !live.run ? 'queue' : live.run ? Crew.doing(S.logs[live.run] ?? [], tool => DOING[tool]?.[0]) : 'think';
  if (S.data.paused) return 'sleep';
  if (glad[key] > Date.now()) return 'done';
  return ['blocked', 'failed'].includes(status) ? 'sad' : 'idle';
}
const SAYS = { think: 'is thinking', read: 'is reading', edit: 'is editing', cmd: 'is running something', search: 'is searching', ask: 'needs your answer', oops: 'hit a problem', sad: 'needs a hand', done: 'is done!', sleep: 'is asleep while everything is paused', idle: 'is ready when you are', queue: 'has your next note ready', mug: 'is taking a cozy sip', yoyo: 'is practicing a trick', dizzy: 'is a little dizzy!', lounge: 'is chiming in', tired: 'is running low on energy' };
const SEATS = { edit: 24, cmd: 48, search: 12, done: 36, oops: 36, sad: 36 };
// The character that sits on the message box of a conversation.
function perch(group) {
  if (!Crew.look.crew || !(group.agent in AGENTS)) return '';
  const pose = poseOf(group), badge = group.box ? 'box' : group.here ? 'here' : '';
  const seed = group.key.split('').reduce((sum, ch) => sum + ch.charCodeAt(0), 0);
  Crew.walk.to = SEATS[pose] ?? 0;
  return `<div class="perch"><button type="button" id="hero" tabindex="-1" aria-hidden="true">${Crew.canvas(group.agent, pose, 3, false, badge)}</button><p role="status"><b>${esc(called(group.agent, group))}</b> ${group.live && !group.live.run ? 'is getting ready' : Crew.sayOf(pose, SAYS[pose], seed)}</p></div>`;
}
function when(stamp) {
  const then = new Date(stamp), minutes = Math.round((Date.now() - then) / 60000);
  if (minutes < 1) return 'now';
  if (minutes < 60) return `${minutes} min`;
  return then.toDateString() === new Date().toDateString() ? then.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' }) : then.toLocaleDateString([], { month: 'short', day: 'numeric' });
}

// Pieces -----------------------------------------------------------------------
const rows = list => `<pre class="diff" tabindex="0">${list.map(([kind, number, text]) => `<div class="${kind === '+' ? 'a' : kind === '-' ? 'd' : ''}"><span>${number}</span><span>${kind}</span><span>${esc(text.replace(/\r$/, ''))}</span></div>`).join('')}</pre>`;
const count = (list, kind) => list.filter(row => row[0] === kind).length;
const sums = list => `<span class="plus mono">+${count(list, '+')}</span>${count(list, '-') ? `<span class="minus mono">−${count(list, '-')}</span>` : ''}`;
// What an agent wrote, with its formatting. Everything in it is escaped first.
const words = text => `<div class="say">${Text.html(text, esc)}</div>`;
const field = id => esc(S.fields[id] ?? '');

const canPut = group => !group.live && group.changes !== 'open';
function side() {
  const every = groups(), all = every.filter(group => !group.archived || group.live), put = every.length - all.length;
  const row = (group, inside) => `<div class="item">${line(group, inside)}${canPut(group) ? `<button class="show put" data-put="${esc(group.key)}" aria-label="Archive ${esc(group.title)}" title="Archive">${icon('store')}</button>` : ''}</div>`;
  const line = (group, inside) => {
    const [text, needs] = LABELS[group.status], live = needs || group.status === 'work';
    return `<button class="run ${inside ? 'inside' : ''} ${group.status === 'work' ? 'live' : ''}" data-run="${esc(group.key)}" aria-current="${S.view === 'run' && S.at === group.key}">${inside ? '' : mark(group.agent, poseOf(group))}<span><b>${esc(group.title)}</b><small class="${needs ? 'need' : ''}">${live ? '<i class="dot"></i>' : ''}${text}${live ? '' : ` · ${when(group.started)}`}</small></span></button>`;
  };
  // Each project has a folder for each agent that worked on it.
  const folders = project => Object.keys(AGENTS).map(agent => {
    const list = rest.filter(group => group.project === project && group.agent === agent), key = `${agent} ${project}`, busy = list.find(group => group.live || glad[group.key] > Date.now());
    return list.length ? `<details class="agent" data-folder="${esc(key)}" ${S.shut.has(key) ? '' : 'open'}><summary>${mark(agent, busy ? poseOf(busy) : 'sleep')}<b>${esc(called(agent))}</b><small>${list.length}</small><button class="show" data-show="${agent}" data-project="${esc(project)}" aria-label="Open the folder with these conversations" title="Open the folder with these conversations">${icon('folder')}</button></summary>${list.map(group => row(group, true)).join('')}</details>` : '';
  }).join('');
  const first = all.filter(group => LABELS[group.status][1]), rest = all.filter(group => !LABELS[group.status][1]);
  const wfVisible = S.data.workforceAvailable && Workforce.anyEnabled(localStorage, S.data.projects);
  const wfNeeds = S.wf.data?.needs_you?.length || 0;
  return `<nav class="side" aria-label="Runs"><button class="new" id="new" data-ledge="new">${icon('plus')}New run<kbd>Ctrl N</kbd></button><div class="list">${first.length ? `<h3>Waiting for you</h3>${first.map(group => row(group)).join('')}` : ''}${[...new Set(rest.map(group => group.project))].map(project => `<h3>${esc(folder(project))}</h3>${folders(project)}`).join('')}${all.length ? '' : `<p class="empty">${put ? 'Every chat is in the archive.' : 'Your runs will appear here.'}</p>`}${S.archive.older ? `<button class="tidy" id="tidy" title="Keeps the newest three of each agent, and any that wait for you">${icon('store')}Archive ${S.archive.older} older chat${S.archive.older > 1 ? 's' : ''}</button>` : ''}</div>
  <div class="foot">${wfVisible ? `<button id="workforce-nav" class="${wfNeeds ? 'need' : ''}">${icon('net')}Workforce${wfNeeds ? `<small>${wfNeeds}</small>` : ''}</button>` : ''}<button id="archive">${icon('store')}Archive${put ? `<small>${put}</small>` : ''}</button><button id="boxes">${icon('box')}Boxes and projects${Installs.badge()}</button><button id="lounge" class="${talks().some(asks) ? 'need' : ''}">${icon('talk')}Agent Lounge${talks().some(asks) ? '<i class="dot"></i>' : ''}</button><button id="looks">${icon('leaf')}Crew and look</button></div></nav><div class="shade" id="shade"></div>`;
}

const DOING = { Personal: ['box', 'Using personal integration', 'Used personal integration'], Browser: ['find', 'Using browser', 'Used browser'], WebFetch: ['find', 'Fetching', 'Fetched'], NotebookEdit: ['edit', 'Editing notebook', 'Edited notebook'], Read: ['read', 'Reading', 'Read'], Grep: ['find', 'Searching for', 'Searched for'], Glob: ['find', 'Looking for', 'Looked for'], Search: ['find', 'Searching', 'Searched'], Edit: ['edit', 'Editing', 'Edited'], Write: ['edit', 'Writing', 'Wrote'], Delete: ['no', 'Deleting', 'Deleted'], Move: ['edit', 'Moving', 'Moved'], Bash: ['cmd', 'Running', 'Ran'], Command: ['cmd', 'Running', 'Ran'], WebSearch: ['find', 'Searching the web for', 'Searched the web for'], Agent: ['plus', 'Helper working on', 'Helper finished'], Task: ['plus', 'Helper working on', 'Helper finished'], Skill: ['read', 'Using the skill', 'Used the skill'] };
DOING.Connected = ['plus', 'Using', 'Used'];
const ASKS = { Personal: 'Allow this personal integration?', WebFetch: 'Fetch this web page?', Connected: 'Use this connected tool?', WebSearch: 'Search the web for this?', Agent: 'Start a helper agent?', Task: 'Start a helper agent?', Skill: 'Use this skill?' };
const subject = data => (['Personal', 'Connected'].includes(data.tool) ? `${data.input.server}: ${data.input.name}` : null) ?? data.input?.command ?? data.input?.query ?? data.input?.url ?? data.input?.skill ?? data.input?.description ?? ([data.input?.pattern, data.path].filter(Boolean).join(' in ') || data.input?.what || '');
const FILE = '\n\nAttached file ';
function mine(text, images, abilities = [], how = '') {
  const [said, ...files] = text.split(FILE), names = files.map(part => /^"(.*?)":\n/.exec(part)?.[1]);
  const used = ['native', 'search', 'helpers'].filter(key => abilities.includes(key));
  return names.every(Boolean) ? `<div class="me">${esc(said)}${files.length || images || used.length || how ? '<br>' : ''}${how ? `<span class="chip">${esc(how)}</span> ` : ''}${used.map(key => `<span class="chip">${USES[key][0]}</span> `).join('')}${images ? `<span class="chip">${images} image${images > 1 ? 's' : ''}</span> ` : ''}${names.map(name => `<span class="chip"><span>${esc(name)}</span></span>`).join(' ')}</div>` : `<div class="me">${esc(text)}</div>`;
}
const fmtTokens = n => {
  n = Number(n) || 0;
  if (n >= 1e6) return `${(n / 1e6).toFixed(1)}M`;
  if (n >= 1000) return `${(n / 1000).toFixed(n >= 10000 ? 0 : 1)}k`;
  return String(n);
};
const fmtUsage = (u, live = false) => {
  if (!u) return '';
  const parts = [`${fmtTokens(u.input_tokens)} in`, `${fmtTokens(u.output_tokens)} out`];
  if (u.cache_read_input_tokens) parts.push(`${fmtTokens(u.cache_read_input_tokens)} cached`);
  return `${live ? 'Live · ' : ''}${parts.join(' · ')}`;
};
const totalTokens = group => {
  let sum = 0;
  for (const run of group.runs) for (const ev of S.logs[run.id] ?? []) if (ev.kind === 'usage') sum += (Number(ev.data.input_tokens) || 0) + (Number(ev.data.output_tokens) || 0);
  if (group.live?.liveUsage) sum += (Number(group.live.liveUsage.input_tokens) || 0) + (Number(group.live.liveUsage.output_tokens) || 0);
  return sum;
};
const MODE_LABEL = { airgap: 'Airgapped', off: 'No internet', allow: 'Allowlist only', on: 'Internet on' };
const boxBadge = group => {
  if (!group.box) return group.here ? 'On this PC' : 'File tools only';
  const st = S.net[group.box]?.status;
  if (st?.networkMode) return `${MODE_LABEL[st.networkMode] ?? st.networkMode}${st.running ? ' · live' : ''}`;
  return group.box === 'local' ? 'No internet' : 'Only its own sites';
};
const sayWrap = text => `<div class="say-wrap">${words(text)}<button type="button" class="copy-say" data-copy-say aria-label="Copy message">Copy</button></div>`;
function log(run, agent) {
  const out = [], steps = new Map(), questions = new Map();
  for (const { kind, data } of S.logs[run] ?? []) {
    if (kind === 'prompt' && data.trusted) out.push('<p class="step">Personal access was enabled</p>');
    if (kind === 'prompt' && data.workforce) out.push('<p class="step">Workforce agent identities were enabled</p>');
    if (kind === 'prompt') out.push(mine(data.text, data.images, data.abilities, data.model || data.effort ? label(agent, data) : ''));
    if (kind === 'text') out.push(sayWrap(data.text));
    if (kind === 'tool_started') {
      const [shape, now, then] = DOING[data.tool] ?? ['info', data.tool, data.tool], what = subject(data);
      steps.set(data.id, { at: out.length, line: (verb, mark = shape, more = '') => `<div class="step ${more}">${icon(mark)}${esc(verb)} <code>${esc(what)}</code></div>`, then, over: false });
      out.push(steps.get(data.id).line(now));
    }
    if (kind === 'tool_finished') {
      const step = steps.get(data.id);
      if (step && !step.over) out[step.at] = data.worked ? step.line(step.then) : `${step.line('Didn’t work:', 'no', 'wrong')}<p class="why">${esc(String(data.result).slice(0, 600))}</p>`;
      if (step) step.over = true;
    }
    if (kind === 'approval_needed') questions.set(data.id, data);
    if (kind === 'approval_answered' && !data.allow) {
      const what = subject(questions.get(data.id) ?? {}), said = `<div class="step">${icon('no')}Not allowed: <code>${esc(what)}</code></div>`, step = [...steps.values()].findLast(each => !each.over);
      if (step) { out[step.at] = said; step.over = true; } else out.push(said);
      if (data.note) out.push(`<div class="me">${esc(data.note)}</div>`);
    }
    if (kind === 'usage' && (data.input_tokens || data.output_tokens || data.cache_read_input_tokens)) {
      const full = `${data.input_tokens || 0} input, ${data.output_tokens || 0} output${data.cache_read_input_tokens ? `, ${data.cache_read_input_tokens} cache read` : ''}${data.cache_creation_input_tokens ? `, ${data.cache_creation_input_tokens} cache write` : ''}`;
      out.push(`<div class="usage-chip mono" title="${esc(full)}">${esc(fmtUsage(data))}</div>`);
    }
    if (kind === 'ended' && (data.status !== 'done' || data.detail)) out.push(`<p class="note">${esc({ done: 'Finished.', failed: 'It didn’t finish.', stopped: 'Stopped.', interrupted: 'The harness closed before this ended.' }[data.status])} ${esc(data.detail === 'Stopped.' ? '' : data.detail)}</p>`);
  }
  return out.join('');
}
function question(data, here) {
  const parts = Diff.proposed(data.tool, data.input), command = data.input.command, asks = ASKS[data.tool], what = asks && subject(data);
  return `<section class="ask" data-ledge="ask" aria-label="Approval needed"><header>${icon(asks ? DOING[data.tool][0] : command ? 'cmd' : 'edit')}${asks ? asks : command ? 'Run this command?' : parts ? 'Make this edit?' : `Allow this? ${esc(data.tool)}`} <code>${command ? '' : esc(data.path)}</code></header>
  ${command ? `<pre class="diff" tabindex="0">${esc(command).split('\n').map((line, n) => `<div><span></span><span>${n ? '' : '$'}</span><span>${line}</span></div>`).join('')}</pre>${data.input.reason ? `<p class="pad">${esc(data.input.reason)}</p>` : ''}`
    : what ? `<p class="pad"><b>${esc(what)}</b></p>${data.input.prompt ? `<pre class="diff pad" tabindex="0">${esc(data.input.prompt)}</pre>` : ''}${data.input.arguments ? `<pre class="diff pad" tabindex="0">${esc(JSON.stringify(data.input.arguments, null, 2))}</pre><p class="pad">This is outside the box, so it can reach whatever this tool can.</p>` : ''}`
    : parts ? parts.map(part => (parts.length > 1 ? `<p class="pad mono">${esc(part.name)}</p>` : '') + rows(part.rows)).join('') : `<pre class="diff pad" tabindex="0">${esc(JSON.stringify(data.input, null, 2))}</pre>`}
  ${here && command ? '<p class="pad">This runs on your PC, outside any box. It can reach your other files and the internet, so only allow it if you know what it does.</p>' : ''}${data.input.replace_all ? '<p class="pad">Everywhere it appears in the file.</p>' : ''}
  <footer><button class="go" id="yes">Allow</button>${here && !data.each && !['Edit', 'Write'].includes(data.tool) ? '' : `<button class="plain" id="all">${data.each ? 'Allow this tool in this run' : here ? 'Allow all edits in this run' : 'Allow all in this run'}</button>`}<button class="plain" id="deny">Don’t allow</button><form id="other"><input id="instead" value="${field('instead')}" aria-label="Tell it what to do instead" placeholder="Or say what to do instead"><button class="plain">Send</button></form></footer></section>`;
}
const PANES = { changes: 'Changes', files: 'Files', terminal: 'Terminal', network: 'Network' };
const tab = (key, text, on, more = '') => `<button role="tab" class="${more}" data-tab="${key}" aria-selected="${on}">${text}</button>`;
const tabs = group => `<div class="tabs" role="tablist">${tab('chat', 'Conversation', S.tab === 'chat')}${Object.entries(PANES).map(([key, text]) => tab(key, text, S.tab === key)).join('')}</div>`;
const netBadgeCount = group => {
  if (!group.box) return 0;
  const net = S.net[group.box];
  return (net?.events ?? []).filter(ev => ev.event === 'gateway.blocked_host').length || (net?.status?.recentlyBlocked?.length ?? 0);
};
const panes = group => `<div class="panes" role="tablist">${tab('chat', 'Conversation', false, 'narrow')}${Object.entries(PANES).map(([key, text]) => tab(key, text + (key === 'changes' && touched(group).length ? ` ${touched(group).length}` : key === 'network' && netBadgeCount(group) ? ` ${netBadgeCount(group)}` : ''), S.pane === key)).join('')}</div>`;
const touched = group => S.reviews[group.workspace]?.files ?? [...new Set(group.runs.flatMap(run => S.logs[run.id] ?? []).filter(event => event.kind === 'file_changed').map(event => event.data.path))];

function conversation(group) {
  const { live } = group, off = S.data.paused, waiting = live?.queued, tokens = totalTokens(group);
  const first = live && !live.run ? mine(live.prompt, live.images, live.abilities, live.model || live.effort ? label(group.agent, live) : '') : '';
  const stream = live?.streaming ? `<div class="say streaming" id="stream">${Text.html(live.streaming, esc)}</div>` : '';
  const liveChip = live?.liveUsage ? `<div class="usage-chip mono" id="live-usage">${esc(fmtUsage(live.liveUsage, true))}</div>` : '';
  return `<section class="mid"><header class="head">${mark(group.agent)}<div><h1>${esc(group.title)}</h1><p>${esc(called(group.agent, group))}${group.box ? ' in its box' : group.here ? ' on this PC' : ', without a box'} · ${esc(folder(group.project))}${tokens ? ` · <span class="mono">${fmtTokens(tokens)} tok</span>` : ''}</p></div>${coffeeFor(group.agent, Boolean(group.box || live?.coffeeSource === 'box'), chosen(group.agent, group).model)}${group.here ? '<span class="tag open" title="This run isn’t in a box, so a command you allow can reach anything you can">On this PC</span>' : ''}${live ? '<button class="bad" id="stop">Stop</button>' : canPut(group) ? `<span class="acts">${group.archived ? `<button class="show" data-back="${esc(group.key)}" aria-label="Take it out of the archive" title="Take it out of the archive">${icon('undo')}</button>` : `<button class="show" data-put="${esc(group.key)}" aria-label="Archive this chat" title="Archive">${icon('store')}</button>`}<button class="show" data-delete="${esc(group.key)}" aria-label="Delete this chat" title="Delete">${icon('bin')}</button></span>` : ''}</header>${tabs(group)}
  <div class="chat" id="chat">${group.runs.map(run => log(run.id, group.agent)).join('')}${first}${(live?.notices ?? []).map(text => `<p class="step">${icon('info')}${esc(text)}</p>`).join('')}${stream}${liveChip}${live?.question ? question(live.question, group.here) : live && !live.streaming && !Crew.look.crew ? `<p class="step live" role="status"><i class="dot"></i>${live.run ? 'Working' : 'Getting ready'}</p>` : ''}${waiting ? `<div class="queued">${mine(waiting.words, waiting.images.length)}<p class="step">Goes when this is done. <button type="button" class="link" id="unqueue">Take it back</button></p></div>` : ''}</div>
  <div class="box">${perch(group)}<form class="compose" id="reply" data-ledge="reply">${attached()}<textarea id="more" rows="1" aria-label="Message" placeholder="${live ? waiting ? 'Add to your next message' : 'Write your next message. It goes when this one is done' : group.workspace ? 'Reply' : 'Start a new chat in this project'}" ${off ? 'disabled' : ''}>${field('more')}</textarea><div class="tools"><button type="button" id="attach" aria-label="Attach images or files" ${off ? 'disabled' : ''}>${icon('clip')}</button><span class="step">${icon('box')}${esc(boxBadge(group))}</span>${pickModel(group.agent, group)}<label class="switch"><input type="checkbox" id="reply-write" ${canWrite(group) ? 'checked' : ''}>Can make changes</label><button class="go" ${off ? 'disabled' : ''}>${live ? 'Send next' : 'Send'}</button></div>${live ? queuedAccess(group) : uses([group.agent], group.project, group.here)}${!live && group.here && group.agent === 'codex' ? lighter() : ''}</form></div></section>`;
}

function changes(group) {
  if (S.pane === 'files') return browser(group);
  if (S.pane === 'terminal') return shell(group);
  if (S.pane === 'network') return networkPane(group);
  const open = group.changes === 'open' && !group.live, found = open ? S.reviews[group.workspace] : null, files = touched(group), all = found?.parts?.flatMap(part => part.rows) ?? [], isArea = group.workspaceKind === 'workarea';
  const empty = { kept: isArea ? 'Applied to your work area.' : `Kept on <code>${esc(group.branch)}</code>. ${group.pull ? 'It’s on GitHub.' : 'Nothing was merged or pushed.'}`, gone: isArea ? 'Discarded. Your work area is as it was.' : 'Discarded. Your project is as it was.', read: 'This run only read files.', same: 'Nothing was changed.', failed: 'There is nothing to keep.', stopped: 'There is nothing to keep.' }[group.status];
  const body = found?.error ? `<p class="warn">${esc(found.error)}</p>`
    : found?.parts ? `${found.problems.map(problem => `<p class="warn">${esc(problem)}</p>`).join('')}${found.problems.length ? '<p class="pad">Send it back to have this fixed before you can keep the changes.</p>' : ''}${found.ignored.length ? `<p class="pad step">${icon('info')}Left out by .gitignore: ${esc(found.ignored.slice(0, 8).join(', '))}</p>` : ''}
      ${found.parts.map(part => `<details class="file" data-file="${esc(part.name)}" ${S.shut.has(part.name) ? '' : 'open'}><summary><code>${esc(part.name)}</code>${sums(part.rows)}</summary>${part.note ? `<p class="pad">${esc(part.note)}</p>` : ''}${part.rows.length ? rows(part.rows) : ''}</details>`).join('') || '<p class="empty">Nothing was changed.</p>'}`
    : open ? '<p class="empty">Reading the changes…</p>'
    : group.live ? files.length ? `${files.map(file => `<p class="pad mono">${esc(file)}</p>`).join('')}<p class="empty">You can read and keep these once it has finished.</p>` : '<p class="empty">Changes appear here as they are made.</p>'
    : `<p class="empty">${empty}</p>${group.status === 'kept' && !isArea ? pull(group) : ''}`;
  return `<section class="review" aria-label="Changes"><header class="head"><div><h1>Changes</h1><p>${files.length && (open || group.live) ? `${files.length} file${files.length > 1 ? 's' : ''}, in a separate copy` : isArea ? 'Your work area is untouched' : 'Your project is untouched'}</p></div>${all.length ? sums(all) : ''}</header>${panes(group)}<div class="files" id="files">${body}</div>
  ${open ? isArea
    ? `<form class="keep" id="keep"><div class="row"><button class="go" ${!found?.snapshot || found.problems.length || !found.files.length ? 'disabled' : ''}>Apply to work area</button><button type="button" class="bad" id="discard">Discard</button></div></form>`
    : (() => { const b = Workforce.identityBadge(isWorkforce(group.project), S.data.workforceAvailable); return `<form class="keep" id="keep"><p class="step"><span class="tag ${b.mode === 'workforce' ? 'open' : ''}" title="${esc(b.detail)}">${esc(b.label)}</span></p><label>What changed<input id="msg" value="${esc(S.fields['msg' + group.key] ?? group.title.slice(0, 72))}"></label><div class="row"><button class="go" ${!found?.snapshot || found.problems.length || !found.files.length ? 'disabled' : ''}>Keep on a new branch</button><button type="button" class="bad" id="discard">Discard</button></div></form>`; })() : '<span></span>'}</section>`;
}

// Sending a kept change to GitHub: look first, then say yes to exactly that.
function pull(group) {
  const now = S.pulls[group.workspace] ?? {}, seen = now.seen, url = now.url ?? group.pull;
  const wfMeta = group.workforce;
  const badge = Workforce.identityBadge(Boolean(wfMeta), S.data.workforceAvailable, wfMeta?.actor || '');
  const idTag = `<p class="step"><span class="tag ${badge.mode === 'workforce' ? 'open' : ''}" title="${esc(badge.detail)}">${esc(badge.label)}</span></p>`;
  const link = url ? `<div class="row wrap"><button class="go" data-pull="${esc(url)}">Open the pull request</button><code>${esc(url)}</code></div>` : '';
  const trouble = now.error ? `<p class="warn">${esc(now.error)}</p>` : '';
  if (!seen) return `<div class="send">${idTag}${link}${trouble}<div class="row"><button class="plain" id="hub-look" ${now.busy || S.data.paused ? 'disabled' : ''}>${now.busy ? 'Looking…' : url ? 'Send newer commits' : 'Send to GitHub…'}</button></div>${url ? '' : '<p class="note">You see everything it would send first. It opens a draft pull request and never merges.</p>'}</div>`;
  return `<form class="send" id="hub-send">${idTag}${trouble}<h2>${esc(seen.repository)} <span class="tag ${seen.private ? '' : 'open'}">${seen.private ? 'Private' : 'Public'}</span></h2>
  <p class="note">As ${esc(seen.account)}, on the new branch <code>${esc(seen.branch)}</code>, for <code>${esc(seen.base)}</code></p>
  ${seen.problems.map(each => `<p class="warn">${esc(each)}</p>`).join('')}${seen.warnings.map(each => `<p class="step">${icon('info')}<span>${esc(each)}</span></p>`).join('')}
  <h3>${seen.commits.length} commit${seen.commits.length > 1 ? 's' : ''}, ${seen.files.length} file${seen.files.length > 1 ? 's' : ''}</h3><ul>${seen.commits.map(each => `<li><code>${esc(each.id)}</code> ${esc(each.title)} <small>${esc(each.author)}</small></li>`).join('')}</ul><ul class="mono">${seen.files.slice(0, 50).map(each => `<li>${esc(each)}</li>`).join('')}${seen.files.length > 50 ? `<li>and ${seen.files.length - 50} more</li>` : ''}</ul>
  <label>Title<input id="hub-title" value="${field('hub-title')}" maxlength="250"></label><label>Description<textarea id="hub-body" rows="6">${field('hub-body')}</textarea></label>
  <div class="row wrap"><button class="go" ${now.busy || seen.problems.length || S.data.paused ? 'disabled' : ''}>${now.busy ? 'Sending…' : 'Push and open a draft pull request'}</button><button type="button" class="plain" id="hub-stop" ${now.busy ? 'disabled' : ''}>Cancel</button></div></form>`;
}
async function hub(send) {
  const group = current(), { workspace } = group, wf = Boolean(group.workforce), now = S.pulls[workspace] = { ...S.pulls[workspace], busy: true, error: '' };
  draw();
  try {
    if (send) {
      const { url } = await call('github_send', { workspace, seen: now.seen, title: S.fields['hub-title'] ?? '', body: S.fields['hub-body'] ?? '', workforce: wf });
      Object.assign(now, { url, seen: null });
      cheer(workspace);
      Crew.party();
      attempt(refresh());
    } else {
      now.seen = await call('github_look', { workspace, workforce: wf });
      Object.assign(S.fields, { 'hub-title': now.seen.title, 'hub-body': now.seen.body });
    }
  } catch (error) { now.error = error.message; if (send) now.seen = null; }
  now.busy = false;
  draw();
}

const USES = { native: ['Native extras', 'Bundled skills with Skills on, Claude notebook edits with changes on and page fetching with Web search on'], search: ['Web search', 'It can look things up online'], helpers: ['Helper agents', 'It can split up the work. This uses your plan faster'], skills: ['Skills', 'It can read your skills and the project’s'], memory: ['Past chats', 'It can look back at its own earlier conversations about this project'], tools: ['Connected tools', 'It can ask to use the tools you chose for this project'] };
const toolsOf = project => S.tools.projects[project] ?? [];
const drafts = new Map(), picks = new Map();
function pickTools(project, name) {
  drafts.delete(project);
  picks.set(project, name);
  try { localStorage.setItem('preset:' + project, name); } catch { /* session only */ }
  draw();
}
function selection(project) {
  if (drafts.has(project)) return drafts.get(project);
  let name = picks.get(project);
  try { name ??= localStorage.getItem('preset:' + project); } catch { /* session only */ }
  if (!name || name === 'standard') return {
    name: 'standard', abilities: Object.keys(USES).filter(k => k !== 'tools' && S.use[k]),
    servers: S.use.tools ? toolsOf(project) : []
  };
  const presets = { ...S.starters, ...S.tools.presets };
  if (name === 'native' && presets.native) return { name, ...presets.native, servers: toolsOf(project) };
  return Object.hasOwn(presets, name) ? { name, ...presets[name] } : { name: 'none', abilities: [], servers: [] };
}
// These grants belong to the desktop user, never to a preset or repository.
const personal = new Set();
for (const agent of ['claude', 'codex', 'agy']) {
  try { if (localStorage.getItem('trust-personal:' + agent) === 'yes') personal.add(agent); } catch { /* off */ }
}
const isWorkforce = project => Workforce.isEnabled(localStorage, project);
function setPersonal(agent, on) {
  if (!['claude', 'codex', 'agy'].includes(agent)) return;
  try { localStorage.setItem('trust-personal:' + agent, on ? 'yes' : 'no'); }
  catch { toast('Could not save personal access. Check the switch again after restarting.'); }
  if (on) personal.add(agent);
  else personal.delete(agent);
  draw();
}
function setWorkforce(project, on) {
  if (!project) return;
  if (!Workforce.setEnabled(localStorage, project, on)) {
    toast('Could not save Workforce mode. Check the switch again after restarting.');
  }
  if (!Workforce.anyEnabled(localStorage, S.data.projects) && S.view === 'workforce') S.view = 'start';
  draw();
}
function runTools(agent, project, here = S.here) {
  const selected = selection(project);
  const abilities = selected.abilities.filter(k => k !== 'search' || agent !== 'local');
  const servers = selected.servers.filter(name => toolsOf(project).includes(name));
  if (servers.length) abilities.push('tools');
  const trusted = here && selected.name === 'native' && personal.has(agent);
  const workforce = targetKind(project) === 'project' && trusted && isWorkforce(project) && S.data.workforceAvailable !== false;
  return { abilities, servers, ...(trusted ? { trust_agent: agent } : {}), ...(workforce ? { workforce: true } : {}) };
}
function queuedAccess({ live, agent, project, here }) {
  const next = live.queued?.settings?.[0] ?? runTools(agent, project, here);
  return next.trust_agent && personal.has(agent) ? '<p class="warn">Personal access on the next send</p>' : '';
}
function uses(agents, project, here = S.here) {
  const { name, abilities, servers } = selection(project);
  const presets = Object.keys(S.tools.presets ?? {}).sort();
  const labels = [['standard', 'Standard'], ['native', 'Native'], ['none', 'No extras'], ['development', 'Development'], ['research', 'Research'], ...presets.map(n => [n, n])];
  if (name === 'custom') labels.push(['custom', 'Custom · once']);
  const toggle = (key, label, kind, active, disabled, hint) =>
    `<label class="switch" title="${esc(hint)}"><input type="checkbox" data-${kind}="${esc(key)}" ${active ? 'checked' : ''} ${disabled ? 'disabled' : ''}>${esc(label)}</label>`;
  const trusted = here && name === 'native' ? agents.filter(a => personal.has(a)) : [];
  const missing = servers.filter(n => !toolsOf(project).includes(n));
  return `<div class="uses presets" data-project="${esc(project)}">
    <label>Tools <select id="preset" title="${esc([...abilities.map(k => USES[k][0]), ...servers].join(', ') || 'No optional tools')}">${labels.map(([key, label]) => `<option value="${esc(key)}" ${name === key ? 'selected' : ''}>${esc(label)}</option>`).join('')}</select></label>
    <button type="button" class="plain" id="customize" aria-expanded="${S.editTools === project}">${S.editTools === project ? 'Done' : 'Customize'}</button>
    ${trusted.length ? `<small class="warn">Personal access · ${trusted.map(a => AGENTS[a].name).join(', ')}</small>` : ''}
    ${trusted.length && S.data.workforceAvailable && targetKind(project) === 'project' ? (() => { const on = isWorkforce(project), b = Workforce.identityBadge(on, true); return `<label class="switch" title="${esc(b.detail)}"><input type="checkbox" data-workforce="${esc(project)}" ${on ? 'checked' : ''}>Workforce identities</label><span class="tag ${on ? 'open' : ''}" title="${esc(b.detail)}">${esc(b.label)}</span>`; })() : ''}
    ${agents.includes('claude') && !here && !S.data.boxes.claude && (servers.length || abilities.some(k => ['memory', 'skills'].includes(k))) ? '<small>Claude needs a box or On this PC for skills, past chats and providers</small>' : ''}
    ${abilities.includes('helpers') ? '<small>Helpers on</small>' : ''}
    ${agents.includes('codex') && abilities.includes('search') ? '<small>Codex uses cached search</small>' : ''}
    ${agents.includes('agy') && !abilities.includes('skills') ? '<small>Antigravity keeps built-in and project skills</small>' : ''}
    ${agents.includes('local') && abilities.includes('search') ? '<small>Local skips web search</small>' : ''}
    ${missing.length ? `<small>Off for this project · ${esc(missing.join(', '))}</small>` : ''}
    ${S.editTools === project ? `<div class="preset-detail">
      ${Object.entries(USES).filter(([k]) => k !== 'tools').map(([k, [label, hint]]) =>
        toggle(k, label, 'ability', abilities.includes(k), false, hint)).join('')}
      ${S.tools.servers.map(({ name, where }) => toggle(name, name, 'provider', servers.includes(name), !toolsOf(project).includes(name) && !servers.includes(name), where)).join('')}
      <small>Changes apply to the next send. Enable providers in Boxes and projects. To use a search provider instead of native search, clear Web search.</small>
      <input id="preset-name" aria-label="New preset name" maxlength="20" placeholder="e.g. docs" value="${field('preset-name')}">
      <button type="button" class="plain" id="save-preset">Save as new</button>
      ${presets.includes(name) ? '<button type="button" class="plain" id="delete-preset">Remove preset</button>' : ''}
    </div>` : ''}
  </div>`;
}
async function changePreset(project, remove) {
  const { name, abilities, servers } = selection(project);
  const next = remove ? 'none' : $('preset-name').value.trim();
  S.tools = remove ? await call('remove_preset', { name }) : await call('save_preset', { name: next, abilities, servers });
  if (remove) {
    for (const path of S.data.projects) {
      if (picks.get(path) === name) picks.set(path, 'none');
      try { if (localStorage.getItem('preset:' + path) === name) localStorage.setItem('preset:' + path, 'none'); } catch { /* session only */ }
    }
  }
  delete S.fields['preset-name'];
  S.editTools = null;
  pickTools(project, next);
}
// It starts off each time the app opens, because it protects less.
const lighter = () => `<div class="lighter"><label class="switch"><input type="checkbox" id="light" aria-describedby="light-about" ${S.light ? 'checked' : ''}>Lighter sandbox for Codex</label><p id="light-about">Codex’s usual sandbox may not be able to use programs in your user folder, such as Python. The lighter one can, but it protects less, above all against reaching the internet.</p></div>`;
const ready = agent => S.here ? agent !== 'local' : agent === 'claude' || S.data.boxes[agent];
// Which model, and how hard it thinks. A chat keeps its own choice, and a new one starts with your last ------
const EFFORTS = { none: 'None', minimal: 'Minimal', low: 'Low', medium: 'Medium', high: 'High', xhigh: 'Extra high', max: 'Max', ultra: 'Ultra', ultracode: 'Ultracode' };
const choices = agent => (S.checks[agent]?.choices ?? []).map(each => each.id === 'default' ? { ...each, id: '', name: 'Default', about: each.about } : each);
function options(agent) {
  const found = choices(agent);
  return !found.length || found.some(each => !each.id) ? found : [{ id: '', name: 'Default', about: `What ${AGENTS[agent].name} picks itself`, efforts: agent === 'codex' ? found[0].efforts.filter(level => found.every(item => item.efforts.includes(level))) : [], usual: null }, ...found];
}
function chosen(agent, group) {
  if (group && S.chats[group.key]) return S.chats[group.key];
  if (group) for (const run of [...group.runs].reverse()) { const said = S.logs[run.id]?.find(event => event.kind === 'prompt')?.data; if (said) return { model: said.model ?? '', effort: said.effort ?? '' }; }
  return S.choice[agent] ?? { model: '', effort: '' };
}
function label(agent, { model = '', effort = '' }) {
  const found = options(agent).find(each => each.id === (model ?? ''));
  const name = !model && found?.about.includes(' · ') ? found.about.split(' · ')[0] : found?.name ?? (model || 'Default');
  return `${name}${effort ? ` · ${EFFORTS[effort] ?? effort}` : ''}`;
}
function pickModel(agent, group) {
  const all = options(agent);
  if (!all.length) return '';
  const now = chosen(agent, group), here = all.find(item => item.id === now.model);
  const name = esc(called(agent)), levels = here?.efforts ?? [];
  const model = `<button type="button" class="plain model" id="model-${agent}" data-model-of="${agent}" aria-haspopup="dialog" aria-expanded="${S.menu?.agent === agent}" title="Model and effort for ${name}">${!group && S.pick.length > 1 ? mark(agent) : ''}<span>${esc(label(agent, levels.length ? {model: now.model} : now))}</span>${icon('down')}</button>`;
  if (!levels.length) return model;
  const values = agent === 'agy' ? levels : ['', ...levels];
  const select = `<select id="effort-${agent}" data-effort-for="${agent}" aria-label="Effort for ${name}">${!values.includes(now.effort) ? '<option disabled selected>Choose effort</option>' : ''}${values.map(id => `<option value="${esc(id)}" ${now.effort === id ? 'selected' : ''}>${EFFORTS[id] || 'Auto'}</option>`).join('')}</select>`;
  const top = Effort.peak(agent, here);
  const hint = agent === 'claude' ? 'Ultracode enables helpers and uses limits much faster' : 'Highest listed effort • may use limits faster';
  const boost = top ? `<button type="button" id="boost-${agent}" class="plain boost" data-boost="${agent}" aria-pressed="${now.effort === top}" title="${name} · ${hint}" aria-label="${name} · ${EFFORTS[top]} · ${hint}"><b aria-hidden="true">${{claude:'✹',codex:'↟',agy:'✦'}[agent]}</b> ${EFFORTS[top]}${now.effort === top ? ' ✓' : ''}</button>` : '';
  return `<span class="tuning">${model}${select}${boost}</span>`;
}
function choose_(change, {agent, key} = S.menu) {
  const group = key ? groups().find(each => each.key === key) : null;
  if (key && !group) return;
  const previous = chosen(agent, group), now = { ...previous, ...change }, found = options(agent).find(each => each.id === now.model);
  if (previous.model !== now.model || ('effort' in change && !('restore' in change))) delete now.restore;
  if (now.effort && !found?.efforts.includes(now.effort)) now.effort = '';
  if (agent === 'agy' && now.model && found?.efforts.length && !now.effort) now.effort = found.usual ?? found.efforts[0];  // its levels are part of the model
  if (key) { S.chats[key] = now; draw(); return; }
  S.choice[agent] = now;
  try { localStorage.setItem('choice', JSON.stringify(S.choice)); } catch { /* it lasts until the app closes */ }
  draw();
}
function menu() {
  const box = $('picker'), at = S.menu && main.querySelector(`[data-model-of="${S.menu.agent}"]`);
  if (!at) { S.menu = null; box.hidden = true; return; }
  const { agent, key, more } = S.menu, group = key ? groups().find(each => each.key === key) : null, now = chosen(agent, group), all = options(agent), here = all.find(each => each.id === now.model);
  const shown = more || all.length <= 6 ? all : [...all.slice(0, 5), ...(here && all.indexOf(here) >= 5 ? [here] : [])];
  const html = `<div class="models" role="radiogroup" aria-label="Model">${shown.map(each => `<button type="button" role="radio" aria-checked="${each.id === now.model}" data-choose-model="${esc(each.id)}"><span><b>${esc(each.name)}</b><small>${esc(each.about)}</small></span>${each.id === now.model ? icon('tick') : ''}</button>`).join('')}${shown.length < all.length ? `<button type="button" id="more-models"><span>More models</span></button>` : ''}</div>
  ${here?.efforts.length ? `<div class="efforts"><p id="effort-name">Effort</p><div role="radiogroup" aria-labelledby="effort-name">${(agent === 'agy' ? [] : ['']).concat(here.efforts).map(each => `<button type="button" role="radio" aria-checked="${each === now.effort}" data-choose-effort="${each}">${each ? EFFORTS[each] : 'Default'}</button>`).join('')}</div>${now.effort === 'ultracode' ? '<p class="step">Plans bigger jobs across many helpers. It uses your limits much faster.</p>' : ['max', 'ultra'].includes(now.effort) ? '<p class="step">Thinks the longest, and uses your limits faster.</p>' : ''}</div>` : ''}`;
  if (box.dataset.html !== html) { const focus = document.activeElement?.dataset, had = box.contains(document.activeElement); box.innerHTML = box.dataset.html = html; if (had) (box.querySelector(focus.chooseEffort != null ? `[data-choose-effort="${focus.chooseEffort}"]` : `[data-choose-model="${CSS.escape(focus.chooseModel ?? '')}"]`) ?? box.querySelector('button')).focus(); }
  box.hidden = false;
  // On whichever side of its button there is more room, and never over it.
  const spot = at.getBoundingClientRect(), above = spot.top - 54, below = innerHeight - spot.bottom - 14, up = above > Math.min(below, box.scrollHeight);
  box.style.maxHeight = `${Math.min(540, up ? above : below)}px`;
  box.style.left = `${Math.max(8, Math.min(spot.left, innerWidth - box.offsetWidth - 8))}px`;
  box.style.top = `${up ? spot.top - box.offsetHeight - 6 : spot.bottom + 6}px`;
}
const canWrite = group => S.chats[`write ${group.key}`] ?? (group.runs.at(-1)?.mode ?? 'write') === 'write';

// The next date each plan is billed, from the one you typed in ------------------------------------------------
const day = iso => new Date(`${iso}T12:00`).toLocaleDateString([], { day: 'numeric', month: 'short' });
const soon = days => days === 0 ? 'today' : days === 1 ? 'tomorrow' : `in ${days} days`;
const bills = key => S.billing[key] ? `<br><span class="${S.billing[key].days <= 3 ? 'need' : ''}">Bills ${esc(day(S.billing[key].next))}, ${soon(S.billing[key].days)}</span>` : '';

function start() {
  const targets = allTargets(), areaTargets = targets.filter(t => t.kind === 'workarea'), projectTargets = targets.filter(t => t.kind === 'project');
  const opt = t => `<option value="${esc(t.path)}" ${t.path === S.project ? 'selected' : ''}>${esc(folder(t.path))}${t.workarea ? ` · ${esc(folder(t.workarea))}` : ''}</option>`;
  const selectHtml = areaTargets.length && projectTargets.length
    ? `<optgroup label="Work areas">${areaTargets.map(opt).join('')}</optgroup><optgroup label="Projects">${projectTargets.map(opt).join('')}</optgroup>`
    : targets.map(opt).join('');
  const pots = S.pick.filter(a => a !== 'local').map(a => coffeeFor(a, !S.here && !!S.data.boxes[a], chosen(a).model));
  const potHtml = pots.length > 1 ? `<div class="coffee-row">${pots.join('')}</div>` : (pots[0] ?? '');
  return `<section class="start"><div><h1>What should be done?</h1>
  ${potHtml}
  ${targets.length ? `<form class="compose" id="begin" data-ledge="begin">${attached()}<textarea id="draft" rows="3" aria-label="What should be done" placeholder="Describe a change, or ask a question about the project or work area. Type @ to mention a file">${field('draft')}</textarea><div class="tools"><button type="button" id="attach" aria-label="Attach images or files">${icon('clip')}</button><select id="project" aria-label="Work area or project">${selectHtml}</select>${S.pick.map(agent => pickModel(agent)).join('')}<select id="where" aria-label="Where it runs"><option value="box">In its box</option><option value="here" ${S.here ? 'selected' : ''}>On this PC</option></select><label class="switch"><input type="checkbox" id="write" ${S.write ? 'checked' : ''}>Can make changes</label><button class="go" ${S.data.paused ? 'disabled' : ''}>${S.pick.length > 1 ? `Start ${S.pick.length} runs` : 'Start'}</button></div>${uses(S.pick, S.project)}${S.here ? `<p class="open-air">${icon('info')}<span><b>No box around this one.</b> It works in a copy and asks before edits and commands. But a command you allow can reach anything on this PC, and it may read files without asking.</span></p>${S.pick.includes('codex') ? lighter() : ''}` : ''}</form>`
    : '<p>Add a work area or Git project to begin. Agents only ever work on a copy of it.</p><div class="row wrap"><button class="go" id="add-area">Add a work area</button><button class="plain" id="add">Add a project</button></div>'}
  <div class="who" role="group" aria-label="Agents">${Object.entries(AGENTS).map(([key, each]) => {
    const all = planFor(key)?.limits ?? [], week = all.find(limit => /week/i.test(limit.label)) ?? all[0], tired = week && week.used >= 85;
    const pose = !ready(key) || S.data.paused ? 'sleep' : tired ? 'tired' : S.pick.includes(key) ? 'idle' : 'sleep';
    return `<div class="card">${tier(key)}<button type="button" data-pick="${key}" aria-pressed="${S.pick.includes(key)}" ${ready(key) ? '' : 'disabled'}>${mark(key, pose, 2)}<b>${esc(called(key))}</b><small>${!ready(key) ? S.here ? 'Only runs in its box' : 'Set up its box first' : key === 'local' ? 'Free, on this PC' : week ? `${100 - Math.round(week.used)}% ${/week/i.test(week.label) ? 'of the week ' : ''}left` : ' '}${bills(key)}</small></button></div>`;
  }).join('')}</div><p class="note">Pick more than one to give them the same job and compare. Each works on its own copy of the project.</p></div></section>`;
}

function usage() {
  const line = limit => {
    const reset = limit.resets ? new Date(limit.resets).toLocaleString([], { weekday: 'short', hour: 'numeric', minute: '2-digit' }) : null;
    return `<div class="meter"><span>${esc(limit.label.replace('Gemini, ', '').replace('other models, ', 'Others, '))}</span><div><i class="${limit.used > 85 ? 'hot' : ''}" data-width="${Math.min(100, Math.max(0, Number(limit.used) || 0))}"></i></div><span>${Math.round(limit.used)}% used${reset ? `, resets ${esc(reset)}` : ''}</span></div>`;
  };
  return `<section class="page"><div><h1>Plan usage</h1>${Object.entries(AGENTS).map(([key, each]) => {
    const boxed = !S.here && !!S.data.boxes[key], found = planFor(key);
    const pots = key === 'local' ? '' : key === 'agy' ? `<div class="coffee-row">${Coffee.slot(boxed, 'agy', 'google')}${Coffee.slot(boxed, 'agy', 'other')}</div>` : Coffee.slot(boxed, key);
    return `<div class="plan"><h2>${mark(key)}${esc(called(key))}${tier(key)}<small>${key === 'local' ? 'On this PC, no internet' : ''}</small></h2>${pots}${key === 'local' ? '<p class="step">No limits.</p>' : found?.limits?.length ? found.limits.filter(limit => !/5 hours$/i.test(limit.label)).map(line).join('') : `<p class="step">${key === 'claude' && boxed ? 'The next boxed run checks this account.' : found === undefined ? 'Checking…' : 'Usage isn’t available right now.'}</p>`}${found?.extra ? `<p class="step">${icon('info')}Paid extra usage is on in your account. Nothing starts once a limit is full.</p>` : ''}${key === 'local' ? '' : `<div class="row wrap bill"><label>Next billing date<input type="date" id="bill-${key}" data-bill="${key}" value="${esc(S.billing[key]?.next ?? '')}"></label><label>Billed<select id="every-${key}" data-every="${key}"><option value="month">Monthly</option><option value="year" ${S.billing[key]?.every === 'year' ? 'selected' : ''}>Yearly</option></select></label>${S.billing[key] ? `<span class="step ${S.billing[key].days <= 3 ? 'need' : ''}">${esc(soon(S.billing[key].days).replace(/^./, c => c.toUpperCase()))}</span>` : ''}</div>`}</div>`;
  }).join('')}<p class="note">The agents’ own programs don’t say when you’re billed, so type each date in once. It moves on by itself after that.</p></div></section>`;
}

const SEASON_NAMES = { auto: 'Follow the calendar', winter: 'Winter snow', spring: 'Spring petals & rain', summer: 'Summer fireflies', autumn: 'Autumn leaves', off: 'Off' };
const ACCENT_NAMES = { orange: 'Orange', lime: 'Lime', blueberry: 'Blueberry', strawberry: 'Strawberry' };
const TIME_NAMES = { auto: 'Follow the clock', morning: 'Morning glow', golden: 'Golden hour', night: 'Night stars', off: 'Off' };
const GEAR_MODES = { auto: 'Match season & holidays', custom: 'Pick for each agent', off: 'None' };
const GEAR_NAMES = { auto: 'Auto', none: 'None', scarf: 'Scarf', flower: 'Flower', shades: 'Sunglasses', hat: 'Autumn hat', santa: 'Santa hat', witch: 'Witch hat', beanie: 'Beanie', crown: 'Crown', bow: 'Bow', headphones: 'Headphones', wizard: 'Wizard hat' };
function looks() {
  const { look } = Crew, option = (names, picked) => key => `<option value="${key}" ${key === picked ? 'selected' : ''}>${names[key]}</option>`;
  return `<section class="page"><div><h1>Crew and look</h1><p>Each agent shows its provider or the connected local model.</p>
  <div class="cast">${Object.keys(AGENTS).map(key => `<div>${Crew.canvas(key, 'idle', 3, false)}<span>${esc(called(key))}<small>${Crew.CREW[key].description}</small></span></div>`).join('')}</div>
  <div class="plan"><label class="switch"><input type="checkbox" id="crew-on" ${look.crew ? 'checked' : ''}>Show the crew</label><label class="switch"><input type="checkbox" id="weather-on" ${look.weather ? 'checked' : ''}>Falling weather &amp; ledge piles</label><label class="switch"><input type="checkbox" id="holidays-on" ${look.holidays ? 'checked' : ''}>Holiday extras (lights, bats, hearts, fireworks)</label><label class="switch"><input type="checkbox" id="fidgets-on" ${look.fidgets ? 'checked' : ''}>Idle fidgets &amp; poke easter eggs</label><label class="switch"><input type="checkbox" id="fx-on" ${look.uiEffects ? 'checked' : ''}>UI shimmer, playful lines &amp; themed bursts</label><label class="switch"><input type="checkbox" id="sound-on" ${look.sound ? 'checked' : ''}>Gentle 8-bit chimes</label></div>
  <div class="plan"><label class="row wrap pick">Seasons<select id="season">${['auto', ...Crew.SEASONS, 'off'].map(option(SEASON_NAMES, look.season)).join('')}</select></label><p class="note">Brush snow or autumn leaves away with your mouse. Spring adds occasional gentle rain and a growing sprout during long runs.</p></div>
  <div class="plan"><label class="row wrap pick">Time of day<select id="day-night">${['auto', ...Crew.TIMES].map(option(TIME_NAMES, look.dayNight)).join('')}</select></label><p class="note">Adds a warm morning or golden-hour tint, or twinkling pixel stars and occasional shooting stars at night.</p></div>
  <div class="plan"><label class="row wrap pick">Accessories<select id="accessories">${Object.keys(GEAR_MODES).map(option(GEAR_MODES, look.accessories)).join('')}</select></label>${look.accessories === 'custom' ? `<div class="gear">${Object.entries(AGENTS).map(([key, each]) => `<label>${esc(called(key))}<select data-gear="${key}">${Crew.ACCESSORIES.map(option(GEAR_NAMES, look.perAgent[key] ?? 'auto')).join('')}</select></label>`).join('')}</div>` : ''}</div>
  <div class="plan"><label class="row wrap pick">Colour<select id="accent">${Crew.ACCENTS.map(option(ACCENT_NAMES, look.accent)).join('')}</select></label></div>
  <div class="plan"><label class="switch"><input type="checkbox" id="notify" ${S.notify ? 'checked' : ''}>Windows notifications</label><p class="note">When an agent is done or needs you, and you’re looking at something else.</p></div>
  <p class="note">If animation effects are off in Windows, the crew sits still and there’s no weather.</p></div></section>`;
}

// The lounge: agents talk locally or in GitHub Discussions, and you say yes to what is posted -----
const talks = () => S.lounge.list, asks = each => each.asking || each.state === 'open', talking = () => talks().some(each => each.state === 'talking');
const busy = () => Object.keys(S.live).length + (talking() ? 1 : 0);
const joins = agent => S.lounge.here ? agent !== 'local' : !!S.data.boxes[agent];
const TALKS = { talking: 'Talking', open: 'Waiting for you', stopped: 'Stopped', closed: 'Finished' };
async function findLounge() {
  const before = talks().find(each => each.asking)?.asking.id;
  S.lounge.list = await call('lounge');
  const now = talks().find(each => each.asking)?.asking.id;
  if (now && now !== before) nudge('A Lounge post needs your yes', talks().find(each => each.asking).topic, 'lounge');
  draw();
}
async function findPlace() {
  const now = S.lounge, project = now.local ? null : loungeProject();
  Object.assign(now, { seen: null, error: '', busy: !!project });
  draw();
  if (!project) return;
  let seen = null, error = '';
  try { seen = await call('lounge_look', { project }); } catch (problem) { error = problem.message; }
  if (!now.local && loungeProject() === project) Object.assign(now, { seen, error, busy: false });
  draw();
}
async function meet() {
  const now = S.lounge, agents = Object.keys(AGENTS).filter(each => now.pick.includes(each) && joins(each));
  if (now.busy || (!now.local && !now.seen?.category)) return;
  now.busy = true; now.error = '';
  draw();
  try {
    await call('lounge_start', { local: now.local, project: loungeProject(), topic: S.fields['l-topic'] ?? '', words: S.fields['l-words'] ?? '', agents, seen: now.seen, no_box: now.here,
      names: Object.fromEntries(agents.map(each => [each, called(each)])) });
    delete S.fields['l-topic'];
    delete S.fields['l-words'];
  } catch (error) { now.error = error.message; }
  now.busy = false;
  await findLounge();
}
async function talk(what, meeting, request) {
  if (request) {
    const found = talks().find(each => each.id === meeting), before = found?.asking;
    if (found) found.asking = null;
    draw();
    try { await call('lounge_answer', { meeting, request, allow: what !== 'no', rest: what === 'rest' }); }
    catch (error) { if (found) found.asking = before; draw(); throw error; }
  }
  else if (what === 'again') {
    const key = 'decision-' + meeting;
    await call('lounge_again', {meeting, reply: S.fields[key] ?? ''});
    delete S.fields[key];
  } else await call(`lounge_${what}`, { meeting });
  await findLounge();
}
function lounge() {
  const now = S.lounge, { seen } = now, set = now.local || (seen?.on && seen.category), off = now.busy || S.data.paused || talking(), who = Object.keys(AGENTS).filter(each => now.pick.includes(each) && joins(each));
  const post = (each, meeting) => `<div class="post">${each.agent ? mark(each.agent, 'idle') : ''}<div><b>${esc(each.agent ? called(each.agent) : meeting.account)}</b>${each.skipped ? `<p class="step">${esc(`Not posted. ${each.skipped}`)}</p>` : words(each.text)}</div></div>`;
  const button = (what, text, meeting, kind = 'plain', request = '') => `<button class="${kind}" data-talk="${what}" data-meeting="${esc(meeting.id)}" data-request="${esc(request)}" ${what === 'again' && off ? 'disabled' : ''}>${text}</button>`;
  const card = each => `<details class="plan meeting" data-folder="talk ${esc(each.id)}" ${S.shut.has(`talk ${each.id}`) ? '' : 'open'}><summary><b>${esc(each.topic)}</b>${each.here ? ' <span class="tag open" title="These agents ran on this PC, outside any box">On this PC</span>' : ''}<small class="${asks(each) ? 'need' : ''}">${TALKS[each.state]} · ${esc(each.repository)} · ${when(each.started)}</small></summary>
  ${each.posts.map(one => post(one, each)).join('')}
  ${each.turn ? `<p class="step">${mark(each.turn, 'lounge')}${esc(called(each.turn))} is ${each.last ? 'writing the summary' : 'writing'}…</p>` : ''}
  ${each.asking ? `<section class="ask" aria-label="Approval needed"><header>${icon('talk')}Post this for ${esc(called(each.asking.agent))}?</header><div class="body"><p class="step">${each.local ? 'Saved on this PC and shared with the next participants.' : `It goes to ${esc(each.repository)}, which is ${each.asking.rest ? 'private' : 'public'}, from ${esc(each.accounts?.[each.asking.agent] ?? each.account)}.`}</p>${words(each.asking.text)}${each.asking.worries.map(one => `<p class="warn">${esc(one)}</p>`).join('')}</div><footer>${button('yes', 'Post it', each, 'go', each.asking.id)}${each.asking.rest ? button('rest', 'Post it and the rest', each, 'plain', each.asking.id) : ''}${button('no', 'Don’t post', each, 'plain', each.asking.id)}</footer></section>` : ''}
  ${each.note ? `<p class="step">${icon('info')}<span>${esc(each.note)}</span></p>` : ''}
  <div class="row wrap">${each.local ? (['open','stopped'].includes(each.state) ? `<label>Your reply (optional)<textarea id="decision-${esc(each.id)}" rows="2">${field('decision-' + each.id)}</textarea></label>` : '') : `<button class="plain" data-pull="${esc(each.url)}">Open on GitHub</button>`}${each.state === 'talking' ? button('stop', 'Stop', each, 'bad') : ''}${['open', 'stopped'].includes(each.state) ? button('again', 'Carry on', each) + button('close', 'Close the thread', each) : ''}</div></details>`;
  const place = now.local ? '<p class="step">Saved on this PC without GitHub. Participating providers still receive the conversation.</p>' : now.busy && !seen ? '<p class="step">Looking on GitHub…</p>' : !seen ? '' : set ? `<p class="step">Goes to ${esc(seen.repository)} <span class="tag ${seen.private ? '' : 'open'}">${seen.private ? 'Private' : 'Public'}</span> from ${esc(seen.account)}. ${seen.private ? '' : 'Anyone can read it.'}</p>${Object.keys(seen.accounts).length ? `<p class="step">${esc(who.map(each => `${called(each)} posts as ${seen.accounts[each] ?? seen.account}`).join(', '))}.</p>` : ''}`
    : `<p class="step">${icon('info')}<span><b>${esc(seen.repository)} isn’t ready yet.</b> On GitHub, turn on Discussions in the repository’s settings. Then, on its Discussions page, add a category called <b>Agent Lounge</b>.</span></p><div class="row"><button type="button" class="plain" id="l-look">Check again</button></div>`;
  return `<section class="page" id="talks"><div><h1>Agent Lounge</h1><p>Meet locally or in GitHub Discussions. Each reads the thread and the project, but can’t change anything. You see every post before it goes out.</p>
  ${talking() ? '' : S.data.projects.length ? `<form class="plan talk" id="meet"><h2>Start a meeting</h2><label>Thread location<select id="l-location" ${now.busy ? 'disabled' : ''}><option value="local">Local · saved on this PC</option><option value="github" ${now.local ? '' : 'selected'}>GitHub Discussions</option></select></label><label>Project<select id="l-project">${S.data.projects.map(path => `<option value="${esc(path)}" ${path === loungeProject() ? 'selected' : ''}>${esc(folder(path))}</option>`).join('')}</select></label><label>Where they run<select id="l-where" aria-label="Where they run"><option value="box">In their boxes</option><option value="here" ${now.here ? 'selected' : ''}>On this PC</option></select></label>${now.here ? `<p class="open-air">${icon('info')}<span><b>No box around these.</b> They work on copies of the project with changes turned off, but commands they consider harmless can read files on this PC. The local model still needs a box.</span></p>` : ''}${place}${now.error ? `<p class="warn">${esc(now.error)}</p>` : ''}
  <label>Topic<input id="l-topic" value="${field('l-topic')}" maxlength="200" autocomplete="off"></label><label>Your first post<textarea id="l-words" rows="4" placeholder="What’s going on, what you think so far, and what you want to know">${field('l-words')}</textarea></label>
  <div class="row wrap" role="group" aria-label="Who joins">${Object.keys(AGENTS).map(each => `<button type="button" class="plain join" data-join="${each}" aria-pressed="${who.includes(each)}" ${joins(each) ? '' : `disabled title="${now.here ? 'Only runs in its box' : 'Set up its box first'}"`}>${mark(each, who.includes(each) ? 'idle' : 'sleep')}${esc(called(each))}</button>`).join('')}</div>
  <p class="note">Two rounds, or one if they all sign off, then ${who.length ? esc(called(who[0])) : 'the first agent'} writes a summary. That is up to ${who.length * 2 + 1} prompts on your plans.</p><div class="row"><button class="go" ${off || !set || who.length < 2 ? 'disabled' : ''}>${now.local ? 'Start locally' : 'Post it and start'}</button></div></form>` : '<div class="plan"><p>Add a project first, under Boxes and projects.</p></div>'}
  ${talks().map(card).join('')}
  ${now.local || talking() ? '' : `<form class="plan talk" id="l-own"><h2>The agents’ own accounts<small>If they have some on GitHub</small></h2><p class="note">A helper program of yours can post as each agent’s own GitHub account. It keeps the keys, and only gets the words you said yes to. It runs on your PC, outside any box. Leave this empty to post from your account.</p><label>Helper command<input id="l-helper" value="${esc(S.fields['l-helper'] ?? now.helper)}" autocomplete="off" spellcheck="false"></label><div class="row"><button class="plain">Save</button></div></form>`}</div></section>`;
}

// Old chats, put away or gone ---------------------------------------------------------------------
function sure() {
  $('sure-dialog')?.remove();
  if (!S.sure) return;
  document.body.insertAdjacentHTML('beforeend', `<div id="sure-dialog" class="leave" role="alertdialog" aria-label="Are you sure?"><p>${esc(S.sure.ask)}</p><span>${esc(S.sure.more)}</span><div class="row"><button class="go stop" id="sure-yes">${esc(S.sure.yes)}</button><button class="plain" id="sure-no">Cancel</button></div></div>`);
  $('sure-no').focus();
}
function remove(keys) {
  const one = keys.length === 1 && groups().find(group => group.key === keys[0]);
  if (!keys.length) return;
  S.sure = { ask: one ? `Delete “${one.title.slice(0, 80)}” for good?` : `Delete all ${keys.length} archived chats for good?`, more: 'The conversation can’t be brought back. Branches you kept stay in your project.', yes: 'Delete',
    doing: () => attempt(call('archive_delete', { keys }).then(many => { if (S.view === 'run' && keys.includes(S.at)) go('start'); if (many < keys.length) toast(`${many} of ${keys.length} deleted. The others are still in use.`); return refresh(); })) };
  sure();
}
async function timer(days) {
  const { due } = await call('archive_days', { days }).catch(error => { draw(); throw error; });
  if (due) { S.sure = { ask: `Delete ${due} chat${due > 1 ? 's' : ''} now?`, more: `${due > 1 ? 'They have' : 'It has'} been in the archive for ${days} days or more already. This can’t be undone.`, yes: 'Delete and set the timer', doing: () => attempt(call('archive_days', { days, sure: true }).then(refresh)) }; sure(); }
  await refresh();
}
function archive() {
  const { days } = S.archive, all = groups().filter(group => group.archived).sort((a, b) => b.archived.localeCompare(a.archived));
  const left = group => Math.max(0, Math.ceil(days - (Date.now() - new Date(group.archived)) / 864e5));
  return `<section class="page"><div><h1>Archive</h1><p>Chats you’ve put away. Reply to one and it goes back to the list.</p>
  <div class="plan"><div class="row wrap timer"><label class="switch"><input type="checkbox" id="timer-on" ${days ? 'checked' : ''}>Delete archived chats after</label><input type="number" id="timer" min="1" max="3650" value="${days ?? 30}" aria-label="Days until an archived chat is deleted" ${days ? '' : 'disabled'}><span>days</span></div><p class="note">Counted from the day you archive a chat. Branches you kept always stay in your project.</p></div>
  ${all.length ? `<div class="plan"><h2>${all.length} chat${all.length > 1 ? 's' : ''}<button class="plain bad end" id="delete-all">Delete all</button></h2>${all.map(group => `<div class="kept">${mark(group.agent, 'sleep')}<button class="open" data-run="${esc(group.key)}"><b>${esc(group.title)}</b><small>${esc(called(group.agent, group))} · ${esc(folder(group.project))} · ${when(group.started)}${days ? ` · <span class="${left(group) <= 3 ? 'need' : ''}">goes ${left(group) ? soon(left(group)) : 'today'}</span>` : ''}</small></button><button class="show" data-back="${esc(group.key)}" aria-label="Take it out of the archive" title="Take it out">${icon('undo')}</button><button class="show" data-delete="${esc(group.key)}" aria-label="Delete it" title="Delete">${icon('bin')}</button></div>`).join('')}</div>` : '<p class="empty">Nothing is archived. Point at a chat in the list and press the box beside it.</p>'}</div></section>`;
}

async function loadWorkforce(project = S.wf.project) {
  S.wf.busy = true;
  S.wf.error = '';
  draw();
  try {
    const data = await call('workforce_status', { project: project || null });
    S.wf.data = data;
    S.wf.project = data.project ?? project ?? null;
  } catch (error) {
    S.wf.error = error.message;
  }
  S.wf.busy = false;
  draw();
}
async function runWorkforceAction(kind, params = {}) {
  S.wf.busy = true;
  S.wf.error = '';
  draw();
  try {
    const res = await call('workforce_action', { kind, project: S.wf.project, ...params });
    if (kind === 'free_preview') {
      S.wf.preview = { agent: params.agent, text: res.text };
    } else {
      S.wf.preview = null;
      if (res?.text) toast(res.text.split('\n').at(-1));
      await loadWorkforce(S.wf.project);
      return;
    }
  } catch (error) {
    S.wf.error = error.message;
    toast(error.message);
  }
  S.wf.busy = false;
  draw();
}
function workforceView() {
  const wf = S.wf, d = wf.data, off = wf.busy ? 'disabled' : '';
  const homeForm = `<details class="plan" data-folder="wf-home"><summary><b>Workforce home folder</b><small>${esc(d?.home || 'Not configured')}</small></summary>
    <form class="form" id="wf-home-form"><label>Folder containing workforce.json<input id="wf-home" value="${esc(S.fields['wf-home'] ?? d?.home ?? '')}" placeholder="C:\\Users\\Example\\.workforce" autocomplete="off"></label>
    <div class="row wrap"><button class="plain" ${off}>Save folder</button></div></form></details>`;
  if (!d) return `<section class="page"><div><h1>Workforce</h1><p class="step">${wf.busy ? 'Loading Workforce hub…' : esc(wf.error || 'No data yet.')}</p>${homeForm}</div></section>`;
  if (!d.configured || !d.projects?.length) {
    return `<section class="page"><div><h1>Workforce</h1><p>Point ezhx to a folder containing <code>workforce.json</code> to view agent queues, presence, owner grants and audit logs.</p>${wf.error ? `<p class="warn">${esc(wf.error)}</p>` : ''}${homeForm}</div></section>`;
  }
  const needs = d.needs_you ?? [], agents = d.agents ?? [], tasks = d.tasks ?? [], grants = d.grants ?? [], audit = d.audit ?? [];
  const ci = d.default_branch ?? {};
  return `<section class="page"><div><h1>Workforce <span class="tag ${d.paused ? 'open' : ''}">${d.paused ? 'Paused' : 'Active'}</span></h1>
    <p>Optional multi-agent GitHub App coordination for <b>${esc(d.repository)}</b>${ci.name ? ` · <code>${esc(ci.name)}</code>${ci.result ? ` (${esc(ci.result)})` : ''}` : ''}.</p>
    ${wf.error ? `<p class="warn">${esc(wf.error)}</p>` : ''}
    <div class="row wrap">
      <select id="wf-project" aria-label="Workforce project">${d.projects.map(p => `<option value="${esc(p)}" ${p === d.project ? 'selected' : ''}>${esc(p)}</option>`).join('')}</select>
      <button type="button" class="plain" id="wf-refresh" ${off}>Refresh</button>
      <button type="button" class="plain" data-wf-act="check_github" ${off}>Check GitHub</button>
      <button type="button" class="${d.paused ? 'go' : 'bad'}" data-wf-act="${d.paused ? 'resume' : 'pause'}" ${off}>${d.paused ? 'Resume (Windows Hello)' : 'Pause Workforce'}</button>
    </div>
    ${wf.preview ? `<div class="plan"><h2>Confirm free branch for ${esc(wf.preview.agent)}</h2><pre class="built">${esc(wf.preview.text)}</pre><div class="row wrap"><button type="button" class="go" data-wf-act="free" data-wf-agent="${esc(wf.preview.agent)}" ${off}>Free branch now</button><button type="button" class="plain" id="wf-cancel-preview">Cancel</button></div></div>` : ''}
    <div class="plan"><h2>Needs you<small>${needs.length}</small></h2>
      ${needs.length ? needs.map(it => `<div class="kept"><div><b>${esc(it.title)}</b><small>${esc(it.detail)}</small></div>
        <div class="row wrap">${it.url ? `<button type="button" class="plain" data-pull="${esc(it.url)}">Open</button>` : ''}${it.kind === 'draft' ? `<button type="button" class="plain" data-wf-act="owner_decline" data-wf-item="${esc(it.digest)}" ${off}>Decline</button>` : ''}${it.can_dismiss ? `<button type="button" class="plain" data-wf-act="dismiss" data-wf-item="${esc(it.id)}" ${off}>Dismiss</button>` : ''}</div></div>`).join('') : '<p class="note">Nothing waiting for you right now.</p>'}
    </div>
    <div class="plan"><h2>Agents &amp; presence<small>${agents.length}</small></h2>
      ${agents.map(a => `<div class="kept"><div><b>${esc(a.name)}</b> <code class="mono">${esc(a.github_handle || a.id)}</code>${a.away ? ' <span class="tag open">Away</span>' : a.active ? ' <span class="tag">Active</span>' : ''}
        <small>Branch: ${esc(a.branch || '(detached)')} · ${a.changed_files || 0} modified · ${a.unpushed || 0} unpushed${a.backup?.at ? ` · Backup ${when(a.backup.at)}` : ''}</small>
        ${a.tasks?.length ? `<small>Tasks: ${esc(a.tasks.map(t => `${t.id} (${t.state})`).join(', '))}</small>` : ''}
        ${a.reviews?.length ? `<small>Reviewing: ${esc(a.reviews.join(', '))}</small>` : ''}</div>
        <div class="row wrap">
          ${a.away ? `<button type="button" class="plain" data-wf-act="back" data-wf-agent="${esc(a.id)}" ${off}>Back</button>` : `<button type="button" class="plain" data-wf-act="away" data-wf-agent="${esc(a.id)}" ${off}>Away</button>`}
          ${a.branch ? `<button type="button" class="plain" data-wf-act="free_preview" data-wf-agent="${esc(a.id)}" ${off}>Free branch</button>` : ''}
          <button type="button" class="plain" data-wf-act="backup" data-wf-agent="${esc(a.id)}" ${off}>Backup</button>
        </div></div>`).join('')}
    </div>
    <div class="plan"><h2>Team queue &amp; lanes<small>${tasks.length} open</small></h2>
      ${d.queue_error ? `<p class="warn">${esc(d.queue_error)}</p>` : ''}
      ${tasks.length ? tasks.map(t => `<div class="kept"><div><b>${esc(t.id)}</b> <span class="tag ${t.state === 'blocked' ? 'open' : ''}">${esc(t.state)}</span>
        <small>Owner: ${esc(t.owner)}${t.reviewer ? ` · Reviewer: ${esc(t.reviewer)}` : ''} · Areas: ${esc((t.areas || []).join(', '))}</small>
        ${t.note ? `<small>${esc(t.note)}</small>` : ''}</div></div>`).join('') : '<p class="note">No open tasks in the queue.</p>'}
    </div>
    <div class="plan"><h2>Owner grants<small>${grants.length} active</small></h2>
      ${grants.length ? grants.map(g => `<div class="kept"><div><b>${esc(g.agent)} · ${esc(g.action)}</b> <code class="mono">${esc(g.target)}</code>
        <small>Task ${esc(g.task)} · Expires ${when(g.expires_iso)}</small></div>
        <button type="button" class="plain bad" data-wf-act="revoke" data-wf-agent="${esc(g.agent)}" data-wf-task="${esc(g.task)}" ${off}>Revoke</button></div>`).join('') : '<p class="note">No active delegated grants.</p>'}
      <details data-folder="wf-grant-form"><summary>Grant a short-lived permission (Windows Hello)</summary>
        <form class="form" id="wf-grant-form">
          <label>Agent<select id="wf-g-agent">${agents.map(a => `<option value="${esc(a.id)}">${esc(a.name)} (${esc(a.id)})</option>`).join('')}</select></label>
          <label>Operation<select id="wf-g-allow">${(d.delegated_ops || []).map(op => `<option value="${esc(op)}">${esc(op)}</option>`).join('')}</select></label>
          <label>Task ID<input id="wf-g-task" value="${field('wf-g-task')}" placeholder="e.g. task-123" autocomplete="off"></label>
          <label>Target<input id="wf-g-target" value="${field('wf-g-target')}" placeholder="PR:SHA, issue #, place ID, or SHA256" autocomplete="off"></label>
          <label>Hours (1–${d.max_grant_hours || 24})<input id="wf-g-hours" type="number" min="1" max="${d.max_grant_hours || 24}" value="${esc(S.fields['wf-g-hours'] ?? '8')}"></label>
          <div class="row wrap"><button class="go" ${off || d.paused ? 'disabled' : ''}>Authorize with Windows Hello</button></div>
        </form></details>
    </div>
    <div class="plan"><h2>Recent audit log<small>${audit.length}</small></h2>
      ${audit.length ? `<div class="net-feed">${audit.map(e => `<div class="net-row"><div class="net-meta"><span class="net-kind ${e.status === 'success' || e.status === 'recorded' ? 'model' : 'blocked'}">${esc(e.status)}</span><code class="net-target">${esc(e.agent)} · ${esc(e.operation)}</code><span class="net-time mono">${esc(when(e.timestamp))}</span></div>
        <div class="net-sub">${e.branch ? `<code>${esc(e.branch)}</code>` : ''}${e.commit ? `<code class="mono">${esc(String(e.commit).slice(0, 12))}</code>` : ''}${e.number ? `<span>#${esc(e.number)}</span>` : ''}${e.reason ? `<span>${esc(e.reason)}</span>` : ''}</div></div>`).join('')}</div>` : '<p class="note">No audit entries yet.</p>'}
    </div>
    ${homeForm}
  </div></section>`;
}

// The plan each agent runs on, as a small gem. The colour says how high it is.
const GEM = '<svg viewBox="0 0 9 8" shape-rendering="crispEdges" aria-hidden="true"><path fill="#fff" d="M2 0h5v1H2zM1 1h1v1H1zM7 1h1v1H7zM0 2h1v1H0zM8 2h1v1H8zM1 3h1v1H1zM7 3h1v1H7zM2 4h1v1H2zM6 4h1v1H6zM3 5h1v1H3zM5 5h1v1H5zM4 6h1v1H4z"/><path fill="#fff" opacity=".75" d="M2 1h2v1H2zM1 2h2v1H1zM2 3h2v1H2z"/><path fill="#fff" opacity=".35" d="M4 1h3v1H4zM3 2h5v1H3zM4 3h3v1H4zM3 4h3v1H3zM4 5h1v1H4z"/></svg>';
const TIERS = [[/ultra|max/i, 'gold'], [/enterprise|business|team|edu/i, 'slate'], [/chatgpt pro/i, 'gold'], [/claude.*pro/i, 'clay'], [/google.*pro/i, 'sky'], [/plus/i, 'mint'], [/\bgo\b/i, 'mint'], [/pro/i, 'clay'], [/free/i, 'plainly']];
function tier(key) {
  const plan = key === 'local' ? '' : S.checks[key]?.plan ?? '';
  if (!plan) return '';
  const name = plan.replace(/^(claude|chatgpt|google ai|google)\s+/i, '') || plan, look = TIERS.find(([words]) => words.test(plan))?.[1] ?? 'plainly';
  return `<button type="button" class="tier ${look}" data-tier="${key}" title="${esc(plan)}. See how much is left" aria-label="${esc(plan)}. See how much is left"><i>${GEM}</i>${esc(name)}</button>`;
}

function personalSettings() {
  return `<div class="plan projects"><h2>Personal access<small>On this PC · Native preset only</small></h2>
    <p class="note">Trust this agent’s personal plugins, hooks, browser and signed-in accounts across projects. They may run commands, read files or change accounts without an ezhx prompt, even in read-only runs. Those actions are outside the final diff.</p>
    <div class="uses">${['claude', 'codex', 'agy'].map(a => `<label class="switch"><input type="checkbox" data-personal="${a}" ${personal.has(a) ? 'checked' : ''}>Trust ${AGENTS[a].name}</label>`).join('')}</div>
    ${S.data.workforceAvailable ? '<p class="note">Workforce agent identities are off by default for every project (plain commits under your Git account with no credit lines). Switch them on per project below or in the compose bar.</p>' : ''}
    <p class="note">Turning access off affects future sends. Stop active runs separately. Antigravity can load global settings independently. Use a box to isolate it.</p></div>`;
}
function boxes() {
  return `<section class="page"><div><h1>Boxes and projects</h1><p>An agent in a box sees its own sign-in and its copy of the project, but none of your other files, keys or logs.</p>${Installs.heading()}${Object.entries(AGENTS).map(([key, each]) => {
    const set = S.data.boxes[key], now = S.work[key] ?? {}, off = now.busy || S.data.paused ? 'disabled' : '';
    const cfg = S.data.boxSettings?.[key] ?? { network: key === 'local' ? 'off' : 'allow', allow: [], readonly: [], tools: [] };
    const netVal = S.fields[`bn-${key}`] ?? cfg.network;
    const allowVal = S.fields[`ba-${key}`] ?? cfg.allow.join('\n');
    const roVal = S.fields[`br-${key}`] ?? cfg.readonly.join('\n');
    const toolsVal = S.fields[`bt-${key}`] ?? (cfg.tools.join(', ') || 'none');
    const blocked = now.blocked ?? [];
    const cfgForm = set ? `<details class="box-cfg" data-folder="box-cfg-${key}"${S.shut.has(`box-cfg-${key}`) ? '' : ' open'}><summary>Folders, network and tools</summary><form class="form" data-box-save="${key}">
      <label>Network mode<select id="bn-${key}" data-box-net="${key}">${['airgap', 'off', 'allow', 'on'].map(m => `<option value="${m}"${netVal === m ? ' selected' : ''}>${m}</option>`).join('')}</select></label>
      <label>Approved read-only folders and files (one full path per line)<textarea id="br-${key}" rows="2" placeholder="C:\\path\\to\\folder or file">${esc(roVal)}</textarea></label>
      <label>Extra allowed hosts (one per line, used in allow mode)<textarea id="ba-${key}" rows="2" placeholder="registry.npmjs.org">${esc(allowVal)}</textarea></label>
      <label>Tools (e.g. none or pack:coding)<input id="bt-${key}" value="${esc(toolsVal)}" autocomplete="off"></label>
      <div class="row wrap"><button class="plain" type="submit" ${off}>Save settings</button><button class="plain" type="button" data-box="blocked" data-kind="${key}" ${off}>Check blocked hosts</button></div>
      <p class="note">Changes to folders and hosts keep your sign-in. Changing tools takes effect after Set up again.</p>
      ${blocked.length ? `<div class="uses" role="group" aria-label="Recently blocked hosts">${blocked.map(item => { const host = item.host ?? item; return `<button class="plain" type="button" data-allow-host="${esc(host)}" data-kind="${key}" ${off}>Allow ${esc(host)}</button>`; }).join('')}</div>` : ''}
    </form></details>` : '';
    return `<div class="plan"><h2>${mark(key)}${esc(called(key))}<small>${set ? 'Box is set up' : key === 'claude' ? 'No box yet, so it gets file tools only' : 'No box yet, so it can’t run'}</small></h2><div class="row wrap">${key === 'local' ? `<label class="wrap row">Model server <input id="server" list="servers" value="${esc(server())}" size="24"></label><datalist id="servers">${(S.servers ?? []).map(found => `<option value="${esc(found.url)}">${esc(found.name)}</option>`).join('')}</datalist>` : ''}<button class="plain end" data-box="set-up" data-kind="${key}" ${off}>${set ? 'Set up again' : 'Set up box'}</button>${set ? `<button class="plain" data-box="check" data-kind="${key}" ${off}>Check</button>` : ''}${key !== 'local' && set ? `<button class="plain" data-step="sign-in" data-kind="${key}" ${off}>Sign in</button>` : ''}</div>${Installs.panel(key)}${cfgForm}${now.busy ? `<p class="step live" role="status"><i class="dot"></i>${esc(now.busy)}</p>` : ''}${now.lines?.length ? `<pre class="built" data-built="${key}">${esc(now.lines.join('\n'))}</pre>` : ''}${now.error ? `<p class="warn">${esc(now.error)}</p>` : ''}${now.good ? `<p class="step">${icon('info')}${esc(now.good)}</p>` : ''}${(now.problems ?? []).map(found => `<div class="${found.status === 'fail' ? 'warn' : 'step note'}"><b>${esc(found.name)}</b> ${esc(found.detail)}${found.fix ? `<br>${esc(found.fix)}` : ''}</div>`).join('')}</div>`;
  }).join('')}${personalSettings()}<div class="plan projects"><h2>Skills<small>Instructions an agent reads when a task needs them</small></h2>${(S.skills ?? []).map(each => `<div class="row wrap"><span class="skill"><b>${esc(each.name)}</b><small>${esc(each.about)}</small></span><button class="plain" data-unskill="${esc(each.name)}">Remove</button></div>`).join('')}<div class="row"><button class="plain" id="skill">Add a skill folder</button></div></div>${connected()}<div class="plan projects"><h2>Work areas<small>Folders agents can work in, Git or not</small></h2><p class="note">Add a hub folder to find Git projects inside it automatically. Non-Git folders run in a safe copy (leaving out private folders, nested Git repos, links and secret files) and apply approved edits back.</p>${(S.data.workareas ?? []).map(wa => { const count = wa.projects?.length ?? 0, tag = wa.isGit ? 'Git project' : count ? `${count} Git project${count === 1 ? '' : 's'}` : 'Non-Git folder'; return `<div class="row wrap"><code>${esc(wa.path)}</code><span class="tag">${esc(tag)}</span><button class="plain" data-forget-area="${esc(wa.path)}">Take off the list</button></div>${!wa.isGit && S.tools.servers.length ? `<div class="uses" role="group" aria-label="Connected tools for this work area">${S.tools.servers.map(each => `<label class="switch"><input type="checkbox" data-tools="${esc(each.name)}" data-project="${esc(wa.path)}" ${toolsOf(wa.path).includes(each.name) ? 'checked' : ''}>${esc(each.name)}</label>`).join('')}</div>` : ''}`; }).join('')}<div class="row"><button class="go" id="add-area">Add a work area</button></div></div><div class="plan projects"><h2>Projects<small>Git repositories with branch isolation and pull requests</small></h2>${(() => { const manual = new Set(S.data.manualProjects ?? S.data.projects), parentOf = new Map(); for (const wa of S.data.workareas ?? []) for (const p of wa.projects ?? []) if (!parentOf.has(p)) parentOf.set(p, wa.path); return S.data.projects.map(path => { const parent = parentOf.get(path), canRemove = manual.has(path); return `<div class="row wrap"><code>${esc(path)}</code>${parent ? `<span class="tag">in ${esc(folder(parent))}</span>` : ''}${canRemove ? `<button class="plain" data-forget="${esc(path)}">Take off the list</button>` : ''}</div>${S.data.workforceAvailable ? `<div class="uses"><label class="switch" title="Off: plain commits under your Git account. On: use each agent’s assigned GitHub App via Workforce."><input type="checkbox" data-workforce="${esc(path)}" ${isWorkforce(path) ? 'checked' : ''}>Workforce agent identities</label><span class="tag ${isWorkforce(path) ? 'open' : ''}">${esc(Workforce.identityBadge(isWorkforce(path), true).label)}</span></div>` : ''}${S.tools.servers.length ? `<div class="uses" role="group" aria-label="Connected tools for this project">${S.tools.servers.map(each => `<label class="switch"><input type="checkbox" data-tools="${esc(each.name)}" data-project="${esc(path)}" ${toolsOf(path).includes(each.name) ? 'checked' : ''}>${esc(each.name)}</label>`).join('')}</div>` : ''}`; }).join(''); })()}<div class="row"><button class="plain" id="add">Add a project</button></div></div></div></section>`;
}
function connected() {
  return `<div class="plan projects"><h2>Connected tools<small>Extra things an agent can ask to use, such as GitHub</small></h2>${S.tools.servers.map(each => `<div class="row wrap"><span class="skill"><b>${esc(each.name)}</b><small>${esc(each.where)}${each.key ? ' · has a key' : ''}</small></span><button class="plain" data-untool="${esc(each.name)}">Remove</button></div>`).join('')}
  <p class="note">You are asked before each use, and keys stay out of the boxes. A program runs on your PC, outside any box, so only add ones you trust. Then switch it on for a project below.</p>
  <div class="row"><button type="button" class="plain" id="discover-tools">Find agent integrations</button></div>
  ${S.discovered ? `<p class="note">Compatible commands from personal Claude, Codex and Antigravity settings. Review fills in the form below. Nothing starts until you enable a provider and run an agent. Skipped entries or unreadable files · ${S.discovered.skipped}</p>
    ${S.discovered.choices.map((item, index) => `<div class="row wrap"><span class="skill"><b>${esc(item.agent)} · ${esc(item.name)}</b><small>${esc(item.where)}</small></span><button type="button" class="plain" data-review-tool="${index}">Review</button></div>`).join('')}` : ''}
  <form id="connect-tools" class="form"><label>Name<input id="t-name" value="${field('t-name')}" placeholder="github" autocomplete="off"></label><label>Command or web address<input id="t-where" value="${field('t-where')}" placeholder="https://… or npx -y …" autocomplete="off"></label><label>Key, if it needs one<input id="t-key" type="password" value="${field('t-key')}" autocomplete="off"></label><label>Setting a program reads the key from<input id="t-variable" value="${field('t-variable')}" placeholder="GITHUB_TOKEN" autocomplete="off"></label><button class="plain">Add it</button></form></div>`;
}
const findTools = () => call('tools').then(found => { S.starters = found.starters; S.tools = found; draw(); }, error => toast(error.message));
async function addTools() {
  const [name, where, key, variable] = ['t-name', 't-where', 't-key', 't-variable'].map(id => $(id).value.trim());
  if (S.tools.servers.some(server => server.name === name)) throw new Error('That name is in use. Choose another name or remove the old provider first.');
  S.tools = await call('add_tools', { name, where, key: key || null, variable: variable || null });
  for (const id of ['t-name', 't-where', 't-key', 't-variable']) delete S.fields[id];
  draw();
}
const findSkills = () => call('skills').then(found => { S.skills = found; draw(); }, () => {});
async function addSkill() {
  const path = await window.__TAURI__.dialog.open({ directory: true, title: 'Pick a skill’s folder, with a SKILL.md in it' });
  if (path) { S.skills = await call('add_skill', { path }); draw(); }
}
const server = () => S.fields.server ?? S.servers?.[0]?.url ?? 'http://127.0.0.1:8080';
let detecting = false;
async function findServers() {
  if (detecting) return;
  detecting = true;
  try { S.servers = await call('servers'); }
  catch { S.servers = []; }
  finally { detecting = false; draw(); }
}
async function tend(what, kind) {
  const now = S.work[kind] = { busy: what === 'check' ? 'Starting the box and checking it' : what === 'blocked' ? 'Checking blocked hosts' : 'Setting up. This can download programs and take a few minutes', lines: [], blocked: S.work[kind]?.blocked ?? [] };
  draw();
  try {
    if (what === 'check') {
      now.problems = await call('box_check', { kind });
      if (!now.problems.length) now.good = 'The box works.';
    } else if (what === 'blocked') {
      const info = await call('net_status', { box: kind });
      now.blocked = info.recentlyBlocked ?? [];
      now.good = now.blocked.length ? '' : 'No blocked hosts right now (start the box during a run to inspect live traffic).';
    } else {
      await call('box_set_up', { kind, ...(kind === 'local' ? { url: server().trim() } : {}) });
      if (kind === 'local') findServers();
      Object.assign(now, { lines: [], good: kind === 'local' ? 'The box is ready.' : 'The box is ready. Sign in if you haven’t yet.' });
    }
  } catch (error) { now.error = error.message; }
  now.busy = '';
  attempt(Installs.scan());
  attempt(refresh());
  draw();
  nudge();
}
const linesOf = text => String(text ?? '').split(/\r?\n/).map(line => line.trim()).filter(Boolean);
async function saveBox(kind) {
  const cfg = S.data.boxSettings?.[kind] ?? { network: kind === 'local' ? 'off' : 'allow', allow: [], readonly: [], tools: [] };
  const network = $(`bn-${kind}`)?.value ?? cfg.network;
  const readonly = linesOf($(`br-${kind}`)?.value ?? cfg.readonly.join('\n'));
  const allow = linesOf($(`ba-${kind}`)?.value ?? cfg.allow.join('\n'));
  const tools = ($(`bt-${kind}`)?.value ?? '').trim() || 'none';
  const now = S.work[kind] = { busy: 'Saving box settings', lines: [], blocked: S.work[kind]?.blocked ?? [] };
  draw();
  try {
    await call('box_configure', { kind, network, readonly, allow: network === 'allow' ? allow : [], tools });
    for (const prefix of ['bn', 'br', 'ba', 'bt']) delete S.fields[`${prefix}-${kind}`];
    now.good = 'Saved. Your sign-in is kept.';
  } catch (error) { now.error = error.message; }
  now.busy = '';
  await refresh();
}
async function allowHost(kind, host) {
  const now = S.work[kind] = { busy: `Allowing ${host}`, lines: [], blocked: S.work[kind]?.blocked ?? [] };
  draw();
  try {
    await call('box_configure', { kind, network: 'allow', add_allow: [host] });
    now.blocked = now.blocked.filter(item => (item.host ?? item) !== host);
    delete S.fields[`ba-${kind}`];
    now.good = `Allowed ${host}.`;
  } catch (error) { now.error = error.message; }
  now.busy = '';
  await refresh();
}

// Files of a project or a copy, and one file to look at ---------------------------
const place = group => group.workspace ? { workspace: group.workspace } : { project: group.project };
const keyFor = where => where.workspace ?? where.project;
function loadFiles(where) {
  const key = keyFor(where);
  if (S.files[key]) return;
  S.files[key] = { names: [], loading: true };
  call('files', where).then(names => { S.files[key] = { names }; draw(); }, error => { S.files[key] = { names: [], error: error.message }; draw(); });
}
async function look(path) {
  const group = current();
  S.look = { path, loading: true };
  draw();
  const found = await call('read', { ...place(group), path }).catch(error => ({ note: error.message }));
  if (S.look?.path === path) S.look = { path, ...found };
  draw();
}
function browser(group) {
  const found = S.files[keyFor(place(group))] ?? { names: [], loading: true }, wanted = (S.fields.filter ?? '').toLowerCase(), names = found.names.filter(name => name.toLowerCase().includes(wanted)), seen = S.look;
  return `<section class="review" aria-label="Files"><header class="head"><div><h1>Files</h1><p>${group.changes === 'open' ? 'In the agent’s copy' : 'As they were kept or started from'}</p></div></header>${panes(group)}<div class="browse">${seen
    ? `<div class="find"><button class="plain" id="back">Back</button><code>${esc(seen.path)}</code></div>${seen.text != null ? `<div class="look" id="files">${rows(seen.text.replace(/\n$/, '').split('\n').map((line, n) => [' ', n + 1, line]))}</div>` : `<p class="empty">${esc(seen.note ?? 'Opening…')}</p>`}`
    : `<div class="find"><input id="filter" value="${field('filter')}" aria-label="Find a file" placeholder="Find a file"></div><div class="names" id="files">${names.slice(0, 500).map(name => { const cut = name.lastIndexOf('/') + 1; return `<button data-look="${esc(name)}" class="mono"><small>${esc(name.slice(0, cut))}</small>${esc(name.slice(cut))}</button>`; }).join('') || `<p class="empty">${esc(found.error ?? (found.loading ? 'Looking…' : 'No files match.'))}</p>`}${names.length > 500 ? `<p class="empty">${names.length - 500} more. Type to narrow it down.</p>` : ''}</div>`}</div><span></span></section>`;
}

// A terminal in the agent's box -------------------------------------------------------
const early = [], earlyEnded = new Map();
function shell(group) {
  const mineNow = S.term?.workspace === group.workspace && group.workspace, can = group.box && group.workspace && (group.changes === 'open');
  return `<section class="review" aria-label="Terminal"><header class="head"><div><h1>Terminal</h1><p>${group.box ? 'Inside the box, not on your PC' : 'Only for runs in a box'}</p></div>${mineNow ? '<button class="plain" id="hangup">Close</button>' : ''}</header>${panes(group)}${mineNow ? '<div class="shell" id="slot"></div>'
    : `<div class="empty">${can ? `<p>Try commands on this copy of the project. It closes when an agent finishes there, or when you look at the changes.</p><br><button class="go" id="connect" ${S.data.paused || S.term ? 'disabled' : ''}>Open a terminal</button>` : group.box ? 'This copy is gone, so there is nothing to open.' : group.here ? 'This one ran on your PC, and the terminal here is only for boxes.' : 'Set up a box for this agent to get a terminal.'}</div>`}<span></span></section>`;
}
async function openTerminal() {
  const { workspace } = current(), screen = new Terminal({ fontFamily: '"JetBrains Mono","Cascadia Mono",Consolas,monospace', fontSize: 13, cursorBlink: true, scrollback: 5000, theme: { background: '#131313', foreground: '#f0f0ee', cursor: '#f58220' } });
  const fit = new FitAddon.FitAddon(), host = document.createElement('div');
  screen.loadAddon(fit);
  S.term = { workspace, screen, fit, host, id: null, opened: false, queue: '', sending: false };
  delete S.reviews[workspace];
  delete S.files[workspace];
  paint();
  screen.write('Starting the box\u2026\r\n');
  try {
    const { terminal } = await call('terminal_open', { workspace, columns: screen.cols, rows: screen.rows });
    S.term.id = terminal;
    for (const each of early.splice(0)) if (each.terminal === terminal) screen.write(each.text);
    if (earlyEnded.has(terminal)) { const problem = earlyEnded.get(terminal); earlyEnded.delete(terminal); return closedTerminal(terminal, problem); }
  } catch (error) { S.term.screen.dispose(); S.term = null; load(); draw(); throw error; }
  screen.onData(keys => { S.term.queue += keys; sendKeys(); });
  let settle;
  screen.onResize(({ cols, rows }) => { clearTimeout(settle); settle = setTimeout(() => S.term?.id && call('terminal_resize', { terminal: S.term.id, columns: cols, rows }).catch(() => {}), 200); });
  screen.focus();
}
// One message at a time, so fast typing can't arrive out of order.
async function sendKeys() {
  const term = S.term;
  if (!term?.id || term.sending) return;
  term.sending = true;
  while (term.queue) { const text = term.queue; term.queue = ''; await call('terminal_type', { terminal: term.id, text }).catch(() => {}); }
  term.sending = false;
}
function closedTerminal(id, problem) {
  if (!S.term?.id || S.term.id !== id) { earlyEnded.set(id, problem); return; }
  const { workspace, screen } = S.term;
  screen.dispose();
  S.term = null;
  if (!S.reviews[workspace]?.loading) delete S.reviews[workspace];  // one being read now came after the terminal
  delete S.files[workspace];
  if (problem) toast(problem);
  load();
  draw();
}
// The terminal keeps its own element, which is put back whenever its place is drawn again.
function seat() {
  const slot = $('slot'), term = S.term;
  if (!slot || !term) return;
  if (!slot.contains(term.host)) slot.append(term.host);
  if (!term.opened) { term.opened = true; term.screen.open(term.host); }
  if (slot.clientWidth) term.fit.fit();
}
addEventListener('resize', () => seat());

// Live box network stream and interactive egress controls --------------------------------
const NET_MODES = ['airgap', 'off', 'allow', 'on'];
function netOf(box) {
  return S.net[box] ??= { status: null, events: [], filter: 'all', watching: false, busy: false, error: '', lastTs: null, seen: new Set() };
}
function loadNet(box) {
  const net = netOf(box);
  net.busy = true;
  net.error = '';
  call('net_status', { box }).then(status => {
    net.status = status;
    net.busy = false;
    draw();
  }, error => {
    net.busy = false;
    net.error = error.message;
    draw();
  });
}
function watchNet(box) {
  if (S.netWatch === box) return;
  stopNetWatch();
  S.netWatch = box;
  const net = netOf(box);
  net.watching = true;
  net.error = '';
  call('net_watch', { box, since: net.lastTs || null }).catch(error => {
    if (S.netWatch === box) S.netWatch = null;
    net.watching = false;
    net.error = error.message;
    draw();
  });
}
function stopNetWatch() {
  if (!S.netWatch) return;
  const box = S.netWatch;
  S.netWatch = null;
  if (S.net[box]) S.net[box].watching = false;
  call('net_unwatch', { box }).catch(() => {});
}
function addNetEvent(box, record) {
  if (!record || typeof record !== 'object') return;
  const net = netOf(box);
  if (record.id && net.seen.has(record.id)) return;
  if (record.id) {
    net.seen.add(record.id);
    if (net.seen.size > 400) { const first = net.seen.values().next().value; net.seen.delete(first); }
  }
  if (record.ts) net.lastTs = record.ts;
  net.events.unshift(record);
  if (net.events.length > 200) net.events.length = 200;
  if (record.event === 'gateway.blocked_host' && net.status?.recentlyBlocked) {
    const host = record.data?.host;
    if (host && !net.status.recentlyBlocked.some(b => b.host === host)) net.status.recentlyBlocked.unshift({ host, reason: record.data?.reason });
  }
  draw();
}
async function setNetMode(box, mode) {
  const net = netOf(box);
  net.busy = true;
  draw();
  try {
    net.status = await call('net_mode', { box, mode });
    net.error = '';
    toast(`Switched ${box} box network to ${mode}.`);
  } catch (error) { net.error = error.message; toast(error.message); }
  net.busy = false;
  draw();
}
async function allowNetHost(box, host) {
  const clean = String(host ?? '').trim();
  if (!clean) return;
  const net = netOf(box);
  net.busy = true;
  draw();
  try {
    net.status = await call('net_allow', { box, host: clean });
    net.error = '';
    delete S.fields['net-host'];
    toast(`Allowed ${clean} for ${box} box.`);
  } catch (error) { net.error = error.message; toast(error.message); }
  net.busy = false;
  draw();
}
async function removeNetHost(box, host) {
  const net = netOf(box);
  net.busy = true;
  draw();
  try {
    net.status = await call('net_remove', { box, host });
    net.error = '';
  } catch (error) { net.error = error.message; toast(error.message); }
  net.busy = false;
  draw();
}
function netEventRow(ev, allowSet, box, disabled) {
  const kind = ev.event, d = ev.data ?? {}, t = ev.ts ? new Date(ev.ts).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' }) : '';
  const blocked = kind === 'gateway.blocked_host', board = kind === 'gateway.board_request';
  const labelText = blocked ? 'BLOCKED' : board ? (d.method || 'TOOL') : 'MODEL';
  const target = blocked ? (d.host || '') : board ? 'MCP gate' : (d.endpoint || 'model');
  const status = d.status ? `<span class="net-status ${d.status >= 400 ? 'bad' : 'ok'} mono">${esc(d.status)}</span>` : '';
  const latency = d.durationMs != null ? `<span class="mono">${esc(d.durationMs)}ms${d.queueMs ? ` (q ${esc(d.queueMs)}ms)` : ''}</span>` : '';
  const toks = (d.tokensIn || d.tokensOut) ? `<span class="mono">${fmtTokens(d.tokensIn || 0)}↑ ${fmtTokens(d.tokensOut || 0)}↓</span>` : '';
  const canAllow = blocked && d.host && !allowSet.has(d.host);
  return `<div class="net-row ${blocked ? 'is-blocked' : ''}">
    <div class="net-meta"><span class="net-kind ${blocked ? 'blocked' : board ? 'board' : 'model'}">${esc(labelText)}</span><code class="net-target">${esc(target)}</code>${status}<span class="net-time mono">${esc(t)}</span></div>
    <div class="net-sub">${latency}${toks}${d.reason ? `<span>${esc(d.reason)}</span>` : ''}${canAllow ? `<button type="button" class="plain net-allow-btn" data-net-allow="${esc(d.host)}" data-net-box="${esc(box)}" ${disabled ? 'disabled' : ''}>Allow host</button>` : ''}</div>
  </div>`;
}
function networkPane(group) {
  if (!group.box) {
    return `<section class="review" aria-label="Network"><header class="head"><div><h1>Network</h1><p>Only for runs inside an ezbx box</p></div></header>${panes(group)}<div class="empty">${group.here ? 'This run is on your PC, outside any ezbx box, so gateway network logs aren’t captured here.' : 'Set up an ezbx box for this agent to inspect live network activity.'}</div><span></span></section>`;
  }
  const box = group.box, net = netOf(box), st = net.status, running = !!st?.running, allow = st?.allow ?? [], allowSet = new Set(allow);
  const proxy = st?.proxy, mode = st?.networkMode || '';
  const modelTokIn = net.events.reduce((s, e) => s + (Number(e.data?.tokensIn) || 0), 0);
  const modelTokOut = net.events.reduce((s, e) => s + (Number(e.data?.tokensOut) || 0), 0);
  const blockedCount = net.events.filter(e => e.event === 'gateway.blocked_host').length || (st?.recentlyBlocked?.length ?? 0);
  const filtered = net.events.filter(ev => {
    if (net.filter === 'all') return true;
    if (net.filter === 'model') return ev.event === 'gateway.request';
    if (net.filter === 'tools') return ev.event === 'gateway.board_request';
    if (net.filter === 'blocked') return ev.event === 'gateway.blocked_host';
    return true;
  });
  const recentOnly = !net.events.length && (st?.recentlyBlocked ?? []).length && (net.filter === 'all' || net.filter === 'blocked')
    ? st.recentlyBlocked.map(b => netEventRow({ event: 'gateway.blocked_host', ts: b.lastSeen || '', data: { host: b.host, reason: b.reason || 'blocked' } }, allowSet, box, !running || net.busy)).join('')
    : '';
  const modeBtns = NET_MODES.map(m => `<button type="button" class="${m === mode ? 'active' : ''}" data-net-mode="${m}" data-net-box="${esc(box)}" ${!running || net.busy ? 'disabled' : ''} title="Switch ${esc(box)} box to ${m} mode">${m}</button>`).join('');
  const filters = [['all', 'All'], ['model', 'Model'], ['tools', 'Tools'], ['blocked', 'Blocked']].map(([k, label]) =>
    `<button type="button" class="${net.filter === k ? 'active' : ''}" data-net-filter="${k}" data-net-box="${esc(box)}">${label}</button>`).join('');
  const allowChips = allow.map(h => `<span class="chip net-chip"><code title="${esc(h)}">${esc(h)}</code><button type="button" data-net-remove="${esc(h)}" data-net-box="${esc(box)}" aria-label="Remove ${esc(h)}" ${net.busy ? 'disabled' : ''}>${icon('no')}</button></span>`).join('');
  return `<section class="review" aria-label="Network">
    <header class="head">
      <div><h1>Network</h1><p>${esc(box)} box · ${running ? '<span class="net-live"><i class="dot"></i>running</span>' : esc(st?.state || 'checking…')}${st?.boardRoute?.state ? ` · tools: ${esc(st.boardRoute.state)}` : ''}</p></div>
      <button type="button" class="plain" data-net-refresh="${esc(box)}" ${net.busy ? 'disabled' : ''}>Refresh</button>
    </header>
    ${panes(group)}
    <div class="net-body" id="files">
      ${net.error ? `<p class="warn">${esc(net.error)}</p>` : ''}
      <div class="net-section">
        <div class="net-modes" role="group" aria-label="Network mode">${modeBtns}</div>
        ${!running ? '<p class="net-hint">Start a run to switch network modes live. Host allowlist changes take effect on the next start.</p>' : mode === 'airgap' ? '<p class="net-hint">Airgap blocks model requests, tool routes, and outbound traffic.</p>' : ''}
      </div>
      <div class="net-stats">
        <div><small>Allowed</small><b class="mono">${proxy?.allowed ?? net.events.filter(e => e.event !== 'gateway.blocked_host').length}</b></div>
        <div><small>Blocked</small><b class="mono">${proxy?.blocked ?? blockedCount}</b></div>
        <div><small>Tokens in</small><b class="mono">${fmtTokens(modelTokIn)}</b></div>
        <div><small>Tokens out</small><b class="mono">${fmtTokens(modelTokOut)}</b></div>
      </div>
      <div class="net-section">
        <div class="net-filters">${filters}<button type="button" class="plain net-clear" data-net-clear="${esc(box)}" ${net.events.length ? '' : 'disabled'}>Clear</button></div>
        <div class="net-feed">
          ${filtered.map(ev => netEventRow(ev, allowSet, box, net.busy)).join('') || recentOnly || `<p class="empty">${st && !st.gatewayEvents ? 'Upgrade ezbx for live gateway events (needs gateway-events-jsonl).' : net.watching ? 'Waiting for gateway activity…' : 'No gateway events yet.'}</p>`}
        </div>
      </div>
      <div class="net-section">
        <div class="net-subhead">Allowed hosts <small>${allow.length}</small></div>
        <div class="net-allow-list">${allowChips || '<span class="net-hint">No extra hosts allowed.</span>'}</div>
        <form class="net-add" id="net-add" data-net-box="${esc(box)}">
          <input id="net-host" value="${field('net-host')}" placeholder="registry.npmjs.org" aria-label="Host to allow" autocomplete="off">
          <button class="plain" ${net.busy ? 'disabled' : ''}>Allow</button>
        </form>
      </div>
    </div>
    <span></span>
  </section>`;
}

// Things sent along with a message ------------------------------------------------------
const LIMITS = { images: 5, image: 5e6, text: 200000 };
const attached = () => `<div class="attached">${S.attached.map((each, n) => `<div class="chip">${each.url ? `<img src="${esc(each.url)}" alt="">` : ''}<span>${esc(each.name)}</span><button type="button" data-drop="${n}" aria-label="Remove ${esc(each.name)}">${icon('no')}</button></div>`).join('')}</div>`;
function choose() {
  const input = Object.assign(document.createElement('input'), { type: 'file', multiple: true });
  input.onchange = () => attempt(attach(input.files));
  input.click();
}
async function attach(files) {
  for (const file of files) {
    if (/^image\/(png|jpeg|gif|webp)$/.test(file.type)) {
      if (file.size > LIMITS.image) throw new Error(`${file.name} is over 5 MB.`);
      if (S.attached.filter(each => each.url).length >= LIMITS.images) throw new Error('Add up to 5 images.');
      const url = await new Promise((done, fail) => { const reader = new FileReader(); reader.onload = () => done(reader.result); reader.onerror = fail; reader.readAsDataURL(file); });
      S.attached.push({ name: file.name, url });
    } else {
      if (file.size > LIMITS.text) throw new Error(`${file.name} is too large to send along. Put it in the project instead.`);
      const text = await file.text();
      if (text.includes('\0') || text.includes('\ufffd')) throw new Error(`${file.name} isn’t text or an image that can be sent.`);
      S.attached.push({ name: file.name.replace(/["\n]/g, ''), text });
    }
  }
  draw();
}
function parcel(words) {
  const sent = S.attached.splice(0);
  return { images: sent.filter(each => each.url).map(each => each.url.split(',')[1]), words: words + sent.filter(each => each.text != null).map(each => `${FILE}"${each.name}":\n\`\`\`\n${each.text}\n\`\`\``).join('') };
}
document.addEventListener('paste', event => { if (event.target.matches?.('.compose textarea') && event.clipboardData.files.length) { event.preventDefault(); attempt(attach(event.clipboardData.files)); } });
for (const kind of ['dragover', 'dragleave', 'drop']) document.addEventListener(kind, event => {
  event.preventDefault();
  const box = main.querySelector('.compose'), ok = box && !box.querySelector('textarea').disabled;
  box?.classList.toggle('over', kind === 'dragover' && !!ok);
  if (kind === 'drop' && ok) attempt(attach(event.dataTransfer.files));
});

// Mentioning a file with @ ------------------------------------------------------------------
let offer = null;
const spotOf = area => /(^|\s)@([^\s@]*)$/.exec(area.value.slice(0, area.selectionStart));
function suggest(area) {
  const found = spotOf(area), group = S.view === 'run' ? current() : null, where = group ? group.changes === 'open' ? { workspace: group.workspace } : { project: group.project } : { project: S.project };
  if (!found) return hideMentions();
  loadFiles(where);
  const wanted = found[2].toLowerCase(), score = name => { const low = name.toLowerCase(), base = low.slice(low.lastIndexOf('/') + 1); return base.startsWith(wanted) ? 0 : base.includes(wanted) ? 1 : low.includes(wanted) ? 2 : 3; };
  const names = (S.files[keyFor(where)]?.names ?? []).map(name => [score(name), name]).filter(each => each[0] < 3).sort((a, b) => a[0] - b[0] || a[1].length - b[1].length).slice(0, 8).map(each => each[1]);
  if (!names.length) return hideMentions();
  offer = { area: area.id, names, at: 0 };
  showMentions();
}
function showMentions() {
  const list = $('mentions'), box = $(offer.area).closest('.compose').getBoundingClientRect();
  list.innerHTML = offer.names.map((name, n) => `<button type="button" role="option" data-mention="${n}" aria-selected="${n === offer.at}">${esc(name)}</button>`).join('');
  list.hidden = false;
  Object.assign(list.style, { left: `${box.left}px`, width: `${Math.min(box.width, 560)}px`, ...(box.top > 330 ? { top: '', bottom: `${innerHeight - box.top + 6}px` } : { bottom: '', top: `${box.bottom + 6}px` }) });
}
function hideMentions() { offer = null; $('mentions').hidden = true; }
function mention(n) {
  const area = $(offer.area), found = spotOf(area), end = area.selectionStart, from = end - found[2].length, name = offer.names[n];
  area.value = `${area.value.slice(0, from)}${/\s/.test(name) ? `"${name}"` : name} ${area.value.slice(end)}`;
  S.fields[area.id] = area.value;
  area.focus();
  area.selectionStart = area.selectionEnd = from + name.length + (/\s/.test(name) ? 3 : 1);
  hideMentions();
}
function pickMention(event) {
  const step = { ArrowDown: 1, ArrowUp: -1 }[event.key];
  if (step) { offer.at = (offer.at + step + offer.names.length) % offer.names.length; showMentions(); }
  else if (event.key === 'Enter' || event.key === 'Tab') mention(offer.at);
  else if (event.key === 'Escape') hideMentions();
  else return false;
  event.preventDefault();
  return true;
}

// Flash the taskbar and show a notification when something needs you and the window isn't in front.
function nudge(title, body = '', about = '') {
  if (document.hasFocus()) return;
  window.__TAURI__.window.getCurrentWindow().requestUserAttention(2)?.catch?.(() => {});
  if (title && S.notify) invoke('notify', { title, body, about }).catch(() => {});
}
const who = called;

// Drawing: a moment after something changes, also while the window is hidden, keeping what you were typing and where you had scrolled ----
let due = false, composing = false, shown = '';
function draw() { if (!due) { due = true; setTimeout(() => { due = false; composing ? draw() : paint(); }, 16); } }
const drawn = {};
function part(name, html) { if (drawn[name] !== html) { drawn[name] = html; $('p-' + name).innerHTML = html; } }
function paint() {
  if (!S.ready) { main.className = 'main solo'; part('side', ''); part('review', ''); part('mid', `<p class="empty">${esc(S.trouble || 'Starting the engine…')}</p>`); return; }
  const group = S.view === 'run' ? current() : null;
  if (S.view === 'run' && !group) S.view = 'start';
  const spot = `${S.view} ${S.at} ${S.tab}`, same = spot === shown, at = document.activeElement, focus = at?.id && main.contains(at) ? { id: at.id, from: at.selectionStart, to: at.selectionEnd } : at?.dataset?.pick ? { pick: at.dataset.pick } : null;
  const chat = $('chat'), before = chat?.children.length ?? 0, asking = !!main.querySelector('.ask'), bottom = !chat || chat.scrollHeight - chat.scrollTop - chat.clientHeight < 60, tops = ['chat', 'files', 'talks'].map(id => [id, $(id)?.scrollTop ?? 0]), list = main.querySelector('.list')?.scrollTop ?? 0, page = main.querySelector('.page, .start')?.scrollTop ?? 0;
  main.className = `main ${group ? '' : 'solo'} ${group && S.tab !== 'chat' ? 'changes' : ''} ${S.open ? 'open' : ''}`;
  part('side', side());
  part('mid', group ? conversation(group) : `<div class="mid single">${{ start, usage, boxes, looks, lounge, archive, workforce: workforceView }[S.view]()}</div>`);
  part('review', group ? changes(group) : '');
  // Only what is new slides in, so nothing moves twice while an agent works.
  if (!same) $('p-mid').firstElementChild?.classList.add('fresh');
  else if (before) for (const each of [...$('chat')?.children ?? []].slice(before)) each.classList.add('fresh');
  if (same && !asking) main.querySelector('.ask')?.classList.add('fresh');
  seat();
  Coffee.paint();
  for (const bar of main.querySelectorAll('[data-width]')) bar.style.width = `${bar.dataset.width}%`;
  main.querySelector('.list').scrollTop = list;
  if (same) for (const [id, top] of tops) if ($(id)) $(id).scrollTop = top;
  if (same) { const el = main.querySelector('.page, .start'); if (el) el.scrollTop = page; }
  if ($('chat') && (!same || bottom)) $('chat').scrollTop = $('chat').scrollHeight;
  if (same && focus && document.activeElement === document.body) {
    const back = focus.id ? $(focus.id) : main.querySelector(`[data-pick="${focus.pick}"]`);
    back?.focus({ preventScroll: true });
    if (focus.from != null && back?.setSelectionRange) back.setSelectionRange(focus.from, focus.to);
  }
  shown = spot;
  menu();
  Crew.show();
  Crew.measure();
  $('pause').innerHTML = S.data.paused ? `${icon('play')}<span>Resume</span>` : `${icon('pause')}<span>Pause all</span>`;
  document.querySelector('.paused')?.remove();
  const working = busy(), text = S.closing && working ? `${working === 1 ? 'An agent is' : `${working} agents are`} still working. Closing stops ${working === 1 ? 'it' : 'them'}.` : S.data.paused ? 'Everything is paused. Running agents were stopped, and nothing new starts.' : '';
  $('app').classList.toggle('held', !!text);
  if (text) main.insertAdjacentHTML('beforebegin', `<div class="paused" role="status">${text}${S.closing && working ? '<button id="leave">Close anyway</button><button id="stay">Keep it open</button>' : '<button id="unpause">Resume</button>'}</div>`);
}
// A link shows where it really goes before it opens, because its words can say anything.
function ask() {
  $('link-dialog')?.remove();
  if (S.link) { document.body.insertAdjacentHTML('beforeend', `<div id="link-dialog" class="leave" role="dialog" aria-label="Open this link?"><p>Open this in your browser?</p><code>${esc(S.link)}</code><div class="row"><button class="go" id="link-open">Open</button><button class="plain" id="link-stop">Cancel</button></div></div>`); $('link-open').focus(); }
}
let fading;
function toast(text) {
  document.querySelector('.toast')?.remove();
  document.body.insertAdjacentHTML('beforeend', `<div class="toast" role="alert">${esc(text)}</div>`);
  clearTimeout(fading);
  fading = setTimeout(() => document.querySelector('.toast')?.remove(), 7000);
}

// Doing things ------------------------------------------------------------------
function go(view, at) {
  if (at && at !== S.at) S.look = null;
  if (view !== 'run') stopNetWatch();
  Object.assign(S, { view, at: at ?? S.at, open: false, tab: 'chat' });
  if (view === 'start' && S.project) loadFiles({ project: S.project });
  S.menu = null;
  measure();
  if (view === 'usage' || view === 'start') call('billing').then(found => { S.billing = found; draw(); }, () => {});
  load();
  draw();
}
let measured = 0;
function measure() {
  if (Date.now() - measured < 60000) return;
  measured = Date.now();
  for (const agent of Object.keys(AGENTS)) if (agent !== 'local') {
    if (!S.checks[agent]) call('check', { agent }).then(found => { S.checks[agent] = found; draw(); }, () => {});
    if (agent === 'claude' && !S.here && S.data.boxes.claude) continue;
    call('usage', { agent }).then(found => {
      S.usage[agent] = found;
      Coffee.update('pc', found?.limits, Date.now(), agent);
    }, () => { S.usage[agent] = null; }).then(draw);
  }
}
async function begin(prompt, agents, project, write, into, images = [], here = false, { group = null, stay = false, queuedTools = null } = {}) {
  let first;
  const settings = queuedTools ?? agents.map(agent => runTools(agent, project, here));
  if (!queuedTools) {
    drafts.delete(project);
    S.editTools = null;
  }
  for (const [index, agent] of agents.entries()) {
    const { model, effort } = chosen(agent, group);
    if (settings[index].trust_agent && !personal.has(agent)) delete settings[index].trust_agent;
    if (settings[index].workforce && (!isWorkforce(project) || !personal.has(agent))) delete settings[index].workforce;
    const { ticket } = await call('start', { agent, prompt, project, write, model: model || null, effort: effort || null, into: into ?? null, images, ...settings[index], no_box: here, light: here && agent === 'codex' && S.light });
    if (ended.has(ticket)) continue;
    const live = S.live[ticket] = { ticket, agent, prompt, project, into, here, write, model, effort, images: images.length, ...settings[index], notices: [], question: null, streaming: '', liveUsage: null };
    first ??= keyOf(live);
  }
  if (!first) return;
  stay ? draw() : go('run', first);
}
const imageMime = b64 => b64.startsWith('iVBOR') ? 'image/png' : b64.startsWith('/9j/') ? 'image/jpeg' : b64.startsWith('R0lGOD') ? 'image/gif' : 'image/webp';
function restoreQueued(said, images) {
  S.fields.more = [said, S.fields.more].filter(Boolean).join('\n');
  for (const data of images) S.attached.push({ name: 'image', url: `data:${imageMime(data)};base64,${data}` });
}
// Your next message, written while the agent worked.
async function next(live, went) {
  const { words: said, images, write } = live.queued, group = groups().find(each => each.key === keyOf(live));
  if (went && !S.data.paused) try { await begin(said, [live.agent], live.project, write, group?.workspace ?? undefined, images, !!live.here, { group, stay: S.at !== keyOf(live), queuedTools: live.queued.settings }); return; } catch (error) { toast(error.message); }
  if (S.at === keyOf(live)) restoreQueued(said, images);
  draw();
}
function answer(allow, rest = false, note = '') {
  const live = current()?.live;
  if (!live?.question) return;
  const request = live.question.id;
  if (allow) Crew.burstLedge('ask');
  live.question = null;
  live.rest ||= rest;
  delete S.fields.instead;
  attempt(call('answer', { ticket: live.ticket, request, allow, note, rest }));
  draw();
}
async function add() {
  const path = await window.__TAURI__.dialog.open({ directory: true, title: 'Choose a Git project folder' });
  if (!path) return;
  const before = S.data.projects;
  await call('add_project', { path });
  await refresh();
  S.project = S.data.projects.find(each => !before.includes(each)) ?? S.project;
  draw();
}
async function addArea() {
  const path = await window.__TAURI__.dialog.open({ directory: true, title: 'Choose a work area folder' });
  if (!path) return;
  const before = new Set(allTargets().map(each => each.path));
  await call('add_workarea', { path });
  await refresh();
  S.project = allTargets().find(each => !before.has(each.path))?.path ?? S.project;
  draw();
}
async function close() {
  if (busy() && !S.closing) { S.closing = true; draw(); return; }
  await window.__TAURI__.window.getCurrentWindow().close();
}
const frame = () => window.__TAURI__.window.getCurrentWindow();
const CLICKS = {
  new: () => go('start'),
  usage: () => go('usage'),
  boxes: () => { attempt(refresh()); findServers(); findSkills(); findTools(); go('boxes'); },
  looks: () => go('looks'),
  archive: () => go('archive'),
  'workforce-nav': () => { go('workforce'); attempt(loadWorkforce()); },
  'wf-refresh': () => attempt(loadWorkforce()),
  'wf-cancel-preview': () => { S.wf.preview = null; draw(); },
  tidy: () => attempt(call('archive_older').then(many => { Crew.burstLedge('new'); toast(`${many} chat${many === 1 ? '' : 's'} archived. They’re under Archive.`); return refresh(); })),
  'sure-yes': () => { const { doing } = S.sure; S.sure = null; sure(); doing(); },
  'sure-no': () => { S.sure = null; sure(); draw(); },
  'delete-all': () => remove(groups().filter(group => group.archived).map(group => group.key)),
  lounge: () => {
    attempt(findLounge());
    attempt(call('lounge_helper').then(found => { S.lounge.helper = found.command; draw(); }));
    go('lounge');
    findPlace();
  },
  'l-look': () => findPlace(),
  hero: () => Crew.poke(),
  menu: () => { S.open = !S.open; draw(); },
  shade: () => { S.open = false; draw(); },
  pause: () => attempt(call(S.data.paused ? 'resume' : 'pause').then(refresh)),
  unpause: () => attempt(call('resume').then(refresh)),
  yes: () => answer(true),
  all: () => answer(true, true),
  deny: () => answer(false),
  add: () => attempt(add()),
  'add-area': () => attempt(addArea()),
  skill: () => attempt(addSkill()),
  stop: () => attempt(call('stop', { ticket: current().live.ticket })),
  discard: () => { const { workspace } = current(); attempt(call('reject', { workspace }).then(refresh)); },
  'more-models': () => { S.menu.more = true; menu(); },
  unqueue: () => { const { live } = current(), { words: said, images } = live.queued; live.queued = null; restoreQueued(said, images); draw(); },
  'link-open': () => { const url = S.link; S.link = null; ask(); invoke('open_link', { url }).catch(toast); },
  'link-stop': () => { S.link = null; ask(); },
  attach: choose,
  back: () => { S.look = null; draw(); },
  connect: () => attempt(openTerminal()),
  hangup: () => attempt(call('terminal_close', { terminal: S.term.id })),
  'hub-look': () => attempt(hub(false)),
  'hub-stop': () => { delete S.pulls[current().workspace]; draw(); },
  small: () => frame().minimize(),
  big: () => frame().toggleMaximize(),
  shut: () => attempt(close()),
  leave: () => attempt(close()),
  stay: () => { S.closing = false; draw(); },
};
document.addEventListener('change', event => {
  const el = event.target;
  if (el?.dataset?.maintTarget) { Installs.setTarget(el.dataset.maintTarget, el.value); return; }
  if (el?.dataset?.maintCat) { Installs.toggleCategory(el.dataset.kind, el.dataset.maintCat, el.checked); return; }
  if (el?.dataset?.maintPrivacy) { attempt(Installs.setPrivacy(el.dataset.maintPrivacy, el.checked)); return; }
});
document.addEventListener('click', event => {
  const at = event.target.closest('button, #shade');
  if (S.menu && !event.target.closest('#picker, [data-model-of]')) { S.menu = null; draw(); }
  if (!at) return;
  const { run, tab, pick, step, kind, forget } = at.dataset;
  if (at.dataset.boost) {
    const agent = at.dataset.boost, group = S.view === 'run' ? current() : null;
    const now = chosen(agent, group), here = options(agent).find(item => item.id === now.model);
    const change = Effort.toggle(agent, here, now);
    if (!change) return;
    choose_(change, {agent, key: group?.key});
    if (document.documentElement.dataset.fx === 'on') {
      const frames = {claude: ['rotate(-150deg) scale(.4)', 'rotate(25deg) scale(1.5)'], codex: ['translateY(7px)', 'translateY(-6px)'], agy: ['rotateY(180deg)', 'rotateY(30deg) scale(1.6)']};
      const motion = [...frames[agent], 'none'];
      setTimeout(() => $(`boost-${agent}`)?.querySelector('b')?.animate(
        {transform: motion, opacity: [.2, 1, 1]}, {duration: 420, direction: 'restore' in change ? 'normal' : 'reverse'}), 35);
    }
    return;
  }
  if (at.dataset.maint) { attempt(Installs.act(kind, at.dataset.maint)); return; }
  const panel = at.closest('.presets');
  if (panel) {
    const project = panel.dataset.project;
    if (at.id === 'customize') { S.editTools = S.editTools === project ? null : project; draw(); }
    else if (at.id === 'save-preset' || at.id === 'delete-preset') attempt(changePreset(project, at.id === 'delete-preset'));
    return;
  }
  if (at.dataset.show) { event.preventDefault(); attempt(call('open_history', { project: at.dataset.project, agent: at.dataset.show })); }
  else if (run) go('run', run);
  else if (tab) { S.tab = tab; if (tab !== 'chat') S.pane = tab; load(); draw(); }
  else if (at.dataset.drop) { S.attached.splice(+at.dataset.drop, 1); draw(); }
  else if (at.dataset.look != null) attempt(look(at.dataset.look));
  else if (at.dataset.mention != null) mention(+at.dataset.mention);
  else if (pick) { S.pick = S.pick.includes(pick) ? S.pick.filter(each => each !== pick) : [...S.pick, pick]; if (!S.pick.length) S.pick = [pick]; S.menu = null; draw(); }
  else if (at.dataset.allowHost) attempt(allowHost(kind, at.dataset.allowHost));
  else if (at.dataset.box) attempt(tend(at.dataset.box, kind));
  else if (step) invoke('open_console', { step, kind }).then(() => toast('Finish in the terminal that opened, then come back here.'), toast);
  else if (at.dataset.put) attempt(call('archive_put', { keys: [at.dataset.put] }).then(() => { Crew.burstLedge('new'); if (S.view === 'run' && S.at === at.dataset.put) go('start'); return refresh(); }));
  else if (at.dataset.back) attempt(call('archive_back', { keys: [at.dataset.back] }).then(refresh));
  else if (at.dataset.delete) remove([at.dataset.delete]);
  else if (at.dataset.tier) go('usage');
  else if (at.dataset.modelOf) { const group = S.view === 'run' ? current() : null; S.menu = S.menu?.agent === at.dataset.modelOf ? null : { agent: at.dataset.modelOf, key: group?.key ?? null }; draw(); setTimeout(() => $('picker').querySelector('[aria-checked=true]')?.focus({ focusVisible: false }), 30); }
  else if (at.dataset.chooseModel != null) choose_({ model: at.dataset.chooseModel });
  else if (at.dataset.chooseEffort != null) choose_({ effort: at.dataset.chooseEffort });
  else if (at.dataset.link) { S.link = at.dataset.link; ask(); }
  else if (at.dataset.copy != null) navigator.clipboard.writeText(at.nextElementSibling.textContent).then(() => { at.textContent = 'Copied'; setTimeout(() => { at.textContent = 'Copy'; }, 1500); }, () => toast('That couldn’t be copied.'));
  else if (at.dataset.copySay != null) { const text = at.closest('.say-wrap')?.querySelector('.say')?.innerText ?? ''; navigator.clipboard.writeText(text).then(() => { at.textContent = 'Copied'; setTimeout(() => { at.textContent = 'Copy'; }, 1500); }, () => toast('That couldn’t be copied.')); }
  else if (at.dataset.netMode) attempt(setNetMode(at.dataset.netBox, at.dataset.netMode));
  else if (at.dataset.netAllow) attempt(allowNetHost(at.dataset.netBox, at.dataset.netAllow));
  else if (at.dataset.netRemove) attempt(removeNetHost(at.dataset.netBox, at.dataset.netRemove));
  else if (at.dataset.netFilter) { netOf(at.dataset.netBox).filter = at.dataset.netFilter; draw(); }
  else if (at.dataset.netRefresh) loadNet(at.dataset.netRefresh);
  else if (at.dataset.netClear) { const net = netOf(at.dataset.netClear); net.events = []; net.seen.clear(); draw(); }
  else if (at.dataset.join) { const { lounge: now } = S; now.pick = now.pick.includes(at.dataset.join) ? now.pick.filter(each => each !== at.dataset.join) : [...now.pick, at.dataset.join]; draw(); }
  else if (at.dataset.talk) attempt(talk(at.dataset.talk, at.dataset.meeting, at.dataset.request));
  else if (at.dataset.pull) invoke('open_pull', { url: at.dataset.pull }).catch(toast);
  else if (at.id === 'discover-tools') attempt(call('personal_tools').then(found => { S.discovered = found; draw(); }));
  else if (at.dataset.reviewTool != null) {
    const item = S.discovered.choices[Number(at.dataset.reviewTool)];
    const taken = S.tools.servers.some(server => server.name === item.name);
    Object.assign(S.fields, { 't-name': taken ? '' : item.name, 't-where': item.where, 't-key': '', 't-variable': '' });
    draw();
    if (taken) toast('That name is in use. Choose another name.');
  }
  else if (at.dataset.untool) attempt(call('remove_tools', { name: at.dataset.untool }).then(found => { S.tools = found; draw(); }));
  else if (at.dataset.wfAct) attempt(runWorkforceAction(at.dataset.wfAct, { agent: at.dataset.wfAgent || null, task: at.dataset.wfTask || null, item: at.dataset.wfItem || null }));
  else if (at.dataset.unskill) attempt(call('remove_skill', { name: at.dataset.unskill }).then(found => { S.skills = found; draw(); }));
  else if (at.dataset.forgetArea) attempt(call('remove_workarea', { path: at.dataset.forgetArea }).then(refresh));
  else if (forget) attempt(call('remove_project', { path: forget }).then(refresh));
  else CLICKS[at.id]?.();
});
document.addEventListener('submit', event => {
  event.preventDefault();
  const group = current(), text = id => (S.fields[id] ?? '').trim(), done = id => { delete S.fields[id]; if ($(id)) $(id).value = ''; };
  if (event.target.id === 'other' && text('instead')) answer(false, false, text('instead'));
  if (event.target.dataset?.boxSave) attempt(saveBox(event.target.dataset.boxSave));
  if (event.target.id === 'net-add') attempt(allowNetHost(event.target.dataset.netBox, text('net-host')));
  if (event.target.id === 'connect-tools') attempt(addTools());
  if (event.target.id === 'wf-home-form') attempt(call('workforce_config', { home: $('wf-home')?.value ?? '' }).then(() => { delete S.fields['wf-home']; toast('Saved Workforce home folder.'); return loadWorkforce(null); }));
  if (event.target.id === 'wf-grant-form') attempt(runWorkforceAction('authorize', { agent: $('wf-g-agent')?.value, allow: $('wf-g-allow')?.value, task: text('wf-g-task'), target: text('wf-g-target'), hours: Number($('wf-g-hours')?.value || 8) }).then(() => { for (const k of ['wf-g-task', 'wf-g-target']) delete S.fields[k]; }));
  if (event.target.id === 'meet') attempt(meet());
  if (event.target.id === 'l-own') attempt(call('lounge_helper', { command: $('l-helper').value }).then(found => { S.lounge.helper = found.command; delete S.fields['l-helper']; toast(found.command ? 'Saved. The agents post from their own accounts where they can.' : 'Turned off. Everything posts from your account.'); return findPlace(); }));
  if (event.target.id === 'hub-send') attempt(hub(true));
  if (event.target.id === 'begin' && text('draft')) { const sent = parcel(text('draft')); done('draft'); attempt(begin(sent.words, S.pick, S.project, S.write, undefined, sent.images, S.here)); }
  if (event.target.id === 'reply' && text('more')) {
    const sent = parcel(text('more')), write = canWrite(group);
    done('more');
    if (group.live) { const { queued } = group.live; group.live.queued = { settings: queued?.settings ?? [runTools(group.agent, group.project, group.here)], words: [queued?.words, sent.words].filter(Boolean).join('\n\n'), images: [...queued?.images ?? [], ...sent.images], write }; draw(); }
    else attempt(begin(sent.words, [group.agent], group.project, write, group.workspace ?? undefined, sent.images, !!group.here, { group }));
  }
  if (event.target.id === 'keep') {
    const { snapshot } = S.reviews[group.workspace], isArea = group.workspaceKind === 'workarea';
    const wf = !isArea && isWorkforce(group.project) && S.data.workforceAvailable !== false;
    const message = isArea ? '' : ($('msg')?.value ?? '');
    attempt(call('accept', { workspace: group.workspace, snapshot, message, workforce: wf }).then(() => { cheer(group.key); Crew.party(); Crew.burstLedge('reply'); Crew.chime('keep'); return refresh(); }, error => { delete S.reviews[group.workspace]; load(); throw error; }));
  }
});
document.addEventListener('input', ({ target }) => {
  if (target.matches('.compose textarea')) suggest(target);
  if (target.id === 'filter') { S.fields.filter = target.value; draw(); return; }
  if (target.id === 'msg') S.fields['msg' + S.at] = target.value;
  else if (target.id && target.type !== 'checkbox' && target.tagName !== 'SELECT') S.fields[target.id] = target.value;
});
document.addEventListener('change', ({ target }) => {
  if (target.dataset.effortFor) {
    const agent = target.dataset.effortFor;
    choose_({effort: target.value}, {agent, key: S.view === 'run' ? current()?.key : null});
    return;
  }
  if (target.dataset.personal) { setPersonal(target.dataset.personal, target.checked); return; }
  if (target.dataset.workforce) { setWorkforce(target.dataset.workforce, target.checked); return; }
  if (target.dataset.boxNet) S.fields[target.id] = target.value;
  const crewChecks = { 'crew-on': 'crew', 'weather-on': 'weather', 'holidays-on': 'holidays', 'fidgets-on': 'fidgets', 'fx-on': 'uiEffects', 'sound-on': 'sound' };
  const crewSelects = { season: 'season', accent: 'accent', 'day-night': 'dayNight', accessories: 'accessories' };
  if (target.id in crewChecks) {
    Crew.save({ [crewChecks[target.id]]: target.checked });
    if (target.id === 'sound-on' && target.checked) Crew.chime('poke');
    draw();
  }
  if (target.id in crewSelects) {
    Crew.save({ [crewSelects[target.id]]: target.value });
    draw();
  }
  if (target.dataset.gear) {
    Crew.save({ perAgent: { ...Crew.look.perAgent, [target.dataset.gear]: target.value } });
    draw();
  }
  if (target.dataset.tools) {
    attempt(call('choose_tools', { project: target.dataset.project, name: target.dataset.tools, on: target.checked })
      .then(found => { S.tools = found; draw(); }, error => { findTools(); throw error; }));
  }
  const panel = target.closest('.presets');
  if (panel) {
    const project = panel.dataset.project;
    if (target.id === 'preset') pickTools(project, target.value);
    const key = target.dataset.ability || target.dataset.provider;
    if (key) {
      const draft = { ...selection(project), name: 'custom' };
      const field = target.dataset.ability ? 'abilities' : 'servers';
      draft[field] = target.checked ? [...draft[field], key] : draft[field].filter(k => k !== key);
      drafts.set(project, draft);
      draw();
    }
  }
  if (target.id === 'where') { S.here = target.value === 'here'; S.pick = S.pick.filter(ready); if (!S.pick.length) S.pick = ['claude']; draw(); }
  if (target.id === 'l-location') { S.lounge.local = target.value === 'local'; findPlace(); }
  if (target.id === 'l-where') { S.lounge.here = target.value === 'here'; draw(); }
  if (target.id === 'l-project') { S.project = target.value; findPlace(); }
  if (target.id === 'wf-project') { S.wf.project = target.value; attempt(loadWorkforce(target.value)); }
  if (target.id === 'timer' || target.id === 'timer-on') {
    const on = target.id === 'timer' || target.checked;
    attempt(timer(on ? Math.round(+($('timer')?.value || 30)) : null));
  }
  if (target.id === 'notify') {
    S.notify = target.checked;
    try { localStorage.setItem('notify', S.notify ? 'on' : 'off'); } catch { /* until the app closes */ }
  }
  if (target.id === 'light') S.light = target.checked;
  if (target.id === 'reply-write') { S.chats[`write ${S.at}`] = target.checked; draw(); }
  if (target.dataset.bill || target.dataset.every) {
    const key = target.dataset.bill ?? target.dataset.every, date = $(`bill-${key}`).value;
    if (target.dataset.bill || date) attempt(call('set_billing', { agent: key, day: date || null, every: $(`every-${key}`).value }).then(found => { S.billing = found; draw(); }));
  }
  if (target.id === 'write') S.write = target.checked;
  if (target.id === 'project') { S.project = target.value; draw(); loadFiles({ project: S.project }); }
});
document.addEventListener('toggle', ({ target }) => { const key = target.dataset?.file ?? target.dataset?.folder; if (key) target.open ? S.shut.delete(key) : S.shut.add(key); }, true);
document.addEventListener('compositionstart', () => { composing = true; });
document.addEventListener('compositionend', () => { composing = false; });
document.addEventListener('keydown', event => {
  if (!$('mentions').hidden && pickMention(event)) return;
  if (event.target.closest?.('.shell')) return;  // the terminal gets its own keys
  if (event.key === 'Enter' && event.target.id === 'preset-name') { event.preventDefault(); $('save-preset').click(); return; }
  if (event.key === 'Enter' && event.target.id === 'hub-title') event.preventDefault();  // only the button sends to GitHub
  if (event.key === 'Enter' && !event.shiftKey && !event.isComposing && event.target.matches?.('.compose textarea')) { event.preventDefault(); event.target.form.requestSubmit(); }
  if (S.menu && event.key === 'Escape') { event.preventDefault(); const { agent } = S.menu; S.menu = null; draw(); setTimeout(() => main.querySelector(`[data-model-of="${agent}"]`)?.focus(), 30); return; }
  if (S.menu && ['ArrowDown', 'ArrowUp', 'ArrowLeft', 'ArrowRight'].includes(event.key) && $('picker').contains(event.target)) { event.preventDefault(); const all = [...$('picker').querySelectorAll('button')], step = ['ArrowDown', 'ArrowRight'].includes(event.key) ? 1 : -1; all[(all.indexOf(event.target) + step + all.length) % all.length].focus(); return; }
  if (event.key === 'Escape' && S.sure) { S.sure = null; sure(); draw(); }
  if (event.key === 'Escape' && S.link) { S.link = null; ask(); }
  if (event.key === 'Escape' && S.open) { S.open = false; draw(); }
  if (event.key.toLowerCase() === 'n' && (event.ctrlKey || event.metaKey)) { event.preventDefault(); go('start'); $('draft')?.focus(); }
});

(async () => {
  Crew.begin(() => frame().isMinimized());
  await listen('engine', event => hear(event.payload));
  await listen('notice', ({ payload }) => { if (payload === 'lounge') CLICKS.lounge(); else if (groups().some(group => group.key === payload)) go('run', payload); });
  await listen('engine-closed', () => { S.ready = false; S.trouble = 'The engine stopped. Close this window and open it again.'; draw(); });
  try {
    await invoke('engine_start');
    await call('hello');
    S.ready = true;
    await refresh();
    await findTools();
    Installs.bind({ call, draw, refresh, fields: S.fields, esc });
    Installs.startup();
    findServers();
    setInterval(() => { if (document.hasFocus() && S.data.boxes.local) findServers(); }, 30000);
    window.addEventListener('focus', () => { if (S.data.boxes.local) findServers(); });
    attempt(findLounge());
    go('start');
  } catch (error) { S.trouble = error.message ?? String(error); draw(); }
})();
}
