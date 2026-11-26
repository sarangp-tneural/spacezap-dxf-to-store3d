"""How to read a drawing: Claude's interpretation of the inventory, and the checks that can send it back for a second look.

An interpretation is a plain dict, always in this shape (Claude fills it in; keywords are the offline fallback):
  {"source": "claude" | "keywords",
   "layers":  {layer: {"role": ROLE, "read_as": READ_AS, "thickness_mm": int | None}},
   "blocks":  {block: "fixture" | "container" | "door" | "symbol" | "ignore"},
   "store_layer": layer that holds the store outline, or None,
   "facts": {"brand", "store_type", "stated_area_sqm", "rooms": [...], "front_side"},
   "fixtures_present": True | False | None,
   "notes": text}
It contains no coordinates: parse.py turns it into geometry, and measures everything itself.
"""
from .parse import guess_role

ROLES = ["wall", "outline", "wall_outline", "column", "door", "glass", "partition", "fixture", "zone", "annotation", "ignore"]
READ_AS = ["polygon", "centreline", "segments", "footprints"]
BLOCK_KINDS = ["fixture", "container", "door", "symbol", "ignore"]
MIN_STORE_MM, MAX_STORE_MM = 3000, 250000       # a store outside this size range is a misread, not a store


def keyword_interpretation(inventory):
    """No AI: layer roles from layer-name keywords, blocks left to the layer they sit on."""
    layers = {}
    for name, row in inventory["layers"].items():
        dominant = max(row["types"], key=row["types"].get) if row["types"] else "poly"
        layers[name] = {"role": guess_role(name, "insert" if dominant == "insert" else dominant), "read_as": None,
                        "thickness_mm": None}
    return {"source": "keywords", "layers": layers, "blocks": {}, "store_layer": None, "facts": {},
            "fixtures_present": None, "notes": ""}


def normalise(reply, inventory):
    """Claude's reply -> the interpretation dict. Unknown layers/blocks are dropped, missing ones fall back to keywords."""
    base = keyword_interpretation(inventory)
    layers = dict(base["layers"])
    for row in reply.get("layers", []):
        if row.get("layer") in inventory["layers"]:
            layers[row["layer"]] = {"role": row["role"], "read_as": row.get("read_as"), "thickness_mm": row.get("thickness_mm") or None}
    blocks = {row["block"]: row["kind"] for row in reply.get("blocks", []) if row.get("block") in inventory["blocks"]}
    store = reply.get("store_layer")
    return {"source": "claude", "layers": layers, "blocks": blocks,
            "store_layer": store if store in inventory["layers"] else None,
            "facts": reply.get("facts") or {}, "fixtures_present": reply.get("fixtures_present"),
            "notes": reply.get("notes", "")}


def check_geometry(geo, interp=None):
    """Problems that mean the drawing was probably misread (empty list = fine). Each is a short sentence that is
    sent back to Claude with the inventory when a second reading is asked for."""
    problems = []
    w, d = geo["size"]
    if not geo["walls"]:
        problems.append("no walls were found")
    if not MIN_STORE_MM <= max(w, d) <= MAX_STORE_MM or min(w, d) < MIN_STORE_MM / 3:
        problems.append(f"the store outline is {w} x {d} mm, which is not a plausible store: wrong outline layer or units")
    big = [i for i in geo["items"] if (i["b"][2] - i["b"][0]) * (i["b"][3] - i["b"][1]) > 0.4 * w * d]
    if big:
        problems.append(f"{len(big)} fixture(s) cover more than 40% of the store (block {big[0]['block']!r}): "
                        f"a whole drawing packed in one block? mark it as a container")
    if interp and interp.get("fixtures_present") and not geo["items"]:
        problems.append("you said fixtures are present but none were read: check which layers or blocks are fixtures")
    return problems


def describe_problems(problems):
    return "\n".join(f"- {p}" for p in problems)
