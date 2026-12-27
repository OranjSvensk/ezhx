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

test('an empty name goes back to the first one', () => {
  assert.equal(Crew.name('agy'), 'Remy');
  Crew.save({ names: { agy: 'Bean' } });
  assert.equal(Crew.name('agy'), 'Bean');
  Crew.save({ names: { agy: '' } });
  assert.equal(Crew.name('agy'), 'Remy');
});

test('follows the calendar unless a season is picked', () => {
  assert.deepEqual([0, 1, 2, 4, 5, 8, 10, 11].map(month => Crew.seasonOf('auto', month)), ['winter', 'winter', 'spring', 'spring', 'summer', 'autumn', 'autumn', 'winter']);
  assert.equal(Crew.seasonOf('off', 0), 'off');
});

test('every character can be drawn in every pose and season', () => {
  const pen = { setTransform() {}, fillRect(...at) { assert.ok(at.every(Number.isFinite), at.join()); assert.match(this.fillStyle, /^#/); } };
  for (const who of Object.keys(Crew.CREW)) for (const pose of ['idle', 'think', 'read', 'edit', 'cmd', 'search', 'ask', 'done', 'oops', 'sad', 'sleep'])
    for (const wear of ['off', ...Crew.SEASONS]) for (const small of [true, false]) for (let t = 0; t < 64; t++) Crew.sketch(pen, who, pose, { t, wear, small, poke: t % 9 - 1 });
});
