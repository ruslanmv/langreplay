// Flow Studio: the discovered workflow as a graph, a node's details, and the AI Architect chat.
// The graph's meaning comes from the server (flow/graph.py). This file only decides where to draw things:
// positions are computed here, on every render, and are never stored or sent back.

import { h, mono, errorCard } from './dom.js';

const SVG = 'http://www.w3.org/2000/svg';
const W = 196, H = 56, GAP_X = 44, GAP_Y = 64;
const KIND = { llm: 'Model call', tool: 'Tool', retrieval: 'Retrieval', router: 'Router', validator: 'Check', human: 'Human step',
  agent: 'Agent', subgraph: 'Nested workflow', step: 'Step', unknown: 'Unknown', start: 'Start', end: 'End' };
const PROVENANCE = { source_verified: 'Source verified', runtime_observed: 'Runtime observed', source_runtime_matched: 'Source + runtime matched',
  inferred: 'Inferred', unresolved: 'Unresolved' };
const PROV_TONE = { source_verified: 'pass', inferred: 'warn', unresolved: 'fail', runtime_observed: 'neutral', source_runtime_matched: 'pass' };

// What survives moving between pages while the app is open: the conversation and the selection.
const memory = { thread: [], graphId: null, nodeId: null, busy: false, mode: 'designed', traceId: null };

function s(tag, attrs, ...children) {
  const el = document.createElementNS(SVG, tag);
  for (const [k, v] of Object.entries(attrs || {})) if (v !== null && v !== undefined && v !== false) el.setAttribute(k, String(v));
  for (const c of children.flat()) if (c !== null && c !== undefined) el.append(c instanceof Node ? c : document.createTextNode(String(c)));
  return el;
}

// -- layout: layers from the start, back edges drawn around the side ----------------------------------------------
export function layout(graph) {
  const ids = graph.nodes.map((n) => n.id);
  const out = new Map(ids.map((i) => [i, []]));
  for (const e of graph.edges) if (out.has(e.source) && out.has(e.target)) out.get(e.source).push(e);
  const back = new Set(), state = new Map(), order = [];
  const visit = (id) => {
    state.set(id, 1);
    for (const e of out.get(id)) {
      if (state.get(e.target) === 1) back.add(e.id);
      else if (!state.has(e.target)) visit(e.target);
    }
    state.set(id, 2);
    order.unshift(id);
  };
  for (const id of ['__start__', ...ids]) if (out.has(id) && !state.has(id)) visit(id);
  const rank = new Map(ids.map((i) => [i, 0]));
  for (const id of order) for (const e of out.get(id)) if (!back.has(e.id)) rank.set(e.target, Math.max(rank.get(e.target), rank.get(id) + 1));
  const deepest = Math.max(0, ...rank.values());
  const others = Math.max(0, ...[...rank].filter(([id]) => id !== '__end__').map(([, r]) => r));
  if (rank.has('__end__')) rank.set('__end__', Math.max(deepest, others + 1));      // the end sits below every step
  const layers = [];
  for (const id of ids) (layers[rank.get(id)] ||= []).push(id);
  const pos = new Map();
  const place = () => layers.forEach((layer, r) => layer.forEach((id, i) => pos.set(id, { x: (i - (layer.length - 1) / 2) * (W + GAP_X), y: r * (H + GAP_Y) })));
  place();
  const mean = (id, neighbours) => (neighbours.length ? neighbours.reduce((a, n) => a + pos.get(n).x, 0) / neighbours.length : pos.get(id).x);
  const forward = graph.edges.filter((e) => !back.has(e.id) && out.has(e.source) && out.has(e.target));
  for (let pass = 0; pass < 4; pass++) {
    const down = pass % 2 === 0;
    for (const layer of (down ? layers : [...layers].reverse())) {
      if (!layer) continue;
      const key = new Map(layer.map((id) => [id, mean(id, forward.filter((e) => (down ? e.target : e.source) === id).map((e) => (down ? e.source : e.target)))]));
      layer.sort((a, b) => key.get(a) - key.get(b));
    }
    place();
  }
  return { pos, back, rank };
}

