// Copyright (c) 2026 Ryan Ven
// SPDX-License-Identifier: Apache-2.0
const test = require('node:test'), assert = require('node:assert/strict');
const {peak, toggle} = require('./effort.js');

test('shortcuts use advertised levels and restore the previous selection', () => {
  for (const [agent, top] of [['claude','ultracode'], ['codex','ultra'], ['agy','high']]) {
    const model = {efforts: ['low', top, 'medium'], usual: top};
    const on = toggle(agent, model, {effort: 'medium'});
    assert.equal(on.effort, top);
    assert.deepEqual(toggle(agent, model, on), {effort: 'medium'});
    assert.equal(toggle(agent, model, {effort: top}).effort, agent === 'agy' ? 'low' : '');
  }
});
test('no invented workflows or unsupported levels', () => {
  const model = {efforts: ['high']};
  for (const agent of ['agy','claude','local']) assert.equal(peak(agent, model), '');
  assert.equal(toggle('codex', undefined, {}), null);
  assert.equal(peak('codex', {efforts: ['high','xhigh']}), 'xhigh');
});
