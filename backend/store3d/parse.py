"""Step 1: DXF -> geometry (code only, no AI).

Two small stages:
  parse_dxf(source)             -> flat list of raw entities, in mm, each with an id
  build_geometry(parsed, roles) -> walls / glass / doors / columns / items, origin shifted to (0, 0)

`roles` maps layer name -> role ("wall", "glass", ...). Claude call 1 will supply it later;
until then `guess_role()` uses layer-name keywords so the pipeline runs without AI.
"""
import math
import os
import tempfile

import ezdxf
from ezdxf import bbox as ezbbox
from shapely.geometry import LineString, Polygon
from shapely.ops import polygonize, unary_union

# $INSUNITS code -> millimetres per unit
MM_PER_UNIT = {1: 25.4, 2: 304.8, 4: 1.0, 5: 10.0, 6: 1000.0}
UNIT_NAMES = {0: "unitless", 1: "inch", 2: "foot", 4: "mm", 5: "cm", 6: "m"}

# entity types that carry no footprint we care about
SKIP_IN_BLOCK = ("TEXT", "MTEXT", "HATCH", "ATTDEF", "POINT")


class DxfError(Exception):
    """Raised for files we cannot use. `code` says why: not_a_dxf, unsupported_units, no_walls."""

    def __init__(self, message, code="bad_dxf"):
        super().__init__(message)
        self.code = code


# --------------------------------------------------------------------------- reading

def load_doc(source):
    """`source` is a file path or the raw bytes of a .dxf upload."""
    try:
        if isinstance(source, (bytes, bytearray)):
            # ezdxf reads files most reliably from disk (it detects the encoding itself)
            with tempfile.NamedTemporaryFile(suffix=".dxf", delete=False) as f:
                f.write(source)
            try:
                return ezdxf.readfile(f.name)
            finally:
                os.unlink(f.name)
        return ezdxf.readfile(str(source))
    except (IOError, ezdxf.DXFError) as err:
        raise DxfError(f"not a readable DXF file: {err}", "not_a_dxf")


def unit_scale(doc):
    """Return (mm per drawing unit, warnings). Reject units we can't convert."""
    code = doc.header.get("$INSUNITS", 0)
    if code in MM_PER_UNIT:
        return MM_PER_UNIT[code], []
    if code == 0:  # unitless: assume mm (all our samples are), but say so
        return 1.0, ["$INSUNITS is unitless; assuming millimetres"]
    raise DxfError(f"unsupported units (DXF code {code}); the file must be in mm, cm, m, inch or foot", "unsupported_units")


def block_footprint(doc, name, cache):
    """(minx, miny, maxx, maxy) of a block's drawing in block coordinates, base point removed.
    Nested INSERTs are included by ezdxf. Text/hatch are skipped so labels don't inflate it."""
    if name not in cache:
        block = doc.blocks[name]
        parts = [e for e in block if e.dxftype() not in SKIP_IN_BLOCK]
        box = ezbbox.extents(parts)
        if not box.has_data:
            cache[name] = None
        else:
            bx, by = block.block.dxf.base_point.x, block.block.dxf.base_point.y
            cache[name] = (box.extmin.x - bx, box.extmin.y - by, box.extmax.x - bx, box.extmax.y - by)
    return cache[name]


def transform_box(box, at, rot_deg, sx, sy):
    """Place a block-local box into the drawing: scale, rotate, move. Returns world bbox."""
    x0, y0, x1, y1 = box
    r = math.radians(rot_deg)
    c, s = math.cos(r), math.sin(r)
    xs, ys = [], []
    for px, py in ((x0, y0), (x1, y0), (x1, y1), (x0, y1)):
        px, py = px * sx, py * sy
        xs.append(at[0] + px * c - py * s)
        ys.append(at[1] + px * s + py * c)
    return [min(xs), min(ys), max(xs), max(ys)]


