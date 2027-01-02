// Copyright (c) 2026 Ryan Ven. SPDX-License-Identifier: Apache-2.0
const test = require('node:test');
const assert = require('node:assert/strict');
const {reading, describe, refill, snapshot, update, slot, poolFor} = require('./coffee.js');
const now = Date.UTC(2027, 0, 1);
const hour = 3600000;
const row = (used, resets = now + hour) => ({label:'5 hours', used, resets});

test('counts down to the provider reset without fabricating a refill', () => {
  const pot = reading(row(62), now);
  assert.deepEqual(describe(pot, true, now), ['38% left', 'In 1h 0m']);
  assert.match(describe(pot, false, now)[1], /^Resets /);
  assert.equal(describe(pot, true, now + hour)[0], 'Awaiting refill');
  assert.equal(describe(reading(row(99.9)), false, now)[0], '<1% left');
  assert.equal(describe(reading(row(100)), false, now)[0], '0% left');
});

test('only a confirmed new window pours coffee', () => {
  const pot = reading(row(93), now);
  assert.equal(refill(pot, reading(row(12), now)), false);
  assert.equal(refill(pot, reading(row(0, now + 6 * hour), now + hour)), true);
  assert.equal(refill(null, pot), false);
  assert.equal(refill(pot, null), false);
});

test('readings from the box and standalone CLI stay separate', () => {
  update('box', [row(72)], now);
  update('pc', [row(4)], now);
  update('box', [{label:'Week', used:1}], now);
  update('box', [row(77, null)], now);
  assert.equal(snapshot(true).left, 23);
  assert.equal(snapshot(true).reset, now + hour);
  assert.equal(snapshot(false).left, 96);
  update('box', [row(99, now - hour)], now);
  assert.equal(snapshot(true).left, 23);
});

test('invalid readings never appear full', () => {
  for (const used of [null, '0', NaN, -1, 101]) assert.equal(reading(row(used)), null);
  assert.equal(describe(null)[0], 'Unknown');
  assert.equal(describe(reading(row(20, 'oops')))[1], 'Reset unknown');
});

test('tracks Codex and both Antigravity five-hour pools separately from Claude', () => {
  update('box', [row(40)], now, 'codex');
  update('pc', [row(15)], now, 'codex');
  update('pc', [
    {label:'Gemini, 5 hours', used:22, resets:now + hour, google:true},
    {label:'other models, 5 hours', used:68, resets:now + hour, google:false},
    {label:'Gemini, Week', used:50, resets:now + 24 * hour, google:true},
  ], now, 'agy');
  update('box', [
    {label:'Gemini, 5 hours', used:10, resets:now + hour, google:true},
    {label:'other models, 5 hours', used:90, resets:now + hour, google:false},
  ], now, 'agy');

  assert.equal(snapshot(true, 'codex').left, 60);
  assert.equal(snapshot(false, 'codex').left, 85);
  assert.equal(snapshot(false, 'agy', 'google').left, 78);
  assert.equal(snapshot(false, 'agy', 'other').left, 32);
  assert.equal(snapshot(true, 'agy', 'google').left, 90);
  assert.equal(snapshot(true, 'agy', 'other').left, 10);
  assert.equal(snapshot(true).left, 23);

  assert.equal(poolFor(''), 'google');
  assert.equal(poolFor('gemini-2.5-pro'), 'google');
  assert.equal(poolFor('claude-sonnet-4'), 'other');

  assert.match(slot(true), /data-coffee="box"/);
  assert.match(slot(false), /data-coffee="pc"/);
  assert.match(slot(true, 'codex'), /data-coffee="codex:box"/);
  assert.match(slot(false, 'agy', 'other'), /data-coffee="agy:pc:other"/);
});
