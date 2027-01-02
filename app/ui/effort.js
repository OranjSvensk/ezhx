// Copyright (c) 2026 Ryan Ven
// SPDX-License-Identifier: Apache-2.0
const Effort = (() => {
  function peak(agent, model) {
    if (!model || agent === 'local') return '';
    const levels = model.efforts;
    if (agent === 'claude') return levels.includes('ultracode') ? 'ultracode' : '';
    if (agent === 'agy' && levels.length < 2) return '';
    return ['ultra', 'max', 'xhigh', 'high'].find(level => levels.includes(level)) || '';
  }

  function toggle(agent, model, now) {
    const top = peak(agent, model);
    if (!top) return null;
    if (now.effort !== top) return {effort: top, restore: now.effort};
    const fallback = agent === 'agy' ? [model.usual, ...model.efforts] : [];
    const effort = [now.restore, ...fallback].find(level => level !== top && model.efforts.includes(level));
    return {effort: effort || ''};
  }
  return {peak, toggle};
})();
if (typeof module !== 'undefined') module.exports = Effort;