def parse_dxf(source):
    """Read a DXF into a flat entity list (mm, original origin). Every entity gets an id."""
    doc = load_doc(source)
    k, warnings = unit_scale(doc)
    cache, entities, unsupported = {}, [], {}

    def pt(x, y):
        return [round(x * k, 1), round(y * k, 1)]

    for n, e in enumerate(doc.modelspace(), start=1):
        kind, layer = e.dxftype(), e.dxf.layer
        base = {"id": f"e{n}", "layer": layer}
        if kind == "LWPOLYLINE":
            pts = [pt(x, y) for x, y, *_ in e.get_points()]
            entities.append({**base, "type": "poly", "closed": bool(e.closed), "pts": pts})
        elif kind == "LINE":
            entities.append({**base, "type": "line", "pts": [pt(e.dxf.start.x, e.dxf.start.y),
                                                             pt(e.dxf.end.x, e.dxf.end.y)]})
        elif kind == "INSERT":
            box = block_footprint(doc, e.dxf.name, cache)
            if box is None:
                warnings.append(f"block {e.dxf.name!r} is empty; skipped")
                continue
            at = (e.dxf.insert.x * k, e.dxf.insert.y * k)
            sx, sy = e.dxf.xscale, e.dxf.yscale
            b = transform_box([v * k for v in box], at, e.dxf.rotation, sx, sy)
            entities.append({**base, "type": "insert", "block": e.dxf.name, "at": pt(*at),
                             "rot": round(e.dxf.rotation) % 360, "mirror": sy < 0 or sx < 0,
                             "bbox": [round(v) for v in b]})
        elif kind in ("TEXT", "MTEXT"):
            text = e.dxf.text if kind == "TEXT" else e.text
            entities.append({**base, "type": "text", "text": text.strip(),
                             "at": pt(e.dxf.insert.x, e.dxf.insert.y)})
        elif kind != "HATCH":  # hatches are only wall shading
            unsupported[kind] = unsupported.get(kind, 0) + 1

    for kind, count in unsupported.items():
        warnings.append(f"ignored {count} {kind} entities")
    return {"units": UNIT_NAMES.get(doc.header.get("$INSUNITS", 0), "mm"),
            "entities": entities, "warnings": warnings}


# --------------------------------------------------------------------------- layer roles

# First matching keyword wins; order matters ("hat" must beat "wall"/"partition").
ROLE_KEYWORDS = [
    ("tnai ref", "ignore"),      # plan-sheet reference frame, not the store
    ("boh_outline", "zone"),     # back-of-house area inside the store outline
    ("hat", "ignore"),           # hatch layers (WALL HAT, PARTITION HAT, ...)
    ("outline", "outline"),
    ("glass", "glass"),
    ("door", "door"),
    ("wall", "wall"),
    ("col", "column"),
    ("partition", "partition"),
    ("parttion", "partition"),   # sic: spelling used in the files
    ("rolling", "ignore"), ("elevation", "ignore"), ("bdry", "ignore"),
    ("stairs", "ignore"), ("defpoints", "ignore"),
]


def guess_role(layer, entity_type):
    low = layer.lower()
    for word, role in ROLE_KEYWORDS:
        if word in low:
            return role
    # Unknown layer: a block placed on it is most likely a fixture, loose lines are not.
    return "fixture" if entity_type == "insert" else "ignore"


# --------------------------------------------------------------------------- geometry

def dedupe(pts):
    """Drop consecutive duplicate points (some outlines repeat vertices dozens of times)."""
    out = []
    for p in pts:
        if not out or p != out[-1]:
            out.append(p)
    if len(out) > 1 and out[0] == out[-1]:
        out.pop()
    return out


def lines_to_polygons(segments):
    """Join loose wall LINEs into closed shapes. Returns (polygons, number of lines left over)."""
    if not segments:
        return [], 0
    noded = unary_union([LineString(s) for s in segments])   # split lines where they cross
    polys = list(polygonize(noded))
    used = unary_union([p.boundary for p in polys]) if polys else None
    leftover = sum(1 for s in segments if used is None or not LineString(s).within(used.buffer(1)))
    return polys, leftover


def cut_holes(shapes):
    """Some plans draw a wall as an outer and an inner outline. If one wall shape lies fully
    inside another, the inner outline is the hole: subtract it from the outer and drop it as a
    wall of its own (otherwise it would render as a solid slab covering the shop floor)."""
    holes = set()
    result = []
    for i, s in enumerate(shapes):
        for j, other in enumerate(shapes):
            if i != j and other.area < s.area and other.within(s):
                s = s.difference(other)
                holes.add(j)
        result.append((i, s))
    flat = []
    for i, s in result:
        if i in holes:
            continue
        flat.extend(s.geoms if hasattr(s, "geoms") else [s])
    return [r for r in flat if r.geom_type == "Polygon" and r.area > 0]


