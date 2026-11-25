"""Proof of concept: DXF -> scene.json (steps 1-5, no web server).

  python tools/poc.py test_cases/vijay2_run-1.dxf                 # calls Claude (costs tokens)
  python tools/poc.py FILE.dxf --design backend/tests/data/design_vijay2_run-1.json   # reuse a saved design, free
  python tools/poc.py FILE.dxf --no-ai                            # labelled boxes only, free
  python tools/poc.py FILE.dxf                                    # uses and fills the design cache (backend/data)
  python tools/poc.py FILE.dxf --no-cache                         # ignore the cache completely
  python tools/poc.py FILE.dxf --regenerate                       # ask Claude again (locked designs are kept)
Writes scenes/<name>.scene.json

To look at it:  python -m http.server 8765   (from the repo root), then open
  http://localhost:8765/frontend/viewer.html?scene=/scenes/<name>.scene.json   (add &view=top for the plan)
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from store3d.ai import load_settings  # noqa: E402
from store3d.cache import DesignCache  # noqa: E402
from store3d.pipeline import dxf_to_scene  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("dxf")
    ap.add_argument("--design", help="saved Claude design JSON (v3 shape) to use instead of calling Claude")
    ap.add_argument("--no-ai", action="store_true")
    ap.add_argument("--brand", help="brand hint")
    ap.add_argument("--no-cache", action="store_true", help="do not read or write the design cache")
    ap.add_argument("--regenerate", action="store_true", help="ignore cached designs and ask Claude again")
    ap.add_argument("-o", "--out")
    a = ap.parse_args()

    design = {} if a.no_ai else (json.loads(Path(a.design).read_text()) if a.design else None)
    settings = load_settings()
    cache = None if (a.no_cache or a.no_ai or a.design) else DesignCache(settings["cache_dir"])
    scene, info = dxf_to_scene(a.dxf, brand_hint=a.brand, design=design, settings=settings, cache=cache, regenerate=a.regenerate)

    out = Path(a.out) if a.out else ROOT / "scenes" / (Path(a.dxf).stem + ".scene.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(scene, indent=1))
    print(f"wrote {out}  ({out.stat().st_size // 1024} KB)")
    print(f"{scene['brand']['name']} ({scene['brand']['confidence']:.2f}) | {scene['store_type']} | size {scene['size']}")
    print(f"walls {len(scene['walls'])}, glass {len(scene['glass'])}, doors {len(scene['doors'])}, "
          f"items {len(scene['items'])}, designs {len(scene['fixture_designs'])}, zones {list(scene['zones'])}")
    if info:
        print(f"Claude: {info['calls']} calls, {info['input_tokens']} in / {info['output_tokens']} out tokens, {info['seconds']} s; "
              f"{len(info['cached_blocks'])} fixture designs from the cache, {len(info['missing_blocks'])} missing")
    for w in scene["warnings"]:
        print("warning:", w)


if __name__ == "__main__":
    main()
