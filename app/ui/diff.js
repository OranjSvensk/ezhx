// Copyright (c) 2026 Ryan Ven
// SPDX-License-Identifier: Apache-2.0

// Turns what the engine sends into rows of [kind, line number, text], where kind is "+", "-" or " ".
const Diff = {
  // Two versions of the same text, with up to three unchanged lines around each change.
  compare(before, after) {
    const a = before === '' ? [] : before.replace(/\n$/, '').split('\n'), b = after === '' ? [] : after.replace(/\n$/, '').split('\n');
    if (a.length * b.length > 4e6) return [...a.map((t, i) => ['-', i + 1, t]), ...b.map((t, i) => ['+', i + 1, t])];
    const same = Array.from({ length: a.length + 1 }, () => new Uint32Array(b.length + 1));
    for (let i = a.length - 1; i >= 0; i--) for (let j = b.length - 1; j >= 0; j--) same[i][j] = a[i] === b[j] ? same[i + 1][j + 1] + 1 : Math.max(same[i + 1][j], same[i][j + 1]);
    const rows = [];
    let i = 0, j = 0;
    while (i < a.length || j < b.length) {
      if (i < a.length && j < b.length && a[i] === b[j]) { rows.push([' ', j + 1, b[j]]); i++; j++; }
      else if (i < a.length && (j >= b.length || same[i + 1][j] >= same[i][j + 1])) { rows.push(['-', i + 1, a[i]]); i++; }
      else { rows.push(['+', j + 1, b[j]]); j++; }
    }
    const keep = rows.map((_, n) => rows.slice(Math.max(0, n - 3), n + 4).some(near => near[0] !== ' '));
    const out = [];
    for (let n = 0; n < rows.length; n++) {
      if (!keep[n]) continue;
      if (out.length && !keep[n - 1]) out.push([' ', '…', '']);
      out.push(rows[n]);
    }
    return out;
  },

  // One file's part of a patch.
  hunks(text) {
    const rows = [];
    let old = 0, now = 0;
    for (const line of text.replace(/\n$/, '').split('\n')) {
      const head = /^@@ -(\d+)(?:,\d+)? \+(\d+)/.exec(line);
      if (head) { old = +head[1]; now = +head[2]; }
      else if (line[0] === '+') rows.push(['+', now++, line.slice(1)]);
      else if (line[0] === '-') rows.push(['-', old++, line.slice(1)]);
      else if (line[0] !== '\\') { rows.push([' ', now++, line.slice(1)]); old++; }
    }
    return rows;
  },

  // A whole Git patch, as [{ name, rows, note }].
  files(patch) {
    return patch.split(/^(?=diff --git )/m).filter(part => part.startsWith('diff --git ')).map(part => {
      const start = part.search(/^@@ /m), head = start < 0 ? part : part.slice(0, start);
      const pick = find => find.exec(head)?.[1].replace(/\t$/, '');
      const name = pick(/^\+\+\+ b\/(.*)$/m) ?? pick(/^rename to (.*)$/m) ?? pick(/^--- a\/(.*)$/m) ?? pick(/^diff --git a\/.* b\/(.*)$/m) ?? 'A file';
      const note = /^deleted file/m.test(head) ? 'Deleted' : /^rename from/m.test(head) ? `Renamed from ${pick(/^rename from (.*)$/m)}`
        : /^Binary files/m.test(head) ? 'Not text, so it can’t be shown' : start < 0 ? 'Empty file or a change of type' : '';
      return { name, note, rows: start < 0 ? [] : this.hunks(part.slice(start)) };
    });
  },

  // What an agent asks to do, as [{ name, rows }], or null when it isn't an edit.
  proposed(tool, given) {
    if (given.edits) return given.edits.map(each => ({ name: each.path, rows: this.compare(each.old, each.new) }));
    if (given.changes) return given.changes.map(each => ({ name: each.path, rows: each.kind === 'add' ? this.compare('', each.diff) : each.kind === 'delete' ? this.compare(each.diff, '') : this.hunks(each.diff) }));
    if (tool === 'Edit') return [{ rows: this.compare(given.old_string ?? '', given.new_string ?? '') }];
    if (tool === 'Write') return [{ rows: this.compare('', given.content ?? '') }];
    return null;
  },
};
if (typeof module !== 'undefined') module.exports = Diff;
