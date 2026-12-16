// LangReplay UI, read-only. Every number, label, level and sentence comes from the server (ui/views.py); this file
// only lays them out. Addresses: #/cases, #/cases/<id>?run=<run>, #/runs, #/runs/<id>, #/traces/<id>, #/builds,
// #/docs/<page>, #/flow?node=<step> (Flow Studio, in flow.js).

import { h, chip, status, mono, clip, compact, when, copyCommand, empty, errorCard, table, linkRow } from './dom.js';
import { render as markdown } from './markdown.js';
import { flowView } from './flow.js';

const main = document.getElementById('main');
const nav = document.getElementById('nav');
const overlayRoot = document.getElementById('overlay-root');
const state = { project: null, docs: null };

// -- data -----------------------------------------------------------------------------------------------------------
async function api(path) {
  const res = await fetch(path, { headers: { Accept: 'application/json' } });
  const body = await res.json().catch(() => ({ error: `HTTP ${res.status}` }));
  if (!res.ok) throw new Error(body.error || `HTTP ${res.status}`);
  return body;
}

// The only writes: repair actions and Flow Studio's connection. They carry this session's token in a header another site cannot send.
async function post(path, payload) {
  const res = await fetch(path, { method: 'POST', headers: { 'Content-Type': 'application/json', Accept: 'application/json', 'X-LangReplay-Token': state.session.token },
    body: JSON.stringify(payload || {}) });
  const body = await res.json().catch(() => ({ error: `HTTP ${res.status}` }));
  if (!res.ok) throw new Error(body.error || `HTTP ${res.status}`);
  return body;
}

// -- theme (a per-viewer convenience: kept in this browser only) ---------------------------------------------------
const THEMES = ['system', 'dark', 'light'];
function storedTheme() {
  try { return localStorage.getItem('langreplay.theme') || 'system'; } catch { return 'system'; }
}
function applyTheme(choice) {
  const dark = choice === 'dark' || (choice === 'system' && !matchMedia('(prefers-color-scheme: light)').matches);
  document.documentElement.dataset.theme = dark ? 'dark' : 'light';
}
function cycleTheme() {
  const next = THEMES[(THEMES.indexOf(storedTheme()) + 1) % THEMES.length];
  try { localStorage.setItem('langreplay.theme', next); } catch { /* private window: the choice lasts this page */ }
  applyTheme(next);
  return next;
}
applyTheme(storedTheme());
matchMedia('(prefers-color-scheme: light)').addEventListener('change', () => applyTheme(storedTheme()));

// Presentation preference only: no server settings, entitlement checks or account changes.
let layoutChoice = 'classic';
try {
  if (localStorage.getItem('langreplay.layout') === 'premium') layoutChoice = 'premium';
} catch { /* storage unavailable */ }
function setLayout(choice) {
  layoutChoice = choice === 'premium' ? 'premium' : 'classic';
  document.documentElement.dataset.layout = layoutChoice;
  try { localStorage.setItem('langreplay.layout', layoutChoice); } catch { /* this page still remembers it */ }
}
setLayout(layoutChoice);
function layoutWord() { return layoutChoice === 'premium' ? 'Premium' : 'Classic'; }

// -- the shell ------------------------------------------------------------------------------------------------------
function renderNav(active) {
  const p = state.project;
  const item = (href, label, count, key) => h('a', { class: `item${active === key ? ' on' : ''}`, href, 'aria-current': active === key ? 'page' : null }, label, count !== undefined ? h('span', {}, count) : null);
  const menu = h('div', { class: 'menu hide', role: 'menu', id: 'menu', 'aria-label': 'Account' },
    h('div', { class: 'mhead' }, h('b', {}, p.user.name), h('small', {}, `from ${p.user.source}`)),
    menuItem('◇', 'Appearance', layoutWord(), (btn) => { setLayout(layoutChoice === 'classic' ? 'premium' : 'classic'); btn.querySelector('.mval').textContent = layoutWord(); }),
    menuItem('◐', 'Theme', themeWord(storedTheme()), (btn) => { btn.querySelector('.mval').textContent = themeWord(cycleTheme()); }),
    menuItem('⌨', 'Keyboard shortcuts', '?', () => { closeMenu(); shortcutsDialog(); }),
    menuItem('▤', 'Documentation', '', () => { closeMenu(); location.hash = '#/docs/overview'; }),
    menuItem('ⓘ', 'About', p.version, () => { closeMenu(); aboutDialog(); }));
  const account = h('button', { class: 'account', type: 'button', 'aria-haspopup': 'menu', 'aria-expanded': 'false', 'aria-label': 'Account and appearance', onclick: toggleMenu },
    h('span', { class: 'avatar' }, p.user.initials), h('span', { class: 'who' }, h('b', {}, p.user.name), h('small', {}, `from ${p.user.source}`)),
    h('span', { class: 'muted' }, '⋯'));
  nav.replaceChildren(
    h('div', { class: 'brand' }, 'LangReplay', h('small', { title: p.root }, `${p.name} · local`)),
    h('div', { class: 'navlinks' }, h('div', { class: 'group' }, 'Work'),
    item('#/flow', 'Flow Studio', undefined, 'flow'),
    item('#/cases', 'Cases', p.counts.cases, 'cases'),
    item('#/runs', 'Runs', p.counts.runs, 'runs'),
    h('div', { class: 'group' }, 'System'),
    item('#/builds', 'Builds', undefined, 'builds')),
    h('div', { class: 'foot' },
      h('div', { class: 'status' }, `${state.session.repair.enabled ? 'repair on' : 'read-only'} · ${p.counts.traces} traces stored`),
      item('#/docs/overview', 'Documentation', undefined, 'docs'),
      account, menu));
}
function themeWord(t) { return { system: 'System', dark: 'Dark', light: 'Light' }[t]; }
function menuItem(icon, label, value, onClick) {
  const btn = h('button', { type: 'button', role: 'menuitem' }, h('span', { class: 'ico' }, icon), label, h('span', { class: 'mval' }, value));
  btn.addEventListener('click', (e) => { e.stopPropagation(); onClick(btn); });
  return btn;
}
function toggleMenu(e) {
  e.stopPropagation();
  const menu = document.getElementById('menu');
  const open = menu.classList.contains('hide');
  menu.classList.toggle('hide', !open);
  e.currentTarget.setAttribute('aria-expanded', String(open));
}
function closeMenu() {
  const menu = document.getElementById('menu');
  if (menu) menu.classList.add('hide');
  const account = nav.querySelector('.account');
  if (account) account.setAttribute('aria-expanded', 'false');
}
document.addEventListener('click', (e) => { if (!(e.target instanceof Element) || !e.target.closest('#menu')) closeMenu(); });

