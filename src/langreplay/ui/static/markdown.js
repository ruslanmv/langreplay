// A small Markdown renderer for the shipped documentation. It builds DOM nodes and never sets HTML, so text
// in a page is always text. Covered: headings, paragraphs, lists, fenced code, tables, block quotes, inline code,
// bold, italics and links. Links to another page of the docs stay inside the app; links outside it open a tab.

import { h } from './dom.js';

const INLINE = /(`[^`]+`)|(\*\*[^*]+\*\*)|(\[[^\]]+\]\([^)\s]+\))|(<https?:\/\/[^>\s]+>)|(\*[^*\s][^*]*\*)/g;

export function render(markdown, pageFor) {
  const root = document.createDocumentFragment();
  const lines = markdown.replace(/\r\n/g, '\n').split('\n');
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (!line.trim()) { i++; continue; }
    const fence = line.match(/^```/);
    if (fence) {
      const code = [];
      i++;
      while (i < lines.length && !lines[i].startsWith('```')) code.push(lines[i++]);
      i++;
      root.append(h('pre', {}, h('code', {}, code.join('\n'))));
      continue;
    }
    const heading = line.match(/^(#{1,4})\s+(.*)$/);
    if (heading) {
      const level = heading[1].length;
      const el = h(`h${level}`, { id: slug(heading[2]) });
      inline(el, heading[2], pageFor);
      root.append(el);
      i++;
      continue;
    }
    if (line.trimStart().startsWith('|') && i + 1 < lines.length && /^\s*\|?\s*:?-{2,}/.test(lines[i + 1])) {
      const rows = [];
      while (i < lines.length && lines[i].trimStart().startsWith('|')) rows.push(lines[i++]);
      root.append(tableOf(rows, pageFor));
      continue;
    }
    if (/^\s*([-*]|\d+\.)\s+/.test(line)) {
      const ordered = /^\s*\d+\./.test(line);
      const list = h(ordered ? 'ol' : 'ul');
      let item = null;
      while (i < lines.length && (/^\s*([-*]|\d+\.)\s+/.test(lines[i]) || (/^\s{2,}\S/.test(lines[i]) && item))) {
        const m = lines[i].match(/^\s*([-*]|\d+\.)\s+(.*)$/);
        if (m && !/^\s{2,}/.test(lines[i])) {
          item = h('li');
          inline(item, m[2], pageFor);
          list.append(item);
        } else if (m) {
          inline(item, ' ' + m[2], pageFor);
        } else {
          inline(item, ' ' + lines[i].trim(), pageFor);
        }
        i++;
      }
      root.append(list);
      continue;
    }
    if (line.startsWith('>')) {
      const quote = [];
      while (i < lines.length && lines[i].startsWith('>')) quote.push(lines[i++].replace(/^>\s?/, ''));
      const el = h('blockquote');
      inline(el, quote.join(' '), pageFor);
      root.append(el);
      continue;
    }
    const para = [];
    while (i < lines.length && lines[i].trim() && !/^(#{1,4}\s|```|>|\s*([-*]|\d+\.)\s|\s*\|)/.test(lines[i])) para.push(lines[i++].trim());
    if (!para.length) { para.push(line.trim()); i++; }
    const p = h('p');
    inline(p, para.join(' '), pageFor);
    root.append(p);
  }
  return root;
}

function slug(text) {
  return text.toLowerCase().replace(/[^\w\s-]/g, '').trim().replace(/\s+/g, '-');
}

function tableOf(rows, pageFor) {
  const cells = (row) => row.replace(/\\\|/g, '\u0000').trim().replace(/^\||\|$/g, '').split('|').map((c) => c.replace(/\u0000/g, '|').trim());
  const head = cells(rows[0]);
  const body = rows.slice(2).map(cells);
  const cell = (tag, text) => { const el = h(tag); inline(el, text, pageFor); return el; };
  return h('table', {}, h('thead', {}, h('tr', {}, head.map((c) => cell('th', c)))),
    h('tbody', {}, body.map((r) => h('tr', {}, r.map((c) => cell('td', c))))));
}

function inline(el, text, pageFor) {
  let last = 0;
  for (const m of text.matchAll(INLINE)) {
    if (m.index > last) el.append(text.slice(last, m.index));
    const token = m[0];
    if (m[1]) el.append(h('code', {}, token.slice(1, -1)));
    else if (m[2]) { const b = h('strong'); inline(b, token.slice(2, -2), pageFor); el.append(b); }
    else if (m[3]) {
      const [, label, url] = token.match(/^\[([^\]]+)\]\(([^)\s]+)\)$/);
      el.append(link(label, url, pageFor));
    } else if (m[4]) el.append(link(token.slice(1, -1), token.slice(1, -1), pageFor));
    else if (m[5]) { const e = h('em'); inline(e, token.slice(1, -1), pageFor); el.append(e); }
    last = m.index + token.length;
  }
  if (last < text.length) el.append(text.slice(last));
}

function link(label, url, pageFor) {
  if (/^https?:\/\//.test(url)) return h('a', { href: url, target: '_blank', rel: 'noopener noreferrer' }, label);
  const page = pageFor(url);
  if (page) return h('a', { href: `#/docs/${page}` }, label);
  return h('span', { title: url }, label);   // a file of the repository: shown, not linked
}
