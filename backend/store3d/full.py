"""Full-quality mode: Claude works the way it does on claude.ai, with no template and no library.

It gets the whole drawing (a full geometry dump in plan.json + the raw DXF), looks at the reference photos you supply
(web search is for text about the brand only), then writes the COMPLETE three.js page itself (Write / Edit on page.html). After each save it
calls check_page, which runs the page in Node (real three.js, stubbed browser) and returns numbers: syntax / runtime
errors, mesh count, the size of the model against the plan. No browser and no screenshots.

Costs more than library mode (nothing is reused) but is not limited to the fixed template or to ~40-line fixtures.
"""
import asyncio
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

import ezdxf
from ezdxf import bbox as ezbbox

from . import agent, db, images
from .fixture_check import CHECK_DIR
from .inventory import build_inventory, clean
from .parse import build_geometry, entity_text, load_doc, parse_dxf, unit_scale

MAX_TURNS = int(os.environ.get("FULL_MAX_TURNS", "120"))
BUDGET_USD = float(os.environ.get("FULL_MAX_BUDGET_USD", "8"))
MODEL_FIRST = os.environ.get("FULL_MODEL_FIRST", "").strip()     # model when the brand has no kit yet (its first store)
MODEL_NEXT = os.environ.get("FULL_MODEL_NEXT", "").strip()       # model when the brand already has a kit; both fall back to AGENT_MODEL


def pick_model(has_kit):
    """The Full quality model: FULL_MODEL_NEXT if the brand has kit pieces, else FULL_MODEL_FIRST, else AGENT_MODEL."""
    return (MODEL_NEXT if has_kit else MODEL_FIRST) or agent.MODEL
MAX_SHAPES = 6000               # shapes kept in plan.json (the rest are counted, not listed)
MAX_PER_LAYER = 1500
SERVER = "full"

IMPORTMAP = """<script type="importmap">
{ "imports": {
  "three": "https://cdn.jsdelivr.net/npm/three@0.160.0/build/three.module.js",
  "three/addons/": "https://cdn.jsdelivr.net/npm/three@0.160.0/examples/jsm/"
} }
</script>"""

SYSTEM_TEMPLATE = f"""You are an expert three.js developer and retail shop-fit designer. You are given an architectural DXF of a store and a
brand. Produce ONE self-contained HTML page with a complete, beautiful, accurate 3D model of that store: the kind of result a
senior designer would be proud of. Quality matters far more than brevity; there is no code-size limit.

WORKFLOW
1. Read the inventory in the first message, then Read plan.json (full geometry, every layer / shape / block insert / block
   definition, in millimetres, plan x right, plan y up) and, if you need more, store.dxf. Decide for yourself what is a wall,
   glass shopfront, door, column, partition, fixture, wall display, counter, cash desk, back-of-house room, and which blocks are
   containers that hold the real furniture. Do not trust layer names blindly: check shapes and sizes. If a plan_preview image is
   provided, Read it too: it shows which way fixtures face, door swings, labels and room names (positions still come from plan.json).
2. {{RESEARCH}} Note how the real stores look: palette, materials, lighting, ceiling, flooring, fixture styles, signage, typical
   merchandise and how it is displayed.
3. Design from what you saw, then write the page to page.html (Write). Use Edit for later fixes, never rewrite a whole file
   for a small change.
4. BRAND KIT: the brand may already have a kit of saved pieces (listed in the first message, code in kit/*.js). When a saved
   piece fits (same DXF block, or the same role such as "wall bay" / "cash desk"), paste its code verbatim into page.html and use it
   instead of redesigning it: that keeps every store of the brand consistent. Build only what is missing. Before you finish, save
   every reusable piece you wrote (materials palette, signage, shopfront, one builder per fixture type, shared helpers) with
   save_kit_item: standalone function or class declarations that use only THREE (no globals from your page), parametric in size
   (e.g. function buildWallBay(L, D, H) returning a THREE.Group), so they work at any length in the next store. Every top-level
   build*/make*/create* function of your page, and every helper or class they call, must be in the kit: check_page does not say
   OK until they are, and save_page_pieces saves all the missing ones in one call (use it, then tidy any that matter). When the web or
   photos taught you the brand's look (tagline, accent colours, sign colours), also call save_brand_profile once.
5. Call check_page after every save. It runs the page headlessly in Node and replies with errors or measurements. Fix every
   problem it reports and call it again. Stop when it says OK (read any WARNING); then answer with two lines on what you built. A WARNING in an OK reply is a hint to judge, not an error.

PAGE REQUIREMENTS
{{CONTRACT}}
- Single file, vanilla JS in one <script type="module">. Use exactly this import map and three.js r160, nothing else from the
  network (no images, fonts or models): {IMPORTMAP}
  Start the module with `import * as THREE from 'three';` and import OrbitControls / CSS2DRenderer / RoomEnvironment from
  'three/addons/...' (RoomEnvironment: use PMREMGenerator for scene.environment). Make textures with canvas (CanvasTexture).
- Coordinates: three x = plan x / 1000, three z = -plan y / 1000, y is up, metres. Centre the model on the origin using the
  plan extents. A plan rotation of θ degrees (counter-clockwise) is mesh.rotation.y = θ in radians. Rotation / mirror of block
  inserts matter: fixtures must face the customer area, wall units stand with their back to the wall.
- Build the whole shell from the drawing: floor, walls with real thickness and height (about 3 m), the glass shopfront and
  entrance door where the plan has them, columns, partitions, back-of-house rooms, ceiling (a slab with cove light and spots;
  it goes in the ceiling group, the panel hides it from above), ceiling lights / spots, skirting, signage with the
  brand name over the entrance in the brand's real style.
- Every fixture from the plan, in its exact footprint, orientation and a realistic height, designed to look like THIS brand's
  fixtures (wall bays, tables, plinths, counters, cash desk, seating, mirrors, shelves) with believable merchandise on and in
  them. Name each fixture type once as a function and instance it; use shared geometries / materials / InstancedMesh so the
  page stays smooth (target < 400 draw calls). Different block types must look different.
- Add small CSS2D labels for sections / key fixtures (see the contract for the groups), OrbitControls, soft shadows and good
  exposure (ACES tone mapping, sRGB).
- It must work offline from the file once three.js loads, never throw, and handle a window resize.

CHECK_PAGE tells you the model's size against the plan (a model much smaller or larger than the plan, or with few meshes,
means a unit / coordinate / loop mistake) and any runtime error. Treat its numbers as ground truth: you cannot see the page,
so build carefully from the plan numbers instead of guessing.
Keep your chat replies short; the work is the page."""


