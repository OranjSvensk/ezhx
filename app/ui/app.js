// Copyright (c) 2026 Ryan Ven
// SPDX-License-Identifier: Apache-2.0
{
const { invoke } = window.__TAURI__.core, { listen } = window.__TAURI__.event;
const $ = id => document.getElementById(id), main = $('main');
const ICONS = { plus: '<path d="M12 5v14M5 12h14"/>', read: '<path d="M4 5h7a2 2 0 012 2v12a2 2 0 00-2-2H4zM20 5h-5a2 2 0 00-2 2"/>', edit: '<path d="M4 20l4-1L19 8l-3-3L5 16z"/>', cmd: '<path d="M5 7l5 5-5 5M12 17h7"/>', no: '<path d="M6 6l12 12M18 6L6 18"/>', box: '<path d="M12 3l8 4.5v9L12 21l-8-4.5v-9zM4 7.5l8 4.5 8-4.5M12 12v9"/>', pause: '<path d="M8 5v14M16 5v14"/>', play: '<path d="M7 5l12 7-12 7z"/>', info: '<circle cx="12" cy="12" r="9"/><path d="M12 11v5M12 8v.01"/>', find: '<circle cx="11" cy="11" r="6"/><path d="M16 16l4 4"/>' };
const icon = name => `<svg viewBox="0 0 24 24" aria-hidden="true">${ICONS[name]}</svg>`;
// Characters that could hide or reorder text are made visible, so what you approve is what it says.
const HIDDEN = /[\u0000-\u0008\u000b-\u001f\u007f-\u009f\u200e\u200f\u2028-\u202e\u2066-\u2069]/g;
const esc = text => String(text ?? '').replace(/\r\n/g, '\n').replace(HIDDEN, '\ufffd').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const AGENTS = { claude: { name: 'Claude', letter: 'C' }, codex: { name: 'Codex', letter: 'X' }, agy: { name: 'Antigravity', letter: 'A' }, local: { name: 'Local model', letter: 'L' } };
const LABELS = { ask: ['Needs your answer', 1], work: ['Working', 0], review: ['Ready to review', 1], blocked: ['Blocked: check the changes', 1], read: ['Answered', 0], kept: ['Kept', 0], gone: ['Discarded', 0], same: ['No changes', 0], failed: ['Didn’t finish', 0], stopped: ['Stopped', 0] };
const S = { ready: false, trouble: '', view: 'start', at: null, tab: 'chat', open: false, pick: ['claude'], write: true, project: null, model: '', closing: false,
  data: { paused: false, projects: [], runs: [], boxes: {} }, live: {}, logs: {}, reviews: {}, usage: {}, checks: {}, fields: {}, shut: new Set() };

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
  const live = S.live[found.ticket];
  if (!live) return;
  if (found.event === 'notice') live.notices.push(found.text);
  if (found.event === 'began') {
    const key = keyOf(live);
    Object.assign(live, { run: found.run, workspace: found.workspace });
    S.logs[found.run] = [];
    delete S.reviews[found.workspace];
    if (S.at === key) S.at = found.workspace;
    attempt(refresh());
  }
  if (found.event === 'run') {
    (S.logs[live.run] ??= []).push({ kind: found.kind, data: found.data });
    if (found.kind === 'approval_needed') live.question = found.data;
    if (found.kind === 'approval_answered' || found.kind === 'ended') live.question = null;
  }
  if (found.event === 'finished') {
    if (found.error) toast(found.error);
    if (!live.run && S.at === keyOf(live)) { S.fields.draft = live.prompt; go('start'); }  // it never began, so the words come back
    delete S.live[found.ticket];
    delete S.reviews[live.workspace];
    attempt(refresh());
  }
  draw();
}

async function refresh() {
  S.data = await call('state');
  for (const run of S.data.runs) {
    if (!run.ticket || S.live[run.ticket]) continue;
    // The page was reloaded while this was running.
    const live = S.live[run.ticket] = { ticket: run.ticket, agent: run.provider, prompt: run.prompt, project: run.project, run: run.id, workspace: run.workspace, notices: [], question: null };
    S.logs[run.id] = await call('events', { run: run.id });
    const last = S.logs[run.id].findLast(event => event.kind.startsWith('approval_'));
    if (last?.kind === 'approval_needed') live.question = last.data;
  }
  if (!S.data.projects.includes(S.project)) S.project = S.data.projects[0] ?? null;
  load();
  draw();
}