function dialog(title, ...body) {
  const close = () => overlayRoot.replaceChildren();
  const box = h('div', { class: 'overlay fade', onclick: (e) => { if (e.target === box) close(); } },
    h('div', { class: 'dialog', role: 'dialog', 'aria-modal': 'true', 'aria-label': title },
      h('header', {}, title, h('button', { type: 'button', 'aria-label': 'Close', onclick: close }, '×')),
      h('div', { class: 'body' }, body)));
  overlayRoot.replaceChildren(box);
  box.querySelector('button').focus();
}
function shortcutsDialog() {
  const row = (label, keys) => h('div', { class: 'srow' }, h('div', { class: 'l' }, label), keys.map((k) => h('kbd', {}, k)));
  dialog('Keyboard shortcuts', row('Flow Studio', ['g', 'f']), row('Cases', ['g', 'c']), row('Runs', ['g', 'r']), row('Builds', ['g', 'b']), row('Documentation', ['g', 'd']),
    row('Jump to the first divergence (on a case)', ['f']), row('Search the documentation', ['/']), row('These shortcuts', ['?']), row('Close', ['Esc']));
}
function aboutDialog() {
  const p = state.project;
  const row = (label, value) => h('div', { class: 'srow' }, h('div', { class: 'l' }, label), value);
  dialog('About', row('LangReplay', mono(p.version)), row('Project', h('span', { class: 'mono', title: p.root }, p.name)),
    row('Mode', state.session.repair.enabled ? 'read-only, except the repair actions of a case' : 'read-only: this release writes nothing'), row('Licence', 'Apache-2.0'));
}

