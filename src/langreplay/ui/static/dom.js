// Small DOM helpers. Everything the server sends is put into the page as text, never as HTML.

export function h(tag, attrs, ...children) {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value === null || value === undefined || value === false) continue;
    if (key === 'class') el.className = value;
    else if (key === 'text') el.textContent = value;
    else if (key.startsWith('on') && typeof value === 'function') el.addEventListener(key.slice(2), value);
    else el.setAttribute(key, value === true ? '' : String(value));
  }
  append(el, children);
  return el;
}

export function append(el, children) {
  for (const child of children.flat(Infinity)) {
    if (child === null || child === undefined || child === false) continue;
    el.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return el;
}

/** A label from the server: {text, tone}. */
export function chip(label, extraClass) {
  if (!label) return null;
  const tone = label.tone || 'none';
  return h('span', { class: `chip ${tone}${extraClass ? ' ' + extraClass : ''}`, title: label.title || null }, label.text);
}

export function status(value) {
  if (!value) return h('span', { class: 'chip none' }, 'not run');
  const words = { pass: 'pass', fail: 'fail', not_evaluated: 'not evaluated' };
  const tone = { pass: 'pass', fail: 'fail', not_evaluated: 'none' }[value.status] || 'none';
  return h('span', { class: `chip ${tone}`, title: value.detail || null }, words[value.status] || value.status);
}

export function mono(text, extra) {
  return h('span', { class: 'mono' + (extra ? ' ' + extra : '') }, text);
}

export function clip(text, n = 140) {
  const s = String(text ?? '').replace(/\s+/g, ' ').trim();
  return s.length <= n ? s : s.slice(0, n - 1) + '…';
}

export function compact(value, n = 120) {
  if (value === null || value === undefined) return '';
  return clip(typeof value === 'string' ? value : JSON.stringify(value), n);
}

const DAY = 86400000;
export function when(iso) {
  if (!iso) return '—';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  const now = new Date();
  const time = d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
  const start = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
  if (d.getTime() >= start) return `today ${time}`;
  if (d.getTime() >= start - DAY) return `yesterday ${time}`;
  return d.toLocaleDateString([], { day: 'numeric', month: 'short', year: d.getFullYear() === now.getFullYear() ? undefined : 'numeric' }) + ` ${time}`;
}

export function copyCommand(command) {
  const button = h('button', { type: 'button', title: 'Copy to the clipboard' }, 'Copy');
  button.addEventListener('click', async () => {
    try {
      await navigator.clipboard.writeText(command);
      button.textContent = 'Copied';
    } catch {
      button.textContent = 'Select and copy';
    }
    setTimeout(() => { button.textContent = 'Copy'; }, 1600);
  });
  return h('span', { class: 'cmd' }, h('code', {}, command), button);
}

export function empty(title, text, command) {
  return h('div', { class: 'empty' }, h('b', {}, title), text ? h('div', {}, text) : null,
    command ? h('div', { style: 'margin-top:10px' }, copyCommand(command)) : null);
}

export function errorCard(message) {
  return h('div', { class: 'error', role: 'alert' }, h('b', {}, 'This could not be loaded. '), message);
}

export function table(headers, rows) {
  return h('div', { class: 'table-scroll', tabindex: '0', role: 'region', 'aria-label': headers.filter(Boolean).join(', ') || 'Data table' },
    h('table', {}, h('thead', {}, h('tr', {}, headers.map((x) => h('th', { scope: 'col' }, x)))), h('tbody', {}, rows)));
}

export function linkRow(href, cells) {
  const tr = h('tr', { class: 'link', tabindex: '0' }, cells.map((c) => (c instanceof Node && c.tagName === 'TD' ? c : h('td', {}, c))));
  const go = () => { location.hash = href; };
  tr.addEventListener('click', (e) => { if (!e.target.closest('a,button')) go(); });
  tr.addEventListener('keydown', (e) => { if (e.key === 'Enter') go(); });
  return tr;
}
