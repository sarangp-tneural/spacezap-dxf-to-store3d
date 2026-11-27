// Brand-library front end: pick/create a brand, upload a DXF, stream the agent's progress, show the 3D page.
const $ = id => document.getElementById(id);
const OTHER = '__other__';
let busy = false;
const BRAND_KEY = 'store3d.brand';
const SHOW_LIBRARY_MODE = false;      // true brings back the Fixtures / Components lists (and uncomment the Generate 3D / Research buttons in index.html)

// ---- file picker: click, keyboard, or drag & drop
const fileInput = $('file');
function showFile() {
  const f = fileInput.files[0];
  $('drop').classList.toggle('hidden', !!f); $('picked').classList.toggle('hidden', !f);
  if (f) { $('pname').textContent = f.name; $('psize').textContent = f.size >= 1048576 ? (f.size / 1048576).toFixed(1) + ' MB' : Math.max(1, Math.round(f.size / 1024)) + ' KB'; }
}
function takeFile(f) {
  if (!f) return;
  if (!/\.dxf$/i.test(f.name)) return say('That is not a .dxf file.', true);
  const dt = new DataTransfer(); dt.items.add(f); fileInput.files = dt.files; showFile();
  say('Ready: ' + f.name + '. Choose a brand and press Full quality.');
}
$('drop').onclick = () => fileInput.click();
$('drop').onkeydown = e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); fileInput.click(); } };
fileInput.onchange = () => takeFile(fileInput.files[0]);
$('pclear').onclick = () => { fileInput.value = ''; showFile(); };
for (const ev of ['dragenter', 'dragover']) $('drop').addEventListener(ev, e => { e.preventDefault(); $('drop').classList.add('over'); });
for (const ev of ['dragleave', 'drop']) $('drop').addEventListener(ev, e => { e.preventDefault(); $('drop').classList.remove('over'); });
$('drop').addEventListener('drop', e => takeFile(e.dataTransfer.files[0]));
addEventListener('dragover', e => e.preventDefault()); addEventListener('drop', e => e.preventDefault());   // a miss must not open the file in the tab

// ---- optional plan preview image (sent with the DXF in Full quality)
function showPreview() {
  const f = $('pvfile').files[0];
  $('pvbtn').classList.toggle('hidden', !!f); $('pvpicked').classList.toggle('hidden', !f);
  if (f) $('pvname').textContent = f.name;
}
$('pvbtn').onclick = () => $('pvfile').click();
$('pvfile').onchange = showPreview;
$('pvclear').onclick = () => { $('pvfile').value = ''; showPreview(); };

function say(text, err) { $('banner').textContent = text; $('banner').className = err ? 'err' : ''; }
function logLine(kind, text) {
  const l = $('log'), d = document.createElement('div'); d.className = 'e ' + kind;
  d.innerHTML = `<b>${kind}</b>` + esc(text); l.appendChild(d); l.scrollTop = l.scrollHeight;
}
function clearLog(title) { $('log').textContent = ''; $('logtitle').textContent = title ? '· ' + title : ''; }
function progress(ev) {
  logLine(ev.kind || 'info', ev.message);
  if (ev.kind === 'text' || !ev.kind || ev.kind === 'info') say(ev.message.split('\n')[0].slice(0, 160));
}
let aborter = null, cancelled = false;
function setBusy(on) { busy = on; if ($('go')) $('go').disabled = on; if ($('research')) $('research').disabled = on;
  $('full').disabled = on; $('profgen').disabled = on; $('cancel').classList.toggle('hidden', !on); $('cancel').disabled = false; }
$('cancel').onclick = () => { if (!aborter) return; cancelled = true; $('cancel').disabled = true; say('Cancelling…'); aborter.abort(); };
function fmt(n) { return n >= 1000 ? (n / 1000).toFixed(1) + 'K' : String(n); }

async function loadBrands(select) {
  const { brands } = await (await fetch('/api/brands')).json();
  $('brand').innerHTML = brands.map(b => `<option value="${b.id}">${esc(b.name)} (${b.fixtures} fixtures)</option>`).join('')
    + `<option value="${OTHER}">Other…</option>`;
  let saved = null; try { saved = localStorage.getItem(BRAND_KEY); } catch {}
  if (select && brands.some(b => b.id === select)) $('brand').value = select;
  else if (saved && brands.some(b => b.id === saved)) $('brand').value = saved;       // the brand stays selected after a reload
  else if (!brands.length) $('brand').value = OTHER;
  onBrand();
}
function esc(s) { return String(s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c])); }

