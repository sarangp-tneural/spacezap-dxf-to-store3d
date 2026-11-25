// The upload page: pick DXF(s) -> POST -> progress -> the 3D store, its retail-rule report, and layout options.
// All the 3D work is in viewer/StoreViewer.js (the same viewer the standalone viewer.html uses).
import { StoreViewer } from './viewer/StoreViewer.js';

const $ = (id) => document.getElementById(id);
const screens = { upload: $('upload'), progress: $('progress'), result: $('result') };

// options: one entry per layout shown, { name, file (the DXF, or null), scene, info }. Several uploaded plans = several options.
window.__store3d = null;                              // test hook: the page's state, for tools/e2e_check.py
const state = { files: [], guidelines: null, options: [], current: 0, viewer: null, busy: false, activeRule: null };

window.__store3d = state;

// ---------------------------------------------------------------- small helpers

function show(name) {
  for (const [key, el] of Object.entries(screens)) el.hidden = key !== name;
}

function showError(title, text) {
  $('error-title').textContent = title;
  $('error-text').textContent = text;
  $('error').hidden = false;
}
$('error-close').onclick = () => { $('error').hidden = true; };

function el(tag, props = {}, ...children) {            // text only: scene content is never inserted as HTML
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children);
  return node;
}

function fill(listId, items) {
  $(listId).replaceChildren(...items.map((text) => el('li', { textContent: text })));
}

const ERROR_TITLES = {
  not_a_dxf: 'That is not a DXF file.', unsupported_units: 'Unsupported units.', no_walls: 'No walls found.',
  too_large: 'File too large.', bad_guidelines: 'Guidelines not readable.', bad_scene: 'That scene cannot be checked.',
  internal: 'Something went wrong on the server.',
};
const fail = (err) => ERROR_TITLES[err.code] || 'Could not build the store.';

const stem = (name) => name.replace(/\.(dxf|scene\.json|json)$/i, '');

// ---------------------------------------------------------------- choosing files

function chooseFiles(files) {
  state.files = files;
  $('drop').classList.toggle('has-file', files.length > 0);
  $('drop-title').textContent = files.length === 0 ? 'Drop a .dxf here, or click to choose'
    : files.length === 1 ? files[0].name : `${files.length} plans: ${files.map((f) => f.name).join(', ')}`;
  $('drop-sub').textContent = files.length === 0 ? 'Several plans of one store = layout options to compare'
    : files.length === 1 ? `${(files[0].size / 1024).toFixed(0)} KB` : 'They will be shown as layout options';
  $('go').disabled = files.length === 0;
}

$('file').onchange = (e) => chooseFiles([...e.target.files]);
$('guidelines').onchange = (e) => { state.guidelines = e.target.files[0] || null; };
const drop = $('drop');
drop.onkeydown = (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); $('file').click(); } };
drop.ondragover = (e) => { e.preventDefault(); drop.classList.add('over'); };
drop.ondragleave = () => drop.classList.remove('over');
drop.ondrop = (e) => {
  e.preventDefault();
  drop.classList.remove('over');
  const files = [...e.dataTransfer.files];
  const bad = files.find((f) => !f.name.toLowerCase().endsWith('.dxf'));
  if (bad) return showError('That is not a DXF file.', `${bad.name} does not end in .dxf`);
  if (files.length) chooseFiles(files);
};

// ---------------------------------------------------------------- talking to the server

