"""Phase 6: retail layout rules as plain shapely functions (code only, no AI).

    report = evaluate(scene)                       # scene = a scene.json dict
    report["passed"], report["total"]              # e.g. 6 of 9 applicable rules pass
    for r in report["rules"]: r["id"], r["passed"], r["message"], r["items"]   # `items` = ids to highlight

Rule values live in rules.json (this folder), not here. Nothing in this file knows a brand, a sub-brand or a
fixture name: roles come from the fixture designs (Claude tags each one) or from geometry, and the only
words used are the `till_keywords` listed in rules.json for designs that carry no role.

All geometry is in the scene's millimetres, plan coordinates (x right, y up). Fixtures in the back of house (any
zone other than "main") are left out of the customer-area rules.
"""
import json
from pathlib import Path

from shapely.geometry import LineString, Point, Polygon, box
from shapely.ops import unary_union

RULES_PATH = Path(__file__).with_name("rules.json")
MAIN_ZONE = "main"
MIN_OVERLAP_MM2 = 100 * 100            # ignore slivers: an overlap smaller than 10 x 10 cm is not an obstruction
ROLES = ("wall_unit", "floor_unit", "till", "seating", "storage", "equipment", "other")

# which way each facing points, as a plan vector
FACING = {"+x": (1, 0), "-x": (-1, 0), "+y": (0, 1), "-y": (0, -1)}


def load_rules(path=None):
    return json.loads(Path(path or RULES_PATH).read_text(encoding="utf-8"))


# --------------------------------------------------------------------------- reading the scene

class Layout:
    """The scene turned into shapes, once, so every rule can use them."""

    def __init__(self, scene, rules):
        self.scene, self.rules, self.common = scene, rules, rules["common"]
        self.size = scene["size"]
        self.outline = Polygon(scene["outline"]).buffer(0) if scene.get("outline") else box(0, 0, *self.size)
        self.walls = unary_union([Polygon(w["o"], w["h"]).buffer(0) for w in scene["walls"]]) if scene["walls"] else None
        self.columns = [box(*b) for b in scene.get("columns", [])]
        self.partitions = [box(*b) for b in scene.get("partitions", [])]
        shell = [g for g in [self.walls] + self.partitions if g is not None]
        self.shell = unary_union(shell) if shell else None           # what a fixture can stand against
        self.main_door = next((d for d in scene["doors"] if d.get("main")), None)
        self.items = []
        for item in scene["items"]:
            design = scene["fixture_designs"].get(item["block"], {})
            poly = box(*item["b"])
            near_wall = self.shell is not None and poly.distance(self.shell) <= self.common["wall_touch_mm"]
            self.items.append({"id": item["id"], "item": item, "poly": poly, "design": design, "near_wall": near_wall,
                               "role": self.role_of(item, design, near_wall),
                               "customer": item.get("z", MAIN_ZONE) == MAIN_ZONE,
                               "height": design.get("height_mm", 0), "sub_brand": design.get("sub_brand")})
        self.by_id = {i["id"]: i for i in self.items}

    def role_of(self, item, design, near_wall):
        """till | wall | floor, for the rules. Claude's `role` wins; without one, geometry and rules.json keywords."""
        role = design.get("role")
        if role == "till":
            return "till"
        if role == "wall_unit":
            return "wall"
        if role in ROLES:
            return "floor"
        name = (design.get("display_name", "") + " " + item["block"]).lower()
        if any(word in name for word in self.common["till_keywords"]):
            return "till"
        if near_wall and design.get("height_mm", 0) >= self.common["wall_unit_min_height_mm"]:
            return "wall"
        return "floor"

    def customer_items(self, *roles):
        return [i for i in self.items if i["customer"] and (not roles or i["role"] in roles)]


def front_rect(poly_bounds, facing, depth):
    """The strip of floor `depth` mm deep in front of a box, as wide as the box."""
    x0, y0, x1, y1 = poly_bounds
    return {"+y": box(x0, y1, x1, y1 + depth), "-y": box(x0, y0 - depth, x1, y0),
            "+x": box(x1, y0, x1 + depth, y1), "-x": box(x0 - depth, y0, x0, y1)}[facing]


