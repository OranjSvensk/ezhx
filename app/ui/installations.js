// Copyright (c) 2026 Ryan Ven
// SPDX-License-Identifier: Apache-2.0

// Settings -> Agent installations.
// Only user-initiated actions install software or modify Docker resources.
const Installs = (() => {
  let data = null;
  let pending = null;
  let cleanupOpen = '';
  let cleanupCats = {};
  let inspected = {};
  let verified = {};
  let reports = {};
  let targets = {};
  let busy = '';
  let busyKey = '';
  let notice = '';
  let problem = '';

  const CATEGORY_META = [
    { id: 'cli_binary', label: 'Managed Windows CLI executable', note: 'Only removes ezhx’s private CLI folder. External and desktop apps stay.' },
    { id: 'temp_cache', label: 'Release check cache', note: 'Clears shared release metadata. Active staging folders stay.' },
    { id: 'conversation_history', label: 'Exported conversations (opt-in)', note: 'Removes only generated Markdown copies. Saved runs remain and can recreate the files on startup. Use Archive to delete saved chats.' },
    { id: 'docker_containers', label: 'Docker containers and networks', note: 'Stops the box and removes its containers and networks. Keeps workspace and volume.' },
    { id: 'docker_volumes', label: 'Docker home volume', note: 'Erases in-box provider sign-in, configuration and history. Workspace stays.' },
    { id: 'docker_images', label: 'Eligible Docker box images', note: 'Removes only images not shared with other boxes or containers. Build cache stays.' },
    { id: 'docker_remove', label: 'Remove Docker box and state', note: 'Also select containers and home volume. Erases sign-in, snapshots, state and configuration.' },
  ];

  const PRIVACY_META = [
    { key: 'claude_disable_telemetry', label: 'Claude Code: disable telemetry & error reporting' },
    { key: 'claude_disable_nonessential', label: 'Claude Code: disable nonessential traffic & auto-updater' },
    { key: 'codex_disable_analytics', label: 'Codex: disable analytics' },
    { key: 'codex_disable_update_check', label: 'Codex: disable startup update check' },
    { key: 'agy_disable_auto_update', label: 'Antigravity: disable CLI auto-update' },
  ];

  let host = {
    call: (...args) => globalThis.call(...args),
    draw: () => (typeof globalThis.draw === 'function' ? globalThis.draw() : undefined),
    refresh: () => (typeof globalThis.refresh === 'function' ? globalThis.refresh() : Promise.resolve()),
    fields: {},
    esc: null,
  };

  function bind(next = {}) {
    host = { ...host, ...next };
  }

  const safeEsc = s => (typeof host.esc === 'function' ? host.esc(s) : String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c])));
  const fmtBytes = n => {
    const num = Number(n);
    if (!Number.isFinite(num) || num < 0) return 'unknown';
    if (num >= 1048576 * 1024) return `${(num / (1048576 * 1024)).toFixed(2)} GB`;
    if (num >= 1048576) return `${(num / 1048576).toFixed(1)} MB`;
    if (num >= 1024) return `${(num / 1024).toFixed(1)} KB`;
    return `${num} B`;
  };

  function statusSummary(row) {
    if (!row) return { ezbxBadge: '', upstreamBadge: '', versionText: 'Unavailable' };
    const ezbxBadge = row.ezbxUpdateAvailable ? 'Verified ezbx update ready' : '';
    const upstreamBadge = row.upstreamUpdateAvailable ? `Upstream ${row.latest} available (unreviewed)` : '';
    let versionText = 'Not checked';
    if (row.latest) versionText = `Upstream ${row.latest}`;
    else if (row.status === 'unavailable') versionText = row.detail || 'Unavailable';
    else if (row.detail) versionText = row.detail;
    return { ezbxBadge, upstreamBadge, versionText };
  }

  function hasAnyUpdate(source = data) {
    return Object.values(source?.agents ?? {}).some(r => r.ezbxUpdateAvailable || r.upstreamUpdateAvailable);
  }

  const badge = () => (hasAnyUpdate() ? ' · Update available' : '');

  function defaultCats(key, row) {
    const list = [];
    if (key !== 'local' && row?.windows?.status === 'managed') list.push('cli_binary');
    return list;
  }

  async function scan(online = false, daily = null, probeVersions = false) {
    data = await host.call('installations', { online, daily, probe_versions: probeVersions });
    host.draw();
  }

  async function startup() {
    try {
      await scan();
      if (data?.automatic && Date.now() / 1000 - (data.checked || 0) >= 86400) await scan(true);
    } catch (error) {
      problem = error.message;
      host.draw();
    }
  }

  const button = (key, op, label, cls = 'plain', extra = '') =>
    `<button type="button" data-maint="${op}" data-kind="${safeEsc(key)}" class="${cls}" ${busy ? 'disabled' : ''} ${extra}>${safeEsc(label)}</button>`;

  function targetOf(key) {
    if (key === 'local') return 'docker';
    return targets[key] || 'docker';
  }

  function heading() {
    const rt = data?.ezbx;
    const rtBadge = rt?.found
      ? `<span class="tag">${safeEsc(`ezbx ${rt.version}`)}</span>`
      : `<span class="tag open">ezbx missing</span>`;
    const priv = data?.privacy?.settings ?? {};
    const noticeText = data?.privacy?.telemetryNotice || 'Docker isolation protects host files and restricts network egress, but does not eliminate provider telemetry on allowed API traffic.';
    return `<div class="plan"><h2>Settings &rarr; Agent installations ${rtBadge}</h2>
      <p>Manage standalone Windows CLIs and Docker boxes separately. Desktop apps, saved credentials, history and repositories stay protected by default.</p>
      <div class="row wrap">
        ${button('', 'scan', 'Check for updates')}
        ${button('', 'probe', 'Probe box versions')}
        ${button('', 'daily', data?.automatic ? 'Disable daily checks' : 'Enable daily checks')}
        <small>${data?.checked ? 'Last check ' + safeEsc(new Date(data.checked * 1000).toLocaleString()) : 'No release check yet'}</small>
      </div>
      <p class="note">Optional release checks contact npm, PyPI, GitHub and Google. Daily checks run only at app startup — no background service, no automatic installs.</p>
      ${data?.error ? `<p class="warn" role="alert">${safeEsc(data.error)}</p>` : ''}
      ${busy && !busyKey ? `<p class="step live" role="status"><i class="dot"></i>${safeEsc(busy)}</p>` : ''}
      ${!busy && !busyKey && notice ? `<p class="step" role="status">${safeEsc(notice)}</p>` : ''}
      ${!busy && !busyKey && problem ? `<p class="warn" role="alert">${safeEsc(problem)}</p>` : ''}
      <details class="box-cfg" data-folder="inst-privacy"><summary>Privacy &amp; telemetry controls</summary>
        <div class="form">
          ${PRIVACY_META.map(item => `<label class="switch"><input type="checkbox" data-maint-privacy="${item.key}" ${priv[item.key] ? 'checked' : ''} ${busy ? 'disabled' : ''}>${safeEsc(item.label)}</label>`).join('')}
        </div>
        <p class="note">${safeEsc(noticeText)}</p>
      </details>
    </div>`;
  }

  function renderInspect(key) {
    const info = inspected[key];
    if (!info) return '';
    const st = info.docker?.storage;
    const bc = info.docker?.resources?.buildCache;
    const prot = info.protectedPaths || [];
    return `<div class="inst-panel"><h3>Inspection details</h3>
      <div class="inst-grid">
        <div><small>Windows binary</small><b>${safeEsc(info.windows?.path || 'Not installed')}</b><small>Version: ${safeEsc(info.windows?.version || 'unknown')}</small></div>
        <div><small>Docker state</small><b>${safeEsc(info.docker?.state || 'missing')}</b><small>Version: ${safeEsc(info.docker?.installedVersion || 'unknown')} (${safeEsc(info.docker?.versionSource || 'unknown')})</small></div>
        ${st ? `<div><small>Volume storage</small><b>${safeEsc(st.volumeSize || 'unknown')}</b><small>State folder: ${safeEsc(st.stateSize || '0 B')}</small></div>` : ''}
        ${bc ? `<div><small>Build cache (read-only)</small><b>${safeEsc(bc.size || 'unknown')}</b><small>Reclaimable: ${safeEsc(bc.reclaimable || 'unknown')}</small></div>` : ''}
      </div>
      ${bc?.note ? `<p class="note">${safeEsc(bc.note)}</p>` : ''}
      ${info.docker?.renameNote ? `<p class="note">${safeEsc(info.docker.renameNote)}</p>` : ''}
      ${prot.length ? `<ul class="inst-list">${prot.map(item => `<li><b>${safeEsc(item.name)}:</b> ${safeEsc(item.detail)}</li>`).join('')}</ul>` : ''}
    </div>`;
  }

  function renderCleanupPicker(key, r) {
    if (cleanupOpen !== key) return '';
    const chosen = new Set(cleanupCats[key] ?? defaultCats(key, r));
    return `<div class="inst-panel"><h3>Selective cleanup</h3>
      <p class="note">Clean one Docker category at a time unless removing the box. Host credentials and desktop apps stay protected.</p>
      <div class="inst-cats">
        ${CATEGORY_META.filter(cat => key !== 'local' || cat.id !== 'cli_binary').map(cat => {
          const disabled = cat.id.startsWith('docker_') && !r.configured;
          return `<label class="switch"><input type="checkbox" data-maint-cat="${cat.id}" data-kind="${safeEsc(key)}" ${chosen.has(cat.id) ? 'checked' : ''} ${disabled || busy ? 'disabled' : ''}><span><b>${safeEsc(cat.label)}</b><small>${safeEsc(cat.note)}</small></span></label>`;
        }).join('')}
      </div>
      <div class="row wrap">
        ${button(key, 'cleanup_preview', 'Preview cleanup', 'plain')}
        ${button(key, 'cleanup_close', 'Close')}
      </div>
    </div>`;
  }

  function panel(key) {
    const r = data?.agents?.[key];
    if (!r) return '';
    const sum = statusSummary(r);
    const win = r.windows || { status: 'missing', desktop: { detected: false } };
    const dk = r.docker || {};
    const tgt = targetOf(key);
    const p = pending?.key === key ? pending : null;
    const verResult = verified[key];
    const report = reports[key];

    const winLabel = win.status === 'managed'
      ? `Managed ${safeEsc(win.managedVersion || win.installedVersion || 'unknown')} · ${fmtBytes(win.size)}`
      : win.status === 'external'
        ? `External ${safeEsc(win.installedVersion || 'unknown')}`
        : 'Not installed';
    const desktopLabel = win.desktop?.detected
      ? `Detected (protected — separate executable)`
      : 'Not detected';
    const dockerVer = dk.configured
      ? `${safeEsc(dk.installedVersion || 'unknown')} (${safeEsc(dk.versionSource || 'unknown')})`
      : 'Not set up';

    return `<div class="installation">
      <div class="inst-grid">
        <div><small>Standalone Windows</small><b>${key === 'local' ? 'Docker only' : winLabel}</b>${win.path ? `<small class="mono" style="overflow-wrap:anywhere">${safeEsc(win.path)}</small>` : ''}</div>
        ${key === 'local' ? '' : `<div><small>Desktop app</small><b>${desktopLabel}</b>${win.desktop?.path ? `<small class="mono" style="overflow-wrap:anywhere">${safeEsc(win.desktop.path)}</small>` : ''}</div>`}
        <div><small>Docker box</small><b>${safeEsc(dk.state || (r.configured ? 'unknown' : 'not set up'))}</b><small>Installed: ${dockerVer}</small></div>
        <div><small>Versions</small><b>ezbx verified: ${safeEsc(r.pinned || 'unknown')}</b><small>${safeEsc(sum.versionText)}</small></div>
      </div>
      <div class="row wrap">
        ${sum.ezbxBadge ? `<span class="tag open">${safeEsc(sum.ezbxBadge)}</span>` : ''}
        ${sum.upstreamBadge ? `<span class="tag">${safeEsc(sum.upstreamBadge)}</span>` : ''}
        ${dk.imageCurrent === false ? `<span class="tag open">Box image outdated</span>` : ''}
      </div>
      <div class="row wrap">
        <input aria-label="Box name" id="box-label-${safeEsc(key)}" maxlength="16" placeholder="Box name" value="${safeEsc(host.fields['box-label-' + key] ?? r.label)}">
        ${button(key, 'name', 'Save name')}
        <small class="mono">${safeEsc(r.name)}</small>
      </div>
      <p class="note">Name a new box before setup to customize its Docker ID. Renaming an existing box changes its label while preserving its home volume and sign-in.</p>
      <div class="row wrap">
        ${key === 'local' ? '' : `<label class="inst-target">Target <select data-maint-target="${safeEsc(key)}" ${busy ? 'disabled' : ''}>
          ${['docker', 'windows', 'both'].map(t => `<option value="${t}"${tgt === t ? ' selected' : ''}>${t[0].toUpperCase() + t.slice(1)}</option>`).join('')}
        </select></label>`}
        ${button(key, 'install', 'Install')}
        ${button(key, 'update', 'Update')}
        ${button(key, 'repair', 'Repair')}
        ${button(key, 'reinstall', 'Clean reinstall')}
        ${button(key, 'inspect', 'Inspect')}
        ${button(key, 'verify', 'Verify')}
        ${key !== 'local' && win.status !== 'missing' ? `<button type="button" class="plain" data-step="sign-in-host" data-kind="${safeEsc(key)}" ${busy ? 'disabled' : ''}>Sign in (Windows)</button>` : ''}
        ${r.configured && dk.state === 'running' ? button(key, 'stop', 'Stop box') : ''}
        ${r.configured ? button(key, 'rebuild', 'Rebuild') : ''}
        ${button(key, 'cleanup_toggle', 'Cleanup…')}
      </div>
      ${verResult ? `<div class="inst-panel"><b>${safeEsc(verResult.message)}</b><ul class="inst-list">${(verResult.checks || []).map(c => `<li><b>${safeEsc(c.scope)}:</b> ${safeEsc(c.detail)}</li>`).join('')}</ul></div>` : ''}
      ${renderInspect(key)}
      ${renderCleanupPicker(key, r)}
      ${p ? `<div class="plan"><h3>${safeEsc(p.title)}</h3><p>${safeEsc(p.note)}</p>
        <p class="note"><b>Will remove / change:</b></p>
        <pre class="built">${safeEsc((p.items || []).join('\n'))}</pre>
        ${(p.kept || []).length ? `<p class="note"><b>Protected / kept:</b> ${safeEsc(p.kept.join(' · '))}</p>` : ''}
        <label>Type <b>${safeEsc(p.target)}</b> to confirm <input autocomplete="off" id="confirm-${safeEsc(key)}" value="${safeEsc(host.fields['confirm-' + key] || '')}"></label>
        <div class="row wrap">${button(key, 'cancel', 'Cancel')}${button(key, 'apply', 'Confirm', 'bad')}</div></div>` : ''}
      ${report ? `<div class="inst-panel"><b>Cleanup report</b><p>${safeEsc(report.message)} Reclaimed ${fmtBytes(report.reclaimedBytes)}.</p>
        ${(report.removed || []).length ? `<pre class="built">${safeEsc(report.removed.join('\n'))}</pre>` : ''}
        ${(report.kept || []).length ? `<p class="note"><b>Kept:</b> ${safeEsc(report.kept.join(' · '))}</p>` : ''}</div>` : ''}
      ${busy && key === busyKey ? `<p class="step live" role="status"><i class="dot"></i>${safeEsc(busy)}</p>` : ''}
      ${!busy && key === busyKey && (problem || notice) ? `<p class="${problem ? 'warn' : 'note'}" role="${problem ? 'alert' : 'status'}">${safeEsc(problem || notice)}</p>` : ''}
    </div>`;
  }

  function setTarget(key, value) {
    if (['docker', 'windows', 'both'].includes(value)) targets[key] = value;
    host.draw();
  }

  function toggleCategory(key, catId, checked) {
    const r = data?.agents?.[key];
    const current = new Set(cleanupCats[key] ?? defaultCats(key, r));
    if (checked) current.add(catId);
    else current.delete(catId);
    cleanupCats[key] = [...current];
  }

  async function setPrivacy(settingKey, value) {
    if (busy) return;
    busyKey = '';
    busy = 'Saving privacy preferences…';
    notice = problem = '';
    host.draw();
    try {
      const res = await host.call('maintain', { kind: 'claude', action: 'privacy', privacy: { [settingKey]: !!value } });
      notice = res.message;
      await scan();
    } catch (error) {
      problem = error.message;
    } finally {
      busy = '';
      host.draw();
    }
  }

  async function act(key, op) {
    if (busy) return;
    if (op === 'cleanup_toggle') {
      cleanupOpen = cleanupOpen === key ? '' : key;
      if (cleanupOpen && !cleanupCats[key]) cleanupCats[key] = defaultCats(key, data?.agents?.[key]);
      host.draw();
      return;
    }
    if (op === 'cleanup_close') {
      cleanupOpen = '';
      host.draw();
      return;
    }
    if (op === 'cancel') {
      pending = null;
      notice = 'Cancelled. Nothing was changed.';
      problem = '';
      host.draw();
      return;
    }

    busyKey = key;
    busy = op === 'scan' ? 'Checking releases…' : op === 'probe' ? 'Probing running box versions…' : 'Working…';
    notice = problem = '';
    host.draw();
    try {
      if (op === 'scan' || op === 'daily' || op === 'probe') {
        await scan(op === 'scan', op === 'daily' ? !data?.automatic : null, op === 'probe');
        return;
      }
      const r = data?.agents?.[key];
      const tgt = targetOf(key);

      if (op === 'name') {
        notice = (await host.call('maintain', { kind: key, action: 'name', label: host.fields['box-label-' + key] ?? r.label })).message;
        await host.refresh();
        await scan();
        return;
      }
      if (op === 'inspect') {
        inspected[key] = await host.call('maintain', { kind: key, action: 'inspect' });
        notice = 'Inspection updated.';
        return;
      }
      if (op === 'verify') {
        verified[key] = await host.call('maintain', { kind: key, action: 'verify', target: tgt });
        notice = verified[key].message;
        return;
      }
      if (op === 'stop' || op === 'rebuild' || op === 'update' || op === 'repair') {
        notice = (await host.call('maintain', { kind: key, action: op, target: tgt })).message;
        await host.refresh();
        await scan();
        return;
      }
      if (op === 'cleanup_preview') {
        const cats = cleanupCats[key] ?? defaultCats(key, r);
        const res = await host.call('maintain', { kind: key, action: 'cleanup_preview', categories: cats });
        if (res.busy?.length) throw Error('End the active session before cleanup.');
        if (!res.items?.length) {
          notice = 'Nothing to remove for the selected categories.';
          return;
        }
        delete host.fields['confirm-' + key];
        pending = { ...res, key, op: 'cleanup_apply', title: 'Confirm selective cleanup', note: 'Review the exact removal set below. Typing the name confirms removal of only these items.' };
        cleanupOpen = '';
        return;
      }
      if (op === 'install' || op === 'reinstall') {
        delete host.fields['confirm-' + key];
        const isBoxTarget = tgt === 'docker' || tgt === 'both';
        const confirmTarget = op === 'reinstall' && isBoxTarget ? r.name : key;
        const items = [];
        if (tgt === 'windows' || tgt === 'both') items.push(`Windows CLI (${key}) in ${r.folder}`);
        if (isBoxTarget) items.push(`Docker box ${r.name} (ezbx verified bundle ${r.pinned || 'current'})`);
        pending = {
          key, op, target: confirmTarget, targetScope: tgt,
          title: op === 'install' ? `Install (${tgt})` : `Clean reinstall (${tgt})`,
          items,
          kept: ['Desktop app', 'Credentials & history', 'Repositories & unrelated Docker projects'],
          note: op === 'install'
            ? 'Installs only ezhx-managed software for the selected target. Existing account files stay.'
            : 'Cleanly replaces the selected target while keeping account files, credentials and history.',
        };
        return;
      }
      if (op === 'apply') {
        if (pending?.key !== key) return;
        const typed = host.fields['confirm-' + key] || '';
        if (typed !== pending.target) throw Error(`Type ${pending.target} exactly to confirm.`);
        const activePending = pending;
        pending = null;
        if (activePending.op === 'cleanup_apply') {
          const res = await host.call('maintain', {
            kind: key, action: 'cleanup_apply',
            categories: activePending.categories,
            plan_id: activePending.planId,
            confirmation: typed,
          });
          reports[key] = res;
          notice = res.message;
        } else {
          const res = await host.call('maintain', {
            kind: key, action: activePending.op,
            target: activePending.targetScope,
            confirmation: typed,
          });
          notice = res.message;
        }
        delete host.fields['confirm-' + key];
        await host.refresh();
        await scan();
        return;
      }
    } catch (error) {
      problem = error.message;
    } finally {
      busy = '';
      host.draw();
    }
  }

  return {
    CATEGORY_META, PRIVACY_META, fmtBytes, statusSummary, hasAnyUpdate,
    bind, heading, panel, act, startup, scan, badge, setTarget, toggleCategory, setPrivacy,
  };
})();

if (typeof module !== 'undefined' && module.exports) {
  module.exports = Installs;
}