/** POST something that answers with newline-delimited JSON; returns the `result` event. `label` prefixes progress lines. */
async function streamRequest(url, init, label = '') {
  const res = await fetch(url, init);
  if (!res.ok) {                                       // checked up front: bad file, too large, no walls, ...
    const body = await res.json().catch(() => ({}));
    const err = body.error || { code: 'internal', message: `server answered ${res.status}` };
    throw Object.assign(new Error(err.message), { code: err.code });
  }
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '', done = false, result = null;
  while (!done) {
    const chunk = await reader.read();
    done = chunk.done;
    buffer += decoder.decode(chunk.value || new Uint8Array(), { stream: !done });
    const lines = buffer.split('\n');
    buffer = lines.pop();
    for (const line of lines) {
      if (!line.trim()) continue;
      const event = JSON.parse(line);
      if (event.type === 'progress') $('steps').append(el('li', { textContent: label + event.message }));
      else if (event.type === 'error') throw Object.assign(new Error(event.message), { code: event.code });
      else if (event.type === 'result') result = event;
    }
  }
  if (!result) throw Object.assign(new Error('the server ended without a result'), { code: 'internal' });
  return result;
}

function startProgress(title) {
  state.busy = true;
  $('error').hidden = true;
  $('steps').replaceChildren();
  $('progress-title').textContent = title;
  show('progress');
  const started = Date.now();
  const timer = setInterval(() => { $('elapsed').textContent = Math.round((Date.now() - started) / 1000); }, 500);
  return () => { clearInterval(timer); state.busy = false; };
}

function planForm(file, regenerate) {
  const form = new FormData();
  form.append('file', file);
  form.append('brand_hint', $('hint').value.trim());
  form.append('self_check', $('selfcheck').checked ? 'true' : 'false');
  form.append('regenerate', regenerate ? 'true' : 'false');
  if (state.guidelines) form.append('guidelines', state.guidelines);
  return form;
}

/** Build one option per DXF (one after another: the design cache makes later ones cheap). */
async function submit(regenerate = false) {
  if (state.busy) return;
  const files = regenerate ? [state.options[state.current].file] : state.files;
  if (!files.length || !files[0]) return;
  const stop = startProgress(files.length > 1 ? `Building ${files.length} layouts` : 'Building your store');
  const built = [], problems = [];
  try {
    for (const [i, file] of files.entries()) {
      const label = files.length > 1 ? `[${i + 1}/${files.length} ${file.name}] ` : '';
      try {
        const done = await streamRequest('api/scene/stream', { method: 'POST', body: planForm(file, regenerate) }, label);
        built.push({ name: file.name, file, scene: done.scene, info: done.info });
      } catch (err) {
        problems.push(`${file.name}: ${err.message}`);
        if (files.length === 1) throw err;
      }
    }
    if (!built.length) throw Object.assign(new Error(problems.join(' · ')), { code: 'internal' });
    if (regenerate) state.options[state.current] = built[0];
    else { state.options = built; state.current = 0; }
    showOption(state.current);
    if (problems.length) showError(`${problems.length} plan(s) could not be built.`, problems.join(' · '));
  } catch (err) {
    show(state.options.length ? 'result' : 'upload');
    showError(fail(err), err.message);
  } finally {
    stop();
  }
}

async function ensureRules(scene) {                    // a loaded scene.json may have none: ask the server (no AI needed)
  if (scene.rules) return;
  try {
    const res = await fetch('api/rules', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(scene) });
    if (res.ok) scene.rules = await res.json();
  } catch { /* the page still works without the rule panel */ }
}

// ---------------------------------------------------------------- the result

function ensureViewer() {
  if (state.viewer) return state.viewer;
  state.viewer = new StoreViewer($('stage'), {
    onSelect: (d) => {
      const box = $('inspect');
      box.replaceChildren();
      if (!d) { box.append(el('span', { className: 'muted', textContent: 'Click a fixture to inspect it.' })); return; }
      box.append(el('strong', { textContent: d.display_name }), el('br'),
                 `${d.sub_brand || 'no sub-brand'} · zone ${d.zone} · block ${d.block}`, el('br'),
                 `${d.size_mm[0]} × ${d.size_mm[1]} mm · height ${d.height_mm} mm`);
    },
  });
  return state.viewer;
}

function syncWalkUi() {                                // the arrow pad and hint only make sense while walking
  const walking = state.viewer && state.viewer.view === 'walk';
  $('pad').hidden = $('hint').hidden = !walking;
  $('t-zones').disabled = !!walking;
}