def door_side(layout, door):
    """Which store edge a door is on: the nearest of -x, +x, -y, +y."""
    x0, y0, x1, y1 = door["b"]
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    w, d = layout.size
    distances = {"-x": cx, "+x": w - cx, "-y": cy, "+y": d - cy}
    return min(distances, key=distances.get)


def inward(side):
    return FACING[{"-x": "+x", "+x": "-x", "-y": "+y", "+y": "-y"}[side]]


def entrance_strip(layout, door, depth, extra_width=0):
    """The floor just inside a door: from the wall line `depth` mm into the store, door width plus extra."""
    x0, y0, x1, y1 = door["b"]
    w, d = layout.size
    e = extra_width / 2
    return {"-y": box(x0 - e, 0, x1 + e, depth), "+y": box(x0 - e, d - depth, x1 + e, d),
            "-x": box(0, y0 - e, depth, y1 + e), "+x": box(w - depth, y0 - e, w, y1 + e)}[door_side(layout, door)]


def entrance_point(layout, door, step=300):
    """A point just inside the main door (used as the start of the aisle and of the line of sight)."""
    x0, y0, x1, y1 = door["b"]
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    side = door_side(layout, door)
    w, d = layout.size
    wall = {"-y": (cx, 0), "+y": (cx, d), "-x": (0, cy), "+x": (w, cy)}[side]
    dx, dy = inward(side)
    return Point(wall[0] + dx * step, wall[1] + dy * step)


def blocked_by(layout, zone, candidates, exclude=()):
    """Items among `candidates` that overlap `zone` by more than a sliver."""
    return [i for i in candidates if i["id"] not in exclude and i["poly"].intersection(zone).area > MIN_OVERLAP_MM2]


def result(rule_id, rules, passed, message, items=(), value=None, limit=None, details=None):
    return {"id": rule_id, "title": rules["rules"][rule_id]["title"], "passed": passed, "message": message,
            "items": sorted(set(items)), "value": value, "limit": limit, "details": details or []}


def not_applicable(rule_id, rules, why):
    return result(rule_id, rules, None, why)


def metres(mm):
    return f"{mm / 1000:.1f} m"


# --------------------------------------------------------------------------- the rules

def entrance_clear(L):
    p = L.rules["rules"]["entrance_clear"]
    if not L.main_door:
        return not_applicable("entrance_clear", L.rules, "no main entrance found")
    zone = entrance_strip(L, L.main_door, p["depth_mm"], p["extra_width_mm"])
    hits = blocked_by(L, zone, L.items)
    msg = (f"{metres(p['depth_mm'])} inside the entrance is clear" if not hits
           else f"{len(hits)} fixture(s) stand within {metres(p['depth_mm'])} of the entrance")
    return result("entrance_clear", L.rules, not hits, msg, [h["id"] for h in hits], limit=p["depth_mm"])


def main_aisle(L):
    p = L.rules["rules"]["main_aisle"]
    if not L.main_door:
        return not_applicable("main_aisle", L.rules, "no main entrance found")
    obstacles = [i["poly"] for i in L.items if i["customer"]] + L.columns + L.partitions
    free = L.outline.difference(unary_union(obstacles + ([L.walls] if L.walls is not None else [])))
    corridor = free.buffer(-p["width_mm"] / 2)                 # points with a clear half-width on every side
    start = entrance_point(L, L.main_door)
    parts = list(corridor.geoms) if hasattr(corridor, "geoms") else [corridor]
    parts = [g for g in parts if not g.is_empty]
    if not parts:
        return result("main_aisle", L.rules, False, f"no {metres(p['width_mm'])} wide route exists", value=0, limit=p["reach_ratio"])
    near = min(parts, key=lambda g: g.distance(start))
    if near.distance(start) > p["width_mm"]:
        return result("main_aisle", L.rules, False, f"the entrance does not open onto a {metres(p['width_mm'])} wide route",
                      value=0, limit=p["reach_ratio"])
    dx, dy = inward(door_side(L, L.main_door))
    depth_total = L.size[0] if dx else L.size[1]
    minx, miny, maxx, maxy = near.bounds
    reach = {(1, 0): maxx, (-1, 0): L.size[0] - minx, (0, 1): maxy, (0, -1): L.size[1] - miny}[(dx, dy)] / depth_total
    reach = min(reach, 1.0)
    ok = reach >= p["reach_ratio"]
    msg = (f"a {metres(p['width_mm'])} route reaches {reach:.0%} of the store depth" +
           ("" if ok else f" (needs {p['reach_ratio']:.0%})"))
    blockers = [] if ok else [i["id"] for i in L.customer_items() if i["poly"].distance(near) < p["width_mm"]]
    return result("main_aisle", L.rules, ok, msg, blockers, value=round(reach, 2), limit=p["reach_ratio"])


