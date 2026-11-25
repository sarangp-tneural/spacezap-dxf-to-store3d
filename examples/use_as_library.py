"""Turn a DXF into a scene.json from your own Python code.

    pip install ./backend
    python examples/use_as_library.py plan.dxf            # writes plan.scene.json next to it

Settings come from a .env file or environment variables (ANTHROPIC_API_KEY, CLAUDE_MODEL, ...), or build a Config yourself.
"""
import json
import sys
from pathlib import Path

from store3d import Config, DesignCache, dxf_to_scene

dxf = Path(sys.argv[1])
config = Config.from_env()                      # or: Config(api_key="sk-ant-...", model="...", cache_dir="my_cache")
cache = DesignCache(config.cache_dir)           # reuse designs between plans of the same brand (saves Claude calls)

scene, info = dxf_to_scene(dxf, config=config, cache=cache, brand_hint=None)

out = dxf.with_suffix(".scene.json")
out.write_text(json.dumps(scene, indent=1))
print(f"{scene['brand']['name']} ({scene['brand']['confidence']:.0%}), {len(scene['items'])} fixtures -> {out}")
print(f"Claude calls: {info.get('calls', 0)}, designs from the cache: {len(info.get('cached_blocks', []))}")
for warning in scene["warnings"]:
    print("warning:", warning)
