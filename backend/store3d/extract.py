"""Read a DXF into the page's DATA object (code only, no LLM; the agent never types or prints this).

Reuses the pipeline's reader: inventory -> a cached interpretation (or layer-name keywords) -> parse.build_geometry.
Output coordinates are millimetres in plan X/Y with the store outline's corner at (0, 0).
"""
import re

from shapely.geometry import Polygon
from shapely.ops import unary_union

from .cache import DesignCache
from .config import Config
from .digest import side_of, wall_side
from .pipeline import read_drawing
from .scene import OPPOSITE, default_facing

PALETTE = ["#f3c4cc", "#d9dee5", "#eeaab7", "#e6cdb4", "#c46f7e", "#f0d3d8", "#f7dfe3", "#c9c4c0", "#cfe3d4", "#cfd8ee"]
Z_BOH = re.compile(r"boh|back.?of|store.?room|stock|staff|office", re.I)


def section_name(layer):
    name = re.sub(r"^[\s\d.\-_)]+", "", layer).strip()
    return (name.upper() if len(name) <= 3 else name.title()) or layer


def extract(data, brand_name="", cache_dir=None):
    """bytes -> (DATA dict, blocks summary, notes). `blocks` is {block: {count, size, layers, sample}} for the agent."""
    cfg = Config()
    cache = DesignCache(cache_dir or cfg.cache_dir)
    parsed, geo, interp, _usages, notes = read_drawing(data, cache, None, cfg, brand_name or None, False, "", lambda s, m: None)
    size = geo["size"]
    walls = unary_union([Polygon(w["o"], w["h"]).buffer(0) for w in geo["walls"]]) if geo["walls"] else None

    fixtures, blocks, layers = [], {}, []
    for i, it in enumerate(geo["items"]):
        against = wall_side(it["b"], walls)
        face = OPPOSITE[against] if against else default_facing(it["rot"], it["mirror"])
        fixtures.append({"id": i, "key": it["id"], "block": it["block"], "layer": it["layer"], "label": it["block"],
                         "bb": [round(v) for v in it["b"]], "rot": it["rot"], "mirror": it["mirror"], "face": face})
        x0, y0, x1, y1 = it["b"]
        w, d = (x1 - x0, y1 - y0) if it["rot"] in (0, 180) else (y1 - y0, x1 - x0)
        row = blocks.setdefault(it["block"], {"count": 0, "size": [round(w), round(d)], "layers": [], "against_wall": 0})
        row["count"] += 1
        row["against_wall"] += bool(against)
        if it["layer"] not in row["layers"]:
            row["layers"].append(it["layer"])
        if it["layer"] not in layers:
            layers.append(it["layer"])

    wall_pts = [p for w in geo["walls"] for p in w["o"]] or geo["outline"]
    xs, ys = [p[0] for p in wall_pts], [p[1] for p in wall_pts]
    doors = [{"b": d["b"], "w": d["w"], "rot": d["rot"] % 360, "main": False} for d in geo["doors"]]
    if doors:
        max(doors, key=lambda d: d["w"])["main"] = True
    front = None
    if geo["glass"]:
        front = side_of(geo["glass"][0]["b"], size)
    elif doors:
        front = side_of(next(d for d in doors if d["main"])["b"], size)

    data = {
        "outline": geo["outline"], "walls": geo["walls"], "outer": [min(xs), min(ys), max(xs), max(ys)],
        "glass": [g["b"] for g in geo["glass"]], "doors": doors, "columns": [c["b"] for c in geo["columns"]],
        "partitions": [p["b"] for p in geo["partitions"]],
        "zones": [{"name": n, "pts": pts} for n, pts in geo["zones"].items() if Z_BOH.search(n)],
        "fixtures": fixtures, "front": front,
        "sections": {layer: {"name": section_name(layer), "color": PALETTE[k % len(PALETTE)]} for k, layer in enumerate(layers)},
        "brand": {"name": brand_name or (interp.get("facts") or {}).get("brand") or "Store"},
    }
    return data, blocks, list(notes) + list(geo["warnings"])
