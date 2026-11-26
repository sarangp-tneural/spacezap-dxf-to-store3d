"""A neutral summary of EVERYTHING in a DXF, for Claude to interpret (code only, no AI).

The older digest (digest.py) describes the plan after we have already decided what is a wall, a fixture and so on.
This inventory comes first: it says what is in the file without deciding, so Claude can tell us how to read it
(which layer is the wall, which block is a whole drawing packed in one symbol, whether any furniture exists).
It stays small (about 2k tokens): samples are capped.
"""
import json
import re
from collections import Counter

import ezdxf
from ezdxf import bbox as ezbbox

from .parse import (MAX_CONTAINER_DEPTH, block_footprint, collect_sheet_texts, entity_text, load_doc, unit_scale)

MAX_LAYERS = 40
MAX_BLOCKS = 30
MAX_TEXTS = 40
TYPE_NAMES = {"LWPOLYLINE": "poly", "POLYLINE": "poly", "LINE": "line", "INSERT": "insert", "TEXT": "text",
              "MTEXT": "text", "HATCH": "hatch", "ARC": "arc", "CIRCLE": "circle", "SPLINE": "spline"}


def clean(text):
    return re.sub(r"\s+", " ", re.sub(r"\\[A-Za-z][^;]*;", "", text).replace("{", "").replace("}", "")).strip()


def box_of(entity, scale):
    """[x0, y0, x1, y1] in mm for one entity, or None."""
    try:
        extents = ezbbox.extents([entity], fast=True)
    except (ezdxf.DXFError, ValueError, TypeError, AttributeError):
        return None
    if not extents.has_data:
        return None
    return [round(extents.extmin.x * scale), round(extents.extmin.y * scale),
            round(extents.extmax.x * scale), round(extents.extmax.y * scale)]


def union_box(boxes):
    boxes = [b for b in boxes if b]
    if not boxes:
        return None
    return [min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes)]


def fingerprint(inventory):
    """Same layers + block names = same drawing conventions: used to remember an interpretation."""
    import hashlib
    names = sorted(inventory["layers"]) + ["|"] + sorted(inventory["blocks"])
    return hashlib.sha1("\n".join(names).encode()).hexdigest()[:16]


def build_inventory(source):
    """source: path, bytes or a loaded ezdxf document. Returns a JSON-friendly dict."""
    doc = load_doc(source)
    scale, warnings = unit_scale(doc)
    msp = list(doc.modelspace())

    layers = {}
    for e in msp:
        kind = TYPE_NAMES.get(e.dxftype(), e.dxftype().lower())
        row = layers.setdefault(e.dxf.layer, {"n": 0, "types": Counter(), "boxes": [], "closed": 0, "open": 0, "texts": []})
        row["n"] += 1
        row["types"][kind] += 1
        row["boxes"].append(box_of(e, scale))
        if kind == "poly":
            try:
                is_closed = bool(e.closed if e.dxftype() == "LWPOLYLINE" else e.is_closed)
            except AttributeError:
                is_closed = False
            row["closed" if is_closed else "open"] += 1
        if kind == "text" and entity_text(e) and len(row["texts"]) < 3:
            row["texts"].append(clean(entity_text(e))[:40])

    layer_rows = {}
    for name, row in sorted(layers.items(), key=lambda kv: -kv[1]["n"])[:MAX_LAYERS]:
        out = {"n": row["n"], "types": dict(row["types"]), "box": union_box(row["boxes"])}
        if row["closed"] or row["open"]:
            out["closed_polylines"], out["open_polylines"] = row["closed"], row["open"]
        if row["texts"]:
            out["text_samples"] = row["texts"]
        layer_rows[name] = out

    # blocks that are placed (in the model) or hold real drawing content
    inserted = {}
    for e in msp:
        if e.dxftype() == "INSERT":
            inserted.setdefault(e.dxf.name, []).append(box_of(e, scale))
    cache, block_rows = {}, {}
    for block in doc.blocks:
        name = block.name
        if name.startswith("*") or len(block) == 0:
            continue
        kinds = Counter(TYPE_NAMES.get(e.dxftype(), e.dxftype().lower()) for e in block)
        footprint = block_footprint(doc, name, cache)
        row = {"contents": dict(kinds), "inserted": len(inserted.get(name, [])),
               "size": [round((footprint[2] - footprint[0]) * scale), round((footprint[3] - footprint[1]) * scale)] if footprint else None}
        if inserted.get(name):
            row["placed_at"] = union_box(inserted[name])
        block_rows[name] = row
    block_rows = dict(sorted(block_rows.items(), key=lambda kv: (-kv[1]["inserted"], -sum(kv[1]["contents"].values())))[:MAX_BLOCKS])

    model_texts = [f"{e.dxf.layer}: {clean(entity_text(e))[:70]}" for e in msp
                   if e.dxftype() in ("TEXT", "MTEXT") and clean(entity_text(e))]
    sheet_texts = list(dict.fromkeys(clean(t["text"])[:70] for t in collect_sheet_texts(doc) if clean(t["text"])))

    return {
        "units": {4: "mm", 5: "cm", 6: "m", 1: "inch", 2: "foot"}.get(doc.header.get("$INSUNITS", 0), "unitless (assumed mm)"),
        "box": union_box([box_of(e, scale) for e in msp]),
        "model_entities": len(msp),
        "paper_layouts": [l.name for l in doc.layouts if l.name != "Model"],
        "layers": layer_rows,
        "blocks": block_rows,
        "texts_in_model": model_texts[:MAX_TEXTS],
        "texts_on_sheet_and_in_blocks": sheet_texts[:MAX_TEXTS],
    }


def estimate_tokens(inventory):
    return len(json.dumps(inventory, separators=(",", ":"))) // 4