WEB_TEXT = ("Use WebSearch / WebFetch to read ABOUT the brand (text only: store concept, palette, materials, lighting, signage, fixture "
            "styles, merchandise); do not search for or download images. A few searches are enough; do not loop.")
NO_WEB = "You have no web access: the saved brand notes, the brand kit and the photos are what you have."
NOTES_RULE = ("Save what you learned about the look with save_brand_profile (notes = the FULL merged text, replacing the old notes, "
              "at most 3500 characters (longer is rejected), no sources, URLs or remarks about how you found things, detailed and specific (name the colours, materials, finishes, dimensions and shapes), under these headings: "
              "Overall concept, Materials, Floor, Walls, Ceiling and lighting, Fixtures, Shopfront and signage, Merchandise and display, Colours). "
              "Later runs rely on those notes and will not look at these photos again.")
STUDIED_NOTE = ("Photos studied in earlier runs are already summarised in the saved brand notes: do not ask for them again.")


def research_text(n_new, n_old, use_web):
    """The 'research' step of the system prompt. n_new = photos to study now, n_old = photos already studied."""
    parts = []
    if n_new:
        parts.append(f"The user's NEW reference photo(s) of the brand's store(s) are in the folder refs/: Read EVERY one of them and learn "
                     f"the look (colours, materials, fixture shapes, lighting, signage); they are the source of truth for the look. {NOTES_RULE}")
        if n_old:
            parts.append(STUDIED_NOTE)
    elif n_old:
        parts.append("The brand's photos were studied in earlier runs: " + STUDIED_NOTE + " Do not re-read photos; use the saved notes and the kit.")
    else:
        parts.append("There are no reference photos for this brand.")
    parts.append(WEB_TEXT if use_web else NO_WEB)
    return " ".join(parts)


CONTRACT = """VIEWER CONTRACT. The app adds the control panel itself (Overview / Plan view / Entrance / Walk-through buttons and on-off
switches for fixture labels, zone names, walls and ceiling, in the brand's colours), so:
- Do NOT create any buttons, menus, toggles or camera shortcuts, and no controls hint text. Your only on-screen overlay is a small
  brand title block at the top-LEFT (a div, pointer-events:none). The panel sits at the top-right.
- Render continuously (requestAnimationFrame loop or renderer.setAnimationLoop): the panel moves the camera and the OrbitControls.
- Keep the CSS2DRenderer label layer at position:absolute; inset:0; pointer-events:none so it never blocks the mouse.
- Put ALL wall / column / partition meshes of the shell under one THREE.Group, every fixture label (CSS2DObject) under a second
  group, every zone / section name label under a third, and the ceiling slab, cove and ceiling lights under a fourth. Add all four
  groups to the scene. Never change their visibility yourself (the panel manages them; the ceiling starts visible).
- At the end of your script set exactly:
  window.STORE3D = { scene, camera, controls, renderer,
    bounds: { minX, maxX, minZ, maxZ },   // the store floor in metres, three coordinates
    entrance: { position: [x, 0, z], direction: [dx, dz] },   // main door at floor level; direction = unit vector from the door INTO the store
    groups: { walls, fixtureLabels, zoneLabels, ceiling } };   // controls = your OrbitControls instance"""


def system_prompt(n_new=0, n_old=0, use_web=False):
    return SYSTEM_TEMPLATE.replace("{RESEARCH}", research_text(n_new, n_old, use_web)).replace("{CONTRACT}", CONTRACT)


# ------------------------------------------------------------------ the plan dump (code only)

def _pts(entity, scale):
    kind = entity.dxftype()
    if kind == "LWPOLYLINE":
        pts = [(p[0], p[1]) for p in entity.get_points("xy")]
    else:
        pts = [(v.dxf.location.x, v.dxf.location.y) for v in entity.vertices]
    return [[round(x * scale), round(y * scale)] for x, y in pts]


def _shape(e, scale):
    """One entity as a small JSON dict, or None."""
    kind = e.dxftype()
    try:
        if kind == "LINE":
            return {"t": "line", "p": [[round(e.dxf.start.x * scale), round(e.dxf.start.y * scale)],
                                        [round(e.dxf.end.x * scale), round(e.dxf.end.y * scale)]]}
        if kind in ("LWPOLYLINE", "POLYLINE"):
            return {"t": "poly", "closed": bool(e.closed), "p": _pts(e, scale)}
        if kind == "CIRCLE":
            return {"t": "circle", "c": [round(e.dxf.center.x * scale), round(e.dxf.center.y * scale)], "r": round(e.dxf.radius * scale)}
        if kind == "ARC":
            return {"t": "arc", "c": [round(e.dxf.center.x * scale), round(e.dxf.center.y * scale)], "r": round(e.dxf.radius * scale),
                    "a0": round(e.dxf.start_angle, 1), "a1": round(e.dxf.end_angle, 1)}
        if kind == "INSERT":
            row = {"t": "insert", "block": e.dxf.name, "at": [round(e.dxf.insert.x * scale), round(e.dxf.insert.y * scale)],
                   "rot": round(e.dxf.get("rotation", 0), 1), "sx": round(e.dxf.get("xscale", 1), 3), "sy": round(e.dxf.get("yscale", 1), 3)}
            try:
                ext = ezbbox.extents([e], fast=True)
                if ext.has_data:
                    row["box"] = [round(ext.extmin.x * scale), round(ext.extmin.y * scale), round(ext.extmax.x * scale), round(ext.extmax.y * scale)]
            except (ezdxf.DXFError, ValueError, TypeError, AttributeError):
                pass
            return row
        if kind in ("TEXT", "MTEXT"):
            text = clean(entity_text(e))
            ins = e.dxf.insert
            return {"t": "text", "s": text[:80], "at": [round(ins.x * scale), round(ins.y * scale)]} if text else None
    except (ezdxf.DXFError, AttributeError, TypeError, ValueError):
        return None
    return None