function onBrand() {
  const other = $('brand').value === OTHER;
  $('other').classList.toggle('hidden', !other);
  if (!other) { try { localStorage.setItem(BRAND_KEY, $('brand').value); } catch {} }
  if (other) { lastImages = 0; profHint(); renderProfile({}); $('photos').innerHTML = '<div class="empty" style="color:#8a9a95;font-size:12px">The brand is created when you add photos or generate.</div>'; }
  else loadPhotos($('brand').value);
  if (other) { $('lib').innerHTML = '<div class="empty">A new brand starts with an empty kit. It is saved when you add photos or run Full quality.</div>'; return; }
  loadLibrary($('brand').value); loadPlans($('brand').value); loadRuns($('brand').value);
}

let lastImages = 0;
function profHint() {       // says exactly what Generate profile will use, so nothing depends on the Full quality options
  const n = lastImages || 0, web = $('profweb').checked || !n;
  $('profweb').disabled = !n;
  if (!n) $('profweb').checked = true;
  $('profhint').textContent = 'Will use: ' + [n ? `${n} photo${n === 1 ? '' : 's'} (all, even ones studied before)` : '', web ? 'web search' : ''].filter(Boolean).join(' + ')
    + (n ? '' : ' (no photos added yet)') + '. Replaces the notes with a fresh, merged summary.';
}          // how many photos the selected brand has (the Generate profile button uses it)
async function loadPhotos(id) {
  const r = await fetch(`/api/brands/${encodeURIComponent(id)}/images`);
  if (!r.ok) return;
  const { images, max } = await r.json();
  lastImages = images.length; profHint();
  $('photos').innerHTML = images.length ? images.map(i =>
    `<div class="ph"><img src="${esc(i.url)}" alt="${esc(i.name)}" title="${esc(i.name)}${i.studied ? ' (studied: its look is in the brand profile)' : ' (new: will be studied on the next run)'}" loading="lazy" data-full="${esc(i.url)}">` +
    (i.studied ? '<span class="tick">✓ studied</span>' : '') +
    `<button type="button" data-del-photo="${esc(i.id)}" title="Remove" aria-label="Remove photo">✕</button></div>`).join('')
    : '<div class="empty" style="color:#8a9a95;font-size:12px">No photos yet.</div>';
  $('addphotos').disabled = images.length >= max;
  $('addphotos').textContent = images.length >= max ? `Library full (${max})` : `+ Add photos (${images.length}/${max})`;
}
$('addphotos').onclick = () => $('photofile').click();
$('photofile').onchange = async () => {
  const files = [...$('photofile').files]; $('photofile').value = '';
  if (!files.length) return;
  const brandId = await resolveBrand(); if (!brandId) return;
  const fd = new FormData(); files.forEach(f => fd.append('files', f));
  const r = await fetch(`/api/brands/${encodeURIComponent(brandId)}/images`, { method: 'POST', body: fd });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) say(j.error?.message || 'could not add the photos', true);
  else {
    const bad = j.rejected || [];
    const ok = `Added ${j.added} photo${j.added === 1 ? '' : 's'}.`;
    if (bad.length) { say(`${ok} Problem with ${bad.length}: ` + bad.map(b => `${b.name} (${b.message})`).join('; '), true); bad.forEach(b => logLine('error', `${b.name}: ${b.message}`)); }
    else say(ok + ' New photos are studied on the next Full quality run.');
  }
  loadPhotos(brandId);
};
$('photos').addEventListener('click', async e => {
  const del = e.target.closest('[data-del-photo]');
  if (del) {
    if (busy) return;
    const id = $('brand').value;
    await fetch(`/api/brands/${encodeURIComponent(id)}/images/${encodeURIComponent(del.dataset.delPhoto)}`, { method: 'DELETE' });
    return loadPhotos(id);
  }
  const img = e.target.closest('img[data-full]'); if (img) window.open(img.dataset.full, '_blank');
});

