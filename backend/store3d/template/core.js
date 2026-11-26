// ===== core: helpers every fixture builder can use (shared by all brands; no renderer needed) =====
// plan (x, y) mm  ->  three.js (X, -Y) metres; height = three.js Y in metres
const M = v => v / 1000;
const WALL_H = 3.0;

function canvasTex(w, h, draw, repeat) {
  const c = document.createElement('canvas'); c.width = w; c.height = h;
  draw(c.getContext('2d'), w, h);
  const t = new THREE.CanvasTexture(c);
  t.colorSpace = THREE.SRGBColorSpace;
  if (repeat) { t.wrapS = t.wrapT = THREE.RepeatWrapping; t.repeat.set(...repeat); }
  t.anisotropy = 8;
  return t;
}
function rnd(seed) { let s = Math.abs(Math.floor(seed)) % 2147483646 + 1; return () => (s = (s * 16807) % 2147483647) / 2147483647; }
function logoTex(text, fg, bg, w = 1024, h = 256) {
  return canvasTex(w, h, (g) => {
    if (bg) { g.fillStyle = bg; g.fillRect(0, 0, w, h); }
    const fs = Math.min(h * 0.62, w * 0.3 * (4 / Math.max(4, String(text).length)) * 1.6);
    g.fillStyle = fg; g.font = `600 ${fs}px Georgia, "Times New Roman", serif`; g.textAlign = 'center'; g.textBaseline = 'middle';
    if ('letterSpacing' in g) g.letterSpacing = `${fs * 0.18}px`;
    g.fillText(text, w / 2, h * 0.54);
  });
}
const terrazzo = canvasTex(512, 512, (g, w, h) => {
  g.fillStyle = '#f3ece7'; g.fillRect(0, 0, w, h);
  const r = rnd(7), cols = ['#e3cfc9', '#d8d2cf', '#efc9cf', '#cfc5bd', '#ffffff', '#c9b7ae'];
  for (let i = 0; i < 2600; i++) { g.fillStyle = cols[i % cols.length]; g.beginPath();
    g.ellipse(r() * w, r() * h, 1 + r() * 4, 1 + r() * 3, r() * 3, 0, 7); g.fill(); }
}, [1 / 1.2, 1 / 1.2]);                       // floor UVs are metres -> one tile per 1.2 m
const oak = canvasTex(256, 256, (g, w, h) => {
  g.fillStyle = '#d8b994'; g.fillRect(0, 0, w, h);
  const r = rnd(3);
  for (let i = 0; i < 90; i++) { g.strokeStyle = `rgba(${140 + r() * 40},${100 + r() * 30},${60 + r() * 20},${0.15 + r() * 0.2})`;
    g.lineWidth = 1 + r() * 2; g.beginPath(); const y = r() * h; g.moveTo(0, y);
    g.bezierCurveTo(w * .3, y + r() * 8 - 4, w * .6, y + r() * 8 - 4, w, y + r() * 6 - 3); g.stroke(); }
});

// default finishes; a brand's "materials" component recolours / replaces them
const mat = {
  floor:  new THREE.MeshStandardMaterial({ map: terrazzo, roughness: 0.35 }),
  bohFloor: new THREE.MeshStandardMaterial({ color: '#cfc9c4', roughness: 0.8 }),
  wall:   new THREE.MeshStandardMaterial({ color: '#f7f1ed', roughness: 0.9 }),
  white:  new THREE.MeshStandardMaterial({ color: '#fbf7f4', roughness: 0.45 }),
  oak:    new THREE.MeshStandardMaterial({ map: oak, roughness: 0.55 }),
  marble: new THREE.MeshStandardMaterial({ color: '#f6f1ee', roughness: 0.15 }),
  gold:   new THREE.MeshStandardMaterial({ color: '#d4b07a', metalness: 1, roughness: 0.28 }),
  silver: new THREE.MeshStandardMaterial({ color: '#e8eaee', metalness: 1, roughness: 0.12 }),
  glass:  new THREE.MeshPhysicalMaterial({ color: '#ffffff', roughness: 0.03, transparent: true, opacity: 0.18, depthWrite: false, side: THREE.DoubleSide }),
  storefront: new THREE.MeshPhysicalMaterial({ color: '#dfeef0', roughness: 0.02, transparent: true, opacity: 0.22, depthWrite: false, side: THREE.DoubleSide }),
  mirror: new THREE.MeshStandardMaterial({ color: '#eef2f5', metalness: 1, roughness: 0.02 }),
  led:    new THREE.MeshStandardMaterial({ color: '#fff6e8', emissive: '#fff1dc', emissiveIntensity: 1.4 }),
  steel:  new THREE.MeshStandardMaterial({ color: '#9aa1a8', metalness: 0.6, roughness: 0.45 }),
  dark:   new THREE.MeshStandardMaterial({ color: '#4a3d42', roughness: 0.6 }),
  partition: new THREE.MeshStandardMaterial({ color: '#f3ede9', roughness: 0.85 }),
  bust:   new THREE.MeshStandardMaterial({ color: '#f1e4df', roughness: 0.7 }),
};
const _mc = {};
const accent = c => _mc['a' + c] ||= new THREE.MeshStandardMaterial({ color: c, roughness: 0.6 });
const glow   = c => _mc['g' + c] ||= new THREE.MeshStandardMaterial({ color: c, emissive: c, emissiveIntensity: 0.55, roughness: 0.8 });
const velvet = c => _mc['v' + c] ||= new THREE.MeshStandardMaterial({ color: new THREE.Color(c).multiplyScalar(0.92), roughness: 0.95 });
const secColor = f => DATA.sections[f.layer]?.color || '#f3c4cc';   // the colour of the section (DXF layer) a fixture sits in

