"""Step 4: check Claude's design against docs/parts_spec.md (code only, never crashes).

validate_design(design, digest) -> (clean_design, warnings)

Rules of thumb:
  * Fix what can be fixed (clamp, swap, trim) and add a warning.
  * Drop a part we cannot repair; if a fixture ends up with no parts, it becomes a labelled box.
  * Keep only the fields each shape uses: Claude often fills the others with junk.
"""
import re
from typing import List, Literal, Optional

from pydantic import BaseModel
from shapely.geometry import Polygon

SHAPES = ("box", "cylinder", "shelves", "text_panel", "wedge", "sphere", "ring", "prism")
NAMED_MATERIALS = ("brand", "white", "dark", "wood", "steel", "glass", "mirror", "light")
ROLES = ("wall", "partition", "column", "glass", "door", "outline", "zone", "fixture", "ignore")
FACINGS = ("+x", "-x", "+y", "-y")
HEX = re.compile(r"^#[0-9a-fA-F]{6}$")

MIN_H, MAX_H = 300, 3500
MAX_PARTS, MAX_SHELVES = 12, 20
UNKNOWN_HEIGHT = 900
GREY = "#888888"
FIXTURE_ROLES = ("wall_unit", "floor_unit", "till", "seating", "storage", "equipment", "other")


# --------------------------------------------------------------------------- output models

class Part(BaseModel):
    shape: Literal[SHAPES]
    material: str
    u: Optional[List[float]] = None          # range [a, b], or [centre] for cylinder / sphere / ring
    v: Optional[List[float]] = None
    z: Optional[List[float]] = None          # range [bottom, top], or [centre] for sphere
    r_mm: Optional[float] = None
    step_mm: Optional[float] = None
    thickness_mm: Optional[float] = None
    low_mm: Optional[float] = None
    low_side: Optional[str] = None
    text: Optional[str] = None
    points: Optional[List[List[float]]] = None


class Fixture(BaseModel):
    display_name: str
    role: Optional[str] = None                # wall_unit, floor_unit, till, ... (used by the layout rules)
    sub_brand: Optional[str]
    height_mm: float
    parts: List[Part]
    fallback: bool = False                   # True = labelled box, the renderer shows the block name


# --------------------------------------------------------------------------- small helpers

def as_number(x):
    """A number from a number, a one-item list, or the middle of a range. None if impossible."""
    if isinstance(x, bool):
        return None
    if isinstance(x, (int, float)):
        return float(x)
    if isinstance(x, (list, tuple)) and x and all(isinstance(i, (int, float)) and not isinstance(i, bool) for i in x):
        return (min(x) + max(x)) / 2
    return None


def as_range(x):
    """[a, b] from a two-item list, swapped if reversed. None if impossible."""
    if isinstance(x, (list, tuple)) and len(x) == 2 and all(isinstance(i, (int, float)) and not isinstance(i, bool) for i in x):
        return [float(min(x)), float(max(x))]
    return None


def clamp(x, lo, hi):
    return max(lo, min(hi, x))


def is_hex(c):
    return isinstance(c, str) and bool(HEX.match(c))


def clean_color(c, default, note, warnings):
    if is_hex(c):
        return c.lower()
    warnings.append(f"{note}: {c!r} is not #rrggbb, using {default}")
    return default


def clean_material(m, where, warnings):
    if m in NAMED_MATERIALS:
        return m
    if is_hex(m):
        return m.lower()
    warnings.append(f"{where}: unknown material {m!r}, using white")
    return "white"


# --------------------------------------------------------------------------- one part

def fraction_range(raw, where, name, warnings, allow_flat=False):
    """A [from, to] range of fractions, clamped to 0-1. None (with warning) if unusable."""
    r = as_range(raw)
    if r is None:
        warnings.append(f"{where}: {name} must be [from, to]; part dropped")
        return None
    clamped = [clamp(r[0], 0, 1), clamp(r[1], 0, 1)]
    if clamped != r:
        warnings.append(f"{where}: {name} clamped to 0-1")
    if clamped[0] == clamped[1] and not allow_flat:
        warnings.append(f"{where}: {name} has no width; part dropped")
        return None
    return clamped


def fraction_point(raw, where, name, warnings):
    n = as_number(raw)
    if n is None:
        warnings.append(f"{where}: {name} must be a number; part dropped")
        return None
    return clamp(n, 0, 1)