def dump_plan(doc):
    """The whole model space + every block definition as compact JSON (millimetres). Capped; says what was cut."""
    scale, warnings = unit_scale(doc)
    layers, total, cut = {}, 0, 0
    allx, ally = [], []
    for e in doc.modelspace():
        row = layers.setdefault(e.dxf.layer, {"count": 0, "types": {}, "shapes": []})
        row["count"] += 1
        kind = e.dxftype()
        row["types"][kind] = row["types"].get(kind, 0) + 1
        shape = _shape(e, scale)
        if shape is None:
            continue
        if shape["t"] == "poly":
            allx += [p[0] for p in shape["p"]]; ally += [p[1] for p in shape["p"]]
        elif shape["t"] == "line":
            allx += [p[0] for p in shape["p"]]; ally += [p[1] for p in shape["p"]]
        if len(row["shapes"]) >= MAX_PER_LAYER or total >= MAX_SHAPES:
            cut += 1
            continue
        row["shapes"].append(shape)
        total += 1
    blocks = {}
    for blk in doc.blocks:
        if blk.name.startswith("*") or blk.name.startswith("_"):
            continue
        ents = list(blk)
        if not ents:
            continue
        info = {"entities": len(ents), "types": {}, "layers": sorted({e.dxf.layer for e in ents})[:10], "inserts": [], "outlines": []}
        for e in ents:
            info["types"][e.dxftype()] = info["types"].get(e.dxftype(), 0) + 1
            if e.dxftype() == "INSERT" and len(info["inserts"]) < 40:
                s = _shape(e, scale)
                if s:
                    info["inserts"].append(s)
            elif e.dxftype() in ("LWPOLYLINE", "POLYLINE") and len(info["outlines"]) < 25:
                s = _shape(e, scale)
                if s:
                    info["outlines"].append(s)
        try:
            ext = ezbbox.extents(ents, fast=True)
            if ext.has_data:
                info["box"] = [round(ext.extmin.x * scale), round(ext.extmin.y * scale), round(ext.extmax.x * scale), round(ext.extmax.y * scale)]
        except (ezdxf.DXFError, ValueError, TypeError, AttributeError):
            pass
        blocks[blk.name] = info
    raw = [min(allx), min(ally), max(allx), max(ally)] if allx else None
    return {"units": "mm", "warnings": warnings, "raw_extents": raw, "store_outline_mm": store_outline_size(doc),
            "shapes_not_listed": cut, "layers": layers, "blocks": blocks}


def store_outline_size(doc):
    """[width, depth] mm of the store outline as the reader finds it (layer-name keywords): excludes title blocks and sheet borders.
    None if nothing was found."""
    try:
        geo = build_geometry(parse_dxf(doc, None), None, None)
        w, d = geo["size"]
        return [round(w), round(d)] if w > 0 and d > 0 else None
    except Exception:
        return None


def plan_extents(plan):
    """[0, 0, w, d] mm: the store outline's size when the reader found it, else the extents of everything in the file."""
    size = plan.get("store_outline_mm")
    if size:
        return [0, 0, size[0], size[1]]
    raw = plan.get("raw_extents")
    return [0, 0, raw[2] - raw[0], raw[3] - raw[1]] if raw else None


# ------------------------------------------------------------------ the check (Node, no browser)

