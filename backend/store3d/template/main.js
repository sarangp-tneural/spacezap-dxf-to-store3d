// ===== main: renderer, lights, architecture, build loop (shared by all brands) =====
const ctx = { THREE, mat, box, cyl, archShape, archFrame, logoTex, canvasTex, rnd, accent, glow, velvet, root, tall, DATA, M, WALL_H, terrazzo, oak, secColor };
for (const fn of COMPONENTS.materials) { try { fn(ctx); } catch (e) { console.warn('materials component failed', e); } }

const renderer = new THREE.WebGLRenderer({ antialias: true });
renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
renderer.setSize(innerWidth, innerHeight);
renderer.shadowMap.enabled = true;
renderer.shadowMap.type = THREE.PCFSoftShadowMap;
renderer.toneMapping = THREE.ACESFilmicToneMapping;
renderer.toneMappingExposure = 1.05;
document.getElementById('app').appendChild(renderer.domElement);
const labelR = new CSS2DRenderer();
labelR.setSize(innerWidth, innerHeight);
Object.assign(labelR.domElement.style, { position: 'fixed', top: 0, left: 0, pointerEvents: 'none' });
document.body.appendChild(labelR.domElement);

const scene = new THREE.Scene();
scene.background = new THREE.Color('#efe8e4');
const pmrem = new THREE.PMREMGenerator(renderer);
scene.environment = pmrem.fromScene(new RoomEnvironment(renderer), 0.04).texture;
scene.add(root);

const [ox0, oy0, ox1, oy1] = DATA.outer;
const CX = M((ox0 + ox1) / 2), CZ = -M((oy0 + oy1) / 2);
const camera = new THREE.PerspectiveCamera(45, innerWidth / innerHeight, 0.05, 300);
const controls = new OrbitControls(camera, renderer.domElement);
controls.enableDamping = true;
controls.maxPolarAngle = Math.PI * 0.495;
controls.minDistance = 0.8;
controls.maxDistance = 80;

scene.add(new THREE.HemisphereLight('#fff8f4', '#d9c6c2', 0.9));
const sun = new THREE.DirectionalLight('#fff3ea', 1.6);
sun.position.set(CX + 6, 14, CZ + 8);
sun.target.position.set(CX, 0, CZ);
sun.castShadow = true;
sun.shadow.mapSize.set(2048, 2048);
const span = Math.max(M(ox1 - ox0), M(oy1 - oy0)) / 2 + 3;
Object.assign(sun.shadow.camera, { left: -span, right: span, top: span, bottom: -span, near: 1, far: 50 });
sun.shadow.bias = -0.0004;
scene.add(sun, sun.target);

// ---------- architecture ----------
const shapeOf = pts => new THREE.Shape(pts.map(([x, y]) => new THREE.Vector2(M(x), M(y))));
const flat = geo => geo.rotateX(-Math.PI / 2);      // plan (x, y) -> three (x, -y)
if (COMPONENTS.floor) { try { const m = COMPONENTS.floor(ctx); if (m) mat.floor = m; } catch (e) { console.warn('floor component failed', e); } }
const floor = new THREE.Mesh(flat(new THREE.ShapeGeometry(shapeOf(DATA.outline))), mat.floor);
floor.receiveShadow = true; root.add(floor);
for (const z of DATA.zones) {          // rooms such as back-of-house get their own floor
  const m = new THREE.Mesh(flat(new THREE.ShapeGeometry(shapeOf(z.pts))), mat.bohFloor);
  m.position.y = 0.002; m.receiveShadow = true; root.add(m);
}
const mall = new THREE.Mesh(new THREE.PlaneGeometry(80, 80), new THREE.MeshStandardMaterial({ color: '#e3dcd8', roughness: 0.6 }));
mall.rotation.x = -Math.PI / 2; mall.position.set(CX, -0.005, CZ); mall.receiveShadow = true; root.add(mall);

const walls = new THREE.Group(); root.add(walls);
for (const w of DATA.walls) {
  const shape = shapeOf(w.o);
  for (const h of w.h) shape.holes.push(new THREE.Path(h.map(([x, y]) => new THREE.Vector2(M(x), M(y)))));
  const geo = flat(new THREE.ExtrudeGeometry(shape, { depth: WALL_H, bevelEnabled: false }));
  const m = new THREE.Mesh(geo, mat.wall); m.castShadow = m.receiveShadow = true; walls.add(m);
}
for (const c of DATA.columns) { const [a, b, c2, d] = c; tall.push({ m: box(root, M(c2 - a), WALL_H, M(d - b), mat.wall, M((a + c2) / 2), WALL_H / 2, -M((b + d) / 2)), H: WALL_H, y0: 0 }); }
for (const p of DATA.partitions) {
  const [a, b, c2, d] = p, H = 2.4;
  tall.push({ m: box(root, M(c2 - a), H, M(d - b), mat.partition, M((a + c2) / 2), H / 2, -M((b + d) / 2)), H, y0: 0 });
}

