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
- fixtures: give one entry per block listed in digest.blocks, EXCEPT blocks that are doors (they appear in
  digest.doors; code draws doors). `block` must match the digest name exactly.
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


def user_message(digest, brand_hint=None, guidelines=None):
    parts = []
    if brand_hint:
        parts.append(f"BRAND HINT (from the user): {brand_hint}")
    if guidelines:
        parts.append("BRAND GUIDELINES (follow these over your general knowledge):\n" + guidelines.strip())
    parts.append("DIGEST of the store plan (JSON):\n" + json.dumps(digest, separators=(",", ":")))
    parts.append("Design this store. Reply with the JSON design only.")
    return "\n\n".join(parts)