def z_range(raw, height, where, warnings, allow_flat=False):
    if raw is None:                        # Claude left z out: assume the full height of the fixture
        warnings.append(f"{where}: z missing, using the full height 0-{height:g} mm")
        return [0.0, float(height)]
    r = as_range(raw)
    if r is None:
        warnings.append(f"{where}: z must be [bottom, top] in mm; part dropped")
        return None
    clamped = [clamp(r[0], 0, height), clamp(r[1], 0, height)]
    if clamped != r:
        warnings.append(f"{where}: z clamped to 0-{height:g} mm")
    if clamped[0] == clamped[1] and not allow_flat:
        warnings.append(f"{where}: z has no height; part dropped")
        return None
    return clamped


def clean_part(p, height, size, where, warnings):
    """Return a cleaned part dict, or None if it cannot be repaired. `size` = footprint [w, d] mm."""
    if not isinstance(p, dict):
        warnings.append(f"{where}: part is not an object; dropped")
        return None
    shape = p.get("shape")
    if shape not in SHAPES:
        warnings.append(f"{where}: unknown shape {shape!r}; part dropped")
        return None
    where = f"{where} {shape}"
    out = {"shape": shape, "material": clean_material(p.get("material"), where, warnings)}
    half_min = max(min(size) / 2, 1)

    def radius(lo):
        r = as_number(p.get("r_mm"))
        if r is None:
            warnings.append(f"{where}: r_mm missing; part dropped")
            return None
        if r < lo or r > half_min:
            warnings.append(f"{where}: r_mm {r:g} clamped to {lo}-{half_min:g}")
        return clamp(r, lo, max(lo, half_min))

    if shape in ("box", "wedge", "shelves", "text_panel"):
        u = fraction_range(p.get("u"), where, "u", warnings)
        if shape == "text_panel":
            v_raw = p.get("v")                      # a single number means a flat panel at that depth
            if isinstance(v_raw, (int, float)) and not isinstance(v_raw, bool):
                v_raw = [v_raw, v_raw]
            v = fraction_range(v_raw, where, "v", warnings, allow_flat=True)
        else:
            v = fraction_range(p.get("v"), where, "v", warnings)
        z = z_range(p.get("z"), height, where, warnings, allow_flat=(shape == "shelves"))
        if u is None or v is None or z is None:
            return None
        out.update(u=u, v=v, z=z)
        if shape == "shelves":
            step = as_number(p.get("step_mm"))
            if step is None or step < 50:
                warnings.append(f"{where}: step_mm {step!r} replaced by 50")
                step = 50.0
            if (z[1] - z[0]) / step + 1 > MAX_SHELVES:
                z[1] = z[0] + step * (MAX_SHELVES - 1)
                warnings.append(f"{where}: more than {MAX_SHELVES} shelves; extra ones dropped")
            out["step_mm"] = step
        if shape == "text_panel":
            text = p.get("text")
            if not isinstance(text, str) or not text.strip():
                warnings.append(f"{where}: empty text; part dropped")
                return None
            out["text"] = text.strip()[:24]
        if shape == "wedge":
            side, low = p.get("low_side"), as_number(p.get("low_mm"))
            if side not in ("front", "back", "left", "right") or low is None:
                warnings.append(f"{where}: needs low_side and low_mm; part dropped")
                return None
            out.update(low_side=side, low_mm=clamp(low, z[0] + 10, z[1]))
        return out

    if shape in ("cylinder", "ring"):
        u, v = fraction_point(p.get("u"), where, "u", warnings), fraction_point(p.get("v"), where, "v", warnings)
        z = z_range(p.get("z"), height, where, warnings)
        r = radius(10 if shape == "cylinder" else 20)
        if None in (u, v, z, r):
            return None
        out.update(u=[u], v=[v], z=z, r_mm=r)
        if shape == "ring":
            t = as_number(p.get("thickness_mm"))
            if t is None:
                warnings.append(f"{where}: thickness_mm missing; part dropped")
                return None
            out["thickness_mm"] = clamp(t, 5, max(5, r - 5))
        return out

    if shape == "sphere":
        u, v = fraction_point(p.get("u"), where, "u", warnings), fraction_point(p.get("v"), where, "v", warnings)
        zc, r = as_number(p.get("z")), radius(10)
        if None in (u, v, zc, r):
            return None
        out.update(u=[u], v=[v], z=[clamp(zc, 0, height)], r_mm=r)
        return out

    # prism
    pts = p.get("points")
    ok = (isinstance(pts, list) and 3 <= len(pts) <= 12
          and all(isinstance(q, (list, tuple)) and len(q) == 2 and all(isinstance(i, (int, float)) for i in q) for q in pts))
    if not ok:
        warnings.append(f"{where}: points must be 3-12 [u, v] pairs; part dropped")
        return None
    pts = [[clamp(q[0], 0, 1), clamp(q[1], 0, 1)] for q in pts]
    if not Polygon(pts).is_valid or Polygon(pts).area == 0:
        warnings.append(f"{where}: outline crosses itself or is flat; part dropped")
        return None
    z = z_range(p.get("z"), height, where, warnings)
    if z is None:
        return None
    out.update(points=pts, z=z)
    return out


