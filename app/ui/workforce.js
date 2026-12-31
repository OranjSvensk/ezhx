// Copyright (c) 2026 Ryan Ven
// SPDX-License-Identifier: Apache-2.0

// Per-project Workforce mode helpers. Off by default so plain commits use your own Git account
// with no co-author or AI credit lines until you opt a project in.
const Workforce = (() => {
  const PREFIX = 'workforce:';

  function key(project) {
    return PREFIX + String(project ?? '');
  }

  function isEnabled(storage, project) {
    if (!project || !storage) return false;
    try {
      return storage.getItem(key(project)) === 'yes';
    } catch {
      return false;
    }
  }

  function setEnabled(storage, project, on) {
    if (!project || !storage) return false;
    try {
      storage.setItem(key(project), on === true ? 'yes' : 'no');
      return true;
    } catch {
      return false;
    }
  }

  function anyEnabled(storage, projects) {
    return Array.isArray(projects) && projects.some(project => isEnabled(storage, project));
  }

  function identityBadge(enabled, available, actor = '') {
    if (enabled && available) {
      return {
        mode: 'workforce',
        label: actor ? `GitHub: ${actor}` : 'GitHub: Workforce App',
        detail: 'Uses each agent’s assigned GitHub App identity via Workforce.',
      };
    }
    return {
      mode: 'personal',
      label: 'GitHub: Your account',
      detail: 'Plain commits under your Git account with no co-author or AI credit lines.',
    };
  }

  return { isEnabled, setEnabled, anyEnabled, identityBadge };
})();
if (typeof module !== 'undefined') module.exports = Workforce;