STUB = r"""
import * as REAL from 'three';
const deep = () => { const f = function () {}; return new Proxy(f, {
  get: (t, k) => k === Symbol.toPrimitive ? () => 0 : k === 'style' || k === 'dataset' ? (t[k] ??= {}) :
    ['clientWidth', 'clientHeight', 'width', 'height', 'innerWidth', 'innerHeight', 'offsetWidth', 'offsetHeight'].includes(k) ? 800 :
    k === 'length' ? 0 : k === 'then' ? undefined : (t[k] ??= deep()),
  set: (t, k, v) => { t[k] = v; return true; }, apply: () => deep(), construct: () => deep() }); };
const errors = [], scenes = [];
globalThis.window = globalThis; window.innerWidth = 1280; window.innerHeight = 800; window.devicePixelRatio = 1;
window.addEventListener = () => {}; window.removeEventListener = () => {};
globalThis.document = { body: deep(), documentElement: deep(), getElementById: () => deep(), querySelector: () => deep(), querySelectorAll: () => [],
  addEventListener() {}, createElementNS: () => deep(), createElement: tag => tag === 'canvas' ? { width: 256, height: 256, style: {}, getContext: () => deep(), addEventListener() {}, toDataURL: () => '' } : deep() };
Object.defineProperty(globalThis, 'navigator', { value: { userAgent: 'node', maxTouchPoints: 0 }, configurable: true });
globalThis.localStorage = { getItem: () => null, setItem() {} };
let frames = 0;
globalThis.requestAnimationFrame = cb => { if (frames++ < 4) setTimeout(() => { try { cb(frames * 16); } catch (e) { errors.push('animate: ' + (e && e.stack || e)); } }, 0); return frames; };
globalThis.cancelAnimationFrame = () => {};
globalThis.ResizeObserver = class { observe() {} disconnect() {} };
class StubRenderer { constructor() { this.domElement = deep(); this.shadowMap = {}; this.info = { render: { calls: 0 } }; }
  setSize() {} setPixelRatio() {} render() {} dispose() {} setAnimationLoop(cb) { this.loop = cb; if (cb) for (let i = 0; i < 3; i++) setTimeout(() => { try { cb(i * 16); } catch (e) { errors.push('animate: ' + (e && e.stack || e)); } }, 0); }
  getContext() { return deep(); } getPixelRatio() { return 1; } getSize(v) { return v.set(800, 600); } setClearColor() {} }
class StubPMREM { constructor() {} fromScene() { return { texture: new REAL.Texture() }; } fromEquirectangular() { return { texture: new REAL.Texture() }; } compileEquirectangularShader() {} dispose() {} }
class TrackedScene extends REAL.Scene { constructor() { super(); scenes.push(this); } }
const THREE = { ...REAL, WebGLRenderer: StubRenderer, PMREMGenerator: StubPMREM, Scene: TrackedScene };
const contract = () => {
  const S = globalThis.STORE3D, problems = [], warnings = [], num = v => Number.isFinite(v);
  if (!S) return { problems: ['window.STORE3D is not set: end your script with window.STORE3D = { scene, camera, controls, renderer, bounds, entrance, groups } (see the VIEWER CONTRACT)'], warnings };
  if (!S.scene || !S.scene.isScene) problems.push('STORE3D.scene must be your THREE.Scene');
  if (!S.camera || !S.camera.isCamera) problems.push('STORE3D.camera must be your camera');
  if (!S.controls || !S.controls.target || typeof S.controls.update !== 'function') problems.push('STORE3D.controls must be your OrbitControls');
  if (!S.renderer) problems.push('STORE3D.renderer is missing');
  const b = S.bounds, okB = b && [b.minX, b.maxX, b.minZ, b.maxZ].every(num) && b.maxX > b.minX && b.maxZ > b.minZ;
  if (!okB) problems.push('STORE3D.bounds must be {minX, maxX, minZ, maxZ} in metres with max > min');
  const e = S.entrance, p = e && e.position, d = e && e.direction;
  if (!Array.isArray(p) || p.length < 3 || !p.every(num)) problems.push('STORE3D.entrance.position must be [x, y, z] in metres');
  else if (okB && Math.hypot(Math.max(b.minX - p[0], 0, p[0] - b.maxX), Math.max(b.minZ - p[2], 0, p[2] - b.maxZ)) > 3) warnings.push('the entrance position is more than 3 m outside the bounds: check it');
  if (!Array.isArray(d) || d.length < 2 || !d.every(num) || Math.hypot(d[0], d[1]) < 0.5) problems.push('STORE3D.entrance.direction must be [dx, dz], a unit vector from the door into the store');
  for (const k of ['walls', 'fixtureLabels', 'zoneLabels', 'ceiling']) {
    const g = S.groups && S.groups[k];
    if (!g || !g.isObject3D) { problems.push(`STORE3D.groups.${k} is missing`); continue; }
    let n = 0; g.traverse(o => { if (o !== g) n++; });
    if (!n) (k === 'zoneLabels' ? warnings : problems).push(`STORE3D.groups.${k} is empty`);
    let inScene = false; g.traverseAncestors(a => { if (a === S.scene) inScene = true; });
    if (!inScene) problems.push(`STORE3D.groups.${k} is not added to the scene`);
  }
  return { problems, warnings };
};
const report = () => {
  let best = null;
  for (const s of scenes) { s.updateMatrixWorld(true); let meshes = 0, instanced = 0; const lights = [];
    s.traverse(o => { if (o.isMesh) { meshes++; if (o.isInstancedMesh) instanced += o.count; } if (o.isLight) lights.push(o.type); });
    const b = new REAL.Box3(); s.traverse(o => { if (o.isMesh && !o.userData.noBounds) b.expandByObject(o); });
    const r = { meshes, instanced, lights: lights.length, min: [b.min.x, b.min.y, b.min.z], max: [b.max.x, b.max.y, b.max.z] };
    if (!best || meshes > best.meshes) best = r; }
  console.log('@@' + JSON.stringify({ errors, scene: best, frames, contract: contract() }));
};
process.on('uncaughtException', e => { errors.push(String(e && e.stack || e).split('\n').slice(0, 4).join(' | ')); });
process.on('unhandledRejection', e => { errors.push('rejection: ' + String(e && e.stack || e).split('\n').slice(0, 4).join(' | ')); });
setTimeout(() => { report(); process.exit(0); }, 1500);
"""


def _module_of(html):
    found = re.findall(r"<script[^>]*type=[\"']module[\"'][^>]*>(.*?)</script>", html, re.S)
    return found[-1] if found else None