function markView(view) {
  document.querySelectorAll('#views button').forEach((b) => b.classList.toggle('on', b.dataset.view === view));
}

const score = (scene) => (scene.rules ? `${scene.rules.passed}/${scene.rules.total}` : '–');

async function showOption(index) {
  state.current = index;
  const option = state.options[index];
  await ensureRules(option.scene);
  const { scene, info } = option;
  show('result');                                      // the viewer needs a visible container to measure
  const viewer = ensureViewer();
  viewer.resize();
  viewer.load(scene);
  viewer.setWallMode($('walls').value);
  markView('iso');
  syncWalkUi();
  state.activeRule = null;
  $('panel').scrollTop = 0;

  $('bar-sub').textContent = `${(scene.size[0] / 1000).toFixed(1)} × ${(scene.size[1] / 1000).toFixed(1)} m · ${scene.items.length} fixtures`;
  $('brand-name').textContent = scene.brand.name;
  $('brand-sub').textContent = `${scene.store_type} · ${(scene.size[0] / 1000).toFixed(1)} × ${(scene.size[1] / 1000).toFixed(1)} m · ` +
                               `${scene.items.length} fixtures · ${scene.source.file}`;
  const conf = Math.round((scene.brand.confidence || 0) * 100);
  $('conf-bar').style.width = `${conf}%`;
  $('conf-text').textContent = `Brand confidence ${conf}%`;
  fill('assumptions', scene.assumptions);
  fill('warnings', scene.warnings);
  $('n-assume').textContent = scene.assumptions.length;
  $('n-warn').textContent = scene.warnings.length;

  const sc = scene.self_check;
  $('sc-block').hidden = !sc;
  if (sc) {
    const lines = sc.rounds.map((r) => `Round ${r.round}: ${r.verdict === 'ok' ? 'looks fine' : `${r.problems.length} problem(s), fixed ${r.fixed_blocks.length} design(s) and ${r.fixed_items.length} item direction(s)`}`);
    $('selfcheck-report').replaceChildren(...lines.map((t) => el('p', { textContent: t })));
  }
  const parts = [];
  if (info && info.calls !== undefined) parts.push(`${info.calls} Claude call${info.calls === 1 ? '' : 's'}`);
  if (info && info.input_tokens) parts.push(`${Math.round(info.input_tokens / 1000)}k in / ${Math.round((info.output_tokens || 0) / 1000)}k out tokens`);
  if (info && info.cached_blocks && info.cached_blocks.length) parts.push(`${info.cached_blocks.length} designs from the cache`);
  $('usage').textContent = parts.join(' · ');
  $('regen').hidden = !option.file;                    // regenerate needs the original DXF (not there after "Load scene.json")
  $('improve').hidden = !scene.rules;
  renderRules(scene);
  renderOptions();
}

// ---------------------------------------------------------------- retail rules (6.2)

function renderRules(scene) {
  const report = scene.rules;
  $('rules-block').hidden = !report;
  if (!report) return;
  $('rules-score').textContent = `${report.passed}/${report.total}`;
  $('score-block').classList.toggle('all', report.passed === report.total);
  $('rules').replaceChildren(...report.rules.map((rule) => {
    const kind = rule.passed === true ? 'pass' : rule.passed === false ? 'fail' : 'na';
    const mark = { pass: '✓', fail: '✗', na: '–' }[kind];
    const row = el('button', { className: `rule ${kind}`, type: 'button', disabled: rule.items.length === 0,
                               title: rule.items.length ? 'Outline the fixtures involved' : '' },
                   el('span', { className: 'mark', textContent: mark, ariaHidden: 'true' }),
                   el('span', { textContent: rule.title }), el('span', { className: 'why', textContent: rule.message }));
    row.setAttribute('aria-label', `${rule.title}: ${kind === 'pass' ? 'passes' : kind === 'fail' ? 'fails' : 'not applicable'}. ${rule.message}`);
    row.onclick = () => {
      state.activeRule = state.activeRule === rule.id ? null : rule.id;
      state.viewer.highlight(state.activeRule ? rule.items : []);
      document.querySelectorAll('#rules .rule').forEach((r) => r.classList.remove('on'));
      if (state.activeRule) row.classList.add('on');
    };
    return el('li', {}, row);
  }));
}

