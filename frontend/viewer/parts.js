// Generic parts renderer: turns one fixture design (a list of simple shapes, see docs/parts_spec.md)
// into three.js meshes. No brand names and no block names live in this file: everything comes from the scene.
//
// Units: the scene is in millimetres, three.js here is in metres. Plan (x, y) -> three (x, up, -y).
import * as THREE from 'three';

const MM = 0.001;

// ---------------------------------------------------------------- materials

const NAMED = {
  white:  { color: '#f6f5f1' },
  dark:   { color: '#2a2b2d' },
  wood:   { color: '#8b5e3c' },
  steel:  { color: '#b8bcc2', metalness: 0.6, roughness: 0.35 },
  glass:  { color: '#bcd6e0', transparent: true, opacity: 0.35 },
  mirror: { color: '#e4edf1', metalness: 0.9, roughness: 0.08 },
  light:  { color: '#fff6df', emissive: '#fff1c8', emissiveIntensity: 0.8 },
};
const cache = new Map();

/** Colour of a material name for a fixture ('brand' = its sub-brand colour from the theme). */
export function colorOf(name, subBrand, theme) {
  if (name === 'brand') return (theme.sub_brand_colors && theme.sub_brand_colors[subBrand]) || '#2a2b2d';
  if (/^#[0-9a-f]{6}$/i.test(name)) return name;
  return (NAMED[name] || NAMED.white).color;
}

export function makeMaterial(name, subBrand, theme) {
  const key = `${name}|${colorOf(name, subBrand, theme)}`;
  if (!cache.has(key)) {
    const base = NAMED[name] || {};
    cache.set(key, new THREE.MeshStandardMaterial({ roughness: 0.7, metalness: 0, ...base, color: colorOf(name, subBrand, theme) }));
  }
  return cache.get(key);
}

function isDark(hex) {
  const n = parseInt(hex.slice(1), 16);
  const lum = 0.299 * (n >> 16) + 0.587 * ((n >> 8) & 255) + 0.114 * (n & 255);
  return lum < 140;
}

// ---------------------------------------------------------------- the local frame

/** Fixture frame: v runs back -> front in the facing direction f; u runs along the footprint side
 *  perpendicular to it (clockwise from f in the plan: facing +y gives u toward +x). */
function makeFrame(b, f) {
  const [x0, y0, x1, y1] = b, W = x1 - x0, H = y1 - y0;
  const maps = {
    '+y': (u, v) => [x0 + u * W, y0 + v * H],
    '-y': (u, v) => [x1 - u * W, y1 - v * H],
    '+x': (u, v) => [x0 + v * W, y1 - u * H],
    '-x': (u, v) => [x1 - v * W, y0 + u * H],
  };
  const sideways = f === '+x' || f === '-x';
  return { f, toPlan: maps[f] || maps['+y'], lenU: sideways ? H : W, lenV: sideways ? W : H };
}

const three = (x, z, y) => new THREE.Vector3(x * MM, z * MM, -y * MM);     // plan x, height z, plan y

function rectOf(frame, u, v) {
  const a = frame.toPlan(u[0], v[0]), c = frame.toPlan(u[1], v[1]);
  return [Math.min(a[0], c[0]), Math.min(a[1], c[1]), Math.max(a[0], c[0]), Math.max(a[1], c[1])];
}

function boxMesh(rect, z0, z1, material) {
  const [xa, ya, xb, yb] = rect;
  const geo = new THREE.BoxGeometry((xb - xa) * MM, (z1 - z0) * MM, (yb - ya) * MM);
  const mesh = new THREE.Mesh(geo, material);
  mesh.position.copy(three((xa + xb) / 2, (z0 + z1) / 2, (ya + yb) / 2));
  return mesh;
}

/** Extrude a plan-space shape upwards from z0 to z1. */
function extrude(shape, z0, z1, material) {
  const geo = new THREE.ExtrudeGeometry(shape, { depth: (z1 - z0) * MM, bevelEnabled: false });
  geo.rotateX(-Math.PI / 2);      // (x, y_plan, depth) -> (x, depth, -y_plan)
  geo.scale(MM, 1, MM);           // plan mm -> m; depth is already in metres
  const mesh = new THREE.Mesh(geo, material);
  mesh.position.y = z0 * MM;
  return mesh;
}

function circleShape(cx, cy, r, innerR) {
  const s = new THREE.Shape();
  s.absarc(cx, cy, r, 0, Math.PI * 2, false);
  if (innerR) {
    const hole = new THREE.Path();
    hole.absarc(cx, cy, innerR, 0, Math.PI * 2, true);
    s.holes.push(hole);
  }
  return s;
}

// ---------------------------------------------------------------- text panels

function labelTexture(text, bgColor, aspect) {
  const h = 128, w = Math.max(64, Math.min(1024, Math.round(h * aspect)));
  const canvas = document.createElement('canvas');
  canvas.width = w; canvas.height = h;
  const ctx = canvas.getContext('2d');
  ctx.fillStyle = bgColor; ctx.fillRect(0, 0, w, h);
  ctx.fillStyle = isDark(bgColor) ? '#ffffff' : '#111111';
  ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
  let size = h * 0.7;
  ctx.font = `bold ${size}px sans-serif`;
  const fit = (w * 0.9) / Math.max(1, ctx.measureText(text).width);
  if (fit < 1) { size *= fit; ctx.font = `bold ${size}px sans-serif`; }
  ctx.fillText(text, w / 2, h / 2);
  const tex = new THREE.CanvasTexture(canvas);
  tex.colorSpace = THREE.SRGBColorSpace;
  return tex;
}

// BoxGeometry face order: +x, -x, +y(up), -y(down), +z, -z. Plan +y is three -z.
const FACE_OF = { '+x': 0, '-x': 1, '+y': 5, '-y': 4 };

function textPanel(part, frame, subBrand, theme) {
  const rect = rectOf(frame, part.u, part.v);
  const t = 5;                                                    // panel is 10 mm thick
  if (frame.f === '+y' || frame.f === '-y') { rect[1] -= t; rect[3] += t; } else { rect[0] -= t; rect[2] += t; }
  const [z0, z1] = part.z;
  const w = (part.u[1] - part.u[0]) * frame.lenU;                // panel width in mm, for the text aspect ratio
  const bg = colorOf(part.material, subBrand, theme);
  const plain = makeMaterial(part.material, subBrand, theme);
  const mats = Array(6).fill(plain);
  mats[FACE_OF[frame.f]] = new THREE.MeshStandardMaterial({ map: labelTexture(part.text, bg, w / Math.max(1, z1 - z0)), roughness: 0.6 });
  return boxMesh(rect, z0, z1, mats);
}

// ---------------------------------------------------------------- one part

function wedge(part, frame, material) {
  const [u0, u1] = part.u, [v0, v1] = part.v, [z0, z1] = part.z;
  const corners = [[u0, v0], [u1, v0], [u1, v1], [u0, v1]];
  const low = { front: c => c[1] === v1, back: c => c[1] === v0, left: c => c[0] === u0, right: c => c[0] === u1 }[part.low_side];
  const pts = corners.map(c => frame.toPlan(c[0], c[1]));
  const tops = corners.map(c => (low(c) ? part.low_mm : z1));
  const verts = [...pts.map(p => three(p[0], z0, p[1])), ...pts.map((p, i) => three(p[0], tops[i], p[1]))];
  const geo = new THREE.BufferGeometry().setFromPoints(verts);
  geo.setIndex([0, 2, 1, 0, 3, 2, 4, 5, 6, 4, 6, 7, 0, 1, 5, 0, 5, 4, 1, 2, 6, 1, 6, 5, 2, 3, 7, 2, 7, 6, 3, 0, 4, 3, 4, 7]);
  geo.computeVertexNormals();
  const mat = material.clone();
  mat.side = THREE.DoubleSide;                                    // winding changes with facing; draw both sides
  return new THREE.Mesh(geo, mat);
}

/** One part -> a three.js object (or null for something we cannot draw). */
function buildPart(part, frame, subBrand, theme) {
  const material = makeMaterial(part.material, subBrand, theme);
  switch (part.shape) {
    case 'box':
      return boxMesh(rectOf(frame, part.u, part.v), part.z[0], part.z[1], material);
    case 'cylinder': {
      const [x, y] = frame.toPlan(part.u[0], part.v[0]);
      const geo = new THREE.CylinderGeometry(part.r_mm * MM, part.r_mm * MM, (part.z[1] - part.z[0]) * MM, 28);
      const mesh = new THREE.Mesh(geo, material);
      mesh.position.copy(three(x, (part.z[0] + part.z[1]) / 2, y));
      return mesh;
    }
    case 'sphere': {
      const [x, y] = frame.toPlan(part.u[0], part.v[0]);
      const mesh = new THREE.Mesh(new THREE.SphereGeometry(part.r_mm * MM, 24, 16), material);
      mesh.position.copy(three(x, part.z[0], y));
      return mesh;
    }
    case 'ring': {
      const [x, y] = frame.toPlan(part.u[0], part.v[0]);
      const m = extrude(circleShape(x, y, part.r_mm, part.r_mm - part.thickness_mm), part.z[0], part.z[1], material);
      return m;
    }
    case 'shelves': {
      const group = new THREE.Group();
      const rect = rectOf(frame, part.u, part.v);
      for (let z = part.z[0]; z <= part.z[1] + 0.5; z += part.step_mm) group.add(boxMesh(rect, z, z + 20, material));
      return group;
    }
    case 'text_panel':
      return textPanel(part, frame, subBrand, theme);
    case 'wedge':
      return wedge(part, frame, material);
    case 'prism': {
      const shape = new THREE.Shape(part.points.map(p => new THREE.Vector2(...frame.toPlan(p[0], p[1]))));
      return extrude(shape, part.z[0], part.z[1], material);
    }
    default:
      return null;
  }
}

// ---------------------------------------------------------------- one fixture

/** Build the 3D group for one placed item. `design` is scene.fixture_designs[item.block]. */
export function buildFixture(item, design, theme) {
  const group = new THREE.Group();
  const frame = makeFrame(item.b, item.f);
  const parts = design.parts.slice();
  if (design.fallback) {          // labelled box: show the name on the front so it is obvious what is missing
    parts.push({ shape: 'text_panel', u: [0.05, 0.95], v: [1, 1], z: [design.height_mm * 0.4, design.height_mm * 0.8],
                 text: design.display_name.slice(0, 24), material: 'dark' });
  }
  for (const part of parts) {
    const obj = buildPart(part, frame, design.sub_brand, theme);
    if (obj) group.add(obj);
  }
  group.traverse(o => { if (o.isMesh) { o.castShadow = true; o.receiveShadow = true; } });
  group.userData = { itemId: item.id, block: item.block, display_name: design.display_name,
                     sub_brand: design.sub_brand, zone: item.z, height_mm: design.height_mm,
                     size_mm: [item.b[2] - item.b[0], item.b[3] - item.b[1]] };
  return group;
}