// -- routing --------------------------------------------------------------------------------------------------------
function parseHash() {
  const raw = location.hash.replace(/^#\/?/, '');
  const [path, query] = raw.split('?');
  return { parts: path.split('/').filter(Boolean).map(decodeURIComponent), query: new URLSearchParams(query || '') };
}

async function route() {
  overlayRoot.replaceChildren();
  closeMenu();
  const { parts, query } = parseHash();
  const [section, id] = parts;
  if (!section) { location.replace(state.project.counts.cases ? '#/cases' : '#/runs'); return; }
  renderNav(section === 'traces' ? 'cases' : section);
  main.replaceChildren(h('div', { class: 'page' }, h('p', { class: 'muted' }, 'Loading…')));
  try {
    let view;
    if (section === 'cases' && id) view = await caseView(id, query.get('run'));
    else if (section === 'cases') view = await casesView();
    else if (section === 'runs' && id) view = await runView(id);
    else if (section === 'runs') view = await runsView();
    else if (section === 'traces' && id) view = await traceView(id);
    else if (section === 'builds') view = await buildsView();
    else if (section === 'docs') view = await docsView(id || 'overview', query.get('q'));
    else if (section === 'flow') view = await flowView({ api, post, top, page, query, reload: route });
    else view = page(top(h('b', {}, 'Not found')), errorCard(`There is no page at ${location.hash}.`));
    main.replaceChildren(view);
    main.scrollTop = 0;
  } catch (err) {
    main.replaceChildren(page(top(h('b', {}, 'Error')), errorCard(err.message)));
  }
}

function top(crumb, ...right) {
  return h('div', { class: 'top' }, h('span', { class: 'crumb' }, crumb), right.length ? h('div', { class: 'right' }, right) : null);
}
function page(topBar, ...content) {
  return h('section', { class: 'fade' }, topBar, h('div', { class: 'page' }, content));
}
function crumbs(...pieces) {
  return pieces.map((p, i) => [i ? ' / ' : '', p]);
}

// -- Cases ----------------------------------------------------------------------------------------------------------
async function casesView() {
  const data = await api('/api/cases');
  const intro = h('p', { class: 'sub' }, 'A fix case failed in production and must pass after the fix. A guard worked and must keep working. ',
    data.measured_on ? ['Claims are measured on run ', h('a', { href: `#/runs/${data.measured_on}` }, mono(data.measured_on)), '.'] : (data.note || ''));
  if (!data.cases.length) {
    return page(top(h('b', {}, 'Cases')), h('h1', {}, 'Cases'), intro,
      empty('No cases yet', 'A case points at an imported trace and says what a correct run must do.', 'langreplay case new <trace id>'));
  }
  const rows = data.cases.map((c) => linkRow(`#/cases/${encodeURIComponent(c.id)}`, [
    mono(c.id), c.role, c.title || h('span', { class: 'faint' }, '—'), chip(c.claim_label),
    `${c.approved} approved` + (c.proposed ? ` · ${c.proposed} proposed` : ''), mono(clip(c.trace, 24), 'muted')]));
  return page(top(h('b', {}, 'Cases')), h('h1', {}, 'Cases'), intro,
    h('div', { class: 'card' }, table(['Case', 'Role', 'Title', 'Claim', 'Criteria', 'Trace'], rows)));
}

// -- Case -----------------------------------------------------------------------------------------------------------
async function caseView(id, run) {
  const [c, repairs] = await Promise.all([api(`/api/cases/${encodeURIComponent(id)}` + (run ? `?run=${encodeURIComponent(run)}` : '')),
    api(`/api/repairs?case=${encodeURIComponent(id)}`)]);
  const runPicker = c.runs.length
    ? h('select', { 'aria-label': 'Run to compare with the original', onchange: (e) => { location.hash = `#/cases/${encodeURIComponent(c.id)}?run=${e.target.value}`; } },
      c.runs.map((r) => h('option', { value: r.id, selected: r.id === c.run ? true : null }, `${r.role} · run ${r.id} · ${r.target}`)))
    : h('span', { class: 'chip none' }, 'no run yet');
  const head = [
    h('div', { class: 'titlerow' }, h('h1', {}, c.title || c.id), h('span', { class: 'chip neutral' }, c.role),
      h('span', { class: 'chip', title: 'Values are masked. This release cannot reveal them.' }, 'masked'), chip(c.claim)),
    h('p', { class: 'sub' }, 'Case ', mono(c.id), ' · trace ', h('a', { href: `#/traces/${encodeURIComponent(c.trace)}` }, mono(clip(c.trace, 28))),
      c.run ? [' · compared with run ', h('a', { href: `#/runs/${c.run}` }, mono(c.run))] : ` · ${c.note}`),
  ];
  if (c.evidence === 'changed') head.push(h('div', { class: 'banner' }, '▲ The evidence changed since this case was written: its criteria were written against something else.'));
  const claimCard = c.role === 'fix' && c.ladder ? ladderCard(c) : guardCard(c);
  const body = h('div', { class: 'cols' }, comparisonCard(c), h('div', { class: 'stack' }, criteriaCard(c), c.role === 'fix' ? causeCard(c) : null, proofsCard(c)));
  const repair = c.role === 'fix' ? repairSection(c, repairs) : null;
  return page(top(crumbs(h('a', { href: '#/cases' }, 'Cases'), h('b', { class: 'mono' }, c.id)), h('span', { class: 'chip' }, 'original'), h('span', { class: 'muted' }, '⇄'), runPicker),
    head, claimCard, repair, body, commands(c.commands));
}

// -- repair: one button, one plan review, one activity thread, one verification summary -------------------------
const OPEN_STATES = new Set(['created', 'planning', 'plan_ready', 'approved', 'implementing', 'patch_ready', 'verifying']);
let repairTimer = null;

function repairSection(c, repairs) {
  clearTimeout(repairTimer);
  const holder = h('div', { style: 'margin-top:14px' });
  const attempts = repairs.attempts || [];
  const current = attempts[0];
  const approvedCriteria = c.criteria.some((x) => x.approved);
  const canPropose = repairs.enabled && approvedCriteria && !(current && OPEN_STATES.has(current.state));
  const propose = h('button', { type: 'button', class: 'primary', disabled: canPropose ? null : true,
    title: !repairs.enabled ? repairs.note : !approvedCriteria ? 'A fix can only be verified against approved criteria' : current && OPEN_STATES.has(current.state) ? 'An attempt is already open' : null,
    onclick: async (e) => {
      e.currentTarget.disabled = true;
      try { await post('/api/repairs', { case: c.id }); route(); } catch (err) { holder.replaceChildren(errorCard(err.message)); }
    } }, 'Propose a fix');
  if (!current) {
    holder.append(h('div', { class: 'card' }, h('header', {}, 'Repair', h('span', { class: 'right' }, propose)),
      h('div', { class: 'pad muted' }, repairs.enabled
        ? 'Propose a fix sends sanitized evidence to the repair service for a read-only plan. Nothing changes code until you approve the plan.'
        : repairs.note)));
    return holder;
  }
  holder.append(attemptCard(c, current, propose, attempts.length));
  if (current.actions.includes('refresh')) {
    repairTimer = setTimeout(async () => {
      if (!document.body.contains(holder)) return;
      try { await post(`/api/repairs/${current.id}/refresh`); route(); } catch (err) { holder.prepend(errorCard(err.message)); }
    }, 3000);
  }
  return holder;
}

function act(attempt, action, payload, holderButton) {
  return async () => {
    if (holderButton) holderButton.disabled = true;
    try { await post(`/api/repairs/${attempt.id}/${action}`, payload ? payload() : {}); } catch (err) { alertCard(err.message); }
    route();
  };
}

function alertCard(message) {
  dialog('This action was refused', h('p', {}, message));
}

function attemptCard(c, a, propose, count) {
  const actions = [];
  const button = (label, action, opts = {}) => {
    const b = h('button', { type: 'button', class: opts.primary ? 'primary' : null, title: opts.title || null });
    b.textContent = label;
    b.addEventListener('click', act(a, action, opts.payload, b));
    return b;
  };
  if (a.actions.includes('verify')) actions.push(button('Verify with LangReplay', 'verify', { primary: true, title: 'Replays the fix case and every guard on the patched build' }));
  if (a.actions.includes('draft_pr')) actions.push(button('Create draft PR', 'draft-pr', { primary: a.state === 'verified' }));
  if (a.actions.includes('retry')) actions.push(button('Try again', 'retry', { title: 'Another implementation, with your approval recorded' }));
  if (a.actions.includes('cancel')) actions.push(button('Cancel', 'cancel'));
  const body = [];
  if (a.state === 'planning' || a.state === 'implementing' || a.state === 'created' || a.state === 'approved') {
    body.push(h('div', { class: 'pad muted' }, a.state === 'planning' ? 'The repair service is preparing a read-only plan. No code is changed in this step.' : 'The coding worker is implementing the approved plan in a disposable workspace.', ' This page checks every 3 s.'));
  }
  if (a.plan) body.push(planReview(a, button));
  if (a.patch) body.push(patchBlock(a));
  if (a.verification) body.push(verificationSummary(a));
  if (a.pr) body.push(h('div', { class: 'pad', style: 'border-top:1px solid var(--border)' }, 'Draft pull request: ', h('a', { href: a.pr.url, target: '_blank', rel: 'noopener noreferrer' }, a.pr.url),
    h('span', { class: 'muted' }, ' · its status is GitHub\'s; the case\'s claim stays LangReplay\'s.')));
  if (a.errors.length) body.push(h('div', { class: 'pad', style: 'border-top:1px solid var(--border)' }, a.errors.map((e) => h('div', { class: 'chip fail', style: 'margin:2px 4px 2px 0;white-space:normal' }, `${e.step}: ${e.message}`))));
  body.push(activityThread(a));
  return h('div', { class: 'card' },
    h('header', {}, 'Repair', chip(a.label), h('span', { class: 'muted mono', style: 'font-weight:400' }, a.id),
      count > 1 ? h('span', { class: 'muted', style: 'font-weight:400' }, `· ${count} attempts`) : null,
      h('span', { class: 'right', style: 'display:flex;gap:8px' }, actions, OPEN_STATES.has(a.state) ? null : propose)),
    body);
}

function planReview(a, button) {
  const p = a.plan;
  const editable = a.state === 'plan_ready';
  const boxes = (p.files || []).map((f) => h('label', { style: 'display:flex;gap:8px;align-items:center;padding:2px 0' },
    h('input', { type: 'checkbox', checked: true, disabled: editable ? null : true, value: f }), mono(f)));
  const list = (title, items) => items && items.length ? h('div', { style: 'margin-top:8px' }, h('b', {}, title), h('ul', { style: 'margin:4px 0 0;padding-left:18px' }, items.map((x) => h('li', {}, x)))) : null;
  const scopeOf = () => boxes.map((b) => b.querySelector('input')).filter((i) => i.checked).map((i) => i.value);
  const approved = a.approvals.filter((x) => x.what === 'plan' || x.what === 'retry');
  return h('div', { class: 'pad', style: 'border-top:1px solid var(--border)' },
    h('div', { class: 'muted', style: 'font-size:11px;text-transform:uppercase;letter-spacing:.07em' }, 'Proposed plan',
      a.coder ? ` · ${a.coder.agent || 'coding agent'}${a.coder.model ? ' · ' + a.coder.model : ''}` : ''),
    h('div', { class: 'said', style: 'background:var(--said);border-radius:6px;padding:8px 10px;margin-top:6px' }, p.summary || '(no summary)'),
    h('div', { style: 'margin-top:8px' }, h('b', {}, editable ? 'Files the change may touch (uncheck to narrow)' : 'Files in scope'),
      h('div', {}, boxes.length ? boxes : h('span', { class: 'muted' }, 'none listed'))),
    list('Risks', p.risks), list('How it will be verified', p.verification),
    editable ? h('div', { style: 'display:flex;gap:8px;margin-top:10px' },
      button('Approve plan', 'approve', { primary: true, payload: () => ({ scope: scopeOf() }), title: 'Allows code changes inside the checked files only' }),
      button('Reject', 'reject')) : null,
    approved.length ? h('div', { class: 'muted', style: 'margin-top:8px' }, approved.map((x) => `${x.what === 'retry' ? 'Retry approved' : 'Approved'} by ${x.by} · ${when(x.at)} · scope ${x.scope.join(', ')}`).join(' — ')) : null);
}

function patchBlock(a) {
  const checks = a.static_checks || { status: 'not run' };
  const tone = checks.status === 'passed' ? 'pass' : checks.status === 'failed' ? 'fail' : 'none';
  const pre = h('pre', { class: 'json hide', style: 'border-top:1px solid var(--border)' }, a.patch_text || '');
  const toggle = h('button', { type: 'button' }, 'Show the patch');
  toggle.addEventListener('click', () => { pre.classList.toggle('hide'); toggle.textContent = pre.classList.contains('hide') ? 'Show the patch' : 'Hide the patch'; });
  return h('div', { style: 'border-top:1px solid var(--border)' },
    h('div', { class: 'pad', style: 'display:flex;gap:10px;align-items:center;flex-wrap:wrap' }, h('b', {}, 'Candidate patch'),
      a.changed_files.map((f) => mono(f)), a.patch.branch ? h('span', { class: 'muted' }, `branch ${a.patch.branch}`) : null,
      h('span', {}, 'Static checks ', h('span', { class: `chip ${tone}` }, checks.status), checks.detail ? h('span', { class: 'muted' }, ` ${checks.detail}`) : null),
      h('span', { style: 'margin-left:auto' }, toggle)), pre);
}

function verificationSummary(a) {
  const v = a.verification;
  const ran = (v.execution || {}).ran || {};
  const quality = { verified: { text: 'Verified', tone: 'pass' }, not_fixed: { text: 'Not fixed', tone: 'fail' }, not_verified: { text: 'Not verified', tone: 'none' } }[v.quality] || { text: v.quality, tone: 'none' };
  const runLink = v.run ? h('a', { href: `#/cases/${encodeURIComponent(a.case)}?run=${v.run}` }, mono(v.run)) : '—';
  return h('div', { style: 'border-top:1px solid var(--border)' },
    h('div', { class: 'three' },
      h('div', {}, h('label', {}, 'Execution'), `${ran.total ?? 0} replayed · replied ${ran.replied ?? 0} · handed off ${ran.handed_off ?? 0} · failed to run ${ran.failed ?? 0}`),
      h('div', {}, h('label', {}, 'Answer quality (approved criteria)'), chip(quality), h('div', { class: 'muted' }, v.reason)),
      h('div', {}, h('label', {}, 'Guards'), v.guards ? `${v.guards.passing} of ${v.guards.total} pass` + (v.guards.regressed.length ? ` · regressed: ${v.guards.regressed.join(', ')}` : '') : '—')),
    h('div', { class: 'notes' }, 'Replay run ', runLink, ' on ', mono(v.target || '—'), ` (${v.environment || '—'})`,
      v.limitations && v.limitations.length ? h('ul', {}, v.limitations.map((x) => h('li', {}, x))) : null));
}

function activityThread(a) {
  const events = a.events || [];
  const line = (e) => {
    const d = e.data || {};
    const what = e.kind === 'state' ? `${d.from} → ${d.to}` : e.kind === 'service' ? d.message : e.kind === 'error' ? `${d.step}: ${d.message}` : e.kind;
    const extra = [d.note, d.error ? `${d.error.step}: ${d.error.message}` : null, d.approval ? `${d.approval.what} approved by ${d.approval.by}` : null].filter(Boolean).join(' · ');
    return h('div', { style: 'display:grid;grid-template-columns:120px 110px minmax(0,1fr);gap:10px;padding:3px 0' },
      h('span', { class: 'muted' }, when(e.at)), h('span', { class: 'mono muted' }, e.actor), h('span', {}, what, extra ? h('span', { class: 'muted' }, ` · ${extra}`) : null));
  };
  const details = h('details', { class: 'pad', style: 'border-top:1px solid var(--border)' },
    h('summary', { style: 'cursor:pointer' }, `Activity · ${events.length} event${events.length === 1 ? '' : 's'} · `,
      a.trail_intact === false ? h('span', { class: 'chip fail' }, 'audit trail altered') : h('span', { class: 'muted' }, 'audit trail intact')),
    h('div', { style: 'margin-top:6px;font-size:12px' }, events.map(line)));
  if (OPEN_STATES.has(a.state)) details.open = true;
  return details;
}

function ladderCard(c) {
  const rungs = c.ladder.map((r) => h('div', { class: `rung ${r.state}`, role: 'listitem' },
    h('i', {}, r.state === 'reached' ? '✓' : r.state === 'unmeasured' ? '–' : ''), h('b', {}, r.label), h('small', {}, r.caption)));
  return h('div', { class: 'card' }, h('div', { class: 'ladder', role: 'list', 'aria-label': 'Claim ladder' }, rungs), threeStatements(c),
    c.notes.length ? h('div', { class: 'notes' }, 'What is missing', h('ul', {}, c.notes.map((n) => h('li', {}, n)))) : null);
}

function guardCard(c) {
  return h('div', { class: 'card' },
    h('div', { class: 'state' }, h('b', {}, c.role === 'guard' ? 'Guard' : 'Claim'), chip(c.claim), h('span', { class: 'muted' }, c.measured ? '' : c.note || '')),
    threeStatements(c), c.notes.length ? h('div', { class: 'notes' }, h('ul', {}, c.notes.map((n) => h('li', {}, n)))) : null);
}

function threeStatements(c) {
  const s = c.statements;
  const cell = (label, value) => h('div', {}, h('label', {}, label), value.tone === 'pass' || value.tone === 'fail' || value.tone === 'none' ? chip(value) : value.text);
  return h('div', { class: 'three' }, cell('Behaviour', s.behaviour), cell('Reliability', s.reliability), cell('Quality', s.quality));
}

const MARK = { same: '=', changed: '~', added: '+', removed: '−', uncertain: '?' };
const CONFIDENCE = {
  'arguments-changed': (r) => `matched as the only ${r.name} on each side`,
  uncertain: () => 'matched in order, without certainty',
  'by-position': () => 'matched by position only: treat as uncertain',
};

function comparisonCard(c) {
  const comp = c.comparison;
  const card = h('div', { class: 'card' });
  if (!comp) {
    card.append(h('header', {}, 'Comparison'), h('div', { class: 'pad' }, empty('Nothing to compare yet', c.note || 'This case has not been replayed.', 'langreplay replay --target <name>')));
    return card;
  }
  const al = comp.alignment;
  const tabs = { steps: stepsPane(al, c), answer: answerPane(c), raw: rawPane(c) };
  const holder = h('div', {}, tabs.steps);
  const buttons = Object.keys(tabs).map((key, i) => h('button', { type: 'button', class: i === 0 ? 'on' : null, onclick: (e) => {
    holder.replaceChildren(tabs[key]);
    e.currentTarget.parentElement.querySelectorAll('button').forEach((b) => b.classList.toggle('on', b === e.currentTarget));
  } }, { steps: 'Steps', answer: 'Answer', raw: 'Raw' }[key]));
  const s = al ? al.summary : null;
  const summary = s ? `${s.same} same · ${s.changed} changed · ${s.added} added · ${s.removed} removed · ${s.uncertain} uncertain` : 'steps not recorded';
  card.append(h('header', {}, h('div', { class: 'tabs' }, buttons), h('span', { class: 'right muted' }, summary),
    al && al.first_divergence !== null ? h('button', { type: 'button', onclick: jumpToDivergence }, 'First divergence ', h('kbd', {}, 'f')) : null), holder);
  if (s && s.tool_drift) card.append(h('div', { class: 'banner', style: 'margin:0;border-radius:0' }, `▲ ${s.tool_drift} call${s.tool_drift === 1 ? '' : 's'} answered differently for the same arguments: the data behind the tool may have changed, not the build.`));
  return card;
}

function jumpToDivergence() {
  const el = main.querySelector('.drow.first');
  if (el) { el.scrollIntoView({ block: 'center', behavior: 'smooth' }); el.focus({ preventScroll: true }); }
}

function stepsPane(al, c) {
  if (!al) return h('div', { class: 'pad muted' }, `The candidate's steps were not recorded (${c.comparison.candidate.steps}). The answer can still be compared.`);
  const wrap = h('div', { class: 'step-comparison' }, h('div', { class: 'diffhead' }, h('span', {}, 'Original'), h('span'), h('span', {}, `Candidate · run ${c.run}`)));
  let same = [];
  const flush = () => {
    if (!same.length) return;
    const rows = same;
    same = [];
    const names = [...new Set(rows.map((r) => r.name))].slice(0, 4).join(', ');
    const fold = h('button', { type: 'button', class: 'fold' }, `${rows.length} same step${rows.length === 1 ? '' : 's'} · ${names}`);
    fold.addEventListener('click', () => fold.replaceWith(...rows.map((r) => stepRow(r, al))));
    wrap.append(fold);
  };
  for (const r of al.rows) {
    if (r.verdict === 'same' && r.index !== al.first_divergence) { same.push(r); continue; }
    flush();
    wrap.append(stepRow(r, al));
  }
  flush();
  return wrap;
}

function stepCell(side, r) {
  if (!side) return h('div', { class: 'empty-side' });
  const parts = [h('span', { class: 'k' }, r.kind), r.kind === 'turn' ? ['asks ', mono((side.asks || []).join(', ') || 'nothing')] : mono(r.name)];
  if (side.args !== undefined && r.kind !== 'turn') parts.push(' ', mono(compact(side.args, 110), 'muted'));
  if (side.text) parts.push(h('span', { class: 'said' }, `“${clip(side.text, 160)}”`));
  if (side.status && side.status !== 'ok') parts.push(' ', h('span', { class: 'chip fail' }, side.status));
  return h('div', {}, parts);
}

function stepRow(r, al) {
  const first = r.index === al.first_divergence;
  const why = [];
  if (r.verdict === 'added') why.push('only the candidate has this step');
  if (r.verdict === 'removed') why.push('only the original has this step');
  if (r.changes.length) why.push(`${r.changes.join(' and ')} changed`);
  if (CONFIDENCE[r.confidence]) why.push(CONFIDENCE[r.confidence](r));
  if (r.drift) why.push('same call, different answer: the data may have changed');
  if (first) why.unshift('first divergence');
  const original = stepCell(r.original, r);
  original.classList.add('original-side');
  original.prepend(h('span', { class: 'side-label' }, 'Original'));
  const candidate = stepCell(r.candidate, r);
  candidate.classList.add('candidate-side');
  candidate.prepend(h('span', { class: 'side-label' }, 'Candidate'));
  if (why.length) candidate.append(h('span', { class: 'why' }, why.join(' · ')));
  const row = h('div', { class: `drow ${r.verdict}${first ? ' first' : ''}`, tabindex: first ? '-1' : null },
    original, h('div', { class: 'm', 'aria-label': r.verdict }, MARK[r.verdict] || '·'), candidate);
  if (r.diff && r.diff.length) {
    row.append(h('div', { class: 'delta mono' }, r.diff.slice(0, 12).map((d) =>
      h('div', {}, h('s', {}, d.path), h('span', {}, d.a === undefined ? '—' : compact(d.a, 90)), h('span', {}, '→'), h('span', {}, d.b === undefined ? '—' : compact(d.b, 90))))));
  }
  return row;
}

function answerPane(c) {
  const o = c.sides.original, k = c.sides.candidate;
  return h('div', { class: 'answers' },
    h('div', {}, h('label', {}, 'Original'), o ? (o.answer || h('span', { class: 'faint' }, 'no answer')) : '—'),
    h('div', {}, h('label', {}, `Candidate · run ${c.run}`), k ? (k.answer || h('span', { class: 'faint' }, k.error ? `no answer: ${k.error}` : 'no answer')) : '—'));
}

function rawPane(c) {
  const block = (label, side) => h('div', {}, h('div', { class: 'diffhead' }, h('span', {}, label)),
    h('pre', { class: 'json' }, side ? JSON.stringify({ input: side.input, output: side.output, error: side.error || undefined }, null, 2) : '—'));
  return h('div', {}, block('Original · masked', c.sides.original), block(`Candidate · run ${c.run} · masked`, c.sides.candidate));
}

function criteriaCard(c) {
  const approved = c.criteria.filter((x) => x.approved);
  const proposed = c.criteria.filter((x) => !x.approved);
  const row = (x) => h('tr', {}, h('td', {}, mono(x.id)),
    h('td', {}, mono(x.check), x.judged ? [' ', h('span', { class: 'chip warn', title: 'A judgement is shown apart and never proves a fix' }, 'judged')] : null,
      x.approved ? null : [' ', h('span', { class: 'chip none' }, 'proposed')], h('div', { class: 'muted' }, x.summary)),
    h('td', {}, status(x.original)), h('td', {}, status(x.baseline)), h('td', {}, status(x.candidate)));
  const by = approved.length ? [...new Set(approved.map((x) => `${x.approved_by}${x.on ? ' · ' + x.on : ''}`))].join(', ') : null;
  return h('div', { class: 'card' }, h('header', {}, 'Criteria', h('span', { class: 'right muted' }, by ? `approved by ${by}` : 'none approved')),
    c.criteria.length ? table(['', 'Check', 'Original', 'Baseline', 'Candidate'], [...approved.map(row), ...proposed.map(row)])
      : h('div', { class: 'pad muted' }, 'No criteria yet. A fix case needs a person to say what a correct run must do.'),
    proposed.length ? h('div', { class: 'pad muted', style: 'border-top:1px solid var(--border)' },
      `${proposed.length} proposed: they count for nothing until a person approves them with `, mono(`langreplay case approve ${c.id} --by <name>`), '.') : null);
}

function causeCard(c) {
  const cause = c.cause;
  if (!cause.statement) return h('div', { class: 'card' }, h('header', {}, 'Cause'), h('div', { class: 'pad muted' }, 'No cause written.'));
  const anchors = cause.anchors.map((a) => h('span', { class: `chip mono ${a.ok === true ? 'pass' : a.ok === false ? 'fail' : 'none'}`, title: a.reason || null },
    `${a.ok === true ? '✓' : a.ok === false ? '✗' : '·'} ${a.anchor}`));
  return h('div', { class: 'card' }, h('header', {}, 'Cause'),
    h('div', { class: 'pad' }, cause.statement, anchors.length ? h('div', { style: 'margin-top:8px;display:flex;gap:6px;flex-wrap:wrap' }, anchors)
      : h('div', { class: 'muted', style: 'margin-top:6px' }, 'It names no anchors, so it stays Suggested.')));
}

function proofsCard(c) {
  return h('div', { class: 'card' }, h('header', {}, 'Proofs', h('span', { class: 'right muted' }, 'from proofs.yaml')),
    c.proofs.length ? table(['Build', 'Measured', 'When'], c.proofs.map((p) => h('tr', {}, h('td', {}, mono(p.build || '—')), h('td', {}, chip(p.label)), h('td', { class: 'muted' }, when(p.ran)))))
      : h('div', { class: 'pad muted' }, 'Nothing recorded yet: ', mono('langreplay verify --record'), ' writes one entry per measurement.'));
}

function commands(list) {
  return h('div', { style: 'margin-top:18px;display:flex;gap:8px;flex-wrap:wrap;align-items:center' }, h('span', { class: 'muted' }, 'The same, from a terminal:'), list.map(copyCommand));
}

// -- Runs -----------------------------------------------------------------------------------------------------------
async function runsView() {
  const data = await api('/api/runs');
  if (!data.runs.length) {
    return page(top(h('b', {}, 'Runs')), h('h1', {}, 'Runs'), h('p', { class: 'sub' }, 'A run replays originals against a target.'),
      empty('No runs yet', 'Replay the cases against a build of your agent.', 'langreplay replay --target <name>'));
  }
  const rows = data.runs.map((r) => linkRow(`#/runs/${r.id}`, [mono(r.id), h('span', { class: 'chip neutral' }, r.role), `${r.target} · ${r.environment}`,
    mono(r.build), when(r.started), h('td', { class: 'num' }, r.traces)]));
  return page(top(h('b', {}, 'Runs')), h('h1', {}, 'Runs'), h('p', { class: 'sub' }, `${data.total} runs, newest first. A baseline run replays the unfixed build; a candidate run, the build under test.`),
    h('div', { class: 'card' }, table(['Run', 'Role', 'Target', 'Build', 'Started', 'Traces'], rows)));
}

// -- Run ------------------------------------------------------------------------------------------------------------
async function runView(id) {
  const r = await api(`/api/runs/${encodeURIComponent(id)}`);
  const b = r.behaviour, k = r.criteria;
  const counts = h('div', { class: 'card' }, h('div', { class: 'counts' },
    h('div', {}, h('label', {}, 'Ran'), h('div', { class: 'n' }, r.ran.total), h('p', {}, `replied ${r.ran.replied} · handed off ${r.ran.handed_off}`, h('br'), `failed to run ${r.ran.failed}`)),
    h('div', {}, h('label', {}, 'Behaviour'), h('div', { class: 'n' }, b.changed, ' ', h('small', {}, 'changed')),
      h('p', {}, `routing ${b.routing} · answer ${b.answer} · flow ${b.flow}`, h('br'), `unchanged ${b.same}` + (b.flow_unknown ? ` · steps not recorded ${b.flow_unknown}` : ''))),
    h('div', {}, h('label', {}, 'Approved criteria'), h('div', { class: 'n' }, h('span', { style: 'color:var(--pass)' }, k.passed), ' ', h('small', {}, 'passed'), ' ',
      h('span', { style: 'color:var(--fail)' }, k.failed), ' ', h('small', {}, 'failed')),
      h('p', {}, h('span', { class: 'chip none' }, `not evaluated ${k.not_evaluated}`), k.proposed ? ` · ${k.proposed} proposed, not counted` : '', k.judged ? ` · ${k.judged} judged, not counted` : '')),
    h('div', {}, h('label', {}, 'Guards'), h('div', { class: 'n' }, r.guards.passing, ' ', h('small', {}, `of ${r.guards.total} still pass`)), h('p', {}, chip(r.guards.label)))));
  const filterNames = { all: 'All', fixed: 'Fixed', failing: 'Failing', regressed: 'Regressed', no_criteria: 'No criteria', failed_to_run: 'Failed to run' };
  const tbody = h('tbody');
  const fill = (group) => tbody.replaceChildren(...r.cases.filter((c) => r.groups[group].includes(c.id)).map((c) =>
    linkRow(`#/cases/${encodeURIComponent(c.id)}?run=${r.run.id}`, [mono(c.id), c.role, chip(c.claim), chip(c.behaviour), chip(c.criteria), chip(c.ended)])));
  const filters = h('div', { class: 'filters', role: 'toolbar', 'aria-label': 'Filter cases' }, Object.entries(filterNames).map(([key, label], i) =>
    h('button', { type: 'button', class: i === 0 ? 'on' : null, onclick: (e) => {
      e.currentTarget.parentElement.querySelectorAll('button').forEach((x) => x.classList.toggle('on', x === e.currentTarget));
      fill(key);
    } }, `${label} ${r.groups[key].length}`)));
  fill('all');
  const casesCard = r.cases.length
    ? h('div', { class: 'card', style: 'margin-top:14px' }, filters, h('table', {}, h('thead', {}, h('tr', {}, ['Case', 'Role', 'Claim', 'Behaviour', 'Approved criteria', 'Ended'].map((x) => h('th', {}, x)))), tbody))
    : h('div', { style: 'margin-top:14px' }, empty('No cases', 'Only behaviour was compared: no case points at these traces.', 'langreplay case new <trace id>'));
  const failures = r.failed_to_run.length ? h('div', { class: 'card', style: 'margin-top:14px' },
    h('header', {}, 'Failed to run', h('span', { class: 'right muted' }, 'not decisions of the agent: never counted as wrong answers')),
    table(['Trace', 'Cases', 'Error', 'Failing step'], r.failed_to_run.map((f) => h('tr', {}, h('td', {}, mono(clip(f.trace, 28))), h('td', {}, f.cases.join(', ') || '—'),
      h('td', {}, f.error || (f.ended && f.ended.reason) || 'failed'), h('td', {}, f.failing_step ? [mono(f.failing_step.name), ' ', h('span', { class: 'muted' }, f.failing_step.error)] : '—'))))) : null;
  const toolErrors = r.tool_errors.length ? h('div', { class: 'card', style: 'margin-top:14px' }, h('header', {}, 'Tool errors the agent got past'),
    table(['Trace', 'Tool', 'Error'], r.tool_errors.map((t) => h('tr', {}, h('td', {}, mono(clip(t.trace, 28))), h('td', {}, mono(t.tool)), h('td', { class: 'muted' }, t.error || t.status))))) : null;
  return page(
    top(crumbs(h('a', { href: '#/runs' }, 'Runs'), h('b', { class: 'mono' }, r.run.id)), h('span', { class: 'chip neutral' }, r.run.role), h('span', { class: 'chip' }, r.run.environment), h('span', { class: 'chip mono' }, r.run.build_label)),
    h('div', { class: 'titlerow' }, h('h1', {}, `Run of ${r.ran.total} trace${r.ran.total === 1 ? '' : 's'}`), h('span', { class: 'muted' }, `on ${r.run.target} · started ${when(r.run.started)}`)),
    h('p', { class: 'concl' }, r.conclusion),
    r.run.role === 'baseline' ? h('div', { class: 'banner info', style: 'margin:0 0 12px' }, 'This is a baseline run: the unfixed build. Fix cases are expected to fail here; that is what makes them Reproduced.') : null,
    counts, b.tool_drift ? h('div', { class: 'banner' }, `▲ ${b.tool_drift} changed case${b.tool_drift === 1 ? '' : 's'} had a tool answer differently for the same arguments: those changes may come from the data, not the build.`) : null,
    casesCard, failures, toolErrors, commands(r.commands));
}

// -- Trace ----------------------------------------------------------------------------------------------------------
async function traceView(id) {
  const t = await api(`/api/traces/${encodeURIComponent(id)}`);
  const depth = {};
  const rows = t.steps.map((s) => {
    depth[s.id] = s.parent_id && depth[s.parent_id] !== undefined ? depth[s.parent_id] + 1 : 0;
    const detail = s.kind === 'llm' ? ((s.asks || []).length ? ['asks ', mono(s.asks.map((a) => a.tool).join(', '))] : clip(s.text || '', 140))
      : [s.input !== undefined ? mono(compact(s.input, 80)) : null, s.output !== undefined ? [' → ', mono(compact(s.output, 100), 'muted')] : null];
    return h('tr', {}, h('td', { class: 'ind' }, '  '.repeat(depth[s.id]), h('span', { class: 'muted' }, s.kind)), h('td', {}, mono(s.name)),
      h('td', {}, s.status === 'ok' ? h('span', { class: 'muted' }, 'ok') : h('span', { class: 'chip fail' }, s.status)),
      h('td', { class: 'num muted' }, s.duration_s !== undefined ? `${s.duration_s} s` : ''), h('td', {}, detail, s.error ? [' ', h('span', { class: 'chip fail' }, clip(s.error, 80))] : null));
  });
  return page(top(crumbs(h('a', { href: '#/cases' }, 'Cases'), 'Trace', h('b', { class: 'mono' }, clip(t.id, 32)))),
    h('div', { class: 'titlerow' }, h('h1', {}, 'Trace'), h('span', { class: 'chip neutral' }, t.ended.kind.replace('_', ' ') + (t.ended.reason ? ` · ${t.ended.reason}` : '')), h('span', { class: 'chip' }, 'masked')),
    h('p', { class: 'sub' }, mono(t.id), t.source ? ` · from ${t.source}` : '', t.cases.length ? [' · cases ', t.cases.map((x, i) => [i ? ', ' : '', h('a', { href: `#/cases/${encodeURIComponent(x)}` }, x)])] : ' · no case'),
    t.reviews.length ? h('div', { class: 'card', style: 'margin-bottom:14px' }, h('header', {}, 'Reviews'), table(['Name', 'Value', 'Comment'], t.reviews.map((r) => h('tr', {}, h('td', {}, r.name), h('td', {}, String(r.value)), h('td', {}, r.comment))))) : null,
    h('div', { class: 'card' }, h('header', {}, `${t.steps.length} steps`), table(['Kind', 'Name', 'Status', 'Took', 'What it did'], rows)),
    h('div', { class: 'cols' }, h('div', { class: 'card' }, h('header', {}, 'Input'), h('pre', { class: 'json' }, JSON.stringify(t.input, null, 2))),
      h('div', { class: 'card' }, h('header', {}, 'Output'), h('pre', { class: 'json' }, JSON.stringify(t.output, null, 2)))));
}

// -- Builds ---------------------------------------------------------------------------------------------------------
async function buildsView() {
  const data = await api('/api/builds');
  const targets = data.targets.length ? table(['Target', 'Environment', 'Kind', 'Address', 'Running now'], data.targets.map((t) => h('tr', {},
    h('td', {}, mono(t.name)), h('td', {}, t.environment), h('td', {}, t.kind || '—'), h('td', {}, mono(t.address, 'muted')),
    h('td', {}, h('span', { class: 'chip none', title: 'Version and health checks arrive with the next release of the UI' }, 'not checked')))))
    : h('div', { class: 'pad muted' }, 'No targets in langreplay.yaml.');
  const builds = data.builds.length ? table(['Build', 'Branch', 'Last measured', 'Runs', 'Fixes verified', 'Fix cases failing', 'Guards', 'Failed to run'], data.builds.map((b) => h('tr', {},
    h('td', {}, mono(b.build), b.uncommitted ? [' ', h('span', { class: 'chip warn' }, 'uncommitted')] : null), h('td', {}, b.branch ? mono(b.branch) : '—'),
    h('td', {}, when(b.last_measured)), h('td', { class: 'num' }, b.runs),
    h('td', { class: 'num' }, b.fixes_verified ?? h('span', { class: 'chip none', title: b.note || '' }, 'not measured')), h('td', { class: 'num' }, b.fix_cases_failing ?? '—'),
    h('td', {}, chip(b.guards)), h('td', { class: 'num' }, b.failed_to_run ?? '—'))))
    : h('div', { class: 'pad' }, empty('No builds measured yet', 'Each replay records the build it measured.', 'langreplay replay --target <name> --repo <checkout> --label model=<name>'));
  return page(top(h('b', {}, 'Builds')), h('h1', {}, 'Builds'),
    h('p', { class: 'sub' }, 'The targets in langreplay.yaml, and every build a run has measured. No build is labelled best.'),
    h('div', { class: 'card' }, h('header', {}, 'Targets', h('span', { class: 'right muted' }, 'production is never a target')), targets),
    h('div', { class: 'card', style: 'margin-top:14px' }, h('header', {}, 'Builds measured', h('span', { class: 'right muted' }, data.order)), builds));
}

// -- Documentation --------------------------------------------------------------------------------------------------
async function docsView(pageId, q) {
  if (!state.docs) state.docs = await api('/api/docs');
  const doc = await api(`/api/docs/${encodeURIComponent(pageId)}`);
  const known = new Set(state.docs.pages.map((x) => x.id));
  const pageFor = (url) => {
    const m = url.match(/([\w-]+)\.md(#.*)?$/i);
    if (!m) return null;
    const id = m[1].toLowerCase() === 'readme' ? 'overview' : m[1].toLowerCase();
    return known.has(id) ? id : null;
  };
  const list = h('div', {});
  const showToc = () => list.replaceChildren(...state.docs.pages.map((x) => h('a', { href: `#/docs/${x.id}`, class: x.id === doc.id ? 'on' : null }, x.title)));
  const input = h('input', { type: 'search', placeholder: 'Search the documentation', 'aria-label': 'Search the documentation', value: q || '' });
  let timer = null;
  input.addEventListener('input', () => {
    clearTimeout(timer);
    const value = input.value.trim();
    if (!value) { showToc(); return; }
    timer = setTimeout(async () => {
      const res = await api(`/api/docs/search?q=${encodeURIComponent(value)}`);
      list.replaceChildren(...(res.results.length ? res.results.map((x) => h('a', { href: `#/docs/${x.id}`, class: 'res' }, x.title, h('small', {}, clip(x.snippet, 120))))
        : [h('div', { class: 'muted', style: 'padding:6px 8px' }, 'Nothing found.')]));
    }, 160);
  });
  showToc();
  const body = h('article', { class: 'md' }, markdown(doc.markdown, pageFor));
  return page(top(crumbs('Documentation', h('b', {}, doc.title)), h('span', { class: 'chip' }, `${state.docs.version} · offline`)),
    h('div', { class: 'docs' }, h('div', { class: 'toc' }, input, list), body));
}

// -- keyboard -------------------------------------------------------------------------------------------------------
let pendingG = false;
document.addEventListener('keydown', (e) => {
  const target = e.target instanceof Element ? e.target : null;
  if ((target && target.closest('input,select,textarea')) || e.ctrlKey || e.metaKey || e.altKey) {
    if (e.key === 'Escape' && target) target.blur();
    return;
  }
  if (e.key === 'Escape') { overlayRoot.replaceChildren(); closeMenu(); return; }
  if (pendingG) {
    pendingG = false;
    const to = { f: '#/flow', c: '#/cases', r: '#/runs', b: '#/builds', d: '#/docs/overview' }[e.key];
    if (to) { location.hash = to; e.preventDefault(); }
    return;
  }
  if (e.key === 'g') { pendingG = true; setTimeout(() => { pendingG = false; }, 900); return; }
  if (e.key === '?') { shortcutsDialog(); return; }
  if (e.key === 'f') { jumpToDivergence(); return; }
  if (e.key === '/') {
    const input = main.querySelector('.toc input, #flow-ask');
    if (input) { e.preventDefault(); input.focus(); } else { location.hash = '#/docs/overview'; }
  }
});

// -- start ----------------------------------------------------------------------------------------------------------
async function start() {
  try {
    [state.project, state.session] = await Promise.all([api('/api/project'), api('/api/session')]);
  } catch (err) {
    main.replaceChildren(h('div', { class: 'page' }, errorCard(err.message)));
    return;
  }
  document.title = `${state.project.name} · LangReplay`;
  window.addEventListener('hashchange', route);
  route();
}
start();
