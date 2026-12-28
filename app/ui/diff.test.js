// Copyright (c) 2026 Ryan Ven
// SPDX-License-Identifier: Apache-2.0

// Run with: node --test app/ui/diff.test.js
const test = require('node:test'), assert = require('node:assert/strict'), Diff = require('./diff.js');

test('compares two versions of a file', () => {
  assert.deepEqual(Diff.compare('a\nb\nc\n', 'a\nB\nc\n'), [[' ', 1, 'a'], ['-', 2, 'b'], ['+', 2, 'B'], [' ', 3, 'c']]);
  assert.deepEqual(Diff.compare('', 'x\ny'), [['+', 1, 'x'], ['+', 2, 'y']]);
  const long = Array.from({ length: 40 }, (_, n) => `line ${n}`), changed = long.with(20, 'new');
  assert.equal(Diff.compare(long.join('\n'), changed.join('\n')).length, 8);
  const twoHunks = long.with(0, 'top').with(39, 'bottom');
  assert.ok(Diff.compare(long.join('\n'), twoHunks.join('\n')).some(row => row[1] === '…'));
});

test('splits a patch into files', () => {
  const found = Diff.files('diff --git a/a b.py b/a b.py\nindex 1..2 100644\n--- a/a b.py\t\n+++ b/a b.py\t\n@@ -1,2 +1,2 @@\n one\n-two\n+TWO\n\\ No newline at end of file\ndiff --git a/x.bin b/x.bin\nnew file mode 100644\nBinary files /dev/null and b/x.bin differ\ndiff --git a/gone.txt b/gone.txt\ndeleted file mode 100644\n--- a/gone.txt\n+++ /dev/null\n@@ -1 +0,0 @@\n-old\n');
  assert.deepEqual(found[0], { name: 'a b.py', note: '', rows: [[' ', 1, 'one'], ['-', 2, 'two'], ['+', 2, 'TWO']] });
  assert.deepEqual([found[1].name, found[1].rows], ['x.bin', []]);
  assert.deepEqual([found[2].name, found[2].note], ['gone.txt', 'Deleted']);
});

test('text inside a file cannot pass for another file', () => {
  const [file, ...rest] = Diff.files('diff --git a/q b/q\n--- a/q\n+++ b/q\n@@ -1 +1,3 @@\n x\n+diff --git a/z b/z\n+++ b/fake\n');
  assert.equal(rest.length, 0);
  assert.equal(file.name, 'q');
  assert.deepEqual(file.rows.slice(1).map(row => row[2]), ['diff --git a/z b/z', '++ b/fake']);
});

test('reads what each agent asks to do', () => {
  assert.equal(Diff.proposed('Bash', { command: 'ls' }), null);
  assert.deepEqual(Diff.proposed('Write', { content: 'x' })[0].rows, [['+', 1, 'x']]);
  assert.deepEqual(Diff.proposed('Edit', { changes: [{ path: 'a', kind: 'update', diff: '@@ -2 +2 @@\n-b\n+B' }] })[0], { name: 'a', rows: [['-', 2, 'b'], ['+', 2, 'B']] });
  assert.equal(Diff.proposed('Edit', { edits: [{ path: 'a', old: '', new: 'x' }] })[0].name, 'a');
});
