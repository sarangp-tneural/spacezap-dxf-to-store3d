"""All prompt text for Claude lives here (and only here).

The parts vocabulary is NOT copied into this file: it is read from docs/parts_spec.md so the prompt,
the validator and the renderer all share one spec.
"""
import json
from pathlib import Path

# repo layout: <root>/docs/parts_spec.md and <root>/backend/store3d/prompts.py
SPEC_PATH = Path(__file__).resolve().parents[2] / "docs" / "parts_spec.md"

ROLES = ["wall", "partition", "column", "glass", "door", "outline", "zone", "fixture", "ignore"]

SYSTEM_TEMPLATE = """\
You are a retail store designer. You turn a 2D CAD plan of a store into a 3D design.

You receive a DIGEST of the plan (layers, block names with footprint sizes, where each fixture stands,
the shopfront side, any text). Exact geometry is handled by code. YOUR job is the meaning and the design:
what kind of store this is, which brand, the theme colours, what each layer is, what each fixture is,
and how to build every fixture in 3D from simple parts.

Each request names a TASK:
- TASK GLOBAL: the store-level design (store type, brand, sub-brands, theme, layer roles, zones, entity fixes).
  Do not design fixtures in this task.
- TASK FIXTURES: design only the fixture blocks named in the request, using the store summary it gives you.
The reply format is fixed by a schema; follow the task you are given.

Rules
- Never output world coordinates, file names or code. Fixture parts use only the fractions and millimetre
  sizes described in the PARTS SPEC below.
- Infer the brand and sub-brands from block names, layer names and any text. Layer names such as
  "3. COLLECTION NAME" often name a sub-brand or product range. If you are unsure, still give your best
  answer, lower `brand.confidence`, and say what you guessed in `assumptions`.
- If BRAND GUIDELINES are provided in the user message, follow them over your general knowledge.
- layer_roles: give one entry for EVERY layer in digest.layers. Allowed roles: {roles}.
  The digest shows our keyword guess for each layer in `guess`; correct it when it is wrong.
  "outline" is the store boundary; reference frames, hatches, dimension marks and sheet borders are "ignore".
- TASK FIXTURES: design exactly the blocks named in the request (doors are drawn by code and never appear).
  Each key must match the block name exactly.
  Decide what each block is from its name, its footprint (`size` = width x depth in mm), the layers it is on,
  and where it stands (`against_wall` in digest.entities). Cryptic names ("92.52", "rr") are guessed from
  size and layer: add a line to `assumptions`.
- sub_brand for a fixture must be one of your `sub_brands`, or null.
- entity_fixes: only for placements where the default facing is wrong, or to mark the main entrance door
  (`main_door: true` on one door id from digest.doors). Use ids from digest.entities / digest.doors.
  `facing` is "+x", "-x", "+y" or "-y": the direction the front of the fixture faces.
- theme: colours as #rrggbb. wall_height_mm 2400-4000 typical; glass_height_mm up to wall height.
  front_text is the sign text for the shopfront.
- zones: one entry per zone layer in digest.zones (e.g. a back-of-house area): a friendly label and a floor colour.
- Every named block gets real `parts`: at least 3 for a normal fixture. Never abbreviate or skip a block because it looks like another one
  (write each out; you may reuse the same parts). Use the store summary so sub-brands and colours agree
  with the rest of the store.
- Be concise: 3-8 parts per fixture. Use the simple shapes unless another clearly looks better.

PARTS SPEC (shared with the renderer; follow it exactly)
=========================================================
{spec}

Wire format: the reply is JSON in a fixed schema. Where the spec shows a JSON object keyed by name
(layers, blocks, zones, sub-brand colours) the reply uses a list of entries that carry the name in a field.
"""


def system_prompt():
    spec = SPEC_PATH.read_text(encoding="utf-8")
    return SYSTEM_TEMPLATE.format(roles=", ".join(ROLES), spec=spec)


def fixture_blocks(digest):
    """The blocks Claude must design: every block in the digest except doors (code draws doors)."""
    door_blocks = {row[2] for row in digest.get("doors", [])}
    return [b for b in digest.get("blocks", {}) if b not in door_blocks]


def digest_text(digest):
    return "DIGEST of the store plan (JSON):\n" + json.dumps(digest, separators=(",", ":"))