def check_html(html, extents):
    """-> (ok, message). Runs the page's module in Node with a stubbed browser and measures the scene."""
    if not html.strip():
        return False, "page.html is empty"
    if "importmap" not in html or "three@0.160.0" not in html:
        return False, "use the exact import map from the instructions (three r160 from cdn.jsdelivr.net)"
    module = _module_of(html)
    if module is None:
        return False, 'no <script type="module"> found'
    if not re.search(r"import\s+\*\s+as\s+THREE\s+from\s+['\"]three['\"]\s*;?", module):
        return False, "the module must contain: import * as THREE from 'three';"
    if re.search(r"<button\b|createElement\(\s*['\"]button|<select\b|<input\b", html, re.I):
        return False, ("the page draws its own buttons / inputs: remove them. The app adds the standard control panel (views and "
                       "on-off switches); follow the VIEWER CONTRACT.")
    notes = []
    if re.search(r"https?://(?!cdn\.jsdelivr\.net/npm/three@0\.160\.0)[^\s'\"`)]+\.(png|jpe?g|webp|gif|glb|gltf|hdr|woff2?)", module, re.I):
        notes.append("the page loads an external image / model / font: remove it; build textures with canvas")
    body = re.sub(r"import\s+\*\s+as\s+THREE\s+from\s+['\"]three['\"]\s*;?", "const THREE = __THREE;", module, count=1)
    body = body.replace("'three/addons/", "'three/examples/jsm/").replace('"three/addons/', '"three/examples/jsm/')
    body = re.sub(r"(import[^;]*?from\s*['\"])https://cdn\.jsdelivr\.net/npm/three@0\.160\.0/examples/jsm/", r"\1three/examples/jsm/", body)
    imports = "\n".join(re.findall(r"^\s*import\s[^;]*?from\s*['\"][^'\"]+['\"]\s*;?", body, re.M))
    rest = re.sub(r"^\s*import\s[^;]*?from\s*['\"][^'\"]+['\"]\s*;?", "", body, flags=re.M)
    if not (shutil.which("node") and (CHECK_DIR / "node_modules" / "three").exists()):
        return True, "saved (not run: node or three is not installed, so only the file was stored)"
    # imports are hoisted, so the stub must run first: it is its own module imported before the page's.
    with tempfile.TemporaryDirectory(dir=CHECK_DIR) as tmp:
        tmp = Path(tmp)
        (tmp / "stub.mjs").write_text(STUB + "\nexport { THREE };\n", encoding="utf-8")
        (tmp / "page.mjs").write_text("import { THREE as __THREE } from './stub.mjs';\n" + imports + "\n" + rest, encoding="utf-8")
        try:
            proc = subprocess.run(["node", str(tmp / "page.mjs")], capture_output=True, text=True, timeout=60, cwd=CHECK_DIR)
        except subprocess.TimeoutExpired:
            return False, "the page did not finish in 60 s (an infinite or very heavy loop at start-up?)"
    line = next((ln for ln in proc.stdout.splitlines() if ln.startswith("@@")), None)
    if line is None:
        msg = (proc.stderr.strip().splitlines() or ["the module did not run"])
        return False, "the page did not run: " + " | ".join(msg[-4:])[:700]
    res = json.loads(line[2:])
    if res["errors"]:
        return False, "runtime errors: " + " || ".join(res["errors"][:4])[:1200]
    scene = res["scene"]
    if not scene or scene["meshes"] == 0:
        return False, "the scene has no meshes (is everything added to the THREE.Scene?)"
    contract = res.get("contract") or {"problems": [], "warnings": []}
    if contract["problems"]:
        return False, "VIEWER CONTRACT not met: " + " | ".join(contract["problems"])[:1200]
    w, h, d = (scene["max"][i] - scene["min"][i] for i in range(3))
    msg = f"{scene['meshes']} meshes ({scene['instanced']} instances), {scene['lights']} lights, model {w:.1f} x {d:.1f} m, {h:.1f} m high"
    problems = list(notes) + list(contract["warnings"])
    if extents:
        pw, pd = (extents[2] - extents[0]) / 1000, (extents[3] - extents[1]) / 1000
        msg += f"; plan extents {pw:.1f} x {pd:.1f} m"
        if not 0.7 * pw <= w <= 1.6 * pw or not 0.7 * pd <= d <= 1.6 * pd:
            problems.append(f"the model ({w:.1f} x {d:.1f} m) does not match the plan ({pw:.1f} x {pd:.1f} m): check units (mm -> m), "
                            f"the x / -y mapping and that everything sits inside the store (a stray large shape?)")
    if not 2.0 <= h <= 8.0:
        problems.append(f"the model is {h:.1f} m high; a shop is about 3-4 m")
    if scene["meshes"] > 6000:
        return False, msg + "\nFIX: more than 6000 meshes: use InstancedMesh / shared geometry"
    if scene["lights"] == 0:
        problems.append("there are no lights")
    if problems:     # the extents are only a hint (a drawing may hold a far-off copy of the plan): you judge
        return True, "OK, but check: " + msg + "\nWARNING: " + "; ".join(problems) + ". Fix it if it is a real mistake; if the plan hint is wrong, leave it."
    return True, "OK: " + msg


# ------------------------------------------------------------------ the agent run

KIT_MAX_ITEM = 20_000          # characters per kit item
KIT_MAX_ITEMS = 40             # per brand


def kit_syntax_ok(js):
    """(ok, message): does `js` parse as module-level JavaScript? Uses `node --check`; skipped without Node."""
    if shutil.which("node") is None:
        return True, "skipped: node is not installed"
    with tempfile.NamedTemporaryFile("w", suffix=".mjs", dir=CHECK_DIR if CHECK_DIR.exists() else None, delete=False) as tmp:
        tmp.write(js)
    try:
        proc = subprocess.run(["node", "--check", tmp.name], capture_output=True, text=True, timeout=20)
    finally:
        Path(tmp.name).unlink(missing_ok=True)
    if proc.returncode:
        return False, "syntax error: " + (proc.stderr.strip().splitlines() or ["?"])[-1][:300]
    return True, "ok"


def validate_kit_item(brand_id, kind, name, js):
    """(ok, message) for save_kit_item: kind, size, shape, syntax and the per-brand cap."""
    if kind not in db.KIT_KINDS:
        return False, f"kind must be one of {', '.join(db.KIT_KINDS)}"
    if not re.search(r"\b(function\s*\*?\s*\w+\s*\(|class\s+\w+)", js):
        return False, "the code must contain at least one named declaration: function name(...) {...} or class Name {...}"
    if len(js) > KIT_MAX_ITEM:
        return False, f"too long ({len(js)} characters; the limit is {KIT_MAX_ITEM}): split it into smaller pieces"
    if re.search(r"\b(import|export)\s", js):
        return False, "no import / export: the piece is pasted into a page that already imports THREE"
    existing = {(k["kind"], k["name"]) for k in db.get_kit(brand_id)}
    if (kind, db.slug(name)) not in existing and len(existing) >= KIT_MAX_ITEMS:
        return False, f"the brand kit is full ({KIT_MAX_ITEMS} items): ask the user to delete some, or replace an existing item"
    return kit_syntax_ok(js)


