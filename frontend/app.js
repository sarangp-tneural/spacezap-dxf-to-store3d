// The upload page: pick a DXF -> POST it -> show progress -> show the 3D store and its details.
// All the 3D work is in viewer/StoreViewer.js (the same viewer the standalone viewer.html uses).
import { StoreViewer } from './viewer/StoreViewer.js';

const $ = (id) => document.getElementById(id);
const screens = { upload: $('upload'), progress: $('progress'), result: $('result') };

const state = { file: null, guidelines: null, scene: null, viewer: null, busy: false };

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

function fill(listId, items) {                       // text only: scene content is never inserted as HTML
  const ul = $(listId);
  ul.replaceChildren(...items.map((text) => Object.assign(document.createElement('li'), { textContent: text })));
}

const ERROR_TITLES = {
  not_a_dxf: 'That is not a DXF file.', unsupported_units: 'Unsupported units.', no_walls: 'No walls found.',
  too_large: 'File too large.', bad_guidelines: 'Guidelines not readable.', internal: 'Something went wrong on the server.',
};

// ---------------------------------------------------------------- choosing files

function chooseFile(file) {
  state.file = file;
  $('drop').classList.toggle('has-file', !!file);
  $('drop-title').textContent = file ? file.name : 'Drop a .dxf here, or click to choose';
  $('drop-sub').textContent = file ? `${(file.size / 1024).toFixed(0)} KB` : 'Millimetres, centimetres, metres, inches or feet';
  $('go').disabled = !file;
}

$('file').onchange = (e) => chooseFile(e.target.files[0] || null);
$('guidelines').onchange = (e) => { state.guidelines = e.target.files[0] || null; };
const drop = $('drop');
drop.onkeydown = (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); $('file').click(); } };
drop.ondragover = (e) => { e.preventDefault(); drop.classList.add('over'); };
drop.ondragleave = () => drop.classList.remove('over');
drop.ondrop = (e) => {
  e.preventDefault();
  drop.classList.remove('over');
  const file = e.dataTransfer.files[0];
  if (!file) return;
  if (!file.name.toLowerCase().endsWith('.dxf')) return showError('That is not a DXF file.', `${file.name} does not end in .dxf`);
  chooseFile(file);
};

// ---------------------------------------------------------------- talking to the server

async function submit(regenerate = false) {
  if (!state.file || state.busy) return;
  state.busy = true;
  $('error').hidden = true;
  $('steps').replaceChildren();
  show('progress');
  const started = Date.now();
  const timer = setInterval(() => { $('elapsed').textContent = Math.round((Date.now() - started) / 1000); }, 500);

  const form = new FormData();
  form.append('file', state.file);
  form.append('brand_hint', $('hint').value.trim());
  form.append('self_check', $('selfcheck').checked ? 'true' : 'false');
  form.append('regenerate', regenerate ? 'true' : 'false');
  if (state.guidelines) form.append('guidelines', state.guidelines);

  try {
    const res = await fetch('/api/scene/stream', { method: 'POST', body: form });
    if (!res.ok) {                                   // checked up front: bad file, too large, no walls, ...
      const body = await res.json().catch(() => ({}));
      const err = body.error || { code: 'internal', message: `server answered ${res.status}` };
      throw Object.assign(new Error(err.message), { code: err.code });
    }
    await readStream(res);
  } catch (err) {
    show('upload');
    showError(ERROR_TITLES[err.code] || 'Could not build the store.', err.message);
  } finally {
    clearInterval(timer);
    state.busy = false;
  }
}

async function readStream(res) {
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  let done = false;
  while (!done) {
    const chunk = await reader.read();
    done = chunk.done;
    buffer += decoder.decode(chunk.value || new Uint8Array(), { stream: !done });
    const lines = buffer.split('\n');
    buffer = lines.pop();
    for (const line of lines) {
      if (!line.trim()) continue;
      const event = JSON.parse(line);
      if (event.type === 'progress') {
        $('steps').append(Object.assign(document.createElement('li'), { textContent: event.message }));
      } else if (event.type === 'error') {
        throw Object.assign(new Error(event.message), { code: event.code });
      } else if (event.type === 'result') {
        showResult(event.scene, event.info);
      }
    }
  }
}

