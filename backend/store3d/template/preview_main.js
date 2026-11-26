// ===== preview: one fixture / the finishes / the shopfront of a brand on a plain stage =====
const ctx = { THREE, mat, box, cyl, archShape, archFrame, logoTex, canvasTex, rnd, accent, glow, velvet, root, tall, DATA, M, WALL_H, terrazzo, oak, secColor };
const msg = t => { const m = document.getElementById('msg'); m.textContent = t; m.style.display = 'block'; };
for (const fn of COMPONENTS.materials) { try { fn(ctx); } catch (e) { msg('materials component failed: ' + e.message); } }
if (COMPONENTS.floor) { try { const m = COMPONENTS.floor(ctx); if (m) mat.floor = m; } catch (e) { msg('floor component failed: ' + e.message); } }

const renderer = new THREE.WebGLRenderer({ antialias: true });
renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
renderer.setSize(innerWidth, innerHeight);
renderer.shadowMap.enabled = true;
renderer.toneMapping = THREE.ACESFilmicToneMapping;
document.getElementById('app').appendChild(renderer.domElement);
const labelR = new CSS2DRenderer();
labelR.setSize(innerWidth, innerHeight);
Object.assign(labelR.domElement.style, { position: 'fixed', top: 0, left: 0, pointerEvents: 'none' });
document.body.appendChild(labelR.domElement);
const scene = new THREE.Scene();
scene.background = new THREE.Color('#eef1ef');
scene.environment = new THREE.PMREMGenerator(renderer).fromScene(new RoomEnvironment(renderer), 0.04).texture;
scene.add(root);
const camera = new THREE.PerspectiveCamera(45, innerWidth / innerHeight, 0.05, 100);
const controls = new OrbitControls(camera, renderer.domElement);
controls.enableDamping = true; controls.maxPolarAngle = Math.PI * 0.495;
scene.add(new THREE.HemisphereLight('#fff8f4', '#d9c6c2', 0.9));
const sun = new THREE.DirectionalLight('#fff3ea', 1.6);
sun.position.set(4, 8, 5); sun.castShadow = true; sun.shadow.mapSize.set(1024, 1024);
Object.assign(sun.shadow.camera, { left: -6, right: 6, top: 6, bottom: -6, near: 1, far: 30 });
scene.add(sun);

const stage = new THREE.Group(); scene.add(stage);      // floor etc. (not rebuilt)
{
  const R = PREVIEW.mode === 'storefront' ? 8 : 4, rect = new THREE.Shape([[-R, -R], [R, -R], [R, R], [-R, R]].map(p => new THREE.Vector2(...p)));
  const fl = new THREE.Mesh(new THREE.ShapeGeometry(rect).rotateX(-Math.PI / 2), mat.floor); fl.receiveShadow = true; stage.add(fl);
}

const propGeo = {
  ring: new THREE.TorusGeometry(0.012, 0.003, 8, 20).rotateX(Math.PI / 2), bangle: new THREE.TorusGeometry(0.035, 0.004, 8, 28),
  chain: new THREE.TorusGeometry(0.05, 0.0025, 6, 32).rotateX(Math.PI / 2),
  bust: new THREE.LatheGeometry([[0, 0], [0.06, 0], [0.06, 0.02], [0.03, 0.05], [0.025, 0.16], [0.06, 0.2], [0.075, 0.24], [0.04, 0.27], [0, 0.275]].map(p => new THREE.Vector2(...p)), 24),
};
function clearAll() {
  for (const l of labels) l.removeFromParent();
  labels.length = 0; spinners.length = 0; tall.length = 0;
  for (const k in props) props[k].length = 0;
  for (const c of [...root.children]) { c.traverse(o => { if (o.geometry && !Object.values(propGeo).includes(o.geometry)) o.geometry.dispose(); }); root.remove(c); }
}
function drawProps() {
  for (const k in props) {
    const list = props[k]; if (!list.length) continue;
    const im = new THREE.InstancedMesh(propGeo[k], k === 'bust' ? mat.bust : mat.silver, list.length);
    list.forEach((m, i) => im.setMatrixAt(i, m)); root.add(im);
  }
}
function look(dist, h = 0.8, target = [0, h, 0]) {
  camera.position.set(target[0] + dist * 0.7, target[1] + dist * 0.45, target[2] + dist * 0.8);
  controls.target.set(...target);
}

