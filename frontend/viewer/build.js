// Builds the static parts of a store from scene.json: floor, zones, walls, columns, partitions, glass, doors,
// and every fixture (via parts.js). Nothing here knows a brand or a block name; every size comes from the scene.
import * as THREE from 'three';
import { buildFixture } from './parts.js';

export const MM = 0.001;                              // scene is in millimetres, three.js in metres

const plan = (pts) => pts.map(p => new THREE.Vector2(p[0], p[1]));

/** Extrude a plan-space shape (mm) upwards by `height` mm, starting at `y0` mm. */
function extrude(shape, height, material, y0 = 0) {
  const geo = new THREE.ExtrudeGeometry(shape, { depth: height * MM, bevelEnabled: false });
  geo.rotateX(-Math.PI / 2);                          // (x, y_plan, depth) -> (x, depth, -y_plan)
  geo.scale(MM, 1, MM);
  const mesh = new THREE.Mesh(geo, material);
  mesh.position.y = y0 * MM;
  mesh.castShadow = mesh.receiveShadow = true;
  return mesh;
}

/** An axis-aligned box from a plan rectangle [x0, y0, x1, y1] and a height range, in mm. */
function slab(rect, z0, z1, material) {
  const [x0, y0, x1, y1] = rect;
  const mesh = new THREE.Mesh(new THREE.BoxGeometry((x1 - x0) * MM, (z1 - z0) * MM, (y1 - y0) * MM), material);
  mesh.position.set((x0 + x1) / 2 * MM, (z0 + z1) / 2 * MM, -(y0 + y1) / 2 * MM);
  mesh.castShadow = mesh.receiveShadow = true;
  return mesh;
}

/** The shopfront line for each front side: [along-axis a, b] -> plan rectangle of a thin glass pane. */
function glassRect(side, size, a, b) {
  const t = 20;
  return { '-y': [a, 0, b, t], '+y': [a, size[1] - t, b, size[1]],
           '-x': [0, a, t, b], '+x': [size[0] - t, a, size[0], b] }[side];
}

export function buildStore(scene) {
  const theme = scene.theme, wallH = theme.wall_height_mm, size = scene.size;
  const root = new THREE.Group();
  const walls = new THREE.Group();                    // walls, columns, partitions: toggled together (wall mode)
  const fixtures = [];

  const std = (color, extra = {}) => new THREE.MeshStandardMaterial({ color, roughness: 0.9, ...extra });

  // floor: the store outline, then each named zone on top in its own colour
  if (scene.outline) root.add(extrude(new THREE.Shape(plan(scene.outline)), 20, std(theme.materials.floor), -20));
  for (const zone of Object.values(scene.zones)) {
    if (zone.poly) root.add(extrude(new THREE.Shape(plan(zone.poly)), 4, std(zone.floor), 1));
  }

  // walls (a wall can have holes), columns, partitions
  const wallMat = std(theme.materials.wall);
  for (const w of scene.walls) {
    const shape = new THREE.Shape(plan(w.o));
    for (const h of w.h) shape.holes.push(new THREE.Path(plan(h)));
    walls.add(extrude(shape, wallH, wallMat));
  }
  const columnMat = std('#cfcac2');
  for (const c of scene.columns) walls.add(slab(c, 0, wallH, columnMat));
  const partitionMat = std('#d9dde0', { roughness: 0.6 });
  for (const p of scene.partitions) walls.add(slab(p, 0, Math.min(2700, wallH), partitionMat));
  root.add(walls);

  // glass shopfront
  const glassMat = std('#bcd6e0', { transparent: true, opacity: 0.35, roughness: 0.1 });
  for (const [a, b] of scene.glass) {
    const rect = glassRect(scene.front_side, size, a, b);
    if (rect) root.add(slab(rect, 0, theme.glass_height_mm, glassMat));
  }

  // doors: a marker on the floor (green = main entrance)
  for (const d of scene.doors) root.add(slab(d.b, 0, 30, std(d.main ? '#2e9e5b' : '#c98a1c')));

  // fixtures
  for (const item of scene.items) {
    const group = buildFixture(item, scene.fixture_designs[item.block], theme);
    root.add(group);
    fixtures.push(group);
  }
  return { root, walls, fixtures };
}
