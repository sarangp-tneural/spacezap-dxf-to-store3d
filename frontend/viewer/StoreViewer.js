// StoreViewer: one object that shows a scene.json in 3D.
//
//   const viewer = new StoreViewer(containerElement, { onSelect: (info) => ... });
//   viewer.load(scene);            // replace what is shown
//   viewer.setView('iso' | 'top' | 'front' | 'walk');
//   viewer.setWallMode('full' | 'low' | 'hidden');
//   viewer.dispose();
//
// Everything that depends on the store (camera centre, shadow area, wall height, walking start) is computed
// from scene.size, scene.theme, scene.outline and scene.doors: nothing is tuned for one store.
import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { PointerLockControls } from 'three/addons/controls/PointerLockControls.js';
import { buildStore, MM } from './build.js';

const EYE_HEIGHT = 1.65;       // metres
const WALK_SPEED = 1.6;        // metres per second (shift = run)

function insidePolygon(x, y, poly) {                      // ray casting, plan millimetres
  let inside = false;
  for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) {
    const [xi, yi] = poly[i], [xj, yj] = poly[j];
    if ((yi > y) !== (yj > y) && x < ((xj - xi) * (y - yi)) / (yj - yi) + xi) inside = !inside;
  }
  return inside;
}

export class StoreViewer {
  constructor(container, { onSelect = () => {}, background = '#e9eaec' } = {}) {
    this.container = container;
    this.onSelect = onSelect;
    this.scene = null;
    this.content = null;
    this.fixtures = [];
    this.mode = 'orbit';
    this.keys = new Set();
    this.selection = null;
    this.highlights = [];

    const { clientWidth: w, clientHeight: h } = container;
    this.renderer = new THREE.WebGLRenderer({ antialias: true, preserveDrawingBuffer: true });
    this.renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
    this.renderer.setSize(w || innerWidth, h || innerHeight);
    this.renderer.shadowMap.enabled = true;
    this.renderer.shadowMap.type = THREE.PCFSoftShadowMap;
    container.appendChild(this.renderer.domElement);

    this.three = new THREE.Scene();
    this.three.background = new THREE.Color(background);
    this.camera = new THREE.PerspectiveCamera(45, (w || innerWidth) / (h || innerHeight), 0.05, 300);
    this.orbit = new OrbitControls(this.camera, this.renderer.domElement);
    this.look = new PointerLockControls(this.camera, this.renderer.domElement);
    this.three.add(new THREE.HemisphereLight('#ffffff', '#9a9fa8', 1.1));
    this.sun = new THREE.DirectionalLight('#ffffff', 0.9);
    this.sun.castShadow = true;
    this.sun.shadow.bias = -0.0004;
    this.sun.shadow.normalBias = 0.02;
    this.three.add(this.sun, this.sun.target);

    this._onResize = () => this.resize();
    this._onClick = (e) => this.pick(e);
    this._onKeyDown = (e) => this.keys.add(e.code);
    this._onKeyUp = (e) => this.keys.delete(e.code);
    addEventListener('resize', this._onResize);
    addEventListener('keydown', this._onKeyDown);
    addEventListener('keyup', this._onKeyUp);
    this.renderer.domElement.addEventListener('click', this._onClick);

    this.clock = new THREE.Clock();
    this.renderer.setAnimationLoop(() => this.frame());
  }

  // ------------------------------------------------------------ loading

  load(scene) {
    if (this.content) { this.three.remove(this.content); this.disposeObject(this.content); }
    this.scene = scene;
    const built = buildStore(scene);
    this.content = built.root;
    this.walls = built.walls;
    this.fixtures = built.fixtures;
    this.three.add(this.content);
    this.selection = null;
    this.highlight([]);

    // the sun and its shadow area follow the store size
    const [sx, sy] = scene.size, span = Math.max(sx, sy) * MM;
    const cx = sx / 2 * MM, cz = -sy / 2 * MM;
    this.sun.position.set(cx + span * 0.2, span * 1.8, cz + span * 0.15);
    this.sun.target.position.set(cx, 0, cz);
    const cam = this.sun.shadow.camera;
    cam.left = -span; cam.right = span; cam.top = span; cam.bottom = -span; cam.far = span * 4;
    cam.updateProjectionMatrix();
    this.sun.shadow.mapSize.set(2048, 2048);
    this.setView('iso');
  }

  disposeObject(obj) {
    obj.traverse(o => { if (o.geometry) o.geometry.dispose(); });
  }

  // ------------------------------------------------------------ views

  setView(name) {
    if (!this.scene) return;
    const [sx, sy] = this.scene.size, span = Math.max(sx, sy) * MM;
    const cx = sx / 2 * MM, cz = -sy / 2 * MM;
    this.stopWalk();
    if (name === 'walk') return this.startWalk();
    this.orbit.enabled = true;
    this.orbit.target.set(cx, 0.8, cz);
    const front = this.scene.front_side || '-y';                 // customers come from the shopfront side
    const [dx, dy] = { '-y': [0, -1], '+y': [0, 1], '-x': [-1, 0], '+x': [1, 0] }[front];   // plan direction to the front
    const toFront = new THREE.Vector3(dx, 0, -dy);               // plan y is three -z
    const side = new THREE.Vector3(-toFront.z, 0, toFront.x);
    if (name === 'top') this.camera.position.set(cx, span * 1.9, cz + 0.001);
    else if (name === 'front') this.camera.position.set(cx, 2.2, cz).addScaledVector(toFront, span * 1.4);
    else this.camera.position.set(cx, span * 0.85, cz).addScaledVector(toFront, span * 0.95).addScaledVector(side, span * 0.55);
    this.orbit.update();
    this.view = name;
  }

