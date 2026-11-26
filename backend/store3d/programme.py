"""A plan with no fixtures: Claude proposes a PROGRAMME, code places it.

Claude says what a store like this normally holds ("frame wall units along both side walls", "2 display islands in
the middle", "a billing counter at the back right") and how big each piece is. It gives no coordinates. This module
turns that into exact positions, measuring the real outline, walls, columns, doors and the clearances in rules.json,
and drops anything that does not fit. The placed items then go through the normal design step like any fixture.
"""
import math

from shapely.geometry import Polygon, box
from shapely.ops import unary_union

from .rules import load_rules

PLACEMENTS = ["wall_run:left", "wall_run:right", "wall_run:back", "wall_run:front", "island", "centre_feature",
              "counter:back_left", "counter:back_centre", "counter:back_right", "room:back_left", "room:back_right"]
STEP_MM = 100                       # scan step when looking for a free spot
WALL_FACE_MM = 25                   # clear space kept between a fixture and a wall face
MAX_WALL_GAP_MM = 400               # how far in from the outline line a wall unit may be pushed to clear the wall
MAX_PER_FIXTURE = 30
SIDE_VECTORS = {"-y": (0, -1), "+y": (0, 1), "-x": (-1, 0), "+x": (1, 0)}


def rotate_left(v):
    return (-v[1], v[0])


def side_vectors(front_side):
    """Plan direction of the left, right, back and front walls as seen by a customer walking in from the front."""
    front = SIDE_VECTORS.get(front_side or "-y", (0, -1))
    inward = (-front[0], -front[1])
    left = rotate_left(inward)
    return {"front": front, "back": inward, "left": left, "right": (-left[0], -left[1])}


def rect(x, y, w, d):
    return box(x, y, x + w, y + d)


class Placer:
    def __init__(self, geo, front_side, rules=None):
        rules = rules or load_rules()["rules"]
        self.rules = rules
        self.size = geo["size"]
        self.store = Polygon(geo["outline"]).buffer(0) if geo.get("outline") else box(0, 0, *self.size)
        walls = unary_union([Polygon(w["o"], w["h"]).buffer(0) for w in geo["walls"]]) if geo["walls"] else None
        obstacles = [g for g in [walls.buffer(WALL_FACE_MM) if walls is not None else None] if g is not None]
        obstacles += [box(*c["b"]).buffer(300) for c in geo["columns"]]
        obstacles += [box(*p["b"]).buffer(300) for p in geo["partitions"]]
        self.keep_clear = []                                      # entrance and door landings
        for i, d in enumerate(geo["doors"]):
            depth = rules["entrance_clear"]["depth_mm"] if i == 0 else rules["door_clearance"]["depth_mm"]
            self.keep_clear.append(box(*d["b"]).buffer(depth))
        self.fixed = unary_union(obstacles + self.keep_clear) if obstacles + self.keep_clear else Polygon()
        self.usable = self.store.difference(self.fixed)
        self.vectors = side_vectors(front_side)
        self.placed = []                                          # shapely rectangles
        self.aisle = max(rules["main_aisle"]["width_mm"], rules["fixture_gap"]["min_gap_mm"])
        self.browse = rules["wall_unit_clearance"]["depth_mm"]

    def fits(self, r, gap=0):
        if not self.usable.contains(r):
            return False
        return all(r.intersection(p).area == 0 and r.distance(p) >= gap for p in self.placed)

    def edges(self, side):
        """Straight axis-aligned outline edges whose outward normal points to `side`: [(start, end, inward vector)]."""
        want = self.vectors[side]
        coords = list(self.store.exterior.coords)
        found = []
        for a, b in zip(coords, coords[1:]):
            dx, dy = b[0] - a[0], b[1] - a[1]
            length = math.hypot(dx, dy)
            if length < 800 or (abs(dx) > 1 and abs(dy) > 1):
                continue
            normals = [(dy / length, -dx / length), (-dy / length, dx / length)]       # the two perpendiculars
            outward = next((n for n in normals if not self.store.contains(box(*_dot(a, b, n)))), None)
            if outward and abs(outward[0] - want[0]) < 0.01 and abs(outward[1] - want[1]) < 0.01:
                found.append((a, b, (-outward[0], -outward[1])))
        return sorted(found, key=lambda e: -math.dist(e[0], e[1]))

    # --- the four kinds of placement; each returns the rectangles placed ---

    def wall_run(self, side, w, d, count):
        out = []
        for a, b, inward in self.edges(side):
            length = math.dist(a, b)
            ux, uy = (b[0] - a[0]) / length, (b[1] - a[1]) / length
            t = 0.0
            while t + w <= length + 1 and len(out) < count:
                p0 = (a[0] + ux * t, a[1] + uy * t)
                p1 = (a[0] + ux * (t + w), a[1] + uy * (t + w))
                x0, x1 = sorted([p0[0], p1[0]])
                y0, y1 = sorted([p0[1], p1[1]])
                x0, x1 = (x0, x0 + d) if inward[0] > 0 else (x1 - d, x1) if inward[0] < 0 else (x0, x1)
                y0, y1 = (y0, y0 + d) if inward[1] > 0 else (y1 - d, y1) if inward[1] < 0 else (y0, y1)
                r = next((moved for moved in (box(x0 + inward[0] * off, y0 + inward[1] * off, x1 + inward[0] * off,
                                                  y1 + inward[1] * off) for off in range(0, MAX_WALL_GAP_MM, 25))
                          if self.fits(moved)), None)       # the outline is the wall's centre-line: step in until clear
                if r is not None:
                    out.append(r)
                    self.placed.append(r)
                    t += w
                else:
                    t += STEP_MM
        return out

    def scan(self, w, d, order, gap):
        """First free spot, trying candidate centres in `order` (a function of the centre -> sort key)."""
        minx, miny, maxx, maxy = self.store.bounds
        centres = [(x, y) for x in range(int(minx), int(maxx), STEP_MM) for y in range(int(miny), int(maxy), STEP_MM)]
        for cx, cy in sorted(centres, key=order):
            r = rect(cx - w / 2, cy - d / 2, w, d)
            if self.fits(r, gap):
                self.placed.append(r)
                return r
        return None

    def corner(self, side_a, side_b, w, d):
        """A box in the corner between two walls (as far into it as the free space allows)."""
        va, vb = self.vectors[side_a], self.vectors[side_b]
        minx, miny, maxx, maxy = self.store.bounds
        px = minx if va[0] < 0 or vb[0] < 0 else maxx
        py = miny if va[1] < 0 or vb[1] < 0 else maxy
        sx, sy = (1 if px == minx else -1), (1 if py == miny else -1)
        return self.scan(w, d, lambda c: math.hypot(c[0] - (px + sx * w / 2), c[1] - (py + sy * d / 2)), 0)

    def counter(self, spot, w, d):
        back = self.vectors["back"]
        left = self.vectors["left"]
        minx, miny, maxx, maxy = self.store.bounds
        centre = ((minx + maxx) / 2, (miny + maxy) / 2)
        half = (maxx - minx, maxy - miny)
        along = {"left": 1, "centre": 0, "right": -1}[spot]
        target = (centre[0] + back[0] * (half[0] / 2 - 1500 - d / 2) + left[0] * along * half[0] / 4 * (1 if back[1] else 0),
                  centre[1] + back[1] * (half[1] / 2 - 1500 - d / 2) + left[1] * along * half[1] / 4 * (1 if back[0] else 0))
        return self.scan(w, d, lambda c: math.hypot(c[0] - target[0], c[1] - target[1]), self.aisle)

    def island(self, w, d):
        centre = self.usable.centroid
        # keep the browsing space free in front of wall units already placed
        return self.scan(w, d, lambda c: math.hypot(c[0] - centre.x, c[1] - centre.y), self.aisle)