def extras(brand_hint, guidelines):
    parts = []
    if brand_hint:
        parts.append(f"BRAND HINT (from the user): {brand_hint}")
    if guidelines:
        parts.append("BRAND GUIDELINES (follow these over your general knowledge):\n" + guidelines.strip())
    return parts


def global_message(digest, brand_hint=None, guidelines=None):
    """User message for TASK GLOBAL."""
    parts = extras(brand_hint, guidelines) + [digest_text(digest)]
    parts.append("TASK GLOBAL. Give the store-level design only (no fixtures): store_type, brand, sub_brands, theme, "
                 "layer_roles (every layer), zones, entity_fixes (mark the main entrance door), assumptions. "
                 "Reply with the JSON only.")
    return "\n\n".join(parts)


def store_summary(design):
    """What the FIXTURES calls need to know about the store-level design (a v3-shaped dict), as short JSON."""
    return json.dumps({"store_type": design["store_type"], "brand": design["brand"]["name"],
                       "sub_brands": design["sub_brands"], "sub_brand_colors": design["theme"]["sub_brand_colors"],
                       "wall_height_mm": design["theme"]["wall_height_mm"]})


def fixtures_message(digest, design, blocks, brand_hint=None, guidelines=None):
    """User message for TASK FIXTURES: design exactly `blocks`."""
    parts = extras(brand_hint, guidelines) + [digest_text(digest), "STORE SUMMARY (decided already): " + store_summary(design)]
    parts.append(f"TASK FIXTURES. Design exactly these {len(blocks)} fixture blocks, each with real parts: "
                 + json.dumps(blocks) + ". Reply with the JSON only.")
    return "\n\n".join(parts)


REVIEW_TEMPLATE = """\
You are a retail store designer reviewing 3D renders of a store that was generated from a JSON design.
You see screenshots (iso, plan, front, walk-through) and the fixture designs that produced them.

Go through the views and check, one by one:
1. Wall units, shelving and signs must face INTO the room. Anything whose shelves, display or sign faces a wall
   is wrong. The list "FRONT BLOCKED BY A WALL" below comes from a code check: treat each id as a strong
   suspect, look at it in the views, and fix its facing (facing_fixes) when the render confirms it.
2. A fixture's parts must sit sensibly: nothing floating, nothing sticking out, a sign on the customer side
   (high `v`), proportions believable for what the fixture is named.
3. Text readable and on the front; counters and tables low and open; nothing blocking the entrance.
4. Colours agree with the sub-brand of the fixture and the rest of the store.
If everything passes, answer verdict "ok" with no fixes. Do not redesign what looks fine, and do not nitpick
style, but DO report anything that fails a check above.

You can fix two things (never positions or sizes of the footprint):
- fixture_fixes: replace a fixture's whole design for one block (same format and rules as the PARTS SPEC).
  The new design applies to every placement of that block. At most 6 fixes.
- facing_fixes: change which way one placed item faces ("+x", "-x", "+y", "-y"), by item id.
Each problem names the view where you saw it and, if it is about one fixture, its block.

PARTS SPEC (the renderer draws exactly this)
============================================
{spec}
"""


def review_system_prompt():
    return REVIEW_TEMPLATE.format(spec=SPEC_PATH.read_text(encoding="utf-8"))


def review_text(scene, blocked=()):
    """The text half of the review request: what is in the store, compactly."""
    designs = {b: {"display_name": d["display_name"], "sub_brand": d["sub_brand"], "height_mm": d["height_mm"],
                   "parts": d["parts"]} for b, d in scene["fixture_designs"].items()}
    items = [[i["id"], i["block"], i["f"], i["b"]] for i in scene["items"]]
    return "\n\n".join([
        "STORE: " + json.dumps({"store_type": scene["store_type"], "brand": scene["brand"]["name"],
                                 "sub_brands": scene["sub_brands"], "size_mm": scene["size"],
                                 "front_side": scene["front_side"]}),
        "FIXTURE DESIGNS (by block): " + json.dumps(designs, separators=(",", ":")),
        "PLACED ITEMS [id, block, facing, footprint bbox mm]: " + json.dumps(items, separators=(",", ":")),
        "FRONT BLOCKED BY A WALL (code check, ids): " + json.dumps(list(blocked)),
        "The images above are, in order: " + ", ".join("view " + v for v in scene.get("_views", [])) + ". Review them."])