function show(url) { $('view').src = url; $('view').style.display = 'block'; $('hint').style.display = 'none'; }
let activePlan = null;
async function loadPlans(id) {
  const r = await fetch(`/api/brands/${encodeURIComponent(id)}/plans`);
  if (!r.ok) return;
  const { plans } = await r.json();
  $('plans').innerHTML = plans.length ? plans.map(p => {
    const when = new Date(p.created_at * 1000).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' });
    const stats = p.tokens_out ? `${p.generated} built · ${fmt(p.tokens_out)} tok · $${p.cost_usd.toFixed(2)}` : `${p.reused} reused · no tokens`;
    return `<div class="plan${p.id === activePlan ? ' active' : ''}" data-id="${p.id}">` +
      `<span class="ic"><svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3l8 4.5v9L12 21l-8-4.5v-9z"/><path d="M12 12l8-4.5M12 12v9M12 12L4 7.5"/></svg></span>` +
      `<div class="meta" data-url="${esc(p.url)}" data-name="${esc(p.filename || p.id)}"><div class="nm">${esc(p.filename || 'Plan ' + p.id)}</div><div class="sub">${when} · ${stats}</div></div>` +
      `<button data-open="${esc(p.url)}" data-name="${esc(p.filename || p.id)}" title="Open">Open</button>` +
      `<button class="del" data-del-plan="${p.id}" title="Delete this plan" aria-label="Delete plan">🗑</button></div>`;
  }).join('') : '<div style="color:#8a9a95;font-size:12px">None yet. Each Full quality run is saved here.</div>';
}
function openPlan(url, name, id) { show(url); activePlan = id; say('Saved plan: ' + name); document.querySelectorAll('.plan').forEach(c => c.classList.toggle('active', c.dataset.id === id)); }
$('plans').addEventListener('click', async e => {
  const card = e.target.closest('.plan'); if (!card) return;
  const id = card.dataset.id;
  const del = e.target.closest('[data-del-plan]');
  if (del) {
    if (busy || !confirm('Delete this saved plan (the 3D page, its DXF copy and its log)?\nThe brand\'s fixtures are kept.')) return;
    const r = await fetch(`/api/plans/${id}`, { method: 'DELETE' });
    if (!r.ok) return say('Could not delete the plan.', true);
    if (activePlan === id) { activePlan = null; $('view').src = 'about:blank'; $('view').style.display = 'none'; $('hint').style.display = 'grid'; }
    say('Plan deleted.'); const b = $('brand').value; loadPlans(b); loadRuns(b); return;
  }
  const t = e.target.closest('[data-open],.meta'); if (!t) return;
  const src = t.dataset.open ? t : card.querySelector('.meta');
  openPlan(src.dataset.open || src.dataset.url, src.dataset.name, id);
});

async function loadRuns(id) {
  const r = await fetch(`/api/brands/${encodeURIComponent(id)}/runs`);
  if (!r.ok) return;
  const { runs } = await r.json();
  $('runs').innerHTML = runs.length ? runs.map(x =>
    `<div class="item"><span>${x.mode === 'research' ? 'Research' : x.mode === 'profile' ? 'Brand profile' : esc(x.filename || 'Generate')} <span class="k">· ${x.status}${x.tokens_out ? ' · ' + fmt(x.tokens_out) + ' tok · $' + x.cost_usd.toFixed(2) : ''}</span></span>` +
    `<span class="acts"><a data-log="${x.id}" data-t="${esc(x.filename || x.mode)}">log (${x.events})</a><a class="rdel" data-del-run="${x.id}" data-fin="${x.mode === 'generate' && x.status === 'done' ? 1 : 0}" title="Delete this log (saved plans are kept)">delete</a></span></div>`).join('')
    : '<div style="color:#8a9a95;font-size:12px">No runs yet.</div>';
}
$('logclose').onclick = e => { e.preventDefault(); e.stopPropagation(); $('logbox').open = false; };
$('runs').addEventListener('click', async e => {
  const d = e.target.closest('a[data-del-run]');
  if (d) {
    if (busy) return;
    const r = await fetch(`/api/jobs/${d.dataset.delRun}/log`, { method: 'DELETE' });
    if (!r.ok) return say('Could not delete the log.', true);
    say('Log deleted.'); clearLog(''); const b = $('brand').value; loadRuns(b); loadPlans(b); return;
  }
  const a = e.target.closest('a[data-log]'); if (!a || busy) return;
  const { events } = await (await fetch(`/api/jobs/${a.dataset.log}/log`)).json();
  clearLog(a.dataset.t + ' · ' + new Date().toLocaleDateString()); $('logbox').open = true;
  events.forEach(ev => logLine(ev.kind, ev.message));
  if (!events.length) logLine('info', 'No log was recorded for this run.');
});

