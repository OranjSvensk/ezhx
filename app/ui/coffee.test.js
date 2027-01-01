// Copyright (c) 2026 Ryan Ven. SPDX-License-Identifier: Apache-2.0
const test = require('node:test');
const assert = require('node:assert/strict');
const {reading, describe, refill, snapshot, update} = require('./coffee.js');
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
