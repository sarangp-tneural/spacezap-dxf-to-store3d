/* Standard control panel for every Full quality page. Added by the server when a page is opened (never written by Claude).
 *
 * It plugs into the page through window.STORE3D (see CONTRACT in full.py):
 *   { scene, camera, controls (OrbitControls), renderer,
 *     bounds: {minX, maxX, minZ, maxZ}                  store floor, metres, three coordinates
 *     entrance: {position: [x, y, z], direction: [dx, dz]}   main door; direction points from the door into the store
 *     groups: {walls, fixtureLabels, zoneLabels, ceiling} }  THREE.Object3D groups added to the scene
 * The brand theme arrives as window.__S3D_THEME = {bg, fg, accent}.
 *
 * The pure maths lives in LOGIC so it can be tested in Node without a browser (see tests/test_viewer_panel.py).
 */
(function () {
  'use strict';
  var LOGIC = {};

  // ---------------------------------------------------------------- colours
  LOGIC.rgb = function (hex) {
    var m = /^#([0-9a-f]{6})$/i.exec(hex || '');
    return m ? [parseInt(m[1].slice(0, 2), 16), parseInt(m[1].slice(2, 4), 16), parseInt(m[1].slice(4, 6), 16)] : null;
  };
  LOGIC.rgba = function (hex, a) { var c = LOGIC.rgb(hex) || [0, 0, 0]; return 'rgba(' + c[0] + ',' + c[1] + ',' + c[2] + ',' + a + ')'; };
  LOGIC.onColour = function (hex) {                       // readable text colour on top of `hex`
    var c = LOGIC.rgb(hex) || [0, 0, 0];
    return (0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]) / 255 > 0.6 ? '#1b1410' : '#ffffff';
  };

  // ---------------------------------------------------------------- camera poses (metres, three coordinates)
  var RAD = Math.PI / 180;
  function unit(dx, dz) { var n = Math.hypot(dx, dz) || 1; return [dx / n, dz / n]; }
  function centre(b) { return [(b.minX + b.maxX) / 2, (b.minZ + b.maxZ) / 2]; }

  // Height at which a camera looking straight down sees the whole w x d rectangle (x across the screen, z up the screen).
  LOGIC.fitHeight = function (fovDeg, aspect, w, d) {
    var tv = Math.tan(fovDeg * RAD / 2), th = tv * aspect;
    return Math.max(d / 2 / tv, w / 2 / th) * 1.12;
  };
  LOGIC.planPose = function (b, fovDeg, aspect) {
    var c = centre(b), h = LOGIC.fitHeight(fovDeg, aspect, b.maxX - b.minX, b.maxZ - b.minZ);
    return { position: [c[0], h, c[1] + 0.001], target: [c[0], 0, c[1]] };       // the tiny z offset keeps "up on screen" = -z = plan north
  };
  LOGIC.overviewPose = function (b, e, fovDeg, aspect) {
    var c = centre(b), r = Math.hypot(b.maxX - b.minX, b.maxZ - b.minZ) / 2;
    var v = fovDeg * RAD, half = Math.min(v, 2 * Math.atan(Math.tan(v / 2) * aspect)) / 2;
    var dist = r / Math.sin(half) * 0.9;
    var dir = e && e.direction ? unit(e.direction[0], e.direction[1]) : [0, -1];   // into the store; the camera sits on the entrance side
    var a = 25 * RAD, dx = dir[0] * Math.cos(a) - dir[1] * Math.sin(a), dz = dir[0] * Math.sin(a) + dir[1] * Math.cos(a);
    var elev = 38 * RAD, horiz = dist * Math.cos(elev);
    return { position: [c[0] - dx * horiz, dist * Math.sin(elev), c[1] - dz * horiz], target: [c[0], 0.6, c[1]] };
  };
  LOGIC.entrancePose = function (e) {
    var d = unit(e.direction[0], e.direction[1]), p = [e.position[0] + d[0] * 0.5, 1.6, e.position[2] + d[1] * 0.5];
    return { position: p, target: [p[0] + d[0] * 4, 1.45, p[2] + d[1] * 4] };
  };

  // ---------------------------------------------------------------- walk-through
  LOGIC.yawFromDirection = function (dx, dz) { return Math.atan2(-dx, -dz); };     // yaw 0 looks along -z (three's default)
  LOGIC.lookTarget = function (pos, yaw, pitch) {
    return [pos[0] - Math.sin(yaw) * Math.cos(pitch) * 3, pos[1] + Math.sin(pitch) * 3, pos[2] - Math.cos(yaw) * Math.cos(pitch) * 3];
  };
  LOGIC.clampToBounds = function (x, z, b, margin) {
    margin = margin == null ? 0.35 : margin;
    return [Math.min(Math.max(x, b.minX + margin), b.maxX - margin), Math.min(Math.max(z, b.minZ + margin), b.maxZ - margin)];
  };
  // keys: {f, b, l, r, fast} booleans; returns the new [x, z]
  LOGIC.walkStep = function (x, z, yaw, keys, dt, b) {
    var fwd = (keys.f ? 1 : 0) - (keys.b ? 1 : 0), str = (keys.r ? 1 : 0) - (keys.l ? 1 : 0);
    var vx = -Math.sin(yaw) * fwd + Math.cos(yaw) * str, vz = -Math.cos(yaw) * fwd - Math.sin(yaw) * str;
    var n = Math.hypot(vx, vz);
    if (n < 1e-9) return [x, z];
    var speed = keys.fast ? 2.6 : 1.3;
    return LOGIC.clampToBounds(x + vx / n * speed * dt, z + vz / n * speed * dt, b);
  };

  if (typeof document === 'undefined') { globalThis.__s3dLogic = LOGIC; return; }      // Node test: maths only

  // ================================================================ browser part
  var S = null, panel = null, mode = 'overview', tween = null, saved = null, ceilingOverride = null;
  var walk = { x: 0, z: 0, yaw: 0, pitch: 0, keys: {}, dragging: false, lastX: 0, lastY: 0 };
  var theme = Object.assign({ bg: '#1f1b1a', fg: '#f2ece4', accent: '#c9a24a' }, window.__S3D_THEME || {});

  var CSS = '' +
    '#s3d-panel{position:fixed;top:14px;right:14px;z-index:2147483000;width:212px;box-sizing:border-box;padding:12px 12px 10px;border-radius:14px;' +
    'background:' + LOGIC.rgba(theme.bg, 0.92) + ';color:' + theme.fg + ';border:1px solid ' + LOGIC.rgba(theme.fg, 0.22) + ';box-shadow:0 10px 30px rgba(0,0,0,.35);' +
    'font:12px/1.35 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;backdrop-filter:blur(8px);-webkit-backdrop-filter:blur(8px);user-select:none}' +
    '#s3d-panel *{box-sizing:border-box}' +
    '#s3d-panel .hd{display:flex;align-items:center;justify-content:space-between;margin-bottom:8px}' +
    '#s3d-panel .tt{font-size:10px;letter-spacing:.16em;text-transform:uppercase;opacity:.72}' +
    '#s3d-panel .col{all:unset;cursor:pointer;width:22px;height:22px;display:grid;place-items:center;border-radius:6px;opacity:.8}' +
    '#s3d-panel .col:hover{background:' + LOGIC.rgba(theme.fg, 0.12) + '}' +
    '#s3d-panel .views{display:grid;grid-template-columns:1fr 1fr;gap:6px;margin-bottom:12px}' +
    '#s3d-panel .btn{all:unset;box-sizing:border-box;cursor:pointer;text-align:center;padding:8px 6px;border-radius:9px;border:1px solid ' + LOGIC.rgba(theme.fg, 0.28) + ';' +
    'font-size:12px;font-weight:600;color:' + theme.fg + ';transition:background .15s,border-color .15s}' +
    '#s3d-panel .btn:hover{background:' + LOGIC.rgba(theme.fg, 0.1) + '}' +
    '#s3d-panel .btn.on{background:' + theme.accent + ';border-color:' + theme.accent + ';color:' + LOGIC.onColour(theme.accent) + '}' +
    '#s3d-panel .btn:focus-visible,#s3d-panel .row:focus-visible,#s3d-panel .col:focus-visible{outline:2px solid ' + theme.accent + ';outline-offset:2px}' +
    '#s3d-panel .row{all:unset;box-sizing:border-box;cursor:pointer;display:flex;align-items:center;justify-content:space-between;width:100%;padding:7px 2px;font-size:12px}' +
    '#s3d-panel .row[disabled]{opacity:.35;cursor:default}' +
    '#s3d-panel .sw{width:30px;height:17px;border-radius:9px;background:' + LOGIC.rgba(theme.fg, 0.25) + ';position:relative;transition:background .15s;flex:none}' +
    '#s3d-panel .sw::after{content:"";position:absolute;top:2px;left:2px;width:13px;height:13px;border-radius:50%;background:' + theme.fg + ';transition:transform .15s}' +
    '#s3d-panel .row.on .sw{background:' + theme.accent + '}' +
    '#s3d-panel .row.on .sw::after{transform:translateX(13px);background:' + LOGIC.onColour(theme.accent) + '}' +
    '#s3d-panel .hint{margin-top:8px;padding-top:8px;border-top:1px solid ' + LOGIC.rgba(theme.fg, 0.16) + ';font-size:10.5px;line-height:1.4;opacity:.7}' +
    '#s3d-panel.closed .body{display:none}' +
    '@media (max-width:640px){#s3d-panel{top:auto;bottom:10px;left:10px;right:10px;width:auto}#s3d-panel .views{grid-template-columns:repeat(4,1fr)}' +
    '#s3d-panel .btn{padding:8px 2px;font-size:11px}#s3d-panel .hint{display:none}}';

  var VIEWS = [['overview', 'Overview'], ['plan', 'Plan view'], ['entrance', 'Entrance'], ['walk', 'Walk-through']];
  var TOGGLES = [['fixtureLabels', 'Fixture labels'], ['zoneLabels', 'Zone names'], ['walls', 'Walls'], ['ceiling', 'Ceiling']];
  var HINTS = {
    walk: 'Drag to look · W A S D or arrow keys to walk · Shift = faster · Esc to leave',
    plan: 'Scroll to zoom · drag to pan · top-down, plan north is up',
    other: 'Drag to orbit · right-drag to pan · scroll to zoom · keys 1–4 switch view'
  };

  function el(tag, cls, html) { var e = document.createElement(tag); if (cls) e.className = cls; if (html != null) e.innerHTML = html; return e; }
  function aspect() { var c = S.renderer.domElement; return (c.clientWidth || window.innerWidth || 1) / (c.clientHeight || window.innerHeight || 1); }
  function group(name) { return S.groups && S.groups[name] && S.groups[name].isObject3D ? S.groups[name] : null; }

  // visibility: label groups need every child switched (CSS2DRenderer ignores a hidden parent); the others are plain groups
  function setShown(name, on) {
    var g = group(name); if (!g) return;
    g.visible = on;
    if (name === 'fixtureLabels' || name === 'zoneLabels') g.traverse(function (o) { o.visible = on; if (o.element) o.element.style.display = on ? '' : 'none'; });
  }
  function isShown(name) { var g = group(name); return !!g && g.visible !== false; }

  function refreshUi() {
    panel.querySelectorAll('[data-view]').forEach(function (b) { b.classList.toggle('on', b.dataset.view === mode); });
    panel.querySelectorAll('[data-toggle]').forEach(function (b) { b.classList.toggle('on', isShown(b.dataset.toggle)); });
    panel.querySelector('.hint').textContent = mode === 'walk' ? HINTS.walk : mode === 'plan' ? HINTS.plan : HINTS.other;
  }

  function limits(on) {                                  // walking needs free look; the orbit views get the page's own limits back
    var c = S.controls;
    if (on) {
      saved = saved || { minPolar: c.minPolarAngle, maxPolar: c.maxPolarAngle, minDist: c.minDistance, maxDist: c.maxDistance, damping: c.enableDamping, rotate: c.autoRotate };
      c.minPolarAngle = 0; c.maxPolarAngle = Math.PI; c.minDistance = 0.05; c.maxDistance = Infinity; c.autoRotate = false;
    } else if (saved) {
      c.minPolarAngle = saved.minPolar; c.maxPolarAngle = saved.maxPolar; c.minDistance = saved.minDist; c.maxDistance = saved.maxDist; saved = null;
    }
  }

  function goTo(pose, ms) {
    tween = { t0: performance.now(), ms: ms == null ? 700 : ms,
      from: { p: S.camera.position.toArray(), t: S.controls.target.toArray() }, to: pose };
  }

  function setView(name) {
    if (!S || !panel) return;
    if (mode === 'walk' && name !== 'walk') { S.controls.enabled = true; limits(false); }
    mode = name;
    ceilingOverride = null;
    var fov = S.camera.fov || 50, asp = aspect();
    if (name === 'walk') {
      var pose = LOGIC.entrancePose(S.entrance);
      walk.x = pose.position[0]; walk.z = pose.position[2];
      var xz = LOGIC.clampToBounds(walk.x, walk.z, S.bounds); walk.x = xz[0]; walk.z = xz[1];
      walk.yaw = LOGIC.yawFromDirection(S.entrance.direction[0], S.entrance.direction[1]); walk.pitch = 0;
      limits(true); S.controls.enabled = false; tween = null;
      var t = LOGIC.lookTarget([walk.x, 1.6, walk.z], walk.yaw, 0);
      S.camera.position.set(walk.x, 1.6, walk.z); S.controls.target.set(t[0], t[1], t[2]); S.controls.update();
    } else {
      limits(name === 'plan');                            // the plan view looks straight down, which a page's polar limits may forbid
      S.controls.enabled = true;
      goTo(name === 'plan' ? LOGIC.planPose(S.bounds, fov, asp) : name === 'entrance' ? LOGIC.entrancePose(S.entrance) : LOGIC.overviewPose(S.bounds, S.entrance, fov, asp));
    }
    setShown('ceiling', name === 'walk' || name === 'entrance');   // the ceiling hides the plan from above; show it only at eye level
    refreshUi();
  }

  function tick() {
    requestAnimationFrame(tick);
    if (!S) return;
    var now = performance.now(), dt = Math.min(0.1, (now - (tick.last || now)) / 1000); tick.last = now;
    if (tween) {
      var k = Math.min(1, (now - tween.t0) / tween.ms), e = k < 0.5 ? 2 * k * k : 1 - Math.pow(-2 * k + 2, 2) / 2, i;
      var p = [], t = [];
      for (i = 0; i < 3; i++) { p.push(tween.from.p[i] + (tween.to.position[i] - tween.from.p[i]) * e); t.push(tween.from.t[i] + (tween.to.target[i] - tween.from.t[i]) * e); }
      S.camera.position.set(p[0], p[1], p[2]); S.controls.target.set(t[0], t[1], t[2]); S.controls.update();
      if (k >= 1) tween = null;
    }
    if (mode === 'walk') {
      var xz = LOGIC.walkStep(walk.x, walk.z, walk.yaw, walk.keys, dt, S.bounds); walk.x = xz[0]; walk.z = xz[1];
      var tg = LOGIC.lookTarget([walk.x, 1.6, walk.z], walk.yaw, walk.pitch);
      S.camera.position.set(walk.x, 1.6, walk.z); S.controls.target.set(tg[0], tg[1], tg[2]); S.controls.update();   // update() would re-aim the camera at the target
    }
  }

  function build() {
    var st = document.createElement('style'); st.textContent = CSS; document.head.appendChild(st);
    panel = el('div'); panel.id = 's3d-panel'; panel.setAttribute('role', 'region'); panel.setAttribute('aria-label', 'Viewer controls');
    panel.innerHTML = '<div class="hd"><span class="tt">Viewer</span><button class="col" type="button" aria-label="Collapse the controls" title="Collapse">▾</button></div><div class="body"><div class="views"></div><div class="tg"></div><div class="hint"></div></div>';
    var views = panel.querySelector('.views'), tg = panel.querySelector('.tg');
    VIEWS.forEach(function (v) { var b = el('button', 'btn', v[1]); b.type = 'button'; b.dataset.view = v[0]; b.onclick = function () { setView(v[0]); }; views.appendChild(b); });
    TOGGLES.forEach(function (t) {
      var present = !!group(t[0]), b = el('button', 'row', '<span>' + t[1] + '</span><span class="sw"></span>'); b.type = 'button'; b.dataset.toggle = t[0];
      if (!present) { b.disabled = true; b.title = 'This page has no ' + t[1].toLowerCase(); }
      b.onclick = function () { if (present) { setShown(t[0], !isShown(t[0])); refreshUi(); } };
      tg.appendChild(b);
    });
    panel.querySelector('.col').onclick = function () { var c = panel.classList.toggle('closed'); this.textContent = c ? '▸' : '▾'; };
    document.body.appendChild(panel);

    // walk-through input
    var cv = S.renderer.domElement;
    cv.addEventListener('pointerdown', function (e) { if (mode === 'walk') { walk.dragging = true; walk.lastX = e.clientX; walk.lastY = e.clientY; try { cv.setPointerCapture(e.pointerId); } catch (x) {} } });
    cv.addEventListener('pointermove', function (e) {
      if (mode !== 'walk' || !walk.dragging) return;
      walk.yaw -= (e.clientX - walk.lastX) * 0.0035; walk.pitch = Math.max(-1.2, Math.min(1.2, walk.pitch - (e.clientY - walk.lastY) * 0.0035));
      walk.lastX = e.clientX; walk.lastY = e.clientY;
    });
    var up = function () { walk.dragging = false; };
    cv.addEventListener('pointerup', up); cv.addEventListener('pointercancel', up);
    var map = { KeyW: 'f', ArrowUp: 'f', KeyS: 'b', ArrowDown: 'b', KeyA: 'l', ArrowLeft: 'l', KeyD: 'r', ArrowRight: 'r' };
    window.addEventListener('keydown', function (e) {
      if (/input|textarea|select/i.test((e.target && e.target.tagName) || '')) return;
      if (e.code === 'Escape' && mode === 'walk') { setView('overview'); return; }
      if (e.code >= 'Digit1' && e.code <= 'Digit4' && !e.ctrlKey && !e.metaKey && !e.altKey) { setView(VIEWS[+e.code.slice(5) - 1][0]); return; }
      if (mode !== 'walk') return;
      if (map[e.code]) { walk.keys[map[e.code]] = true; e.preventDefault(); }
      if (e.key === 'Shift') walk.keys.fast = true;
    });
    window.addEventListener('keyup', function (e) { if (map[e.code]) walk.keys[map[e.code]] = false; if (e.key === 'Shift') walk.keys.fast = false; });
    window.addEventListener('blur', function () { walk.keys = {}; walk.dragging = false; });
  }

  // wait for the page to register itself, then attach
  var tries = 0, timer = setInterval(function () {
    var s = window.STORE3D;
    if (s && s.scene && s.camera && s.controls && s.renderer && s.bounds && s.entrance && s.entrance.position && s.entrance.direction) {
      clearInterval(timer); S = s; build(); setView('overview'); tick();
    } else if (++tries > 200) { clearInterval(timer); if (window.console) console.warn('Viewer panel: this page did not register window.STORE3D, so no controls were added.'); }
  }, 100);
})();