async function loadLibrary(id) {
  const r = await fetch(`/api/brands/${encodeURIComponent(id)}/library`);
  if (!r.ok) return;
  const lib = await r.json();
  const p = lib.brand.profile || {};
  const parts = [];
  renderProfile(lib.brand.profile || {});
  if (SHOW_LIBRARY_MODE) {            // fixtures and components belong to library mode (Generate 3D), which is switched off for now
    parts.push('<h2 style="margin-top:8px">Fixtures</h2>');
    parts.push(lib.fixtures.length ? lib.fixtures.map(f =>
      `<div class="item"><span class="nm" data-fix="${esc(f.block_key)}" title="View code">${esc(f.name)} <span class="k">· ${esc(f.block_key)} · v${f.version}</span></span>` +
      `<button data-del="${esc(f.block_key)}" title="Delete; it is regenerated next run">✕</button></div>`).join('')
      : '<div class="empty">None yet.</div>');
    parts.push('<h2 style="margin-top:10px">Components</h2>');
    parts.push(lib.components.length ? lib.components.map(c =>
      `<div class="item"><span class="nm" data-comp-view="${c.id}" title="View code">${esc(c.name)} <span class="k">· ${c.kind}${c.shared ? ' · shared' : ''} · ${c.lines} line${c.lines === 1 ? "" : "s"}</span></span>` +
      (c.shared ? '' : `<button data-comp="${c.id}">✕</button>`) + '</div>').join('')
      : '<div class="empty">None yet. “Research brand” creates them.</div>');
  }
  if (SHOW_LIBRARY_MODE) parts.push('<h2 style="margin-top:10px">Brand kit</h2>');       // otherwise the section title already says it
  parts.push((lib.kit || []).length ? lib.kit.map(k =>
    `<div class="item"><span class="nm" data-kit-view="${k.id}" title="View code">${esc(k.name)} <span class="k">· ${k.kind}${k.role ? ' · ' + esc(k.role) : ''}${k.block_key ? ' · ' + esc(k.block_key) : ''} · v${k.version} · ${k.lines} line${k.lines === 1 ? '' : 's'}</span></span>` +
    `<button data-kit="${k.id}" title="Delete this kit piece">✕</button></div>`).join('')
    : '<div class="empty">None yet. Full quality saves this brand’s reusable pieces here and reuses them in the next store.</div>');
  $('lib').innerHTML = parts.join('');
}

