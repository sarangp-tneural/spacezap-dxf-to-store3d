"""All prompt text for Claude lives here (and only here).

The parts vocabulary is NOT copied into this file: it is read from docs/parts_spec.md so the prompt,
the validator and the renderer all share one spec.
"""
import json
from pathlib import Path

SPEC_PATH = Path(__file__).with_name("parts_spec.md")      # ships inside the package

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
- role for every fixture: wall_unit (a tall unit standing against a wall), floor_unit (a free-standing display or
  table), till (the cash / payment counter where customers pay; only that one, not the shelves behind it),
  seating, storage, equipment (machines, devices), or other (mirrors, decoration). The layout rules use it.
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


ROLES_TEMPLATE = """\
You label retail fixtures. For each fixture below choose exactly one role:
wall_unit: a tall unit standing against a wall; floor_unit: a free-standing display or table;
till: the cash / payment counter where customers pay (only that one, not shelves or gift counters beside it);
seating; storage; equipment (machines, devices); other (mirrors, decoration).
Use the name, size, height and layer. Reply with the JSON only."""


def roles_message(blocks):
    """User message for the role backfill: `blocks` = [{block, display_name, height_mm, size_mm, layers, sub_brand}]."""
    return "FIXTURES:\n" + json.dumps(blocks, separators=(",", ":"))


LAYOUT_TEMPLATE = """\
You are a retail layout planner. You get a store plan (millimetres; x to the right, y up), what is fixed, the
movable fixtures, and a report from CODE saying which retail rules fail and which fixtures are involved. Propose
moves for MOVABLE fixtures so more rules pass. The code checks every move and re-scores the layout: it decides what is
kept, so you cannot make things worse by trying.

Move format (per fixture, by id): x, y = the new lower-left corner of its footprint in mm; rotate = true to swap
its width and depth (a quarter turn); facing = "+x", "-x", "+y" or "-y", the direction its front faces (leave it
out to keep it, or to turn with a rotation).

Rules for your moves:
- Only move fixtures listed under MOVABLE. Walls, columns, partitions, wall units, doors and back-of-house are fixed.
- Stay inside the store outline. Do not overlap walls, columns, partitions, doors' swing area or other fixtures
  (a move that does is rejected and reported back to you).
- Keep fixtures of one sub-brand together, keep fronts facing the customers (never a wall), and keep a clear route
  from the entrance into the store; keep the till where customers can see it from the entrance.
- Change as little as you can: a few well-chosen moves, at most 12, that fix several failing rules at once.
- If an earlier attempt was rejected or made the score worse, FEEDBACK tells you why. Learn from it.
Reply with the JSON only."""


def layout_message(scene, report, rules, movable, fixed, feedback):
    """User message for a layout proposal. `movable` / `fixed`: lists of short dicts built by optimize.py."""
    failing = [{"rule": r["title"], "message": r["message"], "items": r["items"]} for r in report["rules"] if r["passed"] is False]
    main = next((d for d in scene["doors"] if d.get("main")), None)
    parts = [
        "STORE: " + json.dumps({"size_mm": scene["size"], "outline": scene["outline"], "front_side": scene["front_side"],
                                 "main_entrance_box": main["b"] if main else None,
                                 "doors": [d["b"] for d in scene["doors"]], "columns": scene.get("columns", []),
                                 "partitions": scene.get("partitions", [])}, separators=(",", ":")),
        "FIXED fixtures (id, role, box, facing): " + json.dumps(fixed, separators=(",", ":")),
        "MOVABLE fixtures: " + json.dumps(movable, separators=(",", ":")),
        "RULE VALUES: " + json.dumps({k: {n: v for n, v in r.items() if n not in ("title", "enabled")}
                                      for k, r in rules["rules"].items()}, separators=(",", ":")),
        f"RULES PASSING NOW: {report['passed']} of {report['total']}.",
        "FAILING RULES (items = fixtures involved): " + json.dumps(failing, separators=(",", ":")),
    ]
    if feedback:
        parts.append("FEEDBACK from the code on your earlier moves:\n- " + "\n- ".join(feedback))
    parts.append("Propose moves. Reply with the JSON only.")
    return "\n\n".join(parts)