// ---------------------------------------------------------------- layout options (6.3)

/** A small plan drawing of a scene: the outline and every fixture footprint (numbers only, nothing from scene text). */
function miniPlan(scene) {
  const [sx, sy] = scene.size, ns = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(ns, 'svg');
  const pad = Math.max(sx, sy) * 0.03;
  svg.setAttribute('viewBox', `${-pad} ${-pad} ${sx + 2 * pad} ${sy + 2 * pad}`);
  svg.setAttribute('aria-hidden', 'true');
  const add = (tag, attrs) => { const n = document.createElementNS(ns, tag); for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v); svg.append(n); };
  const flip = (y) => sy - y;                          // plan y goes up, svg y goes down
  if (scene.outline) {
    add('polygon', { points: scene.outline.map(([x, y]) => `${x},${flip(y)}`).join(' '), fill: 'currentColor', 'fill-opacity': '.08',
                     stroke: 'currentColor', 'stroke-opacity': '.6', 'stroke-width': pad });
  }
  for (const it of scene.items) {
    const [x0, y0, x1, y1] = it.b;
    add('rect', { x: x0, y: flip(y1), width: x1 - x0, height: y1 - y0, fill: 'currentColor', 'fill-opacity': '.55' });
  }
  return svg;
}

function renderOptions() {
  const many = state.options.length > 1;
  $('options').hidden = !many;
  if (!many) return;
  const best = Math.max(...state.options.map((o) => (o.scene.rules ? o.scene.rules.passed : -1)));
  $('option-list').replaceChildren(...state.options.map((o, i) => {
    const sc = o.scene;
    const all = sc.rules && sc.rules.passed === sc.rules.total;
    const text = el('span', { className: 'info' },
      el('span', { className: 'name', textContent: `#${i + 1} ${stem(o.name)}` }),
      el('span', { className: 'sub', textContent: `${sc.items.length} fixtures` }),
      el('span', { className: `score${all ? ' all' : ''}`, textContent: sc.rules ? `${score(sc)} rules met` : '' }));
    if (sc.rules && sc.rules.passed === best) text.append(el('span', { className: 'best', textContent: 'most rules passed' }));
    const card = el('button', { className: 'option', type: 'button' }, miniPlan(sc), text);
    card.setAttribute('role', 'radio');
    card.setAttribute('aria-checked', String(i === state.current));
    card.onclick = () => showOption(i);
    return card;
  }));

  // comparison table: one row per rule, one column per option
  const withRules = state.options.filter((o) => o.scene.rules);
  const table = $('compare-table');
  if (!withRules.length) { table.replaceChildren(); return; }
  const head = el('tr', {}, el('th', { textContent: 'Rule' }),
                  ...state.options.map((o, i) => el('th', { textContent: `#${i + 1}`, title: o.name })));
  const rows = withRules[0].scene.rules.rules.map((rule, r) => el('tr', {},
    el('td', { textContent: rule.title }),
    ...state.options.map((o) => {
      const mine = o.scene.rules && o.scene.rules.rules[r];
      const p = mine ? mine.passed : null;
      return el('td', { className: p === true ? 'p' : p === false ? 'f' : '', textContent: p === true ? '✓' : p === false ? '✗' : '–' });
    })));
  table.replaceChildren(head, ...rows,
    el('tr', {}, el('td', { textContent: 'Passed' }), ...state.options.map((o) => el('td', { textContent: score(o.scene) }))));
}

// ---------------------------------------------------------------- suggest a better layout (6.4)