// ---- brand profile: show what Research / Full quality saved, and let the user edit it
let profileCache = {};
const COLOURS = [['palette', 'accent', 'Accent'], ['palette', 'accent2', 'Accent 2'], ['sign', 'fg', 'Sign text'], ['sign', 'bg', 'Sign background']];
function renderProfile(p) {
  profileCache = p || {};
  const sw = COLOURS.filter(([g, k]) => (p[g] || {})[k]).map(([g, k, l]) => `<span class="sw"><i style="background:${esc(p[g][k])}"></i>${l} ${esc(p[g][k])}</span>`).join('');
  const nsec = Object.keys(p.sections || {}).length;
  $('profile').innerHTML = (p.tagline || sw || p.notes || nsec)
    ? (p.tagline ? `<div class="tag">${esc(p.tagline)}</div>` : '') + (sw ? `<div>${sw}</div>` : '') +
      (nsec ? `<div style="color:#5b6f69">${nsec} section name${nsec === 1 ? '' : 's'} / colour${nsec === 1 ? '' : 's'} set</div>` : '') +
      (p.notes ? `<div class="notes">${esc(p.notes)}</div>` : '')
    : '<div class="empty" style="color:#8a9a95">Empty. Run Research brand or Full quality, or edit it here.</div>';
}
$('profedit').onclick = () => {
  if ($('brand').value === OTHER || busy) return;
  const p = profileCache;
  const curName = $('brand').selectedOptions[0]?.textContent.replace(/ \(\d+ fixtures?\)$/, '') || '';
  $('profile').innerHTML = '<form id="profform">' +
    `<label>Brand name<input type="text" name="bname" maxlength="80" required value="${esc(curName)}"></label>` +
    `<label>Tagline<input type="text" name="tagline" maxlength="200" value="${esc(p.tagline || '')}"></label>` +
    '<div class="cols">' + COLOURS.map(([g, k, l]) => { const v = (p[g] || {})[k] || ''; return `<label>${l}<input type="color" data-g="${g}" data-k="${k}" value="${v || '#cccccc'}"></label>`; }).join('') + '</div>' +
    `<label>Notes<textarea name="notes" maxlength="4000">${esc(p.notes || '')}</textarea></label>` +
    '<div class="row" style="margin-top:2px"><button type="submit">Save</button><button type="button" id="profcancel" class="ghost">Cancel</button></div></form>';
  document.querySelectorAll('#profform input[type=color]').forEach(i => i.addEventListener('input', () => { i.dataset.touched = '1'; }));
  $('profcancel').onclick = () => renderProfile(profileCache);
  $('profform').onsubmit = async e => {
    e.preventDefault();
    const body = { tagline: e.target.tagline.value, notes: e.target.notes.value };
    e.target.querySelectorAll('input[type=color]').forEach(i => {
      if (!i.dataset.touched) return;
      if (!body[i.dataset.g]) body[i.dataset.g] = {};
      body[i.dataset.g][i.dataset.k] = i.value;
    });
    const id = $('brand').value, newName = e.target.bname.value.trim();
    if (newName && newName !== curName) {
      const rn = await fetch(`/api/brands/${encodeURIComponent(id)}/name`, { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name: newName }) });
      if (!rn.ok) return say((await rn.json()).error?.message || 'could not rename the brand', true);
    }
    const r = await fetch(`/api/brands/${encodeURIComponent(id)}/profile`, { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    const j = await r.json();
    if (!r.ok) return say(j.error?.message || 'could not save the profile', true);
    renderProfile(j.profile); say('Brand profile saved.');
    if (newName && newName !== curName) loadBrands(id);          // refresh the dropdown with the new name
  };
};

function openCode(title, sub, code, opts = {}) {
  $('mtitle').textContent = title; $('msub').textContent = sub; $('mcode').textContent = code;
  $('mview').classList.toggle('hidden', !opts.preview); $('mframe').src = opts.preview || 'about:blank';
  const used = $('mused'); used.classList.toggle('hidden', !opts.usedBy);
  if (opts.usedBy) used.innerHTML = opts.usedBy.length
    ? 'Used by: ' + opts.usedBy.map(u => `<a data-usedby="${esc(u.block_key)}">${esc(u.name)}</a>`).join('')
    : 'No saved fixture calls this helper yet.';
  $('modal').classList.remove('hidden'); $('mcode').scrollTop = 0;
}
const closeCode = () => { $('modal').classList.add('hidden'); $('mframe').src = 'about:blank'; };
async function openFixture(key) {
  const brand = $('brand').value;
  const r = await fetch(`/api/brands/${encodeURIComponent(brand)}/fixtures/${encodeURIComponent(key)}`);
  if (!r.ok) return;
  const f = await r.json();
  openCode(f.name, `Fixture · DXF block “${f.block_key}” · ${f.category || 'uncategorised'} · v${f.version} · saved by ${f.source}`, f.builder_js,
    { preview: `/api/brands/${encodeURIComponent(brand)}/preview/fixture/${encodeURIComponent(key)}` });
}
$('mused').addEventListener('click', e => { const a = e.target.closest('a[data-usedby]'); if (a) openFixture(a.dataset.usedby); });
$('mclose').onclick = closeCode;
$('modal').addEventListener('click', e => { if (e.target === $('modal')) closeCode(); });
addEventListener('keydown', e => { if (e.key === 'Escape') closeCode(); });
$('mcopy').onclick = async () => { try { await navigator.clipboard.writeText($('mcode').textContent); $('mcopy').textContent = 'Copied'; } catch { $('mcopy').textContent = 'Copy failed'; } setTimeout(() => $('mcopy').textContent = 'Copy', 1200); };
const KIND_HELP = { helper: 'Shared function: fixtures of this brand can call it by name.', materials: 'Recolours / replaces the finishes (mat.*) for this brand.', floor: 'Returns the floor material.', storefront: 'Draws the whole shopfront.' };