// ---------------------------------------------------------------- the result

function ensureViewer() {
  if (state.viewer) return state.viewer;
  state.viewer = new StoreViewer($('stage'), {
    onSelect: (d) => {
      const box = $('inspect');
      box.replaceChildren();
      if (!d) { box.append(Object.assign(document.createElement('span'), { className: 'muted', textContent: 'Click a fixture to inspect it.' })); return; }
      box.append(Object.assign(document.createElement('strong'), { textContent: d.display_name }),
                 document.createElement('br'),
                 `${d.sub_brand || 'no sub-brand'} · zone ${d.zone} · block ${d.block}`, document.createElement('br'),
                 `${d.size_mm[0]} × ${d.size_mm[1]} mm · height ${d.height_mm} mm`);
    },
  });
  return state.viewer;
}

function markView(view) {
  document.querySelectorAll('#views button').forEach((b) => b.classList.toggle('on', b.dataset.view === view));
}

function showResult(scene, info = {}) {
  state.scene = scene;
  show('result');                                    // the viewer needs a visible container to measure
  const viewer = ensureViewer();
  viewer.resize();
  viewer.load(scene);
  viewer.setWallMode($('walls').value);
  markView('iso');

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
    $('selfcheck-report').replaceChildren(...lines.map((t) => Object.assign(document.createElement('p'), { textContent: t })));
  }
  const parts = [];
  if (info.calls !== undefined) parts.push(`${info.calls} Claude call${info.calls === 1 ? '' : 's'}`);
  if (info.input_tokens) parts.push(`${Math.round(info.input_tokens / 1000)}k in / ${Math.round((info.output_tokens || 0) / 1000)}k out tokens`);
  if (info.cached_blocks && info.cached_blocks.length) parts.push(`${info.cached_blocks.length} designs from the cache`);
  $('usage').textContent = parts.join(' · ');
  $('regen').hidden = !state.file;                   // regenerate needs the original DXF (not available after "Load scene.json")
}

// ---------------------------------------------------------------- buttons

$('form').onsubmit = (e) => { e.preventDefault(); submit(false); };
$('regen').onclick = () => submit(true);
$('again').onclick = () => { show('upload'); };
$('download').onclick = () => {
  const name = (state.scene.source.file || 'store').replace(/\.dxf$/i, '') + '.scene.json';
  const link = Object.assign(document.createElement('a'), {
    href: URL.createObjectURL(new Blob([JSON.stringify(state.scene, null, 1)], { type: 'application/json' })), download: name });
  link.click();
  URL.revokeObjectURL(link.href);
};
document.querySelectorAll('#views button').forEach((b) => b.onclick = () => { state.viewer.setView(b.dataset.view); markView(b.dataset.view); });
$('walls').onchange = () => state.viewer && state.viewer.setWallMode($('walls').value);
$('panel-toggle').onclick = () => {
  const closed = $('panel').classList.toggle('closed');
  $('panel-toggle').setAttribute('aria-expanded', String(!closed));
};

// "Load a saved scene.json": skips the server entirely
$('load-btn').onclick = () => $('load').click();
$('load').onchange = async (e) => {
  const file = e.target.files[0];
  e.target.value = '';
  if (!file) return;
  try {
    const scene = JSON.parse(await file.text());
    if (scene.schema_version !== 1 || !Array.isArray(scene.items) || !scene.fixture_designs) throw new Error('missing schema_version 1, items or fixture_designs');
    state.file = null;                               // nothing to regenerate from
    showResult(scene, {});
  } catch (err) {
    showError('That scene.json cannot be shown.', err.message);
  }
};

// the server tells us whether AI is configured, and the self-check default
fetch('/api/health').then((r) => r.json()).then((h) => {
  $('ai-note').hidden = h.ai_configured;
  $('selfcheck').checked = !!h.self_check_default && h.ai_configured;
  $('selfcheck').disabled = !h.ai_configured;
}).catch(() => {});
