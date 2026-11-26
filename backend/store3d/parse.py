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
    """`source` is a file path, the raw bytes of a .dxf upload, or an ezdxf document that is already loaded."""
    if hasattr(source, "modelspace"):
        return source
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


MAX_SHEET_TEXTS = 80
MAX_CONTAINER_DEPTH = 3
CLOSE_TOLERANCE_MM = 2.0


def entity_text(e):
    """The readable text of a TEXT / MTEXT entity ('' if there is none)."""
    try:
        return (e.plain_text() if e.dxftype() == "MTEXT" else e.dxf.text).strip()
    except (AttributeError, ezdxf.DXFError):
        return ""


def collect_sheet_texts(doc):
    """Text that is not in the model: the title block and notes on the sheet (paper space) and inside blocks.
    Title blocks name the brand, the project and the stated floor area, so Claude should see them.
    Returns [{"where": "sheet" | "block:<name>", "text": ...}], capped."""
    found, seen_text, seen_blocks = [], set(), set()

    def add(where, text):
        text = " ".join(text.split())
        if text and (where, text) not in seen_text and len(found) < MAX_SHEET_TEXTS:
            seen_text.add((where, text))
            found.append({"where": where, "text": text})

    def walk_block(name, depth):
        if name in seen_blocks or depth > MAX_CONTAINER_DEPTH or name not in doc.blocks:
            return
        seen_blocks.add(name)
        for e in doc.blocks[name]:
            if e.dxftype() in ("TEXT", "MTEXT"):
                add(f"block:{name}", entity_text(e))
            elif e.dxftype() == "INSERT":
                walk_block(e.dxf.name, depth + 1)

    for layout in doc.layouts:
        if layout.name == "Model":
            continue
        for e in layout:
            if e.dxftype() in ("TEXT", "MTEXT"):
                add("sheet", entity_text(e))
            elif e.dxftype() == "INSERT":
                walk_block(e.dxf.name, 1)
    for e in doc.modelspace():                      # blocks placed in the model can hold text as well
        if e.dxftype() == "INSERT":
            walk_block(e.dxf.name, 1)
    return found


def parse_dxf(source, interp=None):
    """Read a DXF into a flat entity list (mm, original origin). Every entity gets an id.
    `interp` (see interpret.py) may mark some blocks as containers: those are opened up and their contents
    are read as if they were drawn directly in the model."""
    doc = load_doc(source)
    k, warnings = unit_scale(doc)
    container = {name for name, kind in ((interp or {}).get("blocks") or {}).items() if kind == "container"}
    cache, entities, unsupported = {}, [], {}

    def pt(x, y):
        return [round(x * k, 1), round(y * k, 1)]

    def poly(base, pts, closed):
        pts = [pt(x, y) for x, y in pts]
        gap = math.dist(pts[0], pts[-1]) if pts else 0
        entities.append({**base, "type": "poly", "closed": bool(closed), "pts": pts,
                         "ring": bool(closed) or gap <= CLOSE_TOLERANCE_MM})

    def emit(e, eid, depth, via=None):
        kind, layer = e.dxftype(), e.dxf.layer
        base = {"id": eid, "layer": layer}
        if via:
            base["via"] = via                      # which container block this came from (see relocation in build_geometry)
        if kind == "LWPOLYLINE":
            poly(base, [(x, y) for x, y, *_ in e.get_points()], e.closed)
        elif kind == "POLYLINE" and e.is_2d_polyline:
            poly(base, [(v.dxf.location.x, v.dxf.location.y) for v in e.vertices], e.is_closed)
        elif kind == "LINE":
            entities.append({**base, "type": "line", "pts": [pt(e.dxf.start.x, e.dxf.start.y),
                                                             pt(e.dxf.end.x, e.dxf.end.y)]})
        elif kind == "INSERT" and e.dxf.name in container and depth < MAX_CONTAINER_DEPTH:
            try:
                for m, ve in enumerate(e.virtual_entities(), start=1):
                    emit(ve, f"{eid}.{m}", depth + 1, via or f"{e.dxf.name}@{eid}")
            except (ezdxf.DXFError, ValueError, TypeError) as err:
                warnings.append(f"block {e.dxf.name!r} could not be opened: {err}")
        elif kind == "INSERT":
            box = block_footprint(doc, e.dxf.name, cache)
            if box is None:
                warnings.append(f"block {e.dxf.name!r} is empty; skipped")
                return
            at = (e.dxf.insert.x * k, e.dxf.insert.y * k)
            sx, sy = e.dxf.xscale, e.dxf.yscale
            b = transform_box([v * k for v in box], at, e.dxf.rotation, sx, sy)
            entities.append({**base, "type": "insert", "block": e.dxf.name, "at": pt(*at),
                             "rot": round(e.dxf.rotation) % 360, "mirror": sy < 0 or sx < 0,
                             "bbox": [round(v) for v in b]})
        elif kind in ("TEXT", "MTEXT"):
            entities.append({**base, "type": "text", "text": entity_text(e), "at": pt(e.dxf.insert.x, e.dxf.insert.y)})
        elif kind != "HATCH":  # hatches are only wall shading
            unsupported[kind] = unsupported.get(kind, 0) + 1

    for n, e in enumerate(doc.modelspace(), start=1):
        emit(e, f"e{n}", 0)

    for kind, count in unsupported.items():
        warnings.append(f"ignored {count} {kind} entities")
    return {"units": UNIT_NAMES.get(doc.header.get("$INSUNITS", 0), "mm"),
            "entities": entities, "warnings": warnings, "sheet_texts": collect_sheet_texts(doc)}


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
    if "outline" in low and "wall" in low and "hat" not in low:
        return "wall_outline"        # one layer that draws the store outline and its walls (e.g. OUTLINE_WALL)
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