$('lib').addEventListener('click', async e => {
  const view = e.target.closest('[data-fix],[data-comp-view],[data-kit-view]');
  if (view) {
    if (view.dataset.fix) await openFixture(view.dataset.fix);
    else if (view.dataset.kitView) {
      const r = await fetch(`/api/brands/${encodeURIComponent($('brand').value)}/kit/${view.dataset.kitView}`);
      if (r.ok) {
        const k = await r.json();
        openCode(k.name, `Full-quality kit · ${k.kind}${k.role ? ' · ' + k.role : ''}${k.block_key ? ' · DXF block ' + k.block_key : ''} · v${k.version}. Standalone three.js, pasted into the page by Full quality.`, k.js);
      }
    }
    else {
      const brand = $('brand').value;
      const r = await fetch(`/api/components/${view.dataset.compView}?brand_id=${encodeURIComponent(brand)}`);
      if (r.ok) {
        const c = await r.json();
        openCode(c.name, `Component · ${c.kind} · ${KIND_HELP[c.kind] || ''}`, c.js,
          c.previewable ? { preview: `/api/brands/${encodeURIComponent(brand)}/preview/component/${c.id}` } : { usedBy: c.used_by });
      }
    }
    return;
  }
  const b = e.target.closest('button'); if (!b || busy) return;
  const id = $('brand').value;
  if (b.dataset.del) await fetch(`/api/brands/${encodeURIComponent(id)}/fixtures/${encodeURIComponent(b.dataset.del)}`, { method: 'DELETE' });
  if (b.dataset.comp) await fetch(`/api/components/${b.dataset.comp}`, { method: 'DELETE' });
  if (b.dataset.kit) await fetch(`/api/brands/${encodeURIComponent(id)}/kit/${b.dataset.kit}`, { method: 'DELETE' });
  await loadBrands(id);
});
$('brand').addEventListener('change', onBrand);

// returns the brand id to use, creating the brand first when "Other…" is chosen
async function resolveBrand() {
  if ($('brand').value !== OTHER) return $('brand').value;
  const name = $('other').value.trim();
  if (!name) { say('Type the new brand name.', true); return null; }
  const r = await fetch('/api/brands', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name }) });
  const b = await r.json();
  if (!r.ok) { say(b.error?.message || 'could not create the brand', true); return null; }
  $('other').value = '';
  await loadBrands(b.id);          // the new brand is now a permanent entry in the dropdown
  return b.id;
}

async function stream(url, init, onEvent) {
  aborter = new AbortController(); cancelled = false;
  const res = await fetch(url, { ...init, signal: aborter.signal });
  if (!res.ok) { const j = await res.json().catch(() => ({})); throw new Error(j.error?.message || res.statusText); }
  const reader = res.body.getReader(), dec = new TextDecoder(); let buf = '';
  for (;;) {
    const { done, value } = await reader.read(); if (done) break;
    buf += dec.decode(value, { stream: true });
    let i; while ((i = buf.indexOf('\n')) >= 0) { const line = buf.slice(0, i).trim(); buf = buf.slice(i + 1); if (line) onEvent(JSON.parse(line)); }
  }
}

function summaryText(s) {
  if (s.warning) return '⚠ ' + s.warning;
  if (s.full) return `Full quality · ${s.checks} checks · kit: ${s.kit_saved || 0} saved, ${s.kit_reused || 0} reused · ${s.photos_new || 0} new photo(s) · web ${s.web ? 'on' : 'off'} · ${fmt(s.tokens_out)} output tokens · $${s.cost_usd.toFixed(2)}`;
  const bits = [`${s.reused_blocks} fixture types reused`, `${s.generated_blocks} generated`];
  bits.push(s.tokens_out ? `${fmt(s.tokens_out)} output tokens · $${s.cost_usd.toFixed(2)}` : 'no agent tokens used');
  if (s.fallback_blocks?.length) bits.push(`${s.fallback_blocks.length} shown as plain boxes (${s.fallback_blocks.join(', ')})`);
  return bits.join(' · ');
}

