// Copyright (c) 2026 Ryan Ven
// SPDX-License-Identifier: Apache-2.0

// Run with: node --test app/ui/text.test.js
const test = require('node:test'), assert = require('node:assert/strict'), Text = require('./text.js');
const esc = text => String(text).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const html = text => Text.html(text, esc);

test('shows ordinary formatting', () => {
  assert.equal(html('# Hi\n\nOne *two* **three** `a*b*`\nfour'), '<h3>Hi</h3><p>One <i>two</i> <b>three</b> <code>a*b*</code><br>four</p>');
  assert.equal(html('- a\n- b\n  - c\n1. d\n2. e'), '<ul><li>a</li><li>b<ul><li>c</li></ul></li></ul><ol><li>d</li><li>e</li></ol>');
  assert.equal(html('- [x] done\n- [ ] not'), '<ul><li>☑ done</li><li>☐ not</li></ul>');
  assert.equal(html('| a | b |\n|---|--:|\n| 1 | `x` |'), '<div class="table" tabindex="0"><table><thead><tr><th>a</th><th class="end">b</th></tr></thead><tbody><tr><td>1</td><td class="end"><code>x</code></td></tr></tbody></table></div>');
  assert.equal(html('> a\n> b\n\n---'), '<blockquote><p>a<br>b</p></blockquote><hr>');
  assert.match(html('```js\nif (a < b) {}\n# not a heading\n```\nafter'), /<pre tabindex="0"><code>if \(a &lt; b\) \{\}\n# not a heading<\/code><\/pre><\/div><p>after<\/p>$/);
  assert.equal(html('snake_case_name and 2 * 3 * 4'), '<p>snake_case_name and 2 * 3 * 4</p>');
});

test('links only go to https, and show where', () => {
  assert.equal(html('[docs](https://a.example/x?y=1)'), '<p><button type="button" class="link" data-link="https://a.example/x?y=1" title="https://a.example/x?y=1">docs</button></p>');
  assert.match(html('See https://a.example/b.'), /data-link="https:\/\/a\.example\/b" .*<\/button>\.<\/p>$/);
  for (const bad of ['javascript:alert(1)', 'http://a.example', 'file:///c:/x', 'https://a.example/"onclick=x', 'https://user@evil.example', 'data:text/html,x']) assert.doesNotMatch(html(`[a](${bad})`), /data-link/, bad);
});

test('links to files are only names', () => {
  for (const file of ['file:///workspace/x/app.py', 'src/app.py', '/workspace/app.py:12', 'app.py#L3']) assert.equal(html(`[app.py](${file})`), '<p><code>app.py</code></p>', file);
  assert.equal(html('[x](javascript:alert)'), '<p>x (javascript:alert)</p>');
});

test('nothing an agent writes becomes part of the page', () => {
  const tricks = ['<img src=x onerror=alert(1)>', '**<script>x</script>**', '`<b>`', '[<b>x</b>](https://a.example/<b>)', '| <i> |\n|---|\n| <img src=x> |', '# <svg onload=x>', '- <a href=x>', '```\n</code></pre><script>\n```', '> <iframe>', '\ue0000\ue001<b>', '[a](https://a.example/" onmouseover="x)', "[a'b](https://a.example/'x)"];
  const allowed = /<\/?(?:p|br|b|i|s|code|pre|ul|ol|li|h[1-6]|hr|blockquote|table|thead|tbody|tr|th|td|div|button)(?: (?:class|tabindex|start|type|data-link|title|data-copy|aria-label)(?:="[^"<>]*")?)*>/g;
  for (const trick of tricks) assert.doesNotMatch(html(trick).replace(allowed, ''), /[<>]/, trick);
});

test('odd or huge text is quick and safe', () => {
  const began = performance.now();
  for (const text of ['*'.repeat(20000), '['.repeat(20000), '`'.repeat(20000), '- '.repeat(9000), '|'.repeat(20000) + '\n' + '|-'.repeat(9000), '> '.repeat(5000), ' '.repeat(20000) + 'x', '_a'.repeat(9000), 'https://a.example/' + '('.repeat(9000), Array.from({ length: 200 }, (_, n) => ' '.repeat(n * 2) + '- x').join('\n')]) html(text);
  assert.ok(performance.now() - began < 3000, `${performance.now() - began} ms`);
  assert.equal(html('```\nnever closed'), '<div class="code"><button type="button" class="copy" data-copy aria-label="Copy this code">Copy</button><pre tabindex="0"><code>never closed</code></pre></div>');
});
