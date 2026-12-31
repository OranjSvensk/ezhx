// Copyright (c) 2026 Ryan Ven
// SPDX-License-Identifier: Apache-2.0

// Run with: node --test app/ui/workforce.test.js
const test = require('node:test'), assert = require('node:assert/strict'), Workforce = require('./workforce.js');

function memoryStorage() {
  const map = new Map();
  return {
    getItem: k => (map.has(k) ? map.get(k) : null),
    setItem: (k, v) => map.set(k, String(v)),
  };
}

test('workforce toggle is off by default and scoped per project', () => {
  const store = memoryStorage();
  assert.equal(Workforce.isEnabled(store, 'C:/code/personal'), false);
  assert.equal(Workforce.isEnabled(store, 'C:/code/org-app'), false);
  assert.equal(Workforce.anyEnabled(store, ['C:/code/personal', 'C:/code/org-app']), false);

  assert.equal(Workforce.setEnabled(store, 'C:/code/org-app', true), true);
  assert.equal(Workforce.isEnabled(store, 'C:/code/org-app'), true);
  assert.equal(Workforce.isEnabled(store, 'C:/code/personal'), false);
  assert.equal(Workforce.anyEnabled(store, ['C:/code/personal', 'C:/code/org-app']), true);

  assert.equal(Workforce.setEnabled(store, 'C:/code/org-app', false), true);
  assert.equal(Workforce.isEnabled(store, 'C:/code/org-app'), false);
  assert.equal(Workforce.anyEnabled(store, ['C:/code/personal', 'C:/code/org-app']), false);
});

test('identity badge distinguishes plain personal mode from Workforce App mode', () => {
  const plain = Workforce.identityBadge(false, true);
  assert.equal(plain.mode, 'personal');
  assert.match(plain.label, /Your account/);
  assert.match(plain.detail, /no co-author/i);

  const unavailable = Workforce.identityBadge(true, false);
  assert.equal(unavailable.mode, 'personal');

  const wf = Workforce.identityBadge(true, true);
  assert.equal(wf.mode, 'workforce');
  assert.match(wf.label, /Workforce App/);

  const named = Workforce.identityBadge(true, true, 'demo-bot[bot]');
  assert.equal(named.mode, 'workforce');
  assert.equal(named.label, 'GitHub: demo-bot[bot]');
});
