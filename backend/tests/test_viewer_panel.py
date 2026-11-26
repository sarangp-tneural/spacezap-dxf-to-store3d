"""The standard viewer panel: its maths (run in Node), the page contract check, and serve-time injection. No browser, no agent."""
import json
import math
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from store3d import agent, db, full, images, viewer_panel  # noqa: E402
from store3d.api import create_router  # noqa: E402

PANEL = Path(__file__).resolve().parents[1] / "store3d" / "template" / "viewer_panel.js"
needs_node = pytest.mark.skipif(not (shutil.which("node") and (full.CHECK_DIR / "node_modules" / "three").exists()),
                                reason="node or three is not installed")

BOUNDS = {"minX": -6, "maxX": 6, "minZ": -4, "maxZ": 4}
ENTRANCE = {"position": [0, 0, 4], "direction": [0, -1]}          # door on the +z side, looking into the store (-z)


def logic(expr):
    """Evaluate a JS expression against the panel's pure maths (loaded in Node without a document) and return it as JSON."""
    code = ("globalThis.window = undefined; delete globalThis.window; const fs = require('fs'); new Function(fs.readFileSync(process.argv[1], 'utf8'))();"
            f"const L = globalThis.__s3dLogic; console.log(JSON.stringify({expr}));")
    out = subprocess.run(["node", "-e", code, str(PANEL)], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


# ------------------------------------------------------------------ the panel's maths

@needs_node
def test_plan_pose_sees_the_whole_store_from_above():
    pose = logic(f"L.planPose({json.dumps(BOUNDS)}, 50, 1.6)")
    x, y, z = pose["position"]
    assert pose["target"] == [0, 0, 0] and abs(x) < 1e-9 and abs(z) < 0.01
    tv = math.tan(math.radians(50) / 2)
    assert y * tv >= 4 and y * tv * 1.6 >= 6                      # both half-sizes fit in the view


@needs_node
def test_overview_camera_is_on_the_entrance_side_and_above():
    pose = logic(f"L.overviewPose({json.dumps(BOUNDS)}, {json.dumps(ENTRANCE)}, 50, 1.6)")
    assert pose["position"][2] > 4 and pose["position"][1] > 3 and pose["target"][1] == 0.6    # entrance is at +z, so is the camera


@needs_node
def test_entrance_pose_stands_at_the_door_looking_in():
    pose = logic(f"L.entrancePose({json.dumps(ENTRANCE)})")
    assert pose["position"] == [0, 1.6, 3.5]                       # half a metre inside the door, at eye height
    assert pose["target"][2] < pose["position"][2]                 # looks towards -z, into the store


@needs_node
def test_walk_moves_along_the_view_direction_and_stays_inside():
    yaw = logic("L.yawFromDirection(0, -1)")
    assert abs(yaw) < 1e-9                                         # looking along -z
    keys = json.dumps({"f": True})
    x, z = logic(f"L.walkStep(0, 0, {yaw}, {keys}, 1, {json.dumps(BOUNDS)})")
    assert abs(x) < 1e-9 and z == pytest.approx(-1.3)              # one second forward = 1.3 m towards -z
    x, z = logic(f"L.walkStep(0, 0, {yaw}, {json.dumps({'f': True, 'fast': True})}, 1, {json.dumps(BOUNDS)})")
    assert z == pytest.approx(-2.6)
    x, z = logic(f"L.walkStep(0, 0, {yaw}, {json.dumps({'r': True})}, 1, {json.dumps(BOUNDS)})")
    assert x == pytest.approx(1.3) and abs(z) < 1e-9               # strafing right = +x
    x, z = logic(f"L.walkStep(5.9, -3.9, {yaw}, {keys}, 10, {json.dumps(BOUNDS)})")
    assert z >= -4 + 0.35 - 1e-9                                   # clamped at the wall, never outside the bounds
    assert logic("L.walkStep(1, 2, 0, {}, 1, " + json.dumps(BOUNDS) + ")") == [1, 2]


@needs_node
def test_text_colour_is_readable_on_the_accent():
    assert logic("L.onColour('#c9a24a')") == "#1b1410" and logic("L.onColour('#5a0f1e')") == "#ffffff"


# ------------------------------------------------------------------ the page contract (check_page)

IMPORTMAP = ('<script type="importmap">{"imports":{"three":"https://cdn.jsdelivr.net/npm/three@0.160.0/build/three.module.js",'
             '"three/addons/":"https://cdn.jsdelivr.net/npm/three@0.160.0/examples/jsm/"}}</script>')
SCRIPT = """
import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { CSS2DObject } from 'three/addons/renderers/CSS2DRenderer.js';
const r = new THREE.WebGLRenderer(); document.body.appendChild(r.domElement);
const s = new THREE.Scene(); const c = new THREE.PerspectiveCamera(50, 1, 0.1, 100); const o = new OrbitControls(c, r.domElement);
s.add(new THREE.AmbientLight(0xffffff, 1));
const walls = new THREE.Group(), fl = new THREE.Group(), zl = new THREE.Group(), ceil = new THREE.Group();
walls.add(new THREE.Mesh(new THREE.BoxGeometry(12, 3, 8), new THREE.MeshStandardMaterial()));
fl.add(new CSS2DObject(document.createElement('div'))); zl.add(new CSS2DObject(document.createElement('div')));
ceil.add(new THREE.Mesh(new THREE.PlaneGeometry(12, 8), new THREE.MeshBasicMaterial()));
s.add(walls, fl, zl, ceil);
window.STORE3D = { scene: s, camera: c, controls: o, renderer: r, bounds: { minX: -6, maxX: 6, minZ: -4, maxZ: 4 },
  entrance: { position: [0, 0, 4], direction: [0, -1] }, groups: { walls, fixtureLabels: fl, zoneLabels: zl, ceiling: ceil } };
(function a() { requestAnimationFrame(a); r.render(s, c); })();
"""
EXTENTS = [0, 0, 12000, 8000]


def page(script=SCRIPT, extra=""):
    return f"<html><head>{IMPORTMAP}</head><body>{extra}<script type=\"module\">{script}</script></body></html>"


@needs_node
def test_page_with_the_contract_passes():
    ok, msg = full.check_html(page(), EXTENTS)
    assert ok and msg.startswith("OK"), msg


@needs_node
@pytest.mark.parametrize("change,needle", [
    (lambda s: s.replace("window.STORE3D = {", "window.OTHER = {"), "window.STORE3D is not set"),
    (lambda s: s.replace("ceil.add(new THREE.Mesh(new THREE.PlaneGeometry(12, 8), new THREE.MeshBasicMaterial()));", ""), "groups.ceiling is empty"),
    (lambda s: s.replace("s.add(walls, fl, zl, ceil);", "s.add(walls, fl, zl);"), "groups.ceiling is not added to the scene"),
    (lambda s: s.replace("direction: [0, -1]", "direction: [0, 0]"), "entrance.direction"),
    (lambda s: s.replace("maxX: 6", "maxX: -9"), "STORE3D.bounds"),
    (lambda s: s.replace("fixtureLabels: fl, ", ""), "groups.fixtureLabels is missing"),
])
def test_contract_problems_are_reported(change, needle):
    ok, msg = full.check_html(page(change(SCRIPT)), EXTENTS)
    assert not ok and "VIEWER CONTRACT" in msg and needle in msg, msg


@needs_node
def test_empty_zone_labels_only_warn():
    ok, msg = full.check_html(page(SCRIPT.replace("zl.add(new CSS2DObject(document.createElement('div')));", "")), EXTENTS)
    assert ok and "zoneLabels is empty" in msg


def test_pages_must_not_draw_their_own_buttons():
    ok, msg = full.check_html(page(extra="<button>Top-down</button>"), EXTENTS)
    assert not ok and "buttons" in msg


def test_prompt_carries_the_contract():
    sp = full.system_prompt()
    assert "window.STORE3D" in sp and "Do NOT create any buttons" in sp and "{CONTRACT}" not in sp


# ------------------------------------------------------------------ serve-time injection

def test_theme_from_profile():
    t = viewer_panel.theme_from_profile({"sign": {"bg": "#6a1626", "fg": "#d8b45a"}, "palette": {"accent": "#7a1f2b", "accent2": "#c9a24a"}})
    assert t == {"bg": "#6a1626", "fg": "#d8b45a", "accent": "#c9a24a"}
    assert viewer_panel.theme_from_profile({"sign": {"bg": "javascript:1"}}) == viewer_panel.DEFAULT_THEME      # never trust a colour string
    assert viewer_panel.theme_from_profile(None) == viewer_panel.DEFAULT_THEME


def test_inject_only_pages_with_the_contract():
    with_contract = "<html><body><script>window.STORE3D = {};</script></body></html>"
    out = viewer_panel.inject(with_contract, {"sign": {"bg": "#6a1626"}})
    assert viewer_panel.MARKER in out and '"bg": "#6a1626"' in out and out.rstrip().endswith("</html>")
    assert out.index(viewer_panel.MARKER) < out.rindex("</body>")
    assert viewer_panel.inject(out, None) == out                                    # never twice
    plain = "<html><body><script>var x = 1;</script></body></html>"
    assert viewer_panel.inject(plain, None) == plain                                # older / library-mode pages stay as they are


def test_open_a_plan_adds_the_panel_but_the_saved_file_is_untouched(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "t.db")
    monkeypatch.setattr(images, "ASSETS_DIR", tmp_path / "assets")
    monkeypatch.setattr(agent, "JOBS_DIR", tmp_path / "jobs")
    brand = db.create_brand("Zed")["id"]
    db.merge_profile(brand, {"sign": {"bg": "#112233", "fg": "#ffeedd"}})
    job = "abcdef012345"
    db.create_job(job, brand, "generate", "x.dxf")
    out = tmp_path / "jobs" / job / "output"
    out.mkdir(parents=True)
    saved = "<html><body><script>window.STORE3D = {};</script></body></html>"
    (out / "store3d.html").write_text(saved)
    app = FastAPI()
    app.include_router(create_router())
    r = TestClient(app).get(f"/api/agent/{job}/store3d.html")
    assert r.status_code == 200 and viewer_panel.MARKER in r.text and "#112233" in r.text and r.headers["cache-control"] == "no-store"
    assert (out / "store3d.html").read_text() == saved
    (out / "store3d.html").write_text("<html><body>old page</body></html>")
    assert TestClient(app).get(f"/api/agent/{job}/store3d.html").text == "<html><body>old page</body></html>"