def top_level_declarations(js):
    """[{name, kind, text}] for every function / class declared at the top level of `js` (not inside another block or an IIFE).
    A light scanner: it skips strings and comments and counts brackets; good enough for the pages Claude writes."""
    out, depth, i, n, pending = [], 0, 0, len(js), None
    decl = re.compile(r"(?:async\s+)?(?:function\s*\*?\s*(\w+)\s*\(|class\s+(\w+))")
    while i < n:
        c = js[i]
        if js.startswith("//", i):
            j = js.find("\n", i)
            i = n if j < 0 else j
        elif js.startswith("/*", i):
            j = js.find("*/", i + 2)
            i = n if j < 0 else j + 2
        elif c in "'\"`":
            j = i + 1
            while j < n and js[j] != c:
                j += 2 if js[j] == "\\" else 1
            i = j + 1
        else:
            if depth == 0 and pending is None and (c in "fac") and (i == 0 or not (js[i - 1].isalnum() or js[i - 1] in "_$.")):
                m = decl.match(js, i)
                if m:
                    pending = {"name": m.group(1) or m.group(2), "kind": "function" if m.group(1) else "class", "start": i}
            if c in "{([":
                depth += 1
            elif c in "})]":
                depth = max(0, depth - 1)
                if c == "}" and depth == 0 and pending:
                    pending["text"] = js[pending.pop("start"):i + 1]
                    out.append(pending)
                    pending = None
            i += 1
    return out


def page_script(html):
    """The inline JavaScript of a page (module scripts and plain scripts; not the import map or external files)."""
    return "\n".join(m.group(2) for m in re.finditer(r"<script\b([^>]*)>(.*?)</script>", html, re.S | re.I)
                     if "src=" not in m.group(1) and "importmap" not in m.group(1))


REUSABLE_NAME = re.compile(r"^(build|make|create)[A-Z_0-9]")


def required_pieces(html):
    """The page's declarations that belong in the brand kit: every top-level build* / make* / create* function, plus every helper
    or class they use (and those use), in page order."""
    decls = {d["name"]: d for d in top_level_declarations(page_script(html))}
    need = {n for n in decls if REUSABLE_NAME.match(n)}
    stack = list(need)
    while stack:
        body = decls[stack.pop()]["text"]
        for other in decls:
            if other not in need and re.search(r"(?<![\w$.])" + re.escape(other) + r"(?![\w$])", body):
                need.add(other)
                stack.append(other)
    return [decls[n] for n in decls if n in need]


def kit_defined_names(brand_id):
    """Every function / class name declared in the brand's saved kit items."""
    return {d["name"] for it in db.get_kit(brand_id) for d in top_level_declarations(it["js"])}


def kit_gap(brand_id, html):
    """Required pieces of the page that the brand kit does not declare yet."""
    have = kit_defined_names(brand_id)
    return [d for d in required_pieces(html) if d["name"] not in have]


def piece_kind(name):
    low = name.lower()
    if re.search(r"mat(s|erial)|palette", low):
        return "materials"
    if re.search(r"shopfront|storefront|facade|frontage", low):
        return "shopfront"
    if re.search(r"sign|logo|fascia|lightbox", low):
        return "signage"
    return "fixture" if name.startswith("build") else "helper"


def save_page_pieces(brand_id, html):
    """Save every missing required piece of the page into the kit, verbatim (one item each, with a note of what else it needs).
    Returns (saved names, [(name, why not)])."""
    gap = kit_gap(brand_id, html)
    names = [d["name"] for d in required_pieces(html)]
    saved, skipped = [], []
    for d in gap:
        uses = sorted(o for o in names if o != d["name"] and re.search(r"(?<![\w$.])" + re.escape(o) + r"(?![\w$])", d["text"]))
        header = ("// saved automatically from the page" + (f"; also needs: {', '.join(uses)} (they are separate kit items)" if uses else "") + "\n")
        js, kind = header + d["text"], piece_kind(d["name"])
        ok, msg = validate_kit_item(brand_id, kind, d["name"], js)
        if not ok:
            skipped.append((d["name"], msg))
            continue
        db.save_kit_item(brand_id, kind, d["name"], js, f"from the page: {d['name']}", "")
        saved.append(d["name"])
    return saved, skipped


KIT_GATE_TRIES = 2             # how often check_page withholds its OK for a missing kit; after that it only warns (no endless loop)


def write_kit_files(work, items):
    """Write the saved kit to work/kit/<kind>__<name>.js and return the listing for the prompt ('' when there is no kit)."""
    if not items:
        return ""
    folder = work / "kit"
    folder.mkdir(parents=True, exist_ok=True)
    lines = []
    for it in items:
        fname = f"{it['kind']}__{it['name']}.js"
        (folder / fname).write_text(it["js"], encoding="utf-8")
        tag = ", ".join(x for x in (f"role: {it['role']}" if it["role"] else "", f"DXF block: {it['block_key']}" if it["block_key"] else "") if x)
        lines.append(f"  kit/{fname} (v{it['version']}, {it['js'].count(chr(10)) + 1} lines{', ' + tag if tag else ''})")
    return "BRAND KIT (saved from earlier stores of this brand; Read the ones you need and reuse them):\n" + "\n".join(lines) + "\n"