$('improve').onclick = async () => {
  if (state.busy) return;
  const base = state.options[state.current];
  const stop = startProgress('Looking for a better layout');
  try {
    const done = await streamRequest('api/layout/stream', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(base.scene) });
    state.options.push({ name: `AI proposal for ${stem(base.name)}`, file: null, scene: done.scene, info: done.info });
    await showOption(state.options.length - 1);
    const p = done.scene.layout_proposal;
    showError('Layout proposal ready.', `${p.score_before.passed}/${p.score_before.total} → ${p.score_after.passed}/${p.score_after.total} rules pass, ` +
              `${p.moves.length} fixture(s) moved. It was added to the layout options: compare it with the original.`);
    $('error').classList.add('info');
  } catch (err) {
    show('result');
    showError(fail(err), err.message);
  } finally {
    stop();
  }
};

// ---------------------------------------------------------------- buttons

$('form').onsubmit = (e) => { e.preventDefault(); submit(false); };
$('regen').onclick = () => submit(true);
$('again').onclick = () => { show('upload'); };
$('download').onclick = () => {
  const scene = state.options[state.current].scene;
  const name = stem(scene.source.file || 'store') + '.scene.json';
  const link = Object.assign(document.createElement('a'), {
    href: URL.createObjectURL(new Blob([JSON.stringify(scene, null, 1)], { type: 'application/json' })), download: name });
  link.click();
  URL.revokeObjectURL(link.href);
};
document.querySelectorAll('#views button').forEach((b) => b.onclick = () => { state.viewer.setView(b.dataset.view); markView(b.dataset.view); syncWalkUi(); });
$('t-labels').onclick = (e) => { const on = e.currentTarget.getAttribute('aria-pressed') !== 'true'; e.currentTarget.setAttribute('aria-pressed', String(on)); state.viewer.setLabels(on); };
$('t-zones').onclick = (e) => { const on = e.currentTarget.getAttribute('aria-pressed') !== 'true'; e.currentTarget.setAttribute('aria-pressed', String(on)); state.viewer.setZoneNames(on); };
document.querySelectorAll('#pad button').forEach((b) => {      // hold a pad button = hold the key
  b.addEventListener('pointerdown', (e) => { e.preventDefault(); state.viewer.keys.add(b.dataset.k); });
  for (const ev of ['pointerup', 'pointerleave', 'pointercancel']) b.addEventListener(ev, () => state.viewer.keys.delete(b.dataset.k));
});
$('walls').onchange = () => state.viewer && state.viewer.setWallMode($('walls').value);
$('panel-toggle').onclick = () => {
  const closed = $('panel').classList.toggle('closed');
  $('panel-toggle').setAttribute('aria-expanded', String(!closed));
};
$('error').addEventListener('click', () => $('error').classList.remove('info'));

// "Load a saved scene.json" (one or several: several are shown as options): skips the server except for the rule check
$('load-btn').onclick = () => $('load').click();
$('load').onchange = async (e) => {
  const files = [...e.target.files];
  e.target.value = '';
  if (!files.length) return;
  try {
    const options = [];
    for (const file of files) {
      const scene = JSON.parse(await file.text());
      if (scene.schema_version !== 1 || !Array.isArray(scene.items) || !scene.fixture_designs) {
        throw new Error(`${file.name}: missing schema_version 1, items or fixture_designs`);
      }
      options.push({ name: file.name, file: null, scene, info: {} });
    }
    state.options = options;
    await showOption(0);
  } catch (err) {
    showError('That scene.json cannot be shown.', err.message);
  }
};

// the server tells us whether AI is configured, and the self-check default
fetch('api/health').then((r) => r.json()).then((h) => {
  $('ai-note').hidden = h.ai_configured;
  $('selfcheck').checked = !!h.self_check_default && h.ai_configured;
  $('selfcheck').disabled = !h.ai_configured;
}).catch(() => {});
