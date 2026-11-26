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
from .parse import build_geometry, load_doc, parse_dxf
from .pipeline import read_drawing
from .scene import OPPOSITE, default_facing

PALETTE = ["#f3c4cc", "#d9dee5", "#eeaab7", "#e6cdb4", "#c46f7e", "#f0d3d8", "#f7dfe3", "#c9c4c0", "#cfe3d4", "#cfd8ee"]
Z_BOH = re.compile(r"boh|back.?of|store.?room|stock|staff|office", re.I)


def section_name(layer):
    name = re.sub(r"^[\s\d.\-_)]+", "", layer).strip()
    return (name.upper() if len(name) <= 3 else name.title()) or layer


AWAY_MM = 1000          # shapes further than this from the store outline belong to something else (a copy, another floor)
SYNTH_WALL_MM = 150


def _bbox(pts):
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return [min(xs), min(ys), max(xs), max(ys)]


def _near(b, box):
    return not (b[2] < box[0] or b[0] > box[2] or b[3] < box[1] or b[1] > box[3])


def _keep_near_outline(geo, notes):
    """Drop walls / doors / columns / partitions / glass that lie away from the store outline (the reader keeps shapes
    from a copy of the plan drawn elsewhere). If no wall is left, draw the walls from the outline."""
    if not geo.get("outline"):
        return
    ob = _bbox(geo["outline"])
    area = [ob[0] - AWAY_MM, ob[1] - AWAY_MM, ob[2] + AWAY_MM, ob[3] + AWAY_MM]
    walls = [w for w in geo["walls"] if _near(_bbox(w["o"]), area)]
    dropped = len(geo["walls"]) - len(walls)
    geo["walls"] = walls
    for key in ("doors", "columns", "partitions", "glass"):
        kept = [x for x in geo[key] if _near(x["b"], area)]
        dropped += len(geo[key]) - len(kept)
        geo[key] = kept
    if dropped:
        notes.append(f"{dropped} wall / door / column shape(s) lie away from the store outline and were left out")
    if not walls:
        ring = Polygon(geo["outline"]).buffer(0).buffer(SYNTH_WALL_MM, join_style=2)
        outer = list(ring.exterior.coords)
        geo["walls"] = [{"o": [[round(x), round(y)] for x, y in outer], "h": [[list(map(round, p)) for p in geo["outline"]]]}]
        notes.append("no wall shapes were found inside the store; the walls are drawn from the outline")


def extract(data, brand_name="", cache_dir=None, interp=None):
    """bytes -> (DATA dict, blocks summary, notes). `blocks` is {block: {count, size, layers, sample}} for the agent."""
    cfg = Config()
    cache = DesignCache(cache_dir or cfg.cache_dir)
    if interp is not None:                  # a reading decided earlier (reading.py): apply it
        geo = build_geometry(parse_dxf(load_doc(data), interp), None, interp)
        notes = []
    else:                                   # cached reading, else layer-name keywords
        parsed, geo, interp, _usages, notes = read_drawing(data, cache, None, cfg, brand_name or None, False, "", lambda s, m: None)
    size = geo["size"]
    notes = list(notes)
    _keep_near_outline(geo, notes)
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