def build_server(work, extents, state):
    from claude_agent_sdk import create_sdk_mcp_server, tool
    page = work / "page.html"

    @tool("check_page", "Run page.html headlessly in Node and return errors or measurements of the model. Call after every save.", {})
    async def check_page(args):
        if not page.exists():
            return agent._text("REJECTED: page.html does not exist yet; write it first.")
        html = page.read_text(encoding="utf-8", errors="replace")
        ok, msg = await asyncio.get_running_loop().run_in_executor(None, check_html, html, extents)
        state["checks"] += 1
        state["ok"] = ok
        if not ok:
            return agent._text("NOT OK: " + msg)
        gap = await asyncio.get_running_loop().run_in_executor(None, kit_gap, state["brand_id"], html)
        state["kit_missing"] = [d["name"] for d in gap]
        if gap:
            names = ", ".join(state["kit_missing"])
            if state["kit_blocked"] < KIT_GATE_TRIES:
                state["kit_blocked"] += 1
                return agent._text(f"KIT INCOMPLETE (the page itself passed the check, measurements: {msg}). These pieces of page.html are not in the "
                                   f"brand kit yet: {names}. Save them with save_kit_item (standalone, parametric) or call save_page_pieces to save them all "
                                   "as they are, then call check_page again.")
            msg += f"\nWARNING: these pieces are still not in the brand kit: {names}."
        return agent._text(msg)

    @tool("save_page_pieces", "Save every build*/make*/create* function of page.html (and the helpers and classes they use) that is not in the brand kit "
          "yet, as they are. Use it when you do not want to save each piece by hand.", {})
    async def save_page_pieces_tool(args):
        if not page.exists():
            return agent._text("REJECTED: page.html does not exist yet.")
        html = page.read_text(encoding="utf-8", errors="replace")
        saved, skipped = await asyncio.get_running_loop().run_in_executor(None, save_page_pieces, state["brand_id"], html)
        state["kit_saved"] += len(saved)
        text = f"saved {len(saved)} piece(s): {', '.join(saved) or 'none'}"
        if skipped:
            text += "\nnot saved: " + "; ".join(f"{n} ({why})" for n, why in skipped)
        return agent._text(text)

    @tool("save_kit_item", "Save a reusable standalone three.js piece to the brand kit (reused in the brand's next stores). kind: materials | "
          "signage | shopfront | fixture | helper. role: generic role such as 'wall bay'. block_key: the DXF block it was built for, or ''.",
          {"kind": str, "name": str, "role": str, "block_key": str, "js": str})
    async def save_kit_item(args):
        js = args["js"].strip()
        ok, msg = await asyncio.get_running_loop().run_in_executor(None, validate_kit_item, state["brand_id"], args["kind"], args["name"], js)
        if not ok:
            return agent._text("REJECTED: " + msg)
        row = db.save_kit_item(state["brand_id"], args["kind"], args["name"], js, args.get("role", ""), args.get("block_key", ""))
        state["kit_saved"] += 1
        return agent._text(f"saved {row['kind']}/{row['name']} v{row['version']}")

    @tool("save_brand_profile", "Save what you learned about the brand: JSON {tagline, palette:{accent,accent2}, sign:{fg,bg}, notes}; colours are "
          "#rrggbb. Merges into the saved profile.", {"profile_json": str})
    async def save_brand_profile(args):
        try:
            db.merge_profile(state["brand_id"], json.loads(args["profile_json"]))
        except ValueError as err:
            return agent._text(f"REJECTED: {err}")
        state["profile_saved"] = True
        return agent._text("saved")

    return create_sdk_mcp_server(SERVER, tools=[check_page, save_kit_item, save_page_pieces_tool, save_brand_profile])


async def _run(prompt, work, server, emit, cancel, n_new=0, n_old=0, use_web=False, model=None):
    from claude_agent_sdk import ClaudeAgentOptions, ResultMessage, query
    roots = [str(work), str(agent.ASSETS_DIR)]
    def rule(tool_name, root):
        return [f"{tool_name}({root}/**)", f"{tool_name}(/{root}/**)"]
    web = ["WebSearch", "WebFetch"] if use_web else []
    allowed = web + [f"mcp__{SERVER}__*"]
    for r in roots:
        allowed += rule("Read", r)
    allowed += rule("Write", str(work)) + rule("Edit", str(work))
    options = ClaudeAgentOptions(
        model=model or agent.MODEL, system_prompt=system_prompt(n_new, n_old, use_web), cwd=str(work), tools=web + ["Read", "Write", "Edit"],
        mcp_servers={SERVER: server}, allowed_tools=allowed, permission_mode="dontAsk", setting_sources=[],
        max_turns=MAX_TURNS, max_budget_usd=BUDGET_USD, max_buffer_size=agent.MAX_BUFFER_BYTES)
    usage = {"tokens_in": 0, "tokens_out": 0, "cost_usd": 0.0}
    gen = query(prompt=prompt, options=options)
    try:
        async for msg in gen:
            if cancel.is_set():
                break
            for kind, text in agent._events(msg):
                emit({"type": "progress", "kind": kind, "message": text})
            if isinstance(msg, ResultMessage):
                u = msg.usage or {}
                usage = {"tokens_in": int(u.get("input_tokens", 0) + u.get("cache_read_input_tokens", 0) + u.get("cache_creation_input_tokens", 0)),
                         "tokens_out": int(u.get("output_tokens", 0)), "cost_usd": float(msg.total_cost_usd or 0)}
                if msg.is_error:
                    emit({"type": "progress", "kind": "error", "message": f"agent stopped: {msg.subtype} {msg.result or ''}"[:300]})
    finally:
        await gen.aclose()
    return usage