def shift_box(b, ox, oy):
    return [round(b[0] - ox), round(b[1] - oy), round(b[2] - ox), round(b[3] - oy)]


def poly_bbox(pts):
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return [min(xs), min(ys), max(xs), max(ys)]


def build_geometry(parsed, roles=None):
    """Turn raw entities into the geometry part of scene.json. Origin is the outline's corner."""
    roles = roles or {}
    warnings = list(parsed["warnings"])

    # group entities by role
    groups = {}
    for e in parsed["entities"]:
        if e["type"] == "text":
            continue
        role = roles.get(e["layer"]) or guess_role(e["layer"], e["type"])
        groups.setdefault(role, []).append(e)

    # outline: the largest closed shape on an outline layer defines the store and its size
    outlines = [dedupe(e["pts"]) for e in groups.get("outline", []) if e["type"] == "poly"]
    outlines = [o for o in outlines if len(o) >= 3]
    if outlines:
        outline = max(outlines, key=lambda o: Polygon(o).buffer(0).area)
        ob = poly_bbox(outline)
    else:
        warnings.append("no store outline found; size taken from walls")
        outline, ob = None, None

    # walls: polylines directly, loose lines via polygonize
    # (some files draw a wall ring as an "open" polyline that ends where it started, so close all)
    wall_polys = [dedupe(e["pts"]) for e in groups.get("wall", []) if e["type"] == "poly"]
    wall_polys = [w for w in wall_polys if len(w) >= 3]
    segments = [e["pts"] for e in groups.get("wall", []) if e["type"] == "line"]
    from_lines, leftover = lines_to_polygons(segments)
    for p in from_lines:   # keep only shapes not already covered by a drawn wall polygon
        if not any(Polygon(w).buffer(0).contains(p.representative_point()) for w in wall_polys):
            wall_polys.append([list(c) for c in p.exterior.coords][:-1])
    if leftover:
        warnings.append(f"{leftover} wall lines did not form closed shapes")
    if not wall_polys:
        raise DxfError("no walls found: the plan needs closed wall shapes or lines on a wall layer", "no_walls")

    wall_shapes = cut_holes([Polygon(w).buffer(0) for w in wall_polys])
    if ob is None:
        ob = poly_bbox([p for w in wall_polys for p in w])
    ox, oy = ob[0], ob[1]

    def shift_pts(pts):
        return [[round(x - ox), round(y - oy)] for x, y in pts]

    def inserts(role):
        return [{"id": e["id"], "layer": e["layer"], "block": e["block"], "b": shift_box(e["bbox"], ox, oy),
                 "rot": e["rot"], "mirror": e["mirror"]} for e in groups.get(role, []) if e["type"] == "insert"]

    glass = [{"id": e["id"], "b": shift_box(poly_bbox(e["pts"]), ox, oy)}
             for e in groups.get("glass", []) if e["type"] == "poly"]
    columns = [{"id": e["id"], "b": shift_box(poly_bbox(e["pts"]), ox, oy)}
               for e in groups.get("column", []) if e["type"] == "poly"]
    zones = {e["layer"]: shift_pts(dedupe(e["pts"])) for e in groups.get("zone", []) if e["type"] == "poly"}

    doors = inserts("door")
    for d in doors:   # a door's width is the long side of its footprint (leaf + swing arc)
        d["w"] = max(d["b"][2] - d["b"][0], d["b"][3] - d["b"][1])

    return {
        "size": [round(ob[2] - ob[0]), round(ob[3] - ob[1])],
        "origin": [round(ox), round(oy)],
        "outline": shift_pts(outline) if outline else None,
        "walls": [{"o": shift_pts(s.exterior.coords), "h": [shift_pts(h.coords) for h in s.interiors]}
                  for s in wall_shapes],
        "glass": glass,
        "doors": doors,
        "columns": columns,
        "partitions": inserts("partition"),
        "zones": zones,
        "items": inserts("fixture"),
        "warnings": warnings,
    }


def parse_geometry(source, roles=None):
    """Convenience: path or bytes -> geometry."""
    return build_geometry(parse_dxf(source), roles)