async function generate(full) {
  const file = $('file').files[0];
  if (!file) return say('Choose a .dxf file first.', true);
  setBusy(true); clearLog('this run'); $('logbox').open = true; say(full ? 'Starting full quality (several minutes)…' : 'Starting…');
  try {
    const brandId = await resolveBrand(); if (!brandId) return;
    const fd = new FormData(); fd.append('file', file); fd.append('brand_id', brandId); if (full) { fd.append('full', 'true'); if ($('optweb').checked) fd.append('web', 'true'); if ($('optrestudy').checked) fd.append('restudy', 'true'); const pv = $('pvfile').files[0]; if (pv) fd.append('preview', pv); }
    await stream('/api/agent/run', { method: 'POST', body: fd }, ev => {
      if (ev.type === 'progress') progress(ev);
      if (ev.type === 'error') say(ev.message, true);
      if (ev.type === 'result') {
        say(summaryText(ev.summary), !!ev.summary.warning); show(ev.url); activePlan = ev.job_id;
        loadPlans(brandId); loadRuns(brandId); loadLibrary(brandId); loadBrands(brandId);
      }
    });
  } catch (e) { if (cancelled) { say('Cancelled. The agent stops shortly; nothing was saved from this run.'); logLine('error', 'cancelled by you'); } else say(e.message, true); }
  finally { setBusy(false); aborter = null; if (cancelled) { const id = $('brand').value; if (id) setTimeout(() => loadRuns(id), 1500); } }
}
if ($('go')) $('go').onclick = () => generate(false);       // the button is commented out in index.html for now
$('full').onclick = () => generate(true);

if ($('research')) $('research').onclick = async () => {
  setBusy(true); clearLog('this run'); $('logbox').open = true; say('Researching the brand…');
  try {
    const brandId = await resolveBrand(); if (!brandId) return;
    await stream(`/api/brands/${encodeURIComponent(brandId)}/research`, { method: 'POST' }, ev => {
      if (ev.type === 'progress') progress(ev);
      if (ev.type === 'error') say(ev.message, true);
      if (ev.type === 'research_done') {
        const s = ev.summary; say(`Saved ${s.components.length} components · ${fmt(s.tokens_out)} output tokens · $${s.cost_usd.toFixed(2)}`);
        loadBrands(brandId); loadRuns(brandId);
      }
    });
  } catch (e) { if (cancelled) { say('Cancelled. The agent stops shortly; nothing was saved from this run.'); logLine('error', 'cancelled by you'); } else say(e.message, true); }
  finally { setBusy(false); aborter = null; if (cancelled) { const id = $('brand').value; if (id) setTimeout(() => loadRuns(id), 1500); } }
};

$('profweb').onchange = profHint;
$('profgen').onclick = async () => {
  if (busy) return;
  const photos = (lastImages || 0) > 0, web = $('profweb').checked || !photos;       // no photos: the web is the only source
  setBusy(true); clearLog('this run'); $('logbox').open = true; say('Generating the brand profile…');
  try {
    const brandId = await resolveBrand(); if (!brandId) return;
    await stream(`/api/brands/${encodeURIComponent(brandId)}/profile/generate?web=${web}&photos=${photos}`, { method: 'POST' }, ev => {
      if (ev.type === 'progress') progress(ev);
      if (ev.type === 'error') say(ev.message, true);
      if (ev.type === 'profile_done') {
        const s = ev.summary; renderProfile(ev.profile);
        say(s.saved ? `Brand profile saved · ${fmt(s.tokens_out)} output tokens · $${s.cost_usd.toFixed(2)}` : 'No profile was saved.', !s.saved);
        loadBrands(brandId); loadRuns(brandId);
      }
    });
  } catch (e) { if (cancelled) { say('Cancelled. The agent stops shortly; nothing was saved from this run.'); logLine('error', 'cancelled by you'); } else say(e.message, true); }
  finally { setBusy(false); aborter = null; if (cancelled) { const id = $('brand').value; if (id) setTimeout(() => loadRuns(id), 1500); } }
};

loadBrands().catch(e => say('Cannot reach the server: ' + e.message, true));
