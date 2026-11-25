# Parts spec — how a fixture is described in 3D

This is the **single contract** between three things:
the Claude prompt (`prompts.py`), the validator (`validate.py`) and the renderer (`parts.js`).
It is Section 2.2 of the roadmap (v3), written out in full. If this file and the code disagree,
this file wins and the code is fixed.

Claude never outputs world coordinates. It describes each fixture (one design per **block name**)
as a short list of simple parts, positioned with **fractions of the fixture's footprint**
plus a few millimetre sizes. Code does the placing, rotating and drawing.

**Claude does the thinking:** it works out what each block is, how it faces, and how to build it,
from the digest (block names, layers, sizes, which side touches a wall). Code only draws the result.

---

## 1. A fixture design

```json
"titan_frames_full": {
  "display_name": "Titan frames wall unit",
  "sub_brand": "TITAN",
  "height_mm": 2400,
  "parts": [ ...see section 3... ]
}
```

| Field | Type | Rules |
|---|---|---|
| `display_name` | string | Human name shown on click. 1–40 chars. |
| `role` | string | One of `wall_unit`, `floor_unit`, `till`, `seating`, `storage`, `equipment`, `other`. Used by the layout rules (Phase 6); the renderer ignores it. Optional in older cached designs. |
| `sub_brand` | string or null | One of the `sub_brands` Claude returned, or null. Decides the `brand` material colour. |
| `height_mm` | number | Overall height. 300–3500. No part may rise above it. |
| `parts` | list | 1–12 parts. |

A block with no valid design is drawn as a **labelled box**: one white box the size of its footprint
and `height_mm` (900 mm if unknown), with the block name as its label.

---

## 2. Local frame (`u`, `v`, `z`)

Each fixture has a rectangular footprint on the floor. Parts are positioned in its local frame:

- `u` runs **along its length**, 0 → 1.
- `v` runs from its **back** (against a wall or partition) to its **front** (customer side), 0 → 1.
- `z` is height in **mm** above the floor.

Which way the fixture faces is the item's facing `f` (`"+x"`, `"-x"`, `"+y"`, `"-y"`) in `scene.json`:
`v` runs in the direction of `f`, and `u` runs along the footprint side perpendicular to it.
Code sets `f` by default (the opposite side from the wall it stands against); **Claude corrects it**
per placement with `entity_fixes` (`{"id": "e40", "facing": "+x"}`) when the default is wrong.

The direction of `u` follows the facing, seen from above (plan view): `u` runs clockwise-perpendicular to `f`.
Facing `+y` gives `u` toward `+x`; `-y` gives `-x`; `+x` gives `-y`; `-x` gives `+y`. A text panel's text is drawn
so it reads normally for a customer standing in front of it.

Claude designs each block for the way it is usually placed. The renderer stretches the fractions
over each placed footprint, so a 0.5 fraction is always the middle.

---

## 3. Shapes

All ranges are `[from, to]` with `from < to`. Fractions are between 0 and 1. `z` is in mm.

### `box` — solid block
| Field | Meaning |
|---|---|
| `u`, `v` | `[from, to]` fractions |
| `z` | `[bottom, top]` mm |
| `material` | see section 4 |

### `cylinder` — round post, seat, basin, stool
| Field | Meaning |
|---|---|
| `u`, `v` | **centre**, fractions |
| `r_mm` | radius, 10 – half of the smaller footprint side (larger values are clamped, with a warning) |
| `z` | `[bottom, top]` mm |
| `material` | |

### `shelves` — repeated thin shelves
| Field | Meaning |
|---|---|
| `u`, `v` | `[from, to]` fractions, the shelf area |
| `z` | `[lowest shelf, highest shelf]` mm |
| `step_mm` | gap between shelves, 50 or more. At most 20 shelves; more are dropped with a warning |
| `material` | |

Each shelf is a 20 mm thick board, drawn at `z[0]`, `z[0] + step_mm`, … up to `z[1]`.

### `text_panel` — flat sign, faces the front
| Field | Meaning |
|---|---|
| `u` | `[from, to]` fractions, the width of the panel |
| `v` | `[from, to]` fractions; use `[1, 1]` for a panel on the front face |
| `z` | `[bottom, top]` mm |
| `text` | 1–24 characters |
| `material` | panel background. Text colour (black or white) is chosen by the renderer for contrast |

The panel is 10 mm thick and shows `text` once, centred, facing the front (+`v`).

### `wedge` — block with a sloping top (slanted display, ramp, angled counter top)
| Field | Meaning |
|---|---|
| `u`, `v` | `[from, to]` fractions |
| `z` | `[bottom, top]` mm; `top` is the height at the **high** edge |
| `low_side` | which edge is low: `"front"`, `"back"`, `"left"` or `"right"` (`front` = +`v`, `left` = low `u`) |
| `low_mm` | height of the **low** edge, from `z[0]` + 10 up to `z[1]` |
| `material` | |

### `sphere` — ball, globe, round light
| Field | Meaning |
|---|---|
| `u`, `v` | **centre**, fractions |
| `z` | **centre height**, a single number in mm |
| `r_mm` | radius, 10 – half of the smaller footprint side (clamped, with a warning) |
| `material` | |

### `ring` — hollow cylinder (basin, planter, round frame, drum stool)
| Field | Meaning |
|---|---|
| `u`, `v` | **centre**, fractions |
| `r_mm` | outer radius, 20 – half of the smaller footprint side (clamped, with a warning) |
| `thickness_mm` | wall thickness, 5 up to `r_mm` − 5 |
| `z` | `[bottom, top]` mm |
| `material` | |

Open on top and bottom. Put a `cylinder` inside for a base or a liquid surface.

