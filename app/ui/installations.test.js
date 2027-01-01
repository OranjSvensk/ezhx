// Copyright (c) 2026 Ryan Ven
// SPDX-License-Identifier: Apache-2.0

const test = require('node:test');
const assert = require('node:assert/strict');
const Installs = require('./installations.js');

test('distinguishes verified ezbx updates from unreviewed upstream releases', () => {
  const upstreamOnly = Installs.statusSummary({
    pinned: '2.1.330',
    latest: '2.1.340',
    status: 'update_available',
    ezbxUpdateAvailable: false,
    upstreamUpdateAvailable: true,
  });
  assert.equal(upstreamOnly.ezbxBadge, '');
  assert.match(upstreamOnly.upstreamBadge, /Upstream 2\.1\.340 available \(unreviewed\)/);

  const ezbxReady = Installs.statusSummary({
    pinned: '2.1.330',
    latest: '2.1.330',
    status: 'up_to_date',
    ezbxUpdateAvailable: true,
    upstreamUpdateAvailable: false,
  });
  assert.equal(ezbxReady.ezbxBadge, 'Verified ezbx update ready');
  assert.equal(ezbxReady.upstreamBadge, '');
});

test('formats storage bytes cleanly and handles unknown values', () => {
  assert.equal(Installs.fmtBytes(0), '0 B');
  assert.equal(Installs.fmtBytes(2048), '2.0 KB');
  assert.equal(Installs.fmtBytes(5 * 1048576), '5.0 MB');
  assert.equal(Installs.fmtBytes(-1), 'unknown');
});

test('hasAnyUpdate checks both verified ezbx and upstream flags', () => {
  assert.equal(Installs.hasAnyUpdate({ agents: { claude: { ezbxUpdateAvailable: false, upstreamUpdateAvailable: false } } }), false);
  assert.equal(Installs.hasAnyUpdate({ agents: { claude: { ezbxUpdateAvailable: true, upstreamUpdateAvailable: false } } }), true);
  assert.equal(Installs.hasAnyUpdate({ agents: { agy: { ezbxUpdateAvailable: false, upstreamUpdateAvailable: true } } }), true);
});

test('cleanup categories keep history opt-in and privacy controls cover supported providers', () => {
  const catIds = Installs.CATEGORY_META.map(c => c.id);
  for (const required of ['cli_binary', 'temp_cache', 'conversation_history', 'docker_containers', 'docker_volumes', 'docker_images', 'docker_remove']) {
    assert.ok(catIds.includes(required), `missing ${required}`);
  }
  const privKeys = Installs.PRIVACY_META.map(p => p.key);
  assert.ok(privKeys.includes('claude_disable_telemetry'));
  assert.ok(privKeys.includes('codex_disable_analytics'));
  assert.ok(privKeys.includes('agy_disable_auto_update'));
});
