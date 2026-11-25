"""Step 5: merge exact geometry (parse.py) + clean design (validate.py) -> scene.json (code only).

scene.json is the saved artifact; the renderer needs nothing else. Shape: docs/ (roadmap 2.3), with a few
additions the renderer needs that the roadmap sketch does not list: `outline`, `columns`, `partitions`,
`front_side`, `origin`, and door/glass boxes. Those are marked below.
"""
import os

from .validate import labelled_box

SCHEMA_VERSION = 1
OPPOSITE = {"+x": "-x", "-x": "+x", "+y": "-y", "-y": "+y"}
MAIN_ZONE = "main"                      # items outside every named zone belong to this one


def box_of(points):
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return [min(xs), min(ys), max(xs), max(ys)]


def inside(b, zone_box):
    cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
    return zone_box[0] <= cx <= zone_box[2] and zone_box[1] <= cy <= zone_box[3]


def default_facing(rot, mirror):
    """Free-standing block: its drawn front is local +y (or -y if mirrored), turned by the insert rotation."""
    start = (0, -1 if mirror else 1)
    k = (rot // 90) % 4
    x, y = start
    for _ in range(k):                  # one 90-degree counter-clockwise turn: (x, y) -> (-y, x)
        x, y = -y, x
    return {(0, 1): "+y", (0, -1): "-y", (1, 0): "+x", (-1, 0): "-x"}[(x, y)]


def build_scene(source_name, geo, design, digest, warnings=None):
    """geo: parse.build_geometry() result. design: validate_design() result. digest: digest.build_digest()."""
    warnings = list(warnings or []) + list(geo["warnings"])
    size = geo["size"]
    fixes = {f["id"]: f for f in design["entity_fixes"]}
    against = {row[0]: row[-1] for row in digest["entities"]}

    # zones: named areas from the plan, plus a main floor that covers the whole outline
    zones = {MAIN_ZONE: {"b": [0, 0, size[0], size[1]], "label": "Main floor",
                         "floor": design["theme"]["materials"]["floor"]}}
    for name, pts in geo["zones"].items():
        info = design["zones"].get(name, {"label": name, "floor": design["theme"]["materials"]["floor"]})
        zones[name] = {"b": box_of(pts), "poly": pts, **info}

    # items: exact boxes from the DXF; facing by default rule, corrected by Claude's entity_fixes
    items = []
    for it in geo["items"]:
        wall = against.get(it["id"])
        facing = OPPOSITE[wall] if wall else default_facing(it["rot"], it["mirror"])
        facing = fixes.get(it["id"], {}).get("facing", facing)
        named = [n for n, z in zones.items() if n != MAIN_ZONE and inside(it["b"], z["b"])]
        items.append({"id": it["id"], "block": it["block"], "b": it["b"], "f": facing,
                      "z": named[0] if named else MAIN_ZONE, "layer": it["layer"],
                      "rot": it["rot"], "mirror": it["mirror"]})

    # every block that is placed needs a design; fill gaps with a labelled box
    designs = {}
    for block in sorted({i["block"] for i in items}):
        if block in design["fixtures"]:
            designs[block] = design["fixtures"][block]
        else:
            designs[block] = labelled_box(block)
            warnings.append(f"block {block!r} had no design; labelled box")

    # doors: a box + width + rotation (the renderer cuts the opening and draws the leaf from these)
    marked = [f["id"] for f in design["entity_fixes"] if f.get("main_door")]
    main_id = marked[0] if marked else None
    if main_id is None and geo["doors"]:
        main_id = max(geo["doors"], key=lambda d: d["w"])["id"]
        warnings.append("Claude did not mark a main door; the widest door was used")
    doors = [{"id": d["id"], "block": d["block"], "b": d["b"], "w": d["w"], "rot": d["rot"],
              "main": d["id"] == main_id} for d in geo["doors"]]

    # glass: spans along the shopfront (long axis of each glass strip)
    glass = []
    for g in geo["glass"]:
        x0, y0, x1, y1 = g["b"]
        glass.append([x0, x1] if (x1 - x0) >= (y1 - y0) else [y0, y1])

    return {
        "schema_version": SCHEMA_VERSION,
        "source": {"file": os.path.basename(str(source_name)), "units": "mm"},
        "store_type": design["store_type"],
        "brand": design["brand"],
        "sub_brands": design["sub_brands"],
        "size": size,
        "origin": geo["origin"],                              # addition: DXF position of (0, 0)
        "front_side": digest["front_side"],                   # addition: side with the glass shopfront
        "outline": geo["outline"],                            # addition: store outline polygon
        "walls": geo["walls"],
        "glass": glass,
        "doors": doors,
        "columns": [c["b"] for c in geo["columns"]],          # addition
        "partitions": [p["b"] for p in geo["partitions"]],    # addition
        "zones": zones,
        "items": items,
        "fixture_designs": designs,
        "theme": design["theme"],
        "assumptions": design["assumptions"],
        "warnings": warnings,
    }
