// Copyright (c) 2026 Ryan Ven
// SPDX-License-Identifier: Apache-2.0

// Turns what an agent writes into a page: headings, lists, tables, quotes, code and links. Every piece of its
// text goes through esc() before any formatting is added, and no address becomes a link unless it is https.
const Text = (() => {
  const LINK = /^https:\/\/[A-Za-z0-9.-]+(?::\d{1,5})?(?:[/?#][\x21\x23-\x26\x28-\x3b\x3d\x3f-\x5b\x5d\x5f\x61-\x7a\x7e]*)?$/;
  const link = (url, words) => `<button type="button" class="link" data-link="${url}" title="${url}">${words}</button>`;

  // One line of words. Code, links and bare addresses are lifted out first, so nothing inside them is formatted.
  function line(text, esc) {
    const kept = [], keep = html => `\ue000${kept.push(html) - 1}\ue001`;
    let out = String(text).replace(/[\ue000\ue001]/g, '')
      .replace(/(`+)(.+?)\1(?!`)/g, (all, marks, code) => keep(`<code>${esc(code.replace(/^ (.+) $/, '$1'))}</code>`))
      .replace(/!?\[([^\]\n]{1,300})\]\(\s*<?([^\s()<>]+(?:\([^\s()<>]*\)[^\s()<>]*)*)>?(?:\s+"[^"]*")?\s*\)/g, (all, words, url) => keep(LINK.test(url) ? link(esc(url), esc(words)) : /^(?:file:|\/|\.|[\w.-]+(?:\/|\.\w+(?:[#:]|$)))/.test(url) && !/^[a-z]+:(?!\/\/\/)/i.test(url.replace(/^file:/, '')) ? `<code>${esc(words)}</code>` : esc(`${words} (${url})`)))
      .replace(/https:\/\/[^\s<>"'`|\ue000\ue001]+/g, url => {
        const end = /[.,;:!?)\]*_]+$/.exec(url)?.[0] ?? '', closes = end.startsWith(')') && url.includes('(') ? 1 : 0, clean = url.slice(0, url.length - end.length + closes);
        return LINK.test(clean) ? keep(link(esc(clean), esc(clean))) + end.slice(closes) : url;
      });
    out = esc(out)
      .replace(/\*\*(?=\S)(.+?\S|\S)\*\*/g, '<b>$1</b>').replace(/(?<![\w_])__(?=\S)(.+?\S|\S)__(?![\w_])/g, '<b>$1</b>')
      .replace(/(?<![\w*])\*(?=[^\s*])([^*\n]*[^\s*])\*(?![\w*])/g, '<i>$1</i>').replace(/(?<![\w_])_(?=[^\s_])([^_\n]*[^\s_])_(?![\w_])/g, '<i>$1</i>')
      .replace(/~~(?=\S)(.+?)~~/g, '<s>$1</s>');
    return out.replace(/\ue000(\d+)\ue001/g, (all, n) => kept[n]);
  }

  const ITEM = /^(\s*)([-*+]|\d{1,9}[.)])\s+(.*)$/, FENCE = /^\s{0,3}(`{3,}|~{3,})\s*([\w+#.-]*)[^`]*$/, RULE = /^\s{0,3}([-*_])(?:\s*\1){2,}\s*$/;
  const cells = row => row.trim().replace(/^\||\|$/g, '').split(/(?<!\\)\|/).map(cell => cell.trim().replace(/\\\|/g, '|'));
  const isTable = (lines, at) => lines[at].includes('|') && /^\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*$/.test(lines[at + 1] ?? '') && (lines[at + 1].includes('|') || lines[at + 1].includes('-')) && cells(lines[at]).length === cells(lines[at + 1]).length;

  function list(lines, at, esc, depth) {
    const start = ITEM.exec(lines[at]), indent = start[1].length, numbered = /\d/.test(start[2]), items = [];
    while (at < lines.length) {
      const found = ITEM.exec(lines[at]);
      if (!found || found[1].length < indent || (found[1].length === indent && /\d/.test(found[2]) !== numbered)) break;
      if (found[1].length > indent + 1 && items.length) {
        if (depth > 5) { items.push(line(found[3], esc)); at++; continue; }
        const inner = list(lines, at, esc, depth + 1);
        items[items.length - 1] += inner.html;
        at = inner.at;
        continue;
      }
      const task = /^\[([ xX])\]\s+(.*)$/.exec(found[3]);
      let words = task ? `${task[1] === ' ' ? '☐' : '☑'} ${task[2]}` : found[3];
      at++;
      // Lines that go on under an item belong to it.
      while (at < lines.length && lines[at].trim() && /^\s{2,}/.test(lines[at]) && !ITEM.test(lines[at]) && !FENCE.test(lines[at])) words += `\n${lines[at++].trim()}`;
      items.push(words.split('\n').map(each => line(each, esc)).join('<br>'));
      if (at + 1 < lines.length && !lines[at].trim() && ITEM.exec(lines[at + 1])?.[1].length >= indent) at++;
    }
    const first = numbered ? parseInt(start[2], 10) : 1;
    return { at, html: `<${numbered ? 'ol' : 'ul'}${first > 1 ? ` start="${first}"` : ''}>${items.map(each => `<li>${each}</li>`).join('')}</${numbered ? 'ol' : 'ul'}>` };
  }

  function html(text, esc, depth = 0) {
    const lines = String(text).replace(/\r\n?/g, '\n').split('\n'), out = [];
    let words = [];
    const flush = () => { if (words.length) out.push(`<p>${words.map(each => line(each, esc)).join('<br>')}</p>`); words = []; };
    for (let at = 0; at < lines.length;) {
      const now = lines[at], fence = FENCE.exec(now), head = /^\s{0,3}(#{1,6})\s+(.*?)\s*#*\s*$/.exec(now);
      if (fence) {
        flush();
        const code = [];
        for (at++; at < lines.length && !(lines[at].trim().startsWith(fence[1]) && !lines[at].trim().slice(fence[1].length).replace(new RegExp(fence[1][0], 'g'), '').trim()); at++) code.push(lines[at]);
        at++;
        out.push(`<div class="code"><button type="button" class="copy" data-copy aria-label="Copy this code">Copy</button><pre tabindex="0"><code>${esc(code.join('\n'))}</code></pre></div>`);
      } else if (!now.trim()) { flush(); at++; }
      else if (head) { flush(); const size = Math.min(6, head[1].length + 2); out.push(`<h${size}>${line(head[2], esc)}</h${size}>`); at++; }
      else if (RULE.test(now)) { flush(); out.push('<hr>'); at++; }
      else if (/^\s{0,3}>/.test(now) && depth < 4) {
        flush();
        const inner = [];
        while (at < lines.length && /^\s{0,3}>/.test(lines[at])) inner.push(lines[at++].replace(/^\s{0,3}> ?/, ''));
        out.push(`<blockquote>${html(inner.join('\n'), esc, depth + 1)}</blockquote>`);
      } else if (isTable(lines, at)) {
        flush();
        const names = cells(now), sides = cells(lines[at + 1]).map(cell => cell.endsWith(':') ? cell.startsWith(':') ? 'mid' : 'end' : ''), rows = [];
        for (at += 2; at < lines.length && lines[at].includes('|') && lines[at].trim(); at++) rows.push(cells(lines[at]));
        const row = (tag, found) => `<tr>${names.map((_, n) => `<${tag}${sides[n] ? ` class="${sides[n]}"` : ''}>${line(found[n] ?? '', esc)}</${tag}>`).join('')}</tr>`;
        out.push(`<div class="table" tabindex="0"><table><thead>${row('th', names)}</thead><tbody>${rows.map(found => row('td', found)).join('')}</tbody></table></div>`);
      } else if (ITEM.test(now)) { flush(); const found = list(lines, at, esc, 0); out.push(found.html); at = found.at; }
      else { words.push(now.trim()); at++; }
    }
    flush();
    return out.join('');
  }
  return { html, line, isLink: url => LINK.test(url) };
})();
if (typeof module !== 'undefined') module.exports = Text;