def union_bbox(boxes):
    return [min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes)]


def poly_bbox(pts):
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return [min(xs), min(ys), max(xs), max(ys)]


DEFAULT_WALL_MM = 150           # thickness given to a wall that is drawn as a single centre-line
REGION_MARGIN_MM = 3000         # fixtures further than this outside the store outline are not part of the store
FOOTPRINT_MIN_MM, FOOTPRINT_MAX_MM = 150, 5000    # side lengths of a closed polyline that can be a fixture


def centreline_walls(paths, thickness):
    """Thicken centre-lines (open or closed paths of [x, y] points) into wall polygons."""
    half = max(thickness, 10) / 2
    shape = unary_union([LineString(p).buffer(half, cap_style=2, join_style=2) for p in paths if len(p) >= 2])
    return [g for g in getattr(shape, "geoms", [shape]) if g.geom_type == "Polygon" and g.area > 0]


def build_geometry(parsed, roles=None, interp=None):
    """Turn raw entities into the geometry part of scene.json. Origin is the outline's corner.
    `roles` maps layer -> role. `interp` (interpret.py) says how Claude read the drawing: layer roles and read_as
    (polygon / centreline / segments / footprints), block kinds, which layer is the store. Keywords are the fallback."""
    roles = roles or {}
    interp = interp or {}
    layer_info, block_kind = interp.get("layers") or {}, interp.get("blocks") or {}
    warnings = list(parsed["warnings"])

    def role_of(e):
        if e["type"] == "insert":
            kind = block_kind.get(e["block"])
            if kind == "door":
                return "door"
            if kind in ("symbol", "ignore"):
                return "ignore"
        role = roles.get(e["layer"]) or layer_info.get(e["layer"], {}).get("role") or guess_role(e["layer"], e["type"])
        return "ignore" if role == "annotation" else role

    # group entities by role; a layer that is both outline and wall feeds both groups.
    # Entities that came out of a container block are held back first: the store itself is what is drawn directly.
    def group(entities):
        groups = {}
        for e in entities:
            if e["type"] == "text":
                continue
            role = role_of(e)
            for r in (("outline", "wall") if role == "wall_outline" else (role,)):
                groups.setdefault(r, []).append(e)
        return groups

    direct = [e for e in parsed["entities"] if not e.get("via")]
    contained = [e for e in parsed["entities"] if e.get("via") and e["type"] != "text"]
    groups = group(direct)
    if not any(e["type"] == "poly" for e in groups.get("outline", [])) and not groups.get("wall"):
        groups, contained = group(parsed["entities"]), []         # the whole plan is inside a container: use it

    # outline: the largest shape on an outline layer defines the store and its size
    store_layer = interp.get("store_layer")
    candidates = [e for e in groups.get("outline", []) if e["type"] == "poly"]
    if store_layer and any(e["layer"] == store_layer for e in candidates):
        candidates = [e for e in candidates if e["layer"] == store_layer]
    outlines = [(e, dedupe(e["pts"])) for e in candidates]
    outlines = [(e, o) for e, o in outlines if len(o) >= 3]
    if outlines:
        outline_entity, outline = max(outlines, key=lambda eo: Polygon(eo[1]).buffer(0).area)
        ob = poly_bbox(outline)
    else:
        warnings.append("no store outline found; size taken from walls")
        outline_entity, outline, ob = None, None, None

    def set_region():
        nonlocal region
        margin = max(REGION_MARGIN_MM, 0.15 * max(ob[2] - ob[0], ob[3] - ob[1]))
        region = [ob[0] - margin, ob[1] - margin, ob[2] + margin, ob[3] + margin]

    region = None
    if ob is not None:
        set_region()

    def in_region(b):
        cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
        return region is None or region[0] <= cx <= region[2] and region[1] <= cy <= region[3]

    # A container block can be the plan itself, or a COPY of the layout placed somewhere else on the sheet. A copy
    # that is about the size of the store is moved onto it (corner to corner); its fixtures are used, its walls
    # (the store already has walls) are not. Any other container outside the store is ignored.
    def box_of_entity(e):
        return e["bbox"] if e["type"] == "insert" else poly_bbox(e["pts"])

    by_container = {}
    for e in contained:
        by_container.setdefault(e["via"], []).append(e)
    sw, sh = (ob[2] - ob[0], ob[3] - ob[1]) if ob else (0, 0)
    for via, ents in (by_container.items() if ob else ()):
        cb = union_bbox([box_of_entity(e) for e in ents])
        cw, ch = cb[2] - cb[0], cb[3] - cb[1]
        if in_region(cb):
            keep, dx, dy = ents, 0, 0
        elif abs(cw - sw) <= 0.2 * sw and abs(ch - sh) <= 0.2 * sh:
            keep, dx, dy = [e for e in ents if role_of(e) in ("fixture", "zone", "door", "glass")], ob[0] - cb[0], ob[1] - cb[1]
            if keep:
                warnings.append(f"a copy of the layout in block {via.split('@')[0]!r} was moved onto the store")
        else:
            continue
        for e in keep:
            if dx or dy:
                e = dict(e)
                if e["type"] == "insert":
                    e["bbox"] = [e["bbox"][0] + dx, e["bbox"][1] + dy, e["bbox"][2] + dx, e["bbox"][3] + dy]
                else:
                    e["pts"] = [[x + dx, y + dy] for x, y in e["pts"]]
            role = role_of(e)
            for r in (("outline", "wall") if role == "wall_outline" else (role,)):
                groups.setdefault(r, []).append(e)


    # walls: closed polylines directly, loose lines via polygonize, open paths thickened from their centre-line
    wall_polys, paths = [], []
    for e in groups.get("wall", []):
        if e["type"] != "poly":
            continue
        read = layer_info.get(e["layer"], {}).get("read_as")
        if read == "centreline" or not e["ring"] or role_of(e) == "wall_outline":     # a single line that is the outline AND the wall
            paths.append((e["layer"], e["pts"] + ([e["pts"][0]] if e["ring"] else [])))
        else:
            wall_polys.append(dedupe(e["pts"]))
    wall_polys = [w for w in wall_polys if len(w) >= 3]
    segments = [e["pts"] for e in groups.get("wall", []) if e["type"] == "line"]
    from_lines, leftover = lines_to_polygons(segments)
    for p in from_lines:   # keep only shapes not already covered by a drawn wall polygon
        if not any(Polygon(w).buffer(0).contains(p.representative_point()) for w in wall_polys):
            wall_polys.append([list(c) for c in p.exterior.coords][:-1])
    if leftover:
        warnings.append(f"{leftover} wall lines did not form closed shapes")
        if any(layer_info.get(e["layer"], {}).get("read_as") == "centreline" for e in groups.get("wall", []) if e["type"] == "line"):
            paths += [("", s) for s in segments]
    wall_geoms = [Polygon(w).buffer(0) for w in wall_polys]
    for layer, path in paths:
        thick = layer_info.get(layer, {}).get("thickness_mm") or DEFAULT_WALL_MM
        wall_geoms += centreline_walls([path], thick)
    if region is not None:                          # walls drawn far from the store (a detail, another floor) are not its walls
        far = max(8000, 0.6 * max(ob[2] - ob[0], ob[3] - ob[1]))          # generous: only clearly separate drawings go
        wide = [ob[0] - far, ob[1] - far, ob[2] + far, ob[3] + far]
        near = [g for g in wall_geoms if wide[0] <= (g.bounds[0] + g.bounds[2]) / 2 <= wide[2]
                and wide[1] <= (g.bounds[1] + g.bounds[3]) / 2 <= wide[3]]
        if len(near) < len(wall_geoms):
            warnings.append(f"{len(wall_geoms) - len(near)} wall shape(s) lie away from the store and were ignored")
        wall_geoms = near
    if not wall_geoms and outline_entity is not None:     # a plan that only draws the store outline: wall = that line
        pts = outline_entity["pts"]
        wall_geoms = centreline_walls([pts + ([pts[0]] if outline_entity["ring"] else [])], DEFAULT_WALL_MM)
        warnings.append(f"no walls drawn: walls assumed along the store outline, {DEFAULT_WALL_MM} mm thick")
    if not wall_geoms:
        raise DxfError("no walls found: the plan needs wall shapes, wall lines or a store outline", "no_walls")

    wall_shapes = cut_holes(wall_geoms)
    if ob is None:
        ob = poly_bbox([list(c) for g in wall_geoms for c in g.exterior.coords])
    ox, oy = ob[0], ob[1]
    if region is None:
        set_region()
    def shift_pts(pts):
        return [[round(x - ox), round(y - oy)] for x, y in pts]

    def inserts(role):
        return [{"id": e["id"], "layer": e["layer"], "block": e["block"], "b": shift_box(e["bbox"], ox, oy),
                 "rot": e["rot"], "mirror": e["mirror"]} for e in groups.get(role, []) if e["type"] == "insert"
                and in_region(e["bbox"])]

    def spans(role):                                   # lines and polylines used as doors / glass
        out = []
        for e in groups.get(role, []):
            if e["type"] in ("poly", "line") and in_region(poly_bbox(e["pts"])):
                out.append((e, poly_bbox(e["pts"])))
        return out

    glass = [{"id": e["id"], "b": shift_box(b, ox, oy)} for e, b in spans("glass")]
    columns = [{"id": e["id"], "b": shift_box(poly_bbox(e["pts"]), ox, oy)}
               for e in groups.get("column", []) if e["type"] == "poly"]
    zones = {e["layer"]: shift_pts(dedupe(e["pts"])) for e in groups.get("zone", []) if e["type"] == "poly"}

    doors = inserts("door")
    for e, b in spans("door"):                         # a door drawn as a line (or outline): its box, a little thickened
        width = max(b[2] - b[0], b[3] - b[1])
        doors.append({"id": e["id"], "layer": e["layer"], "block": "door", "rot": 0, "mirror": False, "w": round(width),
                      "b": shift_box([b[0] - 50, b[1] - 50, b[2] + 50, b[3] + 50], ox, oy)})
    for d in doors:   # a door's width is the long side of its footprint (leaf + swing arc)
        d["w"] = max(d["b"][2] - d["b"][0], d["b"][3] - d["b"][1])

    items = inserts("fixture")
    block_layers = {e["layer"] for e in groups.get("fixture", []) if e["type"] == "insert"}
    for e in groups.get("fixture", []):                # closed outlines are footprints only where Claude said so, and
        if e["type"] != "poly" or not e["ring"]:       # never on a layer whose objects are blocks (the outlines there
            continue                                   # are helper shapes drawn around the blocks)
        if layer_info.get(e["layer"], {}).get("read_as") != "footprints" or e["layer"] in block_layers:
            continue
        b = poly_bbox(e["pts"])
        w, d = b[2] - b[0], b[3] - b[1]
        if min(w, d) < FOOTPRINT_MIN_MM or max(w, d) > FOOTPRINT_MAX_MM or not in_region(b):
            continue
        name = f"{e['layer']} {round(w / 50) * 50}x{round(d / 50) * 50}"
        items.append({"id": e["id"], "layer": e["layer"], "block": name, "b": shift_box(b, ox, oy), "rot": 0, "mirror": False})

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
        "items": items,
        "warnings": warnings,
    }


def parse_geometry(source, roles=None, interp=None):
    """Convenience: path or bytes -> geometry."""
    return build_geometry(parse_dxf(source, interp), roles, interp)
