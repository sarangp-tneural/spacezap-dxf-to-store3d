"""Step 7 (optional): look at the 3D result, let Claude spot problems, apply its fixes, look again.

  screenshots of the scene -> Claude reviews them -> validated fixes are applied -> repeat (max 2 rounds)

Fixes are limited to what the design owns: a fixture's parts, and an item's facing. Positions and footprints
come from the DXF and are never touched. Locked designs in the cache are never changed.
"""
import time

from shapely.geometry import Point, Polygon
from shapely.ops import unary_union

from . import ai
from .screenshot import ScreenshotError, take_screenshots
from .validate import clean_fixture

MAX_ROUNDS = 2
FACINGS = ("+x", "-x", "+y", "-y")


def block_size(scene, block):
    """Unrotated footprint [w, d] of a block, from its first placed item."""
    item = next(i for i in scene["items"] if i["block"] == block)
    w, d = item["b"][2] - item["b"][0], item["b"][3] - item["b"][1]
    return [w, d] if item["rot"] in (0, 180) else [d, w]


FRONT_PROBE_MM = 60           # how far in front of an item we look for a wall (150 missed thin walls)


def front_blocked(scene):
    """Ids of items whose front side faces a wall (probe a point just in front of the front edge). A code check
    that gives Claude's review a concrete list of suspects; it is a hint, not a verdict."""
    walls = unary_union([Polygon(w["o"], w["h"]).buffer(0) for w in scene["walls"]]) if scene["walls"] else None
    if walls is None:
        return []
    blocked = []
    for i in scene["items"]:
        x0, y0, x1, y1 = i["b"]
        mx, my = (x0 + x1) / 2, (y0 + y1) / 2
        probe = {"+y": (mx, y1 + FRONT_PROBE_MM), "-y": (mx, y0 - FRONT_PROBE_MM),
                 "+x": (x1 + FRONT_PROBE_MM, my), "-x": (x0 - FRONT_PROBE_MM, my)}[i["f"]]
        if walls.contains(Point(probe)):
            blocked.append(i["id"])
    return blocked


def apply_fixes(scene, reply, locked=lambda block: False):
    """Apply a review reply to the scene (in place). Returns (changed blocks, changed item ids, notes)."""
    changed_blocks, changed_items, notes = [], [], []
    for fx in reply.get("fixture_fixes", [])[:6]:
        block = fx.get("block")
        if block not in scene["fixture_designs"]:
            notes.append(f"fix for unknown block {block!r} ignored")
        elif locked(block):
            notes.append(f"{block!r} is locked; fix ignored")
        else:
            warnings = []
            proposal = {k: fx.get(k) for k in ("display_name", "role", "sub_brand", "height_mm", "parts")}
            proposal["role"] = proposal["role"] or scene["fixture_designs"][block].get("role")     # never lose the role
            design = clean_fixture(block, proposal, scene["sub_brands"], block_size(scene, block), warnings)
            if design.get("fallback"):
                notes.append(f"fix for {block!r} was not usable; kept the old design")
            else:
                scene["fixture_designs"][block] = design
                changed_blocks.append(block)
    items = {i["id"]: i for i in scene["items"]}
    for fx in reply.get("facing_fixes", []):
        item = items.get(fx.get("id"))
        if item and fx.get("facing") in FACINGS and item["f"] != fx["facing"]:
            item["f"] = fx["facing"]
            changed_items.append(item["id"])
    return changed_blocks, changed_items, notes


def self_check(scene, config=None, client=None, locked=lambda block: False, max_rounds=MAX_ROUNDS, label=""):
    """Review and improve `scene` in place. Returns a report dict (also stored as scene["self_check"]).
    Raises ScreenshotError / AIError if the browser or Claude is unavailable on the first round."""
    started = time.time()
    report = {"rounds": [], "fixed_blocks": [], "fixed_items": []}
    usages = []
    for n in range(1, max_rounds + 1):
        shots = take_screenshots(scene, config.frontend_dir)
        reply, usage = ai.review_scene(shots, scene, config, client, label, front_blocked(scene))
        usages.append(usage)
        blocks, items, notes = apply_fixes(scene, reply, locked)
        report["rounds"].append({"round": n, "verdict": reply["verdict"], "problems": reply["problems"],
                                 "fixed_blocks": blocks, "fixed_items": items, "notes": notes})
        report["fixed_blocks"] += [b for b in blocks if b not in report["fixed_blocks"]]
        report["fixed_items"] += [i for i in items if i not in report["fixed_items"]]
        if not blocks and not items:        # nothing (more) to fix
            break
    report["usage"] = ai.total_usage(usages, started)
    scene["self_check"] = report
    return report