// Fetch what the open conversation needs.
function load() {
  const group = S.view === 'run' && current();
  if (!group) return;
  for (const run of group.runs) if (!S.logs[run.id]) {
    S.logs[run.id] = [];
    attempt(call('events', { run: run.id }).then(events => { S.logs[run.id] = events; draw(); }));
  }
  if (group.changes === 'open' && !group.live && !S.reviews[group.workspace]) {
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
    if (!found.has(key)) found.set(key, { key, runs: [], workspace: run.workspace, changes: run.changes, branch: run.branch, agent: run.provider, project: run.project, box: run.box, started: run.started, live: null });
    found.get(key).runs.unshift(run);
  }
  for (const live of Object.values(S.live)) {
    const key = keyOf(live);
    if (!found.has(key)) found.set(key, { key, runs: [], workspace: null, changes: null, agent: live.agent, project: live.project, started: new Date().toISOString(), box: live.agent });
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
const mark = agent => `<span class="mark ${agent in AGENTS ? agent : 'local'}" aria-hidden="true">${AGENTS[agent]?.letter ?? '?'}</span>`;
function when(stamp) {
  const then = new Date(stamp), minutes = Math.round((Date.now() - then) / 60000);
  if (minutes < 1) return 'now';
  if (minutes < 60) return `${minutes} min`;
  return then.toDateString() === new Date().toDateString() ? then.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' }) : then.toLocaleDateString([], { month: 'short', day: 'numeric' });
}

// Pieces -----------------------------------------------------------------------
const rows = list => `<pre class="diff" tabindex="0">${list.map(([kind, number, text]) => `<div class="${kind === '+' ? 'a' : kind === '-' ? 'd' : ''}"><span>${number}</span><span>${kind}</span><span>${esc(text)}</span></div>`).join('')}</pre>`;
const count = (list, kind) => list.filter(row => row[0] === kind).length;
const sums = list => `<span class="plus mono">+${count(list, '+')}</span>${count(list, '-') ? `<span class="minus mono">−${count(list, '-')}</span>` : ''}`;
// Plain text with a little formatting: code blocks, code and bold. Everything is escaped first.
const words = text => `<div class="say">${esc(text).split(/^```.*$/m).map((part, n) => n % 2 ? `<pre tabindex="0">${part.replace(/^\n|\n$/g, '')}</pre>` : part.trim().replace(/`([^`\n]+)`/g, '<code>$1</code>').replace(/\*\*([^*\n]+)\*\*/g, '<b>$1</b>')).join('')}</div>`;
const field = id => esc(S.fields[id] ?? '');

function side() {
  const all = groups();
  const row = group => {
    const [text, needs] = LABELS[group.status], live = needs || group.status === 'work';
    return `<button class="run ${group.status === 'work' ? 'live' : ''}" data-run="${esc(group.key)}" aria-current="${S.view === 'run' && S.at === group.key}">${mark(group.agent)}<span><b>${esc(group.title)}</b><small class="${needs ? 'need' : ''}">${live ? '<i class="dot"></i>' : ''}${text}${live ? '' : ` · ${when(group.started)}`}</small></span></button>`;
  };
  const first = all.filter(group => LABELS[group.status][1]), rest = all.filter(group => !LABELS[group.status][1]);
  return `<nav class="side" aria-label="Runs"><button class="new" id="new">${icon('plus')}New run<kbd>Ctrl N</kbd></button><div class="list">${first.length ? `<h3>Waiting for you</h3>${first.map(row).join('')}` : ''}${[...new Set(rest.map(group => group.project))].map(project => `<h3>${esc(folder(project))}</h3>${rest.filter(group => group.project === project).map(row).join('')}`).join('')}${all.length ? '' : '<p class="empty">Your runs will appear here.</p>'}</div>
  <div class="foot"><button id="boxes">${icon('box')}Boxes and projects</button></div></nav><div class="shade" id="shade"></div>`;
}

const DOING = { Read: ['read', 'Reading', 'Read'], Grep: ['find', 'Searching for', 'Searched for'], Glob: ['find', 'Looking for', 'Looked for'], Search: ['find', 'Searching', 'Searched'], Edit: ['edit', 'Editing', 'Edited'], Write: ['edit', 'Writing', 'Wrote'], Delete: ['no', 'Deleting', 'Deleted'], Move: ['edit', 'Moving', 'Moved'], Bash: ['cmd', 'Running', 'Ran'], Command: ['cmd', 'Running', 'Ran'] };
const subject = data => data.input?.command ?? ([data.input?.pattern, data.path].filter(Boolean).join(' in ') || data.input?.what || '');
function log(run) {
  const out = [], steps = new Map(), questions = new Map();
  for (const { kind, data } of S.logs[run] ?? []) {
    if (kind === 'prompt') out.push(`<div class="me">${esc(data.text)}</div>`);
    if (kind === 'text') out.push(words(data.text));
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
    if (kind === 'ended' && (data.status !== 'done' || data.detail)) out.push(`<p class="note">${esc({ done: 'Finished.', failed: 'It didn’t finish.', stopped: 'Stopped.', interrupted: 'The harness closed before this ended.' }[data.status])} ${esc(data.detail === 'Stopped.' ? '' : data.detail)}</p>`);
  }
  return out.join('');
}
function question(data) {
  const parts = Diff.proposed(data.tool, data.input), command = data.input.command;
  return `<section class="ask" aria-label="Approval needed"><header>${icon(command ? 'cmd' : 'edit')}${command ? 'Run this command?' : parts ? 'Make this edit?' : `Allow this? ${esc(data.tool)}`} <code>${command ? '' : esc(data.path)}</code></header>
  ${command ? `<pre class="diff" tabindex="0">${esc(command).split('\n').map((line, n) => `<div><span></span><span>${n ? '' : '$'}</span><span>${line}</span></div>`).join('')}</pre>${data.input.reason ? `<p class="pad">${esc(data.input.reason)}</p>` : ''}`
    : parts ? parts.map(part => (parts.length > 1 ? `<p class="pad mono">${esc(part.name)}</p>` : '') + rows(part.rows)).join('') : `<pre class="diff pad" tabindex="0">${esc(JSON.stringify(data.input, null, 2))}</pre>`}
  ${data.input.replace_all ? '<p class="pad">Everywhere it appears in the file.</p>' : ''}
  <footer><button class="go" id="yes">Allow</button><button class="plain" id="all">Allow all in this run</button><button class="plain" id="deny">Don’t allow</button><form id="other"><input id="instead" value="${field('instead')}" aria-label="Tell it what to do instead" placeholder="Or say what to do instead"><button class="plain">Send</button></form></footer></section>`;
}
const tabs = group => `<div class="tabs" role="tablist"><button role="tab" data-tab="chat" aria-selected="${S.tab === 'chat'}">Conversation</button><button role="tab" data-tab="changes" aria-selected="${S.tab === 'changes'}">Changes${touched(group).length ? ` (${touched(group).length})` : ''}</button></div>`;
const touched = group => S.reviews[group.workspace]?.files ?? [...new Set(group.runs.flatMap(run => S.logs[run.id] ?? []).filter(event => event.kind === 'file_changed').map(event => event.data.path))];

function conversation(group) {
  const { live } = group, open = group.changes === 'open', off = live || S.data.paused;
  const early = live && !live.run ? `<div class="me">${esc(live.prompt)}</div>` : '';
  return `<section class="mid"><header class="head">${mark(group.agent)}<div><h1>${esc(group.title)}</h1><p>${esc(AGENTS[group.agent]?.name)}${group.box ? ' in its box' : ', without a box'} · ${esc(folder(group.project))}</p></div>${live ? '<button class="bad" id="stop">Stop</button>' : ''}</header>${tabs(group)}
  <div class="chat" id="chat">${group.runs.map(run => log(run.id)).join('')}${early}${(live?.notices ?? []).map(text => `<p class="step">${icon('info')}${esc(text)}</p>`).join('')}${live?.question ? question(live.question) : live ? `<p class="step live" role="status"><i class="dot"></i>${live.run ? 'Working' : 'Getting ready'}</p>` : ''}</div>
  <div class="box"><form class="compose" id="reply"><textarea id="more" rows="1" aria-label="Message" placeholder="${live ? 'You can write once it has finished' : open ? 'Send it back with a note' : 'Start a new run in this project'}" ${off ? 'disabled' : ''}>${field('more')}</textarea><div class="tools"><span class="step">${icon('box')}${{ local: 'No internet' }[group.box] ?? (group.box ? 'Only its own sites' : 'File tools only')}</span><button class="go" ${off ? 'disabled' : ''}>Send</button></div></form></div></section>`;
}

function changes(group) {
  const open = group.changes === 'open' && !group.live, found = open ? S.reviews[group.workspace] : null, files = touched(group), all = found?.parts?.flatMap(part => part.rows) ?? [];
  const empty = { kept: `Kept on <code>${esc(group.branch)}</code>. Nothing was merged or pushed.`, gone: 'Discarded. Your project is as it was.', read: 'This run only read files.', same: 'Nothing was changed.', failed: 'There is nothing to keep.', stopped: 'There is nothing to keep.' }[group.status];
  const body = found?.error ? `<p class="warn">${esc(found.error)}</p>`
    : found?.parts ? `${found.problems.map(problem => `<p class="warn">${esc(problem)}</p>`).join('')}${found.problems.length ? '<p class="pad">Send it back to have this fixed before you can keep the changes.</p>' : ''}${found.ignored.length ? `<p class="pad step">${icon('info')}Left out by .gitignore: ${esc(found.ignored.slice(0, 8).join(', '))}</p>` : ''}
      ${found.parts.map(part => `<details class="file" data-file="${esc(part.name)}" ${S.shut.has(part.name) ? '' : 'open'}><summary><code>${esc(part.name)}</code>${sums(part.rows)}</summary>${part.note ? `<p class="pad">${esc(part.note)}</p>` : ''}${part.rows.length ? rows(part.rows) : ''}</details>`).join('') || '<p class="empty">Nothing was changed.</p>'}`
    : open ? '<p class="empty">Reading the changes…</p>'
    : group.live ? files.length ? `${files.map(file => `<p class="pad mono">${esc(file)}</p>`).join('')}<p class="empty">You can read and keep these once it has finished.</p>` : '<p class="empty">Changes appear here as they are made.</p>'
    : `<p class="empty">${empty}</p>`;
  return `<section class="review" aria-label="Changes"><header class="head"><div><h1>Changes</h1><p>${files.length && (open || group.live) ? `${files.length} file${files.length > 1 ? 's' : ''}, in a separate copy` : 'Your project is untouched'}</p></div>${all.length ? sums(all) : ''}</header>${tabs(group)}<div class="files" id="files">${body}</div>
  ${open ? `<form class="keep" id="keep"><label>What changed<input id="msg" value="${esc(S.fields['msg' + group.key] ?? group.title.slice(0, 72))}"></label><div class="row"><button class="go" ${!found?.snapshot || found.problems.length || !found.files.length ? 'disabled' : ''}>Keep on a new branch</button><button type="button" class="bad" id="discard">Discard</button></div></form>` : '<span></span>'}</section>`;
}

const ready = agent => agent === 'claude' || S.data.boxes[agent];
function start() {
  const agent = S.pick[0], models = S.pick.length === 1 && S.checks[agent]?.models?.filter(model => model !== 'default');
  return `<section class="start"><div><h1>What should be done?</h1>
  ${S.data.projects.length ? `<form class="compose" id="begin"><textarea id="draft" rows="3" aria-label="What should be done" placeholder="Describe a change, or ask a question about the project">${field('draft')}</textarea><div class="tools"><select id="project" aria-label="Project">${S.data.projects.map(path => `<option value="${esc(path)}" ${path === S.project ? 'selected' : ''}>${esc(folder(path))}</option>`).join('')}</select>${models?.length ? `<select id="model" aria-label="Model"><option value="">Default model</option>${models.map(model => `<option ${model === S.model ? 'selected' : ''}>${esc(model)}</option>`).join('')}</select>` : ''}<label class="switch"><input type="checkbox" id="write" ${S.write ? 'checked' : ''}>Can make changes</label><button class="go" ${S.data.paused ? 'disabled' : ''}>${S.pick.length > 1 ? `Start ${S.pick.length} runs` : 'Start'}</button></div></form>`
    : '<p>Add a project to begin. It has to be a folder that uses Git. Agents only ever work on a copy of it.</p><div class="row"><button class="go" id="add">Add a project</button></div>'}
  <div class="who" role="group" aria-label="Agents">${Object.entries(AGENTS).map(([key, each]) => {
    const all = S.usage[key]?.limits ?? [], week = all.find(limit => /week/i.test(limit.label)) ?? all[0];
    return `<button type="button" data-pick="${key}" aria-pressed="${S.pick.includes(key)}" ${ready(key) ? '' : 'disabled'}>${mark(key)}<b>${each.name}</b><small>${!ready(key) ? 'Set up its box first' : key === 'local' ? 'Free, on this PC' : week ? `${100 - Math.round(week.used)}% ${/week/i.test(week.label) ? 'of the week ' : ''}left` : ' '}</small></button>`;
  }).join('')}</div><p class="note">Pick more than one to give them the same job and compare. Each works on its own copy of the project.</p></div></section>`;
}

function usage() {
  const line = limit => {
    const reset = limit.resets ? new Date(limit.resets).toLocaleString([], { weekday: 'short', hour: 'numeric', minute: '2-digit' }) : null;
    return `<div class="meter"><span>${esc(limit.label.replace('Gemini, ', '').replace('other models, ', 'Others, '))}</span><div><i class="${limit.used > 85 ? 'hot' : ''}" data-width="${Math.min(100, Math.max(0, Number(limit.used) || 0))}"></i></div><span>${Math.round(limit.used)}% used${reset ? `, resets ${esc(reset)}` : ''}</span></div>`;
  };
  return `<section class="page"><div><h1>Plan usage</h1>${Object.entries(AGENTS).map(([key, each]) => {
    const found = S.usage[key];
    return `<div class="plan"><h2>${mark(key)}${each.name}<small>${esc(S.checks[key]?.plan ?? (key === 'local' ? 'On this PC, no internet' : ''))}</small></h2>${key === 'local' ? '<p class="step">No limits.</p>' : found?.limits?.length ? found.limits.map(line).join('') : `<p class="step">${found === undefined ? 'Checking…' : 'Usage isn’t available right now.'}</p>`}${found?.extra ? `<p class="step">${icon('info')}Paid extra usage is on in your account. Nothing starts once a limit is full.</p>` : ''}</div>`;
  }).join('')}</div></section>`;
}

function boxes() {
  return `<section class="page"><div><h1>Boxes and projects</h1><p>An agent in a box sees its own sign-in and its copy of the project, but none of your other files, keys or logs.</p>${Object.entries(AGENTS).map(([key, each]) => {
    const set = S.data.boxes[key];
    return `<div class="plan"><h2>${mark(key)}${each.name}<small>${set ? 'Box is set up' : key === 'claude' ? 'No box yet, so it gets file tools only' : 'No box yet, so it can’t run'}</small></h2><div class="row wrap">${key === 'local' ? `<label class="wrap row">Model server <input id="server" value="${esc(S.fields.server ?? 'http://127.0.0.1:8080')}" size="24"></label>` : ''}<button class="plain end" data-step="box" data-kind="${key}">${set ? 'Set up again' : 'Set up box'}</button>${key !== 'local' && set ? `<button class="plain" data-step="sign-in" data-kind="${key}">Sign in</button>` : ''}</div></div>`;
  }).join('')}<div class="plan projects"><h2>Projects</h2>${S.data.projects.map(path => `<div class="row wrap"><code>${esc(path)}</code><button class="plain" data-forget="${esc(path)}">Take off the list</button></div>`).join('')}<div class="row"><button class="go" id="add">Add a project</button></div></div></div></section>`;
}

// Drawing: a moment after something changes, also while the window is hidden, keeping what you were typing and where you had scrolled ----
let due = false, composing = false, shown = '';
function draw() { if (!due) { due = true; setTimeout(() => { due = false; composing ? draw() : paint(); }, 16); } }
function paint() {
  if (!S.ready) { main.className = 'main solo'; main.innerHTML = `<p class="empty">${esc(S.trouble || 'Starting the engine…')}</p>`; return; }
  const group = S.view === 'run' ? current() : null;
  if (S.view === 'run' && !group) S.view = 'start';
  const place = `${S.view} ${S.at} ${S.tab}`, same = place === shown, at = document.activeElement, focus = at?.id && main.contains(at) ? { id: at.id, from: at.selectionStart, to: at.selectionEnd } : at?.dataset?.pick ? { pick: at.dataset.pick } : null;
  const chat = $('chat'), bottom = !chat || chat.scrollHeight - chat.scrollTop - chat.clientHeight < 60, tops = ['chat', 'files'].map(id => [id, $(id)?.scrollTop ?? 0]), list = main.querySelector('.list')?.scrollTop ?? 0;
  main.className = `main ${group ? '' : 'solo'} ${group && S.tab === 'changes' ? 'changes' : ''} ${S.open ? 'open' : ''}`;
  main.innerHTML = side() + (group ? conversation(group) + changes(group) : `<div class="mid single">${{ start, usage, boxes }[S.view]()}</div>`);
  for (const bar of main.querySelectorAll('[data-width]')) bar.style.width = `${bar.dataset.width}%`;
  main.querySelector('.list').scrollTop = list;
  if (same) for (const [id, top] of tops) if ($(id)) $(id).scrollTop = top;
  if ($('chat') && (!same || bottom)) $('chat').scrollTop = $('chat').scrollHeight;
  if (same && focus) {
    const back = focus.id ? $(focus.id) : main.querySelector(`[data-pick="${focus.pick}"]`);
    back?.focus({ preventScroll: true });
    if (focus.from != null && back?.setSelectionRange) back.setSelectionRange(focus.from, focus.to);
  }
  shown = place;
  $('pause').innerHTML = S.data.paused ? `${icon('play')}<span>Resume</span>` : `${icon('pause')}<span>Pause all</span>`;
  document.querySelector('.paused')?.remove();
  const working = Object.keys(S.live).length, text = S.closing && working ? `${working === 1 ? 'An agent is' : `${working} agents are`} still working. Closing stops ${working === 1 ? 'it' : 'them'}.` : S.data.paused ? 'Everything is paused. Running agents were stopped, and nothing new starts.' : '';
  $('app').classList.toggle('held', !!text);
  if (text) main.insertAdjacentHTML('beforebegin', `<div class="paused" role="status">${text}${S.closing && working ? '<button id="leave">Close anyway</button><button id="stay">Keep it open</button>' : '<button id="unpause">Resume</button>'}</div>`);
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
  Object.assign(S, { view, at: at ?? S.at, open: false, tab: 'chat' });
  if (view === 'usage' || view === 'start') measure();
  load();
  draw();
}
let measured = 0;
function measure() {
  if (Date.now() - measured < 60000) return;
  measured = Date.now();
  for (const agent of Object.keys(AGENTS)) if (agent !== 'local') {
    call('usage', { agent }).then(found => { S.usage[agent] = found; }, () => { S.usage[agent] = null; }).then(draw);
    if (!S.checks[agent]) call('check', { agent }).then(found => { S.checks[agent] = found; draw(); }, () => {});
  }
}
async function begin(prompt, agents, project, write, model, into) {
  let first;
  for (const agent of agents) {
    const { ticket } = await call('start', { agent, prompt, project, write, model: model || null, into: into ?? null });
    const live = S.live[ticket] = { ticket, agent, prompt, project, into, notices: [], question: null };
    first ??= keyOf(live);
  }
  go('run', first);
}
function answer(allow, rest = false, note = '') {
  const live = current()?.live;
  if (!live?.question) return;
  const request = live.question.id;
  live.question = null;
  delete S.fields.instead;
  attempt(call('answer', { ticket: live.ticket, request, allow, note, rest }));
  draw();
}
async function add() {
  const path = await window.__TAURI__.dialog.open({ directory: true, title: 'Choose a project folder' });
  if (!path) return;
  const before = S.data.projects;
  S.data.projects = await call('add_project', { path });
  S.project = S.data.projects.find(each => !before.includes(each)) ?? S.project;
  draw();
}
async function close() {
  if (Object.keys(S.live).length && !S.closing) { S.closing = true; draw(); return; }
  await window.__TAURI__.window.getCurrentWindow().close();
}
const frame = () => window.__TAURI__.window.getCurrentWindow();
const CLICKS = {
  new: () => go('start'), usage: () => go('usage'), boxes: () => { attempt(refresh()); go('boxes'); }, menu: () => { S.open = !S.open; draw(); }, shade: () => { S.open = false; draw(); },
  pause: () => attempt(call(S.data.paused ? 'resume' : 'pause').then(refresh)), unpause: () => attempt(call('resume').then(refresh)),
  yes: () => answer(true), all: () => answer(true, true), deny: () => answer(false), add: () => attempt(add()),
  stop: () => attempt(call('stop', { ticket: current().live.ticket })),
  discard: () => { const { workspace } = current(); attempt(call('reject', { workspace }).then(refresh)); },
  small: () => frame().minimize(), big: () => frame().toggleMaximize(), shut: () => attempt(close()), leave: () => attempt(close()), stay: () => { S.closing = false; draw(); },
};
document.addEventListener('click', event => {
  const at = event.target.closest('button, #shade');
  if (!at) return;
  const { run, tab, pick, step, kind, forget } = at.dataset;
  if (run) go('run', run);
  else if (tab) { S.tab = tab; draw(); }
  else if (pick) { S.pick = S.pick.includes(pick) ? S.pick.filter(each => each !== pick) : [...S.pick, pick]; if (!S.pick.length) S.pick = [pick]; S.model = ''; draw(); }
  else if (step) invoke('open_console', { step, kind, url: kind === 'local' ? $('server').value.trim() : null }).then(() => toast('Finish in the terminal that opened, then come back here.'), toast);
  else if (forget) attempt(call('remove_project', { path: forget }).then(refresh));
  else CLICKS[at.id]?.();
});
document.addEventListener('submit', event => {
  event.preventDefault();
  const group = current(), text = id => (S.fields[id] ?? '').trim(), done = id => { delete S.fields[id]; if ($(id)) $(id).value = ''; };
  if (event.target.id === 'other' && text('instead')) answer(false, false, text('instead'));
  if (event.target.id === 'begin' && text('draft')) { const words = text('draft'); done('draft'); attempt(begin(words, S.pick, S.project, S.write, S.pick.length === 1 ? S.model : '')); }
  if (event.target.id === 'reply' && text('more')) {
    const words = text('more'), open = group.changes === 'open';
    done('more');
    attempt(begin(words, [group.agent], group.project, open || group.runs.at(-1).mode === 'write', '', open ? group.workspace : undefined));
  }
  if (event.target.id === 'keep') {
    const { snapshot } = S.reviews[group.workspace];
    attempt(call('accept', { workspace: group.workspace, snapshot, message: $('msg').value }).then(refresh, error => { delete S.reviews[group.workspace]; load(); throw error; }));
  }
});
document.addEventListener('input', ({ target }) => { if (target.id === 'msg') S.fields['msg' + S.at] = target.value; else if (target.id && target.type !== 'checkbox' && target.tagName !== 'SELECT') S.fields[target.id] = target.value; });
document.addEventListener('change', ({ target }) => { if (target.id === 'write') S.write = target.checked; if (target.id === 'project') S.project = target.value; if (target.id === 'model') S.model = target.value; });
document.addEventListener('toggle', ({ target }) => { if (target.dataset?.file) target.open ? S.shut.delete(target.dataset.file) : S.shut.add(target.dataset.file); }, true);
document.addEventListener('compositionstart', () => { composing = true; });
document.addEventListener('compositionend', () => { composing = false; });
document.addEventListener('keydown', event => {
  if (event.key === 'Enter' && !event.shiftKey && !event.isComposing && event.target.tagName === 'TEXTAREA') { event.preventDefault(); event.target.form.requestSubmit(); }
  if (event.key === 'Escape' && S.open) { S.open = false; draw(); }
  if (event.key.toLowerCase() === 'n' && (event.ctrlKey || event.metaKey)) { event.preventDefault(); go('start'); $('draft')?.focus(); }
});

(async () => {
  await listen('engine', event => hear(event.payload));
  await listen('engine-closed', () => { S.ready = false; S.trouble = 'The engine stopped. Close this window and open it again.'; draw(); });
  try {
    await invoke('engine_start');
    await call('hello');
    S.ready = true;
    await refresh();
    go('start');
  } catch (error) { S.trouble = error.message ?? String(error); draw(); }
})();
}