function edgePath(e, lay, half) {
  const a = lay.pos.get(e.source), b = lay.pos.get(e.target);
  const ra = lay.rank.get(e.source), rb = lay.rank.get(e.target);
  if (lay.back.has(e.id) && ra - rb === 1) {                    // back to the step just above: beside the way down
    const off = Math.min(half(e.source), half(e.target)) * 0.42, y1 = a.y - H / 2, y2 = b.y + H / 2 + 7, mid = (y1 - y2) / 2;
    return { d: `M ${a.x + off} ${y1} C ${a.x + off} ${y1 - mid}, ${b.x + off} ${y2 + mid}, ${b.x + off} ${y2}`, lx: (a.x + b.x) / 2 + off, ly: y2 + mid, far: null };
  }
  if (lay.back.has(e.id) || b.y <= a.y) {                       // a loop back up: around the right-hand side
    const x1 = a.x + half(e.source), x2 = b.x + half(e.target), far = Math.max(x1, x2) + 70 + 26 * Math.abs(ra - rb);
    return { d: `M ${x1} ${a.y} C ${far} ${a.y}, ${far} ${b.y}, ${x2 + 7} ${b.y}`, lx: far - 22, ly: (a.y + b.y) / 2, far };
  }
  if (rb - ra > 1) {                                            // skips a layer: around the left, clear of the steps between
    const between = [...lay.pos.entries()].filter(([id]) => lay.rank.get(id) > ra && lay.rank.get(id) < rb).map(([id, p]) => p.x - half(id));
    const x1 = a.x - half(e.source), x2 = b.x - half(e.target);
    const far = Math.min(x1, x2, ...between) - 46 - 30 * (lay.long.get(e.id) || 0);
    return { d: `M ${x1} ${a.y} C ${far} ${a.y}, ${far} ${b.y}, ${x2 - 7} ${b.y}`, lx: far + 22, ly: (a.y + b.y) / 2, far };
  }
  const y1 = a.y + H / 2, y2 = b.y - (lay.rank.get(e.target) !== undefined && half(e.target) < W / 2 ? 17 : H / 2) - 7, mid = (y2 - y1) / 2;
  return { d: `M ${a.x} ${y1} C ${a.x} ${y1 + mid}, ${b.x} ${y2 - mid}, ${b.x} ${y2}`, lx: (a.x + b.x) / 2, ly: y1 + mid, far: null };
}

function drawGraph(graph, onSelect) {
  const lay = layout(graph);
  const names = new Map(graph.nodes.map((n) => [n.id, n]));
  const half = (id) => (['start', 'end'].includes(names.get(id).kind) ? 48 : W / 2);
  lay.long = new Map(graph.edges.filter((e) => lay.pos.has(e.source) && lay.pos.has(e.target) && !lay.back.has(e.id)
    && lay.rank.get(e.target) - lay.rank.get(e.source) > 1).map((e, i) => [e.id, i]));
  const fars = [];
  const svg = s('svg', { class: 'flowsvg', role: 'img', 'aria-label': `Workflow ${graph.name}: ${graph.nodes.length - 2} steps` },
    s('defs', {}, ...['edge', 'warn'].map((id) => s('marker', { id: `arrow-${id}`, viewBox: '0 0 10 10', refX: 5, refY: 5, markerWidth: 7, markerHeight: 7, orient: 'auto-start-reverse' },
      s('path', { d: 'M 0 0 L 10 5 L 0 10 z', class: `arrowhead ${id}` })))));
  const world = s('g', {});
  svg.append(world);
  for (const e of graph.edges) {
    if (!lay.pos.has(e.source) || !lay.pos.has(e.target)) continue;
    const p = edgePath(e, lay, half);
    if (p.far !== null) fars.push(p.far);
    const g = s('g', { class: `edge ${e.kind} prov-${e.provenance}`, 'data-edge': e.id, 'data-link': `${e.source}->${e.target}` });
    g.append(s('path', { d: p.d, 'marker-end': `url(#arrow-${e.provenance === 'unresolved' ? 'warn' : 'edge'})` }),
      s('title', {}, `${names.get(e.source).name} → ${names.get(e.target).name}${e.label ? ` when “${e.label}”` : ''}\n${PROVENANCE[e.provenance]}: ${e.method}`));
    const text = e.label || (e.provenance === 'inferred' ? 'inferred' : e.provenance === 'unresolved' ? 'run time' : null);
    if (text) {
      const w = text.length * 6.4 + 12;
      g.append(s('rect', { x: p.lx - w / 2, y: p.ly - 9, width: w, height: 18, rx: 9, class: 'elabel-bg' }), s('text', { x: p.lx, y: p.ly + 4, class: 'elabel' }, text));
    }
    world.append(g);
  }
  for (const n of graph.nodes) {
    const { x, y } = lay.pos.get(n.id);
    const terminal = n.kind === 'start' || n.kind === 'end';
    const w = terminal ? 96 : W, hgt = terminal ? 34 : H;
    const g = s('g', { class: `node kind-${n.kind} prov-${n.provenance}${terminal ? ' terminal' : ''}`, transform: `translate(${x - w / 2} ${y - hgt / 2})`,
      tabindex: 0, role: 'button', 'data-node': n.id, 'aria-label': `${n.name}, ${KIND[n.kind] || n.kind}, ${PROVENANCE[n.provenance]}` });
    g.append(s('rect', { class: 'box', width: w, height: hgt, rx: terminal ? 17 : 9 }));
    if (terminal) g.append(s('text', { x: w / 2, y: hgt / 2 + 4, class: 'nname mid' }, n.name));
    else {
      g.append(s('rect', { class: 'stripe', width: 4, height: hgt - 16, x: 8, y: 8, rx: 2 }),
        s('text', { x: 20, y: 21, class: 'nkind' }, (KIND[n.kind] || n.kind).toUpperCase() + (n.kind_basis === 'name' ? ' ?' : '')),
        s('text', { x: 20, y: 41, class: 'nname' }, n.name.length > 24 ? n.name.slice(0, 23) + '…' : n.name),
        s('text', { x: w - 10, y: 21, class: 'nbadge' }));
      if (n.provenance !== 'source_verified') g.append(s('text', { x: w - 10, y: 21, class: 'nprov' }, PROVENANCE[n.provenance].toLowerCase()));
    }
    g.append(s('title', {}, `${n.name} · ${KIND[n.kind] || n.kind}${n.kind_basis === 'name' ? ' (from its name only)' : ''} · ${PROVENANCE[n.provenance]}`));
    g.addEventListener('click', (ev) => { ev.stopPropagation(); onSelect(n.id); });
    g.addEventListener('keydown', (ev) => { if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); onSelect(n.id); } });
    world.append(g);
  }
  // view: pan by dragging the background, zoom with the wheel, fit on demand
  const xs = [...lay.pos.values()].map((p) => p.x), ys = [...lay.pos.values()].map((p) => p.y);
  const left = Math.min(...xs.map((x) => x - W / 2), ...fars) - 40, right = Math.max(...xs.map((x) => x + W / 2), ...fars) + 40;
  const box = { x: left, y: Math.min(...ys) - H / 2 - 30, w: right - left, h: Math.max(...ys) - Math.min(...ys) + H + 60 };
  let view = { ...box };
  const apply = () => svg.setAttribute('viewBox', `${view.x} ${view.y} ${view.w} ${view.h}`);
  const fit = () => { view = { ...box }; apply(); };
  const zoom = (factor, cx = view.x + view.w / 2, cy = view.y + view.h / 2) => {
    const w = Math.min(box.w * 4, Math.max(box.w / 6, view.w * factor)), k = w / view.w;
    view = { x: cx - (cx - view.x) * k, y: cy - (cy - view.y) * k, w, h: view.h * k };
    apply();
  };
  const point = (ev) => { const r = svg.getBoundingClientRect(); const k = Math.max(view.w / r.width, view.h / r.height);
    return { x: view.x + view.w / 2 + (ev.clientX - r.left - r.width / 2) * k, y: view.y + view.h / 2 + (ev.clientY - r.top - r.height / 2) * k, k }; };
  svg.addEventListener('wheel', (ev) => { ev.preventDefault(); const p = point(ev); zoom(ev.deltaY > 0 ? 1.12 : 0.89, p.x, p.y); }, { passive: false });
  let drag = null;
  svg.addEventListener('pointerdown', (ev) => { if (ev.target.closest('.node')) return; drag = { x: ev.clientX, y: ev.clientY, vx: view.x, vy: view.y, k: point(ev).k }; svg.setPointerCapture(ev.pointerId); svg.classList.add('dragging'); });
  svg.addEventListener('pointermove', (ev) => { if (!drag) return; view.x = drag.vx - (ev.clientX - drag.x) * drag.k; view.y = drag.vy - (ev.clientY - drag.y) * drag.k; apply(); });
  const end = () => { drag = null; svg.classList.remove('dragging'); };
  svg.addEventListener('pointerup', end);
  svg.addEventListener('pointercancel', end);
  fit();
  return { svg, fit, zoom };
}

