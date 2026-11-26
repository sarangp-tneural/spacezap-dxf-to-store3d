"""Mini pages that show one saved piece of a brand's library in 3D: a fixture (with size sliders), the finishes
(materials / floor components) or the shopfront. Built from the same core helpers and components as the real page.
Helpers have no picture of their own: `used_by` lists the fixtures that call them instead."""
import re

from . import db
from .assemble import components_source, js_string, fixture_entry, read

STUB_DATA = {
    "sections": {"x": {"name": "x", "color": "#f3c4cc"}},
    "glass": [[0, -5, 6000, 5]], "doors": [{"b": [2250, 0, 3750, 791], "w": 1500, "rot": 0, "main": True}],
    "outer": [0, -300, 6000, 3000], "walls": [], "fixtures": [], "columns": [], "partitions": [], "zones": [], "outline": [],
}


def _page(brand, preview, fixtures_js="const FIXTURES = {};"):
    components = db.get_components(brand["id"])
    helpers, components_js = components_source(components)
    data = dict(STUB_DATA, brand={"name": brand["name"], "sign": brand["profile"].get("sign") or {}})
    module = "\n".join([read("imports.js"), "const DATA = " + js_string(data) + ";", "const PREVIEW = " + js_string(preview) + ";",
                        read("core.js"), helpers, components_js, fixtures_js, read("preview_main.js")])
    return read("preview.html").replace("/*@MODULE@*/", module)


def fixture_page(brand, row):
    x0, y0, x1, y1 = row["dims"].get("sample_bb") or [0, 0, 2400, 500]
    w, d = x1 - x0, y1 - y0
    face = row["dims"].get("face")
    length, depth = (w, d) if face in ("-y", "+y") or (face is None and w >= d) else (d, w)
    clamp = lambda v, lo, hi: max(lo, min(hi, int(round(v / 50.0) * 50)))
    preview = {"mode": "fixture", "block": row["block_key"], "name": row["name"], "L": clamp(length, 300, 4000), "D": clamp(depth, 200, 2000)}
    return _page(brand, preview, "const FIXTURES = {};\n" + fixture_entry(row["block_key"], row["builder_js"]))


def component_page(brand, comp):
    mode = "storefront" if comp["kind"] == "storefront" else "finishes"
    return _page(brand, {"mode": mode})


def used_by(brand_id, comp):
    """Fixtures of the brand whose code calls one of the functions this helper component declares."""
    names = set(re.findall(r"function\s+([A-Za-z_$][\w$]*)", comp["js"]))
    out = []
    for key, row in db.get_fixtures(brand_id).items():
        if any(re.search(rf"\b{re.escape(n)}\s*\(", row["builder_js"]) for n in names):
            out.append({"block_key": key, "name": row["name"]})
    return out
