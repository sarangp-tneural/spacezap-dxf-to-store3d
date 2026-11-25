"""Look after the design cache by hand.

  python tools/cache_tool.py list [BRAND]            what is cached (L = locked)
  python tools/cache_tool.py lock BRAND BLOCK        keep this design: Claude can never overwrite it
  python tools/cache_tool.py unlock BRAND BLOCK
  python tools/cache_tool.py delete BRAND BLOCK      forget a design (not allowed while locked)
  python tools/cache_tool.py lock-brand BRAND        freeze the brand theme file the same way
Add --dir PATH to use another cache folder.
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from store3d.ai import load_settings  # noqa: E402
from store3d.cache import DesignCache, slug, write_json  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=["list", "lock", "unlock", "delete", "lock-brand", "unlock-brand"])
    ap.add_argument("brand", nargs="?")
    ap.add_argument("block", nargs="?")
    ap.add_argument("--dir")
    a = ap.parse_args()
    cache = DesignCache(a.dir or load_settings()["cache_dir"])

    if a.command == "list":
        for brand, entries in cache.list_fixtures(a.brand).items():
            record = cache.get_brand(brand) or {}
            print(f"{brand}: {len(entries)} fixtures; theme {'locked' if record.get('locked') else 'open'}; "
                  f"sub-brands {', '.join(record.get('sub_brands', []))}")
            for block, e in sorted(entries.items()):
                print(f"  {'L' if e['locked'] else ' '} {block:24} {e['design']['display_name']:34} {e['size']} {e['date']}")
    elif a.command in ("lock", "unlock"):
        ok = cache.set_locked(a.brand, a.block, a.command == "lock")
        print("done" if ok else "not found")
    elif a.command == "delete":
        print("deleted" if cache.delete_fixture(a.brand, a.block) else "not found, or locked")
    else:
        path = cache.themes_dir / f"{slug(a.brand)}.json"
        record = cache.get_brand(a.brand)
        if not record:
            print("no such brand")
            return
        record["locked"] = a.command == "lock-brand"
        write_json(path, record)
        print("done")


if __name__ == "__main__":
    main()