// -- the page -------------------------------------------------------------------------------------------------------
export async function flowView(ctx) {
  const { api, post, top, page, query } = ctx;
  const data = await api('/api/flow');
  if (!data.connected) return welcome(ctx, data);
  const graphs = data.graphs || [];
  const graph = graphs.find((g) => g.id === (query.get('workflow') || memory.graphId)) || graphs[0];
  const act = (path, body) => async (ev) => {
    const button = ev.currentTarget;
    try { await post(path, body); memory.nodeId = null; ctx.reload(); } catch (err) { button.disabled = false; button.title = err.message; button.textContent = 'Failed: try again'; }
  };
  const repo = data.repository;
  const bar = top(['Flow Studio / ', h('b', {}, data.example ? data.example.title : repo.name), ' ',
    data.example ? h('span', { class: 'chip neutral' }, `example · ${data.example.pattern}`) : null, ' ', h('span', { class: 'muted mono', title: repo.path }, `· ${repo.revision}`)],
    graphs.length > 1 ? h('select', { 'aria-label': 'Workflow', onchange: (e) => { memory.graphId = e.target.value; memory.nodeId = null; ctx.reload(); } },
      graphs.map((g) => h('option', { value: g.id, selected: g.id === graph.id }, `${g.name} · ${g.id}`))) : null,
    h('button', { type: 'button', title: 'Read the repository again', onclick: act('/api/flow/rediscover') }, 'Discover again'),
    h('button', { type: 'button', title: 'Forget this repository. Nothing in it is changed.', onclick: act('/api/flow/disconnect') }, 'Disconnect'));
  if (!graph) {
    return page(bar, h('h1', {}, 'No workflow found'),
      h('p', { class: 'sub' }, `${data.files_read ?? 0} Python files were read at ${repo.revision}. Nothing was run.`),
      frameworkLine(data), ...(data.notes || []).map((n) => h('div', { class: 'banner' }, n)),
      h('p', { class: 'muted' }, 'This release reads LangGraph workflows (a StateGraph built with add_node and add_edge). Other frameworks are detected and named, not guessed.'));
  }
  memory.graphId = graph.id;
  if (!graph.nodes.some((n) => n.id === memory.nodeId)) memory.nodeId = null;
  const wanted = query.get('node');
  if (wanted && graph.nodes.some((n) => n.id === wanted)) memory.nodeId = wanted;

  const details = h('div', { class: 'fdetails' });
  const chat = h('div', { class: 'fchat' });
  const select = (id) => {
    memory.nodeId = memory.nodeId === id ? null : id;
    history.replaceState(null, '', memory.nodeId ? `#/flow?node=${encodeURIComponent(memory.nodeId)}` : '#/flow');
    mark();
    renderDetails();
    renderChat();
  };
  const drawn = drawGraph(graph, select);
  let observed = { executions: [], aggregate: { executions: 0, nodes: {}, edges: {}, not_seen: [], observed_only: {} }, source: { configured: false, note: '' }, note: null };
  try { observed = await api(`/api/flow/runtime?graph=${encodeURIComponent(graph.id)}`); } catch { /* the designed view still works */ }
  if (!observed.executions.some((x) => x.id === memory.traceId)) memory.traceId = null;
  if (!observed.executions.length) memory.mode = 'designed';
  const seconds = (x) => (x === null || x === undefined ? '' : x >= 10 ? `${Math.round(x)} s` : `${x.toFixed(x < 1 ? 2 : 1)} s`);
  const runtimeBar = h('div', { class: 'fruntime' });
  // Observed mode paints what recorded executions show. It adds nothing to the graph and removes nothing from it.
  async function paint() {
    const nodes = drawn.svg.querySelectorAll('.node'), links = drawn.svg.querySelectorAll('.edge');
    nodes.forEach((el) => { el.classList.remove('seen', 'failed', 'unseen'); const b = el.querySelector('.nbadge'); if (b) b.textContent = ''; });
    links.forEach((el) => el.classList.remove('taken', 'untaken'));
    drawn.svg.classList.toggle('observed', memory.mode === 'observed');
    if (memory.mode !== 'observed') { runtimeBar.replaceChildren(); return; }
    let per = {}, taken = new Set(), info = [];
    if (memory.traceId) {
      const m = await api(`/api/flow/trace?graph=${encodeURIComponent(graph.id)}&trace=${encodeURIComponent(memory.traceId)}`);
      for (const [id, n] of Object.entries(m.nodes)) per[id] = { label: `${seconds(n.duration_s)}${n.visits > 1 ? ` · ×${n.visits}` : ''}`, failed: n.status !== 'ok' };
      m.taken.forEach((t) => taken.add(`${t.source}->${t.target}`));
      const c = m.coverage;
      info = [h('span', { class: 'chip neutral' }, `${c.steps} step visits`), h('span', { class: 'chip neutral' }, `${c.nodes_visited} of ${c.nodes_total} steps visited`),
        h('span', { class: `chip ${c.unmatched ? 'warn' : 'pass'}`, title: 'Observations that nothing ties to a step. They are kept, never guessed.' },
          c.unmatched ? `${c.unmatched} of ${c.observations} observations not matched: ${m.unmatched.map((u) => u.name).join(', ')}` : `all ${c.observations} observations matched`),
        m.trace.error ? h('span', { class: 'chip fail', title: m.trace.error }, 'the run failed') : m.trace.finished ? h('span', { class: 'chip pass' }, 'ran to the end') : null,
        ...m.observed_only.map((t) => h('span', { class: 'chip warn', title: 'Seen in this execution; the source has no such transition' }, `observed only: ${t.source} → ${t.target}`)),
        ...m.visits.filter((v) => v.status !== 'ok').map((v) => h('span', { class: 'chip fail', title: (v.inner_errors[0] || v.error || '') }, `${v.node}: ${(v.inner_errors[0] || v.error || 'error').slice(0, 70)}`))];
    } else {
      const a = observed.aggregate;
      for (const [id, n] of Object.entries(a.nodes)) per[id] = { label: `${seconds(n.mean_s)}${a.executions > 1 ? ` · ${n.executions}/${a.executions}` : ''}`, failed: n.errors > 0 };
      Object.keys(a.edges).forEach((k) => taken.add(k));
      info = [h('span', { class: 'chip neutral' }, `${a.executions} executions`), h('span', { class: 'muted' }, 'mean time per visit · executions that reached the step'),
        a.not_seen.length ? h('span', { class: 'chip none', title: 'Not seen in these executions. That does not mean they never run.' }, `not seen: ${a.not_seen.join(', ')}`) : h('span', { class: 'chip pass' }, 'every step was seen'),
        ...Object.entries(a.observed_only).map(([k, v]) => h('span', { class: 'chip warn' }, `observed only ${v}×: ${k.replace('->', ' → ')}`))];
    }
    nodes.forEach((el) => {
      const id = el.dataset.node, p = per[id];
      if (id === '__start__' || id === '__end__') { el.classList.toggle('seen', [...taken].some((k) => k.startsWith(`${id}->`) || k.endsWith(`->${id}`))); return; }
      el.classList.toggle('seen', Boolean(p));
      el.classList.toggle('unseen', !p);
      el.classList.toggle('failed', Boolean(p && p.failed));
      const b = el.querySelector('.nbadge');
      if (b && p) b.textContent = p.label;
    });
    links.forEach((el) => { const on = taken.has(el.dataset.link); el.classList.toggle('taken', on); el.classList.toggle('untaken', !on); });
    runtimeBar.replaceChildren(...info.filter(Boolean), observed.note ? h('span', { class: 'muted' }, observed.note) : null);
  }
  const setMode = (mode) => { memory.mode = mode; ctx.reload(); };
  const importButton = observed.source.configured ? h('button', { type: 'button', title: observed.source.note, onclick: async (ev) => {
    const button = ev.currentTarget;
    button.disabled = true; button.textContent = 'Importing…';
    try { const got = await post('/api/flow/import', { limit: 20 }); memory.mode = 'observed'; button.textContent = `${got.imported.length} imported`; ctx.reload(); }
    catch (err) { button.disabled = false; button.textContent = 'Import failed'; button.title = err.message; }
  } }, 'Import the latest 20 from Langfuse') : null;
  const modes = h('div', { class: 'fmodes', role: 'group', 'aria-label': 'What the graph shows' },
    h('button', { type: 'button', class: memory.mode === 'designed' ? 'on' : '', onclick: () => setMode('designed'), title: 'The workflow as the source builds it' }, 'Designed'),
    h('button', { type: 'button', class: memory.mode === 'observed' ? 'on' : '', disabled: !observed.executions.length, onclick: () => setMode('observed'),
      title: observed.executions.length ? 'Recorded executions laid over the workflow' : `No recorded execution touches this workflow. ${observed.source.note}` }, `Observed · ${observed.executions.length}`),
    memory.mode === 'observed' ? h('select', { 'aria-label': 'Execution', onchange: (e) => { memory.traceId = e.target.value || null; paint(); } },
      h('option', { value: '' }, `All ${observed.executions.length} executions`),
      observed.executions.map((x) => h('option', { value: x.id, selected: x.id === memory.traceId }, `${x.id} · ${x.path.length} visits${x.errors || x.error ? ' · error' : ''}${x.origin === 'example' ? ' · invented' : ''}`))) : null,
    importButton);
  const mark = () => drawn.svg.querySelectorAll('.node').forEach((el) => el.classList.toggle('selected', el.dataset.node === memory.nodeId));
  drawn.svg.addEventListener('click', () => { if (memory.nodeId) select(memory.nodeId); });

  const search = h('input', { type: 'search', placeholder: 'Find a step…', 'aria-label': 'Find a step', id: 'flow-search' });
  search.addEventListener('input', () => {
    const q = search.value.trim().toLowerCase();
    drawn.svg.querySelectorAll('.node').forEach((el) => {
      const n = graph.nodes.find((x) => x.id === el.dataset.node);
      const hit = q && (n.name.toLowerCase().includes(q) || (KIND[n.kind] || '').toLowerCase().includes(q));
      el.classList.toggle('hit', Boolean(hit));
      el.classList.toggle('dim', Boolean(q) && !hit);
    });
  });
  const counts = graph.nodes.filter((n) => n.kind !== 'start' && n.kind !== 'end').reduce((a, n) => ({ ...a, [n.provenance]: (a[n.provenance] || 0) + 1 }), {});
  const edgeCounts = graph.edges.reduce((a, e) => ({ ...a, [e.provenance]: (a[e.provenance] || 0) + 1 }), {});
  const tally = (c) => Object.entries(c).map(([k, v]) => h('span', { class: `chip ${PROV_TONE[k] || 'none'}`, title: PROVENANCE[k] }, `${v} ${PROVENANCE[k].toLowerCase()}`));
  const facts = h('div', { class: 'ffacts' },
    h('span', { class: 'chip neutral' }, graph.framework), h('span', { class: 'muted' }, 'steps'), tally(counts),
    h('span', { class: 'muted' }, 'transitions'), tally(edgeCounts),
    observed.executions.length ? h('span', { class: 'chip neutral', title: observed.note || '' }, `run-time evidence: ${observed.executions.length} executions`)
      : h('span', { class: 'chip none', title: observed.source.note }, 'run-time evidence: none yet'),
    data.stale ? h('span', { class: 'chip warn', title: `Discovered at ${data.discovered_revision}` }, 'the repository has moved on: discover again') : null);
  const tools = h('div', { class: 'ftools' }, search,
    h('button', { type: 'button', onclick: () => drawn.zoom(0.8), 'aria-label': 'Zoom in', title: 'Zoom in' }, '+'),
    h('button', { type: 'button', onclick: () => drawn.zoom(1.25), 'aria-label': 'Zoom out', title: 'Zoom out' }, '−'),
    h('button', { type: 'button', onclick: drawn.fit }, 'Fit'));
  const legend = h('div', { class: 'flegend' }, ['llm', 'tool', 'retrieval', 'router', 'validator', 'human'].map((k) => h('span', { class: `lg kind-${k}` }, h('i', {}), KIND[k])),
    h('span', { class: 'lg' }, h('i', { class: 'dash' }), 'inferred'), h('span', { class: 'lg' }, h('i', { class: 'dot' }), 'decided at run time'),
    memory.mode === 'observed' ? h('span', { class: 'lg' }, h('i', { class: 'took' }), 'taken in the executions shown') : null);
  const notes = [...(data.notes || []), ...(graph.notes || [])];
  const canvas = h('div', { class: 'fcanvas' }, h('div', { class: 'fhead' }, facts, tools), h('div', { class: 'fhead' }, modes, runtimeBar),
    data.note ? h('div', { class: 'banner slim' }, data.note) : null,
    notes.length ? h('div', { class: 'banner slim warnb' }, h('b', {}, 'Not determined from the source: '), notes.join(' ')) : null,
    drawn.svg, legend);

  async function renderDetails() {
    const node = graph.nodes.find((n) => n.id === memory.nodeId);
    if (!node) {
      details.replaceChildren(h('div', { class: 'fempty' }, h('b', {}, graph.name), h('div', { class: 'muted mono' }, graph.id),
        h('p', {}, 'Click a step to see what it does, where it is implemented and how that is known. The step also becomes the context of your questions.'),
        graph.state_keys.length ? h('p', { class: 'muted' }, 'State: ', graph.state_keys.map((k, i) => [i ? ', ' : '', mono(k)])) : null,
        Object.keys(graph.features || {}).length ? h('p', { class: 'muted' }, 'Compiled with: ', mono(Object.entries(graph.features).filter(([k]) => k !== 'compiled').map(([k, v]) => `${k}=${v}`).join(', ') || 'defaults')) : null));
      return;
    }
    if (node.kind === 'start' || node.kind === 'end') {
      details.replaceChildren(h('div', { class: 'fempty' }, h('b', {}, node.name), h('p', { class: 'muted' }, node.kind === 'start' ? 'Where every run begins.' : 'Where a run ends.')));
      return;
    }
    details.replaceChildren(h('p', { class: 'muted' }, 'Loading…'));
    try {
      const v = await api(`/api/flow/node?graph=${encodeURIComponent(graph.id)}&node=${encodeURIComponent(node.id)}`);
      if (memory.nodeId !== node.id) return;
      details.replaceChildren(nodeDetails(v, select));
    } catch (err) { details.replaceChildren(errorCard(err.message)); }
  }

  function renderChat() {
    const node = graph.nodes.find((n) => n.id === memory.nodeId && n.kind !== 'start' && n.kind !== 'end');
    const thread = h('div', { class: 'fthread', 'aria-live': 'polite' });
    if (!memory.thread.length) thread.append(h('p', { class: 'muted' }, 'Ask about the workflow, or click a step and ask about it. Every statement shows where it comes from.'));
    for (const m of memory.thread) thread.append(m.role === 'me' ? h('div', { class: 'msg me' }, m.scope ? h('small', {}, m.scope) : null, m.text) : answerCard(m.answer, select));
    if (memory.busy) thread.append(h('div', { class: 'msg ai muted' }, 'Reading the evidence…'));
    const input = h('input', { type: 'text', placeholder: node ? `Ask about ${node.name}…` : 'Ask the AI Architect…', 'aria-label': 'Question', maxlength: 2000, id: 'flow-ask' });
    const send = async (question) => {
      const text = (question || input.value).trim();
      if (!text || memory.busy) return;
      memory.thread.push({ role: 'me', text, scope: node ? `about ${node.name}` : 'about the workflow' });
      memory.busy = true;
      renderChat();
      try {
        memory.thread.push({ role: 'ai', answer: await post('/api/flow/ask', { question: text, graph: graph.id, node: node ? node.id : null }) });
      } catch (err) {
        memory.thread.push({ role: 'ai', answer: { mode: 'error', topic: 'this could not be answered', statements: [{ text: err.message, kind: 'not_known', evidence: [] }], evidence: [], suggestions: [] } });
      }
      memory.busy = false;
      renderChat();
    };
    const last = [...memory.thread].reverse().find((m) => m.role === 'ai');
    const ideas = (last && last.answer.suggestions && last.answer.suggestions.length ? last.answer.suggestions : node
      ? [`What does ${node.name} do?`, `What happens if ${node.name} fails?`, `Which settings does ${node.name} use?`]
      : ['Explain this workflow from beginning to end.', 'Which paths reach the end without a check?', 'What happens if a step fails?']);
    const mode = data.ai.mode === 'model' ? h('span', { class: 'chip neutral', title: data.ai.note }, data.ai.model) : h('span', { class: 'chip none', title: data.ai.note }, 'rules · no model');
    chat.replaceChildren(
      h('header', {}, h('b', {}, 'AI Architect'), mode, memory.thread.length ? h('button', { type: 'button', class: 'linkish', onclick: () => { memory.thread = []; renderChat(); } }, 'Clear') : null),
      h('div', { class: 'fscope' }, 'Context: ', node
        ? h('span', { class: 'chip neutral' }, `step ${node.name}`, h('button', { type: 'button', class: 'x', 'aria-label': 'Ask about the whole workflow', onclick: () => select(node.id) }, '×'))
        : h('span', { class: 'chip neutral' }, `workflow ${graph.name}`)),
      thread,
      h('div', { class: 'fideas' }, ideas.slice(0, 3).map((q) => h('button', { type: 'button', onclick: () => send(q) }, q))),
      h('form', { class: 'fask', onsubmit: (e) => { e.preventDefault(); send(); } }, input, h('button', { type: 'submit', class: 'primary', disabled: memory.busy }, 'Ask')));
    thread.scrollTop = thread.scrollHeight;
  }

  mark();
  paint();
  renderDetails();
  renderChat();
  return h('section', { class: 'fade flowpage' }, bar, h('div', { class: 'flow' }, canvas, h('aside', { class: 'fside' }, details, chat)));
}

