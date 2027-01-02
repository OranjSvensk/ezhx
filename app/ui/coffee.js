// Copyright (c) 2026 Ryan Ven. SPDX-License-Identifier: Apache-2.0
const Coffee = (() => {
  const pots = new Map();
  function reading(row, now = Date.now()) {
    if (!row || typeof row.used !== 'number' || !(row.used >= 0 && row.used <= 100)) return null;
    const date = new Date(row.resets ?? NaN);
    const reset = Number.isFinite(+date) ? +date : null;
    return { left: 100 - row.used, reset, at: now };
  }
  function refill(old, next) {
    return !!(old && next && old.reset && next.reset && next.at >= old.reset &&
      next.reset > old.reset && next.left > old.left);
  }
  function describe(row, countdown, now = Date.now()) {
    if (!row) return ['Unknown', 'No reading yet'];
    if (row.reset && now >= row.reset) return ['Awaiting refill', 'Next usage check'];
    const mins = Math.ceil((row.reset - now) / 60000);
    const when = countdown ? 'In ' + (mins >= 60 ? Math.floor(mins / 60) + 'h ' : '') + mins % 60 + 'm'
      : 'Resets ' + new Date(row.reset).toLocaleTimeString([], {hour:'numeric', minute:'2-digit'});
    const amount = row.left > 0 && row.left < 1 ? '<1' : Math.floor(row.left);
    return [amount + '% left', row.reset ? when : 'Reset unknown'];
  }
  function keyOf(source, agent = 'claude', pool = '') {
    const raw = String(source || 'pc');
    if (raw.includes(':')) return raw;
    if (agent === 'claude' && !pool) return raw;
    return pool ? `${agent}:${raw}:${pool}` : `${agent}:${raw}`;
  }
  const poolFor = model => (!model || String(model).startsWith('gemini')) ? 'google' : 'other';
  function titleFor(key) {
    if (key === 'box') return 'Claude · 5h · Box';
    if (key === 'pc') return 'Claude · 5h · PC';
    const [agent, where, pool] = key.split(':');
    const place = where === 'box' ? 'Box' : 'PC';
    if (agent === 'codex') return `Codex · 5h · ${place}`;
    if (agent === 'agy') return `Antigravity (${pool === 'other' ? 'Other' : 'Gemini'}) · 5h · ${place}`;
    return `${agent} · 5h · ${place}`;
  }
  function apply(key, row, now) {
    const pot = pots.get(key) || {};
    const next = reading(row, now);
    if (!next) return;
    if (!next.reset && pot.row?.reset > now) next.reset = pot.row.reset;
    if (next.reset && pot.row?.reset > next.reset) return;
    pot.previous = pot.row;
    pot.row = next;
    pot.pour = refill(pot.previous, next);
    pots.set(key, pot);
  }
  function update(source, limits, now = Date.now(), agent = 'claude') {
    const raw = String(source || 'pc');
    if (agent === 'agy' || raw.startsWith('agy:')) {
      const where = raw.includes('box') ? 'box' : 'pc';
      const google = limits?.find(l => l.label === 'Gemini, 5 hours' || (l.google === true && /5 hours/i.test(l.label)));
      const other = limits?.find(l => l.label === 'other models, 5 hours' || (l.google === false && /5 hours/i.test(l.label)));
      apply(`agy:${where}:google`, google, now);
      apply(`agy:${where}:other`, other, now);
    } else {
      apply(keyOf(raw, agent), limits?.find(l => l.label === '5 hours'), now);
    }
    if (typeof document !== 'undefined') paint();
  }
  const machine = clipId => `<svg viewBox="0 0 84 80" aria-hidden="true" fill="none" stroke="#352523" stroke-width="2.6" stroke-linejoin="round">
    <path fill="#704539" d="M8 12H25V72H8z"/><path fill="#ab6450" d="M8 25H20V71H8z"/>
    <rect x="4" y="67" width="72" height="9" rx="4" fill="#55413e"/>
    <path d="M26 22h32l-5 10H31z" fill="#65463f"/><path d="M39 32v4h7v-4" fill="#392a27"/>
    <rect x="4" y="5" width="66" height="20" rx="6" fill="#f58b3e"/>
    <path d="M11 10h34" stroke="#ffc77b" stroke-linecap="round"/>
    <rect x="49" y="11" width="15" height="8" rx="4" fill="#43302e"/>
    <circle cx="59" cy="15" r="2.4" fill="#aff693" stroke="none"/>
    <path d="M59 44h11q9 0 6 10l-2 5q-2 4-11 3" stroke-width="6"/>
    <path d="M59 44h11q9 0 6 10l-2 5q-2 4-11 3" stroke="#ed934d" stroke-width="2"/>
    <path d="M26 42h34l5 16q1 9-9 9H32q-10 0-9-9l6-12z" fill="#f9e9d5"/>
    <clipPath id="${clipId}"><path d="M30 45h29l5 14q0 7-8 7H32q-9 0-8-7z"/></clipPath>
    <g clip-path="url(#${clipId})" stroke="none"><g class="brew"><rect x="22" y="45" width="44" height="23" fill="#62301d"/><ellipse cx="43" cy="46" rx="23" ry="2.5" fill="#c67738"/></g></g>
    <path d="M31 51l-2 7m0 3v1" stroke="#fff" stroke-linecap="round"/>
    <path d="M57 51h-5m6 5h-4m5 5h-6" stroke="#e7ba88" stroke-width="1.6"/>
    <path d="M25 42h36" stroke-width="5" stroke-linecap="round"/>
    <path class="pour" d="M42 36v25" stroke="#a85628" stroke-width="3"/>
  </svg>`;
  function paintOne(el) {
    const source = el.dataset.coffee;
    const pot = pots.get(source) || {};
    pots.set(source, pot);
    const row = pot.row, now = Date.now();
    const expired = row?.reset && now >= row.reset;
    const [amount, when] = describe(row, pot.countdown, now);
    if (!el.firstChild) {
      const clipId = 'carafe-' + source.replace(/[^a-z0-9_-]/gi, '-');
      el.innerHTML = machine(clipId) + '<span class="pot-copy"><span><b></b><strong></strong></span><span class="grounds"><i></i></span><span><small></small><time></time></span></span>';
      el.onclick = () => { pot.countdown = !pot.countdown; pots.set(source, pot); paintOne(el); };
    }
    const level = row && !expired ? row.left : 0;
    el.querySelector('b').textContent = titleFor(source);
    el.querySelector('strong').textContent = amount;
    el.querySelector('time').textContent = when;
    el.querySelector('small').textContent = !row || expired ? 'On standby' : level === 0 ? 'Out of coffee' :
      level <= 10 ? 'Mostly grounds' : level <= 35 ? 'Last cup' : level >= 85 ? 'Fresh pot' : 'Still brewing';
    el.title = (row ? 'Last reading ' + new Date(row.at).toLocaleTimeString() + '. ' : '') + 'Click to switch reset time and countdown.';
    el.setAttribute('aria-label', el.innerText.replaceAll('\n', ' ') + '. ' + el.title);
    el.classList.toggle('unknown', !row || !!expired);
    if (pot.pour && !expired && now - row.at < 3000 && !matchMedia('(prefers-reduced-motion: reduce)').matches) {
      el.style.setProperty('--level', pot.previous.left / 100);
      el.getBoundingClientRect();
      el.classList.add('refilling');
      setTimeout(() => el.classList.remove('refilling'), 1800);
    }
    if (pot.pour && !expired) pot.pour = false;
    el.style.setProperty('--level', level / 100);
  }
  function paint() {
    for (const el of document.querySelectorAll('[data-coffee]')) paintOne(el);
  }
  const snapshot = (boxed, agent = 'claude', pool = '') => pots.get(keyOf(boxed ? 'box' : 'pc', agent, pool))?.row;
  const slot = (boxed, agent = 'claude', pool = '') => '<button type="button" class="coffee" data-coffee="' + keyOf(boxed ? 'box' : 'pc', agent, pool) + '"></button>';
  if (typeof document !== 'undefined') setInterval(paint, 10000);
  return { slot, update, paint, reading, refill, describe, snapshot, poolFor };
})();
if (typeof module !== 'undefined') module.exports = Coffee;
