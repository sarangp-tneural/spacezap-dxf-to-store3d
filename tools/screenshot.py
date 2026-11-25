"""Render a scene.json to PNGs with the 3D viewer.

  python tools/screenshot.py scenes/vijay2_run-1.scene.json            # iso, top, front, walk -> shots/
  python tools/screenshot.py SCENE.json --views iso top --out DIR
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from store3d.config import Config  # noqa: E402
from store3d.screenshot import DEFAULT_VIEWS, take_screenshots  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("scene")
    ap.add_argument("--views", nargs="+", default=list(DEFAULT_VIEWS))
    ap.add_argument("--out", default=str(ROOT / "shots"))
    a = ap.parse_args()
    scene = json.loads(Path(a.scene).read_text())
    shots = take_screenshots(scene, Config.from_env().frontend_dir, {v: DEFAULT_VIEWS.get(v, "full") for v in a.views})
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    stem = Path(a.scene).name.replace(".scene.json", "")
    for view, png in shots.items():
        (out / f"{stem}_{view}.png").write_bytes(png)
        print("wrote", out / f"{stem}_{view}.png")


if __name__ == "__main__":
    main()