// doors: a wooden leaf standing open at one edge of the door's swing box (hinge position by insert rotation)
for (const d of DATA.doors) {
  const [x0, y0, x1, y1] = d.b, t = 0.045, H = d.main ? 2.4 : 2.1;
  const edge = [[x0, 'x'], [y0, 'y'], [x1, 'x'], [y1, 'y']][Math.round(d.rot / 90) % 4];
  const mt = d.main ? mat.storefront : mat.oak;
  if (d.main) continue;                                  // the main door is the opening in the shopfront
  if (edge[1] === 'x') box(root, t, H, M(y1 - y0), mt, M(edge[0]), H / 2, -M((y0 + y1) / 2), false);
  else box(root, M(x1 - x0), H, t, mt, M((x0 + x1) / 2), H / 2, -M(edge[0]), false);
}

// shopfront: default = glass either side of the main door, gold mullions, fascia + brand sign. A brand "storefront"
// component replaces all of it: function(ctx, arch) with arch = {glass, mainDoor, fascia, sign, brand}.
const fasciaH = WALL_H - 2.7;
const refs = { fascia: null, sign: null };
{
  const main = DATA.doors.find(d => d.main);
  const g0 = DATA.glass[0];
  const arch = { glass: DATA.glass, mainDoor: main, brand: DATA.brand };
  let custom = false;
  if (COMPONENTS.storefront) {
    try { const r = COMPONENTS.storefront(ctx, arch); if (r !== false) { custom = true; Object.assign(refs, r || {}); } } catch (e) { console.warn('storefront component failed', e); }
  }
  if (!custom && g0) {
    const [gx0, gy0, gx1, gy1] = g0, alongX = (gx1 - gx0) >= (gy1 - gy0);
    const gz = -M((gy0 + gy1) / 2), gt = Math.max(0.01, M(alongX ? gy1 - gy0 : gx1 - gx0));
    const dx0 = main ? main.b[0] : (gx0 + gx1) / 2, dx1 = main ? main.b[2] : (gx0 + gx1) / 2;
    if (alongX) {
      for (const [a, b] of [[gx0, dx0], [dx1, gx1]]) if (b - a > 50) box(root, M(b - a), 2.7, gt, mat.storefront, M((a + b) / 2), 1.35, gz, false).renderOrder = 3;
      for (const x of [gx0, dx0, dx1, gx1]) box(root, 0.04, 2.7, 0.06, mat.gold, M(x), 1.35, gz, false);
      box(root, M(dx1 - dx0), 0.3, 0.06, mat.gold, M((dx0 + dx1) / 2), 2.55, gz, false);
      refs.fascia = box(root, M(gx1 - gx0), fasciaH, 0.15, mat.white, M((gx0 + gx1) / 2), 2.7 + fasciaH / 2, gz + 0.075);
      const sc = DATA.brand.sign || {};
      refs.sign = new THREE.Mesh(new THREE.PlaneGeometry(1.8, 0.45), new THREE.MeshStandardMaterial({ map: logoTex(DATA.brand.name.toUpperCase(), sc.fg || '#b8566b', sc.bg || '#fbf7f4'), emissive: '#ffffff', emissiveIntensity: 0.15 }));
      refs.sign.position.set(M((dx0 + dx1) / 2), 2.7 + fasciaH / 2, gz + 0.152); root.add(refs.sign);
    } else {
      box(root, gt, 2.7, M(gy1 - gy0), mat.storefront, M((gx0 + gx1) / 2), 1.35, -M((gy0 + gy1) / 2), false).renderOrder = 3;
    }
  }
}

// ---------- build every fixture from the brand library ----------
const built = {};
function generic(f) {                    // fallback when a block has no saved builder: a labelled box
  const { g, L, D } = frame(f);
  box(g, L, 0.9, D, accent(secColor(f)), 0, 0.45, 0);
  addLabel(f, g, 1.1);
}
for (const f of DATA.fixtures) {
  built[f.block] = (built[f.block] || 0) + 1;
  const b = FIXTURES[f.block];
  try { (b || generic)(f); } catch (e) { console.warn('fixture builder failed for', f.block, e); generic(f); }
}