def fixture_gap(L):
    p = L.rules["rules"]["fixture_gap"]
    tol = L.common["touch_tolerance_mm"]
    floor = [i for i in L.customer_items() if i["role"] != "wall"]
    pairs = []
    for a in range(len(floor)):
        for b in range(a + 1, len(floor)):
            gap = floor[a]["poly"].distance(floor[b]["poly"])
            if tol < gap < p["min_gap_mm"]:                    # touching fixtures form one run: only squeezed gaps count
                pairs.append((floor[a]["id"], floor[b]["id"], round(gap)))
    ids = [x for pair in pairs for x in pair[:2]]
    smallest = min((g for _, _, g in pairs), default=None)
    msg = ("all walking gaps between floor fixtures are wide enough" if not pairs
           else f"{len(pairs)} gap(s) narrower than {metres(p['min_gap_mm'])} (smallest {metres(smallest)})")
    return result("fixture_gap", L.rules, not pairs, msg, ids, value=smallest, limit=p["min_gap_mm"],
                  details=[{"a": a, "b": b, "gap_mm": g} for a, b, g in pairs])


def wall_unit_clearance(L):
    p = L.rules["rules"]["wall_unit_clearance"]
    units = L.customer_items("wall")
    if not units:
        return not_applicable("wall_unit_clearance", L.rules, "no wall units")
    bad, blockers = [], []
    for u in units:
        zone = front_rect(u["poly"].bounds, u["item"]["f"], p["depth_mm"])
        hits = blocked_by(L, zone, L.customer_items(), exclude={u["id"]})
        if hits:
            bad.append(u["id"])
            blockers += [h["id"] for h in hits]
    msg = (f"{metres(p['depth_mm'])} is free in front of every wall unit" if not bad
           else f"{len(bad)} of {len(units)} wall unit(s) have a fixture within {metres(p['depth_mm'])} in front")
    return result("wall_unit_clearance", L.rules, not bad, msg, bad + blockers, limit=p["depth_mm"])


def door_clearance(L):
    p = L.rules["rules"]["door_clearance"]
    if not L.scene["doors"]:
        return not_applicable("door_clearance", L.rules, "no doors")
    bad = []
    for d in L.scene["doors"]:
        x0, y0, x1, y1 = d["b"]
        dx, dy = inward(door_side(L, d))
        zone = box(x0, y0, x1, y1).union(front_rect((x0, y0, x1, y1), {v: k for k, v in FACING.items()}[(dx, dy)], p["depth_mm"]))
        hits = blocked_by(L, zone, L.items)
        if hits:
            bad.append((d["id"], [h["id"] for h in hits]))
    ids = [h for _, hs in bad for h in hs]
    msg = (f"{metres(p['depth_mm'])} is free in front of every door" if not bad
           else f"{len(bad)} door(s) have a fixture in the way")
    return result("door_clearance", L.rules, not bad, msg, ids, limit=p["depth_mm"],
                  details=[{"door": d, "blocked_by": hs} for d, hs in bad])


def till_clearance(L):
    p = L.rules["rules"]["till_clearance"]
    tills = L.customer_items("till")
    if not tills:
        return not_applicable("till_clearance", L.rules, "no till found")
    bad = []
    for t in tills:
        zone = front_rect(t["poly"].bounds, t["item"]["f"], p["depth_mm"])
        hits = blocked_by(L, zone, L.customer_items(), exclude={t["id"]})
        if hits:
            bad.append((t["id"], [h["id"] for h in hits]))
    ids = [x for tid, hs in bad for x in [tid] + hs]
    msg = (f"{metres(p['depth_mm'])} is free in front of the till" if not bad
           else f"a fixture stands within {metres(p['depth_mm'])} in front of the till")
    return result("till_clearance", L.rules, not bad, msg, ids, limit=p["depth_mm"])