def _dot(a, b, n):
    """A thin box beside the edge a-b on the side of normal n (to tell inside from outside)."""
    mx, my = (a[0] + b[0]) / 2 + n[0] * 50, (a[1] + b[1]) / 2 + n[1] * 50
    return (mx - 1, my - 1, mx + 1, my + 1)


def place_programme(geo, programme, front_side):
    """programme: [{name, role, count, width_mm, depth_mm, height_mm, placement}] -> (items, notes).
    Items are geo["items"] rows (ids p1, p2 ...). Nothing is placed unless it fits inside the free floor."""
    placer = Placer(geo, front_side)
    items, notes, number = [], [], 0
    order = {"wall_run": 0, "counter": 1, "room": 2, "island": 3, "centre_feature": 3}
    entries = sorted(programme, key=lambda f: order.get(f["placement"].split(":")[0], 9))
    for f in entries:
        kind, _, where = f["placement"].partition(":")
        w, d = max(300, f["width_mm"]), max(100, f["depth_mm"])
        count = min(max(1, f["count"]), MAX_PER_FIXTURE)
        if kind == "wall_run":
            placed = placer.wall_run(where, w, d, count)
        else:
            placed = []
            for _ in range(count):
                if kind == "counter":
                    r = placer.counter(where.replace("back_", ""), w, d)
                elif kind == "room":
                    r = placer.corner("back", where.replace("back_", ""), w, d)
                else:
                    r = placer.island(w, d)
                if r is None:
                    break
                placed.append(r)
        if len(placed) < count:
            notes.append(f"{f['name']}: {len(placed)} of {count} fit")
        for r in placed:
            number += 1
            x0, y0, x1, y1 = r.bounds
            sideways = (x1 - x0) < (y1 - y0) and w > d or (x1 - x0) > (y1 - y0) and d > w     # long side runs along y
            items.append({"id": f"p{number}", "layer": "PROPOSED", "block": f["name"], "rot": 90 if sideways else 0,
                          "mirror": False, "b": [round(x0), round(y0), round(x1), round(y1)]})
    return items, notes
