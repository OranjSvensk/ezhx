// Copyright (c) 2026 Ryan Ven
// SPDX-License-Identifier: Apache-2.0


// Run with: node --test app/ui/crew.test.js
globalThis.document = { documentElement: { dataset: {} } }; globalThis.matchMedia = () => ({ matches: false });
const test = require('node:test'), assert = require('node:assert/strict'), Crew = require('./crew.js');

const shape = tool => ({ Read: 'read', Bash: 'cmd', WebSearch: 'find' })[tool];
const started = (id, tool) => ({ kind: 'tool_started', data: { id, tool } }), finished = (id, worked = true) => ({ kind: 'tool_finished', data: { id, worked } });

test('shows what the agent is really doing', () => {
  assert.equal(Crew.doing([], shape), 'think');
  assert.equal(Crew.doing([started(1, 'Read')], shape), 'read');
  assert.equal(Crew.doing([started(1, 'Read'), started(2, 'WebSearch'), finished(2)], shape), 'read');
  assert.equal(Crew.doing([started(1, 'Bash'), finished(1, false)], shape), 'oops');
  assert.equal(Crew.doing([started(1, 'Bash'), finished(1, false), { kind: 'text', data: {} }], shape), 'think');
  assert.equal(Crew.doing([started(1, 'Bash'), { kind: 'approval_answered', data: { allow: false } }], shape), 'think');
  assert.equal(Crew.doing([started(1, 'Something new')], shape), 'think');
});

test('provider names replace aliases and follow a running model only', () => {
  Crew.save({ names: { agy: 'Bean' } });
  assert.equal(Crew.look.names, undefined);
  assert.deepEqual(Object.keys(Crew.CREW).map(key => Crew.name(key)), ['Claude', 'Codex', 'Antigravity', 'Local Model']);
  const off = { id: 'stale', loaded: false }, active = { id: 'qwen', loaded: true };
  const local = (models, selected) => Crew.name('local', [{ configured: true, models }], selected);
  assert.equal(local([off]), 'Local Model');
  assert.equal(local([off, active], 'stale'), 'qwen');
  assert.equal(local([{ id: 'gguf' }]), 'gguf');
  assert.equal(local([active, { id: 'other', loaded: true }], 'other'), 'other');
  assert.equal(Crew.name('local', [{ configured: false, models: [active] }]), 'Local Model');
});

test('each mascot has its own animation and holds still with reduced motion', () => {
  const render = (who, t, still) => {
    const pixels = [];
    Crew.sketch({ setTransform(...args) { pixels.push(args); }, fillRect(...args) { pixels.push([this.fillStyle, ...args]); } }, who, 'idle', { t, still });
    return JSON.stringify(pixels);
  };
  for (const who of Object.keys(Crew.CREW)) {
    assert.notEqual(render(who, 0, false), render(who, 5, false));
    assert.equal(render(who, 0, true), render(who, 5, true));
  }
});

test('follows the calendar unless a season is picked', () => {
  assert.deepEqual([0, 1, 2, 4, 5, 8, 10, 11].map(month => Crew.seasonOf('auto', month)), ['winter', 'winter', 'spring', 'spring', 'summer', 'autumn', 'autumn', 'winter']);
  assert.equal(Crew.seasonOf('off', 0), 'off');
});

test('detects holidays and time of day cleanly', () => {
  assert.equal(Crew.holidayOf(new Date(2026, 11, 25)), 'christmas');
  assert.equal(Crew.holidayOf(new Date(2026, 11, 31)), 'newyear');
  assert.equal(Crew.holidayOf(new Date(2026, 0, 1)), 'newyear');
  assert.equal(Crew.holidayOf(new Date(2026, 9, 31)), 'halloween');
  assert.equal(Crew.holidayOf(new Date(2026, 1, 14)), 'valentine');
  assert.equal(Crew.holidayOf(new Date(2026, 6, 4)), 'none');
  assert.deepEqual([6, 12, 17, 23, 2].map(h => Crew.timeOfDayOf('auto', h)), ['morning', 'off', 'golden', 'night', 'night']);
  assert.equal(Crew.timeOfDayOf('night', 12), 'night');
});

test('resolves accessories by off, custom, holiday, and season', () => {
  Crew.save({ accessories: 'off', holidays: true });
  assert.equal(Crew.accessoryOf('claude', 'winter', new Date(2026, 11, 25)), 'none');
  Crew.save({ accessories: 'auto', holidays: true });
  assert.equal(Crew.accessoryOf('claude', 'winter', new Date(2026, 11, 25)), 'santa');
  assert.equal(Crew.accessoryOf('codex', 'autumn', new Date(2026, 9, 30)), 'witch');
  assert.equal(Crew.accessoryOf('agy', 'summer', new Date(2026, 6, 1)), 'shades');
  Crew.save({ accessories: 'custom', perAgent: { claude: 'crown' } });
  assert.equal(Crew.accessoryOf('claude', 'winter', new Date(2026, 11, 25)), 'crown');
  assert.equal(Crew.accessoryOf('codex', 'winter', new Date(2026, 6, 1)), 'scarf');
  Crew.save({ accessories: 'auto', perAgent: {} });
});

test('every character can be drawn in every pose, accessory, and badge', () => {
  const pen = { setTransform() {}, fillRect(...at) { assert.ok(at.every(Number.isFinite), at.join()); assert.match(this.fillStyle, /^#/); } };
  const poses = ['idle', 'think', 'read', 'edit', 'cmd', 'search', 'ask', 'done', 'oops', 'sad', 'sleep', 'queue', 'lounge', 'mug', 'yoyo', 'dizzy', 'tired'];
  for (const who of Object.keys(Crew.CREW)) for (const pose of poses)
    for (const wear of ['off', ...Crew.ACCESSORIES]) for (const badge of ['', 'box', 'here'])
      for (const small of [true, false]) for (let t = 0; t < 8; t++) Crew.sketch(pen, who, pose, { t, wear, badge, small, poke: t % 9 - 1 });
  assert.equal(typeof Crew.sayOf('think', 'is thinking', 1), 'string');
  Crew.save({ uiEffects: false });
  assert.equal(Crew.sayOf('think', 'is thinking', 1), 'is thinking');
  Crew.save({ uiEffects: true });
});
