"""Check a fixture builder before it is saved: run it in Node (real three.js, stubbed canvas) on a real placement
and compare the geometry it made with the DXF footprint. Numbers only: no screenshots, no model tokens.

Needs `node` and backend/node_check/node_modules (npm install there). If either is missing the check is skipped
(syntax is still not verified), so the library keeps working on a machine without Node.
"""
import json
import shutil
import subprocess
import tempfile
from pathlib import Path

from .assemble import read

CHECK_DIR = Path(__file__).resolve().parents[1] / "node_check"
STUB = """
import * as THREE from 'three';
import { CSS2DObject } from 'three/examples/jsm/renderers/CSS2DRenderer.js';
const ctx2d = new Proxy({}, { get: () => (...a) => ctx2d, set: () => true });
globalThis.document = { createElement: tag => tag === 'canvas' ? { width: 1, height: 1, getContext: () => ctx2d } : { className: '', textContent: '', style: {}, setAttribute() {}, addEventListener() {} } };
"""
RUN = """
let out;
try {
  const build = (%(js)s);
  const f = %(f)s;
  build(f);
  root.updateMatrixWorld(true);
  let meshes = 0; root.traverse(o => { if (o.isMesh) meshes++; });
  const b = new THREE.Box3().setFromObject(root);
  out = { ok: true, meshes, min: [b.min.x, b.min.y, b.min.z], max: [b.max.x, b.max.y, b.max.z], props: Object.values(props).reduce((n, l) => n + l.length, 0) };
} catch (e) { out = { ok: false, error: String(e && e.stack || e).split('\\n').slice(0, 3).join(' | ') }; }
console.log('@@' + JSON.stringify(out));
"""


def available():
    return shutil.which("node") is not None and (CHECK_DIR / "node_modules" / "three").exists()


def check_fixture(js, sample, helpers=""):
    """sample: a DATA fixture dict {block, layer, bb, face, ...}. Returns (ok, message). The message says what to fix."""
    if not js.lstrip().startswith("function"):
        return False, "the code must be one function expression: function build(f) { ... }"
    if not available():
        return True, "skipped: node or three is not installed, so the builder was not run"
    data = {"sections": {sample["layer"]: {"name": "x", "color": "#f3c4cc"}}, "brand": {"name": "x"}}
    source = (STUB + f"const DATA = {json.dumps(data)};\n" + read("core.js") + "\n" + helpers + "\n"
              + RUN % {"js": js.strip().rstrip(";"), "f": json.dumps({**sample, "label": "x"})})
    with tempfile.NamedTemporaryFile("w", suffix=".mjs", dir=CHECK_DIR, delete=False) as tmp:
        tmp.write(source)
    try:
        proc = subprocess.run(["node", tmp.name], capture_output=True, text=True, timeout=30, cwd=CHECK_DIR)
    except subprocess.TimeoutExpired:
        return False, "the builder took more than 30 s (infinite loop?)"
    finally:
        Path(tmp.name).unlink(missing_ok=True)
    line = next((ln for ln in proc.stdout.splitlines() if ln.startswith("@@")), None)
    if line is None:
        return False, "the code did not run: " + (proc.stderr.strip().splitlines() or ["syntax error"])[-1][:300]
    res = json.loads(line[2:])
    if not res["ok"]:
        return False, "the builder threw: " + res["error"]
    if res["meshes"] == 0:
        return False, "the builder made no meshes"
    x0, y0, x1, y1 = sample["bb"]
    fw, fd = (x1 - x0) / 1000, (y1 - y0) / 1000
    w, h, d = (res["max"][0] - res["min"][0]), res["max"][1], (res["max"][2] - res["min"][2])
    cx, cz = (res["max"][0] + res["min"][0]) / 2, (res["max"][2] + res["min"][2]) / 2
    ex, ez = (x0 + x1) / 2000, -(y0 + y1) / 2000
    problems = []
    for name, got, want in (("width (plan x)", w, fw), ("depth (plan y)", d, fd)):
        if not 0.55 * want <= got <= 1.25 * want:
            problems.append(f"{name} is {got:.2f} m but the DXF footprint is {want:.2f} m (build inside the footprint L x D from frame(f))")
    if abs(cx - ex) > 0.2 * max(fw, 0.3) + 0.05 or abs(cz - ez) > 0.2 * max(fd, 0.3) + 0.05:
        problems.append("the geometry is off-centre: add everything to the group g returned by frame(f)")
    if not 0.2 <= h <= 4.0:
        problems.append(f"height is {h:.2f} m; a fixture should be between 0.2 and 4 m")
    if problems:
        return False, "; ".join(problems)
    return True, f"ok: {res['meshes']} meshes, {w:.2f} x {d:.2f} x {h:.2f} m, {res['props']} props"


def syntax_ok(js):
    """(ok, message): does `js` parse as a JavaScript expression? Uses `node --check`; skipped without Node."""
    if shutil.which("node") is None:
        return True, "skipped: node is not installed"
    with tempfile.NamedTemporaryFile("w", suffix=".mjs", dir=CHECK_DIR if CHECK_DIR.exists() else None, delete=False) as tmp:
        tmp.write(f"const __x = ({js.strip().rstrip(';')});\n")
    try:
        proc = subprocess.run(["node", "--check", tmp.name], capture_output=True, text=True, timeout=20)
    finally:
        Path(tmp.name).unlink(missing_ok=True)
    if proc.returncode:
        return False, "syntax error: " + (proc.stderr.strip().splitlines() or ["?"])[-1][:300]
    return True, "ok"