// ---------- instanced props ----------
const propGeo = {
  ring:   new THREE.TorusGeometry(0.012, 0.003, 8, 20).rotateX(Math.PI / 2),
  bangle: new THREE.TorusGeometry(0.035, 0.004, 8, 28),
  chain:  new THREE.TorusGeometry(0.05, 0.0025, 6, 32).rotateX(Math.PI / 2),
  bust:   new THREE.LatheGeometry([[0, 0], [0.06, 0], [0.06, 0.02], [0.03, 0.05], [0.025, 0.16], [0.06, 0.2], [0.075, 0.24], [0.04, 0.27], [0, 0.275]].map(p => new THREE.Vector2(...p)), 24),
};
let propCount = 0;
for (const k in props) {
  const list = props[k]; if (!list.length) continue;
  const im = new THREE.InstancedMesh(propGeo[k], k === 'bust' ? mat.bust : mat.silver, list.length);
  list.forEach((m, i) => im.setMatrixAt(i, m)); im.castShadow = k === 'bust'; root.add(im); propCount += list.length;
}

// ---------- HUD ----------
const bySec = {};
for (const f of DATA.fixtures) if (DATA.sections[f.layer]) bySec[f.layer] = (bySec[f.layer] || 0) + 1;
document.getElementById('legend').innerHTML = Object.entries(bySec).map(([k, n]) =>
  `<div class="row"><span class="sw" style="background:${DATA.sections[k].color}"></span>${DATA.sections[k].name}<span class="n">${n}</span></div>`).join('');
document.getElementById('dims').textContent =
  `Shell ${M(ox1 - ox0).toFixed(2)} × ${M(oy1 - oy0).toFixed(2)} m · ${DATA.fixtures.length} fixtures`;
console.info(DATA.brand.name + ' 3D: fixtures', built, 'props', propCount);

// ---------- views & toggles ----------
const views = {
  front: [[CX, 1.65, -M(oy0) + 4.5], [CX, 1.2, -M(oy0) - 5]],
  top:   [[CX, Math.max(27, span * 3), CZ + 0.01], [CX, 0, CZ]],
  iso:   [[CX + span * 1.1, span * 1.0, CZ + span * 1.1], [CX, 0.6, CZ]],
};
if (DATA.front === '+y') views.front = [[CX, 1.65, -M(oy1) - 4.5], [CX, 1.2, -M(oy1) + 5]];
if (DATA.front === '-x') views.front = [[M(ox0) - 4.5, 1.65, CZ], [M(ox0) + 5, 1.2, CZ]];
if (DATA.front === '+x') views.front = [[M(ox1) + 4.5, 1.65, CZ], [M(ox1) - 5, 1.2, CZ]];
let tween = null;
function go(v) { const [p, t] = views[v]; tween = { p0: camera.position.clone(), t0: controls.target.clone(), p1: new THREE.Vector3(...p), t1: new THREE.Vector3(...t), k: 0 }; }
camera.position.set(...views.iso[0]); controls.target.set(...views.iso[1]);
document.querySelectorAll('#btns [data-v]').forEach(b => b.onclick = () => go(b.dataset.v));
document.getElementById('bLabels').onclick = e => { const on = e.target.classList.toggle('on'); labels.forEach(l => l.visible = on); };
document.getElementById('bWalls').onclick = e => {     // cut walls/partitions to 1.2 m for a doll-house view
  const on = e.target.classList.toggle('on'), cut = 1.2;
  walls.scale.y = on ? 1 : cut / WALL_H;
  if (refs.fascia) refs.fascia.visible = on;
  if (refs.sign) refs.sign.visible = on;
  for (const t of tall) {
    if (t.y0 >= cut) { t.m.visible = on; continue; }
    const h = on ? t.H : Math.min(t.H, cut - t.y0); t.m.scale.y = h / t.H; t.m.position.y = t.y0 + h / 2;
  }
};

addEventListener('resize', () => { camera.aspect = innerWidth / innerHeight; camera.updateProjectionMatrix();
  renderer.setSize(innerWidth, innerHeight); labelR.setSize(innerWidth, innerHeight); });
const clock = new THREE.Clock();
renderer.setAnimationLoop(() => {
  const dt = Math.min(clock.getDelta(), 0.1);
  spinners.forEach((s, i) => s.rotation.y += dt * (0.25 + i * 0.03));
  if (tween) { tween.k = Math.min(1, tween.k + dt * 1.4); const e = 1 - Math.pow(1 - tween.k, 3);
    camera.position.lerpVectors(tween.p0, tween.p1, e); controls.target.lerpVectors(tween.t0, tween.t1, e); if (tween.k >= 1) tween = null; }
  controls.update(); renderer.render(scene, camera); labelR.render(scene, camera);
});