# --------------------------------------------------------------------------- one fixture

def fixture_dict(fixture):
    """Fixture model -> plain dict. A part keeps only the fields it uses; sub_brand stays (may be null)."""
    d = fixture.model_dump()
    d["parts"] = [p.model_dump(exclude_none=True) for p in fixture.parts]
    return d


def labelled_box(block, height=UNKNOWN_HEIGHT, name=None, sub_brand=None, role=None):
    return fixture_dict(Fixture(display_name=name or block, role=role, sub_brand=sub_brand, height_mm=height, fallback=True,
                                parts=[Part(shape="box", material="white", u=[0, 1], v=[0, 1], z=[0, height])]))


def clean_fixture(block, f, sub_brands, size, warnings):
    where = f"fixture {block!r}"
    if not isinstance(f, dict):
        warnings.append(f"{where}: no usable design; labelled box")
        return labelled_box(block)

    name = f.get("display_name")
    name = name.strip()[:40] if isinstance(name, str) and name.strip() else block
    sub = f.get("sub_brand")
    if sub is not None and sub not in sub_brands:
        warnings.append(f"{where}: sub_brand {sub!r} is not in sub_brands; set to none")
        sub = None

    role = f.get("role") if f.get("role") in FIXTURE_ROLES else None     # an unknown role is simply "not set"
    height = as_number(f.get("height_mm"))
    if height is None or not MIN_H <= height <= MAX_H:
        warnings.append(f"{where}: height_mm {f.get('height_mm')!r} outside {MIN_H}-{MAX_H}; labelled box")
        return labelled_box(block, name=name, sub_brand=sub, role=role)

    raw_parts = f.get("parts") if isinstance(f.get("parts"), list) else []
    if len(raw_parts) > MAX_PARTS:
        warnings.append(f"{where}: {len(raw_parts)} parts; only the first {MAX_PARTS} kept")
        raw_parts = raw_parts[:MAX_PARTS]
    # If a part rises above the declared height, trust the parts: raise height_mm to match (max 3500).
    tops = [max(as_range(p.get("z")) or [0]) for p in raw_parts if isinstance(p, dict) and p.get("shape") != "sphere"]
    if tops and max(tops) > height:
        new_h = min(float(MAX_H), max(tops))
        warnings.append(f"{where}: parts reach {max(tops):g} mm; height_mm raised from {height:g} to {new_h:g}")
        height = new_h
    parts = [c for c in (clean_part(p, height, size, where, warnings) for p in raw_parts) if c]
    if not parts:
        warnings.append(f"{where}: no valid parts; labelled box")
        return labelled_box(block, height=height, name=name, sub_brand=sub, role=role)
    return fixture_dict(Fixture(display_name=name, role=role, sub_brand=sub, height_mm=height, parts=[Part(**c) for c in parts]))


# --------------------------------------------------------------------------- whole design