def generate(brand_id, dxf_bytes, filename="", web=False, restudy=False, preview=None):
    """Events for one 'Full quality' run: progress..., then result {url, summary} or error.

    Photos: only photos not studied yet (or all, with `restudy`) are copied into refs/ for Claude to Read; what it learns goes into
    the brand profile, and the photos are then marked studied, so later runs do not read them again.
    Web: text-only search is used when `web` is set or the brand has nothing saved yet (no profile, no kit); never images."""
    job_id = agent.new_job(dxf_bytes)
    db.create_job(job_id, brand_id, "generate", filename)

    def work_fn(emit, cancel):
        emit = agent.recorder(job_id, emit)
        brand = db.get_brand(brand_id)
        try:
            emit({"type": "progress", "message": "Full quality: reading the whole drawing"})
            doc = load_doc(dxf_bytes)
            plan = dump_plan(doc)
            work = agent.JOBS_DIR / job_id / "work"
            work.mkdir(parents=True, exist_ok=True)
            (work / "plan.json").write_text(json.dumps(plan, separators=(",", ":")), encoding="utf-8")
            (work / "store.dxf").write_bytes(dxf_bytes)
            preview_file = None
            if preview:                         # (name, bytes): a picture of the same drawing; a small copy goes into work/
                import tempfile
                ext = os.path.splitext(preview[0])[1].lower() or ".png"
                with tempfile.TemporaryDirectory() as td:
                    raw = Path(td) / f"raw{ext}"
                    raw.write_bytes(preview[1])
                    preview_file = images.shrink(raw, work / f"plan_preview{ext}")
                emit({"type": "progress", "message": "Plan preview: included (" + preview_file.name + ")"})
            if restudy:
                images.clear_studied(brand_id)
            all_photos = images.list_images(brand_id)
            refs = []
            for src in images.prepared(brand_id, only_new=True):          # small copies: a full-size photo can overflow the agent's messages
                (work / "refs").mkdir(exist_ok=True)
                shutil.copyfile(src, work / "refs" / src.name)
                refs.append(work / "refs" / src.name)
            n_old = len(all_photos) - len(refs)
            kit = db.get_kit(brand_id)
            profile = brand["profile"]
            use_web = bool(web or not (profile or kit))
            model = pick_model(bool(kit))
            emit({"type": "progress", "message": f"Model: {model} ({'brand kit exists: ' + str(len(kit)) + ' piece(s)' if kit else 'first run, no brand kit yet'})"})
            emit({"type": "progress", "message": f"Photos: {len(refs)} new to study, {n_old} already studied (summarised in the brand profile). "
                                                 f"Web text search: {'on' if use_web else 'off (the brand already has a profile or kit)'}"})
            extents = plan_extents(plan)
            emit({"type": "progress", "message": f"plan.json: {len(plan['layers'])} layers, {len(plan['blocks'])} blocks, "
                                                 f"{os.path.getsize(work / 'plan.json') // 1024} KB"})
            inventory = build_inventory(doc)
            kit_text = write_kit_files(work, kit)
            raw = plan.get("raw_extents")
            size_text = (f"Store outline size (read from the drawing): about {extents[2]:.0f} x {extents[3]:.0f} mm. " if extents else "") + (
                f"Everything in the file together spans {raw[2] - raw[0]} x {raw[3] - raw[1]} mm (x {raw[0]}..{raw[2]}, y {raw[1]}..{raw[3]}); "
                f"that includes title blocks and sheet borders, so the store is the smaller part." if raw else "")
            if kit:
                emit({"type": "progress", "message": f"Reusing the brand kit: {len(kit)} saved piece(s)"})
            prompt = (f"Brand: {brand['name']}.\n" + kit_text
                      + (f"Saved brand notes (may help, verify them): {json.dumps(profile)}\n" if profile else "")
                      + f"Files in your working folder: plan.json (full geometry, mm), store.dxf (raw)"
                      + (", refs/ (" + ", ".join(p.name for p in refs) + ")" if refs else "") + ". Write the page to page.html.\n"
                      + (f"{preview_file.name} is a picture of this same drawing: Read it first and use it for which way each fixture faces, door swings, "
                         "what each block is, room names and areas, and to check your finished model against. plan.json is the truth for every position "
                         "and size; if the picture and plan.json disagree, trust plan.json.\n" if preview_file else "")
                      + f"{size_text}\n\nINVENTORY:\n" + json.dumps(inventory, separators=(",", ":")))
            state = {"brand_id": brand_id, "checks": 0, "ok": False, "kit_saved": 0, "kit_blocked": 0, "kit_missing": [], "profile_saved": False}
            usage = asyncio.run(_run(prompt, work, build_server(work, extents, state), emit, cancel, len(refs), n_old, use_web, model))
            if refs and state["profile_saved"] and not cancel.is_set():          # only then is their look safely in the profile
                images.mark_studied(brand_id, [p.name for p in refs])
                emit({"type": "progress", "message": f"{len(refs)} photo(s) studied and saved in the brand profile; later runs will not read them again"})
            elif refs and not cancel.is_set():
                emit({"type": "progress", "kind": "error", "message": "⚠ The agent did not save notes about the new photos, so they stay 'new' and will be read again next run"})
            if cancel.is_set():
                db.update_job(job_id, status="cancelled")
                return
            page = work / "page.html"
            if not page.exists():
                raise RuntimeError("the agent finished without writing page.html")
            kit_auto = 0
            if state["ok"]:                      # whatever the agent left out of the kit is saved from the page itself (no extra tokens)
                saved, skipped = save_page_pieces(brand_id, page.read_text(encoding="utf-8", errors="replace"))
                kit_auto = len(saved)
                if saved:
                    emit({"type": "progress", "message": f"Saved {len(saved)} missing piece(s) from the page into the brand kit: {', '.join(saved)}"})
                if skipped:
                    emit({"type": "progress", "kind": "error", "message": "⚠ Not saved to the kit: " + "; ".join(f"{n} ({why})" for n, why in skipped)})
            out = agent.result_path(job_id)
            shutil.copyfile(page, out)
            warning = None if state["ok"] else ("The last version of the page did not pass the automatic check "
                                                 if state["checks"] else "The page was never checked; ") + "(see the run log). It may have mistakes."
            if warning:
                emit({"type": "progress", "kind": "error", "message": "⚠ " + warning})
            summary = {"warning": warning, "full": True, "model": model, "photos_new": len(refs), "web": use_web, "checks": state["checks"], "passed": state["ok"], "kit_saved": state["kit_saved"] + kit_auto, "kit_auto": kit_auto, "kit_reused": len(kit), **usage, "notes": []}
            db.update_job(job_id, status="done", reused=0, generated=0, tokens_in=usage["tokens_in"], tokens_out=usage["tokens_out"],
                          cost_usd=usage["cost_usd"], message=json.dumps(summary), finished_at=time.time())
            emit({"type": "result", "url": f"/api/agent/{job_id}/store3d.html", "job_id": job_id, "summary": summary})
        except Exception as err:
            db.update_job(job_id, status="error", message=f"{type(err).__name__}: {err}")
            db.add_event(job_id, "error", f"{type(err).__name__}: {err}")
            raise

    return agent._stream(work_fn, job_id)
