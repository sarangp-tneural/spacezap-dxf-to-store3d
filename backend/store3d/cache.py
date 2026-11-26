"""Phase 2: the design cache (plain JSON files, easy to read and edit by hand).

  <root>/fixture_designs.json     {brand_id: {block_name: entry}}      entry = a validated fixture design + metadata
  <root>/brand_themes/<brand>.json  one file per brand: theme, sub-brands, learned layer roles and zones

Why: Claude's designs vary from run to run, and a design call costs money. A fixture designed once is reused
for every later plan of the same brand that has a block with the same name (and a similar footprint).

Rules
  * Only real designs are cached, never labelled-box fallbacks.
  * An entry with "locked": true is never overwritten or dropped, and is used whatever the footprint. Lock
    a design you approved by editing the file or with tools/cache_tool.py.
  * Nothing is cached for brand-less plans: a brand id is needed (it names the file / the top-level key).
"""
import json
import os
import re
import time
from pathlib import Path

SIZE_TOLERANCE = 0.15          # a cached design is reused if both footprint sides are within 15%
MIN_COVERAGE = 0.6             # share of a plan's fixture blocks that must be cached to recognise a brand


def slug(text):
    """Brand id -> safe file / key name."""
    return re.sub(r"[^a-z0-9]+", "_", str(text).lower()).strip("_") or "unknown"


def write_json(path, data):
    """Write atomically so a crash never leaves a half-written cache file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=1, sort_keys=True), encoding="utf-8")
    os.replace(tmp, path)


def read_json(path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


def similar(size_a, size_b):
    return all(abs(a - b) <= SIZE_TOLERANCE * max(a, b, 1) for a, b in zip(size_a, size_b))


class DesignCache:
    def __init__(self, root):
        self.root = Path(root)
        self.fixtures_path = self.root / "fixture_designs.json"
        self.themes_dir = self.root / "brand_themes"

    # ------------------------------------------------------------------ fixtures

    def _fixtures(self):
        return read_json(self.fixtures_path, {})

    def get_fixture(self, brand, block, size=None):
        """The cached fixture design for (brand, block), or None. A size mismatch is a miss unless locked."""
        entry = self._fixtures().get(slug(brand), {}).get(block)
        if not entry:
            return None
        if entry.get("locked") or size is None or similar(entry["size"], size):
            return entry["design"]
        return None

    def is_locked(self, brand, block):
        return bool(self._fixtures().get(slug(brand), {}).get(block, {}).get("locked"))

    def put_fixture(self, brand, block, design, size, model="", force=False):
        """Save a design. Returns False (and saves nothing) if it is a fallback, or if a locked entry is there."""
        if design.get("fallback"):
            return False
        data = self._fixtures()
        entries = data.setdefault(slug(brand), {})
        old = entries.get(block)
        if old and old.get("locked"):
            return False
        if old and not force:                  # first design wins: keeps looks consistent between stores
            return False
        entries[block] = {"design": design, "size": list(size), "source": "claude", "model": model,
                          "date": time.strftime("%Y-%m-%d"), "locked": False}
        write_json(self.fixtures_path, data)
        return True

    def set_missing_role(self, brand, block, role):
        """Add a role to a cached design that has none. Allowed on locked designs too: it only adds information."""
        data = self._fixtures()
        entry = data.get(slug(brand), {}).get(block)
        if not entry or entry["design"].get("role"):
            return False
        entry["design"]["role"] = role
        write_json(self.fixtures_path, data)
        return True

    def set_locked(self, brand, block, locked=True):
        data = self._fixtures()
        entry = data.get(slug(brand), {}).get(block)
        if not entry:
            return False
        entry["locked"] = locked
        write_json(self.fixtures_path, data)
        return True

    def delete_fixture(self, brand, block):
        data = self._fixtures()
        entry = data.get(slug(brand), {}).get(block)
        if not entry or entry.get("locked"):
            return False
        del data[slug(brand)][block]
        write_json(self.fixtures_path, data)
        return True

    def list_fixtures(self, brand=None):
        data = self._fixtures()
        return {b: v for b, v in data.items() if brand is None or b == slug(brand)}

    # ------------------------------------------------------------------ interpretations

    def get_interpretation(self, fingerprint):
        """How Claude read a drawing with these layer and block names (see interpret.py), or None."""
        return read_json(self.root / "interpretations" / f"{slug(fingerprint)}.json", None)

    def put_interpretation(self, fingerprint, interp):
        if interp.get("source") == "claude":
            write_json(self.root / "interpretations" / f"{slug(fingerprint)}.json", interp)

    # ------------------------------------------------------------------ brands

    def get_brand(self, brand):
        return read_json(self.themes_dir / f"{slug(brand)}.json", None)

    def put_brand(self, brand, record, force=False):
        """Create the brand file, or merge into it. The theme itself is only replaced when `force` is set
        and the file is not locked; new sub-brands, layer roles and zones are always added (unless locked)."""
        path = self.themes_dir / f"{slug(brand)}.json"
        old = read_json(path, None)
        if old is None:
            old = {**record, "locked": False, "date": time.strftime("%Y-%m-%d")}
        elif old.get("locked"):
            return False
        else:
            if force:
                old["theme"], old["brand"], old["store_type"] = record["theme"], record["brand"], record["store_type"]
            for s in record["sub_brands"]:
                if s not in old["sub_brands"]:
                    old["sub_brands"].append(s)
                    old["theme"]["sub_brand_colors"].setdefault(s, record["theme"]["sub_brand_colors"].get(s))
            if not old.get("main_door_block"):
                old["main_door_block"] = record.get("main_door_block")
            old["layer_roles"] = {**record["layer_roles"], **old.get("layer_roles", {})}
            old["zones"] = {**record["zones"], **old.get("zones", {})}
        write_json(path, old)
        return True

    def find_brand(self, blocks, layers):
        """Recognise a brand from a plan: the brand whose cache covers most of the plan's fixture blocks.
        `blocks`: {name: [w, d]}. Returns (brand_id, coverage, layers_known) or (None, 0, False)."""
        best = (None, 0.0, False)
        for brand, entries in self._fixtures().items():
            hits = sum(1 for b, size in blocks.items()
                       if b in entries and (entries[b].get("locked") or similar(entries[b]["size"], size)))
            coverage = hits / max(len(blocks), 1)
            if coverage > best[1]:
                record = self.get_brand(brand) or {}
                best = (brand, coverage, all(layer in record.get("layer_roles", {}) for layer in layers))
        return best if best[1] >= MIN_COVERAGE else (None, best[1], False)
