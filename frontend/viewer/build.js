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

/** A square tile pattern in the zone's own colour: base fill, slightly darker grout lines. Repeats every `tilesPerRepeat` tiles. */
function tileTexture(color, tilesPerRepeat = 4) {
  const size = 256, cv = document.createElement('canvas');
  cv.width = cv.height = size;
  const g = cv.getContext('2d');
  g.fillStyle = color;
  g.fillRect(0, 0, size, size);
  g.strokeStyle = 'rgba(0,0,0,0.10)';
  g.lineWidth = 2;
  for (let i = 0; i <= size; i += size / tilesPerRepeat) {
    g.beginPath(); g.moveTo(i, 0); g.lineTo(i, size); g.stroke();
    g.beginPath(); g.moveTo(0, i); g.lineTo(size, i); g.stroke();
  }
  const tex = new THREE.CanvasTexture(cv);
  tex.colorSpace = THREE.SRGBColorSpace;
  tex.wrapS = tex.wrapT = THREE.RepeatWrapping;
  return tex;
}

export function buildStore(scene) {
  const theme = scene.theme, wallH = theme.wall_height_mm, size = scene.size;
  const root = new THREE.Group();
  const walls = new THREE.Group();                    // walls, columns, partitions: toggled together (wall mode)
  const fixtures = [];

  const std = (color, extra = {}) => new THREE.MeshStandardMaterial({ color, roughness: 0.9, ...extra });

  // ground around the store, a darker slab under it, then the floor: each named zone on top in its own tiled colour
  const ground = new THREE.Mesh(new THREE.PlaneGeometry(200, 200), std('#dcd9d2', { roughness: 1 }));
  ground.rotation.x = -Math.PI / 2;
  ground.position.set(size[0] / 2 * MM, -0.081, -size[1] / 2 * MM);
  ground.receiveShadow = true;
  root.add(ground);
  const floorMat = (color) => {                       // extruded UVs are in plan mm; one texture repeat = 4 tiles of 1.2 m
    const tex = tileTexture(color);
    tex.repeat.set(1 / 4800, 1 / 4800);
    return std('#ffffff', { map: tex, roughness: 0.6 });
  };
  if (scene.outline) root.add(extrude(new THREE.Shape(plan(scene.outline)), 60, std('#7d8084'), -80));
  if (scene.outline) root.add(extrude(new THREE.Shape(plan(scene.outline)), 20, floorMat(theme.materials.floor), -20));
  for (const zone of Object.values(scene.zones)) {
    if (zone.poly) root.add(extrude(new THREE.Shape(plan(zone.poly)), 4, floorMat(zone.floor), 1));
  }

  // walls (a wall can have holes), columns, partitions
  const wallMat = std(theme.materials.wall);
  for (const w of scene.walls) {
    const shape = new THREE.Shape(plan(w.o));
    for (const h of w.h) shape.holes.push(new THREE.Path(plan(h)));
    const wall = extrude(shape, wallH, wallMat);
    walls.add(wall);
    const edges = new THREE.LineSegments(new THREE.EdgesGeometry(wall.geometry, 30),       // fine outline, as in an architect's model
                                         new THREE.LineBasicMaterial({ color: 0x55585c, transparent: true, opacity: 0.45 }));
    edges.position.copy(wall.position);
    walls.add(edges);
  }
  const columnMat = std('#cfcac2');
  for (const c of scene.columns) walls.add(slab(c, 0, wallH, columnMat));
  const partitionMat = std('#d9dde0', { roughness: 0.6 });
  for (const p of scene.partitions) walls.add(slab(p, 0, Math.min(2700, wallH), partitionMat));
  root.add(walls);

  // glass shopfront
  const glassMat = std('#bcd6e0', { transparent: true, opacity: 0.35, roughness: 0.1 });
  const frameMat = std('#2b2c2e', { metalness: 0.4, roughness: 0.4 });
  const horizontal = scene.front_side === '-y' || scene.front_side === '+y';
  for (const [a, b] of scene.glass) {
    const rect = glassRect(scene.front_side, size, a, b);
    if (!rect) continue;
    root.add(slab(rect, 0, theme.glass_height_mm, glassMat));
    const bars = Math.max(1, Math.round((b - a) / 1200));                     // a thin dark mullion about every 1.2 m
    for (let i = 0; i <= bars; i++) {
      const at = a + (b - a) * i / bars, edge = scene.front_side === '-y' || scene.front_side === '-x' ? 0 : (horizontal ? size[1] : size[0]) - 40;
      root.add(slab(horizontal ? [at - 20, edge, at + 20, edge + 40] : [edge, at - 20, edge + 40, at + 20], 0, theme.glass_height_mm, frameMat));
    }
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