INTERPRET_TEMPLATE = """\
You read store floor plans drawn in CAD (DXF). You get an INVENTORY of one drawing: its layers (entity types, counts,
bounding box in mm, whether polylines are closed), its blocks (what they contain, how often and where they are placed),
and every text in it, including the title block on the sheet. Nothing about the drawing is assumed: the layer names,
the drawing style and even the language can be anything. Tell the code HOW TO READ it. You never output coordinates.

For every layer choose a role:
  wall, outline (the store boundary), wall_outline (one line that is both: common when the only wall is the outline),
  column, door, glass (shopfront), partition, fixture (shelves, tables, counters drawn on this layer),
  zone (a named area such as back of house), annotation (text, dimensions, hatching, title), ignore (sheet frame,
  reference or construction lines, anything that is not the store).
and how its geometry is read (read_as):
  polygon     closed shapes are the thing itself (a wall ring, a column);
  centreline  lines or open paths are the middle of something thin: the code thickens them (set thickness_mm, 150 if unsure; else 0);
  segments    loose lines that join into closed shapes;
  footprints  each closed shape is one object's outline (a fixture drawn as a rectangle).
For every block that matters choose a kind: fixture (a placed object), container (a symbol that holds a whole drawing
or many objects: open it up), door, symbol (north arrow, tick, title block), ignore.

store_layer: the layer whose largest outline is the store itself (null if unsure). Ignore the sheet frame, a copy of
the plan placed far away, and other floors.
facts: brand and store_type from titles and labels (empty string if unknown), stated_area_sqm in square metres if the
drawing states one (convert sq ft to square metres; null if none), rooms (names written inside the store, for example
Toilet, Clinic), front_side: the side of the plan with the shopfront / main door, as '-y' (bottom), '+y', '-x', '+x', or 'unknown'.
fixtures_present: true only if the model really contains placed fixtures or furniture (not just walls, columns and doors).
notes: one or two sentences on anything odd.
A layer may be listed even if empty; list every layer given. Reply with the JSON only."""


def interpret_message(inventory, problems=None, previous=None, brand_hint=None):
    parts = []
    if brand_hint:
        parts.append(f"USER BRAND HINT: {brand_hint}")
    parts.append("INVENTORY:\n" + json.dumps(inventory, separators=(",", ":")))
    if problems:
        parts.append("YOUR PREVIOUS READING WAS:\n" + json.dumps(previous, separators=(",", ":")) +
                     "\nCODE APPLIED IT AND FOUND THESE PROBLEMS. Read the drawing again and fix them:\n" +
                     "\n".join(f"- {p}" for p in problems))
    return "\n\n".join(parts)


PROGRAMME_TEMPLATE = """\
The store plan you are given has walls, columns and doors but NO fixtures: it is an empty survey. Propose what a store of
this brand and type normally holds, as a PROGRAMME. You give no coordinates: code places each item using the real
walls, doors and clearances, and drops what does not fit.

For every kind of fixture: name (short, specific, e.g. "Frame wall unit", "Billing counter", "Display island"), role
(wall_unit, floor_unit, till, seating, storage, equipment, other), count, width_mm (its long side), depth_mm, height_mm,
and placement, one of:
  wall_run:left | wall_run:right | wall_run:back | wall_run:front   units side by side along that wall (left/right as a
        customer sees them walking in from the entrance, back = the far wall, front = the shopfront wall);
  island, centre_feature   free-standing pieces in the middle, with aisles around them;
  counter:back_left | counter:back_centre | counter:back_right   the till / billing counter, in the back third;
  room:back_left | room:back_right   an enclosed room in a back corner (testing room, fitting room, stock) as one box.
Use sizes real fixtures have (wall units 400 to 600 deep, islands 600 to 1200 wide, counters 1200 to 2400 long).
Fit the amount to the floor area: do not ask for more than the floor can hold with 1200 mm aisles, and keep the
entrance and the doors clear. Follow the user's guidelines if given. A short note says what you assumed.
Reply with the JSON only."""


def programme_message(brief, guidelines=None):
    parts = ["STORE (millimetres, plan origin at the outline's lower-left corner):\n" + json.dumps(brief, separators=(",", ":"))]
    if guidelines:
        parts.append("USER GUIDELINES:\n" + guidelines)
    return "\n\n".join(parts)