const mode = PREVIEW.mode;
if (mode === 'fixture') {
  const build = FIXTURES[PREVIEW.block];
  let Lmm = PREVIEW.L, Dmm = PREVIEW.D;
  const sizes = document.getElementById('sizes');
  sizes.innerHTML = `<label>Length <input id="sL" type="range" min="300" max="4000" step="50"><b id="vL"></b></label>` +
                    `<label>Depth <input id="sD" type="range" min="200" max="2000" step="50"><b id="vD"></b></label>`;
  function rebuild() {
    clearAll(); document.getElementById('vL').textContent = (Lmm / 1000).toFixed(2) + ' m'; document.getElementById('vD').textContent = (Dmm / 1000).toFixed(2) + ' m';
    const f = { id: 0, block: PREVIEW.block, layer: 'x', label: PREVIEW.name, bb: [-Lmm / 2, -Dmm / 2, Lmm / 2, Dmm / 2], rot: 0, mirror: false, face: '-y' };
    try { build(f); } catch (e) { msg('builder failed: ' + e.message); }
    root.updateMatrixWorld(true); drawProps();
  }
  for (const [id, set] of [['sL', v => Lmm = v], ['sD', v => Dmm = v]]) {
    const el = document.getElementById(id); el.value = id === 'sL' ? Lmm : Dmm; el.oninput = () => { set(+el.value); rebuild(); };
  }
  rebuild();
  look(Math.max(2.6, Math.max(Lmm, Dmm) / 1000 * 1.6));
} else if (mode === 'finishes') {
  const names = Object.keys(mat).filter(k => k !== 'floor');
  names.forEach((k, i) => {
    const x = (i % 6 - 2.5) * 0.7, z = (Math.floor(i / 6) - 0.5) * 0.9;
    const s = new THREE.Mesh(new THREE.SphereGeometry(0.28, 32, 20), mat[k]); s.position.set(x, 0.3, z); s.castShadow = true; root.add(s);
    const d = document.createElement('div'); d.className = 'lbl'; d.textContent = k; const o = new CSS2DObject(d); o.position.set(0, 0.7, 0); s.add(o);
  });
  look(4.2, 0.2, [0, 0.2, 0]);
  document.getElementById('title').textContent = 'Floor under the spheres; each sphere is one finish (mat.*)';
} else if (mode === 'storefront') {
  const arch = { glass: DATA.glass, mainDoor: DATA.doors[0], brand: DATA.brand };
  if (!COMPONENTS.storefront) msg('this brand has no storefront component');
  else try { const r = COMPONENTS.storefront(ctx, arch); if (r === false) msg('the storefront component declined to draw (returned false)'); } catch (e) { msg('storefront failed: ' + e.message); }
  camera.position.set(3, 1.6, -M(DATA.outer[1]) + 6.5); controls.target.set(3, 1.4, 0);
  document.getElementById('title').textContent = 'Sample shopfront: 6 m glass line, 1.5 m main door';
}
if (mode !== 'fixture') document.getElementById('sizes').textContent = '';
if (mode === 'fixture') document.getElementById('title').textContent = PREVIEW.name + ' · drag to orbit';

addEventListener('resize', () => { camera.aspect = innerWidth / innerHeight; camera.updateProjectionMatrix(); renderer.setSize(innerWidth, innerHeight); labelR.setSize(innerWidth, innerHeight); });
const clock = new THREE.Clock();
renderer.setAnimationLoop(() => {
  const dt = Math.min(clock.getDelta(), 0.1);
  spinners.forEach((s, i) => s.rotation.y += dt * (0.25 + i * 0.03));
  controls.update(); renderer.render(scene, camera); labelR.render(scene, camera);
});