function frameworkLine(data) {
  if (!(data.frameworks || []).length) return null;
  return h('p', {}, 'Frameworks found: ', data.frameworks.map((f, i) => [i ? ' ' : '', h('span', { class: `chip ${f.supported ? 'pass' : 'none'}` }, `${f.name} · ${f.supported ? 'supported' : 'no adapter yet'}`)]));
}

function welcome(ctx, data) {
  const path = h('input', { type: 'text', placeholder: '/path/to/your/agent-repository', 'aria-label': 'Repository folder on this machine', id: 'flow-path' });
  const problem = h('div', {});
  const go = (body) => async (ev) => {
    ev.preventDefault();
    try { await ctx.post('/api/flow/connect', body()); ctx.reload(); } catch (err) { problem.replaceChildren(errorCard(err.message)); }
  };
  return ctx.page(ctx.top(h('b', {}, 'Flow Studio')),
    h('div', { class: 'fwelcome' },
      h('h1', {}, 'Welcome to LangReplay'),
      h('p', { class: 'sub' }, 'Understand and improve your AI agents.'),
      h('form', { class: 'fconnect', onsubmit: go(() => ({ path: path.value })) }, path, h('button', { type: 'submit', class: 'primary' }, 'Connect repository')),
      h('p', { class: 'muted' }, 'A folder on this machine. LangReplay reads its Python source to find the workflow. It never runs, installs or changes anything in it. ',
        'This release reads LangGraph workflows.'),
      problem,
      h('div', { class: 'fchoices' },
        h('button', { type: 'button', disabled: true, title: 'Planned: recorded executions drawn on the workflow' }, 'Connect Langfuse · planned')),
      (data.examples || []).length ? h('h2', { class: 'fgalleryhead' }, 'Or explore an example') : null,
      (data.examples || []).length ? h('p', { class: 'muted' }, 'Five invented LangGraph agents, one per common architecture. Their source ships with LangReplay and is read, never run.') : null,
      h('div', { class: 'fgallery' }, (data.examples || []).map((e) => h('button', { type: 'button', class: 'fcard', 'data-example': e.id, onclick: go(() => ({ example: e.id })) },
        h('span', { class: 'chip neutral' }, e.pattern), h('b', {}, e.title), h('span', { class: 'muted' }, e.summary))))));
}