const root = new THREE.Group();
const tall = [];          // full-height elements that the "walls" toggle cuts down
const spinners = [];      // push a Group here and it rotates slowly
const labels = [];

function box(parent, w, h, d, material, x, y, z, shadow = true) {
  const m = new THREE.Mesh(new THREE.BoxGeometry(w, h, d), material);
  m.position.set(x, y, z); m.castShadow = shadow; m.receiveShadow = true; parent.add(m); return m;
}
function cyl(parent, rt, rb, h, material, x, y, z, seg = 24) {
  const m = new THREE.Mesh(new THREE.CylinderGeometry(rt, rb, h, seg), material);
  m.position.set(x, y, z); m.castShadow = m.receiveShadow = true; parent.add(m); return m;
}
function archShape(w, h) {
  const r = w / 2, s = new THREE.Shape(); s.moveTo(-w / 2, 0); s.lineTo(w / 2, 0); s.lineTo(w / 2, h - r);
  s.absarc(0, h - r, r, 0, Math.PI, false); s.lineTo(-w / 2, 0); return s;
}
function archFrame(w, h, t) {
  const s = archShape(w, h), hole = new THREE.Path();
  const iw = w - 2 * t, ih = h - t, r = iw / 2;
  hole.moveTo(-iw / 2, 0); hole.lineTo(-iw / 2, ih - r); hole.absarc(0, ih - r, r, Math.PI, 0, true);
  hole.lineTo(iw / 2, 0); hole.lineTo(-iw / 2, 0); s.holes.push(hole); return s;
}
// small display props are collected, then drawn as a few InstancedMeshes (cheap). kinds: ring bangle bust chain
const props = { ring: [], bangle: [], bust: [], chain: [] };
function prop(kind, obj, x, y, z, ry = 0) {
  const v = new THREE.Vector3(x, y, z).applyMatrix4(obj.matrixWorld);
  const q = new THREE.Quaternion().setFromEuler(new THREE.Euler(0, ry + obj.rotation.y, 0));
  props[kind].push(new THREE.Matrix4().compose(v, q, new THREE.Vector3(1, 1, 1)));
}

// Fixture frame. f = {id, block, layer, label, bb:[x0,y0,x1,y1] (mm), rot, mirror, face}.
// Returns {g, L, D}: g is a Group at the fixture's centre; local +x runs along its length L, local +z points to the
// customer side (front), local -z is the back, y is up; D is the depth. L and D are in metres.
// face = '+y' | '-y' | '+x' | '-x': the plan direction the front looks to.
const FACE_ROT = { '-y': 0, '+y': Math.PI, '+x': Math.PI / 2, '-x': -Math.PI / 2 };
function frame(f, faceOverride) {
  const [x0, y0, x1, y1] = f.bb, sx = M(x1 - x0), sy = M(y1 - y0);
  const face = faceOverride || f.face || (sx >= sy ? '-y' : '+x');
  const g = new THREE.Group();
  g.position.set(M((x0 + x1) / 2), 0, -M((y0 + y1) / 2));
  g.rotation.y = FACE_ROT[face];
  const ns = face === '-y' || face === '+y';
  root.add(g); g.updateWorldMatrix(true, false);
  return { g, L: ns ? sx : sy, D: ns ? sy : sx };
}
function addLabel(f, parent, y) {
  const d = document.createElement('div'); d.className = 'lbl'; d.textContent = f.label;
  const o = new CSS2DObject(d); o.position.set(0, y, 0); parent.add(o); labels.push(o); return o;
}