def validate_design(design, digest):
    """Return (clean design, warnings). `digest` supplies the names Claude is allowed to use."""
    warnings = []
    design = design if isinstance(design, dict) else {}

    brand = design.get("brand") if isinstance(design.get("brand"), dict) else {}
    conf = as_number(brand.get("confidence"))
    clean_brand = {"id": str(brand.get("id") or "unknown")[:40], "name": str(brand.get("name") or "Unknown")[:60],
                   "confidence": clamp(conf, 0, 1) if conf is not None else 0.0}

    sub_brands = []
    for s in design.get("sub_brands") if isinstance(design.get("sub_brands"), list) else []:
        if isinstance(s, str) and s.strip() and s not in sub_brands:
            sub_brands.append(s.strip())

    theme = design.get("theme") if isinstance(design.get("theme"), dict) else {}
    mats = theme.get("materials") if isinstance(theme.get("materials"), dict) else {}
    colors = theme.get("sub_brand_colors") if isinstance(theme.get("sub_brand_colors"), dict) else {}
    wall_h = as_number(theme.get("wall_height_mm"))
    if wall_h is None or not 2000 <= wall_h <= 6000:
        warnings.append(f"theme: wall_height_mm {theme.get('wall_height_mm')!r} not usable, using 3000")
        wall_h = 3000.0
    glass_h = as_number(theme.get("glass_height_mm"))
    if glass_h is None or not 0 < glass_h <= wall_h:
        glass_h = min(2700.0, wall_h)
    signage = theme.get("signage") if isinstance(theme.get("signage"), dict) else {}
    clean_theme = {
        "sub_brand_colors": {s: clean_color(colors.get(s), GREY, f"theme colour for {s!r}", warnings) for s in sub_brands},
        "wall_height_mm": wall_h, "glass_height_mm": glass_h,
        "materials": {"wall": clean_color(mats.get("wall"), "#f4f2ed", "theme wall colour", warnings),
                      "floor": clean_color(mats.get("floor"), "#dcc6a4", "theme floor colour", warnings)},
        "signage": {"front_text": str(signage.get("front_text") or "")[:40]},
    }

    # layer roles: every digest layer gets a valid role (fall back to our keyword guess)
    roles_in = design.get("layer_roles") if isinstance(design.get("layer_roles"), dict) else {}
    roles = {}
    for layer, info in digest["layers"].items():
        r = roles_in.get(layer)
        if r not in ROLES:
            if r is not None:
                warnings.append(f"layer {layer!r}: unknown role {r!r}, using keyword guess")
            r = info["guess"]
        roles[layer] = r
    for layer in roles_in:
        if layer not in digest["layers"]:
            warnings.append(f"layer_roles: {layer!r} is not a layer in this plan; ignored")

    zones_in = design.get("zones") if isinstance(design.get("zones"), dict) else {}
    zones = {}
    for name in digest["zones"]:
        z = zones_in.get(name) if isinstance(zones_in.get(name), dict) else {}
        zones[name] = {"label": str(z.get("label") or name)[:40],
                       "floor": clean_color(z.get("floor"), "#d8d4cc", f"zone {name!r} floor", warnings)}

    # fixtures: one per fixture block in the digest; doors are drawn by code
    door_blocks = {row[2] for row in digest["doors"]}
    fixtures_in = design.get("fixtures") if isinstance(design.get("fixtures"), dict) else {}
    fixtures = {}
    for block, info in digest["blocks"].items():
        if block in door_blocks:
            continue
        fixtures[block] = clean_fixture(block, fixtures_in.get(block), sub_brands, info["size"], warnings)
    for block in fixtures_in:
        if block not in digest["blocks"] or block in door_blocks:
            warnings.append(f"fixtures: {block!r} is not a fixture block in this plan; ignored")

    # entity fixes: known ids only, facing from the four values, main_door only on doors
    entity_ids = {row[0] for row in digest["entities"]}
    door_ids = {row[0] for row in digest["doors"]}
    fixes = []
    for fx in design.get("entity_fixes") if isinstance(design.get("entity_fixes"), list) else []:
        if not isinstance(fx, dict) or fx.get("id") not in entity_ids | door_ids:
            warnings.append(f"entity_fixes: unknown id {fx.get('id') if isinstance(fx, dict) else fx!r}; ignored")
            continue
        out = {"id": fx["id"]}
        if fx.get("facing") in FACINGS:
            out["facing"] = fx["facing"]
        elif fx.get("facing") is not None:
            warnings.append(f"entity_fixes {fx['id']}: facing {fx.get('facing')!r} ignored")
        if fx.get("main_door") is True:
            if fx["id"] in door_ids:
                out["main_door"] = True
            else:
                warnings.append(f"entity_fixes {fx['id']}: main_door on a non-door ignored")
        if len(out) > 1:
            fixes.append(out)

    assumptions = [str(a)[:300] for a in design.get("assumptions", []) if isinstance(a, str)][:20] \
        if isinstance(design.get("assumptions"), list) else []

    fallbacks = sum(1 for f in fixtures.values() if f.get("fallback"))
    if fallbacks:
        warnings.append(f"{fallbacks} fixture(s) rendered as labelled boxes")

    return {
        "store_type": str(design.get("store_type") or "retail")[:60],
        "brand": clean_brand, "sub_brands": sub_brands, "theme": clean_theme,
        "layer_roles": roles, "zones": zones, "fixtures": fixtures,
        "entity_fixes": fixes, "assumptions": assumptions,
    }, warnings