function nodeDetails(v, select) {
  const n = v.node;
  const row = (label, ...value) => h('div', { class: 'frow' }, h('label', {}, label), h('div', {}, value));
  const list = (items) => (items && items.length ? items.map((x, i) => [i ? ', ' : '', mono(x)]) : h('span', { class: 'muted' }, 'none found'));
  const settings = Object.entries((n.config || {}).settings || {});
  const edge = (e, side) => h('div', { class: 'fedge' },
    h('button', { type: 'button', class: 'linkish mono', onclick: () => select(side === 'in' ? e.source : e.target) }, side === 'in' ? e.source_name : e.target_name),
    e.label ? h('span', { class: 'muted' }, ` when “${e.label}”`) : null, e.router ? h('span', { class: 'muted' }, ` · ${e.router}`) : null,
    e.provenance !== 'source_verified' ? h('span', { class: `chip ${PROV_TONE[e.provenance]}`, title: e.method }, PROVENANCE[e.provenance].toLowerCase()) : null);
  const kindWhy = (v.evidence.find((e) => e.id === (n.evidence || {}).kind) || {}).what;
  return h('div', {},
    h('div', { class: 'fnodehead' }, h('h2', { class: 'mono' }, n.name),
      h('span', { class: `chip neutral kindchip kind-${n.kind}`, title: kindWhy || '' }, KIND[n.kind] || n.kind),
      h('span', { class: `chip ${PROV_TONE[n.provenance]}` }, PROVENANCE[n.provenance])),
    n.description ? h('p', {}, n.description) : h('p', { class: 'muted' }, 'Its implementation has no description.'),
    kindWhy ? h('p', { class: 'muted fwhy' }, n.kind_basis === 'name' ? '~ ' : '', kindWhy.replace(/^`[^`]+` is an? /, 'A ')) : null,
    row('Implemented', n.implemented ? mono(n.implemented) : h('span', { class: 'chip fail' }, 'not found in the source')),
    row('Reads', list(n.reads)), row('Returns', list(n.writes)),
    n.tools && n.tools.length ? row('Tools', list(n.tools)) : null,
    settings.length ? row('Settings', settings.map(([k, x]) => h('div', {}, mono(`${k} = ${x.value === null ? '(not a literal)' : JSON.stringify(x.value)}`), h('span', { class: 'muted' }, ` · ${x.defined}`)))) : null,
    n.config && n.config.retry ? row('Retry', mono(n.config.retry)) : null,
    row('Errors', n.handles_errors === true ? 'caught inside the step (try/except)' : n.handles_errors === false ? 'not caught inside the step' : h('span', { class: 'muted' }, 'not known')),
    row('Comes from', n.incoming.length ? n.incoming.map((e) => edge(e, 'in')) : h('span', { class: 'muted' }, 'nothing')),
    row('Goes to', n.outgoing.length ? n.outgoing.map((e) => edge(e, 'out')) : h('span', { class: 'muted' }, 'nothing')),
    row('Run time', !v.runtime ? h('span', { class: 'chip none', title: 'No recorded execution touches this workflow.' }, 'not measured')
      : !v.runtime.seen ? h('span', { class: 'chip none', title: 'That does not mean it never runs.' }, `not seen in ${v.runtime.what}`)
        : [h('div', {}, `ran in ${v.runtime.seen.executions} of ${v.runtime.executions} executions, ${v.runtime.seen.visits} visits`),
          h('div', { class: 'muted' }, v.runtime.seen.mean_s === null ? 'no timing recorded' : `mean ${v.runtime.seen.mean_s} s · longest ${v.runtime.seen.max_s} s`),
          ...v.runtime.failures.slice(0, 3).map((f) => h('div', {}, h('span', { class: 'chip fail' }, f.trace), ' ', f.error)),
          h('div', { class: 'muted' }, `from ${v.runtime.what}`)]),
    v.source && v.source.excerpt ? h('details', { class: 'fsource', open: true }, h('summary', {}, 'Source ', h('span', { class: 'muted mono' }, v.source.ref)), h('pre', {}, v.source.excerpt)) : null);
}

function answerCard(a, select) {
  const marks = { fact: '', inference: '~', not_known: '?', measured: '◆' };
  const titles = { fact: 'Read from the source', inference: 'Deduced, not stated in the source', not_known: 'Not known', measured: 'Measured in recorded executions' };
  const byId = new Map((a.evidence || []).map((e) => [e.id, e]));
  const cite = (id) => {
    const e = byId.get(id);
    return h('button', { type: 'button', class: 'cite', title: e ? `${e.what}${e.ref ? '\n' + e.ref : ''}` : 'not in the evidence', onclick: () => { if (e && e.node) select(e.node); } }, id);
  };
  const head = a.mode === 'model' ? `A model wrote this · ${a.model}` : a.mode === 'error' ? 'Error' : `About ${a.topic} · assembled by rules, no model`;
  const body = [];
  if (a.note) body.push(h('p', { class: 'muted' }, a.note));
  if (a.text) body.push(h('div', { class: 'modeltext' }, a.text.split(/\n{2,}/).map((p) => h('p', {}, p))));
  if (a.statements && a.statements.length) {
    body.push(h('ul', { class: 'stmts' }, a.statements.map((st) => h('li', { class: `st ${st.kind}`, title: titles[st.kind] },
      h('span', { class: 'mk' }, marks[st.kind]), h('span', {}, st.text, ' ', st.evidence.map(cite))))));
  }
  if (a.mode === 'model') {
    const c = a.citations || { verified: [], unverified: [] };
    body.push(h('p', { class: 'muted' }, `${c.verified.length} citation${c.verified.length === 1 ? '' : 's'} found in the evidence`,
      c.unverified.length ? h('span', { class: 'chip fail' }, `${c.unverified.length} not in the evidence: ${c.unverified.join(', ')}`) : null));
  }
  if (a.evidence && a.evidence.length) {
    body.push(h('details', { class: 'fevidence' }, h('summary', {}, `Evidence (${a.evidence.length})`),
      a.evidence.map((e) => h('div', {}, mono(e.id), ' ', e.what, e.ref ? h('span', { class: 'muted mono' }, ` — ${e.ref}`) : null))));
  }
  return h('div', { class: `msg ai${a.mode === 'model' ? ' said' : ''}` }, h('label', {}, head), body);
}