def till_visible(L):
    p = L.rules["rules"]["till_visible"]
    tills = L.customer_items("till")
    if not tills:
        return not_applicable("till_visible", L.rules, "no till found")
    if not L.main_door:
        return not_applicable("till_visible", L.rules, "no main entrance found")
    start = entrance_point(L, L.main_door)
    tall = [i for i in L.customer_items() if i["height"] > p["blocker_height_mm"] and i["role"] != "till"]
    best = None
    for t in tills:
        target = t["poly"].centroid
        line = LineString([start, target])
        blockers = [i for i in tall if line.intersects(i["poly"]) and not i["poly"].contains(start)]
        blocked_by_building = any(line.intersects(g) for g in L.columns + L.partitions)
        if not blockers and not blocked_by_building:
            return result("till_visible", L.rules, True, "the till is in line of sight from the entrance", limit=p["blocker_height_mm"])
        if best is None or len(blockers) < len(best[1]):
            best = (t, blockers)
    ids = [i["id"] for i in best[1]]
    return result("till_visible", L.rules, False,
                  f"the till is hidden from the entrance by {len(ids)} tall fixture(s) or a partition", ids,
                  limit=p["blocker_height_mm"])


def floor_fixture_height(L):
    p = L.rules["rules"]["floor_fixture_height"]
    floor = [i for i in L.customer_items("floor", "till") if not i["near_wall"]]
    tall = [i for i in floor if i["height"] > p["max_mm"]]
    msg = ("every free-standing fixture is low enough to see across" if not tall
           else f"{len(tall)} free-standing fixture(s) are taller than {metres(p['max_mm'])}")
    return result("floor_fixture_height", L.rules, not tall, msg, [i["id"] for i in tall],
                  value=max((i["height"] for i in floor), default=None), limit=p["max_mm"])


def subbrand_grouping(L):
    p = L.rules["rules"]["subbrand_grouping"]
    groups = {}
    for i in L.customer_items():
        if i["sub_brand"]:
            groups.setdefault(i["sub_brand"], []).append(i)
    scattered, details = [], []
    for brand, members in groups.items():
        if len(members) < 2:
            continue
        clusters = []                                          # connected groups: members within max_distance of each other
        for m in members:
            touching = [c for c in clusters if any(m["poly"].distance(o["poly"]) <= p["max_distance_mm"] for o in c)]
            merged = [m] + [o for c in touching for o in c]
            clusters = [c for c in clusters if c not in touching] + [merged]
        details.append({"sub_brand": brand, "groups": len(clusters)})
        if len(clusters) > p["max_groups"]:
            biggest = max(clusters, key=len)
            scattered += [m["id"] for m in members if m not in biggest]
    if not groups:
        return not_applicable("subbrand_grouping", L.rules, "no sub-brands")
    bad = [d["sub_brand"] for d in details if d["groups"] > p["max_groups"]]
    msg = ("each sub-brand is kept together" if not bad
           else f"{len(bad)} sub-brand(s) are split into more than {p['max_groups']} groups: {', '.join(bad)}")
    return result("subbrand_grouping", L.rules, not bad, msg, scattered, value=max((d["groups"] for d in details), default=1),
                  limit=p["max_groups"], details=details)


RULE_FUNCTIONS = [entrance_clear, main_aisle, fixture_gap, wall_unit_clearance, door_clearance, till_clearance,
                  till_visible, floor_fixture_height, subbrand_grouping]


# --------------------------------------------------------------------------- the report

def evaluate(scene, rules=None):
    """Check a scene against the rules. Returns {"rules": [...], "passed": n, "total": m, "roles": {id: role}}.
    `total` counts only rules that apply (a store with no till has no till rules)."""
    rules = rules or load_rules()
    layout = Layout(scene, rules)
    results = []
    for fn in RULE_FUNCTIONS:
        if rules["rules"][fn.__name__].get("enabled", True):
            results.append(fn(layout))
    applicable = [r for r in results if r["passed"] is not None]
    return {"rules": results, "passed": sum(1 for r in applicable if r["passed"]), "total": len(applicable),
            "roles": {i["id"]: i["role"] for i in layout.items}}
