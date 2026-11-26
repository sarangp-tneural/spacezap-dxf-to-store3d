"""Step 2: geometry -> compact digest that is sent to Claude (code only, no AI).

The digest tells Claude *what is in the plan* (layers, block names, sizes, where things stand)
so it can label them. It is small on purpose (a few thousand tokens), and it is the only
thing Claude sees: never the raw DXF.
"""
import json
import re
import sys

from shapely.geometry import box
from shapely.ops import unary_union
from shapely.geometry import Polygon

from .parse import guess_role, parse_dxf, build_geometry

NEAR_WALL_MM = 150          # an item closer than this to a wall counts as "against the wall"
MAX_OUTLINE_POINTS = 60


def estimate_tokens(digest):
    """Rough size: about 4 characters per token for JSON. Good enough to watch cost."""
    return len(json.dumps(digest, separators=(",", ":"))) // 4


def clean_text(s):
    """Remove DXF formatting codes such as {\\C8;Stairs} -> Stairs."""
    s = re.sub(r"\\[A-Za-z][^;]*;", "", s)
    return s.replace("{", "").replace("}", "").replace("\\P", " ").strip()


def side_of(b, size):
    """Which side of the store a box is closest to: '-y' (bottom), '+y', '-x', '+x'."""
    cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
    dist = {"-x": cx, "+x": size[0] - cx, "-y": cy, "+y": size[1] - cy}
    return min(dist, key=dist.get)


def wall_side(b, walls):
    """If the item stands against a wall, return the direction to that wall, else None.
    The direction is the item's 'back' side, which helps decide which way it faces."""
    if walls is None:
        return None
    item = box(*b)
    if item.distance(walls) > NEAR_WALL_MM:
        return None
    # probe each side of the item with a thin strip and keep the side that touches the wall
    reach = NEAR_WALL_MM
    strips = {"-x": box(b[0] - reach, b[1], b[0], b[3]), "+x": box(b[2], b[1], b[2] + reach, b[3]),
              "-y": box(b[0], b[1] - reach, b[2], b[1]), "+y": box(b[0], b[3], b[2], b[3] + reach)}
    best = max(strips, key=lambda s: strips[s].intersection(walls).area)
    return best if strips[best].intersection(walls).area > 0 else None


def simplify_outline(pts):
    if not pts or len(pts) <= MAX_OUTLINE_POINTS:
        return pts
    return [list(c) for c in Polygon(pts).simplify(20).exterior.coords][:-1]


def build_digest(parsed, geo):
    size = geo["size"]
    walls = unary_union([Polygon(w["o"], w["h"]).buffer(0) for w in geo["walls"]]) if geo["walls"] else None

    # layers: how many entities of each type, and our keyword guess at the role
    layers = {}
    for e in parsed["entities"]:
        if e["type"] == "text":
            continue
        row = layers.setdefault(e["layer"], {"n": 0, "types": {}, "guess": guess_role(e["layer"], e["type"])})
        row["n"] += 1
        row["types"][e["type"]] = row["types"].get(e["type"], 0) + 1

    for it in geo["items"]:                      # fixtures that are not from the drawing (a proposed layout) still sit on a layer
        row = layers.setdefault(it["layer"], {"n": 0, "types": {}, "guess": "fixture"})
        if it["layer"] not in {e["layer"] for e in parsed["entities"]}:
            row["n"] += 1
            row["types"]["insert"] = row["types"].get("insert", 0) + 1

    # blocks: one row per distinct block name (fixtures and doors only, not 60 partition strips)
    blocks = {}
    for it in geo["items"] + geo["doors"]:
        x0, y0, x1, y1 = it["b"]
        w, d = (x1 - x0, y1 - y0) if it["rot"] in (0, 180) else (y1 - y0, x1 - x0)   # unrotated size
        row = blocks.setdefault(it["block"], {"size": [w, d], "count": 0, "layers": []})
        row["count"] += 1
        if it["layer"] not in row["layers"]:
            row["layers"].append(it["layer"])

    # entities: compact rows [id, layer, block, x0, y0, x1, y1, rot, wall_side]
    rows = [[i["id"], i["layer"], i["block"], *i["b"], i["rot"], wall_side(i["b"], walls)] for i in geo["items"]]
    doors = [[d["id"], d["layer"], d["block"], *d["b"], d["rot"], d["w"]] for d in geo["doors"]]

    front = geo["glass"][0]["b"] if geo["glass"] else (geo["doors"][0]["b"] if geo["doors"] else None)
    glass_side = side_of(front, size) if front else None
    texts = [[e["layer"], clean_text(e["text"])] for e in parsed["entities"] if e["type"] == "text"]

    return {
        "units": "mm",
        "size": size,
        "front_side": glass_side,        # the glass shopfront side is where customers enter
        "outline": simplify_outline(geo["outline"]),
        "layers": layers,
        "blocks": blocks,
        "entity_columns": ["id", "layer", "block", "x0", "y0", "x1", "y1", "rot", "against_wall"],
        "entities": rows,
        "door_columns": ["id", "layer", "block", "x0", "y0", "x1", "y1", "rot", "width"],
        "doors": doors,
        "glass": [g["b"] for g in geo["glass"]],
        "zones": {name: [min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts)]
                  for name, pts in geo["zones"].items()},
        "counts": {"walls": len(geo["walls"]), "columns": len(geo["columns"]),
                   "partitions": len(geo["partitions"]), "fixtures": len(rows)},
        "texts": texts,
        "sheet_texts": list(dict.fromkeys(clean_text(t["text"])[:70] for t in parsed.get("sheet_texts", []) if clean_text(t["text"])))[:40],
    }


def dxf_to_digest(source, roles=None, interp=None):
    parsed = parse_dxf(source, interp)
    geo = build_geometry(parsed, roles, interp)
    return build_digest(parsed, geo), geo


if __name__ == "__main__":   # python -m store3d.digest file.dxf [more.dxf]  -> token estimate per file
    for path in sys.argv[1:]:
        dg, _ = dxf_to_digest(path)
        print(f"{path.split('/')[-1]:32} ~{estimate_tokens(dg):5d} tokens  "
              f"{len(dg['blocks'])} blocks, {len(dg['entities'])} fixtures, front={dg['front_side']}")