### `prism` — any flat outline, extruded upwards (L-shaped or angled counter, hexagonal table)
| Field | Meaning |
|---|---|
| `points` | 3–12 `[u, v]` fractions, in order around the outline. The outline must not cross itself |
| `z` | `[bottom, top]` mm |
| `material` | |

---

## 4. Materials

| Name | Look |
|---|---|
| `brand` | the fixture's `sub_brand` colour from `theme.sub_brand_colors`; `dark` if the fixture has no sub-brand |
| `white` | off-white, matte |
| `dark` | near-black, matte |
| `wood` | warm mid-brown |
| `steel` | light grey, slightly shiny |
| `glass` | transparent (about 35 % opaque), light blue-grey |
| `mirror` | bright, glossy |
| `light` | emissive off-white (lit signs and light boxes) |
| `#rrggbb` | any hex colour |

Unknown material names are replaced with `white` and a warning.

---

## 5. Validation (what `validate.py` enforces)

| Rule | If broken |
|---|---|
| shape is one of `box`, `cylinder`, `shelves`, `text_panel`, `wedge`, `sphere`, `ring`, `prism` | part dropped, warning |
| `prism` has 3–12 points and a non-crossing outline; `wedge` has a valid `low_side` and `low_mm`; `ring` thickness is smaller than its radius | part dropped, warning |
| fractions inside 0–1, ranges ascending | clamped / swapped, warning |
| `height_mm` 300–3500 | otherwise → labelled box |
| a part rises above `height_mm` | `height_mm` is raised to the highest part (max 3500), warning |
| `z` missing on a part | the part gets the full height `[0, height_mm]`, warning |
| `z` outside 0 to `height_mm` (after the raise above) | clamped, warning |
| 1–12 parts, at least one survives | otherwise → labelled box |
| design key matches a block name in the digest | ignored, warning |
| `entity_fixes` id exists and `facing` is one of the four values | ignored, warning |

Nothing in this list may crash the pipeline.

---

## 6. Writing guidance for the prompt

Claude should:
- Prefer the simple shapes (`box`, `cylinder`, `shelves`, `text_panel`). Use `wedge`, `sphere`, `ring` or `prism` only where they clearly look better (slanted displays, round tables, basins, L-shaped counters).
- Build each fixture from **3–8 parts**: a base or plinth, the main body, and one or two details (shelves, a sign, a top).
- Use the footprint proportions it was given (`size`), the layer name (often a collection or sub-brand) and the block name to decide what the fixture is.
- Keep parts inside the footprint and at or below `height_mm`.
- Make wall-hung units shallow against the back (`v` near 0) and tall; make counters and tables low and open.
- Use `brand` for panels, headers and signs; `white`, `wood`, `steel` or `glass` for bodies and shelves.
- Check each placement's `against_wall` side and rotation; if the default facing looks wrong, correct it in `entity_fixes`.
- When a block is cryptic (`92.52`, `rr`), guess from size and layer and add a line to `assumptions`.

---

## 7. Examples

**Wall unit** (tall shallow unit against a wall, 1200 × 400 footprint):
```json
{"display_name": "Wall display unit", "sub_brand": "TITAN", "height_mm": 2400,
 "parts": [
  {"shape": "box", "u": [0, 1], "v": [0, 0.1], "z": [0, 2400], "material": "white"},
  {"shape": "box", "u": [0, 1], "v": [0, 1], "z": [0, 110], "material": "dark"},
  {"shape": "shelves", "u": [0.02, 0.98], "v": [0.1, 0.9], "z": [900, 2000], "step_mm": 300, "material": "glass"},
  {"shape": "text_panel", "u": [0.05, 0.95], "v": [1, 1], "z": [2100, 2380], "text": "TITAN", "material": "brand"}
 ]}
```

**Cash counter** (1200 × 725 footprint, low, with a top):
```json
{"display_name": "Cash counter", "sub_brand": null, "height_mm": 1060,
 "parts": [
  {"shape": "box", "u": [0, 1], "v": [0, 1], "z": [0, 1000], "material": "brand"},
  {"shape": "box", "u": [0, 1], "v": [0, 1], "z": [1000, 1060], "material": "wood"},
  {"shape": "box", "u": [0.7, 0.95], "v": [0.2, 0.5], "z": [1060, 1300], "material": "dark"}
 ]}
```

**Slanted display with a basin-style planter** (900 × 600 footprint):
```json
{"display_name": "Slanted display", "sub_brand": null, "height_mm": 1100,
 "parts": [
  {"shape": "box", "u": [0, 1], "v": [0, 1], "z": [0, 500], "material": "white"},
  {"shape": "wedge", "u": [0, 1], "v": [0, 1], "z": [500, 1100], "low_side": "front", "low_mm": 800, "material": "glass"},
  {"shape": "ring", "u": 0.85, "v": 0.2, "r_mm": 120, "thickness_mm": 15, "z": [500, 700], "material": "steel"}
 ]}
```

**Round stool** (450 × 450 footprint):
```json
{"display_name": "Stool", "sub_brand": null, "height_mm": 450,
 "parts": [
  {"shape": "cylinder", "u": 0.5, "v": 0.5, "r_mm": 40, "z": [0, 400], "material": "steel"},
  {"shape": "cylinder", "u": 0.5, "v": 0.5, "r_mm": 200, "z": [400, 450], "material": "dark"}
 ]}
```

---

## 8. Not supported yet (on purpose)

Curved walls, rotated parts (all parts are axis-aligned in `u`/`v`; use `prism` for angled outlines), textures and images, logos,
doors that open, people, lighting design. If a fixture needs one of these, Claude approximates
with boxes and says so in `assumptions`.