  setWallMode(mode) {
    if (!this.walls) return;
    this.walls.visible = mode !== 'hidden';
    this.walls.scale.y = mode === 'low' ? 0.25 : 1;
  }

  // ------------------------------------------------------------ walk-through

  startWalk() {
    const s = this.scene, [sx, sy] = s.size;
    const door = s.doors.find(d => d.main) || s.doors[0];
    const centre = [sx / 2, sy / 2];
    let start = door ? [(door.b[0] + door.b[2]) / 2, (door.b[1] + door.b[3]) / 2] : [sx / 2, sy * 0.05];
    // step from the door a little way into the store, facing the middle
    const dx = centre[0] - start[0], dy = centre[1] - start[1], len = Math.hypot(dx, dy) || 1;
    start = [start[0] + dx / len * 1200, start[1] + dy / len * 1200];
    if (s.outline && !insidePolygon(start[0], start[1], s.outline)) start = centre;
    this.camera.position.set(start[0] * MM, EYE_HEIGHT, -start[1] * MM);
    this.camera.lookAt(centre[0] * MM, EYE_HEIGHT, -centre[1] * MM);
    this.orbit.enabled = false;
    this.mode = 'walk';
    this.view = 'walk';
    this._lockOnClick = () => { if (this.mode === 'walk') this.look.lock(); };
    this.renderer.domElement.addEventListener('click', this._lockOnClick);
  }

  stopWalk() {
    if (this.mode !== 'walk') return;
    this.mode = 'orbit';
    this.renderer.domElement.removeEventListener('click', this._lockOnClick);
    if (this.look.isLocked) this.look.unlock();
  }

  walk(dt) {
    const k = this.keys;
    const speed = WALK_SPEED * (k.has('ShiftLeft') ? 2.2 : 1) * dt;
    const forward = (k.has('KeyW') || k.has('ArrowUp') ? 1 : 0) - (k.has('KeyS') || k.has('ArrowDown') ? 1 : 0);
    const strafe = (k.has('KeyD') ? 1 : 0) - (k.has('KeyA') ? 1 : 0);
    if (k.has('ArrowLeft')) this.camera.rotation.y += 1.4 * dt;
    if (k.has('ArrowRight')) this.camera.rotation.y -= 1.4 * dt;
    if (!forward && !strafe) return;
    const dir = new THREE.Vector3();
    this.camera.getWorldDirection(dir);
    dir.y = 0; dir.normalize();
    const side = new THREE.Vector3(-dir.z, 0, dir.x);
    const move = dir.multiplyScalar(forward * speed).add(side.multiplyScalar(strafe * speed));
    const next = this.camera.position.clone().add(move);
    // stay inside the store outline (plan coordinates are mm, three z is -y)
    const outline = this.scene.outline;
    if (!outline || insidePolygon(next.x / MM, -next.z / MM, outline)) this.camera.position.copy(next);
  }

  // ------------------------------------------------------------ inspecting

  pick(e) {
    if (this.mode === 'walk' && this.look.isLocked) return;
    const rect = this.renderer.domElement.getBoundingClientRect();
    const mouse = new THREE.Vector2(((e.clientX - rect.left) / rect.width) * 2 - 1, -((e.clientY - rect.top) / rect.height) * 2 + 1);
    const ray = new THREE.Raycaster();
    ray.setFromCamera(mouse, this.camera);
    const hit = ray.intersectObjects(this.fixtures, true)[0];
    if (!hit) return this.select(null);
    let obj = hit.object;
    while (obj && !obj.userData.itemId) obj = obj.parent;
    this.select(obj);
  }

  /** Outline the fixtures with these item ids (e.g. the ones that break a rule). Pass [] to clear. */
  highlight(ids, color = '#e5484d') {
    for (const helper of this.highlights) this.three.remove(helper);
    this.highlights = [];
    const wanted = new Set(ids);
    for (const group of this.fixtures) {
      if (!wanted.has(group.userData.itemId)) continue;
      const helper = new THREE.BoxHelper(group, color);
      this.three.add(helper);
      this.highlights.push(helper);
    }
    return this.highlights.length;
  }

  select(group) {
    if (this.selection) { this.three.remove(this.selection.helper); }
    this.selection = null;
    if (!group) return this.onSelect(null);
    const helper = new THREE.BoxHelper(group, '#ffb400');
    this.three.add(helper);
    this.selection = { group, helper };
    this.onSelect({ ...group.userData });
  }

  // ------------------------------------------------------------ loop

  frame() {
    const dt = Math.min(this.clock.getDelta(), 0.1);
    if (this.mode === 'walk') this.walk(dt); else this.orbit.update();
    this.renderer.render(this.three, this.camera);
  }

  resize() {
    const w = this.container.clientWidth || innerWidth, h = this.container.clientHeight || innerHeight;
    this.renderer.setSize(w, h);
    this.camera.aspect = w / h;
    this.camera.updateProjectionMatrix();
  }

  dispose() {
    this.renderer.setAnimationLoop(null);
    removeEventListener('resize', this._onResize);
    removeEventListener('keydown', this._onKeyDown);
    removeEventListener('keyup', this._onKeyUp);
    this.renderer.domElement.removeEventListener('click', this._onClick);
    if (this.content) this.disposeObject(this.content);
    this.renderer.dispose();
    this.renderer.domElement.remove();
  }
}
